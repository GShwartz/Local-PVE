"""
Integrations → Portainer tools host (pure: no I/O; imported by the offline check).

The app runs backend/helpers/tools-host/bootstrap.sh on a fresh Linux host, over SSH or through a Linux
agent's script.run, and records what it set up. This module:
  - validates the deploy form (bootstrap.sh's flags, per-tool logins, how to reach the host);
  - builds bootstrap.sh's argument list and the logins' environment;
  - builds the one bash script that is sent to the host: the tools bundle (tar.gz, base64) embedded in it,
    unpacked to a private temp dir, bootstrap.sh run from there, everything deleted at the end;
  - reads bootstrap.sh's "##LPVE-RESULT## {json}" line and the Ansible SSH public key from the log;
  - redacts the typed secrets from log lines (bootstrap never prints them; this is a second net).

Logins are never made up (the user's rule): every tool that is deployed needs its own user name and
password, typed for the run, never stored. DNS and the CA have no login.
"""
from __future__ import annotations

import ipaddress
import json
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

COMPONENTS: Tuple[str, ...] = ("dns", "acme", "silo", "ansible", "harbor")
# bootstrap.sh's default set; Harbor (about 4 GB of RAM) is opt-in (--with-harbor / --only).
DEFAULT_COMPONENTS: Tuple[str, ...] = ("dns", "acme", "silo", "ansible")
COMPONENT_LABELS = {"dns": "DNS (CoreDNS)", "acme": "Certificate authority (step-ca, ACME)",
                    "silo": "Silo (S3 storage)", "ansible": "Ansible (Semaphore, Gitea, ARA)",
                    "harbor": "Harbor (container registry)"}
# bootstrap.sh's own rules: silo and harbor need dns + acme, ansible needs acme (unless done on that host before).
NEEDS = {"silo": ("dns", "acme"), "ansible": ("acme",), "harbor": ("dns", "acme")}
MODES = ("deploy", "dry_run", "remove")
RESULT_PREFIX = "##LPVE-RESULT## "
SSH_KEY_MARKER = "SSH public key of 'ansible-ssh'"

DEFAULTS: Dict[str, Any] = {
    "host_ip": "", "domain": "home.lab", "lan": "", "forwarders": "1.1.1.1,8.8.8.8", "pve_ip": "",
    "records": [], "components": list(DEFAULT_COMPONENTS), "state_dir": "/opt/lpve-tools",
    "portainer_port": 9443, "portainer_bind_ip": "", "portainer_tag": "2.45.4",
    "ca_name": "Local-PVE Dev CA", "ca_port": 9000, "cert_lifetime": "2160h",
    "silo_api_port": 9100, "silo_console_port": 9101, "harbor_trivy": True,
    "install_docker": False, "install_deps": True,
}
# Harbor is fixed on 443: its certificate comes over TLS-ALPN-01, which the CA checks on 443.
FIXED_PORTS = {"ansible": (3000, 3001, 3002), "dns": (53,), "silo": (80,), "harbor": (443,)}

# Gitea refuses these user names (models/user reserved names); Semaphore + Gitea share the Ansible login.
GITEA_RESERVED = frozenset({
    "admin", "api", "assets", "attachments", "avatar", "avatars", "captcha", "commits", "debug", "error",
    "explore", "ghost", "gitea-actions", "issues", "login", "metrics", "milestones", "new", "notifications",
    "org", "pulls", "raw", "repo", "repo-avatars", "search", "ssh_info", "user", "v2",
})
LOGIN_TOOLS = ("portainer", "silo", "ansible", "harbor")
LOGIN_LABELS = {"portainer": "Portainer", "silo": "Silo", "ansible": "Ansible (Semaphore + Gitea)", "harbor": "Harbor"}
MIN_PASSWORD = {"portainer": 1, "silo": 8, "ansible": 1, "harbor": 8}
HARBOR_MAX_PASSWORD = 128

_USER_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_RECORD_NAME_RE = re.compile(r"^[a-z0-9.-]+$")
_DURATION_RE = re.compile(r"^([0-9]+(\.[0-9]+)?(ns|us|ms|s|m|h))+$")
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_STATE_DIR_RE = re.compile(r"^/[A-Za-z0-9._/-]{1,200}$")
_CA_NAME_RE = re.compile(r"^[A-Za-z0-9 ._()-]{1,64}$")
_AGENT_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
MAX_RECORDS = 64
MAX_KEY_CHARS = 32 * 1024


class FormError(ValueError):
    """A bad field: `field` names it for the form."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def _ipv4(value: Any, field: str, *, required: bool = False, allow_any: bool = False) -> str:
    v = (value or "").strip() if isinstance(value, str) else ""
    if not v:
        if required:
            raise FormError(field, "An IPv4 address is required")
        return ""
    if allow_any and v == "0.0.0.0":
        return v
    try:
        ip = ipaddress.IPv4Address(v)
    except ValueError:
        raise FormError(field, f"Not an IPv4 address: {v[:40]}")
    if ip.is_unspecified or ip.is_multicast:
        raise FormError(field, f"Not a usable address: {v}")
    return str(ip)


def _port(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise FormError(field, "Not a port")
    try:
        p = int(value)
    except (TypeError, ValueError):
        raise FormError(field, "Not a port")
    if not 1 <= p <= 65535:
        raise FormError(field, "A port is 1–65535")
    return p


def _text(value: Any, field: str, rx: "re.Pattern[str]", message: str, *, lower: bool = False) -> str:
    v = value.strip() if isinstance(value, str) else ""
    if lower:
        v = v.lower()
    if not rx.match(v):
        raise FormError(field, message)
    return v


def normalize_components(value: Any, already_done: Optional[List[str]] = None) -> List[str]:
    if not isinstance(value, list) or not value:
        raise FormError("components", "Pick at least one tool")
    bad = [c for c in value if c not in COMPONENTS]
    if bad:
        raise FormError("components", f"Unknown tool: {str(bad[0])[:20]}")
    comps = [c for c in COMPONENTS if c in value]
    have = set(comps) | set(already_done or [])
    for c in comps:
        missing = [n for n in NEEDS.get(c, ()) if n not in have]
        if missing:
            raise FormError("components", f"{COMPONENT_LABELS[c]} needs {', '.join(COMPONENT_LABELS[m] for m in missing)}")
    return comps


def validate_settings(body: Any, already_done: Optional[List[str]] = None) -> Dict[str, Any]:
    """bootstrap.sh's flags, checked the way the script checks them (so a mistake shows in the form, not
    minutes into a run). Returns the full settings dict (defaults filled in)."""
    b = body if isinstance(body, dict) else {}
    s: Dict[str, Any] = {}
    s["host_ip"] = _ipv4(b.get("host_ip"), "host_ip")
    s["domain"] = _text(b.get("domain") or DEFAULTS["domain"], "domain", _DOMAIN_RE,
                        "Not a domain name (like home.lab)", lower=True)
    lan = (b.get("lan") or "").strip() if isinstance(b.get("lan"), str) else ""
    if lan:
        try:
            net = ipaddress.IPv4Network(lan, strict=True)
        except ValueError:
            raise FormError("lan", "Not a network like 10.0.0.0/24")
        if net.prefixlen != 24:
            raise FormError("lan", "The LAN must be a /24 (the reverse zone is built for one /24)")
        lan = str(net)
    s["lan"] = lan
    fw_raw = b.get("forwarders") if b.get("forwarders") is not None else DEFAULTS["forwarders"]
    fws = [f for f in re.split(r"[,\s]+", fw_raw if isinstance(fw_raw, str) else "") if f]
    if not fws:
        raise FormError("forwarders", "Give at least one upstream DNS server")
    if len(fws) > 8:
        raise FormError("forwarders", "At most 8 upstream DNS servers")
    s["forwarders"] = ",".join(_ipv4(f, "forwarders", required=True) for f in fws)
    s["pve_ip"] = _ipv4(b.get("pve_ip"), "pve_ip")
    records = b.get("records") or []
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise FormError("records", f"Up to {MAX_RECORDS} records")
    out_records = []
    for r in records:
        if isinstance(r, dict):
            ip, name = r.get("ip"), r.get("name")
        elif isinstance(r, str):
            parts = r.split()
            ip, name = (parts + ["", ""])[:2] if len(parts) == 2 else ("", "")
        else:
            ip, name = "", ""
        ip = _ipv4(ip if isinstance(ip, str) else "", "records", required=True)
        name = name.strip().lower() if isinstance(name, str) else ""
        if not name or not _RECORD_NAME_RE.match(name) or len(name) > 253 or name.startswith((".", "-")):
            raise FormError("records", f"Not a DNS name: {str(name)[:40] or '(empty)'}")
        out_records.append({"ip": ip, "name": name})
    s["records"] = out_records
    s["components"] = normalize_components(b.get("components", DEFAULTS["components"]), already_done)
    s["state_dir"] = _text(b.get("state_dir") or DEFAULTS["state_dir"], "state_dir", _STATE_DIR_RE,
                           "An absolute path like /opt/lpve-tools").rstrip("/")
    if s["state_dir"] in ("", "/") or "/../" in s["state_dir"] + "/" or "/./" in s["state_dir"] + "/":
        raise FormError("state_dir", "An absolute path like /opt/lpve-tools (not /)")
    for k in ("portainer_port", "ca_port", "silo_api_port", "silo_console_port"):
        s[k] = _port(b.get(k) if b.get(k) not in (None, "") else DEFAULTS[k], k)
    s["portainer_bind_ip"] = _ipv4(b.get("portainer_bind_ip"), "portainer_bind_ip", allow_any=True)
    s["portainer_tag"] = _text(b.get("portainer_tag") or DEFAULTS["portainer_tag"], "portainer_tag", _TAG_RE,
                               "Not an image tag")
    s["ca_name"] = _text(b.get("ca_name") or DEFAULTS["ca_name"], "ca_name", _CA_NAME_RE,
                         "Letters, digits, spaces and . _ ( ) - only, up to 64")
    s["cert_lifetime"] = _text(b.get("cert_lifetime") or DEFAULTS["cert_lifetime"], "cert_lifetime", _DURATION_RE,
                               "A duration like 2160h (90 days)")
    s["harbor_trivy"] = bool(b.get("harbor_trivy", DEFAULTS["harbor_trivy"]))
    s["install_docker"] = bool(b.get("install_docker", DEFAULTS["install_docker"]))
    s["install_deps"] = bool(b.get("install_deps", DEFAULTS["install_deps"]))
    # Ports this run publishes must not collide with each other.
    used: Dict[int, str] = {s["portainer_port"]: "portainer_port"}
    mine = [("ca_port", "acme"), ("silo_api_port", "silo"), ("silo_console_port", "silo")]
    for k, comp in mine:
        if comp in s["components"]:
            if s[k] in used:
                raise FormError(k, f"Port {s[k]} is already used by {used[s[k]].replace('_', ' ')}")
            used[s[k]] = k
    for comp, ports in FIXED_PORTS.items():
        if comp in s["components"]:
            for p in ports:
                if p in used:
                    raise FormError(used[p], f"Port {p} is used by {COMPONENT_LABELS[comp]}")
    return s


def validate_logins(body: Any, components: List[str]) -> Dict[str, Dict[str, str]]:
    """Per tool (the user's choice): Portainer always; Silo / Ansible / Harbor when they are deployed. Typed for
    the run, never stored or logged."""
    b = body if isinstance(body, dict) else {}
    need = ["portainer"] + [t for t in ("silo", "ansible", "harbor") if t in components]
    out: Dict[str, Dict[str, str]] = {}
    for tool in need:
        entry = b.get(tool) if isinstance(b.get(tool), dict) else {}
        user = entry.get("username").strip() if isinstance(entry.get("username"), str) else ""
        pw = entry.get("password") if isinstance(entry.get("password"), str) else ""
        label = LOGIN_LABELS[tool]
        if not _USER_RE.match(user):
            raise FormError(f"logins.{tool}.username", f"{label} user: 3–64 letters, digits, . _ -")
        if tool == "ansible" and user.lower() in GITEA_RESERVED:
            raise FormError(f"logins.{tool}.username", f"Gitea refuses the user name “{user}”: pick another one")
        if not pw:
            raise FormError(f"logins.{tool}.password", f"{label} password is required")
        if len(pw) < MIN_PASSWORD[tool]:
            raise FormError(f"logins.{tool}.password", f"{label} needs a password of {MIN_PASSWORD[tool]}+ characters")
        if len(pw) > 256 or any(c in pw for c in "\n\r\x00"):
            raise FormError(f"logins.{tool}.password", f"{label} password: up to 256 characters, no line breaks")
        if tool == "harbor":
            problem = harbor_password_problem(pw)
            if problem:
                raise FormError(f"logins.{tool}.password", problem)
        out[tool] = {"username": user, "password": pw}
    return out


def harbor_password_problem(pw: str) -> Optional[str]:
    """Harbor's rule for local users (deploy-harbor.py checks the same): 8-128 characters with an upper-case
    letter, a lower-case letter and a digit."""
    if not MIN_PASSWORD["harbor"] <= len(pw) <= HARBOR_MAX_PASSWORD:
        return f"Harbor needs {MIN_PASSWORD['harbor']}–{HARBOR_MAX_PASSWORD} characters"
    if not (re.search(r"[A-Z]", pw) and re.search(r"[a-z]", pw) and re.search(r"[0-9]", pw)):
        return "Harbor needs an upper-case letter, a lower-case letter and a digit"
    return None


def validate_access(body: Any) -> Dict[str, Any]:
    """How the backend reaches the host: SSH (credentials typed per run) or an enrolled Linux agent."""
    b = body if isinstance(body, dict) else {}
    kind = b.get("kind")
    if kind == "agent":
        aid = b.get("agent_id") if isinstance(b.get("agent_id"), str) else ""
        if not _AGENT_ID_RE.match(aid.strip()):
            raise FormError("access.agent_id", "Pick an agent")
        return {"kind": "agent", "agent_id": aid.strip().lower()}
    if kind != "ssh":
        raise FormError("access.kind", "Pick SSH or an agent")
    host = b.get("host").strip() if isinstance(b.get("host"), str) else ""
    if not host:
        raise FormError("access.host", "The host's address is required")
    try:
        host = str(ipaddress.IPv4Address(host))
    except ValueError:
        if not _HOSTNAME_RE.match(host):
            raise FormError("access.host", "Not an IPv4 address or host name")
    port = _port(b.get("port") if b.get("port") not in (None, "") else 22, "access.port")
    user = b.get("username").strip() if isinstance(b.get("username"), str) else ""
    if not user or len(user) > 64 or not re.match(r"^[A-Za-z0-9._][A-Za-z0-9._-]*$", user):
        raise FormError("access.username", "An SSH user name is required")

    def secret(name: str, limit: int) -> Optional[str]:
        v = b.get(name)
        if v in (None, ""):
            return None
        if not isinstance(v, str) or len(v) > limit or "\x00" in v:
            raise FormError(f"access.{name}", "Invalid value")
        return v

    password, key, passphrase = secret("password", 1024), secret("private_key", MAX_KEY_CHARS), secret("passphrase", 1024)
    sudo_password = secret("sudo_password", 1024)
    if password is None and key is None:
        raise FormError("access.password", "Give the SSH password or a private key")
    if sudo_password is not None and any(c in sudo_password for c in "\n\r"):
        raise FormError("access.sudo_password", "No line breaks")
    return {"kind": "ssh", "host": host, "port": port, "username": user, "password": password,
            "private_key": key, "passphrase": passphrase,
            # sudo's password: its own, else the SSH password (a key-only login with password-sudo needs it)
            "sudo_password": sudo_password if sudo_password is not None else password}


def public_access(access: Dict[str, Any], agent_name: Optional[str] = None) -> Dict[str, Any]:
    """What may be stored and shown: never a password, key or passphrase."""
    if access.get("kind") == "agent":
        return {"kind": "agent", "agent_id": access.get("agent_id"), "agent_name": agent_name}
    return {"kind": "ssh", "host": access.get("host"), "port": access.get("port"), "username": access.get("username"),
            "auth": "key" if access.get("private_key") else "password"}


def secrets_of(access: Dict[str, Any], logins: Dict[str, Dict[str, str]]) -> List[str]:
    out = [access.get(k) for k in ("password", "passphrase", "sudo_password")]
    out += [v.get("password") for v in logins.values()]
    return sorted({s for s in out if isinstance(s, str) and len(s) >= 3}, key=len, reverse=True)


def redact(text: str, secrets: List[str]) -> str:
    for s in secrets:
        if s and s in text:
            text = text.replace(s, "••••••")
    return text


def bootstrap_args(mode: str, settings: Optional[Dict[str, Any]], *, purge: bool = False,
                   state_dir: Optional[str] = None) -> List[str]:
    """bootstrap.sh's arguments. remove: only --state-dir (a changed setting would be refused on a re-run,
    and --remove reads the saved ones)."""
    if mode not in MODES:
        raise ValueError(mode)
    if mode == "remove":
        args = ["--remove", "--yes", "--state-dir", state_dir or (settings or {}).get("state_dir") or DEFAULTS["state_dir"]]
        if purge:
            args.append("--purge")
        return args
    s = settings or {}
    args: List[str] = []
    for flag, key in (("--host-ip", "host_ip"), ("--domain", "domain"), ("--lan", "lan"),
                      ("--forwarders", "forwarders"), ("--pve-ip", "pve_ip"), ("--state-dir", "state_dir"),
                      ("--portainer-port", "portainer_port"), ("--portainer-bind-ip", "portainer_bind_ip"),
                      ("--portainer-tag", "portainer_tag"), ("--ca-name", "ca_name"), ("--ca-port", "ca_port"),
                      ("--cert-lifetime", "cert_lifetime"), ("--silo-api-port", "silo_api_port"),
                      ("--silo-console-port", "silo_console_port")):
        v = s.get(key)
        if v not in (None, ""):
            args += [flag, str(v)]
    for r in s.get("records") or []:
        args += ["--record", f"{r['ip']} {r['name']}"]
    comps = s.get("components") or list(DEFAULT_COMPONENTS)
    if list(comps) == list(DEFAULT_COMPONENTS) + ["harbor"]:
        args.append("--with-harbor")
    elif list(comps) != list(DEFAULT_COMPONENTS):
        args += ["--only", ",".join(comps)]
    if "harbor" in comps and not s.get("harbor_trivy", True):
        args.append("--no-trivy")
    if s.get("install_docker"):
        args.append("--install-docker")
    if not s.get("install_deps", True):
        args.append("--no-install-deps")
    if mode == "dry_run":
        args.append("--dry-run")
    return args


def login_env(logins: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if "portainer" in logins:
        env["LPVE_ADMIN_USER"] = logins["portainer"]["username"]
        env["LPVE_ADMIN_PASSWORD"] = logins["portainer"]["password"]
    if "silo" in logins:
        env["SILO_ROOT_USER"] = logins["silo"]["username"]
        env["SILO_ROOT_PASSWORD"] = logins["silo"]["password"]
    if "ansible" in logins:
        env["ANSIBLE_ADMIN_USER"] = logins["ansible"]["username"]
        env["ANSIBLE_ADMIN_PASSWORD"] = logins["ansible"]["password"]
    if "harbor" in logins:
        env["HARBOR_ADMIN_USER"] = logins["harbor"]["username"]
        env["HARBOR_ADMIN_PASSWORD"] = logins["harbor"]["password"]
    return env


def _wrap(b64: str, width: int = 76) -> str:
    return "\n".join(b64[i:i + width] for i in range(0, len(b64), width))


def run_script(bundle_b64: str, bundle_sha: str, env: Dict[str, str], args: List[str]) -> str:
    """The bash script sent to the host. Everything is inside a function, so bash parses the whole script
    before running any of it (needed with `bash -s`, where the script is stdin); bootstrap.sh gets
    </dev/null so nothing it starts can read the rest. With an argument (the uploaded copy on the sudo
    path), the script deletes that file as soon as it has started. The bundle is unpacked to a 0700 temp
    dir, removed on exit. The logins are exported, never on a command line."""
    exports = "".join(f"  export {k}={shlex.quote(v)}\n" for k, v in env.items())
    argv = " ".join(shlex.quote(a) for a in args)
    return (
        "#!/usr/bin/env bash\n"
        "# Local-PVE Integrations: sets up a tools host with bootstrap.sh (embedded below).\n"
        "# Generated for one run. It holds the logins you typed: it is never kept.\n"
        "lpve_tools_main() {\n"
        "  set -Eeuo pipefail\n"
        "  umask 077\n"
        "  if [[ -n \"${1:-}\" && \"$1\" == */lpve-tools-run.* ]]; then rm -f -- \"$1\"; fi\n"
        "  for t in base64 tar gzip mktemp; do\n"
        "    command -v \"$t\" >/dev/null || { echo \"error: $t is missing on this host\" >&2; exit 127; }\n"
        "  done\n"
        # global, not local: the EXIT trap runs after the function has returned
        "  LPVE_W=\"$(mktemp -d \"${TMPDIR:-/tmp}/lpve-tools.XXXXXX\")\"\n"
        "  trap 'rm -rf \"${LPVE_W:-/nonexistent}\"' EXIT\n"
        "  base64 -d >\"$LPVE_W/bundle.tgz\" <<'LPVE_BUNDLE_END'\n"
        f"{_wrap(bundle_b64)}\n"
        "LPVE_BUNDLE_END\n"
        "  tar -xzf \"$LPVE_W/bundle.tgz\" -C \"$LPVE_W\"\n"
        "  rm -f \"$LPVE_W/bundle.tgz\"\n"
        f"{exports}"
        f"  echo \"==> Local-PVE: running bootstrap.sh (tools bundle {bundle_sha[:12]}) as $(id -un) on $(hostname)\"\n"
        f"  bash \"$LPVE_W/bootstrap.sh\" {argv} </dev/null\n"
        "}\n"
        "lpve_tools_main \"$@\"\n"
        "exit $?\n"  # with `bash -s`, never read on past the script
    )


SUDO_STAGE_CMD = ('umask 077 && f="$(mktemp "${TMPDIR:-/tmp}/lpve-tools-run.XXXXXX")" && cat >"$f" '
                  '&& printf "%s" "$f"')


def sudo_run_cmd(path: str, with_password: bool) -> str:
    """Run the staged script as root. With a password: sudo -S reads it from stdin (no prompt text);
    without: sudo -n fails at once instead of waiting for one."""
    q = shlex.quote(path)
    return f"sudo {'-S -p ' + shlex.quote('') if with_password else '-n'} -- bash {q} {q}"


def parse_result(line: str) -> Optional[Dict[str, Any]]:
    """bootstrap.sh's '##LPVE-RESULT## {json}' line -> dict (only known, plain fields)."""
    if not line.startswith(RESULT_PREFIX):
        return None
    try:
        data = json.loads(line[len(RESULT_PREFIX):])
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("kind") not in ("deploy", "dry_run", "remove"):
        return None

    def s(k: str, limit: int = 255) -> str:
        v = data.get(k)
        return v[:limit] if isinstance(v, str) else ""

    def lst(k: str) -> List[str]:
        v = data.get(k)
        return [c for c in v if c in COMPONENTS] if isinstance(v, list) else []

    def port(v: Any) -> Optional[int]:
        try:
            p = int(v)
        except (TypeError, ValueError):
            return None
        return p if 1 <= p <= 65535 else None

    ports = data.get("ports") if isinstance(data.get("ports"), dict) else {}
    users = data.get("users") if isinstance(data.get("users"), dict) else {}
    pem = s("ca_root_pem", 8192)
    return {
        "kind": data["kind"], "host_ip": s("host_ip", 64), "domain": s("domain"), "lan": s("lan", 64),
        "pve_ip": s("pve_ip", 64), "state_dir": s("state_dir"),
        "components": lst("components"), "done": lst("done"),
        "portainer_url": s("portainer_url"),
        "ports": {k: port(ports.get(k)) for k in ("portainer", "ca", "silo_api", "silo_console", "harbor")},
        "ca_fingerprint": s("ca_fingerprint", 64) if re.fullmatch(r"[0-9a-f]{64}", s("ca_fingerprint", 64)) else "",
        "ca_root_pem": pem if pem.startswith("-----BEGIN CERTIFICATE-----") else "",
        "users": {k: (users.get(k) if isinstance(users.get(k), str) else "")[:64] for k in LOGIN_TOOLS},
        "purged": bool(data.get("purged")), "bootstrapped": bool(data.get("bootstrapped")),
    }


def find_ssh_pubkey(lines: List[str]) -> Optional[str]:
    """deploy-ansible.py prints the 'ansible-ssh' public key (made once) under SSH_KEY_MARKER."""
    for i, line in enumerate(lines):
        if SSH_KEY_MARKER in line:
            for nxt in lines[i + 1:i + 3]:
                m = re.search(r"(ssh-(ed25519|rsa)|ecdsa-sha2-nistp\d+) [A-Za-z0-9+/=]+( [^\s]+)?", nxt)
                if m:
                    return m.group(0)[:2048]
    return None


def links(info: Dict[str, Any]) -> List[Dict[str, str]]:
    """The web pages of a deployed host, from its result (done components only)."""
    host = info.get("host_ip") or ""
    if not host:
        return []
    done = set(info.get("done") or [])
    ports = info.get("ports") or {}
    out = []
    if info.get("portainer_url") or ports.get("portainer"):
        out.append({"id": "portainer", "label": "Portainer", "url": f"https://{host}:{ports.get('portainer') or 9443}"})
    if "acme" in done:
        out.append({"id": "acme", "label": "ACME directory",
                    "url": f"https://{host}:{ports.get('ca') or 9000}/acme/acme/directory"})
    if "silo" in done:
        out.append({"id": "silo", "label": "Silo console", "url": f"https://{host}:{ports.get('silo_console') or 9101}"})
        out.append({"id": "silo-api", "label": "Silo S3 API",
                    "url": f"https://silo.{info.get('domain') or 'home.lab'}:{ports.get('silo_api') or 9100}"})
    if "ansible" in done:
        out.append({"id": "semaphore", "label": "Semaphore", "url": f"http://{host}:3000"})
        out.append({"id": "gitea", "label": "Gitea", "url": f"http://{host}:3001"})
        out.append({"id": "ara", "label": "ARA", "url": f"http://{host}:3002"})
    if "harbor" in done:
        port = ports.get("harbor") or 443
        out.append({"id": "harbor", "label": "Harbor",
                    "url": f"https://harbor.{info.get('domain') or 'home.lab'}" + ("" if port == 443 else f":{port}")})
    return out


def settings_from_result(settings: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """The settings to show for the next run of this host: the host's saved values win (bootstrap.sh
    refuses a change), components = what is done there now."""
    s = dict(settings or {})
    for k in ("host_ip", "domain", "lan", "pve_ip", "state_dir"):
        if info.get(k):
            s[k] = info[k]
    ports = info.get("ports") or {}
    for k, pk in (("portainer_port", "portainer"), ("ca_port", "ca"), ("silo_api_port", "silo_api"),
                  ("silo_console_port", "silo_console")):
        if ports.get(pk):
            s[k] = ports[pk]
    if info.get("done"):
        s["components"] = [c for c in COMPONENTS if c in info["done"]]
    return s
