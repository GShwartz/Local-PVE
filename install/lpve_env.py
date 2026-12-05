#!/usr/bin/env python3
"""Small helper the Local-PVE install scripts share (stdlib only, Python 3.6+).

Secrets never travel on the command line: they come in on stdin and go out on stdout (the
calling script captures them), so they don't show up in the process list or in a log.

Commands
  genpass                      print a random 32-character password (letters and digits)
  env-get FILE KEY             print KEY's value from a .env file (exit 1 if it isn't set)
  env-set FILE                 stdin: a JSON object {KEY: value|null}; null removes the key.
                               Other lines (comments, other keys) are kept; mode 0600.
  dburl                        stdin: JSON {user, password, host, port, name} -> DATABASE_URL
  dburl-part FILE PART         one part of FILE's DATABASE_URL: user|password|host|port|name
  primary-ip                   this machine's main IPv4 address (the one with the default route)
  origins PORT [HOST ...]      comma-separated http:// origins for CORS_ORIGINS: localhost,
                               this machine's names and addresses and the given hosts
  check-db FILE                connect to FILE's DATABASE_URL with asyncpg (run with the backend venv)
  check-proxmox FILE           sign in to Proxmox with FILE's PROXMOX_* settings; checks that
                               pve.home.lab resolves (parts of the backend still use that name)
"""
import json
import os
import re
import socket
import ssl
import stat
import sys
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

_SAFE = re.compile(r"^[A-Za-z0-9_./:@%+=,~\-]*$")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _die(msg, code=2):
    sys.stderr.write("error: %s\n" % msg)
    sys.exit(code)


# ── .env reading and writing ────────────────────────────────────────────────
def _parse_value(raw):
    raw = raw.strip()
    if raw[:1] == "'" and raw.rstrip()[-1:] == "'" and len(raw) >= 2:
        return re.sub(r"\\([\\'])", r"\1", raw[1:-1])      # as python-dotenv reads it
    if raw[:1] == '"' and raw.rstrip()[-1:] == '"' and len(raw) >= 2:
        inner = raw[1:-1]
        out, i = [], 0
        while i < len(inner):
            c = inner[i]
            if c == "\\" and i + 1 < len(inner) and inner[i + 1] in '\\"':
                out.append(inner[i + 1])
                i += 2
                continue
            out.append(c)
            i += 1
        return "".join(out)
    # unquoted: a " #" starts a comment
    m = re.search(r"\s#", raw)
    return (raw[: m.start()] if m else raw).strip()


def read_env(path):
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            m = _LINE.match(line.rstrip("\r\n"))
            if m:
                values[m.group(1)] = _parse_value(m.group(2))
    return values


def format_value(value):
    """A value both python-dotenv (backend) and Docker Compose (env_file) read back unchanged."""
    value = str(value)
    if "\n" in value or "\r" in value:
        raise ValueError("line breaks are not allowed")
    if "${" in value:
        # python-dotenv expands ${NAME} even inside single quotes, and there is no escape for it
        raise ValueError("'${' can't be stored in a .env file (the backend would expand it); "
                         "choose another password")
    if _SAFE.match(value):
        return value
    if "'" not in value and "\\\\" not in value and not value.endswith("\\"):
        # literal for both readers, $ included (python-dotenv only decodes \\ and \' in here)
        return "'%s'" % value
    if "$" not in value:
        return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')
    raise ValueError("a value with both $ and a quote or backslash can't be written safely; "
                     "choose another password or edit the file by hand")


def write_env(path, updates):
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    else:
        lines = ["# Local-PVE backend settings (written by the installer; safe to edit).",
                 "# The installer keeps your other lines and only updates the keys it manages."]
    done = set()
    out = []
    for line in lines:
        m = _LINE.match(line)
        if m and m.group(1) in updates:
            key = m.group(1)
            if key in done or updates[key] is None:
                continue                                   # drop duplicates / removed keys
            out.append("%s=%s" % (key, format_value(updates[key])))
            done.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in done and value is not None:
            out.append("%s=%s" % (key, format_value(value)))
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    if os.path.exists(path) and os.name != "nt":
        st = os.stat(path)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


# ── DATABASE_URL ────────────────────────────────────────────────────────────
def build_dburl(d):
    return "postgresql+asyncpg://%s:%s@%s:%s/%s" % (
        quote(str(d["user"]), safe=""), quote(str(d["password"]), safe=""),
        d.get("host") or "127.0.0.1", int(d.get("port") or 5432), quote(str(d["name"]), safe=""))


def dburl_parts(url):
    if not url:
        return {}
    s = urlsplit(url)
    return {"user": unquote(s.username or ""), "password": unquote(s.password or ""),
            "host": s.hostname or "", "port": str(s.port or 5432),
            "name": unquote((s.path or "/").lstrip("/"))}


# ── network ─────────────────────────────────────────────────────────────────
def primary_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))          # TEST-NET: no packet is sent for UDP connect
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def origins(port, extra):
    hosts = ["localhost", "127.0.0.1"]
    names = [socket.gethostname()]
    try:
        fq = socket.getfqdn()
        if fq and fq not in names:
            names.append(fq)
    except OSError:
        pass
    hosts += names
    for n in names:
        try:
            for info in socket.getaddrinfo(n, None, socket.AF_INET):
                hosts.append(info[4][0])
        except OSError:
            pass
    hosts.append(primary_ip())
    hosts += extra
    out, seen = [], set()
    suffix = "" if str(port) == "80" else ":%s" % port
    for h in hosts:
        h = (h or "").strip().lower()
        if h and h not in seen:
            seen.add(h)
            out.append("http://%s%s" % (h, suffix))
    return ",".join(out)


# ── checks ──────────────────────────────────────────────────────────────────
def check_db(path):
    url = read_env(path).get("DATABASE_URL", "")
    if not url:
        _die("DATABASE_URL is not set in %s" % path, 1)
    try:
        import asyncio
        import asyncpg  # noqa: F401  (backend venv)
    except ImportError:
        _die("asyncpg is not installed in this Python (use the backend venv)", 1)
    p = dburl_parts(url)

    async def run():
        conn = await asyncio.wait_for(asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1)), 10)
        try:
            return await conn.fetchval("show server_version")
        finally:
            await conn.close()
    try:
        version = asyncio.run(run())
    except Exception as e:  # noqa: BLE001 - report any failure, never the password
        msg = str(e).replace(p.get("password") or "\0", "****")
        print("database: NOT reachable as %s@%s:%s/%s (%s: %s)" % (
            p.get("user"), p.get("host"), p.get("port"), p.get("name"), type(e).__name__, msg))
        sys.exit(1)
    print("database: OK, PostgreSQL %s at %s:%s/%s as %s" % (version, p.get("host"), p.get("port"), p.get("name"), p.get("user")))


def check_proxmox(path):
    env = read_env(path)
    host, port = env.get("PROXMOX_HOST", "pve.home.lab"), env.get("PROXMOX_PORT", "8006")
    user = env.get("PROXMOX_USER", "app@pve")
    rc = 0
    try:
        socket.getaddrinfo("pve.home.lab", None)
    except OSError:
        print("proxmox: WARNING pve.home.lab does not resolve on this machine. Parts of the backend "
              "still use that name: add it to DNS or the hosts file (--add-hosts-entry).")
        rc = 1
    ctx = ssl.create_default_context()
    if not env.get("VERIFY_SSL", "false").lower().startswith("t"):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    body = urlencode({"username": user, "password": env.get("PROXMOX_PASSWORD", "")}).encode()
    url = "https://%s:%s/api2/json/access/ticket" % (host, port)
    try:
        with urlopen(Request(url, data=body, method="POST"), timeout=10, context=ctx) as r:
            r.read()
        print("proxmox: OK, signed in to %s:%s as %s" % (host, port, user))
    except HTTPError as e:
        why = "wrong user or password" if e.code == 401 else "HTTP %s" % e.code
        print("proxmox: sign-in as %s at %s:%s failed (%s)" % (user, host, port, why))
        rc = 1
    except (URLError, OSError) as e:
        print("proxmox: %s:%s is NOT reachable (%s)" % (host, port, getattr(e, "reason", e)))
        rc = 1
    sys.exit(rc)


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, args = argv[1], argv[2:]
    if cmd == "genpass":
        import secrets
        import string
        alphabet = string.ascii_letters + string.digits
        print("".join(secrets.choice(alphabet) for _ in range(32)))
    elif cmd == "env-get" and len(args) == 2:
        values = read_env(args[0])
        if args[1] not in values:
            return 1
        print(values[args[1]])
    elif cmd == "env-set" and len(args) == 1:
        try:
            updates = json.loads(sys.stdin.read() or "{}")
            write_env(args[0], updates)
        except ValueError as e:
            _die(str(e))
    elif cmd == "dburl":
        try:
            print(build_dburl(json.loads(sys.stdin.read())))
        except (ValueError, KeyError) as e:
            _die("bad database settings: %s" % e)
    elif cmd == "dburl-part" and len(args) == 2:
        part = dburl_parts(read_env(args[0]).get("DATABASE_URL", "")).get(args[1])
        if not part:
            return 1
        print(part)
    elif cmd == "primary-ip":
        print(primary_ip())
    elif cmd == "origins" and args:
        print(origins(args[0], args[1:]))
    elif cmd == "check-db" and len(args) == 1:
        check_db(args[0])
    elif cmd == "check-proxmox" and len(args) == 1:
        check_proxmox(args[0])
    else:
        _die("unknown command or wrong arguments: %s (see --help)" % " ".join(argv[1:]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
