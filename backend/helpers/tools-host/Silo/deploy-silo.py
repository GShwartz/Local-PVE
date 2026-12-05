#!/usr/bin/env python3
"""deploy-silo.py - provision the Local-PVE dev Silo (S3) stack through Portainer, then test it.

Portainer creates and owns the stack (unlike ACME/ and DNS/, which were started with
`docker compose` over SSH). Runs anywhere that reaches Portainer and the VM: this PC (Windows,
Python 3.8+, standard library only) or the Portainer VM itself.

  1. Signs in to Portainer (PORTAINER_API_KEY, or PORTAINER_USER + PORTAINER_PASSWORD / prompt).
  2. Picks the Docker environment and checks that nothing else holds the host ports (80 for the
     ACME challenge, the S3 API port, the console port).
  3. Creates the stack "lpve-silo" from docker-compose.yml, or updates it in place.
     Settings not given keep their current values in the stack; the root password too.
     The stack's "certs" service gets the HTTPS certificate from the dev CA (ACME/).
  4. Tests from here over HTTPS, trusting only the dev CA root (ACME/out/root_ca.crt): the
     certificate (name, issuer, days left), health, console, plain HTTP refused, signed S3 calls
     as root, and a throwaway bucket (create, put, get, delete).

Root login: never made up. It comes from --root-user / SILO_ROOT_USER and SILO_ROOT_PASSWORD,
else LPVE_ADMIN_USER / LPVE_ADMIN_PASSWORD (the shared admin login of ../bootstrap.sh), else
.env, else the stack's current one, else it is asked on the terminal; with none of those the
script stops. Silo needs 8+ characters for the password.

Safe to re-run. --check-only skips step 3 and only tests (it still reads the password from the
stack in Portainer, unless SILO_ROOT_PASSWORD is set). --renew-cert orders a new certificate and
checks that Silo serves it without being restarted.
"""

import argparse
import datetime
import getpass
import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPOSE_FILE = HERE / "docker-compose.yml"
ENV_FILE = HERE / ".env"   # optional KEY=VALUE settings, e.g. SILO_ROOT_USER / SILO_ROOT_PASSWORD
DEFAULT_ROOT_CA = HERE.parent / "ACME" / "out" / "root_ca.crt"

DEFAULTS = {
    "SILO_TAG": "RELEASE.2026-11-12T00-00-00Z",
    "STEP_CLI_TAG": "0.31.0",
    "SILO_BIND_IP": "10.0.0.101",
    "SILO_API_PORT": "9100",
    "SILO_CONSOLE_PORT": "9101",
    "SILO_DOMAIN": "silo.home.lab",
    "SILO_CA_URL": "https://10.0.0.101:9000",
    "SILO_CA_FINGERPRINT": "a66adc5ec7abf4dcb7fbe67a6dee818999c572a359211fc71167086e30b54c64",
}
SERVICE, CERTS_SERVICE = "silo", "certs"
ACME_PORT = 80
DOCKER_ENV_TYPES = {1: "Docker", 2: "Docker agent", 4: "Edge agent"}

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


# ---------------------------------------------------------------------- Portainer API
class PortainerError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Portainer:
    def __init__(self, url, cafile=None):
        self.base = url.rstrip("/")
        if cafile:
            self.ctx = ssl.create_default_context(cafile=cafile)
        else:
            # Portainer serves a self-signed certificate on 9443 by default.
            self.ctx = ssl._create_unverified_context()
        self.headers = {"Accept": "application/json"}

    def call(self, method, path, body=None, query=None, timeout=60):
        url = f"{self.base}/api{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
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
            raise PortainerError(f"{method} {path}: HTTP {e.code}: {text.strip()}", e.code) from None
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise PortainerError(f"{method} {path}: {reason}") from None
        return json.loads(raw) if raw.strip() else None

    def sign_in(self):
        key = os.environ.get("PORTAINER_API_KEY", "").strip()
        if key:
            self.headers["X-API-Key"] = key
            how = "access token (PORTAINER_API_KEY)"
        else:
            user = os.environ.get("PORTAINER_USER", "").strip() or input("Portainer user: ").strip()
            pw = os.environ.get("PORTAINER_PASSWORD") or getpass.getpass(f"Portainer password for {user}: ")
            jwt = self.call("POST", "/auth", {"username": user, "password": pw})["jwt"]
            self.headers["Authorization"] = f"Bearer {jwt}"
            how = f"user {user}"
        self.call("GET", "/endpoints", query={"limit": 1})  # proves the credentials work
        return how

    def docker(self, endpoint_id, path, query=None):
        return self.call("GET", f"/endpoints/{endpoint_id}/docker{path}", query=query)


def pick_endpoint(api, wanted):
    eps = api.call("GET", "/endpoints") or []
    if wanted:
        hits = [e for e in eps if str(e.get("Id")) == wanted or e.get("Name") == wanted]
        if len(hits) != 1:
            names = ", ".join(f"{e.get('Id')}={e.get('Name')}" for e in eps) or "none"
            die(f"no single Portainer environment named '{wanted}' (have: {names})")
        return hits[0]
    docker = [e for e in eps if e.get("Type") in DOCKER_ENV_TYPES]
    if len(docker) != 1:
        names = ", ".join(f"{e.get('Id')}={e.get('Name')}" for e in docker) or "none"
        die(f"pick the Docker environment with --endpoint (Docker environments: {names})")
    return docker[0]


def find_stack(api, name, endpoint_id):
    for s in api.call("GET", "/stacks") or []:
        if s.get("Name") == name and s.get("EndpointId") == endpoint_id:
            return s
    return None


def project_containers(api, endpoint_id, project):
    flt = json.dumps({"label": [f"com.docker.compose.project={project}"]})
    return api.docker(endpoint_id, "/containers/json", {"all": 1, "filters": flt}) or []


def service_container(containers, service):
    for c in containers:
        if (c.get("Labels") or {}).get("com.docker.compose.service") == service:
            return c
    return None


def wait_deployed(api, sid, timeout=900):
    """Portainer (2.45) answers create/update/start before the deployment finishes: the stack's
    Status is 3 ("deploying") until compose is done. Wait for that, so tests don't hit the old
    containers. Returns the stack."""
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


def env_dict(stack):
    return {e["name"]: e.get("value", "") for e in (stack or {}).get("Env") or [] if "name" in e}


# ---------------------------------------------------------------------- HTTPS to Silo
class Endpoint:
    """Silo as clients see it: TLS to `ip`, certificate checked for `name` against the dev root."""

    def __init__(self, ip, name, root_ca):
        self.ip, self.name = ip, name
        self.ctx = ssl.create_default_context(cafile=str(root_ca))  # only the dev root


class _Conn(http.client.HTTPSConnection):
    def __init__(self, ep, port, timeout):
        super().__init__(ep.ip, port, context=ep.ctx, timeout=timeout)
        self._sni = ep.name

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._sni)


def fetch(ep, port, method, path, headers=None, body=b"", timeout=10):
    """Returns (status, body, peer certificate dict); status None and the reason on failure."""
    conn = _Conn(ep, port, timeout)
    try:
        hdrs = {"Host": f"{ep.name}:{port}"}
        hdrs.update(headers or {})
        conn.request(method, path, body=body if method in ("PUT", "POST") else None, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, data, conn.sock.getpeercert() if conn.sock else {}
    except ssl.SSLCertVerificationError as e:
        return None, f"certificate rejected: {e.verify_message or e}".encode(), {}
    except (OSError, http.client.HTTPException) as e:
        return None, str(e).encode(), {}
    finally:
        conn.close()


def s3(ep, port, method, path, access, secret, body=b""):
    """One AWS Signature V4 request (region us-east-1, path style). Returns (status, body)."""
    amz = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = amz[:8]
    payload = hashlib.sha256(body).hexdigest()
    cpath = urllib.parse.quote(path, safe="/-_.~")
    signed = {"host": f"{ep.name}:{port}", "x-amz-content-sha256": payload, "x-amz-date": amz}
    names = ";".join(sorted(signed))
    canonical = "\n".join(
        [method, cpath, ""] + [f"{k}:{signed[k]}" for k in sorted(signed)] + ["", names, payload]
    )
    scope = f"{day}/us-east-1/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (day, "us-east-1", "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers = {
        "x-amz-content-sha256": payload,
        "x-amz-date": amz,
        "Authorization": f"AWS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders={names}, Signature={sig}",
    }
    status, data, _cert = fetch(ep, port, method, cpath, headers=headers, body=body, timeout=15)
    return status, data


def plain_http_status(ip, port):
    try:
        with urllib.request.urlopen(f"http://{ip}:{port}/minio/health/live", timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        return None


def s3_error(body):
    text = body.decode(errors="replace")

    def tag(name):
        if f"<{name}>" not in text:
            return ""
        return text.split(f"<{name}>", 1)[1].split(f"</{name}>", 1)[0]

    code = tag("Code")
    out = f"{code}: {tag('Message')}" if code else text.strip()[:200]
    if code == "RequestTimeTooSkewed":
        out += " (this PC's clock and the VM's differ by more than 15 minutes)"
    return out


def cert_summary(cert):
    issuer = dict(x[0] for x in cert.get("issuer", ())).get("commonName", "?")
    sans = [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"]
    ends = datetime.datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), datetime.timezone.utc)
    days = (ends - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 86400
    return issuer, sans, ends, days, cert.get("serialNumber", "?")


def served_serial(ep, port):
    status, _body, cert = fetch(ep, port, "GET", "/minio/health/live", timeout=5)
    return cert.get("serialNumber") if status == 200 and cert else None


def run_tests(ep, api_port, console_port, user, password):
    step(f"Waiting for Silo on https://{ep.name}:{api_port} (connecting to {ep.ip})")
    status, body, cert = None, b"", {}
    for _ in range(90):
        status, body, cert = fetch(ep, api_port, "GET", "/minio/health/live", timeout=3)
        if status == 200 or body.startswith(b"certificate rejected"):
            break
        time.sleep(1)
    if status != 200:
        bad(f"health/live -> {status or body.decode(errors='replace')} (see the container logs in Portainer)")
        return
    issuer, sans, ends, days, serial = cert_summary(cert)
    ok(f"certificate verified for {ep.name}: issuer '{issuer}', names {', '.join(sans)}")
    msg = f"valid until {ends:%Y-%m-%d %H:%M} UTC ({days:.0f} days left), serial {serial}"
    ok(msg) if days > 7 else bad(msg + " - renewal isn't working (logs of the certs service)")
    ok("health/live -> 200")

    status, _, _ = fetch(ep, api_port, "GET", "/minio/health/ready")
    ok("health/ready -> 200") if status == 200 else bad(f"health/ready -> {status or 'no answer'}")

    status, body, _ = fetch(ep, console_port, "GET", "/")
    if status == 200 and b"<html" in body.lower():
        ok(f"console answers on https://{ep.name}:{console_port}")
    else:
        bad(f"console {console_port} -> {status or body.decode(errors='replace')}")

    status = plain_http_status(ep.ip, api_port)
    ok(f"plain HTTP refused ({status or 'no answer'})") if status != 200 else bad("plain HTTP still answers 200")

    if password is None:
        warn("no root password known: signed S3 checks skipped (set SILO_ROOT_PASSWORD)")
        return

    status, body = s3(ep, api_port, "GET", "/", user, password)
    if status != 200:
        bad(f"ListBuckets as {user} -> {status or 'no answer'} {s3_error(body)}")
        return
    count = body.count(b"<Bucket>")
    ok(f"signed ListBuckets as {user} -> 200 ({count} bucket{'s' if count != 1 else ''})")

    bucket = f"lpve-selftest-{secrets.token_hex(4)}"
    obj = f"/{bucket}/hello.txt"
    data = f"Local-PVE Silo self-test {datetime.datetime.now().isoformat()}\n".encode()
    created = False
    try:
        status, body = s3(ep, api_port, "PUT", f"/{bucket}", user, password)
        if status != 200:
            bad(f"create bucket {bucket} -> {status} {s3_error(body)}")
            return
        created = True
        status, body = s3(ep, api_port, "PUT", obj, user, password, body=data)
        if status != 200:
            bad(f"put object -> {status} {s3_error(body)}")
            return
        status, body = s3(ep, api_port, "GET", obj, user, password)
        if status == 200 and body == data:
            ok(f"bucket round trip: create, put, get ({len(data)} bytes, same content)")
        else:
            bad(f"get object -> {status}, content {'differs' if status == 200 else s3_error(body)}")
    finally:
        if created:
            s3(ep, api_port, "DELETE", obj, user, password)
            status, body = s3(ep, api_port, "DELETE", f"/{bucket}", user, password)
            if status == 204:
                ok(f"throwaway bucket {bucket} deleted")
            else:
                bad(f"could not delete {bucket} -> {status} {s3_error(body)}; remove it in the console")


def read_env_file(path):
    """KEY=VALUE lines; # comments, blank lines and optional surrounding quotes allowed."""
    out = {}
    if not path.is_file():
        return out
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not key.strip():
            die(f"{path.name} line {n}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def root_fingerprint(path):
    try:
        pem = Path(path).read_text(encoding="ascii")
    except OSError as e:
        die(f"can't read the dev CA root {path}: {e} (pass --root-ca)")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


# ---------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(
        description="Provision the dev Silo (S3, HTTPS) stack through Portainer's API and test it.",
        epilog="Credentials come from the environment: PORTAINER_API_KEY (Portainer -> My account -> "
        "Access tokens), or PORTAINER_USER/PORTAINER_PASSWORD (prompted if unset). "
        "Root login (never made up): --root-user / SILO_ROOT_USER + SILO_ROOT_PASSWORD, else "
        "LPVE_ADMIN_USER + LPVE_ADMIN_PASSWORD, else .env, else the stack's current one, else asked; "
        "otherwise the script stops. A new one replaces the stack's.",
    )
    p.add_argument("--portainer", default="https://10.0.0.101:9443", help="Portainer URL (default: %(default)s)")
    p.add_argument("--ca-file", help="verify Portainer's TLS certificate against this CA file "
                   "(default: not verified; Portainer's own certificate is self-signed)")
    p.add_argument("--endpoint", help="Portainer environment name or id (default: the only Docker one)")
    p.add_argument("--stack", default="lpve-silo", help="stack name (default: %(default)s)")
    p.add_argument("--tag", help=f"Silo image tag (default: kept, else {DEFAULTS['SILO_TAG']})")
    p.add_argument("--bind-ip", help=f"host address to publish on (default: kept, else {DEFAULTS['SILO_BIND_IP']})")
    p.add_argument("--api-port", type=int, help=f"S3 API host port (default: kept, else {DEFAULTS['SILO_API_PORT']})")
    p.add_argument("--console-port", type=int, help=f"console host port (default: kept, else {DEFAULTS['SILO_CONSOLE_PORT']})")
    p.add_argument("--root-user", help="root user name (default: SILO_ROOT_USER, LPVE_ADMIN_USER, .env, "
                   "the stack's current one, else asked)")
    p.add_argument("--domain", help=f"certificate name; must resolve to the bind address on the CA "
                   f"(default: kept, else {DEFAULTS['SILO_DOMAIN']})")
    p.add_argument("--ca-url", help=f"dev CA URL (default: kept, else {DEFAULTS['SILO_CA_URL']})")
    p.add_argument("--ca-fingerprint", help="SHA-256 of the dev CA root, pinned by the certs service "
                   "(default: kept, else the current dev CA's)")
    p.add_argument("--root-ca", default=str(DEFAULT_ROOT_CA),
                   help="dev CA root used to check Silo's certificate (default: ../ACME/out/root_ca.crt)")
    p.add_argument("--renew-cert", action="store_true",
                   help="order a new certificate now and check Silo serves it without a restart")
    p.add_argument("--pull", action="store_true", help="pull the images again when updating")
    p.add_argument("--test-host", help="address to connect to for the tests (default: the bind address)")
    p.add_argument("--check-only", action="store_true", help="don't deploy, only run the tests")
    args = p.parse_args()
    if args.check_only and args.renew_cert:
        die("--renew-cert deploys; it can't be combined with --check-only")

    if not COMPOSE_FILE.is_file():
        die(f"{COMPOSE_FILE} not found (keep the script next to docker-compose.yml)")
    compose = COMPOSE_FILE.read_text(encoding="utf-8").replace("\r\n", "\n")

    step(f"Signing in to Portainer at {args.portainer}")
    api = Portainer(args.portainer, args.ca_file)
    try:
        ok(f"signed in with {api.sign_in()}")
        ep_info = pick_endpoint(api, args.endpoint)
        eid = ep_info["Id"]
        ok(f"environment {eid} '{ep_info.get('Name')}' ({DOCKER_ENV_TYPES.get(ep_info.get('Type'), ep_info.get('Type'))})")
        stack = find_stack(api, args.stack, eid)
    except PortainerError as e:
        die(str(e))

    current = env_dict(stack)
    # Precedence: options > process environment > .env file > the stack's current value > default.
    file_env = read_env_file(ENV_FILE)
    setting = lambda k: os.environ.get(k) or file_env.get(k)  # noqa: E731
    given = {
        "SILO_TAG": args.tag,
        "SILO_BIND_IP": args.bind_ip,
        "SILO_API_PORT": str(args.api_port) if args.api_port else None,
        "SILO_CONSOLE_PORT": str(args.console_port) if args.console_port else None,
        "SILO_DOMAIN": args.domain,
        "SILO_CA_URL": args.ca_url,
        "SILO_CA_FINGERPRINT": args.ca_fingerprint.lower().replace(":", "") if args.ca_fingerprint else None,
    }
    # Variables added to the stack in Portainer's UI stay; ours are filled in over them.
    env = dict(current)
    env.update({k: given.get(k) or setting(k) or current.get(k) or DEFAULTS[k] for k in DEFAULTS})
    if args.renew_cert:
        env["SILO_CERT_FORCE"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # Root login: given by the operator, never made up.
    user = (args.root_user or os.environ.get("SILO_ROOT_USER") or os.environ.get("LPVE_ADMIN_USER")
            or file_env.get("SILO_ROOT_USER") or current.get("SILO_ROOT_USER"))
    pw = (os.environ.get("SILO_ROOT_PASSWORD") or os.environ.get("LPVE_ADMIN_PASSWORD")
          or file_env.get("SILO_ROOT_PASSWORD") or current.get("SILO_ROOT_PASSWORD"))
    if not args.check_only and (not user or not pw):
        if not sys.stdin.isatty():
            die("no Silo root login: set SILO_ROOT_USER and SILO_ROOT_PASSWORD (or LPVE_ADMIN_USER and "
                "LPVE_ADMIN_PASSWORD); this script doesn't make one up")
        user = user or input("Silo root user: ").strip()
        if not pw:
            pw = getpass.getpass(f"Password for {user} (8+ characters): ")
            if getpass.getpass("Again: ") != pw:
                die("the passwords don't match")
    if user:
        env["SILO_ROOT_USER"] = user
    if pw:
        env["SILO_ROOT_PASSWORD"] = pw

    fp = root_fingerprint(args.root_ca)
    if fp != env["SILO_CA_FINGERPRINT"].lower():
        die(f"{args.root_ca} has SHA-256 {fp}, but the stack pins {env['SILO_CA_FINGERPRINT']}")
    test_ip = args.test_host or (env["SILO_BIND_IP"] if env["SILO_BIND_IP"] not in ("0.0.0.0", "::")
                                 else urllib.parse.urlsplit(args.portainer).hostname)
    silo = Endpoint(test_ip, env["SILO_DOMAIN"], args.root_ca)
    api_port, console_port = int(env["SILO_API_PORT"]), int(env["SILO_CONSOLE_PORT"])

    renewed_ok = None
    if not args.check_only:
        if len(user) < 3:
            die("the root user needs 3+ characters")
        if len(pw) < 8:
            die(f"Silo needs a root password of 8+ characters (this one has {len(pw)}): give Silo its own "
                "in SILO_ROOT_PASSWORD")
        if len({api_port, console_port, ACME_PORT}) != 3:
            die(f"--api-port, --console-port and the ACME port {ACME_PORT} must all differ")

        try:
            step("Checking the Docker host")
            ours = project_containers(api, eid, args.stack)
            if ours and not stack:
                die(f"containers of a Compose project '{args.stack}' exist but Portainer has no such "
                    f"stack (started outside Portainer?). Remove them first: on the VM, "
                    f"docker compose -p {args.stack} down (the volumes stay)")
            our_ids = {c["Id"] for c in ours}
            clash = []
            for c in api.docker(eid, "/containers/json") or []:
                if c["Id"] in our_ids:
                    continue
                for port in c.get("Ports") or []:
                    if port.get("PublicPort") in (api_port, console_port, ACME_PORT) and \
                            port.get("IP", "") in ("", "0.0.0.0", "::", env["SILO_BIND_IP"]):
                        clash.append(f"{port['PublicPort']} held by {c['Names'][0].lstrip('/')}")
            if clash:
                die("host port taken: " + "; ".join(sorted(set(clash))) + " (pick others with --api-port/--console-port)")
            ok(f"ports {ACME_PORT} (ACME), {api_port} (S3), {console_port} (console) on {env['SILO_BIND_IP']} are free or ours")

            before = service_container(ours, SERVICE)
            old_serial = served_serial(silo, api_port) if args.renew_cert else None

            body_env = [{"name": k, "value": v} for k, v in env.items()]
            if stack is None:
                step(f"Creating stack '{args.stack}' through Portainer (includes the first certificate order)")
                stack = api.call("POST", "/stacks/create/standalone/string", query={"endpointId": eid},
                                 body={"name": args.stack, "stackFileContent": compose, "env": body_env},
                                 timeout=900)
                stack = wait_deployed(api, stack["Id"])
                ok(f"stack {stack['Id']} created")
            else:
                sid = stack["Id"]
                old = (api.call("GET", f"/stacks/{sid}/file") or {}).get("StackFileContent", "").replace("\r\n", "\n")
                if old != compose or current != env or args.pull:
                    what = sorted(k for k in env if current.get(k) != env[k])
                    step(f"Updating stack '{args.stack}' ({sid})")
                    api.call("PUT", f"/stacks/{sid}", query={"endpointId": eid}, timeout=900,
                             body={"stackFileContent": compose, "env": body_env,
                                   "prune": True, "pullImage": bool(args.pull)})
                    detail = ["stack file"] if old != compose else []
                    if what:
                        names = ", ".join(what).replace("SILO_ROOT_PASSWORD", "root password")
                        detail.append("variables " + names.replace("SILO_CERT_FORCE", "certificate renewal"))
                    stack = wait_deployed(api, sid)
                    ok("redeployed: " + (", ".join(detail) or "images pulled again"))
                else:
                    ok(f"stack '{args.stack}' ({sid}) is already up to date")
                if stack.get("Status") == 2:  # stopped in Portainer
                    api.call("POST", f"/stacks/{sid}/start", query={"endpointId": eid}, timeout=600)
                    wait_deployed(api, sid)
                    ok("stack was stopped: started it")

            step("Waiting for the containers")
            state = {}
            for _ in range(240):
                cs = project_containers(api, eid, args.stack)
                certs, main_c = service_container(cs, CERTS_SERVICE), service_container(cs, SERVICE)
                state = {
                    CERTS_SERVICE: (certs or {}).get("Status", "missing"),
                    SERVICE: (main_c or {}).get("State", "missing"),
                }
                if "(healthy)" in state[CERTS_SERVICE] and state[SERVICE] == "running":
                    break
                time.sleep(1)
            else:
                die(f"containers not ready: {state} (see their logs in Portainer)")
            ok(f"{certs['Names'][0].lstrip('/')}: {certs['Status']}")
            ok(f"{main_c['Names'][0].lstrip('/')}: running ({main_c['Image']})")

            if args.renew_cert:
                step("Checking that Silo serves the new certificate")
                new_serial = None
                for _ in range(120):
                    new_serial = served_serial(silo, api_port)
                    if new_serial and new_serial != old_serial:
                        break
                    time.sleep(2)
                restarted = before is not None and main_c["Id"] != before["Id"]
                if new_serial and new_serial != old_serial:
                    how = "after being recreated" if restarted else "without a restart (reloaded the files)"
                    ok(f"serial {old_serial or '(none)'} -> {new_serial}, {how}")
                    renewed_ok = not restarted
                else:
                    bad(f"Silo still serves serial {new_serial or '(none)'}: it didn't pick up the new "
                        f"certificate (restart the silo container in Portainer)")
        except PortainerError as e:
            die(str(e))
    elif stack is None:
        warn(f"Portainer has no stack '{args.stack}' on this environment; testing {test_ip} anyway")

    run_tests(silo, api_port, console_port, env.get("SILO_ROOT_USER"), pw)

    print()
    if FAILS:
        print(f"{FAILS} check(s) failed. Logs: Portainer -> Stacks -> {args.stack} -> {SERVICE} / {CERTS_SERVICE}")
        sys.exit(1)
    name = env["SILO_DOMAIN"]
    print(f"Silo is up over HTTPS (stack '{args.stack}', managed by Portainer).")
    print(f"  S3 API   https://{name}:{api_port}   (path-style, region us-east-1)")
    print(f"  Console  https://{name}:{console_port}")
    print(f"  Root     {env['SILO_ROOT_USER']}")
    print(f"  Clients need {name} -> {env['SILO_BIND_IP']} and must trust the dev CA root ({Path(args.root_ca).name}).")
    if renewed_ok:
        print("  Certificate renewal checked: Silo picked up the new files without a restart.")
    print("  For apps, create an access key in the console instead of using the root login.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
