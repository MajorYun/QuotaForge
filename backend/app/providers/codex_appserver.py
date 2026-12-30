"""Persistent JSON-RPC client for the official Codex App Server.

``codex app-server`` speaks newline-delimited JSON-RPC over stdio. The protocol
definitions in this module follow the installed version's own schema
(``codex app-server generate-json-schema``):

- ``initialize`` -> ``initialized``
- requests: ``account/rateLimits/read``, ``account/read``, ``model/list``,
  ``thread/start``, ``thread/resume``, ``turn/start``, ``turn/interrupt``
- notifications: ``account/rateLimits/updated``, ``turn/started``,
  ``turn/completed``, ``item/started`` / ``item/completed``,
  ``item/agentMessage/delta``, ``thread/tokenUsage/updated``, ``error``
- server -> client requests: ``item/commandExecution/requestApproval``,
  ``item/fileChange/requestApproval``, ``item/permissions/requestApproval``

Two modes are supported:

``AppServerSession``
    A single owned process (one account, one CODEX_HOME) used for long-lived
    quota reads / subscription events. Requests carry numeric ``id``.
``AppServerHost``
    A process pool whose client request ids are string namespaced
    (``"<token>:<n>"``) so many concurrent run streams can share one process
    safely. Run streams are addressed through a string token (task run id)
    without leading zeros, e.g. ``"r7"``.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from typing import Any, AsyncIterator, Awaitable, Callable

from ..config import get_settings
from ..secrets_store import redact, redact_obj
from .cli_common import kill_process_tree, spawn_cli

# Methods that may be answered by QuotaForge instead of a human operator.
APPROVAL_METHODS = {
    "item/commandExecution/requestApproval": "command",
    "item/fileChange/requestApproval": "fileChange",
    "item/permissions/requestApproval": "permissions",
}


def classify_appserver_error(message: str, codex_error_info: Any = None) -> str:
    """Map a Codex TurnError to the engine's error vocabulary."""
    info = codex_error_info
    if isinstance(info, dict):
        # tagged enum: {"httpConnectionFailed": {...}} / {"responseStreamConnectionFailed": {...}}
        info = next(iter(info.keys()), "other")
    info = str(info or "")
    low = (message or "").lower()
    joined = f"{info} {low}".lower()
    if any(k in joined for k in ("usagelimitexceeded", "apikeyspendlimitexceeded", "projectspendlimitexceeded",
                                 "organizationspendlimitexceeded", "gatewayspendlimitexceeded",
                                 "usage limit", "quota", "insufficient", "credits depleted",
                                 "spend limit", "credit balance")):
        return "quota_exceeded"
    if "ratelimitexceeded" in joined or "rate limit" in joined or "too many requests" in joined \
            or " 429" in joined or "(429" in joined:
        return "rate_limited"
    if any(k in joined for k in ("unauthorized", "not logged in", "login required",
                                 "authentication failed", "invalid api key", " 401", "(401")):
        return "auth_expired"
    if any(k in joined for k in ("contextwindowexceeded", "context window", "context length")):
        return "context_exceeded"
    if any(k in joined for k in ("timed out", "timeout")):
        return "timeout"
    return "provider_error"


def _extract_approval(method: str, params: dict) -> dict:
    """Normalise the three approval request payloads into a compact record."""
    if method == "item/commandExecution/requestApproval":
        return {
            "kind": "command",
            "item_id": params.get("itemId"),
            "thread_id": params.get("threadId"),
            "turn_id": params.get("turnId"),
            "command": params.get("command"),
            "cwd": params.get("cwd"),
            "reason": params.get("reason"),
            "approval_id": params.get("approvalId"),
            "network": params.get("networkApprovalContext"),
        }
    if method == "item/fileChange/requestApproval":
        return {
            "kind": "file_change",
            "item_id": params.get("itemId"),
            "thread_id": params.get("threadId"),
            "turn_id": params.get("turnId"),
            "reason": params.get("reason"),
            "grant_root": params.get("grantRoot"),
        }
    if method == "item/permissions/requestApproval":
        return {
            "kind": "permissions",
            "item_id": params.get("itemId"),
            "thread_id": params.get("threadId"),
            "turn_id": params.get("turnId"),
            "permissions": params.get("permissions"),
            "reason": params.get("reason"),
        }
    return {"kind": method}


class _RpcProcess:
    """One ``codex app-server`` child process with request/response routing."""

    def __init__(self, argv: list[str], cwd: str, env: dict[str, str]) -> None:
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.proc: asyncio.subprocess.Process | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._next = 0
        self._read_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._notification_handlers: list[Callable[[dict], Any]] = []
        self._server_request_handler: Callable[[Any, str, dict], Awaitable[Any]] | None = None
        self.closed = False
        self.stderr_tail: list[str] = []
        self._write_lock = asyncio.Lock()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and not self.closed

    def on_notification(self, handler: Callable[[dict], Any]) -> None:
        self._notification_handlers.append(handler)

    def on_server_request(self, handler: Callable[[Any, str, dict], Awaitable[Any]]) -> None:
        self._server_request_handler = handler

    async def start(self) -> None:
        self.proc = await spawn_cli(self.argv, cwd=self.cwd, env=self.env, rpc=True)
        self._read_task = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())

    async def _stderr_loop(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            raw = await self.proc.stderr.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line:
                self.stderr_tail.append(redact(line)[:500])
                if len(self.stderr_tail) > 30:
                    self.stderr_tail.pop(0)

    async def _read_loop(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                raw = await self.proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self.stderr_tail.append(redact(line)[:300])
                    continue
                await self._dispatch(msg)
        finally:
            self._fail_pending("codex app-server 连接已关闭")

    def _fail_pending(self, reason: str) -> None:
        self.closed = True
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError(reason))
        self._pending.clear()

    async def _dispatch(self, msg: dict) -> None:
        has_id = "id" in msg
        method = msg.get("method")
        if method and has_id:
            # server -> client request (approvals etc.)
            asyncio.create_task(self._handle_server_request(msg))
            return
        if method:
            for handler in list(self._notification_handlers):
                try:
                    result = handler(msg)
                    if asyncio.iscoroutine(result):
                        asyncio.create_task(result)
                except Exception:  # a listener must never break the reader
                    pass
            return
        if has_id and ("result" in msg or "error" in msg):
            fut = self._pending.pop(str(msg.get("id")), None)
            if fut is not None and not fut.done():
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    fut.set_exception(RuntimeError(f"{err.get('message', 'JSON-RPC 错误')} (code {err.get('code')})"))
                else:
                    fut.set_result(msg.get("result"))

    async def _handle_server_request(self, msg: dict) -> None:
        rid = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}
        handler = self._server_request_handler
        if handler is None:
            await self._send({"id": rid, "error": {"code": -32601, "message": f"QuotaForge 不处理 {method}"}})
            return
        try:
            result = await handler(rid, method, params)
        except Exception as exc:  # pragma: no cover - defensive
            result = None
            await self._send({"id": rid, "error": {"code": -32603, "message": redact(str(exc))[:300]}})
            return
        await self._send({"id": rid, "result": result})

    async def _send(self, payload: dict) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise ConnectionError("codex app-server 未启动")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(data)
            await self.proc.stdin.drain()

    def new_id(self) -> str:
        self._next += 1
        return f"qf-{self._next}"

    async def request(self, method: str, params: dict, timeout: float = 60.0) -> Any:
        if not self.alive and method != "initialize":
            raise ConnectionError("codex app-server 进程不可用")
        rid = self.new_id()
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send({"id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(rid, None)

    async def notify(self, method: str, params: dict) -> None:
        await self._send({"method": method, "params": params})

    async def close(self) -> None:
        self.closed = True
        self._fail_pending("codex app-server 已关闭")
        if self.proc is not None and self.proc.returncode is None:
            try:
                if self.proc.stdin is not None:
                    self.proc.stdin.close()
            except Exception:
                pass
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=2.0)
            except Exception:
                await kill_process_tree(self.proc)
        for task in (self._read_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
        self._read_task = self._stderr_task = None


class AppServerSession:
    """One persistent app-server connection bound to a single account config."""

    def __init__(self, binary: str, cwd: str, env: dict[str, str]) -> None:
        self._proc = _RpcProcess([binary, "app-server"], cwd, env)
        self._lock = asyncio.Lock()
        self.initialized = False
        self.user_agent = ""
        self.codex_home = ""
        self._limits: dict[str, Any] = {}
        self._limit_listeners: list[Callable[[dict], Any]] = []

    def on_rate_limits(self, listener: Callable[[dict], Any]) -> None:
        self._limit_listeners.append(listener)

    async def ensure_started(self) -> None:
        async with self._lock:
            if self.initialized and self._proc.alive:
                return
            if self._proc.proc is not None:
                await self._proc.close()
                self._proc = _RpcProcess(self._proc.argv, self._proc.cwd, self._proc.env)
            self._proc.on_notification(self._on_notification)
            await self._proc.start()
            result = await self._proc.request("initialize", {
                "clientInfo": {"name": "quotaforge", "title": "QuotaForge", "version": get_settings().version},
            }, timeout=30)
            self.user_agent = str((result or {}).get("userAgent") or "")
            self.codex_home = str((result or {}).get("codexHome") or "")
            await self._proc.notify("initialized", {})
            self.initialized = True

    def _on_notification(self, msg: dict) -> None:
        if msg.get("method") == "account/rateLimits/updated":
            params = msg.get("params") or {}
            update = params.get("rateLimits")
            if isinstance(update, dict):
                self._limits = _merge_rate_limits(self._limits, update)
                for listener in list(self._limit_listeners):
                    try:
                        result = listener(dict(self._limits))
                        if asyncio.iscoroutine(result):
                            asyncio.create_task(result)
                    except Exception:
                        pass

    async def read_rate_limits(self) -> dict:
        await self.ensure_started()
        result = await self._proc.request("account/rateLimits/read", {}, timeout=30)
        self._limits = dict(result or {})
        return self._limits

    async def read_account(self) -> dict:
        await self.ensure_started()
        return dict(await self._proc.request("account/read", {}, timeout=30) or {})

    async def list_models(self) -> list[dict]:
        await self.ensure_started()
        out: list[dict] = []
        cursor: Any = None
        for _ in range(10):
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = await self._proc.request("model/list", params, timeout=30) or {}
            out.extend(result.get("data") or [])
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return out

    async def close(self) -> None:
        await self._proc.close()
        self.initialized = False


def _deep_merge(base: dict, patch: dict) -> dict:
    """Deep-merge dicts; None in ``patch`` never clears an existing value."""
    out = dict(base)
    for key, value in (patch or {}).items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _merge_rate_limits(previous: dict, update: dict) -> dict:
    """Merge a sparse ``account/rateLimits/updated`` notification.

    The official schema states null/absent nullable metadata does not clear a
    previously observed value; windows (primary/secondary/credits) are replaced
    when present, other fields keep their previous or newly observed value.
    """
    merged = dict(previous or {})
    for key, value in (update or {}).items():
        if value is None:
            continue
        if key in ("rateLimits", "rateLimitsByLimitId") and isinstance(value, dict):
            merged[key] = _deep_merge(merged.get(key) or {}, value)
        else:
            merged[key] = value
    # keep the top-level snapshot pointing at the codex (default) limit
    by_id = merged.get("rateLimitsByLimitId") or {}
    if isinstance(by_id, dict) and by_id:
        default = by_id.get("codex") or next(iter(by_id.values()))
        if isinstance(default, dict):
            merged["rateLimits"] = default
    return merged


# ---------------------------------------------------------------------------
# rate-limit normalisation
# ---------------------------------------------------------------------------
def _window_dict(window: Any, kind: str) -> dict | None:
    if not isinstance(window, dict):
        return None
    used = window.get("usedPercent")
    used_num = float(used) if used is not None else None
    remaining = max(0.0, 100.0 - used_num) if used_num is not None else None
    minutes = window.get("windowDurationMins")
    resets = window.get("resetsAt")
    return {
        "kind": kind,
        "used_percent": used_num,
        "remaining_percent": remaining,
        "window_minutes": minutes,
        "resets_at": resets,
    }


def normalize_rate_limits(result: dict) -> dict:
    """Turn ``account/rateLimits/read`` (or a merged update) into a public model."""
    result = result or {}
    by_id = result.get("rateLimitsByLimitId") if isinstance(result.get("rateLimitsByLimitId"), dict) else {}
    snapshots: list[dict] = []
    seen: set[str] = set()
    for limit_id, snap in by_id.items():
        if not isinstance(snap, dict):
            continue
        snap = dict(snap)
        snap.setdefault("limitId", limit_id)
        snapshots.append(snap)
        seen.add(str(snap.get("limitId")))
    primary = result.get("rateLimits")
    if isinstance(primary, dict):
        pid = str(primary.get("limitId") or "codex")
        if pid not in seen:
            snap = dict(primary)
            snap.setdefault("limitId", pid)
            snapshots.append(snap)
    if not snapshots:
        return {"available": False, "windows": [], "snapshots": [], "plan_type": None, "reached": None,
                "credits": None, "reset_credits_available": None, "reset_credits": [],
                "ordinary_usage_allowed": None, "raw_limit_ids": []}

    windows: list[dict] = []
    for snap in snapshots:
        limit_id = str(snap.get("limitId") or "codex")
        label_base = snap.get("limitName") or limit_id
        for kind in ("primary", "secondary"):
            w = _window_dict(snap.get(kind), kind)
            if w is None:
                continue
            if w["window_minutes"] is not None:
                if w["window_minutes"] < 1440:
                    w["label"] = f"{w['window_minutes'] // 60}小时窗口" if w["window_minutes"] % 60 == 0 \
                        else f"{w['window_minutes']}分钟窗口"
                elif w["window_minutes"] < 10080:
                    w["label"] = f"{w['window_minutes'] // 1440}天窗口"
                else:
                    w["label"] = f"{w['window_minutes'] // 1440}天窗口"
            else:
                w["label"] = "额度窗口"
            w["limit_id"] = limit_id
            w["label"] = f"{label_base} · {w['label']}" if label_id_is_custom(limit_id) else w["label"]
            windows.append(w)
        individual = snap.get("individualLimit")
        if isinstance(individual, dict) and individual.get("limit") != "unlimited":
            windows.append({
                "kind": "spend_control",
                "label": "消费控制上限",
                "used_percent": None,
                "remaining_percent": individual.get("remainingPercent"),
                "window_minutes": None,
                "resets_at": individual.get("resetsAt"),
                "limit_id": limit_id,
                "used": individual.get("used"),
                "limit": individual.get("limit"),
                "unit": individual.get("unit") or "credit",
            })

    first = snapshots[0]
    first_raw = snapshots[0]  # raw window snapshot (snapshots entries are detached dicts)
    credits = None
    if isinstance(first.get("credits"), dict):
        c = first["credits"]
        credits = {"has_credits": bool(c.get("hasCredits")), "unlimited": bool(c.get("unlimited")),
                   "balance": c.get("balance")}
    reset_summary = result.get("rateLimitResetCredits") if isinstance(result.get("rateLimitResetCredits"), dict) else {}
    raw_reset = reset_summary.get("credits") if isinstance(reset_summary.get("credits"), list) else []
    reset_credits = []
    for item in raw_reset[:20]:
        if isinstance(item, dict):
            reset_credits.append({
                "id": item.get("id"),
                "title": item.get("title"),
                "description": item.get("description"),
                "granted_at": item.get("grantedAt"),
                "expires_at": item.get("expiresAt"),
                "status": item.get("status"),
                "reset_type": item.get("resetType"),
            })
    windows.sort(key=lambda w: (w["window_minutes"] if w["window_minutes"] is not None else 1 << 30))
    return {
        "available": True,
        "windows": windows,
        "snapshots": snapshots,
        "plan_type": first.get("planType"),
        "reached": first.get("rateLimitReachedType"),
        "spend_control_reached": first.get("spendControlReached"),
        "credits": credits,
        "reset_credits_available": reset_summary.get("availableCount") if reset_summary else None,
        "reset_credits": reset_credits,
        "ordinary_usage_allowed": result.get("ordinaryUsageAllowed"),
        "raw_limit_ids": sorted({str(s.get("limitId")) for s in snapshots if s.get("limitId")}),
        # raw payload retained so sparse ``account/rateLimits/updated``
        # notifications merge onto the original snapshot shape
        "raw": {
            "rateLimits": first_raw,
            "rateLimitsByLimitId": result.get("rateLimitsByLimitId"),
            "ordinaryUsageAllowed": result.get("ordinaryUsageAllowed"),
            "rateLimitResetCredits": result.get("rateLimitResetCredits"),
        },
    }


def label_id_is_custom(limit_id: str) -> bool:
    return bool(limit_id) and limit_id not in ("codex", "unknown")


# ---------------------------------------------------------------------------
# process pool for concurrent run streams
# ---------------------------------------------------------------------------
class AppServerHost:
    """Shared app-server process pool with namespaced request ids.

    ``token`` is an opaque string without leading zeros (the engine passes
    ``f"r{run_id}"``). A run stream registers before sending any request that
    emits notifications, so events arriving with that thread/turn id can be
    routed back to the exact stream.
    """

    def __init__(self, binary: str, cwd: str, env_factory: Callable[[Exception | None], dict[str, str]],
                 max_processes: int = 2) -> None:
        self._binary = binary
        self._cwd = cwd
        self._env_factory = env_factory
        self._max_processes = max(1, int(max_processes))
        self._slots: list[_Slot] = []
        self._rr = 0
        self._lock = asyncio.Lock()
        self._pending_rate_listeners: list[Callable[[dict], Any]] = []

    async def _ensure_slot(self) -> "_Slot":
        async with self._lock:
            # clean up dead slots first
            self._slots = [s for s in self._slots if s.proc.alive]
            if len(self._slots) < self._max_processes:
                slot = _Slot(self._binary, self._cwd, self._env_factory)
                for listener in self._pending_rate_listeners:
                    slot.add_rate_listener(listener)
                await slot.start()
                self._slots.append(slot)
            self._rr = (self._rr + 1) % len(self._slots)
            return self._slots[self._rr]

    async def open_stream(self, token: str) -> "RunClient":
        slot = await self._ensure_slot()
        return RunClient(slot, token)

    async def list_models(self) -> list[dict]:
        slot = await self._ensure_slot()
        out: list[dict] = []
        cursor: Any = None
        for _ in range(10):
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = await slot.request("model/list", params, timeout=30) or {}
            out.extend(result.get("data") or [])
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return out

    async def read_rate_limits(self) -> dict:
        slot = await self._ensure_slot()
        return dict(await slot.request("account/rateLimits/read", {}, timeout=30) or {})

    async def read_rate_limits_with_id(self) -> tuple[dict, str]:
        """Read rate limits and report which pooled slot ('<slot index>') answered.

        The slot index lets callers find the slot that will emit
        ``account/rateLimits/updated`` for this account and attach a listener.
        """
        async with self._lock:
            self._slots = [s for s in self._slots if s.proc.alive]
            if len(self._slots) < self._max_processes:
                slot = _Slot(self._binary, self._cwd, self._env_factory)
                await slot.start()
                self._slots.append(slot)
            idx = self._rr % len(self._slots) if self._slots else 0
            target = self._slots[idx]
        result = await target.request("account/rateLimits/read", {}, timeout=30) or {}
        return dict(result), str(idx)

    async def _ensure_live_slots(self) -> None:
        """Start a slot if none is alive so ``self._slots`` is non-empty."""
        async with self._lock:
            self._slots = [s for s in self._slots if s.proc.alive]
            if not self._slots:
                slot = _Slot(self._binary, self._cwd, self._env_factory)
                for listener in self._pending_rate_listeners:
                    slot.add_rate_listener(listener)
                await slot.start()
                self._slots.append(slot)

    def add_rate_listener(self, listener: Callable[[dict], Any], slot_id: str | None = None) -> None:
        """Attach a rate-limit push listener to one slot (or all current/future slots).

        Slots are pruned when their process dies, so a slot id is resolved against
        the current live list; callers that need a stable binding pass ``slot_id``
        from ``read_rate_limits_with_id`` right after the read.
        """
        if slot_id is None:
            self._pending_rate_listeners.append(listener)
            for s in self._slots:
                s.add_rate_listener(listener)
            return
        self.add_rate_listener_for_slot(listener, slot_id)

    def add_rate_listener_for_slot(self, listener: Callable[[dict], Any], slot_id: str) -> None:
        try:
            idx = int(slot_id)
        except (TypeError, ValueError):
            return
        if 0 <= idx < len(self._slots):
            self._slots[idx].add_rate_listener(listener)

    async def read_account(self) -> dict:
        slot = await self._ensure_slot()
        return dict(await slot.request("account/read", {}, timeout=30) or {})

    async def close(self) -> None:
        for slot in list(self._slots):
            await slot.close()
        self._slots.clear()


class _Slot:
    def __init__(self, binary: str, cwd: str, env_factory: Callable[[Exception | None], dict[str, str]]) -> None:
        self._binary = binary
        self._cwd = cwd
        self._env_factory = env_factory
        self.proc = _RpcProcess([binary, "app-server"], cwd, env_factory(None))
        self._next = 0
        self._pending: dict[str, asyncio.Future] = {}
        self._streams: dict[str, "RunClient"] = {}
        self._notify_handlers: list[Callable[[dict], Any]] = []
        self._rate_listeners: list[Callable[[dict], Any]] = []
        self._started = False

    def add_rate_listener(self, listener: Callable[[dict], Any]) -> None:
        """Register a callback for server-initiated ``account/rateLimits/updated`` pushes."""
        if listener not in self._rate_listeners:
            self._rate_listeners.append(listener)

    async def start(self) -> None:
        self.proc.on_notification(self._on_notification)
        self.proc.on_server_request(self._on_server_request)
        await self.proc.start()
        result = await self.proc.request("initialize", {
            "clientInfo": {"name": "quotaforge", "title": "QuotaForge", "version": get_settings().version},
        }, timeout=30)
        self.user_agent = str((result or {}).get("userAgent") or "")
        await self.proc.notify("initialized", {})
        self._started = True

    def register(self, token: str, stream: "RunClient") -> None:
        self._streams[token] = stream

    def unregister(self, token: str) -> None:
        self._streams.pop(token, None)

    def _stream_for(self, params: dict) -> "RunClient | None":
        if not isinstance(params, dict):
            return None
        for key in ("threadId", "turnId"):
            value = params.get(key)
            if not isinstance(value, str):
                continue
            for stream in self._streams.values():
                if value in (stream.thread_id, stream.turn_id) and value:
                    return stream
        return None

    def _on_notification(self, msg: dict) -> None:
        params = msg.get("params") or {}
        if msg.get("method") == "account/rateLimits/updated" and self._rate_listeners:
            for listener in list(self._rate_listeners):
                try:
                    result = listener(msg)
                    if asyncio.iscoroutine(result):
                        asyncio.create_task(result)
                except Exception:
                    pass
        stream = self._stream_for(params)
        if stream is not None:
            stream.push_event(msg)
            return
        for handler in list(self._notify_handlers):
            try:
                result = handler(msg)
                if asyncio.iscoroutine(result):
                    asyncio.create_task(result)
            except Exception:
                pass

    async def _on_server_request(self, rid: Any, method: str, params: dict) -> Any:
        approval = _extract_approval(method, params)
        stream = self._stream_for(params)
        handler = stream.approval_handler if stream is not None else None
        if handler is None:
            # Fail closed: never auto-approve. The turn will receive a denial.
            if method == "item/commandExecution/requestApproval":
                return {"decision": "decline"}
            if method == "item/fileChange/requestApproval":
                return {"decision": "decline"}
            if method == "item/permissions/requestApproval":
                return {"permissions": {}, "scope": "turn"}
            return None
        try:
            decision = handler(approval)
            if asyncio.iscoroutine(decision):
                decision = await decision
        except Exception:
            decision = None
        if method == "item/commandExecution/requestApproval":
            return {"decision": decision if decision in ("accept", "decline", "cancel") else "decline"}
        if method == "item/fileChange/requestApproval":
            return {"decision": decision if decision in ("accept", "decline", "cancel") else "decline"}
        if method == "item/permissions/requestApproval":
            if isinstance(decision, dict):
                return decision
            return {"permissions": {}, "scope": "turn"}
        return None

    async def request(self, method: str, params: dict, timeout: float = 60.0) -> Any:
        self._next += 1
        rid = f"qf:{self._next}"
        return await self._send_request(rid, method, params, timeout)

    async def _send_request(self, rid: str, method: str, params: dict, timeout: float) -> Any:
        if not self.proc.alive:
            raise ConnectionError("codex app-server 进程不可用")
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self.proc._pending[rid] = fut  # share the reader's resolution table
        try:
            await self.proc._send({"id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(rid, None)
            self.proc._pending.pop(rid, None)

    async def close(self) -> None:
        await self.proc.close()


# active app-server run streams keyed by session id (thread id) for cancellation
_ACTIVE_RUNS: dict[str, "RunClient"] = {}


class RunClient:
    """Per-run stream over a pooled slot: request ids are ``<token>:<n>``."""

    def __init__(self, slot: _Slot, token: str) -> None:
        self._slot = slot
        self.token = token
        self.thread_id: str | None = None
        self.turn_id: str | None = None
        self.cancel_requested = False
        self.approval_handler: Callable[[dict], Any] | None = None
        self._queue: asyncio.Queue[dict] = asyncio.Queue()
        self._next = 0
        self._closed = False
        slot.register(token, self)

    def push_event(self, msg: dict) -> None:
        self._queue.put_nowait(msg)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._slot.unregister(self.token)
        self._queue.put_nowait({"__closed__": True})

    async def request(self, method: str, params: dict, timeout: float = 60.0) -> Any:
        self._next += 1
        rid = f"{self.token}:{self._next}"
        return await self._slot._send_request(rid, method, params, timeout)

    async def events(self, timeout: float | None = None) -> AsyncIterator[dict]:
        while True:
            try:
                if timeout is None:
                    item = await self._queue.get()
                else:
                    item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
            except asyncio.TimeoutError:
                yield {"__timeout__": True}
                continue
            if item.get("__closed__"):
                return
            yield item
