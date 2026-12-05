"""agent.update in a temporary fake install tree; downloads, pip and restarts are faked."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest
from conftest import make_ctx, run

from lpve_agent import update
from lpve_agent.actions import common
from lpve_agent.config import Config
from lpve_agent.protocol import ActionError
from lpve_agent.runtime import InstallLayout, Runtime

CFG = Config("http://10.0.0.5:8000", "agent-1", "secret")


def make_zip(version: str, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("lpve_agent/__init__.py", f'__version__ = "{version}"\n')
        zf.writestr("lpve_agent/actions/__init__.py", "")
        zf.writestr("requirements.txt", "websockets==17.4\n")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def make_layout(tmp_path: Path) -> InstallLayout:
    root = tmp_path / "LocalPVE-Agent"
    app = root / "app"
    (app / "lpve_agent").mkdir(parents=True)
    (app / "lpve_agent" / "__init__.py").write_text('__version__ = "2.0.0"\n')
    py = root / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    py.parent.mkdir(parents=True)
    py.write_text("")
    layout = InstallLayout.detect(app / "lpve_agent")
    assert layout is not None
    return layout


def test_versions_and_urls():
    assert update.is_newer("2.0.1", "2.0.0")
    assert not update.is_newer("2.0.0", "2.0.0")
    assert not update.is_newer("1.9", "2.0.0")
    assert update.resolve_package_url("http://10.0.0.5:8000", "/agents/package") == "http://10.0.0.5:8000/agents/package"
    assert update.resolve_package_url("http://h:8000/api", "agents/package").startswith("http://h:8000/api/agents/")
    assert update.resolve_package_url("http://h:8000", "http://h:8000/agents/package?x=1").endswith("?x=1")
    for bad in ["http://evil:8000/agents/package", "https://h:8000/agents/package", "http://h:9000/p"]:
        with pytest.raises(ActionError):
            update.resolve_package_url("http://h:8000", bad)


def test_layout_detection(tmp_path):
    assert InstallLayout.detect(tmp_path / "x" / "lpve_agent") is None
    layout = make_layout(tmp_path)
    assert layout.app.name == "app"


@pytest.mark.parametrize("name", ["../evil.py", "/abs.py", "C:/x.py", "a/../../b.py"])
def test_safe_extract_rejects(tmp_path, name):
    zpath = tmp_path / "p.zip"
    zpath.write_bytes(make_zip("9.0.1", {name: b"x"}))
    with pytest.raises(ActionError):
        update.safe_extract(zpath, tmp_path / "out")


def test_apply_update_swaps(tmp_path):
    layout = make_layout(tmp_path)
    data = make_zip("9.0.1")
    fetched, pip_calls, progress = [], [], []

    def fetch(url, cfg):
        fetched.append(url)
        return data

    new_app = update.apply_update(
        CFG,
        layout,
        {"url": "/agents/package", "sha256": update.sha256_hex(data), "version": "9.0.1"},
        progress=progress.append,
        fetch=fetch,
        pip_install=lambda py, req: pip_calls.append((py, req.name)),
    )
    assert fetched == ["http://10.0.0.5:8000/agents/package"]
    assert pip_calls == [(layout.venv_python, "requirements.txt")]
    assert update.package_version(new_app) == "9.0.1"
    assert update.package_version(layout.root / "app.old") == "2.0.0"
    assert not (layout.root / "app.new").exists() and not (layout.root / "update.zip").exists()
    assert progress[0].startswith("Downloading")


def test_apply_update_rejects(tmp_path):
    layout = make_layout(tmp_path)
    data = make_zip("9.0.1")
    good = {"url": "/agents/package", "sha256": update.sha256_hex(data), "version": "9.0.1"}
    kw = {"fetch": lambda u, c: data, "pip_install": lambda p, r: None}
    with pytest.raises(ActionError) as info:
        update.apply_update(CFG, layout, {**good, "version": "2.0.0"}, **kw)
    assert info.value.code == "bad_params"
    with pytest.raises(ActionError) as info:
        update.apply_update(CFG, layout, {**good, "sha256": "0" * 64}, **kw)
    assert "sha256" in info.value.message
    with pytest.raises(ActionError):
        update.apply_update(CFG, layout, {**good, "version": "9.0.2"}, **kw)  # zip says 9.0.1
    # nothing was swapped
    assert update.package_version(layout.app) == "2.0.0"
    assert not (layout.root / "app.new").exists()


def test_agent_update_action_not_in_foreground():
    async def main():
        ctx, _ = make_ctx()
        handler = common.make_agent_update(Runtime(CFG, foreground=True))
        await handler(ctx, {"url": "/p", "sha256": "0" * 64, "version": "9.0"})

    with pytest.raises(ActionError) as info:
        run(main())
    assert info.value.code == "not_supported"


def test_agent_update_action_restarts(tmp_path, monkeypatch):
    layout = make_layout(tmp_path)
    data = make_zip("9.1.0")
    restarts = []
    monkeypatch.setattr(update, "download", lambda url, cfg, max_bytes=0: data)
    monkeypatch.setattr(update, "_pip_install", lambda py, req: None)
    monkeypatch.setattr(update, "restart_service", lambda: restarts.append(1))

    async def main():
        import asyncio

        ctx, _ = make_ctx()
        handler = common.make_agent_update(Runtime(CFG, foreground=False, layout=layout))
        res = await handler(ctx, {"url": "/agents/package", "sha256": update.sha256_hex(data), "version": "9.1.0"})
        await asyncio.sleep(1.2)
        return res

    assert run(main()) == {"restarting": True}
    assert restarts == [1]
    assert update.package_version(layout.app) == "9.1.0"
