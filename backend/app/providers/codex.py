"""OpenAI Codex official CLI adapter (``codex exec --json``).

Reference: OpenAI Codex non-interactive mode documentation
(``codex exec [--json] [--sandbox workspace-write] [-C dir] [-m model]``,
``codex exec resume <SESSION_ID>``, ``codex login status``).

Subscription (ChatGPT login) and API key billing are kept distinct:
- ``auth_mode == "chatgpt_login"`` reuses the official CLI login in
  ``CODEX_HOME`` and records token usage only (no USD estimate);
- ``auth_mode == "api_key"`` injects the secret from the OS store as
  ``CODEX_API_KEY`` for this process only and records cost only if the user
  configured per-million-token prices.
Real-time credit balance is not exposed by the CLI → ``get_usage`` unavailable.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, AsyncIterator

from ..command_guard import scrubbed_env
from ..config import get_settings
from ..secrets_store import SecretStore
from .base import (
    CAP_AVAILABLE,
    CAP_UNAVAILABLE,
    Capability,
    CapabilityUnavailable,
    ConnectionResult,
    ProviderAdapter,
    ProviderEvent,
    TaskRequest,
)
from .cli_common import (
    cancel_registered,
    classify_cli_error,
    register_process,
    spawn_cli,
    stream_cli_lines,
)

ALLOWED_SANDBOX_MODES = {"read-only", "workspace-write"}
ALLOWED_REASONING = {"low", "medium", "high"}


class CodexAdapter(ProviderAdapter):
    kind = "codex"
    display_name = "OpenAI Codex"

    def __init__(self, provider: Any, account: Any = None) -> None:
        super().__init__(provider, account)
        self.secrets = SecretStore()

    async def get_capabilities(self) -> dict[str, str]:
        return {
            "discover_models": CAP_UNAVAILABLE,
            "check_connection": CAP_AVAILABLE,
            "start_task": CAP_AVAILABLE,
            "stream_events": CAP_AVAILABLE,
            "resume_task": CAP_AVAILABLE,
            "cancel_task": CAP_AVAILABLE,
            "get_usage": CAP_UNAVAILABLE,
            "get_capabilities": CAP_AVAILABLE,
            "repo_edit": CAP_AVAILABLE,
            "code_execution": CAP_AVAILABLE,
            "chat": CAP_AVAILABLE,
        }

    async def discover_models(self) -> list:
        raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value,
                                    "Codex CLI 没有官方模型列表命令；请在平台页手动添加模型标识")

    async def get_usage(self, since: Any = None) -> dict:
        raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                    "Codex CLI 不提供实时额度余额查询；用量取自事件流中的 token 统计")

    # -- helpers -----------------------------------------------------------
    def _binary(self) -> str:
        return str(self.config.get("cli_path") or "codex")

    def _env(self) -> dict[str, str]:
        env = scrubbed_env()
        home = self.account_config.get("codex_home")
        if home:
            env["CODEX_HOME"] = str(home)
        if self.account is not None and getattr(self.account, "auth_mode", "") == "api_key":
            key = self.secrets.get_secret(getattr(self.account, "credential_ref", None))
            if key:
                env["CODEX_API_KEY"] = key
        return env

    async def _run_simple(self, argv: list[str], timeout: float = 20.0) -> tuple[int | None, str]:
        try:
            proc = await spawn_cli(argv, cwd=str(Path.home()), env=self._env())
        except (FileNotFoundError, OSError) as exc:
            return None, str(exc)
        lines: list[str] = []

        async def _read() -> None:
            async for _channel, line in stream_cli_lines(proc):
                lines.append(line)

        try:
            await asyncio.wait_for(_read(), timeout=timeout)
        except asyncio.TimeoutError:
            return None, "timeout"
        return proc.returncode, "\n".join(lines)[:1500]

    async def check_connection(self) -> ConnectionResult:
        if shutil.which(self._binary()) is None:
            return ConnectionResult(False, "unavailable",
                                    "未找到 codex CLI。请安装官方 CLI（npm install -g @openai/codex）并完成登录")
        code, version_out = await self._run_simple([self._binary(), "--version"])
        if code is None:
            return ConnectionResult(False, "unavailable", f"无法启动 codex CLI: {version_out}")
        version = version_out.strip().splitlines()[-1] if version_out.strip() else "unknown"
        auth_mode = getattr(self.account, "auth_mode", "chatgpt_login") if self.account is not None else "chatgpt_login"
        if auth_mode == "api_key":
            key = self.secrets.get_secret(getattr(self.account, "credential_ref", None))
            if not key:
                return ConnectionResult(False, "auth_expired", "API Key 凭据缺失，请重新配置")
            return ConnectionResult(True, "available",
                                    f"Codex CLI 可用（{version}）；API Key 模式，按 API 计费，不占用订阅额度",
                                    {"auth_mode": "api_key", "version": version})
        code, out = await self._run_simple([self._binary(), "login", "status"])
        if code == 0:
            return ConnectionResult(True, "available",
                                    f"Codex CLI 可用（{version}）；ChatGPT 登录状态有效（订阅额度）",
                                    {"auth_mode": "chatgpt_login", "version": version, "login_status": out.strip()[:300]})
        if code is None and out == "timeout":
            return ConnectionResult(False, "unknown", f"Codex CLI 已安装（{version}），但登录状态检查超时")
        low = out.lower()
        if "not logged in" in low or "login" in low:
            return ConnectionResult(False, "auth_expired",
                                    f"Codex CLI 尚未登录或登录已过期：{out.strip()[:300]}")
        return ConnectionResult(False, "unknown",
                                f"Codex CLI 已安装（{version}），但无法确认登录状态：{out.strip()[:300]}")

    async def cancel_task(self, session_id: str) -> bool:
        return await cancel_registered(session_id)

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=True)

    def _build_argv(self, req: TaskRequest, resume: bool) -> list[str]:
        binary = self._binary()
        model = req.model_key or str(self.config.get("default_model") or "gpt-5-codex")
        sandbox = str(self.config.get("sandbox_mode") or "workspace-write")
        if sandbox not in ALLOWED_SANDBOX_MODES:
            sandbox = "workspace-write"
        effort = req.reasoning_level if req.reasoning_level in ALLOWED_REASONING else "medium"
        cwd = req.worktree_path or req.project_path
        prompt = req.full_prompt() if req.mode == "execute" else req.task_card()
        base = [binary, "exec"]
        if resume and req.session_id:
            base += ["resume", "--json", "--sandbox", sandbox, "-C", cwd, "-m", model,
                     "-c", f"model_reasoning_effort={effort}", req.session_id, prompt]
        else:
            base += ["--json", "--sandbox", sandbox, "-C", cwd, "-m", model,
                     "-c", f"model_reasoning_effort={effort}", prompt]
        return base

    async def _run(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        binary = self._binary()
        if shutil.which(binary) is None:
            yield ProviderEvent("error", "未找到 codex CLI，无法执行任务", data={"code": "unavailable"})
            return
        if req.mode == "execute" and not req.worktree_path:
            yield ProviderEvent("error", "缺少隔离工作目录（worktree）", data={"code": "config_error"})
            return
        if self.account is not None and getattr(self.account, "auth_mode", "") == "api_key":
            if not self.secrets.get_secret(getattr(self.account, "credential_ref", None)):
                yield ProviderEvent("error", "API Key 凭据缺失", data={"code": "auth_expired"})
                return
        cwd = req.worktree_path or req.project_path or str(Path.home())
        argv = self._build_argv(req, resume)
        timeout = float(self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        provisional_sid = req.session_id or f"codex-{req.run_id}"
        yield ProviderEvent("session", message="Codex CLI 会话启动", data={"session_id": provisional_sid})
        try:
            proc = await spawn_cli(argv, cwd=cwd, env=self._env())
        except (FileNotFoundError, OSError) as exc:
            yield ProviderEvent("error", f"无法启动 codex CLI: {exc}", data={"code": "unavailable"})
            return
        register_process(provisional_sid, proc)
        session_id = provisional_sid
        last_message = ""
        usage_seen = False
        error_seen = False
        stderr_tail: list[str] = []
        try:
            async with asyncio.timeout(timeout):
                async for channel, line in stream_cli_lines(proc):
                    if not line.strip():
                        continue
                    if channel == "stderr":
                        stderr_tail.append(line)
                        if len(stderr_tail) > 40:
                            stderr_tail.pop(0)
                        yield ProviderEvent("log", line[:2000], data={"channel": "stderr"})
                        continue
                    try:
                        evt = json.loads(line)
                    except ValueError:
                        yield ProviderEvent("log", line[:2000], data={"channel": "stdout"})
                        continue
                    etype = str(evt.get("type") or "")
                    if etype == "thread.started":
                        session_id = str(evt.get("thread_id") or session_id)
                        register_process(session_id, proc)
                        yield ProviderEvent("session", message="Codex 会话已建立", data={"session_id": session_id})
                    elif etype == "turn.started":
                        yield ProviderEvent("thinking", "Codex 开始处理任务")
                    elif etype in ("item.started", "item.updated", "item.completed"):
                        item = evt.get("item") or {}
                        itype = str(item.get("type") or item.get("item_type") or "")
                        if itype == "agent_message":
                            text = item.get("text") or ""
                            if etype == "item.completed" and text:
                                last_message = text
                                yield ProviderEvent("message", text[:4000], data={"text": text})
                        elif itype == "reasoning":
                            yield ProviderEvent("thinking", str(item.get("text") or "")[:1000])
                        elif itype == "command_execution":
                            yield ProviderEvent(
                                "tool",
                                f"命令：{str(item.get('command') or '')[:500]}",
                                data={"tool": "command_execution", "command": item.get("command"),
                                      "exit_code": item.get("exit_code"), "status": item.get("status")},
                            )
                        elif itype == "file_change":
                            changes = item.get("changes") or item.get("paths") or []
                            yield ProviderEvent("file_changed", "文件变更", data={"changes": changes,
                                                                              "status": item.get("status")})
                        elif itype == "mcp_tool_call":
                            yield ProviderEvent("tool", f"MCP 工具：{item.get('tool') or item.get('name')}",
                                                data={"tool": "mcp_tool_call", "name": item.get("tool") or item.get("name")})
                        elif itype == "web_search":
                            yield ProviderEvent("tool", "网页搜索", data={"tool": "web_search"})
                        else:
                            yield ProviderEvent("log", f"Codex 事件：{itype or etype}", data={"raw_type": etype})
                    elif etype == "turn.completed":
                        raw = evt.get("usage") or {}
                        t_in = int(raw.get("input_tokens") or 0)
                        t_out = int(raw.get("output_tokens") or 0)
                        cached = int(raw.get("cached_input_tokens") or 0)
                        price = self.config.get("pricing") or {}
                        is_api = getattr(self.account, "auth_mode", "") == "api_key"
                        cost = None
                        if is_api and (price.get("input_per_mtok") or price.get("output_per_mtok")):
                            eff_in = max(t_in - cached, 0)
                            cost = round(
                                eff_in / 1_000_000 * float(price.get("input_per_mtok") or 0)
                                + cached / 1_000_000 * float(price.get("cached_input_per_mtok") or price.get("input_per_mtok") or 0)
                                + t_out / 1_000_000 * float(price.get("output_per_mtok") or 0),
                                6,
                            )
                        usage_seen = True
                        yield ProviderEvent(
                            "usage",
                            "Codex 返回 token 用量",
                            data={
                                "tokens_in": t_in,
                                "tokens_out": t_out,
                                "cached_input_tokens": cached,
                                "credits": 0.0,
                                "cost_usd": cost,
                                "unit": "usd" if cost is not None else "tokens",
                                "source": "provider_reported",
                                "is_estimated": False,
                                "note": "订阅额度以 ChatGPT 后台为准，这里只记录 token 用量" if not is_api
                                else "按 Provider 配置的 API 单价估算费用",
                            },
                        )
                    elif etype in ("turn.failed", "error"):
                        err = evt.get("error") or evt.get("message") or evt
                        msg = err.get("message") if isinstance(err, dict) else str(err)
                        code = classify_cli_error(str(msg) + " " + " ".join(stderr_tail[-5:]))
                        if code == "cli_error":
                            code = "provider_error"
                        error_seen = True
                        yield ProviderEvent("error", f"Codex 执行失败: {msg}", data={"code": code, "retryable": True})
                    else:
                        yield ProviderEvent("log", f"Codex 事件：{etype}", data={"raw_type": etype})
            if proc.returncode not in (0, None) and not error_seen:
                tail = "\n".join(stderr_tail[-10:])
                code = classify_cli_error(tail)
                yield ProviderEvent(
                    "error",
                    f"codex CLI 退出码 {proc.returncode}: {tail[-800:]}",
                    data={"code": code, "retryable": True},
                )
                error_seen = True
        except asyncio.TimeoutError:
            yield ProviderEvent("error", f"codex CLI 执行超时（{int(timeout)}s）", data={"code": "timeout", "retryable": True})
            error_seen = True
        finally:
            from .cli_common import kill_process_tree, unregister_process

            if proc.returncode is None:
                await kill_process_tree(proc)
            unregister_process(provisional_sid, proc)
            unregister_process(session_id, proc)

        if not error_seen:
            if not usage_seen:
                yield ProviderEvent("log", "Codex 未在事件流中返回用量（部分版本或失败场景下不提供）")
            yield ProviderEvent(
                "result",
                last_message[:500] if last_message else "Codex 执行结束",
                data={"text": last_message, "session_id": session_id},
            )
