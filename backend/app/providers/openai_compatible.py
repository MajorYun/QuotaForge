"""OpenAI-compatible API adapter (chat completions, optional model discovery).

This adapter is for user-configured, officially documented compatible endpoints.
It performs text generation (planning / review / docs / Q&A) and does not edit
repository files; repo editing / command execution are reported as unavailable.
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
            "repo_edit": CAP_UNAVAILABLE,
            "code_execution": CAP_UNAVAILABLE,
        }

    # -- helpers ---------------------------------------------------------
    def _base_url(self) -> str:
        base = str(self.config.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise ProviderError("未配置 base_url", code="config_error")
        if not (base.startswith("http://") or base.startswith("https://")):
            raise ProviderError("base_url 必须以 http:// 或 https:// 开头", code="config_error")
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
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(f"{base}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError(f"请求模型列表失败: {exc}", code="connection_error", retryable=True) from exc
        if resp.status_code in (401, 403):
            raise ProviderError("认证失败（401/403），请检查 API Key", code="auth_expired")
        if resp.status_code >= 400:
            raise ProviderError(f"模型列表接口返回 {resp.status_code}", code="provider_error")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError("模型列表返回了非 JSON 内容", code="provider_error") from exc
        models: list[ModelInfo] = []
        for item in payload.get("data") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            ctx = item.get("context_window") or item.get("context_length") or item.get("max_context_length")
            models.append(
                ModelInfo(
                    model_key=str(item["id"]),
                    display_name=str(item.get("name") or item["id"]),
                    context_window=int(ctx) if isinstance(ctx, (int, float)) else None,
                    reasoning_levels=["low", "medium", "high"],
                    supports_tools=False,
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
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(f"{base}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            return ConnectionResult(False, "unavailable", f"无法连接服务: {exc}")
        if resp.status_code in (401, 403):
            return ConnectionResult(False, "auth_expired", f"认证失败（HTTP {resp.status_code}）")
        if resp.status_code >= 400:
            return ConnectionResult(False, "error", f"服务返回 HTTP {resp.status_code}")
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
        cancel_ev = asyncio.Event()
        _CANCEL_EVENTS[sid] = cancel_ev
        yield ProviderEvent("session", message="OpenAI-compatible 会话开始", data={"session_id": sid})
        try:
            base = self._base_url()
        except ProviderError as exc:
            yield ProviderEvent("error", str(exc), data={"code": exc.code})
            return
        if not self._has_key():
            yield ProviderEvent("error", "未配置 API Key 凭据", data={"code": "auth_expired"})
            return
        system_prompt = req.system_prompt or "你是一个严谨的软件工程助手。"
        payload: dict[str, Any] = {
            "model": req.model_key,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": req.task_card() + ("\n\n请只输出一个 JSON 对象。" if req.mode == "audit" else "")},
            ],
            "stream": True,
        }
        if self.config.get("include_usage", True):
            payload["stream_options"] = {"include_usage": True}
        text_parts: list[str] = []
        usage_raw: dict[str, Any] = {}
        finish_reason: str | None = None
        error_payload: dict[str, Any] | None = None
        try:
            async with httpx.AsyncClient(timeout=self._timeout()) as client:
                async with client.stream("POST", f"{base}/chat/completions", headers=self._headers(),
                                         json=payload) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="replace")[:600]
                        code = "auth_expired" if resp.status_code in (401, 403) else (
                            "rate_limited" if resp.status_code == 429 else "provider_error")
                        yield ProviderEvent(
                            "error", f"接口返回 HTTP {resp.status_code}: {body}",
                            data={"code": code, "status": resp.status_code,
                                  "retryable": resp.status_code == 429 or resp.status_code >= 500},
                        )
                        return
                    async for line in resp.aiter_lines():
                        if cancel_ev.is_set():
                            yield ProviderEvent("error", "任务已取消", data={"code": "cancelled"})
                            return
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            error_payload = chunk["error"]
                            break
                        if chunk.get("usage"):
                            usage_raw = chunk["usage"]
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or {}
                            piece = delta.get("content")
                            if isinstance(piece, str) and piece:
                                text_parts.append(piece)
                            if choice.get("finish_reason"):
                                finish_reason = choice["finish_reason"]
        except httpx.TimeoutException:
            yield ProviderEvent("error", "请求超时", data={"code": "timeout", "retryable": True})
            return
        except httpx.HTTPError as exc:
            yield ProviderEvent("error", f"网络请求失败: {exc}", data={"code": "connection_error", "retryable": True})
            return
        finally:
            _CANCEL_EVENTS.pop(sid, None)

        if error_payload:
            msg = str(error_payload.get("message") if isinstance(error_payload, dict) else error_payload)
            code = "quota_exceeded" if "quota" in msg.lower() or "insufficient" in msg.lower() else "provider_error"
            yield ProviderEvent("error", f"服务返回错误: {msg}", data={"code": code, "retryable": code == "provider_error"})
            return

        text = "".join(text_parts).strip()
        tokens_in = int(usage_raw.get("prompt_tokens") or 0)
        tokens_out = int(usage_raw.get("completion_tokens") or 0)
        cost = self._cost(tokens_in, tokens_out)
        if usage_raw or cost is not None:
            yield ProviderEvent(
                "usage",
                message="服务端返回用量",
                data={
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "credits": 0.0,
                    "cost_usd": cost,
                    "unit": "usd" if cost is not None else "tokens",
                    "source": "provider_reported" if usage_raw else "estimated",
                    "is_estimated": not bool(usage_raw),
                    "note": "余额以服务商控制台为准" if cost is None else "按 Provider 配置的单价估算",
                },
            )
        if not text:
            yield ProviderEvent("error", "模型返回了空内容", data={"code": "empty_response", "retryable": True})
            return
        yield ProviderEvent("message", message=text, data={"finish_reason": finish_reason})
        yield ProviderEvent("result", message=text[:200], data={"text": text})
