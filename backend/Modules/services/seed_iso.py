"""
Build the small seed CD for an unattended install (a few KB: user-data/meta-data, ks.cfg or autounattend.xml)
in memory with pycdlib (pure Python). ISO 9660 + Joliet + Rock Ridge, so Linux sees the exact lower-case names
(cloud-init wants 'user-data', Anaconda 'ks.cfg') and Windows Setup sees 'autounattend.xml'.

pycdlib is optional at import time, like asyncssh: a backend without it only refuses unattended seed installs.
"""
from __future__ import annotations

import io
import re
from typing import Dict

try:
    import pycdlib  # type: ignore
except ImportError:  # pragma: no cover - reported to the user instead
    pycdlib = None


class SeedIsoError(RuntimeError):
    pass


def available() -> bool:
    return pycdlib is not None


def _iso9660_name(name: str, used: set) -> str:
    """8.3 upper-case ISO 9660 level-1 name ('user-data' -> 'USER_DAT.;1'); Joliet/Rock Ridge carry the real name."""
    stem, _, ext = name.rpartition(".") if "." in name else (name, "", "")
    stem = re.sub(r"[^A-Z0-9_]", "_", stem.upper())[:8] or "FILE"
    ext = re.sub(r"[^A-Z0-9_]", "_", ext.upper())[:3]
    base = f"{stem}.{ext}"
    n = 0
    while base in used:
        n += 1
        suffix = str(n)
        base = f"{stem[: 8 - len(suffix)]}{suffix}.{ext}"
    used.add(base)
    return f"/{base};1"


def build_seed_iso(files: Dict[str, bytes], label: str) -> bytes:
    """An ISO image holding `files` in its root, with volume label `label` (CIDATA, OEMDRV, …)."""
    if pycdlib is None:
        raise SeedIsoError("The server can't build seed CDs: the Python package 'pycdlib' is not installed "
                           "(pip install -r backend/requirements.txt, then restart the backend).")
    if not files:
        raise SeedIsoError("No files for the seed CD.")
    if not re.match(r"^[A-Za-z0-9_]{1,32}$", label or ""):
        raise SeedIsoError(f"Invalid volume label '{label}'.")
    iso = pycdlib.PyCdlib()
    # Level 1 names in the primary tree; the volume id is upper-case d-characters there (cloud-init and
    # Anaconda match the label case-insensitively / as OEMDRV), Joliet carries the same label.
    iso.new(interchange_level=1, joliet=3, rock_ridge="1.09", vol_ident=label.upper())
    used: set = set()
    try:
        for name, data in files.items():
            if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", name):
                raise SeedIsoError(f"Invalid seed file name '{name}'.")
            iso.add_fp(io.BytesIO(data), len(data), _iso9660_name(name, used), rr_name=name, joliet_path=f"/{name}")
        out = io.BytesIO()
        iso.write_fp(out)
        return out.getvalue()
    finally:
        iso.close()


def read_seed_iso(data: bytes) -> Dict[str, bytes]:
    """Read the files back by their Joliet names (used by the offline check)."""
    if pycdlib is None:
        raise SeedIsoError("pycdlib is not installed.")
    iso = pycdlib.PyCdlib()
    iso.open_fp(io.BytesIO(data))
    try:
        out: Dict[str, bytes] = {}
        for child in iso.list_children(joliet_path="/"):
            if child.is_dot() or child.is_dotdot():
                continue
            name = child.file_identifier().decode("utf-16-be")
            buf = io.BytesIO()
            iso.get_file_from_iso_fp(buf, joliet_path=f"/{name}")
            out[name] = buf.getvalue()
        return out
    finally:
        iso.close()


def volume_label(data: bytes) -> str:
    """The primary volume descriptor's volume id (sector 16, bytes 40-71)."""
    return data[16 * 2048 + 40: 16 * 2048 + 72].decode("ascii", "replace").strip()
