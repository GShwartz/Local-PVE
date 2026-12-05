#!/bin/bash
# Installs the Local-PVE agent on macOS as a root LaunchDaemon (agent 2.7.0+).
#
#   sudo bash install-macos.sh --server http://10.0.0.5:8000 --token <token>
#   sudo bash install-macos.sh --uninstall
#
# Options:
#   --source DIR       use a local agent folder (lpve_agent/ + requirements.txt) instead of downloading the package
#   --python PATH      the Python 3.11+ to build the venv from (default: the newest one found)
#   --no-verify-tls    accept a self-signed https certificate
#   --insecure         allow plain http:// to a public address
#
# Steps: find Python 3.11+ (python.org or Homebrew; macOS's own /usr/bin/python3 is 3.9), enroll with the token
# (POST /agents/enroll), download the package with the new credentials and check its sha256
# (GET /agents/package/info), create /usr/local/lpve-agent/{venv,app}, write
# "/Library/Application Support/LocalPVE-Agent/config.json" (0600 root), install + start the LaunchDaemon
# /Library/LaunchDaemons/com.localpve.agent.plist.
set -euo pipefail

INSTALL_ROOT=/usr/local/lpve-agent
CONFIG_DIR="/Library/Application Support/LocalPVE-Agent"
LOG_DIR=/Library/Logs/LocalPVE-Agent
LABEL=com.localpve.agent
PLIST="/Library/LaunchDaemons/$LABEL.plist"

SERVER="" TOKEN="" SOURCE="" PYTHON="" VERIFY_TLS=1 INSECURE=0 UNINSTALL=0
while [ $# -gt 0 ]; do
    case "$1" in
        --server) SERVER="${2:-}"; shift 2 ;;
        --token) TOKEN="${2:-}"; shift 2 ;;
        --source) SOURCE="${2:-}"; shift 2 ;;
        --python) PYTHON="${2:-}"; shift 2 ;;
        --no-verify-tls) VERIFY_TLS=0; shift ;;
        --insecure) INSECURE=1; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

step() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "this installer is for macOS (use install-linux.sh on Linux)"
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"

if [ "$UNINSTALL" -eq 1 ]; then
    launchctl bootout "system/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    rm -rf "$INSTALL_ROOT" "$CONFIG_DIR" "$LOG_DIR"
    echo "Local-PVE agent removed. (Revoke or delete the agent in Local-PVE as well.)"
    echo "If you granted it Screen Recording, remove that entry in System Settings > Privacy & Security too."
    exit 0
fi

[ -n "$SERVER" ] || die "--server is required"
[ -n "$TOKEN" ] || die "--token is required"
SERVER="${SERVER%/}"
case "$SERVER" in http://*|https://*) ;; *) die "--server must look like http://10.0.0.5:8000" ;; esac

py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; }

step "Looking for Python 3.11+"
if [ -n "$PYTHON" ]; then
    py_ok "$PYTHON" || die "$PYTHON is not Python 3.11 or newer"
else
    for ver in 3.14 3.13 3.12 3.11; do
        for cand in "/Library/Frameworks/Python.framework/Versions/$ver/bin/python$ver" \
                    "/opt/homebrew/opt/python@$ver/bin/python$ver" "/usr/local/opt/python@$ver/bin/python$ver" \
                    "/opt/homebrew/bin/python$ver" "/usr/local/bin/python$ver"; do
            if [ -x "$cand" ] && py_ok "$cand"; then PYTHON="$cand"; break 2; fi
        done
    done
    # /usr/bin/python3 is Apple's 3.9 (and, without the Command Line Tools, a stub that opens an install dialog):
    # only try a python3 that is somewhere else.
    if [ -z "$PYTHON" ] && command -v python3 >/dev/null 2>&1 && [ "$(command -v python3)" != /usr/bin/python3 ] \
            && py_ok python3; then
        PYTHON="$(command -v python3)"
    fi
fi
[ -n "$PYTHON" ] || die "Python 3.11+ not found. Install it from https://www.python.org/downloads/macos/ (or: brew install python@3.12) and re-run, or pass --python PATH"
"$PYTHON" -c 'import ensurepip, venv' >/dev/null 2>&1 || die "$PYTHON has no venv module"
echo "    $PYTHON"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Enrollment and download are done in Python (no curl/jq parsing). Values travel in the environment, never in the
# script text, and the secret is only ever written to the 0600 config.
step "Enrolling with $SERVER"
LPVE_SERVER="$SERVER" LPVE_TOKEN="$TOKEN" LPVE_VERIFY_TLS="$VERIFY_TLS" LPVE_INSECURE="$INSECURE" \
LPVE_WORK="$WORK" LPVE_DOWNLOAD="$([ -z "$SOURCE" ] && echo 1 || echo 0)" "$PYTHON" - <<'PY'
import hashlib, json, os, re, socket, ssl, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

server = os.environ["LPVE_SERVER"]
work = Path(os.environ["LPVE_WORK"])
ctx = None
if server.startswith("https://") and os.environ["LPVE_VERIFY_TLS"] != "1":
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

def macs():
    # Hardware ports only (en*); AirDrop, VPN tunnels and bridges carry MACs that mean nothing for VM matching.
    out, iface = [], ""
    text = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True).stdout
    for line in text.splitlines():
        if line and not line[0].isspace():
            iface = line.split(":", 1)[0]
        m = re.match(r"\s+ether ([0-9a-f:]{17})", line)
        if m and iface.startswith("en") and m.group(1) not in out and m.group(1) != "00:00:00:00:00:00":
            out.append(m.group(1))
    return out

def call(path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(server + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120, context=ctx) as resp:
        return resp.read()

try:
    reply = json.loads(call("/agents/enroll", {"token": os.environ["LPVE_TOKEN"], "hostname": socket.gethostname(),
                                               "os": "macos", "macs": macs()}))
except urllib.error.HTTPError as exc:
    if exc.code == 401:
        sys.exit("error: the enrollment token was rejected (wrong, expired or used up)")
    if exc.code == 400:
        sys.exit("error: the server refused os=macos: update the Local-PVE backend first")
    sys.exit(f"error: enrollment failed: HTTP {exc.code}")
except OSError as exc:
    sys.exit(f"error: cannot reach {server}: {exc}")
agent_id, secret = reply.get("agent_id"), reply.get("agent_secret")
if not agent_id or not secret:
    sys.exit("error: unexpected enrollment reply")
print(f"    agent id {agent_id}")

old = os.umask(0o077)
(work / "config.json").write_text(json.dumps({
    "server_url": server, "agent_id": agent_id, "agent_secret": secret,
    "verify_tls": os.environ["LPVE_VERIFY_TLS"] == "1", "insecure": os.environ["LPVE_INSECURE"] == "1",
}, indent=2))
os.umask(old)

if os.environ["LPVE_DOWNLOAD"] == "1":
    auth = {"Authorization": f"Bearer {agent_id}.{secret}"}
    info = json.loads(call("/agents/package/info", headers=auth))
    blob = call("/agents/package", headers=auth)
    if hashlib.sha256(blob).hexdigest() != str(info.get("sha256", "")).lower():
        sys.exit("error: package sha256 mismatch: refusing to install")
    (work / "package.zip").write_bytes(blob)
    print(f"    package version {info.get('version')}")
PY

if launchctl print "system/$LABEL" >/dev/null 2>&1; then
    step "Stopping $LABEL"
    launchctl bootout "system/$LABEL" 2>/dev/null || true
fi
mkdir -p "$INSTALL_ROOT"
STAGING="$INSTALL_ROOT/app.new"
rm -rf "$STAGING"
mkdir -p "$STAGING"
if [ -n "$SOURCE" ]; then
    step "Copying the agent from $SOURCE"
    [ -f "$SOURCE/lpve_agent/__init__.py" ] || die "$SOURCE has no lpve_agent package"
    cp -R "$SOURCE/lpve_agent" "$SOURCE/requirements.txt" "$STAGING/"
    find "$STAGING" -name __pycache__ -type d -prune -exec rm -rf {} +
else
    step "Unpacking the agent package"
    "$PYTHON" -c 'import sys, zipfile
zf = zipfile.ZipFile(sys.argv[1])
for n in zf.namelist():
    if n.startswith("/") or ".." in n.replace("\\", "/").split("/"):
        sys.exit("error: unsafe path in package: " + n)
zf.extractall(sys.argv[2])' "$WORK/package.zip" "$STAGING"
fi
rm -rf "$INSTALL_ROOT/app"
mv "$STAGING" "$INSTALL_ROOT/app"

step "Creating the virtual environment"
[ -x "$INSTALL_ROOT/venv/bin/python" ] || "$PYTHON" -m venv "$INSTALL_ROOT/venv"
"$INSTALL_ROOT/venv/bin/python" -m pip install --disable-pip-version-check --no-input --quiet \
    -r "$INSTALL_ROOT/app/requirements.txt"
SITE="$("$INSTALL_ROOT/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
echo "$INSTALL_ROOT/app" > "$SITE/lpve_agent.pth"
chown -R root:wheel "$INSTALL_ROOT"
chmod -R go-w "$INSTALL_ROOT"

step "Writing $CONFIG_DIR/config.json"
install -d -m 0700 -o root -g wheel "$CONFIG_DIR"
install -m 0600 -o root -g wheel "$WORK/config.json" "$CONFIG_DIR/config.json"
install -d -m 0755 -o root -g wheel "$LOG_DIR"

step "Installing and starting $LABEL"
"$INSTALL_ROOT/venv/bin/python" -m lpve_agent install-service
"$INSTALL_ROOT/venv/bin/python" -m lpve_agent status
REAL_PY="$("$INSTALL_ROOT/venv/bin/python" -c 'import os, sys; print(os.path.realpath(sys.executable))')"
echo
echo "Done. Log: $LOG_DIR/agent.log (Console.app > Log Reports)"
echo "Screenshots need Screen Recording permission: System Settings > Privacy & Security > Screen & System Audio"
echo "Recording > + > Cmd+Shift+G > $REAL_PY, turn it on, then: sudo launchctl kickstart -k system/$LABEL"
