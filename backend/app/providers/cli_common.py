"""Helpers for running official CLIs with argv arrays (no shell)."""
from __future__ import annotations

import asyncio
import os
import subprocess
from weakref import WeakSet
from typing import AsyncIterator

from ..command_guard import _kill_tree as kill_process_tree  # noqa: F401  (re-exported)
from ..command_guard import resolve_binary

_CANCELLED: WeakSet[asyncio.subprocess.Process] = WeakSet()
_ACTIVE_PROCESSES: dict[str, asyncio.subprocess.Process] = {}


async def spawn_cli(argv: list[str], cwd: str, env: dict[str, str], *, rpc: bool = False) -> asyncio.subprocess.Process:
    resolved = resolve_binary(argv)
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return await asyncio.create_subprocess_exec(
        *resolved,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE if rpc else asyncio.subprocess.DEVNULL,
        limit=8 * 1024 * 1024 if rpc else 65536,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **kwargs,
    )


async def stream_cli_lines(proc: asyncio.subprocess.Process) -> AsyncIterator[tuple[str, str]]:
    """Yield (channel, line) for stdout/stderr until both reach EOF."""
    queue: asyncio.Queue[tuple[str, str | None]] = asyncio.Queue()

    async def pump(stream: asyncio.StreamReader, name: str) -> None:
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                yield_line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                await queue.put((name, yield_line))
        finally:
            await queue.put((name, None))

    tasks = [
        asyncio.create_task(pump(proc.stdout, "stdout")),
        asyncio.create_task(pump(proc.stderr, "stderr")),
    ]
    finished: set[str] = set()
    try:
        while len(finished) < 2:
            channel, line = await queue.get()
            if line is None:
                finished.add(channel)
                continue
            yield channel, line
        await proc.wait()
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def register_process(session_id: str, proc: asyncio.subprocess.Process) -> None:
    if session_id:
        _ACTIVE_PROCESSES[session_id] = proc


def unregister_process(session_id: str, proc: asyncio.subprocess.Process | None = None) -> None:
    current = _ACTIVE_PROCESSES.get(session_id)
    if current is not None and proc is not None and current is not proc:
        return
    _ACTIVE_PROCESSES.pop(session_id, None)


def was_cancelled(proc: asyncio.subprocess.Process) -> bool:
    return proc in _CANCELLED


async def cancel_registered(session_id: str) -> bool:
    proc = _ACTIVE_PROCESSES.get(session_id)
    if proc is None:
        return False
    _CANCELLED.add(proc)
    await kill_process_tree(proc)
    _ACTIVE_PROCESSES.pop(session_id, None)
    return True


def classify_cli_error(text: str) -> str:
    low = (text or "").lower()
    if any(k in low for k in ("not logged in", "login required", "401", "unauthorized", "authentication failed", "invalid api key")):
        return "auth_expired"
    if any(k in low for k in ("usage limit", "quota", "insufficient", "credit balance")):
        return "quota_exceeded"
    if any(k in low for k in ("rate limit", "429", "too many requests")):
        return "rate_limited"
    if any(k in low for k in ("timed out", "timeout")):
        return "timeout"
    return "cli_error"
