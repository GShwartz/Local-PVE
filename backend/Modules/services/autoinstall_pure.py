"""
Unattended OS install for Create VM (ISO mode): validate the form's answers, render the installer's answer file
from backend/helpers/autoinstall/, and say how it reaches the installer. Pure: no Proxmox, no network, no disk
writes (templates are read), so .claude/scripts/check_autoinstall.py can check it offline.

Delivery, per installer (see catalog.json "installers"):
  preseed      Debian. d-i only reads a preseed named on its boot line, so Local-PVE serves it over HTTP
               (routes/autoinstall.py) and types `auto=true priority=critical url=…` at the boot menu (sendkey).
  autoinstall  Ubuntu 22.04+ live-server. user-data/meta-data on a CIDATA seed CD (NoCloud); Local-PVE types the
               `autoinstall` boot line in GRUB so Subiquity doesn't ask for confirmation.
  kickstart    Anaconda family. ks.cfg on an OEMDRV seed CD, which Anaconda loads by itself: nothing typed.
  windows      autounattend.xml on a seed CD (Setup scans removable roots); Space pressed after a UEFI start.
None of them changes the original ISO.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as _xml_escape

from .os_catalog import OsMatch, installers_info, windows_virtio_dir

TEMPLATE_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "helpers", "autoinstall"))


class UnattendedError(ValueError):
    """The unattended options are invalid (maps to HTTP 400)."""


# ── Password hashing (SHA-512 crypt, "$6$") ─────────────────────────────────────
# Python 3.13 dropped the crypt module, so this is the reference algorithm (Drepper, "Unix crypt using SHA-256
# and SHA-512"), checked against its published test vectors in check_autoinstall.py.

_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _b64_from_24bit(b2: int, b1: int, b0: int, n: int) -> str:
    w = (b2 << 16) | (b1 << 8) | b0
    out = []
    for _ in range(n):
        out.append(_B64[w & 0x3F])
        w >>= 6
    return "".join(out)


def sha512_crypt(password: str, salt: Optional[str] = None, rounds: int = 5000) -> str:
    pw = password.encode("utf-8")
    if salt is None:
        salt = "".join(secrets.choice(_B64) for _ in range(16))
    salt_b = salt.encode("ascii")[:16]
    rounds = max(1000, min(999_999_999, int(rounds)))
    custom_rounds = rounds != 5000

    b = hashlib.sha512(pw + salt_b + pw).digest()
    a = hashlib.sha512()
    a.update(pw + salt_b)
    n = len(pw)
    while n > 64:
        a.update(b)
        n -= 64
    a.update(b[:n])
    n = len(pw)
    while n:
        a.update(b if n & 1 else pw)
        n >>= 1
    a_d = a.digest()

    dp = hashlib.sha512(pw * len(pw)).digest()
    p = (dp * (len(pw) // 64 + 1))[: len(pw)]
    ds = hashlib.sha512(salt_b * (16 + a_d[0])).digest()
    s = (ds * (len(salt_b) // 64 + 1))[: len(salt_b)]

    c = a_d
    for i in range(rounds):
        h = hashlib.sha512()
        h.update(p if i & 1 else c)
        if i % 3:
            h.update(s)
        if i % 7:
            h.update(p)
        h.update(c if i & 1 else p)
        c = h.digest()

    order = [(0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
             (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
             (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41)]
    enc = "".join(_b64_from_24bit(c[x], c[y], c[z], 4) for x, y, z in order) + _b64_from_24bit(0, 0, c[63], 2)
    prefix = f"$6$rounds={rounds}$" if custom_rounds else "$6$"
    return f"{prefix}{salt_b.decode('ascii')}${enc}"


# ── Validation ───────────────────────────────────────────────────────────────

_HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_LINUX_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_RESERVED_LINUX_USERS = {"root", "daemon", "bin", "sys", "sync", "games", "man", "lp", "mail", "news", "uucp",
                         "proxy", "www-data", "backup", "list", "irc", "nobody", "sshd", "messagebus", "systemd-network"}
_WIN_USER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")
_RESERVED_WIN_USERS = {"guest", "defaultaccount", "wdagutilityaccount", "system", "none"}
_LOCALE = re.compile(r"^([a-z]{2,3})_([A-Z]{2})(?:\.(?:UTF-8|utf8))?$")
_TIMEZONE = re.compile(r"^(?:UTC|[A-Z][A-Za-z_]+(?:/[A-Za-z0-9_+-]+){1,2})$")
_KEYBOARD = re.compile(r"^[a-z]{2,3}$")
_SSH_KEY = re.compile(r"^(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-nistp(?:256|384|521)|sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com)"
                      r" [A-Za-z0-9+/]+={0,3}(?: [A-Za-z0-9 ._@:+=-]{0,200})?$")
_PRODUCT_KEY = re.compile(r"^[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}$")


def hostname_from_vm_name(name: str) -> str:
    h = re.sub(r"[^a-z0-9-]", "-", (name or "").lower().replace("_", "-"))
    h = re.sub(r"-{2,}", "-", h).strip("-")[:63].strip("-")
    return h


def windows_computer_name(hostname: str) -> str:
    """Windows NetBIOS names: at most 15 characters, not all digits. A numbered name ('web-server-prod-3', as the
    form names the instances of one deployment) keeps its '-N' and shortens the base, so instances stay distinct."""
    m = re.match(r"^(.*?)(-\d{1,3})$", hostname)
    if len(hostname) > 15 and m and m.group(1).strip("-"):
        base, suffix = m.group(1), m.group(2)
        name = (base[:15 - len(suffix)].rstrip("-") + suffix).strip("-").upper()
    else:
        name = hostname[:15].strip("-").upper()
    if not name or name.isdigit():
        name = ("VM-" + name)[:15]
    return name


def _check_password(pw: str, windows: bool) -> str:
    if pw is None or pw == "":
        raise UnattendedError("Unattended install needs a password for the new user.")
    if len(pw) < 8 or len(pw) > 128:
        raise UnattendedError("The password must be 8 to 128 characters long.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in pw):
        raise UnattendedError("The password can't contain control characters.")
    if windows:
        classes = sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
        if classes < 3:
            raise UnattendedError("Windows needs a complex password: three of lower case, upper case, digits and symbols.")
    return pw


def _check_ssh_keys(text: Optional[str]) -> List[str]:
    keys = [ln.strip() for ln in (text or "").replace("\r", "").split("\n") if ln.strip()]
    if len(keys) > 16 or sum(len(k) for k in keys) > 16_000:
        raise UnattendedError("Too many SSH keys (max 16).")
    for k in keys:
        if not _SSH_KEY.match(k):
            raise UnattendedError("Each SSH key must be one OpenSSH public key line (ssh-ed25519 AAAA… comment).")
    return keys


@dataclass
class UnattendedInput:
    """The form's answers after validation and defaults."""
    hostname: str
    username: str
    password: str
    ssh_keys: List[str]
    locale: str               # en_US.UTF-8
    timezone: str             # Etc/UTC
    keyboard: str             # us
    windows_edition: Optional[str] = None
    product_key: str = ""
    rdp: bool = True

    def __repr__(self) -> str:   # never log the password
        return (f"UnattendedInput(hostname={self.hostname!r}, username={self.username!r}, password='***', "
                f"ssh_keys={len(self.ssh_keys)}, locale={self.locale!r}, timezone={self.timezone!r}, "
                f"keyboard={self.keyboard!r}, windows_edition={self.windows_edition!r}, "
                f"product_key={'***' if self.product_key else ''!r}, rdp={self.rdp})")

    __str__ = __repr__


def validate_input(opts: Any, vm_name: str, os_match: OsMatch) -> UnattendedInput:
    """`opts` is the request's UnattendedOptions (or any object with the same attributes)."""
    get = (lambda k, d=None: opts.get(k, d)) if isinstance(opts, dict) else (lambda k, d=None: getattr(opts, k, d))
    windows = os_match.installer == "windows"

    hostname = (get("hostname") or "").strip().lower() or hostname_from_vm_name(vm_name)
    if not _HOSTNAME.match(hostname):
        raise UnattendedError(f"Invalid host name '{hostname}': letters, digits and '-' (max 63).")

    username = (get("username") or "").strip()
    if windows:
        username = username or "Administrator"
        if not _WIN_USER.match(username) or username.lower() in _RESERVED_WIN_USERS:
            raise UnattendedError(f"Invalid Windows user name '{username}' (letters, digits, '.', '_' or '-', max 20).")
    else:
        if not username:
            raise UnattendedError("Unattended install needs a user name.")
        if not _LINUX_USER.match(username) or username in _RESERVED_LINUX_USERS:
            raise UnattendedError(f"Invalid user name '{username}': lower case letters, digits, '-' or '_' (max 32), not a system account.")

    password = _check_password(get("password"), windows)
    keys = _check_ssh_keys(get("ssh_key"))

    locale = (get("locale") or "en_US.UTF-8").strip()
    lm = _LOCALE.match(locale)
    if not lm:
        raise UnattendedError(f"Invalid locale '{locale}' (expected e.g. en_US.UTF-8).")
    locale = f"{lm.group(1)}_{lm.group(2)}.UTF-8"

    timezone = (get("timezone") or "Etc/UTC").strip()
    if len(timezone) > 64 or not _TIMEZONE.match(timezone):
        raise UnattendedError(f"Invalid time zone '{timezone}' (expected e.g. Europe/Berlin or Etc/UTC).")

    keyboard = (get("keyboard") or "us").strip().lower()
    if not _KEYBOARD.match(keyboard):
        raise UnattendedError(f"Invalid keyboard layout '{keyboard}' (expected e.g. us, de, gb).")

    edition = None
    product_key = ""
    rdp = bool(get("rdp", True)) if get("rdp", True) is not None else True
    if windows:
        wanted = (get("windows_edition") or "").strip()
        ids = [e.get("id") for e in os_match.windows_editions]
        if wanted and wanted not in ids:
            raise UnattendedError(f"Unknown Windows edition '{wanted}'. Choose one of: {', '.join(ids)}.")
        edition = wanted or (ids[0] if ids else None)
        product_key = (get("product_key") or "").strip().upper()
        if product_key and not _PRODUCT_KEY.match(product_key):
            raise UnattendedError("The product key must look like XXXXX-XXXXX-XXXXX-XXXXX-XXXXX.")

    return UnattendedInput(hostname=hostname, username=username, password=password, ssh_keys=keys, locale=locale,
                           timezone=timezone, keyboard=keyboard, windows_edition=edition, product_key=product_key, rdp=rdp)


# ── Templates ────────────────────────────────────────────────────────────────

_PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")


def render_template(text: str, values: Dict[str, str]) -> str:
    """Replace every ${NAME}. An unknown name is an error, so a typo can't ship a literal ${NAME} to a guest."""
    missing = sorted({m.group(1) for m in _PLACEHOLDER.finditer(text) if m.group(1) not in values})
    if missing:
        raise UnattendedError(f"Template placeholder(s) without a value: {', '.join(missing)}")
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


def load_template(rel_path: str) -> str:
    path = os.path.abspath(os.path.join(TEMPLATE_ROOT, rel_path))
    if not path.startswith(TEMPLATE_ROOT + os.sep):
        raise UnattendedError("Bad template path.")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


# ── Boot keys (Proxmox sendkey, QEMU key names) ──────────────────────────────

_SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
            "_": "minus", "+": "equal", "{": "bracket_left", "}": "bracket_right", "|": "backslash",
            ":": "semicolon", '"': "apostrophe", "<": "comma", ">": "dot", "?": "slash", "~": "grave_accent"}
_PLAIN = {" ": "spc", "-": "minus", "=": "equal", "[": "bracket_left", "]": "bracket_right", "\\": "backslash",
          ";": "semicolon", "'": "apostrophe", ",": "comma", ".": "dot", "/": "slash", "`": "grave_accent",
          "\n": "ret", "\t": "tab"}


def keys_for_text(text: str) -> List[str]:
    """'ab:C' -> ['a', 'b', 'shift-semicolon', 'shift-c'] (US layout, which every boot loader uses)."""
    out = []
    for ch in text:
        if "a" <= ch <= "z" or "0" <= ch <= "9":
            out.append(ch)
        elif "A" <= ch <= "Z":
            out.append(f"shift-{ch.lower()}")
        elif ch in _PLAIN:
            out.append(_PLAIN[ch])
        elif ch in _SHIFTED:
            out.append(f"shift-{_SHIFTED[ch]}")
        else:
            raise UnattendedError(f"Can't type the character {ch!r} at the boot menu.")
    return out


def _line(text: str) -> List[str]:
    return keys_for_text(text) + ["ret", "wait:1"]


# ── Windows helpers ──────────────────────────────────────────────────────────

# IANA -> Windows time zone ids for the common cases; anything else falls back to UTC (noted in the plan).
_WIN_TZ = {
    "Etc/UTC": "UTC", "UTC": "UTC", "Etc/GMT": "UTC", "Europe/London": "GMT Standard Time", "Europe/Dublin": "GMT Standard Time",
    "Europe/Lisbon": "GMT Standard Time", "Europe/Berlin": "W. Europe Standard Time", "Europe/Amsterdam": "W. Europe Standard Time",
    "Europe/Vienna": "W. Europe Standard Time", "Europe/Rome": "W. Europe Standard Time", "Europe/Zurich": "W. Europe Standard Time",
    "Europe/Stockholm": "W. Europe Standard Time", "Europe/Oslo": "W. Europe Standard Time", "Europe/Paris": "Romance Standard Time",
    "Europe/Brussels": "Romance Standard Time", "Europe/Madrid": "Romance Standard Time", "Europe/Copenhagen": "Romance Standard Time",
    "Europe/Warsaw": "Central European Standard Time", "Europe/Prague": "Central Europe Standard Time",
    "Europe/Budapest": "Central Europe Standard Time", "Europe/Athens": "GTB Standard Time", "Europe/Bucharest": "GTB Standard Time",
    "Europe/Helsinki": "FLE Standard Time", "Europe/Kyiv": "FLE Standard Time", "Europe/Kiev": "FLE Standard Time",
    "Europe/Istanbul": "Turkey Standard Time", "Europe/Moscow": "Russian Standard Time", "Asia/Jerusalem": "Israel Standard Time",
    "Asia/Tel_Aviv": "Israel Standard Time", "Asia/Dubai": "Arabian Standard Time", "Asia/Kolkata": "India Standard Time",
    "Asia/Singapore": "Singapore Standard Time", "Asia/Shanghai": "China Standard Time", "Asia/Hong_Kong": "China Standard Time",
    "Asia/Tokyo": "Tokyo Standard Time", "Asia/Seoul": "Korea Standard Time", "Australia/Sydney": "AUS Eastern Standard Time",
    "Australia/Melbourne": "AUS Eastern Standard Time", "Australia/Perth": "W. Australia Standard Time",
    "Pacific/Auckland": "New Zealand Standard Time", "America/New_York": "Eastern Standard Time",
    "America/Toronto": "Eastern Standard Time", "America/Chicago": "Central Standard Time", "America/Denver": "Mountain Standard Time",
    "America/Phoenix": "US Mountain Standard Time", "America/Los_Angeles": "Pacific Standard Time",
    "America/Vancouver": "Pacific Standard Time", "America/Anchorage": "Alaskan Standard Time", "Pacific/Honolulu": "Hawaiian Standard Time",
    "America/Sao_Paulo": "E. South America Standard Time", "America/Mexico_City": "Central Standard Time (Mexico)",
    "Africa/Johannesburg": "South Africa Standard Time", "Africa/Cairo": "Egypt Standard Time",
}
_WIN_KEYBOARD = {"us": "0409:00000409", "gb": "0809:00000809", "de": "0407:00000407", "fr": "040c:0000040c",
                 "es": "0c0a:0000040a", "it": "0410:00000410", "nl": "0413:00020409", "se": "041d:0000041d",
                 "no": "0414:00000414", "dk": "0406:00000406", "fi": "040b:0000040b", "ch": "0807:00000807",
                 "pl": "0415:00000415", "pt": "0816:00000816", "br": "0416:00000416", "ru": "0419:00000419",
                 "il": "040d:0002040d", "jp": "0411:{03B5835F-F03C-411B-9CE2-AA23E1171E36}{A76C93D9-5523-4E90-AAFA-4DB112F9AC76}"}
_DRIVER_DIRS = ("vioscsi", "viostor", "NetKVM", "vioserial", "Balloon")
_DRIVE_LETTERS = ("D", "E", "F", "G", "H")


def _win_secret(password: str, suffix: str) -> str:
    """Answer-file password encoding: base64(UTF-16LE(password + suffix)). Obfuscation, not encryption."""
    return base64.b64encode((password + suffix).encode("utf-16-le")).decode("ascii")


def _xml(v: str) -> str:
    return _xml_escape(v, {'"': "&quot;"})


def _windows_values(inp: UnattendedInput, os_match: OsMatch, uefi: bool, has_virtio: bool) -> Dict[str, str]:
    edition = next((e for e in os_match.windows_editions if e.get("id") == inp.windows_edition), None)
    if not edition:
        raise UnattendedError("No Windows edition is selected.")
    if "index" in edition:
        image_key, image_value = "/IMAGE/INDEX", str(int(edition["index"]))
    else:
        image_key, image_value = "/IMAGE/NAME", str(edition["name"])

    vdir = windows_virtio_dir(os_match.release)
    driver_paths = ""
    if has_virtio and vdir:
        n = 0
        lines = []
        for d in _DRIVER_DIRS:
            for letter in _DRIVE_LETTERS:
                n += 1
                lines.append(f'        <PathAndCredentials wcm:action="add" wcm:keyValue="{n}"><Path>{letter}:\\{d}\\{vdir}\\amd64</Path></PathAndCredentials>\n')
        driver_paths = "".join(lines)

    if uefi:
        disk = """        <Disk wcm:action="add">
          <DiskID>0</DiskID>
          <WillWipeDisk>true</WillWipeDisk>
          <CreatePartitions>
            <CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>260</Size></CreatePartition>
            <CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>
            <CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
          </CreatePartitions>
          <ModifyPartitions>
            <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
            <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID></ModifyPartition>
            <ModifyPartition wcm:action="add"><Order>3</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
          </ModifyPartitions>
        </Disk>"""
        install_partition = "3"
    else:
        disk = """        <Disk wcm:action="add">
          <DiskID>0</DiskID>
          <WillWipeDisk>true</WillWipeDisk>
          <CreatePartitions>
            <CreatePartition wcm:action="add"><Order>1</Order><Type>Primary</Type><Size>500</Size></CreatePartition>
            <CreatePartition wcm:action="add"><Order>2</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
          </CreatePartitions>
          <ModifyPartitions>
            <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>NTFS</Format><Label>System</Label><Active>true</Active></ModifyPartition>
            <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
          </ModifyPartitions>
        </Disk>"""
        install_partition = "2"

    run_sync = ""
    if os_match.release == "11":   # Windows 11 Setup refuses VMs without TPM 2.0 / Secure Boot / 4 GB unless told not to check
        cmds = [f"reg add HKLM\\SYSTEM\\Setup\\LabConfig /v {v} /t REG_DWORD /d 1 /f"
                for v in ("BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck")]
        run_sync = "      <RunSynchronous>\n" + "".join(
            f'        <RunSynchronousCommand wcm:action="add"><Order>{i}</Order><Path>{_xml(c)}</Path></RunSynchronousCommand>\n'
            for i, c in enumerate(cmds, 1)) + "      </RunSynchronous>"

    is_admin = inp.username.lower() == "administrator"
    local_accounts = ""
    if not is_admin:
        local_accounts = (
            "        <LocalAccounts>\n"
            '          <LocalAccount wcm:action="add">\n'
            f"            <Password><Value>{_win_secret(inp.password, 'Password')}</Value><PlainText>false</PlainText></Password>\n"
            f"            <Name>{_xml(inp.username)}</Name>\n"
            "            <Group>Administrators</Group>\n"
            f"            <DisplayName>{_xml(inp.username)}</DisplayName>\n"
            "          </LocalAccount>\n"
            "        </LocalAccounts>")

    # First sign-in: the guest agent (so Proxmox shows the VM's IPs) and virtio tools from whichever CD has them;
    # optionally Remote Desktop. Short commands only: CommandLine is capped at 1024 characters, no '&' or '%'.
    first = [
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"Get-PSDrive -PSProvider FileSystem | ForEach-Object "
        "{ foreach ($f in 'virtio-win-gt-x64.msi','guest-agent\\qemu-ga-x86_64.msi') { $m = Join-Path $_.Root $f; "
        "if (Test-Path $m) { Start-Process msiexec.exe -ArgumentList '/i',$m,'/qn','/norestart' -Wait } } }\"",
    ]
    if inp.rdp:
        first += [
            'reg add "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Terminal Server" /v fDenyTSConnections /t REG_DWORD /d 0 /f',
            'powershell.exe -NoProfile -Command "Enable-NetFirewallRule -Group \'@FirewallAPI.dll,-28752\'"',
        ]
    first_xml = "".join(
        '        <SynchronousCommand wcm:action="add">\n'
        f"          <Order>{i}</Order>\n"
        f"          <CommandLine>{_xml(c)}</CommandLine>\n"
        "        </SynchronousCommand>\n"
        for i, c in enumerate(first, 1)).rstrip("\n")

    ui_lang = inp.locale.split(".")[0].replace("_", "-")
    return {
        "UI_LANGUAGE": _xml(ui_lang),
        "INPUT_LOCALE": _xml(_WIN_KEYBOARD.get(inp.keyboard, ui_lang)),
        "DRIVER_PATHS": driver_paths,
        "RUN_SYNCHRONOUS": run_sync,
        "DISK_CONFIG": disk,
        "INSTALL_PARTITION": install_partition,
        "IMAGE_KEY": _xml(image_key),
        "IMAGE_VALUE": _xml(image_value),
        "PRODUCT_KEY": _xml(inp.product_key),
        "COMPUTER_NAME": _xml(windows_computer_name(inp.hostname)),
        "WIN_TIMEZONE": _xml(_WIN_TZ.get(inp.timezone, "UTC")),
        "ADMIN_PASSWORD_B64": _win_secret(inp.password, "AdministratorPassword"),
        "LOCAL_ACCOUNTS": local_accounts,
        "LOGON_USER": _xml("Administrator" if is_admin else inp.username),
        "LOGON_PASSWORD_B64": _win_secret(inp.password, "Password"),
        "FIRST_LOGON_COMMANDS": first_xml,
    }


# ── Plan ─────────────────────────────────────────────────────────────────────

@dataclass
class UnattendedPlan:
    installer: str
    delivery: str                                  # seed_iso | http
    hostname: str
    ostype: str
    seed_label: Optional[str] = None
    seed_files: Dict[str, bytes] = field(default_factory=dict)
    http_files: Dict[str, bytes] = field(default_factory=dict)
    http_token: Optional[str] = None
    boot_keys: List[str] = field(default_factory=list)   # QEMU key names; "wait:N" pauses N seconds
    boot_wait_s: float = 0
    needs_virtio: bool = False
    notes: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        """Safe to log: names and sizes only, never the file contents (they hold password hashes)."""
        return {"installer": self.installer, "delivery": self.delivery, "hostname": self.hostname,
                "seed_label": self.seed_label, "seed_files": {k: len(v) for k, v in self.seed_files.items()},
                "http_files": {k: len(v) for k, v in self.http_files.items()}, "boot_keys": len(self.boot_keys),
                "notes": self.notes}


def disk_device(bus: str) -> str:
    """The Linux name of the first disk on `bus` (VirtIO Block -> vda, everything else -> sda)."""
    return "vda" if bus == "virtio" else "sda"


def new_token() -> str:
    return secrets.token_hex(16)


def _kickstart_source(os_match: OsMatch) -> str:
    edition = os_match.edition or ""
    if any(e in edition for e in ("dvd", "minimal")):
        return "cdrom"
    if os_match.repo_metalink:
        return (f"url --metalink={os_match.repo_metalink}\n"
                f"repo --name=updates --metalink={os_match.repo_metalink.replace('repo=fedora-', 'repo=updates-released-f')}")
    if os_match.repo:
        lines = [f"url --url={os_match.repo}"]
        if os_match.appstream:
            lines.append(f"repo --name=appstream --baseurl={os_match.appstream}")
        return "\n".join(lines)
    raise UnattendedError(f"No package source is known for {os_match.name} ({edition or 'this'} ISO); use the DVD ISO.")


def plan_unattended(inp: UnattendedInput, os_match: OsMatch, *, uefi: bool, disk_bus: str,
                    http_base_url: Optional[str] = None, token: Optional[str] = None,
                    has_virtio: bool = False, nic_models: Optional[List[str]] = None) -> UnattendedPlan:
    """Render the answer file(s) and the boot keys for one VM. Raises UnattendedError on anything unusable."""
    if not os_match.unattended or not os_match.installer:
        raise UnattendedError(os_match.note or f"{os_match.name} has no unattended installer.")
    installer = os_match.installer
    info = installers_info().get(installer) or {}
    token = token or new_token()
    dev = disk_device(disk_bus)
    pw_hash = sha512_crypt(inp.password) if installer != "windows" else ""
    lang, country = inp.locale.split(".")[0].split("_")
    plan = UnattendedPlan(installer=installer, delivery=info.get("delivery", "seed_iso"), hostname=inp.hostname,
                          ostype=os_match.ostype, seed_label=info.get("seed_label"),
                          boot_wait_s=float(info.get("boot_wait_s") or 0))

    if installer == "preseed":
        if not http_base_url or not re.match(r"^https?://[A-Za-z0-9.:\[\]-]+$", http_base_url):
            raise UnattendedError("Debian's unattended install needs the server's URL as the VM sees it (AUTOINSTALL_BASE_URL).")
        late = ["in-target systemctl enable qemu-guest-agent || true"]
        if inp.ssh_keys:
            home = f"/target/home/{inp.username}"
            late += [f"mkdir -p {home}/.ssh"] + [f"echo '{k}' >> {home}/.ssh/authorized_keys" for k in inp.ssh_keys]
            late += [f"chmod 700 {home}/.ssh", f"chmod 600 {home}/.ssh/authorized_keys",
                     f"in-target chown -R {inp.username}:{inp.username} /home/{inp.username}/.ssh"]
        values = {"LOCALE": inp.locale, "LANGUAGE": lang, "COUNTRY": country, "KEYBOARD": inp.keyboard,
                  "HOSTNAME": inp.hostname, "DOMAIN": "localdomain", "USERNAME": inp.username,
                  "PASSWORD_HASH": pw_hash, "TIMEZONE": inp.timezone, "DISK_DEVICE": f"/dev/{dev}",
                  "LATE_COMMAND": "; ".join(late)}
        plan.http_files["preseed.cfg"] = render_template(load_template("debian/preseed.cfg"), values).encode("utf-8")
        plan.http_token = token
        url = f"{http_base_url.rstrip('/')}/autoinstall/s/{token}/preseed.cfg"
        args = f"auto=true priority=critical url={url} hostname={inp.hostname} domain=localdomain"
        if uefi:   # GRUB: open the command line and boot the installer kernel by hand
            plan.boot_keys = ["c", "wait:2"] + _line(f"linux /install.amd/vmlinuz {args} ---") \
                + _line("initrd /install.amd/initrd.gz") + _line("boot")
        else:      # isolinux: Esc leaves the menu for the boot: prompt; 'install' is the text-installer label
            plan.boot_keys = ["esc", "wait:2"] + _line(f"install {args}")
        plan.notes.append(f"The VM fetches {url}")

    elif installer == "autoinstall":
        values = {"LOCALE": inp.locale, "KEYBOARD": inp.keyboard, "TIMEZONE": inp.timezone,
                  "DISK_DEVICE": f"/dev/{dev}", "HOSTNAME": inp.hostname, "USERNAME": inp.username,
                  "PASSWORD_HASH": pw_hash, "SSH_ALLOW_PW": "false" if inp.ssh_keys else "true",
                  "SSH_KEYS_JSON": json.dumps(inp.ssh_keys)}
        plan.seed_files["user-data"] = render_template(load_template("ubuntu/user-data"), values).encode("utf-8")
        plan.seed_files["meta-data"] = f"instance-id: lpve-{token[:12]}\nlocal-hostname: {inp.hostname}\n".encode("utf-8")
        # GRUB serves BIOS and UEFI on 22.04+: boot the live kernel with 'autoinstall' so Subiquity doesn't ask.
        plan.boot_keys = ["c", "wait:2"] + _line("linux /casper/vmlinuz autoinstall ---") \
            + _line("initrd /casper/initrd") + _line("boot")

    elif installer == "kickstart":
        values = {"LOCALE": inp.locale, "KEYBOARD": inp.keyboard, "TIMEZONE": inp.timezone,
                  "INSTALL_SOURCE": _kickstart_source(os_match), "HOSTNAME": inp.hostname, "USERNAME": inp.username,
                  "PASSWORD_HASH": pw_hash, "DISK_NAME": dev,
                  "SSHKEY_LINE": "\n".join(f'sshkey --username={inp.username} "{k}"' for k in inp.ssh_keys)}
        plan.seed_files["ks.cfg"] = render_template(load_template("kickstart/ks.cfg"), values).encode("utf-8")

    elif installer == "windows":
        virtio_needed = disk_bus in ("scsi", "virtio")
        if virtio_needed and not has_virtio:
            raise UnattendedError("Windows Setup can't see a VirtIO disk without drivers. Put the virtio-win ISO on the "
                                  "node (it is attached automatically), or choose the SATA disk controller.")
        plan.needs_virtio = has_virtio
        if not has_virtio and any((m or "").lower() == "virtio" for m in (nic_models or [])):
            plan.notes.append("No virtio-win ISO on the node: the VirtIO network card has no driver until you install one.")
        if inp.timezone not in _WIN_TZ:
            plan.notes.append(f"Time zone {inp.timezone} has no Windows mapping here; UTC is used.")
        values = _windows_values(inp, os_match, uefi, has_virtio)
        plan.seed_files["autounattend.xml"] = render_template(load_template("windows/autounattend.xml"), values).encode("utf-8")
        # UEFI media ask "Press any key to boot from CD or DVD" for ~5 s. A SHORT burst only: a long one reaches
        # Setup, where Space can press Cancel (docs/iso-updates rationale, build #1041).
        plan.boot_keys = (["spc", "wait:1"] * 6) if uefi else []
    else:
        raise UnattendedError(f"Installer '{installer}' is not wired.")

    return plan
