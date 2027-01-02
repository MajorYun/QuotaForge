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
* Local ACP describes supported model IDs, not account entitlements.
  Live balance is unknown and may be recorded manually.
* Task credits are recorded as ``credits`` from the CLI-reported session cost
  when available; when the CLI omits them, they stay unknown (0 + token counts,
  flagged non-estimated) — never fabricated.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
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
    ModelInfo,
    ProviderAdapter,
    ProviderEvent,
    TaskRequest,
)
from .cli_common import (
    cancel_registered,
    delegated_binary,
    delegated_env,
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
            "discover_models": CAP_AVAILABLE,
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

    async def _acp_models(self) -> list[ModelInfo]:
        # Empty, transient stdio session. No prompt, network listener, or client tools.
        with tempfile.TemporaryDirectory(prefix="qf-acp-") as cwd:
            argv = [*self._command(), "--acp", "--acp-transport", "stdio",
                    "--strict-mcp-config", "--no-session-persistence", "--tools", ""]
            proc = await spawn_cli(argv, cwd=cwd, env=self._env(), rpc=True)
            async def drain_stderr():
                while await proc.stderr.read(8192):
                    pass

            drain = asyncio.create_task(drain_stderr())
            try:
                async with asyncio.timeout(25):
                    for rid, method, params in (
                        (1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
                        (2, "session/new", {"cwd": cwd, "mcpServers": []}),
                    ):
                        packet = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
                        proc.stdin.write((json.dumps(packet) + "\n").encode())
                        await proc.stdin.drain()
                        while True:
                            line = await proc.stdout.readline()
                            if not line:
                                raise ValueError("ACP closed")
                            reply = json.loads(line)
                            if "method" in reply:
                                if "id" in reply:
                                    raise ValueError("unexpected ACP request")
                                continue
                            if reply.get("id") == rid:
                                break
                        if reply.get("error"):
                            if classify_workbuddy_error(str(reply["error"])) == "auth_expired":
                                raise PermissionError("auth_expired")
                            raise ValueError("ACP error")
                        result = reply["result"]
                    ids = dict.fromkeys(m["modelId"] for m in result["models"]["availableModels"])
                    if not ids or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", k) for k in ids):
                        raise ValueError("invalid model list")
                    return [ModelInfo(model_key=k, display_name=f"{k} · 本机 ACP", source="cli_acp",
                                      reasoning_levels=[], supports_tools=True,
                                      capabilities=["repo_edit", "code_execution", "chat"]) for k in ids]
            finally:
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
                await kill_process_tree(proc)

    async def discover_models(self) -> list[ModelInfo]:
        try:
            return await self._acp_models()
        except (OSError, ValueError, KeyError, TypeError, TimeoutError) as exc:
            raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value,
                                        "无法读取本机 ACP 模型，请检查登录或用 /model list 核实并手动添加") from exc

    async def get_usage(self, since: Any = None) -> dict:
        raise CapabilityUnavailable(Capability.GET_USAGE.value,
                                    "WorkBuddy CLI 不提供实时积分余额查询；可在官方控制台查看并手动补录")

    @staticmethod
    def _installed_binary():
        versions = Path.home() / ".workbuddy" / "binaries" / "node" / "versions"
        candidates = list(versions.glob("*/node_modules/@tencent-ai/codebuddy-code/bin/codebuddy"))
        return str(max(candidates,key=lambda p:p.stat().st_mtime)) if candidates else None

    def _binary(self) -> str:
        binary = str(self.config.get("cli_path") or "codebuddy")
        if binary == "codebuddy" and not shutil.which(binary):
            return self._installed_binary() or binary
        return binary

    def _command(self, binary: str | None = None) -> list[str]:
        binary = binary or self._binary()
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
        try:
            models = await self._acp_models()
        except PermissionError:
            return ConnectionResult(False, "auth_expired", "请在本机 CodeBuddy 执行 /login", details)
        except (OSError, ValueError, KeyError, TypeError, TimeoutError):
            return ConnectionResult(False, "unknown", "CLI 已安装，无法读取本机 ACP 会话", details)
        details["model_count"] = len(models)
        return ConnectionResult(True, "available",
                                f"本机 ACP 可连接（{len(models)} 个模型）；未验证云端调用权限，余额未知", details)

    async def cancel_task(self, session_id: str) -> bool:
        return await cancel_registered(session_id)

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._run(request, resume=True)

    def _effective_effort(self, req: TaskRequest) -> str:
        """Resolved effort from the engine wins; otherwise legacy provider/role order."""
        if isinstance(req.extra, dict) and "effective_effort" in req.extra:
            value = req.extra.get("effective_effort")
            return str(value).strip().lower() if value else ""
        return str(self.config.get("effort") or req.reasoning_level or "").strip().lower()

    def _build_argv(self, req: TaskRequest, resume: bool, command: list[str] | None = None) -> list[str]:
        model = req.model_key or str(self.config.get("default_model") or "")
        delegated = req.context.get("_delegated_cli_roots") is not None
        perm = "plan" if delegated else str(self.config.get("permission_mode") or "auto")
        if perm not in ALLOWED_PERMISSION_MODES:
            perm = "auto"
        tools = ["Read", "Glob", "Grep"] if "read_files" in req.role_allowed_tools else []
        if (req.mode == "execute" and req.role_permissions.get("edit_files") is True
                and {"write_files", "write_docs", "write_tests", "write_assets"}.intersection(req.role_allowed_tools)):
            tools.extend(["Edit", "Write"])
        if req.mode == "execute" and req.role_permissions.get("run_commands") is True and "run_commands" in req.role_allowed_tools:
            tools.append("Bash")
        argv = [*(command or self._command()), "-p", "--output-format", "stream-json", "--strict-mcp-config",
                "--tools", "" if delegated else ",".join(tools)]
        if not delegated and resume and req.session_id:
            argv += ["-r", req.session_id]
        if model:
            argv += ["--model", model]
        # optional reasoning effort (CLI supports minimal/low/medium/high/xhigh/max)
        effort = self._effective_effort(req)
        if effort in ("minimal", "low", "medium", "high", "xhigh", "max"):
            argv += ["--effort", effort]
        argv += ["--permission-mode", perm]
        if req.system_prompt:
            argv += ["--append-system-prompt", req.system_prompt]
        if not delegated and req.context.get("mcp_config"):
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
        roots = req.context.get("_delegated_cli_roots")
        command = None
        if roots is not None:
            try:
                try:
                    binary = delegated_binary("codebuddy",roots)
                except FileNotFoundError:
                    binary = delegated_binary(self._installed_binary() or "codebuddy",roots)
                command = [delegated_binary(arg,roots,executable=i==0) for i,arg in enumerate(self._command(binary))]
                if Path(command[0]).suffix.lower() in (".cmd",".bat",".ps1"):
                    raise PermissionError("受限执行要求官方 Node 或 CLI 启动器")
            except (OSError,ValueError):
                yield ProviderEvent("error","受限执行需要项目目录之外的官方 CodeBuddy CLI",data={"code":"unavailable"})
                return
        else:
            binary = self._binary()
            if shutil.which(binary) is None and not Path(binary).exists():
                yield ProviderEvent("error", "未找到 codebuddy CLI，无法执行任务", data={"code":"unavailable"})
                return
        if req.mode == "execute" and not req.worktree_path:
            yield ProviderEvent("error", "缺少隔离工作目录（worktree）", data={"code": "config_error"})
            return
        cwd = req.worktree_path or req.project_path or str(Path.home())
        argv = self._build_argv(req,resume,command)
        timeout = float(req.extra.get("timeout_seconds") or self.config.get("timeout_seconds") or get_settings().provider_timeout_seconds)
        provisional_sid = req.session_id or f"wb-{req.run_id}"
        yield ProviderEvent("session", message="WorkBuddy CLI 会话启动", data={"session_id": provisional_sid})
        yield ProviderEvent("params", message="WorkBuddy 推理参数",
                            data={"effort": self._effective_effort(req) or None,
                                  "sent": bool(self._effective_effort(req)),
                                  "confirmed": None,
                                  "argvFlags": [a for a in argv if a == "--effort" or a in ("minimal", "low", "medium", "high", "xhigh", "max")][:2]})
        try:
            env = self._env()
            proc = await spawn_cli(argv,cwd=cwd,env=delegated_env(env,roots) if roots is not None else env)
        except (FileNotFoundError, OSError) as exc:
            yield ProviderEvent("error", f"无法启动 codebuddy CLI: {exc}", data={"code": "unavailable"})
            return
        register_process(provisional_sid, proc)
        session_id = provisional_sid
        last_text = ""
        result_text = ""
        result_seen = False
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
                                text = str(block["text"])
                                if roots is None:
                                    last_text = text
                                # A delegated progress message is informational only;
                                # do not store an unbounded second copy of its payload.
                                visible = text if roots is None else text[:4000]
                                yield ProviderEvent("message", text[:4000], data={"text": visible})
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
                        result_seen = True
                        # Only the official terminal result field is an artifact.
                        # Delegated tasks must not silently promote assistant dialogue,
                        # tool controls, or thinking into final content.
                        final_value = evt.get("result")
                        result_text = (final_value if isinstance(final_value, str) else "") if roots is not None else str(final_value or last_text or "")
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
                        elif roots is not None and not result_text.strip():
                            error_seen = True
                            yield ProviderEvent("error", "WorkBuddy 最终事件未提供独立文本交付",
                                                data={"code": "delivery_final_missing", "retryable": False})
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

        if roots is not None and not error_seen and not result_seen:
            yield ProviderEvent("error", "WorkBuddy 未返回最终交付事件",
                                data={"code": "delivery_final_missing", "retryable": False})
        elif roots is None and not error_seen and not result_text:
            if not usage_seen:
                yield ProviderEvent("log", "WorkBuddy 未返回用量信息")
            yield ProviderEvent("result", (last_text or "WorkBuddy 执行结束")[:500],
                                data={"text": last_text or result_text, "session_id": session_id})
