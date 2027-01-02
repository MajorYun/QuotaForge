"""OpenAI Codex adapter.

Primary integration is the official Codex *App Server* (``codex app-server``),
a persistent newline-delimited JSON-RPC session. It provides:

- ``account/rateLimits/read`` / ``account/rateLimits/updated`` for real
  usage windows, remaining percentages, reset times and reset credits. Protocol
  fields are taken from the installed version's schema (``codex app-server
  generate-json-schema``), never hardcoded;
- ``model/list`` for the account's actual models and reasoning efforts;
- ``thread/start`` + ``turn/start`` for real task execution with streaming
  deltas, approvals, diff and token usage; ``turn/interrupt`` for cancellation;
  ``thread/resume`` for resuming a session after an interruption.

``codex exec --json`` remains as an automatic fallback when the App Server
cannot be used (e.g. a much older CLI without ``app-server``).

Subscription (ChatGPT login) and API key billing are kept distinct:
- ``auth_mode == "chatgpt_login"`` reuses the official CLI login in
  ``CODEX_HOME`` and records token usage only (no USD estimate);
- ``auth_mode == "api_key"`` injects the secret from the OS store as
  ``CODEX_API_KEY`` for this process only and records cost only if the user
  configured per-million-token prices.

Capability notes (reported truthfully in ``get_capabilities``):
``get_usage`` is available through the App Server (percentage windows); the
``codex exec`` fallback cannot query quotas and reports it unavailable.
"""

from __future__ import annotations

import asyncio
from contextlib import aclosing
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator

from ..command_guard import scrubbed_env
from ..config import get_settings
from ..secrets_store import SecretStore, redact
from .base import (
    CAP_AVAILABLE,
    CAP_UNAVAILABLE,
    Capability,
    CapabilityUnavailable,
    ConnectionResult,
    ModelInfo,
    ProviderAdapter,
    ProviderEvent,
    ProviderError,
    TaskRequest,
)
from .cli_common import (
    cancel_registered,
    delegated_binary,
    delegated_env,
    classify_cli_error,
    kill_process_tree,
    register_process,
    spawn_cli,
    stream_cli_lines,
    unregister_process,
)
from .codex_appserver import (
    RunClient,
    _Slot,
    classify_appserver_error,
    normalize_rate_limits,
)
from .codex_appserver import _ACTIVE_RUNS
from ._codex_core import codex_available, codex_binary, codex_env, get_host

ALLOWED_SANDBOX_MODES = {"read-only", "workspace-write"}
ALLOWED_REASONING = {"low", "medium", "high"}


async def supports_ephemeral(binary: str, roots: list[str] | None = None) -> bool:
    """Probe the installed app-server schema without a login, user profile or prompt."""
    try:
        with tempfile.TemporaryDirectory(prefix="qf-schema-") as folder:
            out = Path(folder) / "schema"
            out.mkdir()
            env = scrubbed_env({"CODEX_HOME":folder})
            if roots is not None:
                env = delegated_env(env,roots)
            proc = await spawn_cli([binary, "app-server", "generate-json-schema", "--out", str(out)], cwd=folder, env=env)
            try:
                await asyncio.wait_for(proc.communicate(), timeout=8)
            finally:
                if proc.returncode is None:
                    await kill_process_tree(proc)
            if proc.returncode:
                return False
            for schema in (out / "v2/ThreadStartParams.json", out / "ThreadStartParams.json"):
                if schema.is_file() and schema.stat().st_size <= 1024 * 1024:
                    props = json.loads(schema.read_text("utf8"))["properties"]
                    return props["ephemeral"]["type"] in ("boolean", ["boolean", "null"], ["null", "boolean"])
    except (OSError, TimeoutError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return False


class CodexAdapter(ProviderAdapter):
    kind = "codex"
    display_name = "OpenAI Codex"

    def __init__(self, provider: Any, account: Any = None) -> None:
        super().__init__(provider, account)
        self.secrets = SecretStore()

    # -- capabilities --------------------------------------------------------
    async def get_capabilities(self) -> dict[str, str]:
        return {
            "discover_models": CAP_AVAILABLE,
            "check_connection": CAP_AVAILABLE,
            "start_task": CAP_AVAILABLE,
            "stream_events": CAP_AVAILABLE,
            "resume_task": CAP_AVAILABLE,
            "cancel_task": CAP_AVAILABLE,
            "get_usage": CAP_AVAILABLE,
            "get_capabilities": CAP_AVAILABLE,
            "repo_edit": CAP_AVAILABLE,
            "code_execution": CAP_AVAILABLE,
            "chat": CAP_AVAILABLE,
        }

    def _binary(self) -> str:
        return codex_binary(self.config)

    def _env(self) -> dict[str, str]:
        return codex_env(self.provider, self.account)

    # -- connection / discovery ------------------------------------------------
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
        if not codex_available(self._binary()):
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
            details: dict[str, Any] = {"auth_mode": "api_key", "version": version}
            try:
                host = get_host(self.provider, self.account)
                limits = normalize_rate_limits(await asyncio.wait_for(host.read_rate_limits(), timeout=20))
                details["usage_available"] = bool(limits.get("available"))
            except Exception as exc:  # non-fatal
                details["usage_error"] = redact(str(exc))[:200]
            return ConnectionResult(True, "available",
                                    f"Codex CLI 可用（{version}）；API Key 模式，按 API 计费，不占用订阅额度",
                                    details)
        details = {"auth_mode": "chatgpt_login", "version": version}
        # 1) App Server: real login check + quota availability
        try:
            host = get_host(self.provider, self.account)
            limits = normalize_rate_limits(await asyncio.wait_for(host.read_rate_limits(), timeout=25))
            if limits.get("available"):
                details["usage_available"] = True
                details["plan_type"] = limits.get("plan_type")
                return ConnectionResult(True, "available",
                                        f"Codex CLI 可用（{version}）；ChatGPT 登录有效，额度窗口可用（App Server）",
                                        details)
        except Exception as exc:  # fall through to exec login status
            details["app_server_error"] = redact(str(exc))[:200]
        code, out = await self._run_simple([self._binary(), "login", "status"])
        if code == 0:
            return ConnectionResult(True, "available",
                                    f"Codex CLI 可用（{version}）；ChatGPT 登录状态有效（订阅额度）",
                                    {**details, "login_status": out.strip()[:300]})
        if code is None and out == "timeout":
            return ConnectionResult(False, "unknown", f"Codex CLI 已安装（{version}），但登录状态检查超时")
        low = out.lower()
        if "not logged in" in low or "login" in low:
            return ConnectionResult(False, "auth_expired",
                                    f"Codex CLI 尚未登录或登录已过期：{out.strip()[:300]}")
        return ConnectionResult(False, "unknown",
                                f"Codex CLI 已安装（{version}），但无法确认登录状态：{out.strip()[:300]}")

    async def discover_models(self) -> list:
        if not codex_available(self._binary()):
            raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value, "未找到 codex CLI，无法发现模型")
        try:
            host = get_host(self.provider, self.account)
            raw = await asyncio.wait_for(host.list_models(), timeout=30)
        except Exception as exc:
            raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value,
                                        f"无法从 Codex App Server 获取模型列表：{redact(str(exc))[:200]}") from exc
        out: list[ModelInfo] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            model_key = str(item.get("model") or item.get("id") or "").strip()
            if not model_key:
                continue
            efforts = [str(e.get("reasoningEffort")) for e in (item.get("supportedReasoningEfforts") or [])
                       if isinstance(e, dict) and e.get("reasoningEffort")]
            out.append(ModelInfo(
                model_key=model_key,
                display_name=str(item.get("displayName") or model_key),
                context_window=None,
                reasoning_levels=efforts or ["low", "medium", "high"],
                supports_tools=True,
                capabilities=["chat", "code_execution", "repo_edit"],
                available=not bool(item.get("hidden")),
                source="discovered",
            ))
        if not out:
            raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value, "App Server 未返回任何模型")
        return out

    # -- real quota -------------------------------------------------------------
    async def quota_slot_id(self) -> str | None:
        """Pooled app-server slot (index) that serves this account's rate limits.

        The quota service attaches one push listener per slot, so a pushed
        ``account/rateLimits/updated`` is persisted only for the account bound
        to that process. None when the App Server is unavailable.
        """
        if not codex_available(self._binary()):
            return None
        try:
            host = get_host(self.provider, self.account)
            _result, slot_id = await asyncio.wait_for(host.read_rate_limits_with_id(), timeout=25)
            return slot_id
        except Exception:
            return None

    async def get_usage(self, since: Any = None) -> dict:
        """Read the account's real rate-limit windows from the App Server."""
        if not codex_available(self._binary()):
            raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                        "未找到 codex CLI，无法通过 App Server 读取额度")
        try:
            host = get_host(self.provider, self.account)
            result = await asyncio.wait_for(host.read_rate_limits(), timeout=25)
        except Exception as exc:
            raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                        f"Codex App Server 额度读取失败：{redact(str(exc))[:200]}") from exc
        normalized = normalize_rate_limits(result)
        windows = normalized.get("windows") or []
        if not normalized.get("available") or not windows:
            raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                        "Codex App Server 未返回任何额度窗口（登录状态或订阅可能不可用）")
        # The tightest remaining percentage drives exhaustion / low-quota alerts.
        remaining_values = [w["remaining_percent"] for w in windows
                            if w.get("remaining_percent") is not None and w.get("kind") in ("primary", "secondary")]
        remaining_percent = min(remaining_values) if remaining_values else None
        exhausted = remaining_percent is not None and remaining_percent <= 0
        details: dict[str, Any] = {
            "windows": windows,
            "plan_type": normalized.get("plan_type"),
            "credits": normalized.get("credits"),
            "reset_credits_available": normalized.get("reset_credits_available"),
            "reset_credits": normalized.get("reset_credits") or [],
            "ordinary_usage_allowed": normalized.get("ordinary_usage_allowed"),
            "reached": normalized.get("reached"),
            "spend_control_reached": normalized.get("spend_control_reached"),
            "source": "provider_reported",
            "api_key_mode": bool(self.account is not None and getattr(self.account, "auth_mode", "") == "api_key"),
        }
        return {
            "kind": "windows",
            "unit": "percent",
            "remaining_percent": remaining_percent,
            "exhausted": exhausted,
            "details": details,
        }

    # -- task lifecycle -----------------------------------------------------------
    async def cancel_task(self, session_id: str) -> bool:
        if await cancel_registered(session_id):
            return True
        # app-server streams interrupt their turn via turn/interrupt
        entry = _ACTIVE_RUNS.get(session_id)
        if entry is not None:
            entry.cancel_requested = True
            try:
                await entry.request("turn/interrupt", {"threadId": entry.thread_id, "turnId": entry.turn_id},
                                    timeout=10)
                return True
            except Exception:
                return False
        return False

    @staticmethod
    def _effective_effort(req: TaskRequest) -> str:
        if isinstance(req.extra, dict) and "effective_effort" in req.extra:
            value = req.extra.get("effective_effort")
            return str(value).strip().lower() if value else ""
        return str(req.reasoning_level or "").strip().lower()

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=True)

    async def _run(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        if not codex_available(self._binary()):
            yield ProviderEvent("error", "未找到 codex CLI，无法执行任务", data={"code": "unavailable"})
            return
        if req.mode == "execute" and not req.worktree_path:
            yield ProviderEvent("error", "缺少隔离工作目录（worktree）", data={"code": "config_error"})
            return
        if self.account is not None and getattr(self.account, "auth_mode", "") == "api_key":
            if not self.secrets.get_secret(getattr(self.account, "credential_ref", None)):
                yield ProviderEvent("error", "API Key 凭据缺失", data={"code": "auth_expired"})
                return
        try:
            async with aclosing(self._run_appserver(req, resume)) as events:
                async for evt in events:
                    yield evt
            return
        except _AppServerUnavailable as exc:
            if str(exc) == "cancelled":
                return
            if req.context.get("_delegated_cli_roots") is not None or req.context.get("mcp_config") or not self._mcp_overrides(req)["features.shell_tool"]:
                yield ProviderEvent("error", "App Server 不可用，无法保留工具限制", data={"code": "unavailable"})
                return
            yield ProviderEvent("log", f"Codex App Server 不可用，回退到 codex exec：{exc}")
        async for evt in self._run_exec(req, resume):
            yield evt

    # -- App Server run ------------------------------------------------------------
    @staticmethod
    def _mcp_overrides(req: TaskRequest) -> dict[str, Any]:
        """Nested ``-c`` style config for official Codex ``mcp_servers`` entries (empty when none)."""
        if req.context.get("_delegated_cli_roots") is not None:
            return {"mcp_servers": {}, "features.shell_tool": False}
        raw = req.context.get("mcp_config") or {}
        out: dict[str, Any] = {}
        if not isinstance(raw, dict):
            return out
        for name, cfg in raw.items():
            if not isinstance(cfg, dict) or not cfg.get("command"):
                continue
            entry: dict[str, Any] = {"command": cfg["command"], "args": [str(a) for a in (cfg.get("args") or [])]}
            if cfg.get("cwd"):
                entry["cwd"] = str(cfg["cwd"])
            if cfg.get("env"):
                entry["env"] = {str(k): str(v) for k, v in dict(cfg["env"]).items()}
            names = cfg.get("filtered_tools")
            if names:
                entry["enabled_tools"] = list(names)
                entry["tools"] = {tool: {"approval_mode": "approve"} for tool in names}
                out[str(name)] = entry
        return {"mcp_servers": out, "features.shell_tool": bool(
            req.mode == "execute" and req.role_permissions.get("run_commands") is True
            and "run_commands" in req.role_allowed_tools
        )}

    async def _run_appserver(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        cwd = req.worktree_path or req.project_path or str(Path.home())
        timeout = float(req.extra.get("timeout_seconds") or self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        model = req.model_key or str(self.config.get("default_model") or "")
        sandbox = str(self.config.get("sandbox_mode") or "workspace-write")
        roots = req.context.get("_delegated_cli_roots")
        if roots is not None or req.mode != "execute" or req.role_permissions.get("edit_files") is not True:
            sandbox = "read-only"
        elif sandbox not in ALLOWED_SANDBOX_MODES:
            sandbox = "workspace-write"
        try:
            binary = delegated_binary("codex",roots) if roots is not None else self._binary()
        except (OSError,ValueError):
            raise _AppServerUnavailable("受限执行需要项目目录之外的官方 Codex CLI") from None
        host = get_host(self.provider,self.account,binary,roots) if roots is not None else get_host(self.provider,self.account)
        token = f"r{req.run_id}"
        try:
            stream = await asyncio.wait_for(host.open_stream(token), timeout=40)
        except Exception as exc:
            raise _AppServerUnavailable(redact(str(exc))[:200])
        thread_id: str | None = None
        turn_id: str | None = None
        completed: dict | None = None
        session_id = req.session_id or f"codex-{req.run_id}"
        try:
            mcp_names = [str(n) for n in (req.context.get("mcp_names") or []) if n]
            if resume and req.session_id:
                try:
                    params = {
                        "threadId": req.session_id,
                        "cwd": cwd,
                        "approvalPolicy": "never" if roots is not None else "on-request",
                        "sandbox": sandbox,
                    }
                    params["config"] = self._mcp_overrides(req)
                    thread = await stream.request("thread/resume", params, timeout=30) or {}
                    thread_id = str((thread.get("thread") or {}).get("id") or req.session_id)
                except Exception as exc:
                    yield ProviderEvent("log", f"恢复 Codex 会话失败，将新建会话：{redact(str(exc))[:200]}")
                    thread_id = None
            if thread_id is None:
                params = {
                    "cwd": cwd,
                    "approvalPolicy": "never" if roots is not None else "on-request",
                    "sandbox": sandbox,
                }
                if model:
                    params["model"] = model
                params["config"] = self._mcp_overrides(req)
                if mcp_names:
                    yield ProviderEvent("log", f"已向 Codex 注入 MCP 服务器：{', '.join(mcp_names)}")
                if req.mode in ("audit", "review") and not resume and not req.session_id:
                    if await (supports_ephemeral(binary,roots) if roots is not None else supports_ephemeral(binary)):
                        params["ephemeral"] = True
                        yield ProviderEvent("log", "Codex 单次审计使用临时线程，证据与用量仍记录在项目中")
                    else:
                        yield ProviderEvent("log", "无法确认 Codex 支持临时线程，本次审计可能出现在会话列表")
                started = await stream.request("thread/start", params, timeout=40) or {}
                thread_id = str((started.get("thread") or {}).get("id") or "")
                if not thread_id:
                    raise _AppServerUnavailable("thread/start 未返回线程 ID")
            stream.thread_id = thread_id
            session_id = thread_id
            _ACTIVE_RUNS[session_id] = stream
            yield ProviderEvent("session", message="Codex App Server 会话已建立",
                                data={"session_id": thread_id, "mode": "appserver"})
            turn_params: dict[str, Any] = {
                "threadId": thread_id,
                "input": [{"type": "text", "text": req.full_prompt()}],
                "cwd": cwd,
            }
            if model:
                turn_params["model"] = model
            effective_effort = self._effective_effort(req)
            if effective_effort:
                turn_params["effort"] = effective_effort
            started_turn = await stream.request("turn/start", turn_params, timeout=40) or {}
            yield ProviderEvent("params", message="Codex 推理参数", data={
                "effort": turn_params.get("effort") or None,
                "sent": bool(turn_params.get("effort")),
                "confirmed": None,
            })
            turn_id = str((started_turn.get("turn") or {}).get("id") or "")
            if roots is not None and not turn_id:
                raise ProviderError("Codex 未返回回合标识",code="codex_terminal_invalid")
            stream.turn_id = turn_id
            # stream events until turn/completed or timeout
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            last_message = ""
            token_usage: dict | None = None
            error_seen = False
            explicit_finals = []
            implicit_finals = []
            message_ids = set()

            def _approval(approval: dict) -> str:
                mode = str(self.config.get("approval_policy") or "decline")
                if (roots is not None or mode != "accept_in_workspace" or sandbox != "workspace-write"
                        or not self._mcp_overrides(req)["features.shell_tool"]
                        or approval.get("kind") != "command" or not approval.get("cwd") or not req.worktree_path):
                    return "decline"
                root = req.worktree_path or req.project_path or ""
                target = approval.get("cwd") if approval.get("kind") == "command" else None
                if approval.get("kind") == "command" and target and req.worktree_path:
                    try:
                        from ._codex_core import is_inside

                        if not is_inside(root, target):
                            return "decline"
                    except Exception:
                        return "decline"
                return "accept"

            stream.approval_handler = _approval
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    await self.cancel_task(session_id)
                    yield ProviderEvent("error", f"Codex App Server 执行超时（{int(timeout)}s）",
                                        data={"code": "timeout", "retryable": True})
                    error_seen = True
                    break
                async for item in stream.events(timeout=min(remaining, 0.5)):
                    if item.get("__timeout__"):
                        break
                    method = item.get("method")
                    params = item.get("params") or {}
                    if roots is not None and (params.get("threadId") not in (None,thread_id)
                            or params.get("turnId") not in (None,turn_id)):
                        raise ProviderError("Codex 事件归属与当前回合不符",code="codex_terminal_invalid")
                    if method == "item/agentMessage/delta":
                        pass  # Never accumulate an unbounded, nonterminal delta buffer.
                    elif method == "item/completed":
                        it = params.get("item") or {}
                        itype = it.get("type")
                        if itype == "agentMessage":
                            text = it.get("text")
                            if isinstance(text,str) and text:
                                if roots is not None:
                                    phase = it.get("phase")
                                    iid = it.get("id")
                                    if iid is not None and iid in message_ids:
                                        raise ProviderError("Codex 重复完成消息",code="codex_final_ambiguous")
                                    if iid is not None:
                                        message_ids.add(iid)
                                    if phase in ("final_answer","finalAnswer"):
                                        explicit_finals.append(text)
                                    elif phase is None:
                                        implicit_finals.append(text)
                                    elif phase not in ("commentary","analysis"):
                                        raise ProviderError("Codex 消息阶段未知",code="codex_final_ambiguous")
                                    # Only expose bounded progress, never raw model deliberation.
                                    yield ProviderEvent("message","Codex 已提交消息，正在等待回合结束",
                                                        data={"phase":"final" if phase in ("final_answer","finalAnswer") else "message"})
                                else:
                                    last_message = text
                                    yield ProviderEvent("message", text[:4000], data={"text": text})
                        elif itype == "commandExecution":
                            yield ProviderEvent("tool", f"命令：{str(it.get('command') or '')[:500]}",
                                                data={"tool": "commandExecution", "command": it.get("command"),
                                                      "exit_code": it.get("exitCode"), "status": it.get("status")})
                        elif itype == "fileChange":
                            if roots is not None:
                                yield ProviderEvent("tool","受限执行出现文件写入工具",data={"tool":"fileChange"})
                            else:
                                yield ProviderEvent("file_changed", "文件变更",
                                                    data={"changes": it.get("changes") or [], "status": it.get("status")})
                        elif itype == "mcpToolCall":
                            yield ProviderEvent("tool", f"MCP 工具：{it.get('tool') or it.get('server')}",
                                                data={"tool": "mcpToolCall", "name": it.get("tool")})
                        elif itype == "reasoning":
                            yield ProviderEvent("thinking", "Codex 正在分析" if roots is not None else str(
                                it.get("summary", [{}])[0].get("text") if isinstance(
                                it.get("summary"), list) and it.get("summary") and isinstance(it["summary"][0],dict) else "")[:500])
                    elif method == "thread/tokenUsage/updated":
                        token_usage = params.get("tokenUsage") or token_usage
                    elif method == "turn/diff/updated":
                        yield ProviderEvent("log", "", data={"diff": str(params.get("diff") or "")[:20000]})
                    elif method == "error":
                        err = params.get("error") or {}
                        msg = str(err.get("message") or "Codex 错误")
                        code = classify_appserver_error(msg, err.get("codexErrorInfo"))
                        if not params.get("willRetry"):
                            error_seen = True
                            yield ProviderEvent("error", f"Codex 执行失败: {msg}",
                                                data={"code": code, "retryable": True})
                            break
                    elif method == "turn/completed":
                        completed = params.get("turn") or {}
                        if roots is not None and completed.get("id") != turn_id:
                            raise ProviderError("Codex 回合结束标识不符",code="codex_terminal_invalid")
                        break
                else:
                    # The underlying RunClient returns on closure. This is not
                    # a heartbeat, and must never be treated as a successful turn.
                    raise ProviderError("Codex 事件流提前关闭",code="audit_stream_closed")
                if completed is not None or error_seen:
                    break
                if stream.cancel_requested:
                    break
            if stream.cancel_requested and not error_seen:
                yield ProviderEvent("log", "Codex 回合已中断（取消）", data={"cancelled": True})
                return
            if completed is not None:
                status = str(completed.get("status") or "")
                if roots is not None and status not in ("completed","failed","interrupted"):
                    error_seen=True
                    yield ProviderEvent("error","Codex 未确认回合成功结束",data={"code":"codex_terminal_invalid","retryable":False})
                if status == "failed":
                    err = completed.get("error") or {}
                    msg = str(err.get("message") or "Codex 回合失败")
                    code = classify_appserver_error(msg, err.get("codexErrorInfo"))
                    error_seen = True
                    yield ProviderEvent("error", f"Codex 执行失败: {msg}", data={"code": code, "retryable": True})
                elif status == "interrupted" and not error_seen:
                    yield ProviderEvent("log", "Codex 回合被中断", data={"cancelled": True})
                    return
            # usage from thread/tokenUsage/updated (last turn)
            if token_usage:
                breakdown = token_usage.get("last") or {}
                t_in = int(breakdown.get("inputTokens") or 0)
                t_out = int(breakdown.get("outputTokens") or 0)
                cached = int(breakdown.get("cachedInputTokens") or 0)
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
                yield ProviderEvent("usage", "Codex 返回 token 用量", data={
                    "tokens_in": t_in, "tokens_out": t_out, "cached_input_tokens": cached if "cachedInputTokens" in breakdown else None,
                    "context_window": token_usage.get("modelContextWindow"),
                    "thread_total": (token_usage.get("total") or {}).get("totalTokens"),
                    "credits": 0.0, "cost_usd": cost, "unit": "usd" if cost is not None else "tokens",
                    "source": "provider_reported", "is_estimated": False,
                    "note": "订阅额度以 ChatGPT 账户窗口为准，这里记录 token 用量" if not is_api
                    else "按 Provider 配置的 API 单价估算费用",
                })
            if not error_seen:
                if roots is not None:
                    if completed is None or completed.get("status")!="completed":
                        raise ProviderError("Codex 未确认回合成功结束",code="codex_terminal_missing")
                    finals = explicit_finals if explicit_finals else implicit_finals
                    if len(finals)!=1:
                        raise ProviderError("Codex 最终消息缺失或无法唯一确认",
                                            code="codex_final_missing" if not finals else "codex_final_ambiguous")
                    last_message = finals[0]
                yield ProviderEvent("result", "Codex 已结束独立回合" if roots is not None else last_message[:500] if last_message else "Codex 执行结束",
                                    data={"text": last_message, "session_id": session_id, "mode": "appserver"})
        finally:
            if roots is not None and turn_id and completed is None and not stream.cancel_requested:
                try:
                    await self.cancel_task(session_id)
                except Exception:
                    pass
            stream.approval_handler = None
            stream.close()
            _ACTIVE_RUNS.pop(session_id, None)

    # -- codex exec fallback ---------------------------------------------------------
    def _build_argv(self, req: TaskRequest, resume: bool) -> list[str]:
        binary = self._binary()
        model = req.model_key or str(self.config.get("default_model") or "gpt-5-codex")
        sandbox = str(self.config.get("sandbox_mode") or "workspace-write")
        if req.mode != "execute" or req.role_permissions.get("edit_files") is not True:
            sandbox = "read-only"
        elif sandbox not in ALLOWED_SANDBOX_MODES:
            sandbox = "workspace-write"
        effective = self._effective_effort(req)
        if "effective_effort" in (req.extra or {}):
            # Unknown/unsupported levels are not sent as a fabricated value.
            effort_args = ["-c", f"model_reasoning_effort={effective}"] if effective in ALLOWED_REASONING else []
        else:
            effort = req.reasoning_level if req.reasoning_level in ALLOWED_REASONING else "medium"
            effort_args = ["-c", f"model_reasoning_effort={effort}"]
        cwd = req.worktree_path or req.project_path
        prompt = req.full_prompt()
        base = [binary, "exec"]
        if resume and req.session_id:
            base += ["resume", "--json", "--sandbox", sandbox, "-C", cwd, "-m", model,
                     *effort_args, req.session_id, prompt]
        else:
            base += ["--json", "--sandbox", sandbox, "-C", cwd, "-m", model,
                     *effort_args, prompt]
        return base

    async def _run_exec(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        cwd = req.worktree_path or req.project_path or str(Path.home())
        argv = self._build_argv(req, resume)
        timeout = float(req.extra.get("timeout_seconds") or self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        provisional_sid = req.session_id or f"codex-{req.run_id}"
        yield ProviderEvent("session", message="Codex CLI 会话启动", data={"session_id": provisional_sid})
        sent_effort = None
        if "model_reasoning_effort=" in " ".join(argv):
            sent_effort = self._effective_effort(req) or None
        yield ProviderEvent("params", message="Codex CLI 推理参数",
                            data={"effort": sent_effort, "sent": bool(sent_effort), "confirmed": None})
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
                                "note": "订阅额度以 ChatGPT 账户窗口为准，这里只记录 token 用量" if not is_api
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
                data={"text": last_message, "session_id": session_id, "mode": "exec"},
            )


class _AppServerUnavailable(RuntimeError):
    """Internal signal: the App Server path could not be used; fall back to exec."""

