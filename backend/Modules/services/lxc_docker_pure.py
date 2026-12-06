"""
Create LXC → "Deploy a Dockerfile" (pure: no I/O). Validation of the Docker part of the request, the template
check, and the bash script the backend runs in the new container over SSH (services/lxc_docker_runner.py).

The user's choices (2026-12-06): only in Create LXC; the backend gets in over SSH with a one-time key (made in
memory for this deploy, added next to the user's keys at create time, removed by the script's first step);
a Dockerfile (pasted or uploaded) plus run options (ports, environment, restart policy, names); the user picks
the runtime: Docker CE (Docker's own packages) or Podman (the distribution's).

Only templates with an SSH server can be reached: Debian and Ubuntu (apt), Rocky/Alma/CentOS Stream/Fedora
(dnf). Alpine and the rest are refused before anything is created.

Nothing the user typed reaches the shell unquoted: the Dockerfile and the environment file travel base64
encoded, names and ports are checked against strict patterns and shlex-quoted anyway.
"""
from __future__ import annotations

import base64
import hashlib
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

from Modules.services.lxc_create_payload import describe_template

RUNTIMES = ("docker", "podman")
RUNTIME_LABELS = {"docker": "Docker CE", "podman": "Podman"}
RESTART_POLICIES = ("no", "always", "unless-stopped", "on-failure")
MAX_DOCKERFILE = 64 * 1024
MAX_PORTS = 20
MAX_ENV = 50
MAX_ENV_VALUE = 4096
APP_DIR = "/opt/lpve-app"

# Docker's reference grammar (lower-case repository path, optional tag).
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE = re.compile(rf"^{_COMPONENT}(?:/{_COMPONENT})*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_FROM = re.compile(r"^\s*FROM\s+\S", re.IGNORECASE | re.MULTILINE)
_COMMENT_HEX = re.compile(r"^lpve-deploy-[0-9a-f]{8,32}$")

# OS label (describe_template) → package family.
_FAMILIES = {
    "Debian": "apt", "Ubuntu": "apt",
    "Rocky Linux": "dnf", "AlmaLinux": "dnf", "CentOS": "dnf", "Fedora": "dnf",
}
SUPPORTED_TEXT = "Debian, Ubuntu, Rocky Linux, AlmaLinux, CentOS Stream or Fedora"


class DockerSpecError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def template_family(template: str) -> Tuple[Optional[str], str]:
    """(family, message) for a template volid or file name: family 'apt' | 'dnf', or None with the reason."""
    name = (template or "").split("/")[-1]
    os_name = describe_template(name).get("os") or ""
    fam = _FAMILIES.get(os_name)
    if fam:
        return fam, ""
    if os_name == "Alpine":
        return None, (f"Alpine templates have no SSH server, so Local-PVE can't get in to deploy the Dockerfile. "
                      f"Pick a {SUPPORTED_TEXT} template.")
    what = os_name or "this template"
    return None, f"Deploying a Dockerfile needs a {SUPPORTED_TEXT} template ({what} isn't supported)."


def _text(v: Any) -> str:
    return v if isinstance(v, str) else ""


def validate_spec(raw: Dict[str, Any], hostname: str = "app") -> Dict[str, Any]:
    """The Docker part of the create request, checked and normalized. Raises DockerSpecError(field, message)."""
    if not isinstance(raw, dict):
        raise DockerSpecError("docker", "The Docker settings are missing.")
    runtime = _text(raw.get("runtime")).strip().lower() or "docker"
    if runtime not in RUNTIMES:
        raise DockerSpecError("runtime", "Pick Docker CE or Podman.")

    dockerfile = _text(raw.get("dockerfile")).lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    if not dockerfile.strip():
        raise DockerSpecError("dockerfile", "Paste a Dockerfile or upload one.")
    if len(dockerfile.encode("utf-8")) > MAX_DOCKERFILE:
        raise DockerSpecError("dockerfile", f"The Dockerfile is larger than {MAX_DOCKERFILE // 1024} KB.")
    if "\x00" in dockerfile:
        raise DockerSpecError("dockerfile", "The Dockerfile isn't a text file.")
    if not _FROM.search(dockerfile):
        raise DockerSpecError("dockerfile", "A Dockerfile needs a FROM line (the image it starts from).")
    if not dockerfile.endswith("\n"):
        dockerfile += "\n"

    name = _text(raw.get("name")).strip() or "app"
    if not _NAME.match(name):
        raise DockerSpecError("name", "Letters, digits, '.', '_' and '-' (starting with a letter or digit), "
                                      "at most 63 characters.")
    image = _text(raw.get("image")).strip() or f"lpve/{name.lower().replace('.', '-').replace('_', '-')}:latest"
    if len(image) > 200 or not _IMAGE.match(image):
        raise DockerSpecError("image", "Lower-case letters, digits, '.', '_', '-' and '/', with an optional :tag, "
                                       "e.g. myapp:1.0.")

    restart = _text(raw.get("restart")).strip() or "unless-stopped"
    if restart not in RESTART_POLICIES:
        raise DockerSpecError("restart", "Pick a restart policy.")

    ports: List[Dict[str, Any]] = []
    raw_ports = raw.get("ports") or []
    if not isinstance(raw_ports, list) or len(raw_ports) > MAX_PORTS:
        raise DockerSpecError("ports", f"At most {MAX_PORTS} published ports.")
    seen = set()
    for i, p in enumerate(raw_ports):
        p = p if isinstance(p, dict) else {}
        try:
            host, cont = int(p.get("host")), int(p.get("container"))
        except (TypeError, ValueError):
            raise DockerSpecError(f"ports.{i}", "Ports are numbers from 1 to 65535.")
        proto = (_text(p.get("proto")) or "tcp").lower()
        if not (1 <= host <= 65535 and 1 <= cont <= 65535):
            raise DockerSpecError(f"ports.{i}", "Ports are numbers from 1 to 65535.")
        if proto not in ("tcp", "udp"):
            raise DockerSpecError(f"ports.{i}", "TCP or UDP.")
        if (host, proto) in seen:
            raise DockerSpecError(f"ports.{i}", f"Port {host}/{proto} is published twice.")
        seen.add((host, proto))
        ports.append({"host": host, "container": cont, "proto": proto})

    env: List[Dict[str, str]] = []
    raw_env = raw.get("env") or []
    if not isinstance(raw_env, list) or len(raw_env) > MAX_ENV:
        raise DockerSpecError("env", f"At most {MAX_ENV} environment variables.")
    keys = set()
    for i, e in enumerate(raw_env):
        e = e if isinstance(e, dict) else {}
        key = _text(e.get("key")).strip()
        value = _text(e.get("value"))
        if not _ENV_KEY.match(key):
            raise DockerSpecError(f"env.{i}", "Names: letters, digits and '_', not starting with a digit.")
        if key in keys:
            raise DockerSpecError(f"env.{i}", f"{key} is set twice.")
        if len(value) > MAX_ENV_VALUE or re.search(r"[\x00\r\n]", value):
            raise DockerSpecError(f"env.{i}", f"One line, at most {MAX_ENV_VALUE} characters.")
        keys.add(key)
        env.append({"key": key, "value": value})

    return {"runtime": runtime, "dockerfile": dockerfile, "image": image, "name": name, "restart": restart,
            "ports": ports, "env": env}


def summary(spec: Dict[str, Any]) -> Dict[str, Any]:
    """For the audit log and the status: no Dockerfile text and no environment values."""
    body = spec["dockerfile"].encode("utf-8")
    return {"runtime": spec["runtime"], "image": spec["image"], "name": spec["name"], "restart": spec["restart"],
            "ports": [f"{p['host']}:{p['container']}/{p['proto']}" for p in spec["ports"]],
            "env_keys": [e["key"] for e in spec["env"]],
            "dockerfile_bytes": len(body), "dockerfile_sha256": hashlib.sha256(body).hexdigest()[:16]}


def create_overrides(unprivileged: bool) -> Dict[str, Any]:
    """What a Dockerfile deploy needs from the container: nesting (both runtimes) and a start right after create.
    keyctl stays the user's choice: Proxmox lets only root@pam set feature flags other than nesting (live,
    2026-12-06), and without it an unprivileged container sees keyctl() as missing (ENOSYS), which runc accepts."""
    return {"nesting": True, "start": True}


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


_INSTALL = {
    ("apt", "docker"): r"""
if ! command -v docker >/dev/null 2>&1; then
  case "$ID" in debian|ubuntu) ;; *) echo "Unsupported distribution for Docker CE: $ID" >&2; exit 20 ;; esac
  apt-get update -q
  apt-get install -y -q ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin
fi
systemctl enable --now docker
""",
    ("dnf", "docker"): r"""
if ! command -v docker >/dev/null 2>&1; then
  repo=centos; [ "$ID" = fedora ] && repo=fedora
  dnf -y -q install dnf-plugins-core || true
  if dnf config-manager --help 2>&1 | grep -q addrepo; then
    dnf config-manager addrepo --overwrite --from-repofile="https://download.docker.com/linux/$repo/docker-ce.repo"
  else
    dnf config-manager --add-repo "https://download.docker.com/linux/$repo/docker-ce.repo"
  fi
  dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin
fi
systemctl enable --now docker
""",
    ("apt", "podman"): r"""
if ! command -v podman >/dev/null 2>&1; then
  apt-get update -q
  apt-get install -y -q podman
fi
""",
    ("dnf", "podman"): r"""
if ! command -v podman >/dev/null 2>&1; then
  dnf -y install podman
fi
""",
}

# Podman: short names (FROM nginx) resolve on Docker Hub, as they would with Docker.
_PODMAN_REGISTRIES = """mkdir -p /etc/containers/registries.conf.d
cat > /etc/containers/registries.conf.d/50-lpve.conf <<'LPVE_REG'
unqualified-search-registries = ["docker.io"]
short-name-mode = "permissive"
LPVE_REG
"""


def deploy_script(spec: Dict[str, Any], family: str, key_comment: str) -> str:
    """The bash script run as root in the container (`bash -s`, script on stdin). Prints `##LPVE-STEP## <step>`
    lines (key, network, install, build, run, done) for the runner."""
    if family not in ("apt", "dnf") or spec["runtime"] not in RUNTIMES:
        raise ValueError("unsupported family or runtime")
    if not _COMMENT_HEX.match(key_comment):
        raise ValueError("bad key comment")
    rt = spec["runtime"]
    q = shlex.quote
    app_dir = f"{APP_DIR}/{spec['name']}"
    env_text = "".join(f"{e['key']}={e['value']}\n" for e in spec["env"])
    run = [rt, "run", "-d", "--name", spec["name"], "--restart", spec["restart"]]
    for p in spec["ports"]:
        run += ["-p", f"{p['host']}:{p['container']}/{p['proto']}"]
    run_cmd = " ".join(q(a) for a in run)
    lines = [
        "#!/bin/bash",
        "set -euo pipefail",
        "export DEBIAN_FRONTEND=noninteractive LC_ALL=C",
        'step() { echo "##LPVE-STEP## $1"; }',
        "",
        "# The one-time key is only needed to sign in; this session stays open without it.",
        "step key",
        f"if [ -f /root/.ssh/authorized_keys ]; then sed -i '/ {key_comment}$/d' /root/.ssh/authorized_keys; fi",
        "",
        "step network",
        ". /etc/os-release",
        "ok=0",
        "for i in $(seq 1 60); do",
        "  if getent hosts download.docker.com >/dev/null 2>&1 || getent hosts deb.debian.org >/dev/null 2>&1; then ok=1; break; fi",
        "  sleep 2",
        "done",
        '[ "$ok" = 1 ] || { echo "The container has no working DNS or internet access." >&2; exit 21; }',
        "",
        f"step install",
        _INSTALL[(family, rt)].strip("\n"),
    ]
    if rt == "podman":
        lines.append(_PODMAN_REGISTRIES.rstrip("\n"))
    lines += [
        "",
        "step build",
        f"install -d -m 0755 {q(app_dir)}",
        f"echo {q(_b64(spec['dockerfile']))} | base64 -d > {q(app_dir + '/Dockerfile')}",
        # Podman's RUN steps default to slirp4netns, which needs /dev/net/tun (an unprivileged LXC has none; live
        # 2026-12-06): build on the container's own network. `podman run -p` works as is (netavark bridge).
        f"{rt} build{' --network=host' if rt == 'podman' else ''} -t {q(spec['image'])} {q(app_dir)}",
        "",
        "step run",
        f"{rt} rm -f {q(spec['name'])} >/dev/null 2>&1 || true",
    ]
    if spec["env"]:
        lines += [
            'envfile=$(mktemp)',
            'trap \'rm -f "$envfile"\' EXIT',
            'chmod 600 "$envfile"',
            f'echo {q(_b64(env_text))} | base64 -d > "$envfile"',
            f'{run_cmd} --env-file "$envfile" {q(spec["image"])}',
            'rm -f "$envfile"',
        ]
    else:
        lines.append(f"{run_cmd} {q(spec['image'])}")
    if rt == "podman" and spec["restart"] != "no":
        lines.append("systemctl enable --now podman-restart.service >/dev/null 2>&1 || true")
    lines += [
        "",
        "step done",
        f"{rt} ps --filter {q('name=^' + spec['name'] + '$')}",
        "",
    ]
    return "\n".join(lines)


STEPS = ("waiting", "connecting", "key", "network", "install", "build", "run", "done")
STEP_LABELS = {
    "waiting": "Waiting for the container", "connecting": "Signing in over SSH", "key": "Removing the one-time key",
    "network": "Checking the network", "install": "Installing the runtime", "build": "Building the image",
    "run": "Starting the app", "done": "Running",
}


def parse_step(line: str) -> Optional[str]:
    m = re.match(r"^##LPVE-STEP## ([a-z]+)\s*$", line)
    return m.group(1) if m and m.group(1) in STEPS else None
