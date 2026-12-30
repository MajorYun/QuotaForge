"""WorkBuddy / CodeBuddy official CLI adapter.

Uses the official ``codebuddy`` CLI in print mode with structured streaming
output:
``codebuddy -p --output-format stream-json --append-system-prompt ... --permission-mode auto``
and ``codebuddy -p -r <session-id>`` (or ``--session-id``) to resume.
Authentication reuses the CLI's own official login; QuotaForge never copies or
stores that token.

Quota facts reported by the CLI (provider_reported, never simulated):

* ``system`` / ``usage_update`` events with ``_meta.codebuddy.ai/sessionCost.total``
  carry ``credits`` and ``hasCredits`` (cumulative credits for the session) plus
  ``turnUsage.total.creditStatus``; the result event carries token usage,
  ``modelUsage``, ``total_cost_usd`` and ``session_id``.
* A live credit *balance*, expiry, credit packs / free-model quotas or a model
  list command are NOT exposed by the CLI. ``get_usage`` / ``discover_models``
  stay ``unavailable``; the balance is recorded as unknown and can be entered
  manually (``PUT /api/accounts/{id}/quota/blocks``) from the official console.
* Task credits are recorded as ``credits`` from the CLI-reported session cost
  when available; when the CLI omits them, they stay unknown (0 + token counts,
  flagged non-estimated) — never fabricated.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, AsyncIterator

from ..command_guard import scrubbed_env
from ..config import get_settings
from ..secrets_store import redact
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
    kill_process_tree,
    classify_cli_error,
    register_process,
    spawn_cli,
    stream_cli_lines,
    unregister_process,
    was_cancelled,
)

ALLOWED_PERMISSION_MODES = {"default", "acceptEdits", "auto", "dontAsk", "plan"}

# _meta keys used by the WorkBuddy CLI stream-json protocol was observed emitting.
_META_KEY_CANDIDATES = ("codebuddy.ai/sessionCost", "sessionCost")


def _extract_session_cost(evt: dict) -> dict | None:
    """Return the ``sessionCost`` block if the event carries one (shape tolerant)."""
    meta = evt.get("_meta")
    if not isinstance(meta, dict):
        meta = evt.get("meta") if isinstance(evt.get("meta"), dict) else {}
    if not isinstance(meta, dict):
        return None
    for key in _META_KEY_CANDIDATES:
        block = meta.get(key)
        if isinstance(block, dict):
            return block
    # nested "_meta" inside an event payload
    nested = evt.get("metadata") or {}
    if isinstance(nested, dict):
        for key in _META_KEY_CANDIDATES:
            block = nested.get(key)
            if isinstance(block, dict):
                return block
    return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def parse_session_cost(evt: dict) -> dict | None:
    """Extract credits / hasCredits / creditStatus from a stream-json system usage event."""
    block = _extract_session_cost(evt)
    if block is None:
        return None
    total = block.get("total") if isinstance(block.get("total"), dict) else {}
    credits = _num(total.get("credits"))
    has_credits = total.get("hasCredits")
    if credits is None and has_credits is None:
        return None
    out: dict[str, Any] = {"credits": credits}
    if isinstance(has_credits, bool):
        out["has_credits"] = has_credits
    turn = block.get("turnUsage")
    if isinstance(turn, dict):
        t_total = turn.get("total") if isinstance(turn.get("total"), dict) else {}
        status = t_total.get("creditStatus")
        if status:
            out["credit_status"] = str(status)
        t_credits = _num(t_total.get("credits"))
        if t_credits is not None:
            out["turn_credits"] = t_credits
    return out


def parse_result_event(evt: dict) -> dict:
    """Extract the official result payload (usage, cost, model usage, errors, session)."""
    raw_usage = evt.get("usage") if isinstance(evt.get("usage"), dict) else {}
    t_in = int(_num(raw_usage.get("input_tokens")) or 0)
    t_out = int(_num(raw_usage.get("output_tokens")) or 0)
    cache_read = int(_num(raw_usage.get("cache_read_input_tokens")) or 0)
    cache_write = int(_num(raw_usage.get("cache_creation_input_tokens")) or 0)
    out: dict[str, Any] = {
        "tokens_in": t_in,
        "tokens_out": t_out,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "cost_usd": _num(evt.get("total_cost_usd")),
        "model_usage": evt.get("modelUsage") if isinstance(evt.get("modelUsage"), dict) else {},
        "is_error": bool(evt.get("is_error")),
        "errors": [str(e)[:500] for e in (evt.get("errors") or []) if e is not None],
        "subtype": evt.get("subtype"),
        "session_id": evt.get("session_id"),
    }
    return out


def classify_workbuddy_error(text: str, is_error: bool = False) -> str:
    """Map CLI failures onto QuotaForge error codes (auth / quota / rate limit / generic)."""
    low = (text or "").lower()
    auth_markers = (
        "authentication required", "please use /login", "not logged in", "login required",
        "unauthorized", "invalid api key", "api key not", "401", "login status",
    )
    if any(m in low for m in auth_markers):
        return "auth_expired"
    quota_markers = ("insufficient credits", "credit balance", "积分不足", "余额不足", "quota exceeded",
                     "usage limit", "额度已用尽", "limit exceeded")
    if any(m in low for m in quota_markers):
        return "quota_exceeded"
    rate_markers = ("rate limit", "too many requests", "429", "频率限制", "please retry later")
    if any(m in low for m in rate_markers):
        return "rate_limited"
    return "provider_error"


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
        binary = str(self.config.get("cli_path") or "codebuddy")
        if binary == "codebuddy" and not shutil.which(binary):
            versions = Path.home() / ".workbuddy" / "binaries" / "node" / "versions"
            candidates = list(versions.glob("*/node_modules/@tencent-ai/codebuddy-code/bin/codebuddy"))
            if candidates:
                return str(max(candidates, key=lambda p: p.stat().st_mtime))
        return binary

    def _command(self) -> list[str]:
        binary = self._binary()
        path = Path(shutil.which(binary) or binary)
        if path.name.lower() == "codebuddy.cmd":
            script = path.parent / "node_modules/@tencent-ai/codebuddy-code/bin/codebuddy"
            if script.is_file():
                path = script
        if path.name == "codebuddy" and path.parent.name == "bin" and path.parent.parent.name == "codebuddy-code":
            node = path.parents[4] / "node.exe"
            return [str(node) if node.is_file() else "node", str(path)]
        return ["node", binary] if binary.lower().endswith(".mjs") else [binary]

    def _env(self) -> dict[str, str]:
        return scrubbed_env()

    async def _run_simple(self, argv: list[str], timeout: float = 20.0) -> tuple[int | None, str]:
        try:
            proc = await spawn_cli(argv, cwd=str(Path.home()), env=self._env())
        except (FileNotFoundError, OSError) as exc:
            return None, str(exc)
        lines: list[str] = []
        errors: list[str] = []

        async def _read() -> None:
            async for channel, line in stream_cli_lines(proc):
                (lines if channel == "stdout" else errors).append(line)

        try:
            await asyncio.wait_for(_read(), timeout=timeout)
        except asyncio.TimeoutError:
            await kill_process_tree(proc)
            return None, "timeout"
        return proc.returncode, "\n".join(lines or errors)[-64000:]

    async def check_connection(self) -> ConnectionResult:
        binary = self._binary()
        if shutil.which(binary) is None and not Path(binary).exists():
            return ConnectionResult(False, "unavailable",
                                    "未找到 codebuddy CLI。请安装官方 CLI（npm install -g @tencent-ai/codebuddy-code）并完成登录")
        code, out = await self._run_simple([*self._command(), "--version"])
        if code is None or code != 0:
            return ConnectionResult(False, "unavailable", f"无法启动 codebuddy CLI: {out.strip()[:300]}")
        version = out.strip().splitlines()[-1] if out.strip() else "unknown"
        details: dict[str, Any] = {"version": version, "login_verified": False,
                                   "balance_query_supported": False,
                                   "note": "codebuddy CLI 不提供积分余额查询；余额请从官方控制台查看并手动补录额度块"}
        # Minimal official probe: `codebuddy -p` without a session resolves login state.
        # It may consume quota on a successful run, so keep it short and non-interactive.
        probe_timeout = float(self.config.get("probe_timeout_seconds") or 25)
        try:
            pcode, pout = await self._run_simple(
                [*self._command(), "-p", "--tools", "", "--strict-mcp-config", "--output-format", "json", "--permission-mode", "default", "ping"],
                timeout=probe_timeout,
            )
        except Exception as exc:  # noqa: BLE001 - probe must never crash the check
            pcode, pout = None, str(exc)
        probe_text = (pout or "").strip()
        if pcode is None and probe_text == "timeout":
            details["probe"] = "timeout"
            return ConnectionResult(False, "unknown",
                                    f"codebuddy CLI 已安装（{version}）；登录探测超时，未验证登录状态。"
                                    "余额与积分请在官方控制台查看后手动补录",
                                    details)
        err_code = classify_workbuddy_error(probe_text)
        try:
            result = json.loads(probe_text)
        except ValueError:
            result = None
        if isinstance(result, list):
            result = next((item for item in reversed(result)
                           if isinstance(item, dict) and item.get("type") == "result"), None)
        if (pcode == 0 and isinstance(result, dict) and not result.get("is_error")
                and result.get("result") and not result.get("errors")):
            details["login_verified"] = True
            return ConnectionResult(
                True, "available",
                f"codebuddy CLI 已安装（{version}）且官方登录可用；积分余额请从官方控制台查看并手动补录",
                details,
            )
        if err_code == "auth_expired":
            return ConnectionResult(
                False, "auth_expired",
                "codebuddy CLI 未登录（官方要求先执行 /login）；请先在本机终端运行 codebuddy 并执行 /login 完成授权",
                details,
            )
        return ConnectionResult(
            False, "error",
            f"codebuddy CLI 未返回成功结果（退出码 {pcode}，{err_code}）",
            details,
        )

    async def cancel_task(self, session_id: str) -> bool:
        return await cancel_registered(session_id)

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=True)

    def _build_argv(self, req: TaskRequest, resume: bool) -> list[str]:
        model = req.model_key or str(self.config.get("default_model") or "")
        perm = str(self.config.get("permission_mode") or "auto")
        if perm not in ALLOWED_PERMISSION_MODES:
            perm = "auto"
        tools = ["Read", "Glob", "Grep"] if "read_files" in req.role_allowed_tools else []
        if req.mode == "execute" and req.role_permissions.get("edit_files") is True:
            tools.extend(["Edit", "Write"])
        if req.mode == "execute" and req.role_permissions.get("run_commands") is True and "run_commands" in req.role_allowed_tools:
            tools.append("Bash")
        argv = [*self._command(), "-p", "--output-format", "stream-json", "--strict-mcp-config",
                "--tools", ",".join(tools)]
        if resume and req.session_id:
            argv += ["-r", req.session_id]
        if model:
            argv += ["--model", model]
        # optional reasoning effort (CLI supports minimal/low/medium/high/xhigh/max)
        effort = str(self.config.get("effort") or req.reasoning_level or "").strip().lower()
        if effort in ("minimal", "low", "medium", "high", "xhigh", "max"):
            argv += ["--effort", effort]
        argv += ["--permission-mode", perm]
        if req.system_prompt:
            argv += ["--append-system-prompt", req.system_prompt]
        if req.context.get("mcp_config"):
            servers = {k: {field: v[field] for field in ("command", "args", "cwd", "env")}
                       for k, v in req.context["mcp_config"].items()}
            approved = [f"mcp__{key}__{name}" for key, cfg in req.context["mcp_config"].items()
                        for name in cfg["filtered_tools"]]
            argv[argv.index("--tools") + 1] = ",".join([*tools, "ToolSearch", "DeferExecuteTool"])
            argv += ["--settings", json.dumps({"enabledMcpjsonServers": list(servers)}),
                     "--mcp-config", json.dumps({"mcpServers": servers}),
                     "--allowedTools", ",".join(approved), "--"]
        argv += [req.task_card()]
        return argv

    async def _run(self, req: TaskRequest, resume: bool) -> AsyncIterator[ProviderEvent]:
        binary = self._binary()
        if shutil.which(binary) is None and not Path(binary).exists():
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
        # credits reported by the CLI stream (provider_reported, cumulative for the session)
        credit_cost: dict | None = None
        result_usage: dict | None = None
        try:
            async with asyncio.timeout(timeout):
                async for channel, line in stream_cli_lines(proc):
                    if was_cancelled(proc):
                        continue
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
                    if not isinstance(evt, dict):
                        continue
                    etype = str(evt.get("type") or "")
                    if evt.get("session_id"):
                        session_id = str(evt["session_id"])
                        register_process(session_id, proc)
                    # every event may carry provider-reported session cost in _meta
                    cost_info = parse_session_cost(evt)
                    if cost_info is not None:
                        credit_cost = {**(credit_cost or {}), **cost_info, "session_id": session_id}
                        yield ProviderEvent("quota_cost", "WorkBuddy 上报本会话积分消耗",
                                            data={**credit_cost, "source": "provider_reported"})
                    if etype == "system":
                        if evt.get("subtype") == "usage_update":
                            yield ProviderEvent(
                                "quota_cost",
                                "WorkBuddy 用量更新",
                                data={"session_id": session_id, "source": "provider_reported",
                                      **(credit_cost or {"credits": None, "has_credits": None})},
                            )
                        else:
                            if req.context.get("mcp_config") and evt.get("subtype") == "init":
                                for item in evt.get("mcp_servers") or []:
                                    if item.get("name") in req.context["mcp_config"]:
                                        yield ProviderEvent("log", f"MCP {item.get('name')}：{item.get('status')}")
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
                        parsed = parse_result_event(evt)
                        result_usage = parsed
                        if parsed.get("session_id"):
                            session_id = str(parsed["session_id"])
                        credits_value = None
                        credit_note = "WorkBuddy CLI 未上报积分消耗；积分余额以官方控制台为准，可在账号手动补录"
                        if credit_cost and isinstance(credit_cost.get("credits"), (int, float)):
                            credits_value = float(credit_cost["credits"])
                            credit_note = (f"WorkBuddy CLI 上报的会话积分消耗（creditStatus="
                                           f"{credit_cost.get('credit_status') or 'unknown'}，provider_reported，"
                                           f"session {session_id}）")
                        elif isinstance(parsed["model_usage"], dict) and parsed["model_usage"]:
                            credit_note = "WorkBuddy 返回模型用量明细（modelUsage），未含积分消耗字段"
                        has_usage_data = bool(
                            parsed["tokens_in"] or parsed["tokens_out"] or parsed["cost_usd"] is not None
                            or credits_value is not None or parsed["model_usage"]
                        )
                        if has_usage_data:
                            usage_seen = True
                            unit = "credits" if credits_value is not None else (
                                "usd" if parsed["cost_usd"] is not None else "tokens")
                            yield ProviderEvent(
                                "usage",
                                "WorkBuddy 返回用量",
                                data={
                                    "tokens_in": parsed["tokens_in"],
                                    "tokens_out": parsed["tokens_out"],
                                    "cache_read_input_tokens": parsed["cache_read_input_tokens"],
                                    "cache_creation_input_tokens": parsed["cache_creation_input_tokens"],
                                    "credits": credits_value if credits_value is not None else 0.0,
                                    "credits_reported": credits_value is not None,
                                    "cost_usd": parsed["cost_usd"],
                                    "unit": unit,
                                    "source": "provider_reported",
                                    "is_estimated": False,
                                    "model_usage": parsed["model_usage"],
                                    "session_id": session_id,
                                    "note": credit_note,
                                },
                            )
                        is_failure = bool(parsed["is_error"]) or (subtype and subtype != "success") or bool(parsed["errors"])
                        if is_failure:
                            error_seen = True
                            raw_err = str(evt.get("error") or " | ".join(parsed["errors"]) or result_text)[:600]
                            code = classify_workbuddy_error(raw_err or result_text, is_error=True)
                            yield ProviderEvent(
                                "error",
                                f"WorkBuddy 执行失败（{subtype or 'error'}）: {redact(raw_err)}",
                                data={"code": code, "retryable": code in ("rate_limited", "provider_error", "timeout"),
                                      "auth_required": code == "auth_expired"},
                            )
                        else:
                            yield ProviderEvent("result", result_text[:500] or "WorkBuddy 执行结束",
                                                data={"text": result_text, "session_id": session_id,
                                                      "model_usage": parsed["model_usage"]})
                    else:
                        if cost_info is None:
                            yield ProviderEvent("log", f"WorkBuddy 事件：{etype}", data={"raw_type": etype})
            if was_cancelled(proc):
                yield ProviderEvent("log", "WorkBuddy 回合已取消", data={"cancelled": True})
                return
            if proc.returncode not in (0, None) and not error_seen:
                tail = "\n".join(stderr_tail[-10:])
                yield ProviderEvent(
                    "error",
                    f"codebuddy CLI 退出码 {proc.returncode}: {redact(tail)[-800:]}",
                    data={"code": classify_workbuddy_error(tail) if tail else classify_cli_error(tail),
                          "retryable": True},
                )
                error_seen = True
        except asyncio.TimeoutError:
            yield ProviderEvent("error", f"codebuddy CLI 执行超时（{int(timeout)}s）", data={"code": "timeout", "retryable": True})
            error_seen = True
        finally:
            if proc.returncode is None:
                await kill_process_tree(proc)
            unregister_process(provisional_sid, proc)
            unregister_process(session_id, proc)

        if not error_seen and not result_text:
            if not usage_seen:
                yield ProviderEvent("log", "WorkBuddy 未返回用量信息")
            yield ProviderEvent("result", (last_text or "WorkBuddy 执行结束")[:500],
                                data={"text": last_text or result_text, "session_id": session_id})
