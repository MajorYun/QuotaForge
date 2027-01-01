"""Safe execution of task verification commands.

Rules:
- commands are split into argv (never ``shell=True``);
- only allow-listed binaries may run;
- shell metacharacters and dangerous programs are rejected;
- environment is scrubbed of secrets before spawning;
- timeouts kill the whole process tree.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

ALLOWED_BINARIES = {
    "python",
    "python3",
    "node",
    "npm",
    "npx",
    "pnpm",
    "yarn",
    "pytest",
    "vitest",
    "tsc",
    "eslint",
    "ruff",
    "git",
    "make",
    "cargo",
    "go",
    "dotnet",
    "py_compile",
}

FORBIDDEN_TOKENS = {
    "rm",
    "rmdir",
    "del",
    "erase",
    "format",
    "mkfs",
    "sudo",
    "su",
    "chmod",
    "chown",
    "shutdown",
    "reboot",
    "powershell",
    "pwsh",
    "cmd",
    "bash",
    "sh",
    "zsh",
    "curl",
    "wget",
    "invoke-webrequest",
    "invoke-expression",
    "iex",
    "ssh",
    "scp",
    "nc",
    "netcat",
    "reg",
    "regedit",
    "taskkill",
    "kill",
    "pkill",
    "pip",
    "conda",
    "apt",
    "apt-get",
    "brew",
    "choco",
    "winget",
}

_SHELL_META = re.compile(r"[;&|`$><\n\r]|\$\(")
_FORBIDDEN_FLAG = re.compile(r"(^|\s)--?(exec|eval|command|shell)\b", re.IGNORECASE)


class CommandRejected(ValueError):
    def __init__(self, reason: str, code: str = "command_rejected") -> None:
        super().__init__(reason)
        self.code = code


@dataclass
class CommandResult:
    command: str
    exit_code: int | None
    passed: bool
    output: str
    duration_ms: int
    timed_out: bool = False
    argv: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "passed": self.passed,
            "output": self.output,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
        }


def parse_command(command: str, allowed: set[str] | None = None, extra_forbidden: list[str] | None = None) -> list[str]:
    """Validate and split a command string into an argv array."""
    if not isinstance(command, str) or not command.strip():
        raise CommandRejected("命令为空")
    if len(command) > 600:
        raise CommandRejected("命令过长")
    if _SHELL_META.search(command):
        raise CommandRejected("命令包含被禁止的 shell 元字符（; & | ` $ > < 换行等）")
    if "\x00" in command:
        raise CommandRejected("命令包含非法字符")
    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        raise CommandRejected(f"命令解析失败: {exc}") from exc
    if not argv:
        raise CommandRejected("命令为空")
    if "/" in argv[0] or "\\" in argv[0] or ":" in argv[0]:
        raise CommandRejected("命令必须使用白名单中的程序名")
    binary = argv[0].lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if binary.endswith(suffix):
            binary = binary[: -len(suffix)]
    if binary in FORBIDDEN_TOKENS:
        raise CommandRejected(f"禁止执行命令: {binary}", code="command_forbidden")
    allow = {b.lower() for b in (allowed or ALLOWED_BINARIES)}
    if binary not in allow:
        raise CommandRejected(f"命令不在允许列表中: {binary}", code="command_not_allowed")
    if _FORBIDDEN_FLAG.search(command):
        raise CommandRejected("命令包含被禁止的参数")
    if binary == "git":
        sub = argv[1].lower() if len(argv) > 1 else ""
        if sub not in {"status", "diff", "log", "show", "rev-parse", "ls-files", "--version"}:
            raise CommandRejected(f"验证命令中的 git 仅允许只读子命令，禁止: {sub or '(空)'}", code="command_forbidden")
    extras = [e.lower() for e in (extra_forbidden or []) if e]
    for token in argv[1:]:
        base = os.path.basename(token).lower()
        if base in FORBIDDEN_TOKENS or base in {"rm", "del", "format"}:
            raise CommandRejected(f"参数包含被禁止的程序: {token}")
        for ex in extras:
            if ex and ex in token.lower():
                raise CommandRejected(f"命令包含被禁止的内容: {ex}")
    for token in argv[1:]:
        if any(part == ".." for part in re.split(r"[\\/]", token)):
            raise CommandRejected("命令参数不允许包含 '..' 路径")
    return argv


def scrubbed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment with secrets removed."""
    keep_exact = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "LANG",
        "LC_ALL",
        "TERM",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMDATA",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
    }
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        if k.upper() in keep_exact:
            env[k] = v
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    if extra:
        for k, v in extra.items():
            env[k] = v
    return env


def resolve_binary(argv: list[str]) -> list[str]:
    """Resolve the first argv element to an executable path (handles npm.cmd on Windows)."""
    exe = shutil.which(argv[0])
    if exe:
        return [exe] + argv[1:]
    return argv


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except Exception:
        pass


async def run_verify_command(
    command: str,
    cwd: str,
    timeout: int = 120,
    allowed: set[str] | None = None,
    extra_forbidden: list[str] | None = None,
    output_limit: int = 12000,
    discard_output: bool = False,
) -> CommandResult:
    start = time.monotonic()
    try:
        argv = parse_command(command, allowed=allowed, extra_forbidden=extra_forbidden)
    except CommandRejected as exc:
        return CommandResult(
            command=command,
            exit_code=None,
            passed=False,
            output=f"[rejected:{exc.code}] {exc}",
            duration_ms=int((time.monotonic() - start) * 1000),
        )
    resolved = resolve_binary(argv)
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = await asyncio.create_subprocess_exec(
            *resolved,
            cwd=cwd,
            stdout=asyncio.subprocess.DEVNULL if discard_output else asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
            env=scrubbed_env(),
            **kwargs,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        return CommandResult(
            command=command,
            exit_code=None,
            passed=False,
            output=f"[spawn_error] 无法启动命令: {exc}",
            duration_ms=int((time.monotonic() - start) * 1000),
        )
    timed_out = False
    try:
        out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.CancelledError:
        await _kill_tree(proc)
        raise
    except asyncio.TimeoutError:
        timed_out = True
        await _kill_tree(proc)
        out_bytes = b""
    output = (out_bytes or b"").decode("utf-8", errors="replace")
    if len(output) > output_limit:
        output = output[:output_limit] + "\n... [output truncated]"
    if timed_out:
        output = (output + f"\n[timeout] 命令超过 {timeout}s 被终止").strip()
    exit_code = proc.returncode
    return CommandResult(
        command=command,
        exit_code=exit_code,
        passed=(exit_code == 0 and not timed_out),
        output=output,
        duration_ms=int((time.monotonic() - start) * 1000),
        timed_out=timed_out,
        argv=argv,
    )
