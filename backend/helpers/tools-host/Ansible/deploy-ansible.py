#!/usr/bin/env python3
"""deploy-ansible.py - provision the Local-PVE dev Ansible server, set it up and test it.

Stack "lpve-ansible": Semaphore UI (runs playbooks), Gitea (holds them), ARA (records every run),
PostgreSQL (Semaphore's database). Standard library only, Python 3.8+.

Two ways to run it:
  default   from this PC through Portainer's API (PORTAINER_API_KEY, or PORTAINER_USER +
            PORTAINER_PASSWORD / prompt). Portainer creates and owns the stack.
  --local   on the Docker host itself, as root: Docker over /var/run/docker.sock and
            `docker compose`; files and secrets in /opt/lpve-ansible (.env, mode 0600).
            Portainer then lists it as a stack it can only partly control.

Steps (every one safe to re-run):
  1. Builds the Semaphore image from image/ (+ the dev CA root from ../ACME/out) through the
     Docker API, tagged lpve/semaphore:<version>-<hash of image/>; skipped when it exists.
  2. Checks the host ports, then creates or updates the stack. The admin login of Semaphore
     and Gitea is the operator's (never made up: --admin-user / LPVE_ADMIN_USER and
     LPVE_ADMIN_PASSWORD, else the stack's current one, else asked; otherwise it stops). A new
     login on an existing stack renames the old users and sets the password. Only internal
     secrets nobody signs in with (database password, key encryption) are generated, once.
  3. Gitea: the admin, private repo <admin>/ansible filled from repo/. Files
     missing there are added; files that differ are only reported (--force-repo overwrites).
  4. Semaphore: project "Local-PVE" with keys, the repository, environment "Local-PVE",
     three inventories and one template per starter playbook. Existing items are kept;
     values given in the environment (see --help) update the "Local-PVE" environment.
  5. Tests: Semaphore, Gitea and ARA answer; runs the "Smoke test" template and checks that
     ARA recorded it. --check-only runs only this step.
"""

import argparse
import base64
import getpass
import hashlib
import http.client
import http.cookiejar
import io
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import string
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPOSE_FILE = HERE / "docker-compose.yml"
IMAGE_DIR = HERE / "image"
REPO_DIR = HERE / "repo"
CA_FILE = HERE.parent / "ACME" / "out" / "root_ca.crt"
OUT_DIR = HERE / "out"
LOCAL_DIR = Path("/opt/lpve-ansible")

DEFAULTS = {
    "SEMAPHORE_TAG": "v2.20.24",
    "GITEA_TAG": "28.4.0",
    "ARA_IMAGE": "recordsansible/ara-api@sha256:9dfd6e18f474c2437081a0397310a264aa368b8364aea772c3b5b22bdd788cf5",  # ARA 1.8.0
    "POSTGRES_TAG": "16-alpine",
    "ANSIBLE_BIND_IP": "10.0.0.101",
    "SEMAPHORE_PORT": "3000",
    "GITEA_PORT": "3001",
    "ARA_PORT": "3002",
    "DNS_SERVER": "10.0.0.101",
    "PVE_IP": "10.0.0.100",
    "LPVE_DOMAIN": "home.lab",
    "LPVE_CA_URL": "https://10.0.0.101:9000",
    "LPVE_DNS_HOSTS_FILE": "/opt/lpve-tools/dns/home.lab.hosts",
    "TZ": "UTC",
}
# Internal secrets nobody signs in with: generated once, kept in the stack. Logins never are.
INTERNAL_SECRETS = ("SEMAPHORE_DB_PASS", "SEMAPHORE_ACCESS_KEY_ENCRYPTION")
SERVICES = ("postgres", "semaphore", "ara", "gitea")
GITEA_ADMIN = None            # the operator's admin user; set in main()
GITEA_LEGACY_ADMIN = "lpve-admin"  # what older versions of this script called Gitea's admin
GITEA_REPO = "ansible"
PROJECT = "Local-PVE"
DOCKER_ENV_TYPES = {1: "Docker", 2: "Docker agent", 4: "Edge agent"}

# Semaphore environment "Local-PVE": (variable, secret?, default). Given in this script's
# environment, a value is written there; otherwise the value already in Semaphore stays, and a
# missing one gets the default. {domain}, {dns}, {ca_url}, {hosts_file} come from the stack's
# settings (--domain, --dns-server, --ca-url, --dns-hosts-file).
SEM_ENV = [
    ("LPVE_DOMAIN", False, "{domain}"),
    ("LPVE_DNS_SERVER", False, "{dns}"),
    ("LPVE_CA_URL", False, "{ca_url}"),
    ("LPVE_DNS_HOSTS_FILE", False, "{hosts_file}"),
    ("PROXMOX_URL", False, "https://pve.{domain}:8006"),
    ("PROXMOX_HOST", False, "pve.{domain}"),
    ("PROXMOX_USER", False, None),
    ("PROXMOX_TOKEN_ID", False, None),
    ("PROXMOX_TOKEN_SECRET", True, None),
    ("PROXMOX_VALIDATE_CERTS", False, "false"),
    ("LPVE_URL", False, None),
    ("LPVE_USER", False, None),
    ("LPVE_PASSWORD", True, None),
    ("LPVE_AGENT_SERVER", False, None),
    ("LPVE_ENROLL_TOKEN", True, None),
    ("AWS_ENDPOINT_URL", False, "https://silo.{domain}:9100"),
    ("AWS_CA_BUNDLE", False, "/etc/ssl/certs/ca-certificates.crt"),
    ("AWS_DEFAULT_REGION", False, "us-east-1"),
    ("AWS_ACCESS_KEY_ID", True, None),
    ("AWS_SECRET_ACCESS_KEY", True, None),
    ("WIN_USER", False, None),
    ("WIN_PASSWORD", True, None),
    ("WIN_CONNECTION", False, None),
]

INVENTORIES = [
    ("Static", "inventories/static.yml"),
    ("Proxmox VMs", "inventories/proxmox.proxmox.yml"),
    ("Local-PVE agents", "inventories/agents.lpve_agents.yml"),
]


def _survey(name, title, description, required=True, kind=""):
    return {"name": name, "title": title, "description": description, "required": required, "type": kind}


TARGET = _survey("target", "Target", "Host, group or pattern (e.g. web1, linux, agents_online). "
                 "Hosts in the 'protected' group are always skipped.")
TEMPLATES = [
    ("Smoke test", "playbooks/smoke.yml", "Static", "Checks the Ansible server itself. Changes nothing.", []),
    ("Ping - agents", "playbooks/ping.yml", "Local-PVE agents", "Connects to every agent machine.", []),
    ("Ping - Proxmox VMs", "playbooks/ping.yml", "Proxmox VMs", "Connects to every VM with an IP.", []),
    ("Facts report - agents", "playbooks/facts-report.yml", "Local-PVE agents", "OS, CPUs, memory, uptime, IPs.", []),
    ("Windows info - agents", "playbooks/windows-info.yml", "Local-PVE agents", "Build, updates, reboot, Defender, RDP.", []),
    ("Proxmox VM info", "playbooks/proxmox-vm-info.yml", "Static", "Lists VMs through the Proxmox API.", []),
    ("Proxmox snapshot", "playbooks/proxmox-snapshot.yml", "Static", "Takes, rolls back or deletes a snapshot.", [
        _survey("vmid", "VM id", "", kind="int"),
        _survey("snapname", "Snapshot name", "Empty: ansible-<date> (needed for rollback/absent)", required=False),
        _survey("state", "present | rollback | absent", "", required=False)]),
    ("OS updates", "playbooks/os-updates.yml", "Local-PVE agents", "apt / dnf / Windows Update.", [
        TARGET, _survey("reboot", "Reboot if needed (true/false)", "", required=False)]),
    ("Linux baseline", "playbooks/baseline.yml", "Proxmox VMs", "Tools, QEMU guest agent, time.", [TARGET]),
    ("Trust the dev CA", "playbooks/trust-dev-ca.yml", "Local-PVE agents", "Adds the step-ca root to the trust store.", [TARGET]),
    ("Use the dev DNS for home.lab", "playbooks/use-dev-dns.yml", "Local-PVE agents",
     "Only *.home.lab goes to 10.0.0.101; other names keep the host's DNS.", [
         TARGET, _survey("state", "present | absent", "", required=False)]),
    ("Install the Local-PVE agent", "playbooks/install-lpve-agent.yml", "Proxmox VMs",
     "Installs and enrolls the agent (token from LPVE_ENROLL_TOKEN or below).", [
         TARGET, _survey("enroll_token", "Enrollment token", "Empty: LPVE_ENROLL_TOKEN", required=False)]),
    ("Dev DNS record", "playbooks/dns-record.yml", "Static", "Adds or removes <record>.home.lab.", [
        _survey("record", "Name (without .home.lab)", ""),
        _survey("ip", "IPv4 address", "Not needed for absent", required=False),
        _survey("state", "present | absent", "", required=False)]),
    ("Dev certificate (ACME)", "playbooks/acme-cert.yml", "Local-PVE agents", "certbot against step-ca.", [
        TARGET, _survey("cert_name", "Name", "e.g. web1.home.lab")]),
    ("Backup to Silo", "playbooks/s3-backup.yml", "Local-PVE agents", "tar.gz of folders to Silo S3.", [
        TARGET, _survey("backup_paths", "Folders", "Comma-separated, e.g. /etc,/opt/app"),
        _survey("backup_bucket", "Bucket", "Default lpve-backups", required=False)]),
]

FAILS = 0
ANSI = re.compile(r"\x1b\[[0-9;]*m")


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


def gen_secret(n=24):
    abc = string.ascii_letters + string.digits
    return "".join(secrets.choice(abc) for _ in range(n))


# ---------------------------------------------------------------------- HTTP
class HttpError(Exception):
    def __init__(self, msg, status=None, body=b""):
        super().__init__(msg)
        self.status = status
        self.body = body


def _error_text(raw):
    text = raw.decode(errors="replace").strip()
    try:
        j = json.loads(text)
        if isinstance(j, dict):
            text = j.get("details") or j.get("message") or j.get("error") or j.get("detail") or text
    except ValueError:
        pass
    return str(text)[:300]


def http_call(opener, method, url, body=None, headers=None, timeout=60, ctx=None):
    """Returns (status, bytes). body: dict/list -> JSON, bytes -> as is. Raises HttpError on 4xx/5xx."""
    headers = dict(headers or {})
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        data = body
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        if opener is not None:
            resp = opener.open(req, timeout=timeout)
        else:
            resp = urllib.request.urlopen(req, timeout=timeout, context=ctx)
        with resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        raise HttpError(f"{method} {urllib.parse.urlsplit(url).path}: HTTP {e.code}: {_error_text(raw)}",
                        e.code, raw) from None
    except (urllib.error.URLError, OSError) as e:
        raise HttpError(f"{method} {urllib.parse.urlsplit(url).path}: {getattr(e, 'reason', e)}") from None


def jload(raw):
    return json.loads(raw) if raw and raw.strip() else None


def wait_http(url, want=200, seconds=120, contains=None):
    end = time.time() + seconds
    last = None
    while time.time() < end:
        try:
            status, body = http_call(None, "GET", url, timeout=5)
            if status == want and (contains is None or contains in body):
                return True, status
            last = status
        except HttpError as e:
            last = e.status or str(e)
        time.sleep(2)
    return False, last


# ---------------------------------------------------------------------- Docker access
class Docker:
    """The Docker Engine API, either through Portainer's proxy or the local socket."""

    def raw(self, method, path, query=None, body=None, headers=None, timeout=60):
        raise NotImplementedError

    def get(self, path, query=None):
        return jload(self.raw("GET", path, query)[1])

    def post(self, path, body=None, query=None, timeout=60):
        return jload(self.raw("POST", path, query, body if body is not None else {}, timeout=timeout)[1])

    def image_exists(self, tag):
        # A list with a filter, not /images/{name}/json: Portainer's proxy refuses an encoded "/"
        # in the name with 403 "access denied to resource".
        found = self.get("/images/json", {"filters": json.dumps({"reference": [tag]})}) or []
        return any(tag in (img.get("RepoTags") or []) for img in found)

    def build(self, context_tar, tag, buildargs):
        query = {"t": tag, "buildargs": json.dumps(buildargs), "rm": "1", "forcerm": "1", "pull": "1"}
        _, raw = self.raw("POST", "/build", query, context_tar,
                          headers={"Content-Type": "application/x-tar"}, timeout=1800)
        tail = []
        for line in raw.decode(errors="replace").splitlines():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("error") or msg.get("errorDetail"):
                detail = msg.get("error") or (msg.get("errorDetail") or {}).get("message")
                raise HttpError(f"image build failed: {detail}\n" + "".join(tail[-15:]))
            if msg.get("stream"):
                tail.append(msg["stream"])
        return "".join(tail[-3:]).strip()

    def containers(self, project=None, all_=True):
        query = {"all": 1 if all_ else 0}
        if project:
            query["filters"] = json.dumps({"label": [f"com.docker.compose.project={project}"]})
        return self.get("/containers/json", query) or []

    def exec(self, container_id, cmd, user="", seconds=60):
        """Runs cmd detached in the container and returns its exit code (output is not kept)."""
        ex = self.post(f"/containers/{container_id}/exec",
                       {"Cmd": cmd, "User": user, "AttachStdout": False, "AttachStderr": False})
        self.raw("POST", f"/exec/{ex['Id']}/start", body={"Detach": True, "Tty": False})
        end = time.time() + seconds
        while time.time() < end:
            try:
                info = self.get(f"/exec/{ex['Id']}/json")
            except HttpError as e:
                if e.status in (404, 500):  # container replaced meanwhile: the exec is gone
                    return None
                raise
            if not info.get("Running"):
                return info.get("ExitCode")
            time.sleep(0.5)
        return None


class PortainerDocker(Docker):
    def __init__(self, url, cafile=None):
        self.base = url.rstrip("/")
        self.ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl._create_unverified_context()
        self.headers = {"Accept": "application/json"}
        self.eid = None

    def api(self, method, path, body=None, query=None, timeout=60):
        url = f"{self.base}/api{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        return jload(http_call(None, method, url, body, self.headers, timeout, self.ctx)[1])

    def raw(self, method, path, query=None, body=None, headers=None, timeout=60):
        url = f"{self.base}/api/endpoints/{self.eid}/docker{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        h = dict(self.headers)
        h.update(headers or {})
        return http_call(None, method, url, body, h, timeout, self.ctx)

    def sign_in(self):
        key = os.environ.get("PORTAINER_API_KEY", "").strip()
        if key:
            self.headers["X-API-Key"] = key
            how = "access token (PORTAINER_API_KEY)"
        else:
            user = os.environ.get("PORTAINER_USER", "").strip() or input("Portainer user: ").strip()
            pw = os.environ.get("PORTAINER_PASSWORD") or getpass.getpass(f"Portainer password for {user}: ")
            jwt = self.api("POST", "/auth", {"username": user, "password": pw})["jwt"]
            self.headers["Authorization"] = f"Bearer {jwt}"
            how = f"user {user}"
        self.api("GET", "/endpoints", query={"limit": 1})
        return how

    def pick_endpoint(self, wanted):
        eps = self.api("GET", "/endpoints") or []
        if wanted:
            hits = [e for e in eps if str(e.get("Id")) == wanted or e.get("Name") == wanted]
        else:
            hits = [e for e in eps if e.get("Type") in DOCKER_ENV_TYPES]
        if len(hits) != 1:
            names = ", ".join(f"{e.get('Id')}={e.get('Name')}" for e in eps) or "none"
            die(f"pick the Docker environment with --endpoint (environments: {names})")
        self.eid = hits[0]["Id"]
        return hits[0]


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


class LocalDocker(Docker):
    def __init__(self, sock="/var/run/docker.sock"):
        self.sock = sock

    def raw(self, method, path, query=None, body=None, headers=None, timeout=60):
        url = path + ("?" + urllib.parse.urlencode(query) if query else "")
        h = dict(headers or {})
        data = None
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        conn = _UnixConnection(self.sock, timeout)
        try:
            conn.request(method, url, body=data, headers=h)
            resp = conn.getresponse()
            raw = resp.read()
        except OSError as e:
            raise HttpError(f"{method} {path}: docker socket: {e}") from None
        finally:
            conn.close()
        if resp.status >= 400:
            raise HttpError(f"{method} {path}: HTTP {resp.status}: {_error_text(raw)}", resp.status, raw)
        return resp.status, raw


# ---------------------------------------------------------------------- stack (Portainer or local)
class PortainerStack:
    def __init__(self, api, name):
        self.api, self.name = api, name
        self.stack = None
        for s in api.api("GET", "/stacks") or []:
            if s.get("Name") == name and s.get("EndpointId") == api.eid:
                self.stack = s

    def exists(self):
        return self.stack is not None

    def current_env(self):
        return {e["name"]: e.get("value", "") for e in (self.stack or {}).get("Env") or [] if "name" in e}

    def deploy(self, compose, env, pull=False):
        body_env = [{"name": k, "value": v} for k, v in env.items()]
        if self.stack is None:
            self.stack = self.api.api("POST", "/stacks/create/standalone/string", timeout=900,
                                      query={"endpointId": self.api.eid},
                                      body={"name": self.name, "stackFileContent": compose, "env": body_env})
            return f"stack {self.stack['Id']} created"
        sid = self.stack["Id"]
        old = (self.api.api("GET", f"/stacks/{sid}/file") or {}).get("StackFileContent", "").replace("\r\n", "\n")
        if old != compose or self.current_env() != env or pull:
            self.api.api("PUT", f"/stacks/{sid}", query={"endpointId": self.api.eid}, timeout=900,
                         body={"stackFileContent": compose, "env": body_env, "prune": True, "pullImage": pull})
            msg = f"stack {sid} redeployed"
        else:
            msg = f"stack {sid} already up to date"
        if self.stack.get("Status") == 2:
            self.api.api("POST", f"/stacks/{sid}/start", query={"endpointId": self.api.eid}, timeout=300)
            msg += "; it was stopped: started it"
        return msg


class LocalStack:
    def __init__(self, name, folder=LOCAL_DIR):
        self.name, self.dir = name, folder
        self.env_file = folder / ".env"

    def exists(self):
        return self.env_file.is_file()

    def current_env(self):
        env = {}
        if self.env_file.is_file():
            for line in self.env_file.read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    env[k.strip()] = v
        return env

    def deploy(self, compose, env, pull=False):
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        (self.dir / "docker-compose.yml").write_text(compose)
        fd = os.open(self.env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("# Written by deploy-ansible.py --local. Holds secrets: keep it 0600.\n")
            f.writelines(f"{k}={v}\n" for k, v in env.items())
        cmd = ["docker", "compose", "-p", self.name, "--project-directory", str(self.dir), "up", "-d",
               "--remove-orphans"] + (["--pull", "always"] if pull else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            die("docker compose up failed:\n" + (r.stderr or r.stdout)[-2000:])
        return f"docker compose up in {self.dir}"


# ---------------------------------------------------------------------- image
def build_context(semaphore_tag, ca_file):
    """(tar bytes, tag) for image/ plus the dev CA. The tag carries a hash of everything sent."""
    files = sorted(p for p in IMAGE_DIR.iterdir() if p.is_file())
    if not ca_file.is_file():
        die(f"{ca_file} not found: the image trusts the dev CA (run ACME/setup-acme.sh first, or pass --root-ca)")
    blobs = [(p.name, p.read_bytes().replace(b"\r\n", b"\n")) for p in files]
    blobs.append(("lpve-dev-ca.crt", ca_file.read_bytes().replace(b"\r\n", b"\n")))
    h = hashlib.sha256(semaphore_tag.encode())
    for name, data in blobs:
        h.update(name.encode() + b"\0" + data + b"\0")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in blobs:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, 0
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue(), f"lpve/semaphore:{semaphore_tag}-{h.hexdigest()[:8]}"


# ---------------------------------------------------------------------- Gitea
def repo_files(ca_file):
    out = {}
    for p in sorted(REPO_DIR.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            out[p.relative_to(REPO_DIR).as_posix()] = p.read_bytes().replace(b"\r\n", b"\n")
    out["files/lpve-dev-ca.crt"] = ca_file.read_bytes().replace(b"\r\n", b"\n")
    return out


def git_blob_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Gitea:
    def __init__(self, base, password, user=None):
        self.base = base.rstrip("/")
        self.user = user or GITEA_ADMIN
        cred = base64.b64encode(f"{self.user}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {cred}", "Accept": "application/json"}

    def call(self, method, path, body=None, query=None):
        url = f"{self.base}/api/v1{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        return jload(http_call(None, method, url, body, self.headers, 60)[1])

    def signed_in(self):
        try:
            return (self.call("GET", "/user") or {}).get("login") == self.user
        except HttpError as e:
            if e.status in (401, 403):
                return False
            raise


def migrate_logins(docker, project, sem_base, gitea_base, old, new):
    """Turn the stack's current admin logins (old) into the operator's (new), before the stack is
    redeployed with the new values. old/new: dicts with sem_user, sem_pw, gitea_user, gitea_pw."""
    step("Admin login")
    # Semaphore: rename the old admin and set the password, signed in as the old one.
    s = Semaphore(sem_base)
    try:
        s.login(new["sem_user"], new["sem_pw"], seconds=0)
        ok(f"Semaphore: {new['sem_user']} signs in")
    except HttpError:
        # The old login, or the new name with the old password (an earlier run stopped halfway).
        for name in dict.fromkeys((old["sem_user"], new["sem_user"])):
            try:
                s.login(name, old["sem_pw"], seconds=0)
                break
            except HttpError:
                pass
        else:
            die(f"Semaphore: neither {new['sem_user']} nor the old admin {old['sem_user']} can sign in; "
                f"if the password was changed in Semaphore, give that one in LPVE_ADMIN_PASSWORD")
        me = s.call("GET", "/user") or {}
        uid = me["id"]
        if me.get("username") != new["sem_user"]:
            s.call("PUT", f"/users/{uid}", {"id": uid, "name": me.get("name") or new["sem_user"],
                                            "username": new["sem_user"], "email": me.get("email"),
                                            "alert": bool(me.get("alert")), "admin": True})
            ok(f"Semaphore: admin {me.get('username')} renamed to {new['sem_user']}")
        s.call("POST", f"/users/{uid}/password", {"password": new["sem_pw"], "current_password": old["sem_pw"]})
        Semaphore(sem_base).login(new["sem_user"], new["sem_pw"], seconds=0)
        ok(f"Semaphore: {new['sem_user']} signs in with the new password")
    # Gitea: rename the old admin (as itself); setup_gitea() then sets the password.
    if Gitea(gitea_base, new["gitea_pw"], new["gitea_user"]).signed_in():
        ok(f"Gitea: {new['gitea_user']} signs in")
    elif Gitea(gitea_base, old["gitea_pw"], new["gitea_user"]).signed_in():
        ok(f"Gitea: admin is already {new['gitea_user']} (password set below)")
    elif old["gitea_user"] != new["gitea_user"]:
        g_old = Gitea(gitea_base, old["gitea_pw"], old["gitea_user"])
        if not g_old.signed_in():
            die(f"Gitea: the old admin {old['gitea_user']} can't sign in to be renamed to {new['gitea_user']}")
        g_old.call("POST", f"/admin/users/{old['gitea_user']}/rename", {"new_username": new["gitea_user"]})
        ok(f"Gitea: admin {old['gitea_user']} renamed to {new['gitea_user']} "
           f"(repo now {new['gitea_user']}/{GITEA_REPO})")


def setup_gitea(docker, project, base, password, force, ca_file):
    step(f"Gitea ({base})")
    up, last = wait_http(f"{base}/api/healthz", seconds=180)
    if not up:
        die(f"Gitea did not answer /api/healthz ({last})")
    ok("healthy")
    g = Gitea(base, password)
    if not g.signed_in():
        code = None
        for _attempt in range(8):  # the container may have been replaced by the redeploy just now
            try:
                cid = service_container(docker, project, "gitea")["Id"]
                code = docker.exec(cid, ["gitea", "admin", "user", "create", f"--username={GITEA_ADMIN}",
                                         f"--password={password}", f"--email={GITEA_ADMIN}@home.lab", "--admin",
                                         "--must-change-password=false"], user="git")
                if code != 0:  # exists with another password: set the operator's
                    code = docker.exec(cid, ["gitea", "admin", "user", "change-password", f"--username={GITEA_ADMIN}",
                                             f"--password={password}", "--must-change-password=false"], user="git")
            except HttpError as e:
                if e.status not in (404, 409, 500):
                    raise
                code = f"container gone ({e.status})"
            if g.signed_in():
                break
            time.sleep(5)
        else:
            die(f"could not create or sign in as {GITEA_ADMIN} in Gitea (exec exit code {code})")
        ok(f"admin {GITEA_ADMIN} signs in with the given password")
    else:
        ok(f"admin {GITEA_ADMIN} signs in")

    try:
        g.call("GET", f"/repos/{GITEA_ADMIN}/{GITEA_REPO}")
        ok(f"repository {GITEA_ADMIN}/{GITEA_REPO} exists")
    except HttpError as e:
        if e.status != 404:
            raise
        g.call("POST", "/user/repos", {"name": GITEA_REPO, "private": True, "auto_init": True,
                                       "default_branch": "main",
                                       "description": "Local-PVE playbooks (run by Semaphore UI)"})
        ok(f"repository {GITEA_ADMIN}/{GITEA_REPO} created")

    tree = g.call("GET", f"/repos/{GITEA_ADMIN}/{GITEA_REPO}/git/trees/main",
                  query={"recursive": "true", "per_page": 10000}) or {}
    remote = {e["path"]: e["sha"] for e in tree.get("tree") or [] if e.get("type") == "blob"}
    changes, differ = [], []
    for path, data in repo_files(ca_file).items():
        sha = git_blob_sha(data)
        content = base64.b64encode(data).decode()
        if path not in remote:
            changes.append({"operation": "create", "path": path, "content": content})
        elif remote[path] != sha:
            if force:
                changes.append({"operation": "update", "path": path, "content": content, "sha": remote[path]})
            else:
                differ.append(path)
    if changes:
        g.call("POST", f"/repos/{GITEA_ADMIN}/{GITEA_REPO}/contents",
               {"branch": "main", "files": changes,
                "message": f"deploy-ansible.py: {len(changes)} starter file(s)"})
        new = sum(c["operation"] == "create" for c in changes)
        ok(f"pushed {len(changes)} file(s) in one commit: {new} new, {len(changes) - new} updated")
    else:
        ok("repository already has every starter file")
    if differ:
        warn(f"{len(differ)} file(s) differ from repo/ and were kept (edited in Gitea? --force-repo "
             f"overwrites): {', '.join(differ[:8])}{' ...' if len(differ) > 8 else ''}")
    return g


def gitea_token(g):
    """A fresh read-only token named 'semaphore' (Gitea shows a token's value only once)."""
    try:
        g.call("DELETE", f"/users/{GITEA_ADMIN}/tokens/semaphore")
    except HttpError as e:
        if e.status != 404:
            raise
    return g.call("POST", f"/users/{GITEA_ADMIN}/tokens", {"name": "semaphore", "scopes": ["read:repository"]})["sha1"]


# ---------------------------------------------------------------------- Semaphore
class Semaphore:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, timeout=60):
        return jload(http_call(self.opener, method, f"{self.base}/api{path}", body,
                               {"Accept": "application/json"}, timeout)[1])

    def login(self, user, password, seconds=90):
        end = time.time() + seconds
        while True:
            try:
                self.call("POST", "/auth/login", {"auth": user, "password": password})
                return
            except HttpError as e:
                if time.time() > end or e.status not in (None, 401, 500, 502, 503):
                    raise
                time.sleep(3)


def ssh_keypair(user):
    """(private, public) from ANSIBLE_SSH_KEY, else a new ed25519 pair made with ssh-keygen."""
    given = os.environ.get("ANSIBLE_SSH_KEY", "").strip()
    if given:
        priv = Path(given).read_text()
        pub_path = Path(given + ".pub")
        return priv, pub_path.read_text().strip() if pub_path.is_file() else None
    if not shutil.which("ssh-keygen"):
        return None, None
    tmp = tempfile.mkdtemp(prefix="lpve-ansible-")
    try:
        key = os.path.join(tmp, "id")
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"lpve-ansible-{user}", "-f", key],
                       check=True, capture_output=True)
        return Path(key).read_text(), Path(key + ".pub").read_text().strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def by_name(items, name):
    for it in items or []:
        if it.get("name") == name:
            return it
    return None


def setup_semaphore(base, admin, password, gitea, ssh_user, pub_dir, ctx):
    step(f"Semaphore ({base})")
    up, last = wait_http(f"{base}/api/ping", seconds=180, contains=b"pong")
    if not up:
        die(f"Semaphore did not answer /api/ping ({last})")
    s = Semaphore(base)
    s.login(admin, password)
    ok(f"signed in as {admin}")

    proj = by_name(s.call("GET", "/projects"), PROJECT)
    if proj is None:
        proj = s.call("POST", "/projects", {"name": PROJECT, "alert": False, "max_parallel_tasks": 0})
        ok(f"project '{PROJECT}' created")
    pid = proj["id"]
    P = f"/project/{pid}"

    keys = s.call("GET", f"{P}/keys") or []
    none_key = by_name(keys, "None") or by_name(keys, "none")  # Semaphore makes "None" with a project
    if none_key is None:
        none_key = s.call("POST", f"{P}/keys", {"name": "none", "type": "none", "project_id": pid})
    git_key = by_name(keys, "gitea")
    if git_key is None:
        token = gitea_token(gitea)
        git_key = s.call("POST", f"{P}/keys", {"name": "gitea", "type": "login_password", "project_id": pid,
                                               "login_password": {"login": GITEA_ADMIN, "password": token}})
        ok("key 'gitea' (read-only Gitea token)")
    ssh_key = by_name(keys, "ansible-ssh")
    public = None
    if ssh_key is None:
        priv, public = ssh_keypair(ssh_user)
        if priv:
            ssh_key = s.call("POST", f"{P}/keys", {"name": "ansible-ssh", "type": "ssh", "project_id": pid,
                                                   "ssh": {"login": ssh_user, "private_key": priv, "passphrase": ""}})
            ok(f"key 'ansible-ssh' (SSH as {ssh_user})")
            if public:
                pub_dir.mkdir(parents=True, exist_ok=True)
                (pub_dir / "ansible-ssh.pub").write_text(public + "\n")
        else:
            warn("no ssh-keygen and no ANSIBLE_SSH_KEY: inventories use the 'none' key")
    ok(f"keys: {', '.join(k['name'] for k in s.call('GET', f'{P}/keys') or [])}")

    repo = by_name(s.call("GET", f"{P}/repositories"), "ansible (Gitea)")
    git_url = f"http://gitea:3000/{GITEA_ADMIN}/{GITEA_REPO}.git"
    if repo is None:
        repo = s.call("POST", f"{P}/repositories", {
            "name": "ansible (Gitea)", "project_id": pid, "git_branch": "main", "ssh_key_id": git_key["id"],
            "git_url": git_url})
        ok("repository 'ansible (Gitea)'")
    elif repo.get("git_url") != git_url:
        s.call("PUT", f"{P}/repositories/{repo['id']}", {
            "id": repo["id"], "name": repo["name"], "project_id": pid, "git_branch": repo.get("git_branch") or "main",
            "ssh_key_id": repo.get("ssh_key_id") or git_key["id"], "git_url": git_url})
        ok(f"repository 'ansible (Gitea)' now {git_url}")

    given = {name: os.environ[name] for name, _s, _d in SEM_ENV if os.environ.get(name)}
    envs = s.call("GET", f"{P}/environment") or []
    env = by_name(envs, PROJECT)
    plain = {n: given.get(n, (d or "").format(**ctx)) for n, secret, d in SEM_ENV
             if not secret and (given.get(n) or d)}
    secret_vals = {n: given[n] for n, secret, _d in SEM_ENV if secret and n in given}
    if env is None:
        env = s.call("POST", f"{P}/environment", {
            "name": PROJECT, "project_id": pid, "json": "{}", "env": json.dumps(plain),
            "secrets": [{"type": "env", "name": n, "secret": v, "operation": "create"} for n, v in secret_vals.items()]})
        ok(f"environment '{PROJECT}' ({len(plain)} variables, {len(secret_vals)} secrets)")
    else:
        full = s.call("GET", f"{P}/environment/{env['id']}") or env
        old = jload((full.get("env") or "{}").encode()) or {}
        merged = dict(old)
        merged.update({n: v for n, v in plain.items() if n in given or n not in old})
        have = {x.get("name"): x for x in full.get("secrets") or []}
        sec_ops = []
        for n, v in secret_vals.items():
            if n in have:
                sec_ops.append({"id": have[n]["id"], "type": "env", "name": n, "secret": v, "operation": "update"})
            else:
                sec_ops.append({"type": "env", "name": n, "secret": v, "operation": "create"})
        if merged != old or sec_ops:
            s.call("PUT", f"{P}/environment/{env['id']}", {
                "id": env["id"], "name": PROJECT, "project_id": pid, "json": full.get("json") or "{}",
                "env": json.dumps(merged), "secrets": sec_ops})
            ok(f"environment '{PROJECT}' updated ({', '.join(sorted(set(given)))})")
        else:
            ok(f"environment '{PROJECT}' unchanged")
    missing = [n for n, _s, d in SEM_ENV if not d and n not in given]
    if missing:
        names = ", ".join(missing)
        print(f"       (not set here, kept as they are in Semaphore: {names})")

    inv_key = (ssh_key or none_key)["id"]
    invs = s.call("GET", f"{P}/inventory") or []
    inv_ids = {}
    for name, path in INVENTORIES:
        inv = by_name(invs, name)
        if inv is None:
            inv = s.call("POST", f"{P}/inventory", {
                "name": name, "project_id": pid, "type": "file", "inventory": path,
                "repository_id": repo["id"], "ssh_key_id": inv_key, "become_key_id": None})
            ok(f"inventory '{name}' ({path})")
        inv_ids[name] = inv["id"]

    tpls = s.call("GET", f"{P}/templates") or []
    tpl_ids, made = {}, 0
    for name, playbook, inv_name, desc, survey in TEMPLATES:
        tpl = by_name(tpls, name)
        if tpl is None:
            tpl = s.call("POST", f"{P}/templates", {
                "project_id": pid, "name": name, "playbook": playbook, "description": desc,
                "inventory_id": inv_ids[inv_name], "repository_id": repo["id"], "environment_id": env["id"],
                "app": "ansible", "type": "", "arguments": "[]", "survey_vars": survey})
            made += 1
        tpl_ids[name] = tpl["id"]
    ok(f"templates: {len(tpl_ids)} ({made} new)")
    return s, pid, tpl_ids, public


def run_smoke(s, pid, template_id, ara_base):
    step("Running the 'Smoke test' template")
    task = s.call("POST", f"/project/{pid}/tasks", {"template_id": template_id})
    tid = task["id"]
    status = "waiting"
    end = time.time() + 600
    while time.time() < end:
        status = (s.call("GET", f"/project/{pid}/tasks/{tid}") or {}).get("status")
        if status in ("success", "error", "stopped", "rejected"):
            break
        time.sleep(3)
    lines = [ANSI.sub("", o.get("output", "")) for o in s.call("GET", f"/project/{pid}/tasks/{tid}/output") or []]
    if status != "success":
        bad(f"task {tid} ended '{status}'. Last lines:\n      " + "\n      ".join(lines[-25:]))
        return
    ok(f"task {tid} succeeded")
    for line in lines:
        if "(dev DNS" in line or "ansible-core" in line or line.lstrip().startswith('"Silo '):
            print(f"       {line.strip().strip(',').strip(chr(34))}")
    try:
        _st, raw = http_call(None, "GET", f"{ara_base}/api/v1/playbooks?order=-started&limit=1", timeout=10)
        last = (jload(raw) or {}).get("results") or []
        if last and last[0].get("path", "").endswith("smoke.yml"):
            ok(f"ARA recorded it: playbook #{last[0]['id']} ({last[0].get('status')}) {ara_base}/playbooks/{last[0]['id']}.html")
        else:
            bad("ARA has no record of the smoke run (callback not loaded? check ansible.cfg in the repo)")
    except HttpError as e:
        bad(f"ARA query failed: {e}")


def service_container(docker, project, service):
    for c in docker.containers(project):
        if c.get("Labels", {}).get("com.docker.compose.service") == service:
            return c
    die(f"no container for service '{service}' in project '{project}'")


# ---------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(
        description="Provision the dev Ansible server (Semaphore UI + Gitea + ARA) and test it.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Portainer: PORTAINER_API_KEY, or PORTAINER_USER/PORTAINER_PASSWORD (prompted).\n"
        "Admin login of Semaphore and Gitea: LPVE_ADMIN_USER (or --admin-user) + LPVE_ADMIN_PASSWORD; never made up.\n"
        "Optional, written to Semaphore's environment 'Local-PVE' when set (secrets marked *):\n  "
        + "\n  ".join(f"{n}{' *' if sec else ''}{f'  (default {d})' if d else ''}" for n, sec, d in SEM_ENV)
        + "\nANSIBLE_SSH_KEY: private key file for the 'ansible-ssh' key (default: a new ed25519 pair).")
    p.add_argument("--local", action="store_true", help="run on the Docker host itself (root, docker socket)")
    p.add_argument("--portainer", default="https://10.0.0.101:9443", help="Portainer URL (default: %(default)s)")
    p.add_argument("--ca-file", help="verify Portainer's certificate against this CA file")
    p.add_argument("--endpoint", help="Portainer environment name or id (default: the only Docker one)")
    p.add_argument("--stack", default="lpve-ansible", help="stack / Compose project name (default: %(default)s)")
    p.add_argument("--bind-ip", help=f"host address to publish on (default: kept, else {DEFAULTS['ANSIBLE_BIND_IP']})")
    p.add_argument("--semaphore-tag", help=f"Semaphore version (default: kept, else {DEFAULTS['SEMAPHORE_TAG']})")
    p.add_argument("--domain", help=f"dev DNS domain (default: kept, else {DEFAULTS['LPVE_DOMAIN']})")
    p.add_argument("--dns-server", help="dev DNS server for the containers and playbooks "
                   f"(default: kept, else {DEFAULTS['DNS_SERVER']})")
    p.add_argument("--pve-ip", help=f"Proxmox host address, a fixed pve.<domain> entry (default: kept, else {DEFAULTS['PVE_IP']})")
    p.add_argument("--ca-url", help=f"dev CA URL for the playbooks (default: kept, else {DEFAULTS['LPVE_CA_URL']})")
    p.add_argument("--dns-hosts-file", help="the dev DNS records file on the tools host, for dns-record.yml "
                   f"(default: kept, else {DEFAULTS['LPVE_DNS_HOSTS_FILE']})")
    p.add_argument("--root-ca", default=str(CA_FILE), help="dev CA root the image and the repo trust "
                   "(default: ../ACME/out/root_ca.crt)")
    p.add_argument("--admin-user", help="admin user of Semaphore and Gitea (default: LPVE_ADMIN_USER, else the "
                   "stack's current one, else asked); the password: LPVE_ADMIN_PASSWORD, else the stack's, else asked")
    p.add_argument("--ssh-user", default="root", help="login of the generated 'ansible-ssh' key (default: %(default)s)")
    p.add_argument("--force-repo", action="store_true", help="overwrite Gitea files that differ from repo/")
    p.add_argument("--rebuild", action="store_true", help="rebuild the image even if the tag exists")
    p.add_argument("--pull", action="store_true", help="pull the other images again")
    p.add_argument("--no-smoke", action="store_true", help="don't run the smoke test template")
    p.add_argument("--check-only", action="store_true", help="don't deploy or set up, only test")
    args = p.parse_args()

    compose = COMPOSE_FILE.read_text(encoding="utf-8").replace("\r\n", "\n")

    if args.local:
        step("Local Docker (/var/run/docker.sock)")
        docker = LocalDocker()
        stack = LocalStack(args.stack)
        pub_dir = LOCAL_DIR
    else:
        step(f"Signing in to Portainer at {args.portainer}")
        docker = PortainerDocker(args.portainer, args.ca_file)
        try:
            ok(f"signed in with {docker.sign_in()}")
            ep = docker.pick_endpoint(args.endpoint)
            ok(f"environment {ep['Id']} '{ep.get('Name')}'")
            stack = PortainerStack(docker, args.stack)
        except HttpError as e:
            die(str(e))
        pub_dir = OUT_DIR
    try:
        info = docker.get("/info") or {}
    except HttpError as e:
        die(str(e))
    ok(f"Docker {info.get('ServerVersion')} on {info.get('Name')}, {int(info.get('MemTotal', 0)) // 2**20} MiB RAM")
    if int(info.get("MemTotal", 0)) < 2 * 2**30:
        warn("less than 2 GiB RAM: four services plus playbook runs may be tight")

    current = stack.current_env()
    env = dict(current)
    given = {"ANSIBLE_BIND_IP": args.bind_ip, "SEMAPHORE_TAG": args.semaphore_tag, "LPVE_DOMAIN": args.domain,
             "DNS_SERVER": args.dns_server, "PVE_IP": args.pve_ip, "LPVE_CA_URL": args.ca_url,
             "LPVE_DNS_HOSTS_FILE": args.dns_hosts_file}
    ca_file = Path(args.root_ca)
    env.update({k: given.get(k) or current.get(k) or v for k, v in DEFAULTS.items()})
    for k in INTERNAL_SECRETS:
        if not env.get(k):
            if args.check_only:
                die(f"{k} unknown (no stack yet?)")
            env[k] = base64.b64encode(secrets.token_bytes(32)).decode() \
                if k == "SEMAPHORE_ACCESS_KEY_ENCRYPTION" else gen_secret()

    # Admin login: the operator's, never made up.
    global GITEA_ADMIN
    old = {"sem_user": current.get("SEMAPHORE_ADMIN"), "sem_pw": current.get("SEMAPHORE_ADMIN_PASSWORD"),
           "gitea_user": current.get("GITEA_ADMIN") or (GITEA_LEGACY_ADMIN if current.get("GITEA_ADMIN_PASSWORD") else None),
           "gitea_pw": current.get("GITEA_ADMIN_PASSWORD")}
    user = args.admin_user or os.environ.get("LPVE_ADMIN_USER") or old["sem_user"]
    pw = os.environ.get("LPVE_ADMIN_PASSWORD") or (old["sem_pw"] if user == old["sem_user"] else None)
    if not user or not pw:
        if args.check_only:
            die("no admin login known (no stack yet?)")
        if not sys.stdin.isatty():
            die("no admin login: set LPVE_ADMIN_USER (or --admin-user) and LPVE_ADMIN_PASSWORD; "
                "this script doesn't make one up")
        user = user or input("Admin user for Semaphore and Gitea: ").strip()
        if not pw:
            pw = getpass.getpass(f"Password for {user}: ")
            if getpass.getpass("Again: ") != pw:
                die("the passwords don't match")
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,}", user or ""):
        die(f"admin user: 3+ letters, digits, . _ - (got {user!r})")
    GITEA_ADMIN = user
    env.update({"SEMAPHORE_ADMIN": user, "SEMAPHORE_ADMIN_PASSWORD": pw, "GITEA_ADMIN": user, "GITEA_ADMIN_PASSWORD": pw})
    # Gitea refuses to set a password under its minimum (8): make the minimum fit the operator's.
    env["GITEA_MIN_PASSWORD_LENGTH"] = str(min(8, len(pw)))
    new = {"sem_user": user, "sem_pw": pw, "gitea_user": user, "gitea_pw": pw}
    migrate = all(old.values()) and old != new
    host = env["ANSIBLE_BIND_IP"]
    sem_base = f"http://{host}:{env['SEMAPHORE_PORT']}"
    gitea_base = f"http://{host}:{env['GITEA_PORT']}"
    ara_base = f"http://{host}:{env['ARA_PORT']}"

    try:
        if not args.check_only:
            step("Semaphore image")
            tar, tag = build_context(env["SEMAPHORE_TAG"], ca_file)
            if docker.image_exists(tag) and not args.rebuild:
                ok(f"{tag} exists")
            else:
                print(f"       building {tag} (a few minutes the first time) ...", flush=True)
                tail = docker.build(tar, tag, {"SEMAPHORE_TAG": env["SEMAPHORE_TAG"]})
                ok(f"built {tag}" + (f" ({tail.splitlines()[-1]})" if tail else ""))
            env["SEMAPHORE_IMAGE"] = tag

            step("Checking the Docker host")
            ours = docker.containers(args.stack)
            if ours and not stack.exists():
                die(f"containers of a Compose project '{args.stack}' exist, but not as this "
                    f"{'local' if args.local else 'Portainer'} stack: remove them first "
                    f"(docker compose -p {args.stack} down; volumes stay)")
            our_ids = {c["Id"] for c in ours}
            ports = {int(env[k]) for k in ("SEMAPHORE_PORT", "GITEA_PORT", "ARA_PORT")}
            if len(ports) != 3:
                die("the three ports must differ")
            clash = set()
            for c in docker.containers(all_=False):
                if c["Id"] in our_ids:
                    continue
                for port in c.get("Ports") or []:
                    if port.get("PublicPort") in ports and port.get("IP", "") in ("", "0.0.0.0", "::", host):
                        clash.add(f"{port['PublicPort']} held by {c['Names'][0].lstrip('/')}")
            if clash:
                die("host port taken: " + "; ".join(sorted(clash)))
            ok(f"ports {', '.join(map(str, sorted(ports)))} on {host} are free or ours")

            if migrate and stack.exists():
                migrate_logins(docker, args.stack, sem_base, gitea_base, old, new)

            step(f"Stack '{args.stack}'")
            ok(stack.deploy(compose, env, pull=args.pull))
            end = time.time() + 180
            states = {}
            while time.time() < end:
                states = {c.get("Labels", {}).get("com.docker.compose.service"): c["State"]
                          for c in docker.containers(args.stack)}
                if all(states.get(s) == "running" for s in SERVICES):
                    break
                time.sleep(2)
            if not all(states.get(s) == "running" for s in SERVICES):
                die(f"services not running: {states}")
            ok("running: " + ", ".join(SERVICES))

            g = setup_gitea(docker, args.stack, gitea_base, env["GITEA_ADMIN_PASSWORD"], args.force_repo, ca_file)
            ctx = {"domain": env["LPVE_DOMAIN"], "dns": env["DNS_SERVER"], "ca_url": env["LPVE_CA_URL"],
                   "hosts_file": env["LPVE_DNS_HOSTS_FILE"]}
            s, pid, tpl_ids, public = setup_semaphore(sem_base, env["SEMAPHORE_ADMIN"], env["SEMAPHORE_ADMIN_PASSWORD"],
                                                      g, args.ssh_user, pub_dir, ctx)
        else:
            public = None

        step("Tests")
        for name, url, contains in (("Semaphore", f"{sem_base}/api/ping", b"pong"),
                                    ("Gitea", f"{gitea_base}/api/healthz", None),
                                    ("ARA", f"{ara_base}/api/v1/", None)):
            up, last = wait_http(url, seconds=60, contains=contains)
            ok(f"{name} answers ({url})") if up else bad(f"{name}: {url} -> {last}")
        if not args.no_smoke:
            if args.check_only:
                s = Semaphore(sem_base)
                s.login(env["SEMAPHORE_ADMIN"], env["SEMAPHORE_ADMIN_PASSWORD"])
                proj = by_name(s.call("GET", "/projects"), PROJECT)
                pid = proj["id"] if proj else die(f"no Semaphore project '{PROJECT}'")
                tpl_ids = {t["name"]: t["id"] for t in s.call("GET", f"/project/{pid}/templates") or []}
            if "Smoke test" in tpl_ids:
                run_smoke(s, pid, tpl_ids["Smoke test"], ara_base)
            else:
                bad("no 'Smoke test' template")
    except HttpError as e:
        die(str(e))

    print()
    if FAILS:
        print(f"{FAILS} check(s) failed.")
        sys.exit(1)
    print(f"Ansible server is up (stack '{args.stack}', {'local Compose' if args.local else 'managed by Portainer'}).")
    print(f"  Semaphore UI  {sem_base}   user {env['SEMAPHORE_ADMIN']}, project '{PROJECT}'")
    print(f"  Gitea         {gitea_base}   user {GITEA_ADMIN}, repo {GITEA_ADMIN}/{GITEA_REPO}")
    print(f"  ARA           {ara_base}")
    if public:
        print(f"\n  SSH public key of 'ansible-ssh' (also in {pub_dir / 'ansible-ssh.pub'}):")
        print(f"    {public}")
        print("  Add it to ~/.ssh/authorized_keys of the Linux hosts Ansible should manage.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
