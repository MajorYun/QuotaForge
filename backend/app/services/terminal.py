"""Guarded one-off command execution and an interactive pseudo terminal for the desktop workbench.

Two modes with different guarantees:

* ``run_command`` runs a single non-interactive command from the project's own root directory.
  It is validated by :mod:`app.command_guard` (argv only, allow-listed binaries, shell
  metacharacters rejected, scrubbed environment, process-tree kill on timeout). It is what the
  *测试与诊断* panel uses to run verification commands and locate errors.
* ``PtySession`` is an interactive terminal (ConPTY on Windows through pywinpty, or a POSIX pty).
  It is only reachable through the loopback-bound backend; the UI additionally labels it as
  "当前用户权限" because interactive typing bypasses the read-only command guard of task
  verification. The Tauri desktop build prefers a native ConPTY session owned by the Rust shell.

Nothing here writes into the database or touches task state.
"""
from __future__ import annotations

import asyncio
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..command_guard import (
    CommandRejected,
    parse_command,
    resolve_binary,
    run_verify_command,
    scrubbed_env,
)

ALLOWED_PLATFORMS = {"auto", "win32", "posix"}
MAX_INPUT_BYTES = 16 * 1024
MAX_DIMENSION = 500
MIN_DIMENSION = 2


class TerminalError(RuntimeError):
    def __init__(self, message: str, code: str = "terminal_error") -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# one-off guarded execution
# ---------------------------------------------------------------------------
def validate_cwd(cwd: str, root: str) -> str:
    """Ensure ``cwd`` is the project root or a subdirectory inside it."""
    base = Path(root).resolve()
    target = Path(cwd).resolve()
    if target != base and base not in target.parents:
        raise TerminalError("工作目录必须在项目目录内", "cwd_outside_project")
    if not target.is_dir():
        raise TerminalError("工作目录不存在", "cwd_missing")
    return str(target)


async def run_command(
    command: str,
    cwd: str,
    root: str,
    timeout: int = 120,
    output_limit: int = 24000,
) -> dict[str, Any]:
    """Validate then execute a single command in an allow-listed, argv-only form."""
    workdir = validate_cwd(cwd or root, root)
    timeout = max(1, min(int(timeout), 1800))
    result = await run_verify_command(command, workdir, timeout=timeout, output_limit=output_limit)
    data = result.to_dict()
    data["cwd"] = workdir
    data["verified_real_commands"] = True
    return data


# ---------------------------------------------------------------------------
# interactive pseudo terminal
# ---------------------------------------------------------------------------
def _clamp_dim(value: int, fallback: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(MIN_DIMENSION, min(MAX_DIMENSION, n))


def _shell_for(platform: str) -> tuple[list[str], str]:
    if platform == "win32":
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/Q", "/K", "chcp 65001>nul"], "cmd.exe"
    shell = os.environ.get("SHELL") or "/bin/bash"
    if not Path(shell).exists():
        shell = shutil.which("bash") or "/bin/sh"
    return [shell, "-i"], Path(shell).name


def _resolve_platform(requested: str) -> str:
    if requested in ("win32", "posix"):
        return requested
    return "win32" if os.name == "nt" else "posix"


def terminal_backend_info() -> dict[str, Any]:
    """Report which PTY backend this backend process can offer (no fake capability)."""
    if os.name == "nt":
        try:
            import winpty  # type: ignore  # noqa: F401
            available = True
        except Exception:  # pragma: no cover - depends on optional dependency
            available = False
        return {"pty": "winpty" if available else "unavailable", "shell": "cmd.exe", "platform": "win32"}
    pty_ok = Path("/dev/ptmx").exists() or sys.platform != "win32"
    return {"pty": "posix-pty" if pty_ok else "unavailable", "shell": _shell_for("posix")[1], "platform": "posix"}


@dataclass
class PtySession:
    """Thread-backed PTY bridge. ``read`` and ``write`` are blocking and run in worker threads."""

    cwd: str
    platform: str
    cols: int = 100
    rows: int = 30
    _proc: Any = None
    _fd: int | None = None
    _master_fd: int | None = None
    _closed: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)
    shell_name: str = ""
    argv: list[str] = field(default_factory=list)

    # -- lifecycle -------------------------------------------------------
    def spawn(self, env_extra: dict[str, str] | None = None) -> None:
        env = scrubbed_env(env_extra)
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        argv, name = _shell_for(self.platform)
        if self.platform == "win32":
            try:
                from winpty import PtyProcess  # type: ignore
            except Exception as exc:  # pragma: no cover
                raise TerminalError("后端缺少 pywinpty，无法启动交互式终端", "pty_unavailable") from exc
            try:
                self._proc = PtyProcess.spawn(argv, dimensions=(self.rows, self.cols), cwd=self.cwd, env=env)
            except Exception as exc:
                raise TerminalError(f"无法启动终端：{exc}", "pty_spawn_failed") from exc
            self.shell_name = name
            self.argv = argv
            return
        import fcntl  # noqa: PLC0415 - POSIX only
        import pty  # noqa: PLC0415
        import struct  # noqa: PLC0415
        import termios  # noqa: PLC0415

        master, slave = pty.openpty()
        try:
            # best-effort exit bookkeeping: pty.openpty + subprocess
            proc = subprocess.Popen(
                argv,
                cwd=self.cwd,
                env=env,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                close_fds=True,
                start_new_session=True,
            )
        finally:
            try:
                os.close(slave)
            except OSError:
                pass
        self._proc = proc
        self._master_fd = master
        self.shell_name = name
        self.argv = argv
        self._set_posix_size(master, self.rows, self.cols, fcntl, struct, termios)

    @staticmethod
    def _set_posix_size(fd: int, rows: int, cols: int, fcntl: Any, struct: Any, termios: Any) -> None:
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    # -- I/O -------------------------------------------------------------
    def read(self, size: int = 4096) -> bytes:
        """Block until output is available. Raises EOFError when the child exits."""
        if self._closed:
            raise EOFError
        if self.platform == "win32":
            try:
                data = self._proc.read(size)
            except EOFError:
                raise
            except Exception as exc:  # pragma: no cover - surfaced as transport error
                if not self.alive():
                    raise EOFError from exc
                raise
            if data is None or data == "":
                raise EOFError
            return data.encode("utf-8", errors="replace") if isinstance(data, str) else data
        try:
            data = os.read(self._master_fd, size)  # type: ignore[arg-type]
        except OSError as exc:
            raise EOFError from exc
        if not data:
            raise EOFError
        return data

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        if self.platform == "win32":
            text = data.decode("utf-8", errors="replace")
            try:
                self._proc.write(text)
            except EOFError:
                pass
            return
        try:
            os.write(self._master_fd, data)  # type: ignore[arg-type]
        except OSError:
            pass

    def set_size(self, cols: int, rows: int) -> None:
        self.cols = _clamp_dim(cols, self.cols)
        self.rows = _clamp_dim(rows, self.rows)
        if self._closed:
            return
        if self.platform == "win32":
            try:
                self._proc.setwinsize(self.rows, self.cols)
            except Exception:
                pass
            return
        import fcntl  # noqa: PLC0415
        import struct  # noqa: PLC0415
        import termios  # noqa: PLC0415
        if self._master_fd is not None:
            self._set_posix_size(self._master_fd, self.rows, self.cols, fcntl, struct, termios)

    def alive(self) -> bool:
        if self._closed:
            return False
        if self._proc is None:
            return False
        if self.platform == "win32":
            try:
                return bool(self._proc.isalive())
            except Exception:
                return False
        return self._proc.poll() is None

    def exit_code(self) -> int | None:
        if self.platform == "win32":
            return None if self.alive() else getattr(self._proc, "exitstatus", None)
        return None if self._proc is None else self._proc.poll()

    def terminate(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
        try:
            if proc is not None:
                if self.platform == "win32":
                    proc.terminate(force=True)
                else:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        proc.kill()
        except Exception:
            pass
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None


class PtyBridge:
    """Async wrapper around a :class:`PtySession` using worker threads for blocking reads."""

    def __init__(self, session: PtySession) -> None:
        self.session = session
        self._out: "asyncio.Queue[bytes | None]" = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        self._reader = threading.Thread(target=self._pump, name="qf-pty-reader", daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        try:
            while True:
                data = self.session.read(4096)
                self._loop.call_soon_threadsafe(self._out.put_nowait, data)
        except EOFError:
            self._loop.call_soon_threadsafe(self._out.put_nowait, None)
        except Exception:
            self._loop.call_soon_threadsafe(self._out.put_nowait, None)

    async def read(self, timeout: float | None = None) -> bytes | None:
        if timeout is None:
            return await self._out.get()
        try:
            return await asyncio.wait_for(self._out.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return b""

    async def write(self, data: bytes) -> None:
        try:
            self.session.write(data)
        except Exception:
            pass

    async def resize(self, cols: int, rows: int) -> None:
        self.session.set_size(cols, rows)

    def stop(self) -> None:
        self.session.terminate()
        try:
            self._loop.call_soon_threadsafe(self._out.put_nowait, None)
        except RuntimeError:
            pass


def make_session(cwd: str, root: str, platform: str = "auto", cols: int = 100, rows: int = 30) -> PtySession:
    workdir = validate_cwd(cwd or root, root)
    resolved = _resolve_platform(platform)
    session = PtySession(cwd=workdir, platform=resolved, cols=_clamp_dim(cols, 100), rows=_clamp_dim(rows, 30))
    session.spawn()
    return session


def validate_input(data: Any) -> bytes | None:
    """Encode terminal input frames; returns ``None`` for frames that are not input."""
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        return None
    if len(raw) > MAX_INPUT_BYTES:
        raw = raw[:MAX_INPUT_BYTES]
    return raw
