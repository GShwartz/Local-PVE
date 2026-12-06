"""Read shell history files and yield the new command lines (docs/AGENTS_DESIGN.md §16).

"History files only": PSReadLine ``ConsoleHost_history.txt``, ``~/.bash_history`` and ``~/.zsh_history`` for each
real user on the machine (the service runs as SYSTEM/root and can read every home; a foreground agent sees only its
own). cmd.exe keeps no history, so it has no source here.

The reader is incremental: for each file it remembers ``(size, mtime, offset, line)`` and reads only the bytes past
``offset``. A file smaller than ``offset`` was truncated or rewritten (zsh rewrites ``.zsh_history``), so it restarts
from the top. Parsing is split into small pure helpers so they can be unit-tested without real files:
``parse_bash``, ``parse_zsh`` (``: <epoch>:<dur>;cmd`` extended history), ``parse_psreadline`` (backtick line
continuation). Everything here is best-effort and read-only; it never writes to a history file.
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

MAX_LINE = 8000           # mirror the backend's COMMAND_MAX; longer lines are truncated
READ_CHUNK_MAX = 4_000_000  # never read more than ~4 MB from one file in a pass


@dataclass
class Record:
    user: Optional[str]
    shell: str
    source: str
    command: str
    seq: int
    executed_at: Optional[float] = None

    def as_item(self) -> Dict[str, Any]:
        item: Dict[str, Any] = {"user": self.user, "shell": self.shell, "source": self.source,
                                "command": self.command, "seq": self.seq}
        if self.executed_at is not None:
            item["executed_at"] = self.executed_at
        return item


# ── pure line parsers (text -> list of (command, executed_at), 1-based nothing) ──
def _clip(cmd: str) -> str:
    return cmd[:MAX_LINE]


def parse_bash(text: str) -> List[Tuple[str, Optional[float]]]:
    """``~/.bash_history``: one command per line. With ``HISTTIMEFORMAT`` set, bash writes a ``#<epoch>`` line
    before each command; use it as that command's time."""
    out: List[Tuple[str, Optional[float]]] = []
    pending_ts: Optional[float] = None
    for line in text.splitlines():
        if line.startswith("#") and line[1:].strip().isdigit():
            pending_ts = float(line[1:].strip())
            continue
        cmd = line.strip()
        if cmd:
            out.append((_clip(cmd), pending_ts))
        pending_ts = None
    return out


def parse_zsh(text: str) -> List[Tuple[str, Optional[float]]]:
    """``~/.zsh_history``: plain lines, or extended history ``: <epoch>:<elapsed>;command``. A command continued
    with a trailing backslash spans lines; join them."""
    out: List[Tuple[str, Optional[float]]] = []
    ts: Optional[float] = None
    buf: Optional[str] = None
    for raw in text.splitlines():
        line = raw
        if buf is None and line.startswith(": ") and ";" in line:
            head, _, cmd = line.partition(";")
            parts = head[2:].split(":")
            try:
                ts = float(parts[0])
            except (ValueError, IndexError):
                ts = None
            line = cmd
        if buf is not None:
            line = buf + "\n" + line
            buf = None
        if line.endswith("\\"):
            buf = line[:-1]
            continue
        cmd = line.strip()
        if cmd:
            out.append((_clip(cmd), ts))
        ts = None
    if buf is not None and buf.strip():
        out.append((_clip(buf.strip()), ts))
    return out


def parse_psreadline(text: str) -> List[Tuple[str, Optional[float]]]:
    """PSReadLine ``ConsoleHost_history.txt``: plain lines, no timestamps. A multi-line command is stored with a
    trailing backtick on all but its last line; join those."""
    out: List[Tuple[str, Optional[float]]] = []
    buf: Optional[str] = None
    for line in text.splitlines():
        cur = (buf + "\n" + line) if buf is not None else line
        if line.endswith("`"):
            buf = cur[:-1]  # drop the continuation backtick, keep what we have so far
            continue
        buf = None
        cmd = cur.strip()
        if cmd:
            out.append((_clip(cmd), None))
    if buf is not None and buf.strip():
        out.append((_clip(buf.strip()), None))
    return out


PARSERS: Dict[str, Callable[[str], List[Tuple[str, Optional[float]]]]] = {
    "bash": parse_bash, "zsh": parse_zsh, "powershell": parse_psreadline,
}


# ── where the history files are ──────────────────────────────────────────────
def user_history_files() -> List[Tuple[str, str, Path]]:
    """``(user, shell, path)`` for every history file that exists on this machine, best effort."""
    out: List[Tuple[str, str, Path]] = []
    for user, home in _user_homes():
        for shell, rel in _REL.get(_family(), ()):
            p = home / rel
            try:
                if p.is_file():
                    out.append((user, shell, p))
            except OSError:
                pass
    return out


def _family() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


_REL: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "windows": (("powershell", r"AppData\Roaming\Microsoft\Windows\PowerShell\PSReadLine\ConsoleHost_history.txt"),),
    "linux": (("bash", ".bash_history"), ("zsh", ".zsh_history")),
    "macos": (("bash", ".bash_history"), ("zsh", ".zsh_history")),
}


def _user_homes() -> List[Tuple[str, Path]]:
    fam = _family()
    homes: List[Tuple[str, Path]] = []
    if fam == "windows":
        base = Path(os.environ.get("SystemDrive", "C:") + "\\Users")
        skip = {"Public", "Default", "Default User", "All Users", "defaultuser0"}
        homes = [(p.name, p) for p in _listdirs(base) if p.name not in skip]
    else:
        base = Path("/Users") if fam == "macos" else Path("/home")
        homes = [(p.name, p) for p in _listdirs(base)]
        root = Path("/var/root") if fam == "macos" else Path("/root")
        if root.is_dir():
            homes.append(("root", root))
    return homes


def _listdirs(base: Path) -> List[Path]:
    try:
        return [p for p in base.iterdir() if p.is_dir()]
    except OSError:
        return []


# ── incremental read ─────────────────────────────────────────────────────────
def read_new_text(path: Path, prev: Dict[str, Any]) -> Tuple[Optional[str], Dict[str, Any], int]:
    """New text since the last pass and the updated per-file state, plus the line offset to number new lines from.
    Returns ``(None, prev, base_line)`` when nothing is new. Truncation/rewrite resets to the top."""
    try:
        st = path.stat()
    except OSError:
        return None, prev, int(prev.get("line", 0))
    size, mtime = st.st_size, st.st_mtime
    offset = int(prev.get("offset", 0))
    base_line = int(prev.get("line", 0))
    if size < offset or mtime < float(prev.get("mtime", 0)) - 1:
        offset, base_line = 0, 0  # truncated or replaced: start over
    if size == offset and offset != 0:
        return None, {"size": size, "mtime": mtime, "offset": offset, "line": base_line}, base_line
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            data = fh.read(READ_CHUNK_MAX)
    except OSError:
        return None, prev, base_line
    text = data.decode("utf-8", errors="replace")
    new_offset = offset + len(data)
    return text, {"size": size, "mtime": mtime, "offset": new_offset, "line": base_line}, base_line


def collect(files: Iterable[Tuple[str, str, Path]], state: Dict[str, Dict[str, Any]],
            max_records: int = 500) -> Tuple[List[Record], Dict[str, Dict[str, Any]]]:
    """Read the new lines from each file and return the records plus the updated state. Stops at ``max_records``
    (the rest comes next pass; state only advances for files that were fully consumed within the cap)."""
    records: List[Record] = []
    new_state = dict(state)
    for user, shell, path in files:
        if len(records) >= max_records:
            break
        key = str(path)
        text, file_state, base_line = read_new_text(path, state.get(key, {}))
        if text is None:
            new_state[key] = file_state
            continue
        parser = PARSERS.get(shell)
        if parser is None:
            new_state[key] = file_state
            continue
        parsed = parser(text)
        room = max_records - len(records)
        for i, (cmd, ts) in enumerate(parsed[:room]):
            records.append(Record(user=user, shell=shell, source=key, command=cmd,
                                  seq=base_line + i, executed_at=ts))
        if len(parsed) <= room:
            file_state["line"] = base_line + len(parsed)
            new_state[key] = file_state
        else:
            # Hit the cap mid-file: keep the old offset so the rest is read next pass.
            new_state[key] = state.get(key, {"size": 0, "mtime": 0.0, "offset": 0, "line": base_line})
    return records, new_state


def seed_state(files: Iterable[Tuple[str, str, Path]]) -> Dict[str, Dict[str, Any]]:
    """State that marks every current line as already seen (used the first time recording is enabled, so old
    history isn't shipped wholesale). Best effort."""
    state: Dict[str, Dict[str, Any]] = {}
    for _user, shell, path in files:
        try:
            st = path.stat()
            data = path.read_bytes()
        except OSError:
            continue
        parser = PARSERS.get(shell)
        lines = len(parser(data.decode("utf-8", errors="replace"))) if parser else 0
        state[str(path)] = {"size": st.st_size, "mtime": st.st_mtime, "offset": len(data), "line": lines}
    return state
