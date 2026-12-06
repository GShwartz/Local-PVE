#!/usr/bin/env python3
"""deploy-harbor.py - provision Harbor (container registry) as the Portainer stack "lpve-harbor", then test it.

Runs as root ON the Docker host (bootstrap.sh calls it there), Python 3.8+, standard library only:

  1. Writes harbor.yml and runs Harbor's own `prepare` (goharbor/prepare, the step the official installer
     runs), which generates the configuration under <dir>/common/config and a docker-compose.yml.
  2. Rewrites that compose file so Portainer can own it: the env_file entries become inline `environment:`
     (Portainer runs Compose inside its own container, where the host's files don't exist), every path is
     absolute, the containers are named lpve-harbor-*, Harbor's own port 8080 is no longer published, and a
     Caddy service ("tls") is added in front: it gets the HTTPS certificate for --domain from the dev CA
     (ACME, TLS-ALPN-01 on port 443, so port 80 stays free for Silo) and renews it by itself.
  3. Creates or updates the stack through Portainer's API (PORTAINER_API_KEY).
  4. Waits for https://<domain>/api/v2.0/ping (TLS checked against the dev root only), then sets the logins:
     Harbor's built-in `admin` gets HARBOR_ADMIN_PASSWORD, and HARBOR_ADMIN_USER (when it isn't "admin") is
     created or updated as a second Harbor administrator with the same password.
  5. Tests: health of every component, both logins, the registry's token flow (/v2/ -> 401 with an https
     realm -> token -> /v2/ 200), and the Trivy scanner when it is on.

Logins are never made up: HARBOR_ADMIN_USER and HARBOR_ADMIN_PASSWORD come from the environment (bootstrap.sh
passes the operator's). Harbor wants 8-128 characters with an upper-case letter, a lower-case letter and a
digit. Internal secrets nobody signs in with (the database password; Harbor's own keys) are generated and kept
in <dir> (root only). Safe to re-run: `prepare` runs again only when harbor.yml changed.
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HARBOR_VERSION = "v2.15.5"
HARBOR_YML_VERSION = "2.15.0"      # the `_version` key of harbor.yml.tmpl in the v2.15.5 installer
PREPARE_IMAGE = ("goharbor/prepare:v2.15.5"
                 "@sha256:93e1989d1819d574bf9d19709e402e1367278970e6a9b72679177b4c4e1d8651")
CADDY_TAG = "2.11.9-alpine"
INTERNAL_HTTP_PORT = 8080          # Harbor's nginx ("proxy" service), reached only by the tls service
LOG_PORT = 1514                    # Harbor's log service, 127.0.0.1 only (Docker's syslog driver)
HTTPS_PORT = 443                   # fixed: TLS-ALPN-01 is always checked on 443
STACK = "lpve-harbor"
DOCKER_ENV_TYPES = {1: "Docker", 2: "Docker agent", 4: "Edge agent"}
SERVICES = ("log", "registry", "registryctl", "postgresql", "core", "portal", "jobservice", "redis", "proxy")

FAILS = 0


def step(msg):
    print(f"==> {msg}", flush=True)


def ok(msg):
    print(f"  ok   {msg}", flush=True)


def bad(msg):
    global FAILS
    FAILS += 1
    print(f"  FAIL {msg}", flush=True)


def warn(msg):
    print(f"  warn {msg}", file=sys.stderr, flush=True)


def die(msg):
    print(f"error: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


# ---------------------------------------------------------------------- pure helpers (checked offline)
def password_problem(pw):
    """Harbor's rule for local users (8-128, upper, lower, digit), or None when it passes."""
    if not 8 <= len(pw) <= 128:
        return f"Harbor needs 8 to 128 characters (this one has {len(pw)})"
    if not re.search(r"[A-Z]", pw) or not re.search(r"[a-z]", pw) or not re.search(r"[0-9]", pw):
        return "Harbor needs at least one upper-case letter, one lower-case letter and one digit"
    if any(c in pw for c in "\r\n\x00"):
        return "no line breaks"
    return None


def user_problem(user):
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", user or ""):
        return "3-64 letters, digits, . _ -"
    return None


def y(value):
    """A YAML double-quoted scalar (JSON's escapes are valid YAML)."""
    return json.dumps(str(value))


def harbor_yml(*, hostname, admin_password, db_password, data_dir, log_dir):
    """harbor.yml for `prepare`: plain HTTP inside (Caddy terminates TLS), external_url = the https name.
    Keys as in harbor.yml.tmpl of the pinned installer."""
    return f"""# Written by deploy-harbor.py (Local-PVE tools host). Harbor {HARBOR_VERSION}.
hostname: {y(hostname)}
http:
  port: {INTERNAL_HTTP_PORT}
# TLS ends at the stack's "tls" service (Caddy, certificate from the dev CA).
external_url: {y("https://" + hostname)}
harbor_admin_password: {y(admin_password)}
database:
  password: {y(db_password)}
  max_idle_conns: 100
  max_open_conns: 900
  conn_max_lifetime: 5m
  conn_max_idle_time: 0
data_volume: {y(data_dir)}
trivy:
  ignore_unfixed: false
  skip_update: false
  skip_java_db_update: false
  db_repository: ghcr.io/aquasecurity/trivy-db
  java_db_repository: ghcr.io/aquasecurity/trivy-java-db
  offline_scan: false
  security_check: vuln
  insecure: false
  timeout: 5m0s
jobservice:
  max_job_workers: 10
  max_job_duration_hours: 24
  job_loggers:
    - STD_OUTPUT
    - FILE
  logger_sweeper_duration: 1
notification:
  webhook_job_max_retry: 3
  webhook_job_http_client_timeout: 3
log:
  level: info
  local:
    rotate_count: 50
    rotate_size: 200M
    location: {y(log_dir)}
_version: {HARBOR_YML_VERSION}
proxy:
  http_proxy:
  https_proxy:
  no_proxy:
  components:
    - core
    - jobservice
    - trivy
network:
  allow_private_network_access: true
content_trust:
  legacy_signer_pull_enabled: true
upload_purging:
  enabled: true
  age: 168h
  interval: 24h
  dryrun: false
cache:
  enabled: false
  expire_hours: 24
"""


def caddyfile(*, hostname, ca_url):
    """Caddy in front of Harbor: ACME from the dev CA over TLS-ALPN-01 (port 443 only; HTTP-01 off because
    port 80 belongs to Silo's certificate service), renewed and reloaded by Caddy itself."""
    return f"""# Written by deploy-harbor.py (Local-PVE tools host).
{{
	admin off
	auto_https disable_redirects
	ocsp_stapling off
	cert_issuer acme {{
		dir {ca_url.rstrip('/')}/acme/acme/directory
		trusted_roots /etc/caddy/lpve-root.crt
		disable_http_challenge
	}}
}}

{hostname}:{HTTPS_PORT} {{
	reverse_proxy proxy:{INTERNAL_HTTP_PORT} {{
		flush_interval -1
	}}
}}
"""


def parse_env_file(text):
    """Harbor's generated env files: KEY=VALUE lines, raw values (prepare writes no quotes)."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"not KEY=VALUE: {line[:40]!r}")
        k, v = line.split("=", 1)
        k = k.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise ValueError(f"bad variable name {k[:40]!r}")
        out.append((k, v))
    return out


def _compose_value(v):
    # $ would be Compose interpolation: $$ is a literal $.
    return json.dumps(v).replace("$", "$$")


def container_name(name):
    return name if name.startswith("lpve-") else ("lpve-" + name if name.startswith("harbor-") else "lpve-harbor-" + name)


def transform_compose(text, read_env, *, harbor_dir, bind_ip):
    """Harbor's generated docker-compose.yml -> the stack Portainer gets. `read_env(path)` returns the text of
    an env file named in the compose file (relative to harbor_dir). Text edits on the known v2.15.5 layout;
    anything unexpected raises ValueError instead of deploying a half-changed file."""
    text = text.replace("\r\n", "\n")
    if re.search(r"(?m)^\s+environment:", text):
        raise ValueError("the generated file already has environment: entries (unexpected layout)")

    def env_block(m):
        indent, path = m.group(1), m.group(2).strip()
        pairs = parse_env_file(read_env(path))
        return f"{indent}environment:\n" + "".join(f"{indent}  {k}: {_compose_value(v)}\n" for k, v in pairs)

    text, n_env = re.subn(r"(?m)^( +)env_file:\n +(?:- )?(\./common/config/[^\n]+/env)\n", env_block, text)
    if n_env < 3:
        raise ValueError(f"expected Harbor's env_file entries, found {n_env}")
    if "env_file" in text:
        raise ValueError("an env_file entry is left that wasn't understood")

    absolute = harbor_dir.rstrip("/") + "/common/config"
    text = text.replace("./common/config", absolute)
    if re.search(r"(?m)^\s*(-|source:)\s*\./", text):
        raise ValueError("a relative path is left in the generated file")

    text, n_names = re.subn(r"(?m)^(\s+container_name:\s*)(\S+)\s*$",
                            lambda m: m.group(1) + container_name(m.group(2)), text)
    if n_names < len(SERVICES):
        raise ValueError(f"expected {len(SERVICES)}+ container names, found {n_names}")

    # Harbor's nginx is reached only through the tls service: drop its published port.
    text, n_ports = re.subn(rf"(?m)^    ports:\n      - {INTERNAL_HTTP_PORT}:8080\n", "", text)
    if n_ports != 1:
        raise ValueError(f"expected one published {INTERNAL_HTTP_PORT}:8080 port, found {n_ports}")
    if f"127.0.0.1:{LOG_PORT}:10514" not in text:
        raise ValueError("Harbor's log service port is not where it was expected")

    m = re.search(r"(?m)^networks:\n", text)
    if not m:
        raise ValueError("no top-level networks: in the generated file")
    if re.search(r"(?m)^volumes:", text):
        raise ValueError("the generated file already has top-level volumes: (unexpected layout)")
    tls = f"""  tls:
    # Local-PVE: HTTPS in front of Harbor. The certificate comes from the dev CA (ACME, TLS-ALPN-01 on 443)
    # and Caddy renews it by itself; config in {harbor_dir}/caddy.
    image: caddy:{CADDY_TAG}
    container_name: lpve-harbor-tls
    restart: always
    command: ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
    volumes:
      - type: bind
        source: {harbor_dir}/caddy/Caddyfile
        target: /etc/caddy/Caddyfile
        read_only: true
      - type: bind
        source: {harbor_dir}/caddy/root_ca.crt
        target: /etc/caddy/lpve-root.crt
        read_only: true
      - harbor-caddy:/data
    ports:
      - "{bind_ip}:{HTTPS_PORT}:{HTTPS_PORT}"
    networks:
      - harbor
    depends_on:
      - proxy
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
"""
    text = text[:m.start()] + tls + text[m.start():]
    text = text.rstrip("\n") + "\nvolumes:\n  harbor-caddy:\n"
    header = (f"# Harbor {HARBOR_VERSION} for the Local-PVE tools host, made by deploy-harbor.py from the file Harbor's\n"
              f"# prepare generated ({harbor_dir}/docker-compose.yml). Run deploy-harbor.py again instead of\n"
              "# editing it here: it regenerates this file.\n")
    return header + text


# ---------------------------------------------------------------------- Portainer API
class PortainerError(Exception):
    pass


class Portainer:
    def __init__(self, url):
        self.base = url.rstrip("/")
        self.ctx = ssl._create_unverified_context()   # Portainer's own self-signed certificate
        key = os.environ.get("PORTAINER_API_KEY", "").strip()
        if not key:
            die("PORTAINER_API_KEY is not set (bootstrap.sh exports it)")
        self.headers = {"Accept": "application/json", "X-API-Key": key}

    def call(self, method, path, body=None, query=None, timeout=60):
        url = f"{self.base}/api{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = dict(self.headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                j = json.loads(text)
                text = j.get("details") or j.get("message") or text
            except ValueError:
                pass
            raise PortainerError(f"{method} {path}: HTTP {e.code}: {str(text).strip()[:400]}") from None
        except (urllib.error.URLError, OSError) as e:
            raise PortainerError(f"{method} {path}: {getattr(e, 'reason', e)}") from None
        return json.loads(raw) if raw.strip() else None

    def docker(self, eid, path, query=None):
        return self.call("GET", f"/endpoints/{eid}/docker{path}", query=query)


def find_stack(api, eid):
    for s in api.call("GET", "/stacks") or []:
        if s.get("Name") == STACK and s.get("EndpointId") == eid:
            return s
    return None


def project_containers(api, eid):
    flt = json.dumps({"label": [f"com.docker.compose.project={STACK}"]})
    return api.docker(eid, "/containers/json", {"all": 1, "filters": flt}) or []


def wait_deployed(api, sid, timeout=1200):
    deadline = time.time() + timeout
    while True:
        st = api.call("GET", f"/stacks/{sid}")
        history = st.get("DeploymentStatus") or []
        last = history[-1] if history else {}
        if st.get("Status") != 3 and last.get("Status") != 3:
            if last and last.get("Status") not in (1, 2):
                die(f"Portainer reports the deployment failed: {last.get('Message') or last}")
            return st
        if time.time() > deadline:
            die(f"Portainer still deploying after {timeout} s (see the stack in Portainer)")
        time.sleep(3)


# ---------------------------------------------------------------------- HTTPS to Harbor
class Harbor:
    """Harbor as clients see it: TLS to `ip`:443 with SNI `name`, checked against the dev root only."""

    def __init__(self, ip, name, root_ca):
        self.ip, self.name = ip, name
        self.ctx = ssl.create_default_context(cafile=str(root_ca))

    def request(self, method, path, *, auth=None, bearer=None, body=None, timeout=20):
        """(status, headers dict lower-case, body bytes); status None and the reason when it fails."""
        conn = http.client.HTTPSConnection(self.ip, HTTPS_PORT, context=self.ctx, timeout=timeout)
        sni = self.name

        def connect():
            sock = socket.create_connection((conn.host, conn.port), conn.timeout)
            conn.sock = conn._context.wrap_socket(sock, server_hostname=sni)
        conn.connect = connect
        headers = {"Host": self.name, "Accept": "application/json"}
        if auth:
            import base64
            headers["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        except ssl.SSLCertVerificationError as e:
            return None, {}, f"certificate rejected: {e.verify_message or e}".encode()
        except (OSError, http.client.HTTPException) as e:
            return None, {}, str(e).encode()
        finally:
            conn.close()

    def json(self, method, path, **kw):
        status, _, raw = self.request(method, path, **kw)
        try:
            data = json.loads(raw) if raw.strip() else None
        except ValueError:
            data = None
        return status, data, raw


def harbor_error(raw):
    try:
        errs = json.loads(raw).get("errors") or []
        return "; ".join(e.get("message", "") for e in errs) or raw.decode(errors="replace")[:200]
    except (ValueError, AttributeError):
        return raw.decode(errors="replace")[:200] if isinstance(raw, bytes) else str(raw)[:200]


# ---------------------------------------------------------------------- steps
def read_state(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(str(tmp), str(path))


def run_prepare(hdir, with_trivy):
    """Harbor's prepare script, as the installer runs it (same mounts)."""
    data_dir = hdir / "data"
    cmd = ["docker", "run", "--rm",
           "-v", f"{hdir / 'input'}:/input",
           "-v", f"{data_dir}:/data",
           "-v", f"{hdir}:/compose_location",
           "-v", f"{hdir / 'common' / 'config'}:/config",
           "-v", "/:/hostfs/",
           "--privileged", PREPARE_IMAGE, "prepare"]
    if with_trivy:
        cmd.append("--with-trivy")
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in (proc.stdout or "").splitlines()[-40:]:
        print(f"  | {line}", flush=True)
    if proc.returncode != 0:
        die(f"Harbor's prepare failed (exit {proc.returncode})")


def main():
    p = argparse.ArgumentParser(description="Provision Harbor as the Portainer stack lpve-harbor (run as root on the host).")
    p.add_argument("--portainer", required=True, help="Portainer URL, e.g. https://10.0.0.101:9443")
    p.add_argument("--endpoint", required=True, help="Portainer environment id")
    p.add_argument("--bind-ip", required=True, help="host address to publish port 443 on")
    p.add_argument("--domain", required=True, help="Harbor's name, e.g. harbor.home.lab (must resolve to --bind-ip for the CA)")
    p.add_argument("--ca-url", required=True, help="dev CA URL, e.g. https://10.0.0.101:9000")
    p.add_argument("--root-ca", required=True, help="the dev CA's root certificate (PEM)")
    p.add_argument("--dir", default="/opt/lpve-tools/harbor", help="Harbor's folder on this host (default: %(default)s)")
    p.add_argument("--no-trivy", action="store_true", help="without the Trivy vulnerability scanner")
    p.add_argument("--check-only", action="store_true", help="don't deploy, only test")
    args = p.parse_args()

    hostname = args.domain.lower()
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", hostname):
        die(f"--domain: not a DNS name: {hostname}")
    with_trivy = not args.no_trivy
    hdir = Path(args.dir)
    if not hdir.is_absolute() or str(hdir) == "/":
        die("--dir must be an absolute path (not /)")
    root_ca = Path(args.root_ca)
    if not root_ca.is_file():
        die(f"no CA root at {root_ca}")
    state_file = hdir / "lpve-harbor.json"
    state = read_state(state_file)

    # Logins: given by the operator, never made up.
    user = os.environ.get("HARBOR_ADMIN_USER", "").strip()
    pw = os.environ.get("HARBOR_ADMIN_PASSWORD", "")
    if not user or not pw:
        die("no Harbor login: set HARBOR_ADMIN_USER and HARBOR_ADMIN_PASSWORD; this script doesn't make one up")
    if user_problem(user):
        die(f"Harbor user '{user}': {user_problem(user)}")
    if password_problem(pw):
        die(f"Harbor password: {password_problem(pw)}")
    if os.geteuid() != 0 and not args.check_only:
        die("run as root on the Docker host (Harbor's prepare writes under --dir)")

    api = Portainer(args.portainer)
    eid = int(args.endpoint)
    try:
        stack = find_stack(api, eid)
    except PortainerError as e:
        die(str(e))
    harbor = Harbor(args.bind_ip, hostname, root_ca)

    if not args.check_only:
        step("Checking the Docker host")
        try:
            ours = {c["Id"] for c in project_containers(api, eid)}
            if ours and not stack:
                die(f"containers of a Compose project '{STACK}' exist but Portainer has no such stack: remove them "
                    f"first (docker compose -p {STACK} down; the data in {hdir}/data stays)")
            clash = []
            for c in api.docker(eid, "/containers/json") or []:
                if c["Id"] in ours:
                    continue
                for port in c.get("Ports") or []:
                    pub, ip = port.get("PublicPort"), port.get("IP", "")
                    if pub == HTTPS_PORT and ip in ("", "0.0.0.0", "::", args.bind_ip):
                        clash.append(f"{pub} held by {c['Names'][0].lstrip('/')}")
                    if pub == LOG_PORT and ip in ("", "0.0.0.0", "::", "127.0.0.1"):
                        clash.append(f"127.0.0.1:{pub} held by {c['Names'][0].lstrip('/')}")
            if clash:
                die("host port taken: " + "; ".join(sorted(set(clash))))
            ok(f"port {HTTPS_PORT} on {args.bind_ip} and 127.0.0.1:{LOG_PORT} are free or ours")
        except PortainerError as e:
            die(str(e))

        step(f"Harbor {HARBOR_VERSION} configuration ({hdir})")
        for d in (hdir, hdir / "input", hdir / "data", hdir / "log", hdir / "common" / "config", hdir / "caddy"):
            d.mkdir(parents=True, exist_ok=True)
        os.chmod(str(hdir), 0o700)
        if not state.get("db_password"):
            state["db_password"] = secrets.token_urlsafe(24)   # internal: nobody signs in with it
            write_private(state_file, json.dumps(state, indent=2))
        yml = harbor_yml(hostname=hostname, admin_password=pw, db_password=state["db_password"],
                         data_dir=str(hdir / "data"), log_dir=str(hdir / "log"))
        fingerprint = hashlib.sha256((yml + PREPARE_IMAGE + str(with_trivy)).encode()).hexdigest()
        generated = hdir / "docker-compose.yml"
        if state.get("prepared") == fingerprint and generated.is_file():
            ok("harbor.yml unchanged: keeping the generated configuration")
        else:
            write_private(hdir / "harbor.yml", yml)
            write_private(hdir / "input" / "harbor.yml", yml)
            print(f"  running Harbor's prepare ({PREPARE_IMAGE.split('@')[0]}{', with Trivy' if with_trivy else ''})", flush=True)
            run_prepare(hdir, with_trivy)
            try:
                (hdir / "input" / "harbor.yml").unlink()
            except OSError:
                pass
            if not generated.is_file():
                die(f"prepare made no {generated}")
            state["prepared"] = fingerprint
            write_private(state_file, json.dumps(state, indent=2))
            ok("configuration generated")
        write_private(hdir / "caddy" / "Caddyfile", caddyfile(hostname=hostname, ca_url=args.ca_url))
        (hdir / "caddy" / "root_ca.crt").write_bytes(root_ca.read_bytes())
        os.chmod(str(hdir / "caddy" / "Caddyfile"), 0o644)
        os.chmod(str(hdir / "caddy" / "root_ca.crt"), 0o644)

        try:
            compose = transform_compose(generated.read_text(encoding="utf-8"),
                                        lambda rel: (hdir / rel).read_text(encoding="utf-8"),
                                        harbor_dir=str(hdir), bind_ip=args.bind_ip)
        except (ValueError, OSError) as e:
            die(f"couldn't adapt Harbor's generated compose file for Portainer: {e}")
        write_private(hdir / "lpve-harbor.stack.yml", compose)
        ok(f"stack file written ({hdir}/lpve-harbor.stack.yml; env files inlined, paths absolute, Caddy added)")

        try:
            if stack is None:
                step(f"Creating stack '{STACK}' through Portainer (pulls Harbor's images: a few minutes)")
                stack = api.call("POST", "/stacks/create/standalone/string", query={"endpointId": eid},
                                 body={"name": STACK, "stackFileContent": compose, "env": []}, timeout=1800)
                stack = wait_deployed(api, stack["Id"])
                ok(f"stack {stack['Id']} created")
            else:
                sid = stack["Id"]
                old = (api.call("GET", f"/stacks/{sid}/file") or {}).get("StackFileContent", "").replace("\r\n", "\n")
                if old != compose:
                    step(f"Updating stack '{STACK}' ({sid})")
                    api.call("PUT", f"/stacks/{sid}", query={"endpointId": eid}, timeout=1800,
                             body={"stackFileContent": compose, "env": [], "prune": True, "pullImage": False})
                    stack = wait_deployed(api, sid)
                    ok("redeployed with the new configuration")
                else:
                    ok(f"stack '{STACK}' ({sid}) is already up to date")
                if stack.get("Status") == 2:
                    api.call("POST", f"/stacks/{sid}/start", query={"endpointId": eid}, timeout=900)
                    wait_deployed(api, sid)
                    ok("stack was stopped: started it")
        except PortainerError as e:
            die(str(e))

    step(f"Waiting for https://{hostname} (certificate from the dev CA, then Harbor's core)")
    last = ""
    for _ in range(200):   # ~10 minutes
        status, _, raw = harbor.request("GET", "/api/v2.0/ping", timeout=5)
        if status == 200 and raw.strip().strip(b'"') == b"Pong":
            break
        last = f"HTTP {status}" if status else raw.decode(errors="replace")[:160]
        time.sleep(3)
    else:
        die(f"Harbor doesn't answer on https://{hostname} ({last}). Check that {hostname} resolves to {args.bind_ip} "
            f"for the CA (DNS), that port {HTTPS_PORT} reaches this host, and the logs of lpve-harbor-tls and "
            "lpve-harbor-core in Portainer")
    ok(f"https://{hostname}/api/v2.0/ping -> Pong (certificate checked against the dev root)")

    step("Logins")
    admin_ok = harbor.request("GET", "/api/v2.0/users/current", auth=("admin", pw))[0] == 200
    if admin_ok:
        ok("'admin' signs in with the given password")
    else:
        old = state.get("admin_password")
        if args.check_only:
            bad("'admin' doesn't sign in with the given password")
        elif old and old != pw and harbor.request("GET", "/api/v2.0/users/current", auth=("admin", old))[0] == 200:
            st, _, raw = harbor.request("PUT", "/api/v2.0/users/1/password", auth=("admin", old),
                                        body={"old_password": old, "new_password": pw})
            if st != 200:
                die(f"couldn't set admin's new password: HTTP {st}: {harbor_error(raw)}")
            ok("admin's password changed to the given one")
        else:
            die("can't sign in to Harbor as 'admin' with the given password (nor the one saved by an earlier run): "
                "if it was changed in Harbor, give that one")
    if not args.check_only:
        state["admin_password"] = pw   # the operator's, kept root-only so a later run can change it
        write_private(state_file, json.dumps(state, indent=2))

    if user.lower() != "admin":
        admin = ("admin", pw)
        st, found, raw = harbor.json("GET", "/api/v2.0/users?" + urllib.parse.urlencode(
            {"q": f"username={user}", "page_size": 10}), auth=admin)
        if st != 200:
            die(f"couldn't look up Harbor user '{user}': HTTP {st}: {harbor_error(raw)}")
        match = [u for u in (found or []) if str(u.get("username", "")).lower() == user.lower()]
        if args.check_only:
            if not match:
                bad(f"Harbor has no user '{user}'")
        elif match:
            uid = match[0]["user_id"]
            if harbor.request("GET", "/api/v2.0/users/current", auth=(user, pw))[0] != 200:
                st, _, raw = harbor.request("PUT", f"/api/v2.0/users/{uid}/password", auth=admin,
                                            body={"new_password": pw})
                if st != 200:
                    die(f"couldn't set the password of '{user}': HTTP {st}: {harbor_error(raw)}")
                ok(f"password of '{user}' set")
        else:
            base = hostname.split(".", 1)[1] if "." in hostname else hostname
            st, _, raw = harbor.request("POST", "/api/v2.0/users", auth=admin, body={
                "username": user, "password": pw, "realname": user, "email": f"{user}@{base}",
                "comment": "Administrator set up by Local-PVE (tools host)"})
            if st not in (200, 201):
                die(f"couldn't create Harbor user '{user}': HTTP {st}: {harbor_error(raw)}")
            ok(f"user '{user}' created")
            st, found, raw = harbor.json("GET", "/api/v2.0/users?" + urllib.parse.urlencode(
                {"q": f"username={user}", "page_size": 10}), auth=admin)
            match = [u for u in (found or []) if str(u.get("username", "")).lower() == user.lower()]
            if not match:
                die(f"Harbor created '{user}' but doesn't list it")
        if match and not args.check_only:
            uid = match[0]["user_id"]
            st, _, raw = harbor.request("PUT", f"/api/v2.0/users/{uid}/sysadmin", auth=admin,
                                        body={"sysadmin_flag": True})
            if st != 200:
                die(f"couldn't make '{user}' a Harbor administrator: HTTP {st}: {harbor_error(raw)}")
        st, me, _ = harbor.json("GET", "/api/v2.0/users/current", auth=(user, pw))
        if st == 200 and (me or {}).get("sysadmin_flag"):
            ok(f"'{user}' signs in and is a Harbor administrator")
        else:
            bad(f"'{user}' can't sign in as an administrator (HTTP {st})")

    step("Checks")
    login = (user, pw)
    st, health, _ = harbor.json("GET", "/api/v2.0/health")
    for _ in range(40):
        comps = {c.get("name"): c.get("status") for c in (health or {}).get("components") or []}
        if st == 200 and comps and all(v == "healthy" for v in comps.values()):
            break
        time.sleep(3)
        st, health, _ = harbor.json("GET", "/api/v2.0/health")
    comps = {c.get("name"): c.get("status") for c in (health or {}).get("components") or []}
    sick = sorted(k for k, v in comps.items() if v != "healthy")
    if st == 200 and comps and not sick:
        ok(f"health: {len(comps)} components healthy ({', '.join(sorted(comps))})")
    else:
        bad(f"health: HTTP {st}, not healthy: {', '.join(sick) or 'no answer'}")

    st, info, _ = harbor.json("GET", "/api/v2.0/systeminfo", auth=login)
    ext = (info or {}).get("external_url") or ""
    if st == 200 and ext.rstrip("/") == f"https://{hostname}":
        ok(f"Harbor {(info or {}).get('harbor_version', '?')}, external URL {ext}")
    else:
        bad(f"systeminfo: HTTP {st}, external URL '{ext}' (expected https://{hostname})")

    # The registry's token flow, as `docker login` / `docker pull` do it.
    st, hdrs, _ = harbor.request("GET", "/v2/")
    challenge = hdrs.get("www-authenticate", "")
    realm = re.search(r'realm="([^"]+)"', challenge)
    service = re.search(r'service="([^"]+)"', challenge)
    if st == 401 and realm and realm.group(1).startswith(f"https://{hostname}/"):
        ok(f"/v2/ asks for a token from {realm.group(1)}")
        q = urllib.parse.urlencode({"service": service.group(1) if service else "harbor-registry",
                                    "scope": "repository:library/lpve-check:pull"})
        st, tok, raw = harbor.json("GET", urllib.parse.urlsplit(realm.group(1)).path + "?" + q, auth=login)
        token = (tok or {}).get("token")
        if st == 200 and token:
            st2 = harbor.request("GET", "/v2/", bearer=token)[0]
            if st2 == 200:
                ok(f"registry token for '{user}' accepted by /v2/ (docker login {hostname} works the same way)")
            else:
                bad(f"/v2/ with the token: HTTP {st2}")
        else:
            bad(f"token service: HTTP {st}: {harbor_error(raw)}")
    else:
        bad(f"/v2/: HTTP {st}, challenge '{challenge[:120]}' (expected 401 with an https://{hostname} realm)")

    if with_trivy:
        for _ in range(40):
            st, scanners, _ = harbor.json("GET", "/api/v2.0/scanners", auth=login)
            trivy = [s for s in scanners or [] if "trivy" in str(s.get("name", "")).lower()]
            if trivy and harbor.request("GET", f"/api/v2.0/scanners/{trivy[0]['uuid']}/metadata", auth=login)[0] == 200:
                ok(f"Trivy scanner registered and answering{' (default)' if trivy[0].get('is_default') else ''}")
                break
            time.sleep(3)
        else:
            bad("the Trivy scanner doesn't answer (lpve-harbor-trivy-adapter in Portainer)")

    print()
    if FAILS:
        print(f"{FAILS} check(s) failed. Logs: Portainer -> Stacks -> {STACK}")
        sys.exit(1)
    print(f"Harbor is up (stack '{STACK}', managed by Portainer).")
    print(f"  Web + registry  https://{hostname}   user {user}" + ("" if user.lower() == "admin" else " (and admin)"))
    print(f"  Docker clients: trust the dev CA root for {hostname} "
          f"(/etc/docker/certs.d/{hostname}/ca.crt), then docker login {hostname}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
