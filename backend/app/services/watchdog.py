"""Execution watchdog with three independent monotonic clocks.

Tiers (seconds) follow QF-110-P01-R1 initial policy and are intentionally
adjustable after experiments:

* S: effort low,    no-progress 45,  first artifact 90,  deadline 180,  8 tools / 3 turns
* M: effort medium, no-progress 90,  first artifact 240, deadline 600,  24 tools / 6 turns
* L: effort high,   no-progress 180, first artifact 480, deadline 1200, 48 tools / 10 turns

Heartbeats, thinking, usage updates and repeated exploration only refresh
activity. Only distinct proven progress refreshes ``lastProgress``; only a
validated non-empty artifact refreshes ``lastArtifact``.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass

TIERS: dict[str, dict] = {
    "S": {"effort": "low", "noProgressSeconds": 45, "firstArtifactSeconds": 90,
          "deadlineSeconds": 180, "maxTools": 8, "maxTurns": 3},
    "M": {"effort": "medium", "noProgressSeconds": 90, "firstArtifactSeconds": 240,
          "deadlineSeconds": 600, "maxTools": 24, "maxTurns": 6},
    "L": {"effort": "high", "noProgressSeconds": 180, "firstArtifactSeconds": 480,
          "deadlineSeconds": 1200, "maxTools": 48, "maxTurns": 10},
}
PROGRESS_KINDS = ("locate", "test_pass", "patch", "evidence", "report")


@dataclass
class GuardTrigger:
    code: str
    reason: str
    message: str
    elapsed: float
    lastProgressAgo: float
    lastArtifactAgo: float | None
    toolCalls: int
    turns: int
    suggestion: str

    def to_dict(self) -> dict:
        return {
            "code": self.code, "reason": self.reason, "message": self.message,
            "elapsedSeconds": round(self.elapsed, 3),
            "lastProgressAgoSeconds": round(self.lastProgressAgo, 3),
            "lastArtifactAgoSeconds": None if self.lastArtifactAgo is None else round(self.lastArtifactAgo, 3),
            "toolCalls": self.toolCalls, "turns": self.turns, "suggestion": self.suggestion,
        }


class GuardStopped(Exception):
    def __init__(self, trigger: dict):
        super().__init__(trigger.get("message"))
        self.trigger = trigger


async def consume_guarded(stream, guard, handle, *, poll_seconds: float = 0.25):
    """Consume a provider stream in ONE task, independently monitor silent time.

    Provider generators may hold asyncio.timeout/task-local state across yields;
    do not call anext from a succession of different tasks.
    """
    waiting_for_provider = True

    async def consume():
        nonlocal waiting_for_provider
        try:
            async for event in stream:
                waiting_for_provider = False
                trigger = await handle(event)
                if trigger:
                    raise GuardStopped(trigger)
                waiting_for_provider = True
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose:
                await aclose()

    worker = asyncio.create_task(consume())
    try:
        while not worker.done():
            await asyncio.wait([worker], timeout=poll_seconds)
            if not worker.done() and waiting_for_provider:
                trigger = guard.check()
                if trigger:
                    raise GuardStopped(trigger)
        await worker
    finally:
        if not worker.done():
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

class Watchdog:
    def __init__(self, tier: str = "S", *, clock=time.monotonic, overrides: dict | None = None,
                 requested_effort: str | None = None, effort_source: str = "tier", require_artifact: bool = True):
        if tier not in TIERS:
            raise ValueError("未知档位")
        self.tier = tier
        self.require_artifact = require_artifact
        self.limits = {**TIERS[tier], **(overrides or {})}
        self.clock = clock
        self.start = clock()
        self.last_activity = self.start
        self.last_progress = self.start
        self.last_artifact: float | None = None
        self._artifact_digests: set[tuple[str, str]] = set()
        self._tool_signature: tuple | None = None
        self._tool_repeat = 0
        self._seen_progress: set[str] = set()
        self.tool_calls = 0
        self.turns = 0
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._extension = 0.0
        self._tool_loop: GuardTrigger | None = None
        self._stream_dropped = False
        self._budget_blocked = False
        self.requested_effort = requested_effort
        self.resolved_effort = self.limits["effort"]
        self.effort_source = effort_source
        self.sent_params: dict = {}
        self.confirmed_params: dict = {}

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def _now(self, now: float | None = None) -> float:
        return self.clock() if now is None else now

    def _shift(self, delta: float) -> None:
        self.start += delta
        self.last_activity += delta
        self.last_progress += delta
        if self.last_artifact is not None:
            self.last_artifact += delta

    def pause(self, now: float | None = None) -> None:
        if self._paused_at is None:
            self._paused_at = self._now(now)

    def resume(self, now: float | None = None) -> None:
        if self._paused_at is not None:
            duration = max(0.0, self._now(now) - self._paused_at)
            self._paused_total += duration
            self._shift(duration)
            self._paused_at = None

    def extend(self, seconds: float, reason: str = "approved_test") -> None:
        """Bounded, explicitly approved extension (e.g. long compile/test phase)."""
        if seconds <= 0:
            return
        self._extension += seconds

    def describe_params(self) -> dict:
        return {
            "tier": self.tier, "requestedEffort": self.requested_effort,
            "resolvedEffort": self.resolved_effort, "effortSource": self.effort_source,
            "sent": dict(self.sent_params), "confirmed": dict(self.confirmed_params),
            "limits": dict(self.limits),
        }

    def touch_activity(self, *, kind: str = "heartbeat", now: float | None = None) -> None:
        self.last_activity = self._now(now)
        if kind == "turn":
            self.turns += 1

    def record_progress(self, kind: str, key: str, now: float | None = None) -> bool:
        """Only distinct, proven progress counts. Duplicate claims are ignored."""
        if kind not in PROGRESS_KINDS or not key:
            return False
        ident = f"{kind}:{key}"
        if ident in self._seen_progress:
            return False
        self._seen_progress.add(ident)
        self.last_progress = self._now(now)
        return True

    def record_artifact(self, path: str, content: str | None, *, now: float | None = None) -> bool:
        """Validated new artifact: non-empty content and not a duplicate write."""
        if not isinstance(path, str) or not path.strip() or not isinstance(content, str) or not content.strip():
            return False
        digest = hashlib.sha256(content.encode("utf8")).hexdigest()
        ident = (path, digest)
        if ident in self._artifact_digests:
            return False
        self._artifact_digests.add(ident)
        self.last_artifact = self._now(now)
        self.last_activity = self.last_artifact
        self.last_progress = self.last_artifact
        return True

    def record_tool(self, tool: str, args_digest: str, result_digest: str, *,
                    now: float | None = None) -> dict:
        """Count a tool call and block the third identical input+result pair."""
        self.tool_calls += 1
        self.last_activity = self._now(now)
        signature = (tool, args_digest, result_digest)
        if signature == self._tool_signature:
            self._tool_repeat += 1
        else:
            self._tool_signature = signature
            self._tool_repeat = 0
        blocked = self._tool_repeat >= 2
        if blocked and self._tool_loop is None:
            now_value = self._now(now)
            self._tool_loop = GuardTrigger(
                code="TOOL_LOOP", reason="identical_tool_repeated",
                message="相同工具输入与结果连续重复两次，已阻止第三次并要求收敛",
                elapsed=now_value - self.start, lastProgressAgo=now_value - self.last_progress,
                lastArtifactAgo=None if self.last_artifact is None else now_value - self.last_artifact,
                toolCalls=self.tool_calls, turns=self.turns,
                suggestion="停止重复探索，直接说明阻塞或提交当前最佳证据",
            )
        if self.tool_calls > self.limits["maxTools"]:
            self._budget_blocked = True
        return {"allowed": not blocked, "repeat": self._tool_repeat, "blocked": blocked,
                "convergenceRequired": blocked}

    def on_stream_disconnected(self, now: float | None = None) -> None:
        self._stream_dropped = True
        self.last_activity = self._now(now)

    def on_budget_blocked(self) -> None:
        self._budget_blocked = True

    def check(self, now: float | None = None) -> dict | None:
        if self.paused:
            return None
        now_value = self._now(now)
        elapsed = now_value - self.start
        progress_ago = now_value - self.last_progress
        artifact_ago = None if self.last_artifact is None else now_value - self.last_artifact

        def trigger(code, reason, message, suggestion):
            return GuardTrigger(code, reason, message, elapsed, progress_ago, artifact_ago,
                                self.tool_calls, self.turns, suggestion).to_dict()

        if self._stream_dropped:
            return trigger("NO_PROGRESS", "stream_disconnected", "执行流已断开且无有效进展",
                           "安全停止并保留已报用量，等待权威结算")
        if self._budget_blocked or self.tool_calls > self.limits["maxTools"] or self.turns > self.limits["maxTurns"]:
            return trigger("BUDGET_BLOCKED", "tool_or_turn_limit", "工具调用或模型轮次达到上限",
                           "保存证据并按预算策略停止或申请新范围")
        if elapsed >= self.limits["deadlineSeconds"] + self._extension:
            return trigger("DEADLINE", "total_deadline", "任务总时限已到",
                           "停止执行，汇总最后有效进展与账目")
        if self.require_artifact and self.last_artifact is None and elapsed >= self.limits["firstArtifactSeconds"]:
            return trigger("NO_ARTIFACT", "first_artifact_overdue", "已过首份有效产物时限仍无有效产物",
                           "停止空转，输出当前证据或明确阻塞原因")
        if progress_ago >= self.limits["noProgressSeconds"]:
            return trigger("NO_PROGRESS", "no_effective_progress", "持续无有效进展达到阈值",
                           "停止执行并记录最后有效步骤、耗时与已报量")
        if self._tool_loop is not None:
            return self._tool_loop.to_dict()
        return None

    def acknowledge_tool_loop(self) -> None:
        self._tool_loop = None

    def snapshot(self, now: float | None = None) -> dict:
        now_value = self._now(now)
        return {
            **self.describe_params(),
            "paused": self.paused,
            "toolCalls": self.tool_calls, "turns": self.turns,
            "elapsedSeconds": round(now_value - self.start, 3),
            "lastActivityAgoSeconds": round(now_value - self.last_activity, 3),
            "lastProgressAgoSeconds": round(now_value - self.last_progress, 3),
            "lastArtifactAgoSeconds": None if self.last_artifact is None else round(now_value - self.last_artifact, 3),
            "artifactCount": len(self._artifact_digests),
            "trigger": self.check(now_value),
        }
