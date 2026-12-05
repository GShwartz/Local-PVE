"""Shared test helpers. Nothing here touches the real system beyond localhost sockets and temp files."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lpve_agent.dispatcher import JobContext, OutputBatcher  # noqa: E402


class Recorder:
    """A ``send`` callable that keeps every frame."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.event = asyncio.Event()

    async def __call__(self, msg: dict[str, Any]) -> None:
        # Round-trip through JSON like the real socket does.
        self.frames.append(json.loads(json.dumps(msg, default=str)))
        self.event.set()

    def of(self, kind: str, job_id: str | None = None) -> list[dict[str, Any]]:
        return [f for f in self.frames if f["type"] == kind and (job_id is None or f.get("id") == job_id)]

    async def wait_result(self, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
        async def poll() -> dict[str, Any]:
            while True:
                found = self.of("result", job_id)
                if found:
                    return found[0]
                self.event.clear()
                await self.event.wait()

        return await asyncio.wait_for(poll(), timeout)


def make_ctx(job_id: str = "j1", action: str = "test") -> tuple[JobContext, Recorder]:
    rec = Recorder()
    loop = asyncio.get_running_loop()
    ctx = JobContext(job_id, action, loop, OutputBatcher(job_id, rec, interval=0.01))
    return ctx, rec


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()
