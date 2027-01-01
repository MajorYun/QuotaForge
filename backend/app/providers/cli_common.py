"""Helpers for running official CLIs with argv arrays (no shell)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import subprocess
from weakref import WeakSet
from typing import AsyncIterator

from ..command_guard import _kill_tree as kill_process_tree  # noqa: F401  (re-exported)
from ..command_guard import resolve_binary

_CANCELLED: WeakSet[asyncio.subprocess.Process] = WeakSet()
_ACTIVE_PROCESSES: dict[str, asyncio.subprocess.Process] = {}


def delegated_binary(name: str, roots: list[str], *, executable: bool = True) -> str:
    binary = Path(name)
    if binary.is_absolute():
        candidates = [binary]
    else:
        if not executable or binary.name != name:
            raise PermissionError("受限执行不使用相对启动器路径")
        candidates = [Path(directory)/binary for directory in os.get_exec_path() if Path(directory).is_absolute()]
    excluded = [Path(root).resolve() for root in roots if root]
    for candidate in candidates:
        found = shutil.which(str(candidate)) if executable else str(candidate) if candidate.is_file() else None
        if found:
            source = Path(found).absolute()
            resolved = source.resolve(strict=True)
            if any(resolved.is_relative_to(root) or source.is_relative_to(root) for root in excluded):
                raise PermissionError("受限执行禁止使用项目目录内的启动器")
            return str(resolved)
    raise FileNotFoundError("未在系统 PATH 或官方安装目录找到 CLI")


def delegated_env(env: dict[str, str], roots: list[str]) -> dict[str, str]:
    excluded = [Path(root).resolve() for root in roots if root]
    paths = [v for k,v in env.items() if k.upper() == "PATH"]
    normalized = {"PATH": paths[0] if len(set(paths)) == 1 else ""}
    directories = (Path(directory) for directory in os.get_exec_path(normalized))
    path = os.pathsep.join(str(p) for p in directories if p.is_absolute()
                           and not any(p.resolve().is_relative_to(root) for root in excluded))
    return {**{k:v for k,v in env.items() if k.upper() != "PATH"}, "PATH": path}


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
