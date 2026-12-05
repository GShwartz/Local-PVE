#!/usr/bin/env bash
# Installs the Local-PVE agent as a systemd service (runs as root).
#
#   sudo bash install-linux.sh --server http://10.0.0.5:8000 --token <token>
#   sudo bash install-linux.sh --uninstall
#
# Options:
#   --source DIR       use a local agent folder (lpve_agent/ + requirements.txt) instead of downloading the package
#   --no-verify-tls    accept a self-signed https certificate
#   --insecure         allow plain http:// to a public address
#
# Steps: find python3 >= 3.11 (+ venv), enroll with the token (POST /agents/enroll), download the package with the
# new credentials and check its sha256 (GET /agents/package/info), create /opt/lpve-agent/{venv,app},
# write /etc/lpve-agent/config.json (0600 root), install + start lpve-agent.service.
set -euo pipefail

INSTALL_ROOT=/opt/lpve-agent
CONFIG_DIR=/etc/lpve-agent
UNIT=lpve-agent.service

SERVER="" TOKEN="" SOURCE="" VERIFY_TLS=1 INSECURE=0 UNINSTALL=0
while [ $# -gt 0 ]; do
    case "$1" in
        --server) SERVER="${2:-}"; shift 2 ;;
        --token) TOKEN="${2:-}"; shift 2 ;;
        --source) SOURCE="${2:-}"; shift 2 ;;
        --no-verify-tls) VERIFY_TLS=0; shift ;;
        --insecure) INSECURE=1; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

step() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"

if [ "$UNINSTALL" -eq 1 ]; then
    if [ -x "$INSTALL_ROOT/venv/bin/python" ]; then
        "$INSTALL_ROOT/venv/bin/python" -m lpve_agent uninstall-service || true
    else
        systemctl disable --now "$UNIT" 2>/dev/null || true
        rm -f "/etc/systemd/system/$UNIT"
        systemctl daemon-reload || true
    fi
    rm -rf "$INSTALL_ROOT" "$CONFIG_DIR"
    rm -f /var/log/lpve-agent.log /var/log/lpve-agent.log.[0-9]*
    echo "Local-PVE agent removed. (Revoke or delete the agent in Local-PVE as well.)"
    exit 0
fi

[ -n "$SERVER" ] || die "--server is required"
[ -n "$TOKEN" ] || die "--token is required"
SERVER="${SERVER%/}"
case "$SERVER" in http://*|https://*) ;; *) die "--server must look like http://10.0.0.5:8000" ;; esac

step "Looking for Python 3.11+"
PYTHON=""
for cand in python3.13 python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
        PYTHON="$(command -v "$cand")"
        break
    fi
done
[ -n "$PYTHON" ] || die "Python 3.11+ not found; install it (e.g. apt install python3) and re-run"
if ! "$PYTHON" -c 'import ensurepip, venv' >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
        step "Installing python3-venv"
        PYVER="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
        DEBIAN_FRONTEND=noninteractive apt-get install -y "python${PYVER}-venv" || apt-get install -y python3-venv
    else
        die "the Python venv module is missing; install it (python3-venv / python3-virtualenv) and re-run"
    fi
fi
echo "    $PYTHON"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Enrollment and download are done in Python (no curl/jq needed). Values travel in the environment,
# never in the script text, and the secret is only ever written to the 0600 config.
step "Enrolling with $SERVER"
LPVE_SERVER="$SERVER" LPVE_TOKEN="$TOKEN" LPVE_VERIFY_TLS="$VERIFY_TLS" LPVE_INSECURE="$INSECURE" \
LPVE_WORK="$WORK" LPVE_DOWNLOAD="$([ -z "$SOURCE" ] && echo 1 || echo 0)" "$PYTHON" - <<'PY'
import hashlib, json, os, socket, ssl, sys, urllib.error, urllib.request
from pathlib import Path

server = os.environ["LPVE_SERVER"]
work = Path(os.environ["LPVE_WORK"])
ctx = None
if server.startswith("https://") and os.environ["LPVE_VERIFY_TLS"] != "1":
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

def macs():
    out = []
    for dev in sorted(Path("/sys/class/net").iterdir()):
        try:
            mac = (dev / "address").read_text().strip().lower()
        except OSError:
            continue
        if dev.name != "lo" and mac and mac != "00:00:00:00:00:00" and mac not in out:
            out.append(mac)
    return out

def call(path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(server + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120, context=ctx) as resp:
        return resp.read()

try:
    reply = json.loads(call("/agents/enroll", {"token": os.environ["LPVE_TOKEN"], "hostname": socket.gethostname(),
                                               "os": "linux", "macs": macs()}))
except urllib.error.HTTPError as exc:
    sys.exit("error: the enrollment token was rejected (wrong, expired or used up)" if exc.code == 401
             else f"error: enrollment failed: HTTP {exc.code}")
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

if systemctl is-active --quiet "$UNIT" 2>/dev/null; then
    step "Stopping $UNIT"
    systemctl stop "$UNIT"
fi
mkdir -p "$INSTALL_ROOT"
STAGING="$INSTALL_ROOT/app.new"
rm -rf "$STAGING"
mkdir -p "$STAGING"
if [ -n "$SOURCE" ]; then
    step "Copying the agent from $SOURCE"
    [ -f "$SOURCE/lpve_agent/__init__.py" ] || die "$SOURCE has no lpve_agent package"
    cp -r "$SOURCE/lpve_agent" "$SOURCE/requirements.txt" "$STAGING/"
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

step "Writing $CONFIG_DIR/config.json"
install -d -m 0700 -o root -g root "$CONFIG_DIR"
install -m 0600 -o root -g root "$WORK/config.json" "$CONFIG_DIR/config.json"

step "Installing and starting $UNIT"
"$INSTALL_ROOT/venv/bin/python" -m lpve_agent install-service
"$INSTALL_ROOT/venv/bin/python" -m lpve_agent status
echo
echo "Done. Log: /var/log/lpve-agent.log (also: journalctl -u $UNIT)"
