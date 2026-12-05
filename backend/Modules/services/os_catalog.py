"""
OS catalog: turns an ISO or cloud-image file name into an OS description, and says whether Local-PVE can
install it unattended. Pure (reads only backend/helpers/autoinstall/catalog.json), so it can be checked
offline: .claude/scripts/check_autoinstall.py.

The data lives in catalog.json (rules = ordered regexes over the normalised file name; first match wins).
Adding an OS is a catalog edit; code only changes for a new installer type.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple

CATALOG_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "helpers", "autoinstall", "catalog.json"))

_EXTENSIONS = (".iso", ".qcow2", ".img", ".raw", ".vmdk", ".xz", ".gz")


class CatalogError(ValueError):
    """catalog.json is malformed (raised at load time, so a bad edit fails loudly)."""


@dataclass(frozen=True)
class OsMatch:
    """What a file is. `key` groups files of the same OS release (debian-12, ubuntu-24.04, win-2022)."""
    key: str
    family: str
    family_label: str
    name: str
    release: str
    version: str
    arch: Optional[str]
    edition: Optional[str]
    ostype: str
    role: str                      # os | drivers | tools
    rule: str
    installer: Optional[str]       # preseed | autoinstall | kickstart | windows | None
    unattended: bool
    note: Optional[str] = None     # why there is no unattended install (or a caveat)
    windows_editions: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    repo: Optional[str] = None     # kickstart: BaseOS url for netinst media
    appstream: Optional[str] = None
    repo_metalink: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["windows_editions"] = [dict(e) for e in self.windows_editions]
        return d


# ── Loading ──────────────────────────────────────────────────────────────────

@dataclass
class _Rule:
    raw: Dict[str, Any]
    patterns: List["re.Pattern[str]"]
    kinds: Tuple[str, ...]


@dataclass
class Catalog:
    raw: Dict[str, Any]
    rules: List[_Rule]
    arch_aliases: Dict[str, str]
    families: Dict[str, Dict[str, Any]]
    installers: Dict[str, Dict[str, Any]]
    windows: Dict[str, Any]


def _load(path: str) -> Catalog:
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        raise CatalogError(f"Cannot read the OS catalog {path}: {e}") from e
    families = raw.get("families") or {}
    installers = raw.get("installers") or {}
    rules: List[_Rule] = []
    seen = set()
    for r in raw.get("rules") or []:
        rid = r.get("id")
        if not rid or rid in seen:
            raise CatalogError(f"Catalog rule without a unique id: {r!r}")
        seen.add(rid)
        fam = r.get("family", "")
        if "{" not in fam and fam not in families:
            raise CatalogError(f"Rule {rid}: unknown family '{fam}'")
        inst = r.get("installer")
        if inst is not None and inst not in installers:
            raise CatalogError(f"Rule {rid}: unknown installer '{inst}'")
        try:
            pats = [re.compile(p) for p in r.get("match") or []]
        except re.error as e:
            raise CatalogError(f"Rule {rid}: bad regex: {e}") from e
        if not pats:
            raise CatalogError(f"Rule {rid}: no match patterns")
        rules.append(_Rule(raw=r, patterns=pats, kinds=tuple(r.get("kinds") or ("iso",))))
    return Catalog(raw=raw, rules=rules, arch_aliases=raw.get("arch_aliases") or {},
                   families=families, installers=installers, windows=raw.get("windows") or {})


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    return _load(CATALOG_PATH)


def reload_catalog() -> Catalog:
    catalog.cache_clear()
    match_file.cache_clear()
    return catalog()


# ── Matching ─────────────────────────────────────────────────────────────────

def normalize(filename: str) -> str:
    """'Debian-12.12.0-amd64-DVD-1.iso' -> 'debian-12.12.0-amd64-dvd-1' (basename, no extension, '-' separators)."""
    name = re.split(r"[\\/]", filename or "")[-1].strip().lower()
    if ":" in name:                       # a volid tail such as 'iso/x.iso' was already split; 'local:x' -> 'x'
        name = name.split(":", 1)[-1]
    changed = True
    while changed:                        # x.qcow2.xz -> x
        changed = False
        for ext in _EXTENSIONS:
            if name.endswith(ext) and len(name) > len(ext):
                name = name[: -len(ext)]
                changed = True
    name = re.sub(r"[\s_]+", "-", name)
    name = name.replace("x86-64", "x86_64")   # keep the arch token whole ('_' became '-' above)
    return re.sub(r"-{2,}", "-", name).strip("-")


def _version_tuple(v: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums) if nums else ()


def release_at_least(release: str, minimum: str) -> bool:
    if not minimum:
        return True
    have, need = _version_tuple(release), _version_tuple(minimum)
    return bool(have) and have >= need


def _fmt(template: str, values: Dict[str, str]) -> str:
    return re.sub(r"\{([a-z_]+)\}", lambda m: values.get(m.group(1), ""), template or "")


def _arch_from_tokens(cat: Catalog, norm: str) -> Optional[str]:
    for tok in re.split(r"[-.]", norm):
        if tok in cat.arch_aliases:
            return cat.arch_aliases[tok]
    return None


def _match_rule(cat: Catalog, rule: _Rule, norm: str) -> Optional[OsMatch]:
    r = rule.raw
    for pat in rule.patterns:
        m = pat.search(norm)
        if m:
            break
    else:
        return None
    g = {k: (v or "") for k, v in m.groupdict().items()}

    family = _fmt(r["family"], g) if "{" in r["family"] else r["family"]
    if family not in cat.families:
        family = "other"
    fam = cat.families[family]

    version = g.get("version", "")
    if r.get("version_dots") and version.isdigit():
        version = ".".join(version)
    if not version and g.get("codename"):
        version = (fam.get("codenames") or {}).get(g["codename"], "")
    if not version and g.get("build"):
        version = (r.get("build_map") or {}).get(g["build"], "")
    version = version.replace("-r2", "r2") if version.endswith("-r2") else version

    if "release" in r:
        release = r["release"]
    else:
        parts = int(r.get("release_parts") or fam.get("release_parts") or 1)
        release = ".".join(version.split(".")[:parts]) if version else ""

    arch_raw = g.get("arch") or ""
    arch = cat.arch_aliases.get(arch_raw, arch_raw or None) if arch_raw else _arch_from_tokens(cat, norm)
    edition = g.get("edition") or r.get("edition") or None

    values = {
        "family": family, "family_label": fam.get("label", family), "release": release, "version": version or release,
        "release_label": (r.get("release_labels") or {}).get(release, release),
        "flavor": g.get("flavor", ""), "flavor_label": (r.get("flavor_labels") or {}).get(g.get("flavor", ""), g.get("flavor", "")),
        "edition": edition or "", "edition_label": (r.get("edition_labels") or {}).get(edition or "", (edition or "").replace("-", " ")),
    }
    name = re.sub(r"\s{2,}", " ", _fmt(r.get("name") or "{family_label} {release}", values)).strip()
    name = name.replace("()", "").strip()
    key = _fmt(r.get("key") or "{family}-{release}", values).strip("-") or family

    ostype = r.get("ostype") or fam.get("ostype") or "other"
    win_editions: Tuple[Dict[str, Any], ...] = ()
    if family == "windows":
        ostype = (cat.windows.get("ostype") or {}).get(release, ostype)
        set_name = (r.get("windows_editions_by_release") or {}).get(release) or _fmt(r.get("windows_editions") or "", values)
        win_editions = tuple((cat.windows.get("editions") or {}).get(set_name, []))

    installer = r.get("installer")
    note = r.get("note")
    unattended = False
    if installer:
        cond = r.get("unattended_when") or {}
        why = None
        if not release or not _version_tuple(release):
            why = "the file name doesn't say which release this is"
        elif cond.get("arch") and arch and arch not in cond["arch"]:
            why = f"unattended install is wired for {', '.join(cond['arch'])} only (this ISO is {arch})"
        elif cond.get("min_release") and not release_at_least(release, cond["min_release"]):
            why = f"unattended install needs release {cond['min_release']} or newer"
        elif cond.get("editions") and not any(e in (edition or "") for e in cond["editions"]):
            why = f"unattended install needs the {' or '.join(cond['editions'])} edition"
        elif cond.get("not_editions") and any(e in (edition or "") for e in cond["not_editions"]):
            why = f"the {edition} edition isn't supported for unattended install"
        elif family == "windows" and not win_editions:
            why = "no Windows editions are listed for this release"
        if why:
            note = r.get("note_when_not") or (why[0].upper() + why[1:] + ".")
        else:
            unattended = True

    return OsMatch(
        key=key, family=family, family_label=fam.get("label", family), name=name, release=release,
        version=version or release, arch=arch, edition=edition, ostype=ostype, role=r.get("role", "os"),
        rule=r["id"], installer=installer if unattended else None, unattended=unattended, note=note,
        windows_editions=win_editions,
        repo=_fmt(r["repo"], values) if r.get("repo") else None,
        appstream=_fmt(r["appstream"], values) if r.get("appstream") else None,
        repo_metalink=_fmt(r["repo_metalink"], values) if r.get("repo_metalink") else None,
    )


@lru_cache(maxsize=8192)
def match_file(filename: str, kind: str = "iso") -> Optional[OsMatch]:
    """The OS a file name stands for, or None when no rule knows it. Cached: hundreds of ISOs stay cheap."""
    cat = catalog()
    norm = normalize(filename)
    if not norm:
        return None
    for rule in cat.rules:
        if kind not in rule.kinds:
            continue
        hit = _match_rule(cat, rule, norm)
        if hit:
            return hit
    return None


def describe_iso(filename: str) -> Dict[str, Any]:
    """JSON-ready OS info for one ISO, with a readable fallback for unknown files."""
    hit = match_file(filename, "iso")
    if hit:
        return hit.to_dict()
    cat = catalog()
    norm = normalize(filename)
    return {
        "key": f"file-{norm}", "family": "other", "family_label": cat.families.get("other", {}).get("label", "Other"),
        "name": re.split(r"[\\/]", filename)[-1], "release": "", "version": "", "arch": _arch_from_tokens(cat, norm),
        "edition": None, "ostype": "other", "role": "os", "rule": None, "installer": None, "unattended": False,
        "note": "Local-PVE doesn't recognise this file name, so there is no unattended install.",
        "windows_editions": [], "repo": None, "appstream": None, "repo_metalink": None,
    }


def installers_info() -> Dict[str, Dict[str, Any]]:
    return {k: dict(v) for k, v in catalog().installers.items()}


def windows_virtio_dir(release: str) -> Optional[str]:
    return (catalog().windows.get("virtio_dir") or {}).get(release)


# ── Cloud images ─────────────────────────────────────────────────────────────

def pick_cloud_file(image_id: str, filenames: Iterable[str]) -> Optional[str]:
    """
    The staged file that best serves cloud image `image_id` ('debian-12'), from the names in <storage>:import/.
    Exact '<id>.qcow2' first, then catalog matches for the same key: amd64 (or unknown arch) before other arches,
    newest-looking name (highest sort) first.
    """
    names = [n for n in filenames if n]
    exact = f"{image_id}.qcow2"
    if exact in names:
        return exact
    candidates = []
    for n in names:
        hit = match_file(n, "cloud")
        if hit and hit.key == image_id:
            candidates.append((hit.arch in (None, "amd64"), n))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return candidates[0][1]


def pick_best_iso(isos: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """For an OS key with several ISOs: unattended-capable first, then amd64, then the highest version, then name."""
    items = list(isos)
    if not items:
        return None

    def score(i: Dict[str, Any]):
        os_ = i.get("os") or {}
        return (bool(os_.get("unattended")), os_.get("arch") in (None, "amd64"), _version_tuple(os_.get("version", "")), i.get("name", ""))

    return max(items, key=score)
