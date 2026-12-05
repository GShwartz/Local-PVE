"""
The tools bundle for Integrations → Portainer tools host: backend/helpers/tools-host packed as a tar.gz.

Built in memory (cached until a file changes). Text files get LF line endings, whatever the checkout did
(a Windows clone with core.autocrlf would break bash and the YAML). Left out: what running the scripts in
place writes (out/, .env, __pycache__) and git's own files. Executable bits are set for *.sh / *.py.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import os
import tarfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(os.environ.get("TOOLS_HOST_DIR") or Path(__file__).resolve().parents[2] / "helpers" / "tools-host")
SKIP_DIRS = {"out", "__pycache__", ".git"}
SKIP_FILES = {".env", ".gitignore", ".gitattributes"}
BINARY_EXT = {".png", ".jpg", ".gz", ".tgz", ".zip"}
REQUIRED = ("bootstrap.sh", "docker-compose.yml", "DNS/docker-compose.yml", "ACME/docker-compose.yml",
            "ACME/setup-acme.sh", "Silo/deploy-silo.py", "Silo/docker-compose.yml", "Ansible/deploy-ansible.py",
            "Ansible/docker-compose.yml")

_lock = threading.Lock()
_cache: Dict[str, Any] = {}


class BundleMissing(Exception):
    pass


def _files(root: Path) -> List[Tuple[str, Path]]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES or name.endswith((".pyc", ".pyo")):
                continue
            p = Path(dirpath) / name
            out.append((p.relative_to(root).as_posix(), p))
    return out


def _signature(files: List[Tuple[str, Path]]) -> Tuple:
    return tuple((rel, p.stat().st_mtime_ns, p.stat().st_size) for rel, p in files)


def build(root: Optional[Path] = None) -> Dict[str, Any]:
    """{data (tar.gz bytes), b64, sha256, size, files, root} — cached per file signature."""
    root = Path(root or ROOT)
    if not (root / "bootstrap.sh").is_file():
        raise BundleMissing(f"the tools bundle is missing ({root})")
    files = _files(root)
    missing = [r for r in REQUIRED if not (root / r).is_file()]
    if missing:
        raise BundleMissing(f"the tools bundle is incomplete: {', '.join(missing)}")
    sig = (str(root), _signature(files))
    with _lock:
        if _cache.get("sig") == sig:
            return _cache["bundle"]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, p in files:
            data = p.read_bytes()
            if p.suffix.lower() not in BINARY_EXT and b"\x00" not in data:
                data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
            info.mtime = 0  # same bytes for the same files: a stable hash
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
    gz = gzip.compress(raw.getvalue(), compresslevel=9, mtime=0)
    bundle = {"data": gz, "b64": base64.b64encode(gz).decode("ascii"), "sha256": hashlib.sha256(gz).hexdigest(),
              "size": len(gz), "files": len(files), "root": str(root)}
    with _lock:
        _cache.update(sig=sig, bundle=bundle)
    return bundle


def describe() -> Dict[str, Any]:
    """For the page: is the bundle there, and which one."""
    try:
        b = build()
    except BundleMissing as e:
        return {"ok": False, "error": str(e)}
    except OSError as e:
        return {"ok": False, "error": f"could not read the tools bundle: {e}"}
    return {"ok": True, "sha256": b["sha256"], "size": b["size"], "files": b["files"]}
