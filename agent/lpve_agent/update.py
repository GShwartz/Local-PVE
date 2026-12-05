"""``agent.update``: download the backend's package, verify, swap, restart (contract §3.6)."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import urljoin, urlsplit

from . import __version__
from .config import Config, normalize_server_url
from .params import parse_version
from .protocol import ActionError
from .runtime import SERVICE_NAME, SYSTEMD_UNIT, InstallLayout

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
MAX_PACKAGE_BYTES = 50 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
_VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.MULTILINE)
# One update at a time: the backend's agent.update and the tray's "Update now" share the swap.
_update_lock = threading.Lock()


class _Exclusive:
    def __enter__(self) -> None:
        if not _update_lock.acquire(blocking=False):
            raise ActionError("failed", "an update is already running")

    def __exit__(self, *exc: object) -> None:
        _update_lock.release()


def update_running() -> bool:
    return _update_lock.locked()


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def resolve_package_url(server_url: str, url: str) -> str:
    """Relative URLs resolve against the server; absolute ones must be the same origin
    (the download carries the agent's Bearer credentials)."""
    base = normalize_server_url(server_url)
    full = urljoin(base + "/", url) if not urlsplit(url).scheme else url
    a, b = urlsplit(base), urlsplit(full)
    if (a.scheme, a.hostname, a.port) != (b.scheme, b.hostname, b.port):
        raise ActionError("bad_params", "update URL must be on the agent's own server")
    return full


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_extract(zip_path: Path, dest: Path) -> None:
    """Unzip, refusing absolute paths, ``..``, links and zip bombs."""
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                raise ActionError("failed", f"unsafe path in package: {info.filename}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ActionError("failed", f"symlink in package: {info.filename}")
            total += info.file_size
            if total > MAX_UNPACKED_BYTES:
                raise ActionError("failed", "package unpacks to more than 200 MB")
        dest.mkdir(parents=True, exist_ok=True)
        root = dest.resolve()
        for info in zf.infolist():
            target = (dest / info.filename.replace("\\", "/")).resolve()
            if root != target and root not in target.parents:
                raise ActionError("failed", f"unsafe path in package: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def package_version(app_dir: Path) -> str:
    init = app_dir / "lpve_agent" / "__init__.py"
    if not init.is_file():
        raise ActionError("failed", "package has no lpve_agent/__init__.py")
    match = _VERSION_RE.search(init.read_text(encoding="utf-8"))
    if not match:
        raise ActionError("failed", "package has no __version__")
    return match.group(1)


def fetch_package_info(cfg: Config, timeout_s: float = 20.0) -> dict:
    """``GET /agents/package/info`` with this agent's credentials: ``{version, sha256, ..., exe: {...} | None}``."""
    import json

    url = resolve_package_url(cfg.server_url, "/agents/package/info")
    data = download(url, cfg, 256 * 1024, timeout_s=timeout_s)
    try:
        info = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ActionError("failed", "the server sent an unreadable answer") from None
    if not isinstance(info, dict):
        raise ActionError("failed", "the server sent an unreadable answer")
    return info


def download(url: str, cfg: Config, max_bytes: int = MAX_PACKAGE_BYTES, *, timeout_s: float = 60.0) -> bytes:
    req = urllib.request.Request(url, headers={"Authorization": cfg.bearer(), "User-Agent": f"lpve-agent/{__version__}"})
    context = None
    if url.startswith("https://") and not cfg.verify_tls:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=timeout_s, context=context) as resp:
            data = resp.read(max_bytes + 1)
    except OSError as exc:
        raise ActionError("failed", f"download failed: {exc}") from None
    if len(data) > max_bytes:
        raise ActionError("failed", f"download larger than {max_bytes // (1024 * 1024)} MB")
    return data


def swap_dirs(app: Path, new: Path) -> Path:
    """``app`` -> ``app.old``, ``app.new`` -> ``app``; rolls back if the second rename fails."""
    old = app.with_name(app.name + ".old")
    if old.exists():
        shutil.rmtree(old)
    app.rename(old)
    try:
        new.rename(app)
    except OSError:
        old.rename(app)
        raise
    return old


CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def restart_service() -> None:
    """Restart the service onto the swapped files.

    The frozen exe service exits abnormally so the Service Control Manager's failure action restarts it — this is
    reliable, unlike a child process trying to stop/start its own service (the child is torn down with the service's
    job). The venv/source Windows service, started from pythonservice.exe, uses a detached stop/start that breaks
    away from the job. Linux uses systemd; macOS exits and lets launchd's KeepAlive start it again.
    """
    if IS_WINDOWS and getattr(sys, "frozen", False):
        log.info("exiting so the SCM restarts the service on the new version")
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)  # abnormal exit -> SCM failure action (restart)
    if IS_WINDOWS:
        script = (f"Start-Sleep -Seconds 2; Stop-Service -Name '{SERVICE_NAME}' -Force "
                  f"-ErrorAction SilentlyContinue; Start-Sleep -Seconds 1; Start-Service -Name '{SERVICE_NAME}'")
        base = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        for flags in (base | CREATE_BREAKAWAY_FROM_JOB, base):  # breakaway may be denied; fall back
            try:
                subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                    creationflags=flags, close_fds=True,
                )
                return
            except OSError:
                continue
    elif sys.platform == "darwin":
        # The LaunchDaemon has KeepAlive: launchd starts the new files once this process is gone (after its
        # ThrottleInterval, 10 s). Asking launchctl to kickstart us from a child would race with our own exit.
        log.info("exiting so launchd restarts the agent on the new version")
        logging.shutdown()
        os._exit(1)
    else:
        subprocess.Popen(["systemctl", "--no-block", "restart", SYSTEMD_UNIT], start_new_session=True)


def apply_update(
    cfg: Config,
    layout: InstallLayout,
    params: dict[str, str],
    *,
    progress: Callable[[str], None] = lambda _m: None,
    fetch: Callable[[str, Config], bytes] | None = None,
    pip_install: Callable[[Path, Path], None] | None = None,
) -> Path:
    """Blocking part of ``agent.update`` (run in a thread). Returns the new app dir."""
    with _Exclusive():
        return _apply_update(cfg, layout, params, progress=progress, fetch=fetch, pip_install=pip_install)


def _apply_update(
    cfg: Config,
    layout: InstallLayout,
    params: dict[str, str],
    *,
    progress: Callable[[str], None],
    fetch: Callable[[str, Config], bytes] | None,
    pip_install: Callable[[Path, Path], None] | None,
) -> Path:
    if not is_newer(params["version"]):
        raise ActionError("bad_params", f"version {params['version']} is not newer than {__version__}")
    url = resolve_package_url(cfg.server_url, params["url"])
    progress(f"Downloading {params['version']}\n")
    data = (fetch or download)(url, cfg)
    digest = sha256_hex(data)
    if digest != params["sha256"].lower():
        raise ActionError("failed", "sha256 mismatch: package rejected")
    staging = layout.root / "app.new"
    if staging.exists():
        shutil.rmtree(staging)
    zip_path = layout.root / "update.zip"
    zip_path.write_bytes(data)
    try:
        progress("Unpacking\n")
        safe_extract(zip_path, staging)
        found = package_version(staging)
        if found != params["version"]:
            raise ActionError("failed", f"package says version {found}, expected {params['version']}")
        reqs = staging / "requirements.txt"
        if reqs.is_file():
            progress("Installing requirements\n")
            (pip_install or _pip_install)(layout.venv_python, reqs)
        progress("Swapping directories\n")
        swap_dirs(layout.app, staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        zip_path.unlink(missing_ok=True)
    return layout.app


def _pip_install(python: Path, requirements: Path) -> None:
    proc = subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-r", str(requirements)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-300:]
        raise ActionError("failed", f"pip install failed: {tail}")


# --- The exe build (lpve-agent.exe, PyInstaller) ----------------------------------------------------------------

MAX_EXE_BYTES = 150 * 1024 * 1024


def old_exe_path(exe: Path) -> Path:
    return exe.with_name(exe.name + ".old")


def new_exe_path(exe: Path) -> Path:
    return exe.with_name(exe.name + ".new")


def exe_version(exe: Path, timeout_s: float = 90.0) -> str:
    """``<exe> --version``: proves the download is a working agent and says which version it is."""
    flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
    try:
        proc = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True, timeout=timeout_s, check=False, creationflags=flags
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ActionError("failed", f"the new exe did not run: {exc}") from None
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        raise ActionError("failed", f"the new exe did not run (exit code {proc.returncode})")
    return out.split()[-1]


def swap_exe(exe: Path, new: Path) -> Path:
    """``exe`` -> ``exe.old``, ``exe.new`` -> ``exe``. Windows lets a running exe be renamed, so this works
    while the service runs; the restart then starts the new file. Rolls back if the second rename fails."""
    old = old_exe_path(exe)
    if old.exists():
        old.unlink()
    exe.rename(old)
    try:
        new.rename(exe)
    except OSError:
        old.rename(exe)
        raise
    return old


def cleanup_old_exe(exe: Path) -> None:
    """Remove ``lpve-agent.exe.old`` left by an update (it was still running during the swap)."""
    old = old_exe_path(exe)
    try:
        old.unlink(missing_ok=True)
    except OSError as exc:
        log.debug("could not remove %s yet: %s", old, exc)


def apply_exe_update(
    cfg: Config,
    exe: Path,
    params: dict[str, str],
    *,
    progress: Callable[[str], None] = lambda _m: None,
    fetch: Callable[[str, Config], bytes] | None = None,
    version_of: Callable[[Path], str] | None = None,
) -> Path:
    """Blocking part of ``agent.update`` for the exe build. Returns the old exe's new path."""
    with _Exclusive():
        return _apply_exe_update(cfg, exe, params, progress=progress, fetch=fetch, version_of=version_of)


def _apply_exe_update(
    cfg: Config,
    exe: Path,
    params: dict[str, str],
    *,
    progress: Callable[[str], None],
    fetch: Callable[[str, Config], bytes] | None,
    version_of: Callable[[Path], str] | None,
) -> Path:
    if not is_newer(params["version"]):
        raise ActionError("bad_params", f"version {params['version']} is not newer than {__version__}")
    url = resolve_package_url(cfg.server_url, params["url"])
    progress(f"Downloading lpve-agent.exe {params['version']}\n")
    data = (fetch or (lambda u, c: download(u, c, MAX_EXE_BYTES)))(url, cfg)
    if sha256_hex(data) != params["sha256"].lower():
        raise ActionError("failed", "sha256 mismatch: download rejected")
    staged = new_exe_path(exe)
    staged.write_bytes(data)
    try:
        progress("Checking the new exe\n")
        found = (version_of or exe_version)(staged)
        if found != params["version"]:
            raise ActionError("failed", f"the new exe says version {found}, expected {params['version']}")
        progress("Replacing the exe\n")
        old = swap_exe(exe, staged)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return old
