"""OpenAI-compatible API adapter (chat completions, optional model discovery).

This adapter is for user-configured, officially documented compatible endpoints.
Repository editing requires explicit opt-in. Arbitrary command execution is unavailable.
Per-call token usage comes from the provider response. The remaining account
balance is not exposed by the standard API, so ``get_usage`` is unavailable and
QuotaForge records usage from responses plus optional manual entries.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..config import get_settings
from ..secrets_store import SecretStore
from .base import (
    CAP_AVAILABLE,
    CAP_UNAVAILABLE,
    Capability,
    CapabilityUnavailable,
    ConnectionResult,
    ModelInfo,
    ProviderAdapter,
    ProviderError,
    ProviderEvent,
    TaskRequest,
)

_CANCEL_EVENTS: dict[str, asyncio.Event] = {}


class OpenAICompatibleAdapter(ProviderAdapter):
    kind = "openai_compatible"
    display_name = "OpenAI-compatible API"

    def __init__(self, provider: Any, account: Any = None) -> None:
        super().__init__(provider, account)
        self.secrets = SecretStore()
        self.authorize_turn = None

    async def get_capabilities(self) -> dict[str, str]:
        return {
            "discover_models": CAP_AVAILABLE,
            "check_connection": CAP_AVAILABLE,
            "start_task": CAP_AVAILABLE,
            "stream_events": CAP_AVAILABLE,
            "resume_task": CAP_UNAVAILABLE,
            "cancel_task": CAP_AVAILABLE,
            "get_usage": CAP_UNAVAILABLE,
            "get_capabilities": CAP_AVAILABLE,
            "chat": CAP_AVAILABLE,
            "repo_edit": CAP_AVAILABLE if self.config.get("workspace_tools") is True else CAP_UNAVAILABLE,
            "code_execution": CAP_UNAVAILABLE,
        }

    # -- helpers ---------------------------------------------------------
    def _base_url(self) -> str:
        base = str(self.config.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise ProviderError("未配置 base_url", code="config_error")
        if not (base.startswith("http://") or base.startswith("https://")):
            raise ProviderError("base_url 必须以 http:// 或 https:// 开头", code="config_error")
        url = httpx.URL(base)
        if (not url.host or url.userinfo or url.query or url.fragment or "\\" in base
                or (url.scheme != "https" and url.host not in ("127.0.0.1", "::1"))):
            raise ProviderError("仅支持 HTTPS 或本机回环地址，禁止携带凭据及查询参数", code="config_error")
        return base

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        ref = getattr(self.account, "credential_ref", None) if self.account is not None else None
        key = self.secrets.get_secret(ref) if ref else None
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _has_key(self) -> bool:
        ref = getattr(self.account, "credential_ref", None) if self.account is not None else None
        return bool(ref and self.secrets.get_secret(ref))

    def _timeout(self) -> httpx.Timeout:
        total = float(self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        return httpx.Timeout(connect=10.0, read=total, write=30.0, pool=10.0)

    def _pricing(self) -> dict[str, float]:
        raw = self.config.get("pricing") or {}
        return {
            "input": float(raw.get("input_per_mtok") or 0),
            "output": float(raw.get("output_per_mtok") or 0),
        }

    def _cost(self, tokens_in: int, tokens_out: int) -> float | None:
        price = self._pricing()
        if not price["input"] and not price["output"]:
            return None
        return round(tokens_in / 1_000_000 * price["input"] + tokens_out / 1_000_000 * price["output"], 6)

    # -- discovery / connection -------------------------------------------
    async def discover_models(self) -> list[ModelInfo]:
        base = self._base_url()
        if not self._has_key():
            raise ProviderError("缺少 API Key 凭据，无法获取模型列表", code="auth_expired")
        try:
            async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
                resp = await client.get(f"{base}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError("请求模型列表失败", code="connection_error", retryable=True) from exc
        if resp.status_code in (401, 403):
            raise ProviderError("认证失败（401/403），请检查 API Key", code="auth_expired")
        if resp.status_code != 200:
            raise ProviderError(f"模型列表接口返回 {resp.status_code}", code="provider_error")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError("模型列表返回了非 JSON 内容", code="provider_error") from exc
        models: list[ModelInfo] = []
        for item in payload.get("data") or []:
            from ..secrets_store import redact
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"] or redact(item["id"]) != item["id"]:
                continue
            ctx = item.get("context_window") or item.get("context_length") or item.get("max_context_length")
            models.append(
                ModelInfo(
                    model_key=str(item["id"]),
                    display_name=redact(str(item.get("name") or item["id"])),
                    context_window=int(ctx) if isinstance(ctx, (int, float)) else None,
                    reasoning_levels=["low", "medium", "high"],
                    supports_tools=bool(base == "https://api.deepseek.com" and item["id"] in ("deepseek-flash", "deepseek-v4-pro")),
                    capabilities=["chat", "planning", "review", "docs"],
                    available=True,
                    source="discovered",
                )
            )
        return models

    async def check_connection(self) -> ConnectionResult:
        try:
            base = self._base_url()
        except ProviderError as exc:
            return ConnectionResult(False, "unavailable", str(exc))
        if not self._has_key():
            return ConnectionResult(False, "auth_expired", "未配置 API Key 凭据")
        try:
            async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                resp = await client.get(f"{base}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            return ConnectionResult(False, "unavailable", "无法连接服务")
        if resp.status_code in (401, 403):
            return ConnectionResult(False, "auth_expired", f"认证失败（HTTP {resp.status_code}）")
        if resp.status_code in (404, 405, 501):
            return ConnectionResult(False, "unknown", "端点未提供模型列表。可手动添加模型 ID，凭据尚未验证")
        if resp.status_code != 200:
            return ConnectionResult(False, "error", f"服务返回 HTTP {resp.status_code}")
        try:
            if not isinstance(resp.json().get("data"), list):
                raise ValueError
        except (ValueError, AttributeError):
            return ConnectionResult(False, "unknown", "未收到有效模型列表，凭据尚未验证")
        return ConnectionResult(True, "available", "连接正常，凭据有效")

    # -- execution ---------------------------------------------------------
    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request)

    async def cancel_task(self, session_id: str) -> bool:
        ev = _CANCEL_EVENTS.get(session_id)
        if ev:
            ev.set()
        return True

    async def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        raise CapabilityUnavailable(Capability.RESUME_TASK.value, "OpenAI-compatible API 为单次请求，无法恢复中断会话")

    async def _run(self, req: TaskRequest) -> AsyncIterator[ProviderEvent]:
        sid = req.session_id or f"oai-{req.run_id}"
        cancel = asyncio.Event()
        _CANCEL_EVENTS[sid] = cancel
        try:
            yield ProviderEvent("session", "兼容 API 会话开始", data={"session_id": sid})
            if cancel.is_set():
                raise ProviderError("任务已取消", code="cancelled")
            planned = req.extra.get("effective_effort") if isinstance(req.extra, dict) and "effective_effort" in req.extra else req.reasoning_level
            sent_effort = planned if planned in ("low", "medium", "high") else None
            yield ProviderEvent("params", "兼容 API 推理参数", data={"effort": sent_effort, "sent": bool(sent_effort), "confirmed": None})
            async with asyncio.timeout(min(300, float(self.config.get("timeout_seconds") or 90))):
                async for event in self._turns(req, cancel):
                    yield event
        except ProviderError as exc:
            yield ProviderEvent("error", str(exc), data={"code": exc.code, "retryable": False})
        except (TimeoutError, httpx.TimeoutException):
            yield ProviderEvent("error", "模型响应超时", data={"code": "timeout", "retryable": False})
        except PermissionError:
            yield ProviderEvent("error", "未授权的工具、路径或工作树", data={"code": "permission_denied"})
        except (ValueError, TypeError, OSError, KeyError, AttributeError, httpx.HTTPError, RecursionError):
            yield ProviderEvent("error", "请求、工具或响应格式异常，已停止", data={"code": "provider_error", "retryable": False})
        finally:
            _CANCEL_EVENTS.pop(sid, None)

    async def _turns(self, req, cancel):
        from .workspace_tools import Workspace
        base = self._base_url()
        if not self._has_key():
            raise ProviderError("未配置 API Key 凭据", code="auth_expired")
        workspace = None
        if req.mode == "execute" and self.config.get("workspace_tools") is True:
            workspace = Workspace(req)
            if "write_file" not in workspace.grants():
                raise PermissionError
        messages = [{"role": "system", "content": req.system_prompt or "你是软件工程助手。"},
                    {"role": "user", "content": req.task_card() + ("\n请只输出一个 JSON 对象。" if req.mode == "audit" else "")}]
        payload = {"model": req.model_key, "messages": messages, "stream": True}
        if self.config.get("include_usage", True) or workspace:
            payload["stream_options"] = {"include_usage": True}
        if self.config.get("thinking") in ("enabled", "disabled"):
            payload["thinking"] = {"type": self.config["thinking"]}
        effective_effort = req.extra.get("effective_effort") if isinstance(req.extra, dict) and "effective_effort" in req.extra else req.reasoning_level
        if effective_effort in ("low", "medium", "high"):
            payload["reasoning_effort"] = effective_effort
        if workspace:
            payload["tools"] = workspace.schemas()
            messages[0]["content"] += (
                "\n仅可使用声明的工作树工具。使用相对路径，write_file 写入完整文本，verify 只做 Python 或 JSON 语法检查。"
                "不可读取密钥、运行脚本或外部命令。按角色写入范围 " + ", ".join(req.role_allowed_tools)
            )
        remaining = min(100000, int(self.config.get("token_budget") or 32000))
        limit = min(8192, int(self.config.get("max_tokens") or 2048))
        async with httpx.AsyncClient(timeout=self._timeout(), trust_env=False) as client:
            for turn in range(6):
                if self.authorize_turn:
                    await self.authorize_turn()
                if cancel.is_set():
                    raise ProviderError("任务已取消", code="cancelled")
                checkpoint = getattr(self, "dot_checkpoint", None)
                updates = await checkpoint() if checkpoint else []
                for seq, body in updates:
                    messages.append({"role": "user", "content": f"Dot task clarification #{seq}: {body}"})
                size = len(json.dumps(payload, ensure_ascii=False).encode())
                # Conservative preflight; reconcile against actual usage after each turn.
                if size > 96000 or remaining <= size + 128:
                    raise ProviderError("上下文或本次运行的 token 预算不足", code="budget_exceeded")
                payload["max_tokens"] = min(limit, remaining - size - 128)
                yield ProviderEvent("turn", "开始兼容 API 请求", data={"turn": turn + 1})
                text, thought, calls, usage, finish = "", "", {}, {}, None
                received = 0
                async with client.stream("POST", base + "/chat/completions", headers=self._headers(), json=payload) as resp:
                    if resp.status_code != 200:
                        code = {401:"auth_expired",403:"auth_expired",402:"quota_exceeded",429:"rate_limited"}.get(resp.status_code, "provider_error")
                        raise ProviderError(f"模型请求失败 HTTP {resp.status_code}", code=code)
                    lines = resp.aiter_lines()
                    while True:
                        line = await _next_line(lines, cancel)
                        if line is None:
                            break
                        received += len(line)
                        if received > 1500000:
                            raise ValueError
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        packet = json.loads(raw)
                        if packet.get("error"):
                            raise ProviderError("模型流返回错误", code="provider_error")
                        if updates and packet.get("choices"):
                            await checkpoint([seq for seq, _ in updates])
                            updates = []
                        usage = packet.get("usage") or usage
                        for choice in packet.get("choices") or []:
                            if choice.get("index", 0) != 0:
                                continue
                            delta = choice.get("delta") or {}
                            text += delta.get("content") or ""
                            thought += delta.get("reasoning_content") or ""
                            finish = choice.get("finish_reason") or finish
                            for piece in delta.get("tool_calls") or []:
                                idx = int(piece["index"])
                                if not 0 <= idx < 8:
                                    raise PermissionError
                                call = calls.setdefault(idx, {"type":"function", "id":"", "function":{"name":"", "arguments":""}})
                                if piece.get("id"):
                                    call["id"] = piece["id"]
                                for key in ("name", "arguments"):
                                    call["function"][key] += (piece.get("function") or {}).get(key) or ""
                if cancel.is_set():
                    raise ProviderError("任务已取消", code="cancelled")
                if usage:
                    tin, tout = int(usage["prompt_tokens"]), int(usage["completion_tokens"])
                    if tin < 0 or tout < 0:
                        raise ValueError
                    remaining -= tin + tout
                    cost = self._cost(tin, tout)
                    yield ProviderEvent("usage", "API 本轮用量", data={
                        "tokens_in": tin, "tokens_out": tout, "cost_usd": cost,
                        "unit": "usd" if cost is not None else "tokens", "source":"provider_reported",
                        "is_estimated":False, "note":"服务商 token 计数，金额按配置单价估算，余额未知"})
                if remaining < 0 or (calls and not usage):
                    raise ProviderError("用量缺失或超出预算，停止工具执行", code="budget_exceeded")
                if not calls:
                    if not text.strip() or finish != "stop":
                        raise ProviderError("响应不完整或达到输出上限", code="incomplete_response")
                    from ..secrets_store import redact
                    text = redact(text.strip())
                    yield ProviderEvent("message", text, data={"finish_reason":finish})
                    yield ProviderEvent("result", text[:200], data={"text":text})
                    return
                if not workspace or finish != "tool_calls":
                    raise PermissionError
                if turn == 5:
                    raise ProviderError("达到六轮请求上限", code="budget_exceeded")
                ordered = [calls[i] for i in range(len(calls))]
                if not all(c["id"] for c in ordered) or len({c["id"] for c in ordered}) != len(ordered):
                    raise ValueError
                answer = {"role":"assistant","content":text,"tool_calls":ordered}
                if thought:
                    answer["reasoning_content"] = thought
                messages.append(answer)
                for call in ordered:
                    if cancel.is_set():
                        raise ProviderError("任务已取消", code="cancelled")
                    if self.authorize_turn:
                        await self.authorize_turn()
                    fn = call["function"]
                    args = json.loads(fn["arguments"])
                    value = workspace.call(fn["name"], args)
                    messages.append({"role":"tool","tool_call_id":call["id"],"content":value})
                    import hashlib
                    path = args.get("path")
                    yield ProviderEvent("tool", "受限工具已执行 " + fn["name"], data={
                        "tool": fn["name"], "path": path,
                        "result": hashlib.sha256(value.encode("utf8")).hexdigest()})
                    if fn["name"] == "write_file" and value == "written":
                        yield ProviderEvent("file_changed", "工作树文件已写入", data={"path": path})
                    if fn["name"] == "verify" and value == "syntax passed":
                        yield ProviderEvent("test_result", "内置语法验证通过", data={"passed": True, "commands": [path]})
            raise ProviderError("达到六轮请求上限", code="budget_exceeded")


async def _next_line(lines, cancel):
    pending = asyncio.create_task(anext(lines, None))
    try:
        while not pending.done():
            if cancel.is_set():
                raise ProviderError("任务已取消", code="cancelled")
            await asyncio.wait([pending], timeout=0.2)
        return pending.result()
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
