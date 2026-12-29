"""WorkBuddy / CodeBuddy official CLI adapter.

Uses the official ``codebuddy`` CLI in print mode with structured streaming
output:
``codebuddy -p --output-format stream-json --append-system-prompt ... --permission-mode auto``
and ``codebuddy -p -r <session-id>`` to resume. Authentication reuses the CLI's
own official login; QuotaForge never copies or stores that token. The CLI does
not expose a real-time credit balance or a model list command, so
``get_usage`` / ``discover_models`` are reported as unavailable; token usage is
read from the ``result`` event. Credits consumed are recorded as unknown (0
credits + token counts, flagged non-estimated) and can be supplemented with
manual usage entries from the official dashboard.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, AsyncIterator

from ..command_guard import scrubbed_env
from ..config import get_settings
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
    unregister_process,
)

ALLOWED_PERMISSION_MODES = {"default", "acceptEdits", "auto", "dontAsk", "plan"}


class WorkBuddyAdapter(ProviderAdapter):
    kind = "workbuddy"
    display_name = "WorkBuddy / CodeBuddy"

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
                                    "WorkBuddy CLI 没有官方模型列表命令；请手动添加模型标识")

    async def get_usage(self, since: Any = None) -> dict:
        raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                    "WorkBuddy CLI 不提供实时积分余额查询；可在官方控制台查看并手动补录")

    def _binary(self) -> str:
        return str(self.config.get("cli_path") or "codebuddy")

    def _env(self) -> dict[str, str]:
        return scrubbed_env()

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
                                    "未找到 codebuddy CLI。请安装官方 CLI（npm install -g @tencent-ai/codebuddy-code）并完成登录")
        code, out = await self._run_simple([self._binary(), "--version"])
        if code is None or code != 0:
            return ConnectionResult(False, "unavailable", f"无法启动 codebuddy CLI: {out.strip()[:300]}")
        version = out.strip().splitlines()[-1] if out.strip() else "unknown"
        return ConnectionResult(
            True, "unknown",
            f"codebuddy CLI 已安装（{version}）；官方登录状态将在首次任务执行时验证，"
            "余额与积分请在官方控制台查看后手动补录",
            {"version": version},
        )

    async def cancel_task(self, session_id: str) -> bool:
        return await cancel_registered(session_id)

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=True)

    def _build_argv(self, req: TaskRequest, resume: bool) -> list[str]:
        binary = self._binary()
        model = req.model_key or str(self.config.get("default_model") or "")
        perm = str(self.config.get("permission_mode") or "auto")
        if perm not in ALLOWED_PERMISSION_MODES:
            perm = "auto"
        argv = [binary, "-p", "--output-format", "stream-json"]
        if resume and req.session_id:
            argv += ["-r", req.session_id]
        if model:
            argv += ["--model", model]
        argv += ["--permission-mode", perm]
        if req.system_prompt and req.mode == "execute":
            argv += ["--append-system-prompt", req.system_prompt]
        argv += [req.task_card() if req.mode == "execute" else req.task_card()]
        return argv

    async def _run(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        binary = self._binary()
        if shutil.which(binary) is None:
            yield ProviderEvent("error", "未找到 codebuddy CLI，无法执行任务", data={"code": "unavailable"})
            return
        if req.mode == "execute" and not req.worktree_path:
            yield ProviderEvent("error", "缺少隔离工作目录（worktree）", data={"code": "config_error"})
            return
        cwd = req.worktree_path or req.project_path or str(Path.home())
        argv = self._build_argv(req, resume)
        timeout = float(self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        provisional_sid = req.session_id or f"wb-{req.run_id}"
        yield ProviderEvent("session", message="WorkBuddy CLI 会话启动", data={"session_id": provisional_sid})
        try:
            proc = await spawn_cli(argv, cwd=cwd, env=self._env())
        except (FileNotFoundError, OSError) as exc:
            yield ProviderEvent("error", f"无法启动 codebuddy CLI: {exc}", data={"code": "unavailable"})
            return
        register_process(provisional_sid, proc)
        session_id = provisional_sid
        last_text = ""
        result_text = ""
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
                    if evt.get("session_id"):
                        session_id = str(evt["session_id"])
                        register_process(session_id, proc)
                    if etype == "system":
                        yield ProviderEvent("session", message="WorkBuddy 会话已建立",
                                            data={"session_id": session_id, "subtype": evt.get("subtype")})
                    elif etype == "assistant":
                        content = (evt.get("message") or {}).get("content") or []
                        for block in content:
                            btype = block.get("type")
                            if btype == "text" and block.get("text"):
                                last_text = str(block["text"])
                                yield ProviderEvent("message", last_text[:4000], data={"text": last_text})
                            elif btype == "thinking":
                                yield ProviderEvent("thinking", str(block.get("thinking") or "")[:1000])
                            elif btype == "tool_use":
                                yield ProviderEvent(
                                    "tool",
                                    f"工具调用：{block.get('name')}",
                                    data={"tool": block.get("name"), "input": block.get("input")},
                                )
                    elif etype == "user":
                        content = (evt.get("message") or {}).get("content") or []
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "tool_result":
                                yield ProviderEvent(
                                    "tool",
                                    "工具返回结果",
                                    data={"tool": "tool_result", "is_error": block.get("is_error"),
                                          "content": str(block.get("content"))[:2000]},
                                )
                    elif etype == "result":
                        subtype = evt.get("subtype")
                        result_text = str(evt.get("result") or last_text or "")
                        raw_usage = evt.get("usage") or {}
                        t_in = int(raw_usage.get("input_tokens") or 0)
                        t_out = int(raw_usage.get("output_tokens") or 0)
                        cost = evt.get("total_cost_usd")
                        if raw_usage or cost is not None:
                            usage_seen = True
                            yield ProviderEvent(
                                "usage",
                                "WorkBuddy 返回用量",
                                data={
                                    "tokens_in": t_in,
                                    "tokens_out": t_out,
                                    "credits": 0.0,
                                    "cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
                                    "unit": "usd" if isinstance(cost, (int, float)) else "tokens",
                                    "source": "provider_reported",
                                    "is_estimated": False,
                                    "note": "积分余额以 WorkBuddy 官方控制台为准；此处仅记录 token 用量",
                                },
                            )
                        if subtype and subtype != "success":
                            error_seen = True
                            yield ProviderEvent(
                                "error",
                                f"WorkBuddy 执行失败（{subtype}）: {str(evt.get('error') or result_text)[:600]}",
                                data={"code": classify_cli_error(result_text) if result_text else "provider_error",
                                      "retryable": True},
                            )
                        else:
                            yield ProviderEvent("result", result_text[:500] or "WorkBuddy 执行结束",
                                                data={"text": result_text, "session_id": session_id})
                    else:
                        yield ProviderEvent("log", f"WorkBuddy 事件：{etype}", data={"raw_type": etype})
            if proc.returncode not in (0, None) and not error_seen:
                tail = "\n".join(stderr_tail[-10:])
                yield ProviderEvent(
                    "error",
                    f"codebuddy CLI 退出码 {proc.returncode}: {tail[-800:]}",
                    data={"code": classify_cli_error(tail), "retryable": True},
                )
                error_seen = True
        except asyncio.TimeoutError:
            yield ProviderEvent("error", f"codebuddy CLI 执行超时（{int(timeout)}s）", data={"code": "timeout", "retryable": True})
            error_seen = True
        finally:
            from .cli_common import kill_process_tree

            if proc.returncode is None:
                await kill_process_tree(proc)
            unregister_process(provisional_sid, proc)
            unregister_process(session_id, proc)

        if not error_seen and not result_text:
            if not usage_seen:
                yield ProviderEvent("log", "WorkBuddy 未返回用量信息")
            yield ProviderEvent("result", (last_text or "WorkBuddy 执行结束")[:500],
                                data={"text": last_text or result_text, "session_id": session_id})
