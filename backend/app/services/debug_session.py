"""Minimal Python debug bridge: one ``python -m pdb`` process per session.

This is a real (CLI) debugger bridge — start a script under ``pdb``, send pdb commands
(``n`` / ``s`` / ``c`` / ``b 12`` / ``p x`` / ``q``) and read the output produced. It is not
a DAP server: breakpoints/variables work through pdb's own command language, and the UI
labels it as such instead of pretending to be a full IDE debugger.
"""
from __future__ import annotations

import atexit
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..utils import new_id

MAX_OUTPUT_CHARS = 200_000
MAX_SESSIONS = 4
SESSIONS: dict[str, "DebugSession"] = {}
_LOCK = threading.Lock()


class DebugSession:
    def __init__(self, project_id: int, project_path: str, script: str, args: list[str]) -> None:
        self.id = new_id("dbg-")
        self.project_id = project_id
        self.script = script
        self.args = args
        self.started_at = time.time()
        self.output = ""
        self.lock = threading.Condition()
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        cmd = [sys.executable, "-I", "-m", "pdb", script, *args]
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=project_path,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"无法启动调试进程：{exc}") from exc
        threading.Thread(target=self._reader, name=f"pdb-reader-{self.id}", daemon=True).start()

    def _reader(self) -> None:
        stream = self.proc.stdout
        if stream is None:
            return
        try:
            while True:
                ch = stream.read(1)
                if not ch:
                    break
                with self.lock:
                    self.output += ch
                    if len(self.output) > MAX_OUTPUT_CHARS:
                        self.output = self.output[-MAX_OUTPUT_CHARS:]
                    self.lock.notify_all()
        except (OSError, ValueError):
            pass
        finally:
            with self.lock:
                self.lock.notify_all()

    def state(self) -> str:
        if self.proc.poll() is not None:
            return "exited"
        tail = self.output.rstrip(" \t\r\n")
        return "paused" if tail.endswith("(Pdb)") else "running"

    def view(self) -> dict[str, Any]:
        return {
            "session_id": self.id,
            "project_id": self.project_id,
            "script": self.script,
            "args": self.args,
            "state": self.state(),
            "exit_code": self.proc.poll(),
            "started_at": self.started_at,
            "output": self.output[-6000:],
        }

    def wait_for_prompt(self, start_offset: int, timeout: float = 4.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        with self.lock:
            while True:
                tail = self.output[start_offset:]
                code = self.proc.poll()
                if code is not None:
                    # give the reader thread a moment to drain the last bytes
                    self.lock.wait(0.05)
                    tail = self.output[start_offset:]
                    return {"output": tail, "state": "exited", "exit_code": code, "prompt": ""}
                if tail.strip() and tail.rstrip(" \t\r\n").endswith("(Pdb)"):
                    return {"output": tail, "state": "paused", "exit_code": None, "prompt": "(Pdb) "}
                remaining = deadline - time.time()
                if remaining <= 0:
                    return {"output": tail, "state": "running", "exit_code": None, "prompt": ""}
                self.lock.wait(min(remaining, 0.2))

    def mark(self) -> int:
        with self.lock:
            return len(self.output)

    def command(self, cmd: str, timeout: float = 4.0) -> dict[str, Any]:
        cmd = (cmd or "").strip()
        if not cmd:
            raise HTTPException(status_code=400, detail="调试命令不能为空")
        if len(cmd) > 400:
            raise HTTPException(status_code=400, detail="调试命令过长")
        if self.proc.poll() is not None:
            return {"session_id": self.id, "output": "", "state": "exited", "exit_code": self.proc.returncode, "prompt": ""}
        if self.proc.stdin is None:
            raise HTTPException(status_code=500, detail="调试进程输入不可用")
        start = self.mark()
        try:
            self.proc.stdin.write(cmd + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"写入调试命令失败：{exc}") from None
        res = self.wait_for_prompt(start, timeout)
        res.update({"session_id": self.id, "command": cmd})
        return res

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass


def _safe_script(project_path: str, script: str) -> str:
    clean = (script or "").replace("\\", "/").strip()
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        raise HTTPException(status_code=400, detail="脚本路径需为项目内的相对路径")
    base = Path(project_path).resolve()
    target = (base / clean).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=400, detail="脚本路径越出项目目录") from None
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"脚本不存在：{clean}")
    if target.suffix.lower() != ".py":
        raise HTTPException(status_code=400, detail="当前调试桥仅支持 Python（.py）脚本")
    return clean


def start_session(project_id: int, project_path: str, script: str, args: list[str] | None = None) -> dict[str, Any]:
    if not Path(project_path).is_dir():
        raise HTTPException(status_code=400, detail="项目目录不存在")
    clean = _safe_script(project_path, script)
    args = [str(a) for a in (args or [])][:20]
    with _LOCK:
        # keep at most MAX_SESSIONS live processes: stop the oldest for this project first
        existing = [s for s in SESSIONS.values() if s.project_id == project_id]
        for s in existing:
            s.stop()
            SESSIONS.pop(s.id, None)
        if len(SESSIONS) >= MAX_SESSIONS:
            oldest = min(SESSIONS.values(), key=lambda s: s.started_at)
            oldest.stop()
            SESSIONS.pop(oldest.id, None)
        session = DebugSession(project_id, project_path, clean, args)
        first = session.wait_for_prompt(0, timeout=6.0)
        SESSIONS[session.id] = session
        view = session.view()
        view["output"] = first.get("output", view["output"])
        view["state"] = first.get("state", view["state"])
        view["exit_code"] = first.get("exit_code", view["exit_code"])
        return view


def _get(session_id: str) -> DebugSession:
    session = SESSIONS.get(session_id or "")
    if session is None:
        raise HTTPException(status_code=404, detail="调试会话不存在或已结束")
    return session


def send_command(session_id: str, command: str, timeout: float = 4.0) -> dict[str, Any]:
    return _get(session_id).command(command, timeout)


def stop_session(session_id: str | None = None, project_id: int | None = None) -> dict[str, Any]:
    stopped = 0
    targets = list(SESSIONS.values())
    for s in targets:
        if session_id and s.id != session_id:
            continue
        if project_id is not None and s.project_id != project_id:
            continue
        s.stop()
        SESSIONS.pop(s.id, None)
        stopped += 1
    if session_id and stopped == 0:
        raise HTTPException(status_code=404, detail="调试会话不存在或已结束")
    return {"stopped": stopped}


def current_session(project_id: int) -> dict[str, Any]:
    sessions = sorted((s for s in SESSIONS.values() if s.project_id == project_id), key=lambda s: s.started_at, reverse=True)
    if not sessions:
        return {"active": False, "session": None}
    latest = sessions[0]
    return {"active": latest.proc.poll() is None, "session": latest.view()}


def stop_all() -> None:
    for s in list(SESSIONS.values()):
        s.stop()
    SESSIONS.clear()


atexit.register(stop_all)
