"""macOS helpers (agent 2.7.0, docs/AGENTS_DESIGN.md §15).

Parsers for the output of macOS command-line tools (``sw_vers``, ``launchctl``, ``socketfilterfw``,
``softwareupdate``, ``fdesetup``, ``spctl``, ``csrutil``, ``dscl``, ``arp``, ``osascript``) and the argv builders for
them. The parsers are pure, so the tests run on any OS. Nothing here imports a macOS-only module at import time;
``pwd`` is imported where it's used.
"""

from __future__ import annotations

import datetime as dt
import os
import plistlib
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable

# ── tools (absolute paths: a LaunchDaemon's PATH is only /usr/bin:/bin:/usr/sbin:/sbin) ──

LAUNCHCTL = "/bin/launchctl"
SUDO = "/usr/bin/sudo"
SCREENCAPTURE = "/usr/sbin/screencapture"
OSASCRIPT = "/usr/bin/osascript"
SIPS = "/usr/bin/sips"
SOCKETFILTERFW = "/usr/libexec/ApplicationFirewall/socketfilterfw"
SOFTWAREUPDATE = "/usr/sbin/softwareupdate"
FDESETUP = "/usr/bin/fdesetup"
SPCTL = "/usr/sbin/spctl"
CSRUTIL = "/usr/bin/csrutil"
DSCL = "/usr/bin/dscl"
SYSCTL = "/usr/sbin/sysctl"
SYSTEM_PROFILER = "/usr/sbin/system_profiler"
SHUTDOWN = "/sbin/shutdown"
ARP = "/usr/sbin/arp"

INSTALL_HISTORY = Path("/Library/Receipts/InstallHistory.plist")
SOFTWARE_UPDATE_PREFS = Path("/Library/Preferences/com.apple.SoftwareUpdate.plist")
COMMERCE_PREFS = Path("/Library/Preferences/com.apple.commerce.plist")
XPROTECT_PLISTS = (
    Path("/Library/Apple/System/Library/CoreServices/XProtect.bundle/Contents/Info.plist"),
    Path("/System/Library/CoreServices/XProtect.bundle/Contents/Info.plist"),
)

MACOS_NAMES = {11: "Big Sur", 12: "Monterey", 13: "Ventura", 14: "Sonoma", 15: "Sequoia", 26: "Tahoe"}


def run(argv: list[str], timeout: float = 30, input_text: str | None = None) -> tuple[int, str, str]:
    """(returncode, stdout, stderr); -1 and the error text when the tool is missing or times out."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, input=input_text, check=False)
    except FileNotFoundError:
        return -1, "", f"{argv[0]} not found"
    except subprocess.TimeoutExpired:
        return -1, "", f"{os.path.basename(argv[0])} timed out after {timeout:g} s"
    except OSError as exc:
        return -1, "", str(exc)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


# ── host facts ──

def macos_name(version: str | None) -> str:
    """``"14.2.1"`` -> ``"macOS Sonoma 14.2.1"``; unknown majors keep the plain number."""
    version = (version or "").strip()
    if not version:
        return "macOS"
    try:
        major = int(version.split(".")[0])
    except ValueError:
        return f"macOS {version}"
    name = MACOS_NAMES.get(major)
    return f"macOS {name} {version}" if name else f"macOS {version}"


def sysctl(name: str, runner: Callable[..., tuple[int, str, str]] = run) -> str | None:
    rc, out, _ = runner([SYSCTL, "-n", name], timeout=10)
    value = out.strip()
    return value if rc == 0 and value else None


def parse_sw_vers(text: str) -> dict[str, str]:
    """``ProductName: macOS`` / ``ProductVersion: 14.2.1`` / ``BuildVersion: 23C71`` -> dict."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


def hardware_from_profiler(data: Any) -> dict[str, Any]:
    """The useful fields of ``system_profiler SPHardwareDataType -json``."""
    try:
        hw = data["SPHardwareDataType"][0]
    except (KeyError, IndexError, TypeError):
        return {}
    keys = {
        "machine_name": "model_name", "machine_model": "model_id", "chip_type": "chip", "cpu_type": "cpu",
        "physical_memory": "memory", "serial_number": "serial_number", "number_processors": "processors",
    }
    return {new: hw[old] for old, new in keys.items() if hw.get(old) not in (None, "")}


# ── the console user and running things in their GUI session ──

def console_user(stat: Callable[[str], Any] = os.stat, getpwuid: Callable[[int], Any] | None = None
                 ) -> tuple[str, int] | None:
    """(name, uid) of the user at the Mac's screen; None at the login window (owner root) or in Setup Assistant."""
    try:
        uid = stat("/dev/console").st_uid
    except OSError:
        return None
    if uid == 0:
        return None
    if getpwuid is None:
        import pwd

        getpwuid = pwd.getpwuid
    try:
        name = getpwuid(uid).pw_name
    except (KeyError, OSError):
        return None
    if not name or name in ("root", "_mbsetupuser", "loginwindow"):
        return None
    return name, uid


def asuser_argv(uid: int, user: str, argv: list[str]) -> list[str]:
    """Run ``argv`` as ``user`` inside their GUI (Aqua) session: the usual way for a root daemon to reach the desktop."""
    return [LAUNCHCTL, "asuser", str(int(uid)), SUDO, "-n", "-u", user, "--", *argv]


def screencapture_argv(path: str, monitor: int = 1) -> list[str]:
    """``-x`` no sound; ``-D n`` picks display n (1 = main). Monitor 0 ("all") falls back to the main display."""
    argv = [SCREENCAPTURE, "-x", "-t", "png"]
    if monitor > 1:
        argv += ["-D", str(monitor)]
    return argv + [path]


SCREEN_RECORDING_HINT = (
    "macOS needs Screen Recording permission for this: System Settings > Privacy & Security > Screen & System Audio "
    "Recording, add {exe} and turn it on, then restart the agent"
)


def screencapture_error(rc: int, stderr: str, exe: str) -> tuple[str, str]:
    """(error code, message) for a failed ``screencapture``."""
    text = (stderr or "").strip()
    low = text.lower()
    if "could not create image" in low or "not authorized" in low or "permission" in low:
        return "failed", f"screen capture was refused ({text or 'no image'}). " + SCREEN_RECORDING_HINT.format(exe=exe)
    if "no such display" in low or "invalid display" in low:
        return "bad_params", f"no such display: {text}"
    return "failed", f"screencapture failed (exit code {rc}){': ' + text if text else ''}"


def sips_resize_argv(src: str, dest: str, width: int) -> list[str]:
    return [SIPS, "--resampleWidth", str(width), src, "--out", dest]


# ── message.show (osascript display dialog) ──

DIALOG_SCRIPT = """on run argv
  set theTitle to item 1 of argv
  set theBody to item 2 of argv
  set theMode to item 3 of argv
  set theSecs to (item 4 of argv) as integer
  if theMode is "yesno" then
    set theButtons to {"No", "Yes"}
    set theDefault to "Yes"
  else
    set theButtons to {"OK"}
    set theDefault to "OK"
  end if
  activate
  with timeout of 86400 seconds
    if theSecs > 0 then
      set r to display dialog theBody with title theTitle buttons theButtons default button theDefault giving up after theSecs with icon note
    else
      set r to display dialog theBody with title theTitle buttons theButtons default button theDefault with icon note
    end if
  end timeout
  try
    if gave up of r then return "gave_up"
  end try
  return "button:" & (button returned of r)
end run"""


def dialog_argv(title: str, body: str, buttons: list[str], timeout_s: int) -> list[str]:
    """The text travels as osascript arguments, never inside the script: nothing to escape or inject."""
    mode = "yesno" if buttons == ["yes", "no"] else "ok"
    return [OSASCRIPT, "-e", DIALOG_SCRIPT, title, body, mode, str(int(timeout_s))]


def dialog_response(rc: int, stdout: str, stderr: str) -> str:
    """ok | yes | no | timeout | cancelled | no_user_session | failed."""
    out = (stdout or "").strip()
    if rc == 0:
        if out == "gave_up":
            return "timeout"
        if out.startswith("button:"):
            button = out[len("button:"):].strip().lower()
            if button in ("ok", "yes", "no"):
                return button
        return "closed"
    err = stderr or ""
    if "(-128)" in err:
        return "cancelled"
    if "(-1713)" in err or "No user interaction allowed" in err:
        return "no_user_session"
    return "failed"


# ── launchd (startup.list / startup.set) ──

_DISABLED_LINE = re.compile(r'"([^"]+)"\s*=>\s*(\w+)')
LABEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,255}$")
USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# location -> (folder, domain kind)
STARTUP_LOCATIONS = {
    "LaunchDaemons": ("/Library/LaunchDaemons", "system"),
    "LaunchAgents": ("/Library/LaunchAgents", "gui"),
    "LaunchAgents_User": ("Library/LaunchAgents", "gui"),  # under each home folder
}


def parse_print_disabled(text: str) -> dict[str, bool]:
    """``launchctl print-disabled <domain>`` -> {label: disabled}. macOS 13+ prints ``=> disabled``/``=> enabled``,
    older releases ``=> true``/``=> false``."""
    out: dict[str, bool] = {}
    for label, value in _DISABLED_LINE.findall(text or ""):
        value = value.lower()
        if value in ("disabled", "true"):
            out[label] = True
        elif value in ("enabled", "false"):
            out[label] = False
    return out


def plist_command(data: dict[str, Any]) -> str:
    args = data.get("ProgramArguments")
    if isinstance(args, list) and args and all(isinstance(a, str) for a in args):
        return shlex.join(args)
    program = data.get("Program")
    return program if isinstance(program, str) else ""


def startup_item(data: dict[str, Any], path: str, location: str, user: str | None,
                 overrides: dict[str, bool]) -> dict[str, Any] | None:
    """One launchd job as a ``startup.list`` item (the Windows shape). An override in the domain's disabled
    database wins over the plist's own ``Disabled`` key, as in launchd."""
    label = data.get("Label")
    if not isinstance(label, str) or not LABEL_RE.match(label):
        return None
    disabled = overrides.get(label)
    if disabled is None:
        disabled = bool(data.get("Disabled", False))
    item_id = f"{location}:{user}:{label}" if location == "LaunchAgents_User" else f"{location}:{label}"
    return {"id": item_id, "name": label, "command": plist_command(data)[:1024], "location": location,
            "user": user, "enabled": not disabled, "path": path,
            "run_at_load": bool(data.get("RunAtLoad", False)), "keep_alive": bool(data.get("KeepAlive", False))}


def parse_startup_id(item_id: str) -> tuple[str, str | None, str]:
    """``LaunchDaemons:<label>`` / ``LaunchAgents:<label>`` / ``LaunchAgents_User:<user>:<label>`` ->
    (location, user, label). Raises ValueError."""
    location, _, rest = (item_id or "").partition(":")
    if location not in STARTUP_LOCATIONS or not rest:
        raise ValueError("unknown startup item id")
    user: str | None = None
    if location == "LaunchAgents_User":
        user, _, rest = rest.partition(":")
        if not USER_RE.match(user or ""):
            raise ValueError("bad user in startup item id")
    if not LABEL_RE.match(rest):
        raise ValueError("bad label in startup item id")
    return location, user, rest


def launchctl_target(domain: str, label: str) -> str:
    return f"{domain}/{label}"


def read_plist(path: Path) -> dict[str, Any] | None:
    try:
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def plist_files(folder: Path, limit: int = 500) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.suffix == ".plist" and p.is_file())[:limit]
    except OSError:
        return []


# ── firewall (socketfilterfw) ──

_STATE = re.compile(r"state\s*=\s*(\d)", re.IGNORECASE)


def parse_onoff(text: str) -> bool | None:
    """One line of ``socketfilterfw --get…`` output -> True/False/None (the wording differs between releases)."""
    low = (text or "").strip().lower()
    if not low:
        return None
    m = _STATE.search(low)
    if m:
        return int(m.group(1)) > 0
    if re.search(r"\b(disabled|off)\b", low):
        return False
    if re.search(r"\b(enabled|on)\b", low) or "is set to block all" in low:
        return True
    return None


def parse_global_state(text: str) -> tuple[bool | None, bool]:
    """(enabled, block_all from state 2)."""
    m = _STATE.search(text or "")
    if m:
        state = int(m.group(1))
        return state > 0, state == 2
    return parse_onoff(text), False


def parse_allow_signed(text: str) -> tuple[bool | None, bool | None]:
    """(built-in signed software, downloaded signed software)."""
    built_in = downloaded = None
    for line in (text or "").splitlines():
        low = line.lower()
        if "built-in" in low or "builtin" in low:
            built_in = parse_onoff(line)
        elif "downloaded" in low:
            downloaded = parse_onoff(line)
    return built_in, downloaded


def firewall_state(runner: Callable[..., tuple[int, str, str]] = run) -> dict[str, Any]:
    """The application firewall as ``firewall.get`` reports it: one profile in the Windows shape, plus the macOS
    details. The app firewall filters incoming connections only, so outbound is always Allow."""
    rc, out, err = runner([SOCKETFILTERFW, "--getglobalstate"], timeout=15)
    if rc == -1:
        raise RuntimeError(err or "socketfilterfw is missing")
    enabled, state_block = parse_global_state(out)
    _, block_out, _ = runner([SOCKETFILTERFW, "--getblockall"], timeout=15)
    _, stealth_out, _ = runner([SOCKETFILTERFW, "--getstealthmode"], timeout=15)
    _, signed_out, _ = runner([SOCKETFILTERFW, "--getallowsigned"], timeout=15)
    block_all = parse_onoff(block_out)
    if block_all is None:
        block_all = state_block
    built_in, downloaded = parse_allow_signed(signed_out)
    return {
        "profiles": [{"name": "Application", "enabled": bool(enabled),
                      "inbound_default": "Block" if block_all else "Allow", "outbound_default": "Allow"}],
        "kind": "macos_application_firewall",
        "enabled": enabled,
        "block_all": bool(block_all),
        "stealth": parse_onoff(stealth_out),
        "allow_signed": built_in,
        "allow_signed_downloaded": downloaded,
    }


def firewall_set_argvs(params: dict[str, Any]) -> list[list[str]]:
    """``socketfilterfw`` calls for a ``firewall.set`` (validated params)."""
    onoff = lambda v: "on" if v else "off"  # noqa: E731
    calls: list[list[str]] = []
    if "enabled" in params:
        calls.append([SOCKETFILTERFW, "--setglobalstate", onoff(params["enabled"])])
    if "inbound" in params:
        calls.append([SOCKETFILTERFW, "--setblockall", onoff(params["inbound"] == "Block")])
    if "stealth" in params:
        calls.append([SOCKETFILTERFW, "--setstealthmode", onoff(params["stealth"])])
    return calls


# ── softwareupdate ──

_SU_LABEL = re.compile(r"^\s*\*\s*Label:\s*(.+?)\s*$")


def parse_softwareupdate_list(text: str) -> list[dict[str, Any]]:
    """``softwareupdate --list`` (macOS 10.15+ format) -> [{label, title, version, size, recommended, restart}]."""
    updates: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        m = _SU_LABEL.match(line)
        if m:
            current = {"label": m.group(1), "title": None, "version": None, "size": None,
                       "recommended": False, "restart": False}
            updates.append(current)
            continue
        if current is None or "Title:" not in line:
            continue
        details = line.strip()
        title = re.search(r"Title:\s*(.*?),\s*Version:", details)
        version = re.search(r"Version:\s*([^,]+)", details)
        size = re.search(r"Size:\s*(\d+)\s*(KiB|K|MiB|M)?", details)
        current["title"] = title.group(1).strip() if title else details.partition("Title:")[2].split(",")[0].strip()
        current["version"] = version.group(1).strip() if version else None
        if size:
            unit = (size.group(2) or "K").upper()
            current["size"] = int(size.group(1)) * (1024 * 1024 if unit.startswith("M") else 1024)
        current["recommended"] = bool(re.search(r"Recommended:\s*YES", details, re.IGNORECASE))
        current["restart"] = bool(re.search(r"Action:\s*restart", details, re.IGNORECASE))
    return updates


def softwareupdate_install_argv(labels: list[str], *, all_updates: bool = False, restart: bool = False) -> list[str]:
    argv = [SOFTWAREUPDATE, "--install"]
    if labels:
        argv += list(labels)
    else:
        argv.append("--all" if all_updates else "--recommended")
    if restart:
        argv.append("--restart")
    return argv


# ── security audit pieces ──

def parse_fdesetup(text: str) -> dict[str, Any]:
    """``fdesetup status``: "FileVault is On." / "FileVault is Off." / "Encryption in progress: …"."""
    first = (text or "").strip().splitlines()[0].strip() if (text or "").strip() else ""
    low = first.lower()
    if "filevault is on" in low or "encryption in progress" in low:
        enabled: bool | None = True
    elif "filevault is off" in low or "decryption in progress" in low:
        enabled = False
    else:
        enabled = None
    return {"enabled": enabled, "status": first or None}


def parse_spctl(text: str) -> bool | None:
    low = (text or "").lower()
    if "assessments enabled" in low:
        return True
    if "assessments disabled" in low:
        return False
    return None


def parse_csrutil(text: str) -> dict[str, Any]:
    """``csrutil status``: "System Integrity Protection status: enabled." (or a custom configuration)."""
    first = (text or "").strip().splitlines()[0].strip() if (text or "").strip() else ""
    m = re.search(r"status:\s*(\w+)", first, re.IGNORECASE)
    word = m.group(1).lower() if m else ""
    enabled = True if word == "enabled" else False if word == "disabled" else None
    if "custom configuration" in (text or "").lower():
        enabled = None
    return {"enabled": enabled, "status": first or None}


def parse_dscl_members(text: str) -> list[str]:
    """``dscl . -read /Groups/admin GroupMembership`` -> ["root", "gil"]."""
    for line in (text or "").splitlines():
        if line.startswith("GroupMembership:"):
            return line.split(":", 1)[1].split()
    return []


_CONFIG_DATA = re.compile(r"(ConfigData|XProtect|MRT|Gatekeeper|Rosetta|BridgeOS)", re.IGNORECASE)
_APPLE_UPDATERS = ("softwareupdated", "software update", "macos installer", "system preferences", "system settings")


def _iso(value: Any) -> str | None:
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return None


def last_updates(history: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """From ``/Library/Receipts/InstallHistory.plist``: the newest Apple update (``last_hotfix``, as on Windows)
    and the newest background security data update (XProtect, Gatekeeper and other ConfigData)."""
    last = last_data = None
    for entry in history or []:
        if not isinstance(entry, dict):
            continue
        process = str(entry.get("processName") or "").lower()
        if process not in _APPLE_UPDATERS:
            continue
        name = str(entry.get("displayName") or "").strip()
        ids = " ".join(str(x) for x in entry.get("packageIdentifiers") or [])
        when = entry.get("date")
        if not isinstance(when, dt.datetime):
            continue
        is_data = bool(_CONFIG_DATA.search(name) or _CONFIG_DATA.search(ids))
        if is_data:
            if last_data is None or when > last_data["date"]:
                last_data = {"name": name, "date": when}
        elif last is None or when > last["date"]:
            version = str(entry.get("displayVersion") or "").strip()
            last = {"name": f"{name} {version}".strip() if version and version not in name else name, "date": when}
    if last is None and last_data is None:
        return None
    out: dict[str, Any] = {"last_hotfix": last["name"] if last else None,
                           "installed_on": _iso(last["date"]) if last else None}
    if last_data is not None:
        out["security_data"] = {"name": last_data["name"], "installed_on": _iso(last_data["date"])}
    return out


AUTO_UPDATE_KEYS = {
    "AutomaticCheckEnabled": "check",
    "AutomaticDownload": "download",
    "AutomaticallyInstallMacOSUpdates": "install_macos_updates",
    "CriticalUpdateInstall": "install_security_responses",
    "ConfigDataInstall": "install_system_data_files",
}


def auto_updates(prefs: dict[str, Any] | None, commerce: dict[str, Any] | None) -> dict[str, Any]:
    """Software Update settings; None = not set (macOS then uses its default: on for all but macOS installs)."""
    prefs = prefs or {}
    out: dict[str, Any] = {new: (bool(prefs[old]) if old in prefs else None) for old, new in AUTO_UPDATE_KEYS.items()}
    commerce = commerce or {}
    out["install_app_store_updates"] = bool(commerce["AutoUpdate"]) if "AutoUpdate" in commerce else None
    return out


# ── net.scan ──

_BSD_ARP = re.compile(r"\((\d{1,3}(?:\.\d{1,3}){3})\)\s+at\s+([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5})\b")


def parse_arp_bsd(text: str) -> dict[str, str]:
    """``arp -an`` on macOS: ``? (10.0.0.1) at 0:11:22:3:44:55 on en0 ifscope [ethernet]``. macOS drops leading
    zeros in each octet, so the MAC is padded here; ``(incomplete)`` entries have no MAC and are skipped."""
    out: dict[str, str] = {}
    for ip, mac in _BSD_ARP.findall(text or ""):
        full = ":".join(part.zfill(2) for part in mac.lower().split(":"))
        if full not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
            out[ip] = full
    return out


# Interfaces whose MACs are noise for VM matching: AirDrop/AWDL, low-latency WLAN, VPN tunnels, the Wi-Fi hotspot,
# Thunderbolt bridge, and the internal ones.
_SKIP_IFACE = re.compile(r"^(lo|awdl|llw|utun|anpi|gif|stf|ap\d|bridge|vmenet|XHC|ipsec)")


def skip_interface(name: str) -> bool:
    return bool(_SKIP_IFACE.match(name or ""))


# ── disks ──

def skip_mount(mount: str, fstype: str) -> bool:
    """APFS shows the system's helper volumes as mounts (VM, Preboot, Update, xarts, …): keep ``/`` and the Data
    volume only, plus real external volumes."""
    if (fstype or "").lower() in ("devfs", "autofs", "nullfs"):
        return True
    if mount.startswith("/System/Volumes/") and mount != "/System/Volumes/Data":
        return True
    return mount.startswith("/private/var/vm") or mount == "/dev"
