"""Minimal MCP stdio client (newline-delimited JSON-RPC 2.0) plus the launch wrapper.

Two modes:

* ``python -m app.services.mcp_client --server <name>`` — used when Codex (or another
  MCP-capable client) launches the server we registered: reads the server row from the
  local database, resolves its environment from the encrypted store and execs the real
  server command with stdio passed through untouched.
* ``McpClientError`` / ``StdioSession`` — the in-process probe used by an explicit
  "连接检查": spawn the process, ``initialize`` → ``notifications/initialized`` →
  ``tools/list``, then close. A failure is always reported, never assumed away.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ..command_guard import scrubbed_env

PROTOCOL_VERSION = "2025-06-18"
CLIENT_NAME = "quotaforge"
CLIENT_VERSION = "0.5"


class McpClientError(RuntimeError):
    def __init__(self, message: str, code: str = "mcp_client_error") -> None:
        super().__init__(message)
        self.code = code


def _safe_quote(value: str) -> str:
    """TOML literal string when possible (keeps Windows backslashes readable)."""
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def codex_override(name: str, row: Any) -> list[str]:
    """``-c`` overrides that register one stdio MCP server with the official Codex CLI.

    Secrets are deliberately not passed here (the wrapper reads them from the local
    encrypted store at launch); only non-secret env vars are included.
    """
    from .mcp_service import _resolve_env

    overrides = [
        f"mcp_servers.{name}.command={_safe_quote(sys.executable)}",
        f"mcp_servers.{name}.args={_safe_quote('-m')},{_safe_quote('app.services.mcp_client')},"
        f"{_safe_quote('--server')},{_safe_quote(name)}",
    ]
    if row.cwd:
        overrides.append(f"mcp_servers.{name}.cwd={_safe_quote(row.cwd)}")
    cfg = (row.config or {}).get("env") or {}
    for key, raw in cfg.items():
        ref = str(raw)
        if ":" in ref and ref.split(":", 1)[0] in ("vault", "keyring", "auto"):
            continue  # secret: resolved at launch by the wrapper
        overrides.append(f"mcp_servers.{name}.env.{key}={_safe_quote(ref)}")
    return overrides


class StdioSession:
    """One-shot JSON-RPC session against a stdio MCP server."""

    def __init__(self, argv: list[str], env: dict[str, str] | None = None, cwd: str | None = None,
                 timeout: float = 30.0) -> None:
        self.argv = list(argv)
        self.env = env if env is not None else {}
        self.cwd = cwd
        self.timeout = timeout
        self.proc: asyncio.subprocess.Process | None = None
        self.stderr_lines: list[str] = []
        self._reader: asyncio.Task | None = None
        self._stderr_reader: asyncio.Task | None = None
        self._messages: asyncio.Queue[Any] = asyncio.Queue()
        self._next_id = 0
        self._closed = False

    async def start(self) -> None:
        if not self.argv:
            raise McpClientError("未配置启动命令", "empty_command")
        exe = self.argv[0]
        if Path(exe).exists() is False and shutil.which(exe) is None:
            raise McpClientError(f"找不到可执行文件：{exe}", "command_not_found")
        env = scrubbed_env(self.env)
        backend_root = str(Path(__file__).resolve().parents[2])  # backend/ so `-m app...` resolves
        env["PYTHONPATH"] = backend_root + ((os.pathsep + env["PYTHONPATH"]) if env.get("PYTHONPATH") else "")
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(asyncio.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                cwd=self.cwd or str(Path.home()),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **kwargs,
            )
        except FileNotFoundError as exc:
            raise McpClientError(f"找不到可执行文件：{exe}", "command_not_found") from exc
        except PermissionError as exc:
            raise McpClientError(f"没有执行权限：{exe}", "permission_denied") from exc
        except OSError as exc:
            raise McpClientError(f"无法启动进程：{exc}", "spawn_failed") from exc
        self._reader = asyncio.create_task(self._read_stdout())
        self._stderr_reader = asyncio.create_task(self._read_stderr())

    async def _read_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        while True:
            raw = await self.proc.stdout.readline()
            if not raw:
                await self._messages.put(("eof", None))
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # non-JSON log noise on stdout is ignored per MCP framing rules
            if isinstance(msg, dict):
                await self._messages.put(("msg", msg))

    async def _read_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        while True:
            raw = await self.proc.stderr.readline()
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self.stderr_lines.append(line)
                if len(self.stderr_lines) > 30:
                    self.stderr_lines.pop(0)

    async def send(self, method: str, params: dict[str, Any] | None = None, *, notification: bool = False,
                   timeout: float | None = None) -> Any:
        if self.proc is None or self.proc.stdin is None:  # pragma: no cover
            raise McpClientError("进程未启动", "not_started")
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if notification:
            await self._write(payload)
            return None
        self._next_id += 1
        rid = self._next_id
        payload["id"] = rid
        await self._write(payload)
        return await self._wait_for(rid, timeout if timeout is not None else self.timeout)

    async def _write(self, payload: dict[str, Any]) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        try:
            self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            raise McpClientError(f"写入失败（服务器进程可能已退出）：{exc}", "broken_pipe") from exc

    async def _wait_for(self, rid: int, timeout: float) -> Any:
        deadline = time.monotonic() + max(1.0, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpClientError(f"等待响应超时（{timeout:.0f}s）", "timeout")
            try:
                kind, msg = await asyncio.wait_for(self._messages.get(), timeout=remaining)
            except asyncio.TimeoutError:
                raise McpClientError(f"等待响应超时（{timeout:.0f}s）", "timeout") from None
            if kind == "eof":
                tail = self.stderr_lines[-1] if self.stderr_lines else ""
                raise McpClientError("服务器进程已退出" + (f"：{tail[:300]}" if tail else ""), "process_exited")
            if not isinstance(msg, dict):
                continue
            if msg.get("id") == rid:
                if "error" in msg and msg["error"]:
                    err = msg["error"]
                    detail = err.get("message") if isinstance(err, dict) else str(err)
                    raise McpClientError(f"JSON-RPC 错误：{detail}", "rpc_error")
                return msg.get("result")
            # notifications / server→client requests are ignored for a read-only probe

    async def connect_and_list(self) -> dict[str, Any]:
        await self.start()
        try:
            init = await self.send("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": CLIENT_NAME, "version": CLIENT_VERSION},
            })
            await self.send("notifications/initialized", {}, notification=True)
            if not isinstance(init, dict):
                raise McpClientError("initialize 返回格式不正确", "invalid_response")
            tools_result = await self.send("tools/list", {})
            tools = []
            if isinstance(tools_result, dict) and isinstance(tools_result.get("tools"), list):
                tools = tools_result["tools"]
            elif tools_result is not None:
                raise McpClientError("tools/list 返回格式不正确", "invalid_response")
            return {
                "protocolVersion": init.get("protocolVersion") or "",
                "serverInfo": init.get("serverInfo") or {},
                "capabilities": init.get("capabilities") or {},
                "tools": tools,
            }
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        for task in (self._reader, self._stderr_reader):
            if task is not None and not task.done():
                task.cancel()


# ---------------------------------------------------------------------------
# launcher wrapper: python -m app.services.mcp_client --server <name> | -- --cmd ...
# ---------------------------------------------------------------------------
def _load_server(name: str):
    """Read one server row from the local database (sync, before exec)."""
    from ..config import get_settings

    settings = get_settings()
    db_path = Path(settings.data_dir) / "quotaforge.db"
    if not db_path.exists():
        return None
    import sqlite3

    con = sqlite3.connect(str(db_path))
    try:
        row = con.execute(
            "SELECT name, command, args, cwd, config FROM mcp_servers WHERE name = ?", (name,)
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if row is None:
        return None
    import json

    try:
        command = json.loads(row[1]) if row[1] else []
        args = json.loads(row[2]) if row[2] else []
        cfg = json.loads(row[4]) if row[4] else {}
    except ValueError:
        return None
    return {"name": row[0], "command": command, "args": args, "cwd": row[3] or "", "config": cfg}


def _main(argv: list[str]) -> int:
    """Codex launches this module; exec the registered server with stdio untouched."""
    from .mcp_service import _resolve_env

    if len(argv) >= 2 and argv[0] == "--server":
        name = argv[1]
        row = _load_server(name)
        if row is None:
            sys.stderr.write(f"[quotaforge-mcp] 未找到服务器配置：{name}\n")
            return 2
        command = [*row["command"], *row["args"]]
        if not command:
            sys.stderr.write(f"[quotaforge-mcp] 服务器 {name} 未配置命令\n")
            return 2
        env = scrubbed_env(_resolve_env((row["config"] or {}).get("env") or {}))
        env.setdefault("PYTHONPATH", str(Path(__file__).resolve().parents[2]))
        if command[0] in ("python", "python3"):
            command[0] = sys.executable
        cwd = row["cwd"] or str(Path.home())
        exe = command[0]
        if Path(exe).exists() is False and shutil.which(exe) is None:
            sys.stderr.write(f"[quotaforge-mcp] 找不到可执行文件：{exe}\n")
            return 127
        try:
            os.chdir(cwd)
        except OSError:
            pass
        try:
            if os.name == "nt":
                # os.execv on Windows detaches handles badly; run as a passthrough child.
                import subprocess

                return subprocess.call(command, cwd=cwd, env=env)
            os.chdir(cwd)
            os.execvpe(exe, command, env)
        except Exception as exc:  # pragma: no cover - environment specific
            sys.stderr.write(f"[quotaforge-mcp] 启动失败：{exc}\n")
            return 1
        return 0
    if argv and argv[0] == "--server-literal":
        # inline probe: --server-literal [--cwd <dir>] -- <command...> (already resolved env inherited)
        rest = argv[1:]
        cwd = ""
        command: list[str] = []
        i = 0
        while i < len(rest):
            if rest[i] == "--cwd" and i + 1 < len(rest):
                cwd = rest[i + 1]
                i += 2
                continue
            if rest[i] == "--":
                command = rest[i + 1:]
                break
            i += 1
        if not command:
            sys.stderr.write("[quotaforge-mcp] 缺少启动命令\n")
            return 2
        if command[0] in ("python", "python3"):
            command[0] = sys.executable
        target = cwd if cwd and Path(cwd).is_dir() else None
        try:
            if os.name == "nt":
                import subprocess

                return subprocess.call(command, cwd=target)
            if target:
                os.chdir(target)
            os.execvp(command[0], command)
        except Exception as exc:  # pragma: no cover - environment specific
            sys.stderr.write(f"[quotaforge-mcp] 启动失败：{exc}\n")
            return 1
    sys.stderr.write("usage: python -m app.services.mcp_client --server <name> | --mode inline --cwd <dir> -- <command...>\n")
    return 2


if __name__ == "__main__":  # pragma: no cover - process entry
    raise SystemExit(_main(sys.argv[1:]))
