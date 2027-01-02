"""QuotaForge orchestration engine: DAG scheduler, worktree runs, tests, audit, merge.

The scheduler loop is a plain asyncio program (no LLM polling). Models are only
invoked for task execution, audit and (optionally) planning.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from . import git_ops
from ..command_guard import ALLOWED_BINARIES, run_verify_command, parse_command, CommandResult
from ..events import EventBus
from ..models import (
    Account,
    Approval,
    Artifact,
    Evidence,
    ModelRecord,
    Plan,
    Project,
    Provider,
    Reservation,
    Role,
    RunSnapshot,
    SessionBinding,
    Task,
    TaskEvent,
    TaskRun,
    Team,
    UsageRecord,
)
from ..providers.base import CapabilityUnavailable, ProviderError, TaskRequest
from ..providers.registry import build_adapter
from ..secrets_store import redact, redact_obj
from ..serializers import (
    account_to_dict,
    artifact_to_dict,
    event_to_dict,
    run_to_dict,
    task_to_dict,
    usage_to_dict,
)
from . import budget as budget_service
from . import audit_diagnostics, context_pack, effort, review, sessions, tools as tools_service, watchdog
from . import mcp_service, quota_model, quota_service, runtime
from .usage_calc import aggregate_usage, compute_account_quota
from .worktree import (
    artifact_kind,
    deliverables_satisfied,
    find_violations,
    paths_overlap,
    path_allowed,
)
from ..utils import clip, iso, utcnow

logger = logging.getLogger("quotaforge.engine")

# Error codes produced by ``_budget_block`` (task/account budget pause, never official quota).
_BUDGET_CODES = ("budget_exhausted", "account_budget_exhausted")


class EngineError(RuntimeError):
    def __init__(self, message: str, code: str = "engine_error", http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def parse_audit_verdict(text: str | None, *, strict=False) -> dict | None:
    if not isinstance(text, str) or len(text) > 65536:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    import json

    try:
        if strict:
            # Released/auto-reviewed tasks need a single genuine final
            # object; never fish a verdict out of reasoning or tool markup.
            from .delivery_protocol import no_protocol, unique_object
            from ..providers.base import ProviderError
            try:
                no_protocol(text)
                data = json.loads(text, object_pairs_hook=unique_object)
            except ProviderError:
                return None
        else:
            data = json.loads(text[start:end+1])
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").lower()
    if verdict not in ("pass", "rework"):
        return None
    issues: list[dict] = []
    if not isinstance(data.get("issues", []), list):
        return None
    if strict and (set(data) != {"verdict","summary","issues"} or not isinstance(data.get("summary"), str)
                   or any(not isinstance(i, dict) or i.get("severity") not in ("critical","major","minor")
                          for i in data["issues"])):
        return None
    for it in data.get("issues", []):
        if isinstance(it, dict):
            sev = str(it.get("severity") or "minor").strip().lower()
            if sev not in ("critical", "major", "minor"):
                sev = "minor"
            issues.append({"severity": sev, "file": str(it.get("file") or ""),
                           "message": str(it.get("message") or ""), "advice": str(it.get("advice") or "")})
        else:
            issues.append({"severity": "minor", "file": "", "message": str(it)})
    if any(i["severity"] in ("critical", "major") for i in issues):
        verdict = "rework"
    return {"verdict": verdict, "summary": str(data.get("summary") or ""), "issues": issues}


def audit_feedback_items(verdict: dict) -> list[str]:
    items = []
    for issue in verdict.get("issues") or []:
        if issue.get("severity") in ("critical", "major"):
            items.append(f"[审计 {issue['severity']}] {issue.get('file') or ''}: {issue.get('message') or ''}".strip())
    if not items and verdict.get("summary"):
        items.append(f"[审计意见] {verdict['summary']}")
    return items or ["[审计] 审计结论为需要返工"]


def sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


class Engine:
    def __init__(self, session_factory, settings, bus: EventBus) -> None:
        self.sf = session_factory
        self.settings = settings
        self.bus = bus
        self._active: dict[int, asyncio.Task] = {}
        self._control: dict[int, str] = {}
        self.ceo_routine_leases: dict = {}
        self._loop_task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._mutex = asyncio.Lock()
        self._stopping = False
        self._dispatch_frozen = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        await self.recover()
        self._stop.clear()
        self._stopping = False
        self._dispatch_frozen = False
        self._loop_task = asyncio.create_task(self._loop(), name="qf-scheduler-loop")

    async def freeze_dispatch(self) -> None:
        """Block new task dispatch without killing the scheduler loop (cancellable drain)."""
        self._dispatch_frozen = True
        self._wake.set()

    def unfreeze_dispatch(self) -> None:
        self._dispatch_frozen = False
        self._wake.set()

    def dispatch_frozen(self) -> bool:
        return bool(self._dispatch_frozen or self._stop.is_set())

    async def stop_active_for_shutdown(self, timeout: float = 8.0) -> list[int]:
        """Mark active runs as shutdown (save checkpoints, return to pending) and wait."""
        ids = list(self._active.keys())
        for tid in ids:
            self._mark_control(tid, "shutdown")
        runners = [self._active[t] for t in ids if t in self._active and not self._active[t].done()]
        for t in runners:
            t.cancel()
        if runners:
            try:
                await asyncio.wait_for(asyncio.gather(*runners, return_exceptions=True), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        return list(self._active.keys())

    async def reserve_update(self) -> bool:
        """Refuse active work and prevent the scheduler from winning a subsequent race."""
        async with self._mutex:
            if self._active or self._stop.is_set():
                return False
            self._stop.set()
            self._wake.set()
            return True

    async def release_update_reservation(self) -> None:
        """Undo an update reservation when pre-install steps fail (restore scheduling)."""
        self._stop.clear()
        if self._loop_task is None or self._loop_task.done():
            self._stop.clear()
            self._loop_task = asyncio.create_task(self._loop(), name="qf-scheduler-loop")
        self._wake.set()

    async def stop(self) -> None:
        self._stopping = True
        self._stop.set()
        self._wake.set()
        for tid in list(self._active):
            self._mark_control(tid, "shutdown")
        for t in list(self._active.values()):
            if not t.done():
                t.cancel()
        if self._active:
            await asyncio.gather(*list(self._active.values()), return_exceptions=True)
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except (asyncio.CancelledError, Exception):
                pass
            self._loop_task = None

    def notify(self) -> None:
        self._wake.set()

    def active_task_ids(self) -> list[int]:
        return list(self._active.keys())

    async def recover(self) -> None:
        """Recover interrupted runs after an unexpected crash or app restart."""
        async with self.sf() as db:
            res = await db.execute(select(TaskRun).where(TaskRun.status == "running"))
            for run in res.scalars().all():
                run.status = "interrupted"
                run.finished_at = utcnow()
                run.error = "应用重启或异常退出，运行被中断"
                task = await db.get(Task, run.task_id)
                if task is not None and task.status in ("running", "auditing"):
                    plan=await db.get(Plan,task.plan_id) if task.plan_id else None
                    if plan and (plan.raw or {}).get("delegated_dot"):
                        if task.status=="auditing":
                            run.status="failed"; run.error_code="audit_interrupted"
                            task.audit_report={"verdict":"unavailable","summary":audit_diagnostics.MESSAGES["audit_interrupted"],
                                               "issues":[],"error_code":"audit_interrupted"}
                        task.status="failed"; task.error_code=run.error_code or "permission_denied"
                        task.resume_requested=False
                        task.status_detail="应用重启，委托授权已停止；保留交付与证据，禁止自动重试"
                        continue
                    task.status = "pending"
                    task.error_code = None
                    task.resume_requested = bool(task.session_id)
                    task.status_detail = "应用重启后恢复：已保留工作区、事件与成果，等待继续执行"
                    db.add(TaskEvent(project_id=task.project_id, task_id=task.id, run_id=run.id, type="recovery",
                                     message="检测到中断的运行，已保留状态与成果并排队恢复",
                                     payload={"previous_run_id": run.id}))
            res2 = await db.execute(select(Task).where(Task.status.in_(["running", "auditing"])))
            for task in res2.scalars().all():
                if task.status not in ("running","auditing"):
                    continue
                plan=await db.get(Plan,task.plan_id) if task.plan_id else None
                if plan and (plan.raw or {}).get("delegated_dot"):
                    task.status="failed"; task.error_code="permission_denied"; task.resume_requested=False
                    task.status_detail="应用重启，委托授权已停止；禁止自动重试"
                    continue
                task.status = "pending"
                task.error_code = None
                task.resume_requested = bool(task.session_id)
                task.status_detail = "应用重启后恢复：等待继续执行"
                db.add(TaskEvent(project_id=task.project_id, task_id=task.id, type="recovery",
                                 message="应用重启：任务已恢复为待执行"))
            await db.commit()

    # ------------------------------------------------------------------
    # small helpers
    # ------------------------------------------------------------------
    async def _setting(self, db: AsyncSession, key: str, default: Any) -> Any:
        from ..models import AppSetting

        row = await db.get(AppSetting, key)
        if row is None:
            return default
        value = row.value
        if isinstance(value, dict) and "value" in value:
            return value["value"]
        return value

    async def _quota(self, db: AsyncSession, account: Account) -> dict:
        """Unified quota view: official/manual blocks + legacy limit/usage summary."""
        try:
            return await quota_service.quota_view(db, account)
        except Exception:  # pragma: no cover - never let quota meta break scheduling
            logger.exception("quota view failed for account %s", account.id)
            res = await db.execute(select(UsageRecord).where(UsageRecord.account_id == account.id))
            view = compute_account_quota(account, res.scalars().all())
            view.setdefault("blocks", [])
            view.setdefault("low", False)
            view.setdefault("expiring", False)
            return view

    def _quota_exhausted(self, account: Account, quota: dict) -> bool:
        if quota.get("exhausted"):
            return True
        if quota.get("limit") is not None and quota.get("remaining") is not None and quota["remaining"] <= 0:
            return True
        return account.status == "quota_exceeded"

    def _quota_summary(self, quota: dict) -> str:
        blocks = quota.get("blocks") or []
        if blocks:
            parts = []
            for b in blocks:
                rp = b.get("remaining_percent")
                if b.get("kind") == quota_model.KIND_PERCENT and isinstance(rp, (int, float)):
                    parts.append(f"{b.get('label') or b.get('block_key')} 剩余 {rp:.1f}%")
                elif b.get("remaining") is not None:
                    parts.append(f"{b.get('label') or b.get('block_key')} 剩余 {b.get('remaining')} {b.get('unit')}")
            if parts:
                return "；".join(parts)
        return f"剩余 {quota.get('remaining')} {quota.get('unit')}（上限 {quota.get('limit')}，已用 {quota.get('used')}）"

    async def _notify_quota(self, db: AsyncSession, account: Account, quota: dict) -> None:
        """Publish low-quota and expiring-resource alerts once per state change."""
        low = bool(quota.get("low"))
        expiring_blocks = list(quota.get("expiring_blocks") or [])
        state = {"low": low, "expiring": sorted(expiring_blocks)}
        previous = (account.config or {}).get("_quota_alert")
        if previous == state:
            return
        account.config = {**(account.config or {}), "_quota_alert": state}
        if low:
            self.bus.publish("quota_alert", {
                "level": "warning", "kind": "low_quota", "account_id": account.id, "label": account.label,
                "message": f"账号「{account.label}」额度偏低：{self._quota_summary(quota)}",
                "quota": {"blocks": quota.get("blocks") or [], "remaining": quota.get("remaining"),
                          "unit": quota.get("unit"), "next_reset_at": quota.get("next_reset_at")},
            })
        if expiring_blocks:
            self.bus.publish("quota_alert", {
                "level": "warning", "kind": "expiring", "account_id": account.id, "label": account.label,
                "message": f"账号「{account.label}」有即将到期/重置的额度块：{', '.join(expiring_blocks)}",
                "blocks": expiring_blocks, "next_expiry_at": quota.get("next_expiry_at"),
            })

    async def _deps_done(self, db: AsyncSession, task: Task) -> tuple[bool, str]:
        deps = list(task.depends_on or [])
        if not deps:
            return True, ""
        res = await db.execute(select(Task).where(Task.id.in_(deps)))
        dep_tasks = {t.id: t for t in res.scalars().all()}
        if len(dep_tasks) != len(set(deps)):
            return False, "dependency_missing"
        # A dependency that passed its tests and audit (awaiting user merge) counts as
        # satisfied so the rest of the DAG can flow; merges still require user approval.
        if all(t.status in ("done", "awaiting_approval") for t in dep_tasks.values()):
            return True, ""
        if any(t.status in ("failed", "cancelled") for t in dep_tasks.values()):
            return False, "dependency_blocked"
        return False, "waiting"

    async def _emit(self, db: AsyncSession, task: Task, run_id: int | None, etype: str, message: str,
                    data: dict | None = None, level: str = "info", commit: bool = False) -> TaskEvent:
        ev = TaskEvent(
            project_id=task.project_id,
            task_id=task.id,
            run_id=run_id,
            type=etype,
            level=level if etype != "error" else "error",
            message=clip(redact(message), 8000),
            payload=redact_obj(data or {}),
        )
        db.add(ev)
        await db.flush()
        self.bus.publish("task_event", {"task_id": task.id, "project_id": task.project_id, "event": event_to_dict(ev)})
        if commit:
            await db.commit()
        return ev

    async def _set_status(self, db: AsyncSession, task: Task, status: str, detail: str = "",
                          error_code: str | None = None, message: str | None = None) -> None:
        previous = task.status
        # Terminal states can never be rewritten by a late runner or duplicate event.
        if previous in ("cancelled", "done") and status != previous:
            return
        if status not in ("cancelled", "done"):
            # Re-read committed state in a separate session: another control request
            # may have cancelled the task while this runner held a stale ORM row.
            try:
                async with self.sf() as fresh:
                    committed = await fresh.scalar(select(Task.status).where(Task.id == task.id))
                if committed in ("cancelled", "done"):
                    task.status = committed
                    return
            except Exception:
                pass
        task.status = status
        task.status_detail = detail
        task.error_code = error_code
        task.updated_at = utcnow()
        if message is None:
            message = f"状态变更：{previous} → {status}" + (f"（{detail}）" if detail else "")
        await self._emit(db, task, None, "task_status", message,
                         {"from": previous, "to": status, "detail": detail, "error_code": error_code})
        self.bus.publish("task_status", {"task_id": task.id, "project_id": task.project_id,
                                         "from": previous, "status": status, "detail": detail,
                                         "error_code": error_code})

    async def _bundle(self, db: AsyncSession, task: Task) -> dict:
        role = await db.get(Role, task.role_id) if task.role_id else None
        account = await db.get(Account, role.account_id) if role and role.account_id else None
        model = await db.get(ModelRecord, role.model_id) if role and role.model_id else None
        provider = await db.get(Provider, role.provider_id) if role and role.provider_id else None
        if account is not None and provider is not None and account.provider_id != provider.id:
            account = None
        if model is not None and provider is not None and model.provider_id != provider.id:
            model = None
        return {"role": role, "account": account, "model": model, "provider": provider}

    async def _provider_enabled(self, provider_id: int | None) -> bool:
        """Use the live provider row from the database (in-memory hints can be stale)."""
        if not provider_id:
            return False
        async with self.sf() as db:
            row = await db.get(Provider, provider_id)
            return bool(row is not None and row.enabled)

    async def _running_tasks(self, db: AsyncSession) -> list[Task]:
        ids = set(self._active.keys())
        res = await db.execute(select(Task).where(or_(Task.status.in_(["running", "auditing"]),
                                                      Task.id.in_(ids) if ids else false())))
        return list(res.scalars().all())

    # ------------------------------------------------------------------
    # scheduler loop
    # ------------------------------------------------------------------
    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.schedule_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep the scheduler alive
                logger.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=0.4)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def schedule_once(self) -> list[int]:
        started: list[int] = []
        async with self._mutex:
            if self._stop.is_set() or self._dispatch_frozen:
                return started
            async with self.sf() as db:
                max_parallel = int(await self._setting(db, "max_parallel", self.settings.max_parallel) or 1)
                res = await db.execute(
                    select(Task)
                    .where(Task.status.in_(["pending", "rework", "blocked"]))
                    .order_by(Task.priority.desc(), Task.order_index.asc(), Task.id.asc())
                )
                candidates = [t for t in res.scalars().all() if t.id not in self._active]
                if not candidates:
                    return started
                running = await self._running_tasks(db)
                running_ids = {t.id for t in running}
                for task in candidates:
                    if len(self._active) >= max_parallel:
                        break
                    if task.id in self._active:
                        continue
                    if task.status == "blocked":
                        if task.error_code != "dependency_blocked":
                            continue
                        ok, reason = await self._deps_done(db, task)
                        if not ok:
                            continue
                        await self._set_status(db, task, "pending", "前置任务已完成，恢复排队")
                        task.error_code = None
                        await db.commit()
                    project = await db.get(Project, task.project_id)
                    if project is None or project.status != "active":
                        continue
                    # Quota exhaustion applies to the whole account: park every task bound to it,
                    # including tasks still waiting on dependencies, so the state is explicit.
                    pre_bundle = await self._bundle(db, task)
                    pre_account = pre_bundle["account"]
                    if pre_account is not None:
                        if pre_account.status == "auth_expired":
                            await self._block(db, task, "auth_expired",
                                              f"账号「{pre_account.label}」授权已过期，请重新登录或更新凭据后恢复任务")
                            continue
                        if pre_account.status in ("disabled", "unavailable"):
                            await self._block(db, task, f"account_{pre_account.status}",
                                              pre_account.status_detail or f"账号「{pre_account.label}」当前不可用")
                            continue
                        pre_quota = await self._quota(db, pre_account)
                        pre_dead = self._quota_exhausted(pre_account, pre_quota)
                        if pre_dead:
                            if pre_account.status != "quota_exceeded":
                                pre_account.status = "quota_exceeded"
                                pre_account.status_detail = f"额度已用尽：{self._quota_summary(pre_quota)}"
                                pre_account.quota_updated_at = utcnow()
                                self.bus.publish("account_update", {"account_id": pre_account.id})
                            await self._block(db, task, "quota_exceeded",
                                              f"账号「{pre_account.label}」额度不足（{self._quota_summary(pre_quota)}），任务已暂停等待恢复",
                                              status="quota_exceeded")
                            continue
                        await self._notify_quota(db, pre_account, pre_quota)
                    deps_ok, dep_reason = await self._deps_done(db, task)
                    if not deps_ok:
                        if dep_reason == "dependency_blocked":
                            await self._set_status(db, task, "blocked", "存在失败或已取消的前置任务，等待重试或取消本任务",
                                                   error_code="dependency_blocked")
                            await db.commit()
                        elif dep_reason == "dependency_missing":
                            await self._set_status(db, task, "blocked", "依赖的任务不存在", error_code="dependency_missing")
                            await db.commit()
                        continue

                    bundle = await self._bundle(db, task)
                    role, account, model, provider = bundle["role"], bundle["account"], bundle["model"], bundle["provider"]
                    if role is None:
                        await self._precheck_fail(db, task, "role_unbound", "任务未绑定角色")
                        continue
                    if account is None or model is None or provider is None:
                        await self._precheck_fail(db, task, "role_unbound",
                                                 f"角色「{role.name}」尚未完整绑定平台、账号与模型")
                        continue
                    if not provider.enabled:
                        await self._precheck_fail(db, task, "provider_disabled", f"平台「{provider.display_name}」已停用")
                        continue
                    if not model.available:
                        await self._precheck_fail(db, task, "model_unavailable", f"模型「{model.model_key}」不可用")
                        continue
                    if account.status == "auth_expired":
                        await self._block(db, task, "auth_expired",
                                          f"账号「{account.label}」授权已过期，请重新登录或更新凭据后恢复任务")
                        continue
                    if account.status == "disabled":
                        await self._block(db, task, "account_disabled", f"账号「{account.label}」已停用")
                        continue
                    if account.status == "unavailable":
                        await self._block(db, task, "account_unavailable",
                                          account.status_detail or f"账号「{account.label}」当前不可用")
                        continue
                    quota = await self._quota(db, account)
                    if self._quota_exhausted(account, quota):
                        if account.status != "quota_exceeded":
                            account.status = "quota_exceeded"
                            account.status_detail = f"额度已用尽：{self._quota_summary(quota)}"
                            account.quota_updated_at = utcnow()
                            self.bus.publish("account_update", {"account_id": account.id})
                        await self._block(db, task, "quota_exceeded",
                                          f"账号「{account.label}」额度不足（{self._quota_summary(quota)}），任务已暂停等待恢复；"
                                          "可在任务上执行「重新分配」改用同平台的其他可用账号",
                                          status="quota_exceeded")
                        continue
                    await self._notify_quota(db, account, quota)
                    budget_block = await self._budget_block(db, task, account)
                    if budget_block is not None:
                        # Budget pauses are per task/account budget, not an official quota state:
                        # do not mark the account itself as ``quota_exceeded`` here.
                        await self._block(db, task, budget_block[0], budget_block[1], status="quota_exceeded")
                        continue

                    running_now = [t for t in running if (t.id in self._active or t.id in running_ids) and t.id != task.id]
                    acc_running = sum(1 for t in running_now if t.assigned_account_id == account.id)
                    if acc_running >= max(1, int(account.max_concurrency or 1)):
                        continue
                    role_running = sum(1 for t in running_now if t.role_id == role.id)
                    if role_running >= max(1, int(role.max_concurrency or 1)):
                        continue
                    if any(paths_overlap(task.allowed_paths or [], rt.allowed_paths or []) for rt in running_now):
                        continue

                    self._control.pop(task.id, None)
                    runner = asyncio.create_task(self._run_task(task.id), name=f"qf-task-{task.id}")
                    self._active[task.id] = runner
                    started.append(task.id)
                    task.assigned_account_id = account.id
                    running.append(task)
                    running_ids.add(task.id)
                await db.commit()
        return started

    # ------------------------------------------------------------------
    # P1 harness: classification, execution plan, guard, budget helpers
    # ------------------------------------------------------------------
    def _classify_task(self, task: Task, role: Role) -> dict:
        plan = dict(task.execution_plan or {})
        task_type = str(plan.get("taskType") or "")
        risk = str(plan.get("risk") or "")
        if not task_type:
            tools = list(role.allowed_tools or [])
            code_paths = [p for p in [*(task.allowed_paths or []), *(task.deliverables or [])]
                          if re.search(r"\.(py|ts|tsx|js|jsx|rs|go|java|css|html|json)$", str(p))]
            text = f"{task.title} {task.description} {task.goal}"
            governance = re.search(r"(计费|授权|预算|安全|密钥|凭据|更新|扩展|策略|签名|ceo|sign|policy|budget|auth)", text, re.I)
            if governance or any(str(p).startswith(("backend/app/ceo", "scripts/ceo-sign")) for p in code_paths):
                task_type, risk = "governance", "high"
            elif re.search(r"(文案|文档|说明|README|changelog|changelog)", text, re.I) and not code_paths:
                task_type = "docs_style"
            elif re.search(r"(分析|调研|评估|方案)", text) and not code_paths:
                task_type = "analysis"
            elif code_paths or any(t in tools for t in ("write_files", "run_tests")):
                task_type, risk = "development", risk or "medium"
            else:
                task_type = "writing"
        return {"task_type": task_type or "writing", "risk": risk or "medium"}

    def _strict_risk(self, task: Task, changed=()) -> bool:
        plan = dict(task.execution_plan or {})
        if plan.get("risk") in ("high", "critical") or plan.get("taskType") == "governance":
            return True
        protected = (".github/", "backend/app/ceo", "backend/app/desktop_session",
                     "backend/app/secrets_store", "backend/app/config.py", "backend/app/providers/",
                     "backend/app/services/delegation", "backend/app/services/security",
                     "backend/app/services/budget", "backend/app/services/update_gate",
                     "backend/app/services/supply_chain", "backend/app/services/skill_manager",
                     "backend/app/services/mcp_service", "backend/app/services/tool_bridge",
                     "backend/app/services/runtime", "backend/app/api/security", "backend/app/api/budgets",
                     "backend/app/api/lifecycle", "frontend/src-tauri/", "scripts/ceo-sign",
                     "scripts/windows-update-e2e", "scripts/build-sidecar")
        def normalized(raw):
            name = str(raw).strip().replace("\\", "/").lower()
            return name[2:] if name.startswith("./") else name
        for raw in changed:
            if any(normalized(raw).startswith(path) for path in protected):
                return True
        for raw in [*(task.allowed_paths or []), *(task.deliverables or [])]:
            name = normalized(raw)
            literal = re.split(r"[*?\[]", name, maxsplit=1)[0].rstrip("/")
            if literal not in ("", ".") and any(literal.startswith(path) or path.startswith(literal + "/")
                                                 or path.startswith(literal + ".") for path in protected):
                return True
        return False

    async def _dual_required(self, db, task, role, lease=None):
        if (lease is not None and lease.ceo) or self._strict_risk(task):
            return True
        if not task.team_id:
            return False
        classification = self._classify_task(task, role)
        if not review.dual_review_required(classification["task_type"], classification["risk"]):
            return False
        # Ordinary teams need not have every role. If a security reviewer was
        # configured, actually call that reviewer for development/high risk.
        return bool(await db.scalar(select(Role.id).where(
            Role.team_id == task.team_id, Role.template_key == "security_engineer",
            Role.account_id.is_not(None), Role.model_id.is_not(None), Role.provider_id.is_not(None)).limit(1)))

    async def _reviewers_ready(self, db, task, executor):
        roles = list(await db.scalars(select(Role).where(Role.team_id==task.team_id,
            Role.template_key.in_(("security_engineer","reviewer")))))
        if len(roles) != 2 or {r.template_key for r in roles} != {"security_engineer","reviewer"}:
            return False
        for reviewer in roles:
            a=await db.get(Account,reviewer.account_id) if reviewer.account_id else None
            m=await db.get(ModelRecord,reviewer.model_id) if reviewer.model_id else None
            p=await db.get(Provider,reviewer.provider_id) if reviewer.provider_id else None
            if (reviewer.id==executor.id or not a or not m or not p or not m.available or not p.enabled
                    or a.status not in ("active","unknown") or a.provider_id!=p.id or m.provider_id!=p.id
                    or ((p.kind=="mock" or p.is_mock) and not self.settings.allow_mock)):
                return False
        return True

    def _resolved_params(self, task: Task, role: Role, model: ModelRecord, provider: Provider) -> dict:
        try:
            platform_timeout = float(provider.config.get("timeout_seconds") or self.settings.provider_timeout_seconds)
        except (TypeError, ValueError):
            platform_timeout = float(self.settings.provider_timeout_seconds or 1800)
        return effort.resolve_params(task, role, model, provider, platform_timeout_seconds=platform_timeout)

    async def _context_pack_for(self, task: Task, role: Role, wt_path: str, base_commit: str) -> dict | None:
        from ..providers.workspace_tools import safe_path

        if "read_files" not in (role.allowed_tools or []):
            return None
        try:
            root = Path(wt_path)
            safe_path(root)
            if root != root.resolve() or not root.is_dir():
                return None
            candidates: list[tuple[str, str]] = []
            seen: set[str] = set()
            scope = (role.permissions or {}).get("allowed_paths") or []
            for spec in [*(task.deliverables or []), *(task.allowed_paths or [])]:
                if len(candidates) >= 20:
                    break
                raw = str(spec).strip().replace("\\", "/")
                if (not raw or raw in seen or not path_allowed(raw, task.allowed_paths or [])
                        or (scope and not path_allowed(raw, scope))
                        or any(ch in raw for ch in "*?[]")):
                    continue
                parts = raw.split("/")
                if any(not part or part.startswith(".") or re.search(
                        r"(?i)secret|credential|password|passwd|private.?key|token|id_rsa|id_ed25519|node_modules|venv",
                        part) for part in parts):
                    continue
                target = root
                try:
                    for part in parts:
                        target /= part
                        safe_path(target)
                    if (not target.is_relative_to(root) or not target.resolve().is_relative_to(root)
                            or not target.is_file() or target.stat().st_size > 64000
                            or target.suffix.lower() not in {".py", ".md", ".txt", ".ts", ".tsx", ".js",
                                ".rs", ".go", ".java", ".css", ".html", ".json"}):
                        continue
                    content = target.read_text("utf8")
                    # Avoid introducing unrequested credential-like data to model prompts.
                    if redact(content) != content or re.search(
                            r"(?i)BEGIN .*PRIVATE KEY|(?:secret|token|password|api[_-]?key|authorization)\s*['\"]?\s*[:=]\s*['\"]?\S+",
                            content):
                        continue
                except (PermissionError, OSError, UnicodeDecodeError, ValueError):
                    continue
                seen.add(raw)
                candidates.append((raw, content))
            if not candidates:
                return None
            pack = context_pack.build(task=task, role=role, commit=base_commit, files=candidates,
                                      purpose="execute")
            return pack if pack.get("snippets") else None
        except Exception:  # context selection must never break scheduling
            logger.exception("context pack build failed for task %s", task.id)
            return None

    def _budget_estimates(self, task: Task, provider: Provider) -> dict[str, float]:
        plan = dict(task.execution_plan or {})
        raw = plan.get("callUpperBound")
        if not isinstance(raw, dict):
            raw = (provider.config or {}).get("call_upper_bound")
        estimates: dict[str, float] = {}
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) and raw > 0:
            estimates["credits"] = float(raw)
        elif isinstance(raw, dict):
            for unit, value in raw.items():
                if unit in ("credits", "tokens", "usd") and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value <= 10_000_000:
                    estimates[unit] = float(value)
        return estimates

    async def _reserve_budget(self, db: AsyncSession, task: Task, role: Role, account: Account,
                              model: ModelRecord, provider: Provider, run: TaskRun, acc: dict) -> tuple[str, str] | None:
        context = {"task": task.id, "account": account.id, "project": task.project_id,
                   "role": role.id, "model": model.id, "global": ""}
        acc["budgetContext"] = context
        estimates = self._budget_estimates(task, provider)
        configured = await self._setting(db, "budget_call_bounds_v1", {})
        raw = configured.get(str(provider.id), {}) if isinstance(configured, dict) else {}
        # A task-specific estimate can be more conservative, never reduce the owner-set reserve.
        for k,v in raw.items():
            if (k in ("tokens","credits","usd") and isinstance(v,(int,float)) and not isinstance(v,bool)
                    and math.isfinite(v) and 0 < v <= 10_000_000):
                estimates[k] = max(estimates.get(k, 0), float(v))
        acc["budgetActual"] = {}
        acc["budgetUnits"] = []
        acc["budgetBounds"] = estimates
        try:
            await db.commit()
            acc["budgetUnits"] = await budget_service.reserve_dispatch(
                db, run_id=run.id, estimates=estimates, context=context)
        except budget_service.BudgetError as exc:
            await db.rollback()
            return exc.code, exc.message
        return None

    async def _settle_budget(self, db: AsyncSession, run_id: int, acc: dict, objs: tuple = ()) -> None:
        try:
            await db.commit()
        except Exception:
            try:
                await db.rollback()
            except Exception:
                pass
        actual = acc.get("budgetActual") or {}
        for unit in acc.get("budgetUnits") or []:
            try:
                # Missing usage is unknown. On interrupted/error runs keep unresolved
                # liability; reporting a partial delta is not proof of final settlement.
                if unit not in actual:
                    continue
                complete = not (acc.get("error") or acc.get("guard_fired") or acc.get("ledger_incomplete")) and bool(acc.get("result_text"))
                result = await budget_service.settle(db, f"run-{run_id}:{unit}", float(actual[unit]), final=complete)
                if result.get("overage"):
                    self.bus.publish("usage", {"budget_overage": True, "run_id": run_id, "unit": unit})
            except Exception:
                logger.exception("budget settle failed for run %s", run_id)
        for obj in objs:
            if obj is None:
                continue
            try:
                await db.refresh(obj)
            except Exception:
                logger.debug("refresh after budget settle failed for %r", type(obj).__name__)
        provider_params = acc.get("provider_params")
        if provider_params:
            try:
                snap = await db.scalar(select(RunSnapshot).where(RunSnapshot.run_id == run_id))
                if snap is not None:
                    params = dict(snap.params or {})
                    effort_view = dict(params.get("effort") or {})
                    confirmed = provider_params.get("effort") if provider_params.get("confirmed") is not None else None
                    if confirmed is not None:
                        effort_view["confirmed"] = confirmed
                    params["effort"] = effort_view
                    params["reported"] = provider_params
                    snap.params = params
                    await db.commit()
            except Exception:
                logger.exception("snapshot params update failed for run %s", run_id)

    def _guard_observe(self, acc: dict, ev: Any, wt_path: str) -> dict | None:
        guard: watchdog.Watchdog | None = acc.get("guard")
        if guard is None:
            return None
        etype = str(getattr(ev, "type", "") or "")
        data = dict(getattr(ev, "data", None) or {})
        if etype in ("thinking", "log", "message", "params", "quota_cost", "usage", "session", "error"):
            guard.touch_activity()
        if etype == "turn":
            guard.touch_activity(kind="turn")
        if etype == "tool":
            tool = str(data.get("tool") or "tool")
            payload = data.get("input", data.get("path", ""))
            result = data.get("content", data.get("result", ""))
            args_digest = hashlib.sha256(repr(payload).encode()).hexdigest()[:16]
            result_digest = hashlib.sha256(repr(result).encode()).hexdigest()[:16]
            guard.record_tool(tool, args_digest, result_digest)
            path = data.get("path")
            if not path and isinstance(data.get("input"), dict):
                path = data["input"].get("path")
            if path and tool in ("read_file", "read_files", "Read", "Glob", "Grep", "search", "list_dir"):
                guard.record_progress("locate", str(path))
            acc["lastStep"] = {"type": "tool", "tool": tool, "path": path or ""}
        elif etype == "file_changed":
            rel = str(data.get("path") or "")
            if rel:
                content = None
                try:
                    root = Path(wt_path).resolve()
                    target = (root / rel).resolve()
                    if target.is_relative_to(root) and target.is_file() and target.stat().st_size <= 1_000_000:
                        content = target.read_text("utf8", errors="strict")
                except (OSError, UnicodeDecodeError):
                    content = None
                if content is not None and guard.record_artifact(rel, content):
                    guard.record_progress("patch", rel)
                    acc["lastStep"] = {"type": "artifact", "path": rel}
                else:
                    acc["lastStep"] = {"type": "file_changed_rejected", "path": rel}
        elif etype == "test_result":
            if data.get("passed") is True:
                ident = hashlib.sha256(repr(data.get("commands", data.get("passed"))).encode()).hexdigest()[:16]
                guard.record_progress("test_pass", ident)
                acc["lastStep"] = {"type": "test_pass"}
        elif etype == "result":
            text = str(data.get("text") or getattr(ev, "message", "") or "")
            if text.strip():
                guard.record_progress("report", hashlib.sha256(text.encode("utf8")).hexdigest()[:16])
                acc["lastStep"] = {"type": "report"}
        elif etype == "error":
            code = str(data.get("code") or "")
            if code in ("stream_disconnected", "connection_error"):
                guard.on_stream_disconnected()
            if code == "budget_exceeded":
                guard.on_budget_blocked()
        for unit in acc.get("budgetUnits", []):
            actual = (acc.get("budgetActual") or {}).get(unit)
            upper = (acc.get("budgetBounds") or {}).get(unit)
            if actual is not None and upper is not None and actual > upper:
                guard.on_budget_blocked()
        return guard.check()

    async def _guard_stop(self, db: AsyncSession, task: Task, run: TaskRun, acc: dict,
                          trigger: dict, adapter: Any) -> None:
        code = str(trigger.get("code") or "NO_PROGRESS")
        code_lower = {"NO_PROGRESS": "no_progress", "NO_ARTIFACT": "no_artifact", "DEADLINE": "deadline",
                      "TOOL_LOOP": "tool_loop", "BUDGET_BLOCKED": "budget_blocked"}.get(code, code.lower())
        pending_rows = list(await db.scalars(select(Reservation).where(
            Reservation.call_id.like(f"run-{run.id}:%"), Reservation.state.in_(budget_service.ACTIVE_STATES))))
        pending = [{"callId": r.call_id, "scope": r.scope, "amount": r.amount, "consumed": r.consumed,
                    "state": r.state} for r in pending_rows]
        # A real deadline may fire before the provider emits any effective step.
        # Report that observed state explicitly, never fabricate a tool call or artifact.
        last_step = acc.get("lastStep") or {"type": "no_observed_step", "effectiveProgress": False,
                                            "detail": "截至停止尚未观测到有效执行步骤"}
        payload = {
            "trigger": trigger, "lastStep": last_step, "reportedUsage": dict(run.usage or {}),
            "pendingReservations": pending, "reason": trigger.get("reason"),
            "suggestion": trigger.get("suggestion"),
        }
        try:
            session_id = run.session_id or task.session_id
            if session_id:
                await adapter.cancel_task(session_id)
        except Exception:
            pass
        run.status = "failed"
        run.error_code = code_lower
        run.error = redact(str(trigger.get("message") or code))
        run.finished_at = utcnow()
        task.test_report = {**(task.test_report or {}), "guard": payload}
        await self._emit(db, task, run.id, "guard",
                         f"执行守卫触发（{code}）：{trigger.get('message')}；"
                         f"耗时 {trigger.get('elapsedSeconds')}s，最后有效进展 {trigger.get('lastProgressAgoSeconds')}s 前；"
                         f"建议：{trigger.get('suggestion')}", payload, level="warning")
        db.add(Evidence(task_id=task.id, run_id=run.id, kind="guard", path="", sha256="", size=0,
                        command="", exit_code=None,
                        summary=f"{code}: {trigger.get('reason') or ''}"[:400], source="watchdog",
                        payload=payload))
        task.finished_at = utcnow()
        await self._set_status(db, task, "failed",
                               f"执行守卫触发（{code}）：{trigger.get('message')}；"
                               f"最后有效步骤 {acc.get('lastStep') or '无'}；已报量 {dict(run.usage or {})}；"
                               f"未决预占 {len(pending)} 条；建议：{trigger.get('suggestion')}",
                               error_code=code_lower)
        await db.flush()

    async def _precheck_fail(self, db: AsyncSession, task: Task, code: str, detail: str) -> None:
        task.finished_at = utcnow()
        await self._set_status(db, task, "failed", detail, error_code=code)
        await db.commit()

    async def _budget_block(self, db: AsyncSession, task: Task, account: Account) -> tuple[str, str] | None:
        """Return (error_code, detail) when the task/account budget blocks scheduling.

        Task budget and account budget are independent: a task-scoped overrun approval lifts
        only the task limit; the account limit is lifted only by an account-scoped approval.
        """
        report = task.audit_report or {}
        overrun_approved = bool(report.get("budget_overrun_approved"))
        if task.budget_limit is not None and not overrun_approved:
            spent = float(await db.scalar(select(func.coalesce(func.sum(UsageRecord.credits), 0.0))
                                          .where(UsageRecord.task_id == task.id)) or 0.0)
            if spent >= float(task.budget_limit):
                return ("budget_exhausted",
                        f"任务预算已用尽（已消耗 {spent:.2f} / 上限 {task.budget_limit}），"
                        "请调整任务预算或分工；若确需继续，可提交超预算审批")
        account_budget = float((account.config or {}).get("budget_limit") or 0) or None
        if account_budget:
            acc_spent = float(await db.scalar(select(func.coalesce(func.sum(UsageRecord.credits), 0.0))
                                              .where(UsageRecord.account_id == account.id)) or 0.0)
            if acc_spent >= account_budget:
                approved = (report.get("budget_overrun_approved") and report.get("budget_overrun_scope") == "account") \
                    or (account.config or {}).get("budget_overrun_approved")
                if not approved:
                    return ("account_budget_exhausted",
                            f"账号「{account.label}」预算已用尽（已消耗 {acc_spent:.2f} / 上限 {account_budget}），"
                            "请调整账号预算，或提交账号范围（scope=account）的超预算审批")
        return None

    async def _block(self, db: AsyncSession, task: Task, code: str, detail: str, status: str = "blocked") -> None:
        if task.status == status and task.error_code == code and task.status_detail == detail:
            return
        await self._set_status(db, task, status, detail, error_code=code)
        await db.commit()

    # ------------------------------------------------------------------
    # task runner
    # ------------------------------------------------------------------
    async def _run_task(self, task_id: int) -> None:
        try:
            await self._execute(task_id)
        except asyncio.CancelledError:
            await self._handle_cancel(task_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("task %s crashed", task_id)
            await self._unexpected_failure(task_id, exc)
        finally:
            self._release_runner(task_id)
            self.notify()

    async def _run_reaudit(self, task_id: int, prior_id: int, expected_head: str) -> None:
        """Explicit post-commit code review only. Never invoke the developer."""
        try:
            from . import audit_recovery, delegation
            async with self.sf() as db:
                task=await db.get(Task,task_id)
                if not task or task.status!="auditing":
                    return
                project=await db.get(Project,task.project_id)
                plan=await db.get(Plan,task.plan_id)
                lease=await delegation.check(db,self,task,project)
                execution, _, prior, head, diff, tests = await audit_recovery.pinned_review(
                    db,task,project,plan,recovery=True,queued=True)
                if not lease or not lease.valid() or prior.id!=prior_id or head!=expected_head:
                    raise PermissionError
                executor=await db.get(Role,execution.role_id)
                await self._audit_phase(db,task,project,executor,task.worktree_path,task.base_commit,
                                        diff,tests,execution,required=True)
                await db.commit()
        except asyncio.CancelledError:
            # Preserve the previously verified worktree when cancelling only a review.
            async with self.sf() as db:
                task=await db.get(Task,task_id)
                if task and task.status=="auditing":
                    for run in await db.scalars(select(TaskRun).where(TaskRun.task_id==task_id,TaskRun.status=="running")):
                        run.status="interrupted"; run.error_code="audit_cancelled"; run.finished_at=utcnow()
                    await self._set_status(db,task,"failed","重审已取消，原始交付保留",error_code="audit_cancelled")
                    await db.commit()
        except Exception:
            async with self.sf() as db:
                task=await db.get(Task,task_id)
                if task and task.status=="auditing":
                    for run in await db.scalars(select(TaskRun).where(TaskRun.task_id==task_id,TaskRun.status=="running")):
                        run.status="failed"; run.error_code="audit_authority_changed"; run.finished_at=utcnow()
                    await self._set_status(db,task,"failed","重审前授权、提交或证据校验失败，原始交付保留",error_code="audit_authority_changed")
                    await db.commit()
        finally:
            self._release_runner(task_id)
            self.notify()

    async def _unexpected_failure(self, task_id: int, exc: Exception) -> None:
        try:
            async with self.sf() as db:
                task = await db.get(Task, task_id)
                if task is None or task.status in ("done", "cancelled"):
                    return
                runs = await db.execute(select(TaskRun).where(TaskRun.task_id == task_id, TaskRun.status == "running"))
                for run in runs.scalars().all():
                    run.status = "failed"
                    run.finished_at = utcnow()
                    run.error = clip(str(exc), 1000)
                    run.error_code = "internal_error"
                task.finished_at = utcnow()
                await self._set_status(db, task, "failed", f"内部错误：{clip(str(exc), 300)}", error_code="internal_error")
                await db.commit()
        except Exception:  # pragma: no cover
            logger.exception("failed to persist unexpected failure for task %s", task_id)

    def _request_of(self, task: Task, project: Project, role: Role, account: Account, model: ModelRecord,
                    run_id: int, mode: str, attempt: int, worktree: str | None, base_commit: str,
                    context: dict, session_id: str | None, scenario_hint: str | None = None) -> TaskRequest:
        tools = [t for t in role.allowed_tools or [] if not t.startswith(("skill:", "mcp:", "connector:"))]
        if mode != "execute":
            tools = [t for t in tools if t in ("read_files", "inspect_diff", "report_findings", "review")]
        elif not context.pop("_delegated", False):
            context = self._with_mcp_context(role, context, run_id)
            with self._sync_engine.begin() as conn:
                context["skills"] = runtime.skill_context(conn, role, project.id)
            tools.extend("skill:" + key for key in context["skills"])
        return TaskRequest(
            run_id=run_id,
            task_id=task.id,
            project_id=project.id,
            mode=mode,
            title=task.title,
            description=task.description,
            goal=task.goal,
            acceptance_criteria=list(task.acceptance_criteria or []),
            allowed_paths=list(task.allowed_paths or []) if mode == "execute" else [],
            deliverables=list(task.deliverables or []),
            verify_commands=list(task.verify_commands or []) if mode == "execute" else [],
            role_name=role.name,
            role_title=role.title,
            template_key=role.template_key,
            system_prompt=role.system_prompt,
            reasoning_level=role.reasoning_level,
            model_key=model.model_key,
            account_label=account.label,
            attempt=attempt,
            max_retries=task.max_retries,
            worktree_path=worktree or "",
            project_path=project.path,
            branch=task.branch or "",
            base_commit=base_commit,
            context=context,
            session_id=session_id,
            scenario=scenario_hint or "normal",
            resume=bool(session_id),
            role_permissions=dict(role.permissions or {}) if mode == "execute" else {},
            role_allowed_tools=tools,
            budget_limit=task.budget_limit,
        )

    def _with_mcp_context(self, role: Role, context: dict, run_id: int = 0) -> dict:
        """Attach role-bound MCP context (usable servers only) without mutating the caller's dict.

        Uses the engine's own session: the caller may hold an AsyncSession whose sync session
        is bound to a different event loop, and MCP context must never break scheduling.
        """
        out = dict(context or {})
        try:
            with self._sync_engine.begin() as conn:
                configs = mcp_service.codex_mcp_config(conn, role, run_id)
                if run_id:
                    out["mcp_servers"] = [c["name"] + "：" + ", ".join(c["filtered_tools"]) for c in configs]
                else:
                    out.update(mcp_service.context_for(conn, role))
            if configs:
                out["mcp_names"] = [c["name"] for c in configs]
                out["mcp_config"] = {c["name"]: c for c in configs}
        except Exception:  # MCP context must never break scheduling
            logger.exception("mcp context build failed")
        return out

    @property
    def _sync_engine(self):
        engine = getattr(self, "_sync_engine_cache", None)
        if engine is None:
            from sqlalchemy import create_engine

            from ..config import get_settings

            engine = create_engine(get_settings().sync_database_url(), pool_pre_ping=True)
            self._sync_engine_cache = engine
        return engine

    async def _dependency_summary(self, db: AsyncSession, task: Task) -> str:
        deps = list(task.depends_on or [])
        if not deps:
            return ""
        res = await db.execute(select(Task).where(Task.id.in_(deps)))
        lines = []
        for dep in sorted(res.scalars().all(), key=lambda t: t.id):
            lines.append(f"- #{dep.id} {dep.title}（{dep.status}）：{clip(dep.summary or '已完成', 200)}"
                         f"；交付物：{', '.join(dep.deliverables or [])}")
        return "\n".join(lines)

    async def _handle_event(self, db: AsyncSession, task: Task, run: TaskRun, ev: Any, acc: dict,
                            role: Role, account: Account, model: ModelRecord, provider: Provider) -> None:
        etype = ev.type
        data = dict(ev.data or {})
        message = redact(ev.message or "")
        if etype == "session" and data.get("session_id"):
            new_sid = str(data["session_id"])
            old_sid = run.session_id
            if old_sid and old_sid != new_sid:
                try:
                    from . import ledger
                    await ledger.register_session_alias(db, old_sid, new_sid)
                except Exception:
                    logger.exception("session alias registration failed for run %s", run.id)
            run.session_id = new_sid
            if run.phase == "execute":
                task.session_id = run.session_id
            acc["session_id"] = run.session_id
        elif etype == "params":
            acc["provider_params"] = data
        elif etype == "usage":
            acc["event_seq"] = int(acc.get("event_seq") or 0) + 1
            data["_event_seq"] = acc["event_seq"]
            await self._record_usage(db, task, run, data, role, account, model, provider, acc)
        elif etype == "result":
            text = data.get("text")
            if text:
                acc["result_text"] = str(text)
            elif message:
                acc.setdefault("result_text", message)
        elif etype == "test_result":
            acc["test_result"] = data
        elif etype == "error":
            code = str(data.get("code") or "provider_error")
            retryable = data.get("retryable")
            if retryable is None:
                retryable = code in ("provider_error", "timeout", "rate_limited", "provider_crashed",
                                     "cli_error", "connection_error", "empty_response")
            acc["error"] = {"code": code, "message": message or code, "retryable": bool(retryable)}
        await self._emit(db, task, run.id, etype, message, data, level=ev.level)
        await db.commit()

    async def _record_usage(self, db: AsyncSession, task: Task, run: TaskRun, data: dict,
                            role: Role, account: Account, model: ModelRecord, provider: Provider,
                            acc: dict | None = None) -> None:
        try:
            rec = UsageRecord(
                project_id=task.project_id,
                task_id=task.id,
                run_id=run.id,
                provider_id=provider.id,
                account_id=account.id,
                model_id=model.id,
                role_id=role.id,
                tokens_in=int(data.get("tokens_in") or 0),
                tokens_out=int(data.get("tokens_out") or 0),
                credits=float(data.get("credits") or 0.0),
                cost_usd=(float(data["cost_usd"]) if data.get("cost_usd") is not None else None),
                unit=str(data.get("unit") or "credits"),
                source=str(data.get("source") or "provider_reported"),
                is_estimated=bool(data.get("is_estimated", False) or (
                    data.get("cost_usd") is not None and provider.kind in ("openai_compatible", "codex"))),
                note=clip(redact(str(data.get("note") or "")), 380),
            )
        except (TypeError, ValueError):
            return
        db.add(rec)
        await db.flush()
        data["usage_record_id"] = rec.id
        agg = dict(run.usage or {})
        agg["tokens_in"] = int(agg.get("tokens_in", 0)) + rec.tokens_in
        agg["tokens_out"] = int(agg.get("tokens_out", 0)) + rec.tokens_out
        agg["credits"] = round(float(agg.get("credits", 0.0)) + rec.credits, 6)
        if rec.cost_usd is not None:
            agg["cost_usd"] = round(float(agg.get("cost_usd", 0.0)) + rec.cost_usd, 6)
        agg["unit"] = rec.unit
        agg["is_estimated"] = bool(agg.get("is_estimated", False) or rec.is_estimated)
        run.usage = agg
        try:
            await self._record_ledger(db, task, run, data, role, account, model, provider, data, acc)
        except Exception:
            if acc is not None:
                acc["ledger_incomplete"] = True
            logger.exception("usage ledger append failed for task %s", task.id)
        self.bus.publish("usage", {"record": usage_to_dict(rec), "account_id": account.id,
                                   "project_id": task.project_id})

    async def _record_ledger(self, db: AsyncSession, task: Task, run: TaskRun, data: dict,
                             role: Role, account: Account, model: ModelRecord, provider: Provider,
                             _data: dict, acc: dict | None = None) -> None:
        """Append engine usage events to the append-only ledger (P0-07) and track budget actuals."""
        from . import ledger

        src = str(data.get("source") or "provider_reported")
        ledger_source = "provider_reported" if src == "provider_reported" else (
            "manual" if src == "manual" else "estimated")
        confidence = "simulated" if src == "simulated" else (
            "reported" if src == "provider_reported" else "estimated")
        seq = data.get("_event_seq", 1)
        key_base = f"run-{run.id}:ev-{seq}"
        session_ref = str(data.get("session_id") or run.session_id or f"run-{run.id}")
        common = {
            "task_id": task.id, "run_id": run.id, "project_id": task.project_id, "role_id": role.id,
            "provider_id": provider.id, "account_id": account.id, "model_id": model.id,
            "attempt": run.attempt, "phase": run.phase, "session_ref": session_ref,
            "call_id": f"run-{run.id}", "source": ledger_source, "confidence": confidence,
            "observed_at": utcnow(),
            "price_version": str((provider.config or {}).get("price_version") or "") or None,
        }
        actual: dict[str, float] = {}
        tin = int(data.get("tokens_in") or 0)
        tout = int(data.get("tokens_out") or 0)
        for metric, value, suffix in (("input_tokens", tin, "in"), ("output_tokens", tout, "out")):
            if value <= 0:
                continue
            res = await ledger.record_observation(db, {
                **common, "metric": metric, "unit": "tokens", "basis": "delta",
                "value": float(value), "event_key": f"{key_base}:{suffix}",
            })
            actual["tokens"] = actual.get("tokens", 0.0) + float(res.get("delta") or 0.0)
        credits = data.get("credits")
        credits_reported = data.get("credits_reported")
        if isinstance(credits, (int, float)) and not isinstance(credits, bool):
            if credits_reported is True or src != "provider_reported" or credits > 0:
                res = await ledger.record_observation(db, {
                    **common, "metric": "credits", "unit": "credits", "basis": "delta",
                    "value": float(credits), "event_key": f"{key_base}:credits",
                })
                actual["credits"] = actual.get("credits", 0.0) + float(res.get("delta") or 0.0)
        cost = data.get("cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            res = await ledger.record_observation(db, {
                **common, "metric": "cost_usd", "unit": "usd", "currency": "USD", "basis": "delta",
                "source": "estimated" if provider.kind in ("openai_compatible", "codex") or data.get("is_estimated") else ledger_source,
                "confidence": "estimated" if provider.kind in ("openai_compatible", "codex") or data.get("is_estimated") else confidence,
                "value": float(cost), "event_key": f"{key_base}:usd",
            })
            if provider.kind not in ("openai_compatible", "codex") and not data.get("is_estimated"):
                actual["usd"] = actual.get("usd", 0.0) + float(res.get("delta") or 0.0)
        thread_total = data.get("thread_total")
        if isinstance(thread_total, (int, float)) and not isinstance(thread_total, bool) and thread_total >= 0:
            await ledger.record_observation(db, {
                **common, "metric": "tokens", "unit": "tokens", "basis": "thread_total",
                "value": float(thread_total), "event_key": f"{key_base}:thread",
            })
        cache_read = data.get("cache_read_input_tokens")
        if isinstance(cache_read, (int, float)) and cache_read > 0:
            await ledger.record_observation(db, {
                **common, "metric": "cache_read_tokens", "unit": "tokens", "basis": "delta",
                "value": float(cache_read), "event_key": f"{key_base}:cache_read",
            })
        if acc is not None:
            bucket = acc.setdefault("budgetActual", {})
            for unit, value in actual.items():
                bucket[unit] = float(bucket.get(unit) or 0.0) + value

    async def _execute(self, task_id: int) -> None:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None or task.status not in ("pending", "rework"):
                return
            project = await db.get(Project, task.project_id)
            if project is None or project.status != "active":
                await self._precheck_fail(db, task, "project_inactive", "项目不可用或已归档")
                return
            bundle = await self._bundle(db, task)
            role, account, model, provider = bundle["role"], bundle["account"], bundle["model"], bundle["provider"]
            if role is None or account is None or model is None or provider is None:
                await self._precheck_fail(db, task, "role_unbound", "角色未完整绑定平台、账号与模型")
                return

            team = await db.get(Team, task.team_id) if task.team_id else None
            if team is not None and team.archived_at is not None:
                await self._precheck_fail(db, task, "team_archived", "团队已归档")
                return
            if (provider.is_mock or provider.kind == "mock") and not self.settings.allow_mock:
                await self._precheck_fail(db, task, "mock_disabled", "生产环境禁止执行模拟平台")
                return
            if not provider.enabled or not model.available or account.status in ("disabled", "unavailable", "auth_expired", "quota_exceeded"):
                await self._block(db, task, "binding_unavailable", "运行前平台、账号或模型已不可用")
                return
            denial = runtime.task_denial(role, task)
            if denial:
                await self._precheck_fail(db, task, "permission_denied", denial)
                return
            from . import delegation
            try:
                lease = await delegation.check(db,self,task,project)
                if lease and (task.worktree_path or task.branch or task.started_at):
                    raise PermissionError
            except Exception:
                await self._precheck_fail(db,task,"permission_denied","Dot execution grant invalid")
                return
            if find_violations(task.deliverables or [], task.allowed_paths or []):
                await self._precheck_fail(db, task, "permission_denied", "交付物超出任务允许路径")
                return
            classification = self._classify_task(task, role)
            dual_required = await self._dual_required(db, task, role, lease)
            if dual_required and not await self._reviewers_ready(db, task, role):
                await self._precheck_fail(db, task, "security_review_required",
                    "高风险任务需要已配置且可用的独立安全预审与代码审查角色；普通任务可使用按需团队")
                return
            params = self._resolved_params(task, role, model, provider)
            if params["effort"].get("blocked"):
                await self._precheck_fail(db, task, "capability_mismatch",
                                          "模型不支持任务所需的工具调用能力，已阻塞执行，请更换支持工具的模型")
                return
            base_commit = task.base_commit or project.base_commit
            if not base_commit:
                try:
                    base_commit = await git_ops.rev_parse(project.path, project.base_branch)
                except git_ops.GitError as exc:
                    await self._precheck_fail(db, task, "git_error", f"无法解析基准提交：{exc}")
                    return
                task.base_commit = base_commit
            branch = task.branch or git_ops.branch_name_for(task.id)
            wt_path = task.worktree_path or str(
                (Path(project.path) / ".quotaforge" / "worktrees" / f"task-{task.id}").resolve()
            )
            if lease and lease.ceo and (Path(wt_path).exists() or await git_ops.branch_exists(project.path, branch)):
                await self._precheck_fail(db, task, "permission_denied", "授权工作树或分支已存在")
                return
            try:
                await git_ops.worktree_add(project.path, wt_path, branch, base_commit)
            except git_ops.GitError as exc:
                await self._precheck_fail(db, task, "worktree_error", f"无法创建隔离工作区：{exc}")
                return
            task.branch = branch
            task.worktree_path = wt_path
            task.base_commit = base_commit

            deps_summary = await self._dependency_summary(db, task)
            feedback = list(task.feedback or [])
            attempt = task.retry_count + 1
            use_resume = bool(task.resume_requested and task.session_id)
            if lease:
                use_resume = False
            resume_sid = task.session_id if use_resume else None
            task.resume_requested = False
            if not use_resume:
                task.session_id = None
            binding = await sessions.resolve_binding(
                db, project_id=project.id, task_id=task.id, chain_id=f"task:{task.id}", purpose="execute",
                role=role, provider_id=provider.id, account_id=account.id, model_key=model.model_key,
                base_commit=base_commit, candidate_session_id=resume_sid, run_id=None)
            if use_resume and binding["decision"] == "isolate":
                use_resume = False
                resume_sid = None
                task.session_id = None
            elif use_resume and binding.get("sessionId"):
                resume_sid = binding["sessionId"]

            run = TaskRun(
                task_id=task.id, attempt=attempt, phase="execute", status="running",
                role_id=role.id, account_id=account.id, model_id=model.id,
                session_id=resume_sid, worktree_path=wt_path, branch=branch, base_commit=base_commit,
            )
            db.add(run)
            await db.flush()
            if task.started_at is None:
                task.started_at = utcnow()
            task.assigned_account_id = account.id
            task.assigned_model_id = model.id
            await self._set_status(
                db, task, "running",
                detail=f"执行中：{role.name} / {model.model_key}（第 {attempt} 次尝试）",
                error_code=None,
                message=f"开始执行：{role.name} 使用 {model.model_key}（第 {attempt} 次尝试，账号 {account.label}）",
            )
            await db.commit()

            context = {
                "_delegated": bool(lease),
                "feedback": feedback,
                "dependency_summary": deps_summary,
                "attempt": attempt,
                "audit_round": int((task.audit_report or {}).get("round") or 0),
                "execution_params": params,
            }
            # Delegated adapters receive only the inputs pinned by the signed grant.
            pack = None if lease else await self._context_pack_for(task, role, wt_path, base_commit)
            if pack:
                context["context_pack"] = pack
            req = self._request_of(task, project, role, account, model, run.id, "execute", attempt,
                                   wt_path, base_commit, context, resume_sid)
            effort.apply_to_request(req, params)
            adapter = build_adapter(provider, account)
            if provider.kind == "openai_compatible":
                # Re-read the current grant before each round and each tool, including after streamed usage.
                async def authorize_turn():
                    async with self.sf() as current:
                        bound = await current.get(Role, role.id)
                        live = await current.get(Task, task.id)
                        service = await current.get(Provider, provider.id)
                        login = await current.get(Account, account.id)
                        selected = await current.get(ModelRecord, model.id)
                        if (not bound or not live or not service or not service.enabled or not login or not selected
                                or not selected.available or selected.model_key != model.model_key
                                or login.status not in ("active", "unknown") or login.credential_ref != account.credential_ref
                                or service.config != provider.config or live.status != "running"
                                or live.role_id != role.id or live.worktree_path != wt_path
                                or live.allowed_paths != req.allowed_paths or bound.allowed_tools != role.allowed_tools
                                or bound.permissions != role.permissions or bound.model_id != model.id
                                or bound.account_id != account.id or bound.provider_id != provider.id
                                or runtime.task_denial(bound, live)):
                            raise PermissionError
                adapter.authorize_turn = authorize_turn
                from .dot_control import checkpoint
                async def dot_checkpoint(accepted=None):
                    return await checkpoint(self.sf, req.task_id, req.run_id, accepted)
                adapter.dot_checkpoint = dot_checkpoint
            manifest = tools_service.build_manifest(task)
            snapshot = RunSnapshot(
                run_id=run.id, task_id=task.id, phase="execute", provider_kind=provider.kind,
                provider_id=provider.id, account_id=account.id, model_key=model.model_key,
                role_id=role.id, tier=params["tier"]["tier"], params=params,
                guard=params["guard"], manifest=manifest, call_id=f"run-{run.id}",
                session_binding_id=binding.get("bindingId"),
                plan_digest=hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest(),
            )
            db.add(snapshot)
            if binding.get("bindingId"):
                brow = await db.get(SessionBinding, binding["bindingId"])
                if brow is not None:
                    brow.run_id = run.id
            await db.commit()
            guard = watchdog.Watchdog(
                params["tier"]["tier"], overrides=params["guard"]["limits"],
                requested_effort=params["effort"].get("requested"),
                effort_source=str(params["effort"].get("source") or "tier"))
            guard.sent_params = {"effort": params["effort"].get("sent")}
            acc: dict[str, Any] = {"result_text": "", "test_result": None, "error": None,
                                   "session_id": resume_sid, "guard": guard, "plan": params,
                                   "taskType": classification["task_type"], "risk": classification["risk"],
                                   "budgetActual": {}, "budgetUnits": []}
            error_info: dict | None = None
            task_id, run_id = task.id, run.id
            budget_block = await self._reserve_budget(db, task, role, account, model, provider, run, acc)
            if budget_block is not None:
                await db.rollback()
                async with self.sf() as fresh:
                    fresh_task = await fresh.get(Task, task_id)
                    fresh_run = await fresh.get(TaskRun, run_id)
                    if fresh_run is not None:
                        fresh_run.status = "failed"
                        fresh_run.error_code = budget_block[0]
                        fresh_run.error = budget_block[1]
                        fresh_run.finished_at = utcnow()
                    if fresh_task is not None:
                        await self._block(fresh, fresh_task, budget_block[0], budget_block[1],
                                          status="quota_exceeded")
                return
            guard_fired: dict | None = None
            try:
                stream = None
                if use_resume:
                    caps = await adapter.get_capabilities()
                    if caps.get("resume_task") == "available":
                        stream = adapter.resume_task(req)
                    else:
                        task.session_id = None
                        req.session_id = None
                        req.resume = False
                if stream is None:
                    stream = (delegation.restricted(self,adapter,req,lease,acc)
                              if lease else adapter.start_task(req))
                async def handle_event(ev):
                    await self._handle_event(db, task, run, ev, acc, role, account, model, provider)
                    return self._guard_observe(acc, ev, wt_path)
                await watchdog.consume_guarded(stream, guard, handle_event)
                if guard_fired is None and self._should_sync_quota(db, account, provider, acc):
                    await quota_service.sync_after_run(self.sf, self.bus, account.id, provider.id)
                    await self._refresh_account(db, account)
            except watchdog.GuardStopped as exc:
                guard_fired = exc.trigger
            except CapabilityUnavailable:
                acc["error"] = {"code": "capability_unavailable", "message": "平台不支持所需能力", "retryable": False}
            except ProviderError as exc:
                acc["error"] = {"code": exc.code, "message": redact(str(exc)), "retryable": exc.retryable}
                await self._emit(db, task, run.id, "error", redact(str(exc)), {"code": exc.code}, level="error")
            except Exception as exc:  # noqa: BLE001
                acc["error"] = {"code": "provider_error", "message": redact(f"执行异常: {exc}"), "retryable": True}
                await self._emit(db, task, run.id, "error", redact(f"执行异常: {exc}"), {"code": "provider_error"}, level="error")
            acc["guard_fired"] = guard_fired
            await self._settle_budget(db, run.id, acc, (task, run, role, account, model, provider, project))
            if guard_fired is not None:
                await self._guard_stop(db, task, run, acc, guard_fired, adapter)
                await db.commit()
                return
            if acc.get("error"):
                error_info = acc["error"]

            if error_info is not None:
                await self._apply_error(db, task, run, error_info, feedback, acc)
                await db.commit()
                return

            await db.refresh(role)
            denial = runtime.task_denial(role, task)
            if denial:
                await self._apply_error(db, task, run, {"code": "permission_denied", "message": denial,
                                                       "retryable": False}, feedback, acc)
                await db.commit()
                return

            # ---- commit worktree changes -------------------------------------
            try:
                await git_ops.commit_all(wt_path, f"qf: {task.title} (#{task.id}, attempt {attempt})")
            except git_ops.GitError as exc:
                await self._apply_error(db, task, run, {"code": "git_error", "message": str(exc), "retryable": False},
                                        feedback, acc)
                await db.commit()
                return

            reviewed_head = await git_ops.rev_parse(wt_path, "HEAD") if lease and lease.ceo else None
            changed = await git_ops.changed_files(wt_path, base_commit)
            violations = find_violations(changed, task.allowed_paths or [])
            if violations:
                try:
                    await git_ops.revert_paths(wt_path, base_commit, violations)
                except git_ops.GitError as exc:
                    await self._apply_error(db, task, run, {"code": "scope_violation", "message": str(exc), "retryable": False},
                                            feedback, acc)
                    await db.commit()
                    return
                await self._emit(db, task, run.id, "scope_violation",
                                 f"检测到越权修改并已回退：{', '.join(violations)}",
                                 {"paths": violations, "allowed_paths": task.allowed_paths}, level="warning")
                changed = await git_ops.changed_files(wt_path, base_commit)

            # A broad/wildcard task scope cannot conceal protected actual changes.
            if not dual_required and self._strict_risk(task, changed):
                dual_required = True
                if not await self._reviewers_ready(db, task, role):
                    await self._apply_error(db, task, run, {"code":"security_review_required",
                        "message":"实际变更涉及受保护路径，缺少独立安全和代码审查角色，已停止交付", "retryable":False}, feedback, acc)
                    await db.commit()
                    return
            manifest = tools_service.build_manifest(task)
            delivery = await tools_service.verify_delivery(wt_path, base_commit, manifest)
            if not delivery.get("ok"):
                detail = "；".join(f"{e['code']} {e['path']}".strip() for e in delivery.get("errors", [])[:4])
                db.add(Evidence(task_id=task.id, run_id=run.id, kind="manifest", path="", sha256="", size=0,
                                summary=f"交付清单校验未通过：{detail}"[:400], source="engine",
                                payload={"errors": delivery.get("errors", []), "counts": delivery.get("counts", {})}))
                await self._apply_error(db, task, run, {
                    "code": "delivery_manifest_failed",
                    "message": f"交付清单校验未通过：{detail}", "retryable": False}, feedback, acc)
                await db.commit()
                return
            db.add(Evidence(task_id=task.id, run_id=run.id, kind="manifest", path="", sha256="", size=0,
                            summary=f"交付清单通过：{delivery.get('counts')}", source="engine",
                            payload={"counts": delivery.get("counts", {}), "manifest": manifest}))

            if reviewed_head:
                _, diff, _ = await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv",
                    "--no-color", base_commit, reviewed_head, "--"], cwd=wt_path)
                if "Binary files " in diff:
                    diff = ""
            else:
                diff = await git_ops.diff_text(wt_path, base_commit)
            stat = await git_ops.diff_stat(wt_path, base_commit)
            run.diff = diff
            task.diff_stat = stat
            run.summary = clip(acc.get("result_text") or "", 4000)
            task.summary = run.summary

            expected = list(task.deliverables or [])
            if find_violations(expected, task.allowed_paths or []) or (lease and set(expected) != set(changed)):
                await self._apply_error(db, task, run, {"code": "scope_violation", "message": "交付范围与授权不符",
                                                        "retryable": False}, feedback, acc)
                await db.commit()
                return
            if expected:
                deliverables_ok, missing = deliverables_satisfied(wt_path, expected)
            else:
                deliverables_ok = bool(changed)
                missing = [] if deliverables_ok else ["未声明交付物且未产生任何文件变更"]

            verify_timeout = int(await self._setting(db, "verify_timeout_seconds", self.settings.verify_timeout_seconds) or 120)
            extra_forbidden = list(task_config_forbidden(provider.config))
            cmd_results: list[dict] = []
            if reviewed_head:
                # Fixed argv, two commits, no external diff or repository code.
                code, _, _ = await git_ops.run_git(
                    ["diff", "--no-ext-diff", "--no-textconv", "--check", base_commit, reviewed_head, "--"],
                    cwd=wt_path, check=False, timeout=10)
                cmd_results.append(CommandResult("git diff --check", code, code == 0,
                    "差异格式检查通过" if code == 0 else "差异格式检查失败", 0).to_dict())
            functional = "not_run"
            if reviewed_head and lease.rules[task.id]["verify"] and code == 0:
                from . import ceo_scope
                await db.refresh(role)
                if (not lease.valid() or (role.permissions or {}).get("run_commands") is not True
                        or "run_tests" not in (role.allowed_tools or [])):
                    raise PermissionError
                check = await ceo_scope.verify(wt_path, lease.scope, extra_forbidden, project_root=project.path,
                                               checkout_digest=lease.checkout_pins[task.id][ceo_scope.TEST])
                if (not lease.valid() or await git_ops.rev_parse(wt_path, "HEAD") != reviewed_head
                        or await git_ops.is_dirty(wt_path)):
                    check.update(passed=False, output="测试期间工作树或授权发生变化")
                cmd_results.append(check)
                functional = "passed" if check["passed"] else "failed" if check["exit_code"] is not None or check["timed_out"] else "not_run"
            for cmd in (task.verify_commands or []):
                await db.refresh(role)
                denial = runtime.task_denial(role, task)
                if denial:
                    await self._apply_error(db, task, run, {"code": "permission_denied", "message": denial,
                                                           "retryable": False}, feedback, acc)
                    await db.commit()
                    return
                if provider.kind == "openai_compatible":
                    # Never execute generated repository code, package scripts or a shadowed py_compile module.
                    from ..providers.workspace_tools import Workspace
                    try:
                        await adapter.authorize_turn()
                        argv = parse_command(cmd)
                        if len(argv) != 4 or argv[:3] not in (["python", "-m", "py_compile"], ["python3", "-m", "py_compile"]) or not argv[3].endswith(".py"):
                            raise PermissionError
                        result = Workspace(req).call("verify", {"path": argv[3]})
                        cmd_results.append(CommandResult(cmd, None, result == "syntax passed",
                                                         "内置 Python 编译检查：" + result, 0).to_dict())
                    except (PermissionError, ValueError, OSError):
                        cmd_results.append(CommandResult(cmd, None, False, "兼容 API 只允许工作树内 Python 编译检查", 0).to_dict())
                    continue
                res = await run_verify_command(cmd, cwd=wt_path, timeout=verify_timeout,
                                               allowed=set(ALLOWED_BINARIES), extra_forbidden=extra_forbidden)
                cmd_results.append(res.to_dict())
            cmds_ok = all(r["passed"] for r in cmd_results) if cmd_results else True
            adapter_check = acc.get("test_result")
            adapter_ok = True if not adapter_check else bool(adapter_check.get("passed", True))
            passed = bool(deliverables_ok and cmds_ok and adapter_ok)
            test_report = {
                "passed": passed,
                "commands": cmd_results,
                "deliverables": {"expected": expected, "missing": missing, "ok": deliverables_ok},
                "adapter_selfcheck": adapter_check,
                "verified_real_commands": any(type(r.get("exit_code")) is int for r in cmd_results),
                "reviewed_head": reviewed_head,
                "functional_tests": functional if reviewed_head else "unknown",
                "baseline": base_commit if reviewed_head else None,
                "changed": changed if reviewed_head else None,
                "verification_kind": "python-project" if functional != "not_run" else "diff_check" if reviewed_head else "commands" if cmd_results else "existence",
                "checked_at": iso(utcnow()),
                "manifest": {"ok": True, "counts": delivery.get("counts", {})},
            }
            for row in cmd_results:
                exit_code = row.get("exit_code") if isinstance(row.get("exit_code"), int) else None
                db.add(Evidence(
                    task_id=task.id, run_id=run.id, kind="test", path="", sha256="", size=0,
                    command=str(row.get("command") or "")[:500], exit_code=exit_code,
                    summary=str(row.get("output") or "")[:400],
                    source="engine", payload={"passed": row.get("passed"), "timed_out": row.get("timed_out")},
                ))
            task.test_report = test_report
            run.tests = test_report
            run.status = "succeeded" if passed else "failed"
            run.finished_at = utcnow()
            if not passed:
                run.error_code = "tests_failed"
                run.error = "自动测试或交付物检查未通过"
                await self._emit(db, task, run.id, "test_result",
                                 "验证未通过：" + summarize_test_failures(test_report),
                                 test_report, level="warning")
                await self._handle_test_failure(db, task, run, test_report, feedback)
                await db.commit()
                return

            await self._emit(db, task, run.id, "test_result", "项目功能测试通过" if functional == "passed" else "差异格式检查通过，未执行功能测试" if reviewed_head else "检查通过" if cmd_results else "交付物存在，未执行验证命令", test_report)
            for rel in changed[:80]:
                full = Path(wt_path) / rel
                if full.is_file():
                    await self._record_artifact(db, task, run.id, rel, full, wt_path)
            await db.commit()

            if dual_required:
                # Pin the complete reviewed change, not the truncated UI summary.
                dual_head = await git_ops.rev_parse(wt_path, "HEAD")
                _, full_diff, _ = await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv",
                    "--no-color", base_commit, dual_head, "--"], cwd=wt_path)
                if (lease and not lease.valid()) or not full_diff or len(full_diff) > 14000 or "Binary files " in full_diff:
                    await self._set_status(db, task, "failed", "授权失效或变更无法完整预审，请拆分任务",
                                           error_code="security_review_required")
                    await db.commit()
                    return
                test_report = {**test_report, "dual_review_head": dual_head, "dual_review_required": True}
                task.test_report = test_report
                diff = full_diff
                await self._audit_phase(db, task, project, role, wt_path, base_commit, diff, test_report, run,
                                        security=True, required=True)
                await db.commit()
                if (task.status != "auditing" or (lease and not lease.valid())
                        or not (task.audit_report or {}).get("security_pass")
                        or await git_ops.rev_parse(wt_path,"HEAD") != dual_head):
                    await self._set_status(db, task, "failed", "安全预审未通过、变更发生或授权失效，已停止后续审计",
                                           error_code="security_review_failed")
                    await db.commit()
                    return
            elif review.dual_review_required(classification["task_type"],classification["risk"]):
                test_report = {**test_report, "dual_review_required": False,
                               "dual_review_status": "security_unconfigured_manual_only"}
                task.test_report = test_report
            await self._audit_phase(db, task, project, role, wt_path, base_commit, diff, test_report, run,
                                    required=dual_required)
            await db.commit()

    async def _record_artifact(self, db: AsyncSession, task: Task, run_id: int | None, rel: str,
                               full_path: Path, wt_path: str) -> None:
        try:
            digest, size = sha256_file(full_path)
        except OSError:
            return
        prev = await db.scalar(select(func.count(Artifact.id)).where(Artifact.task_id == task.id, Artifact.path == rel))
        art = Artifact(
            project_id=task.project_id, task_id=task.id, run_id=run_id,
            kind=artifact_kind(rel), path=rel, sha256=digest, size=size, version=int(prev or 0) + 1,
            meta={"branch": task.branch, "worktree": wt_path},
        )
        db.add(art)
        await db.flush()
        db.add(Evidence(
            task_id=task.id, run_id=run_id, kind="file", path=rel, sha256=digest, size=size,
            summary=f"交付物 {rel}（v{int(prev or 0) + 1}）", source="engine",
            payload={"artifactKind": artifact_kind(rel), "version": int(prev or 0) + 1},
        ))
        self.bus.publish("artifact", {"artifact": artifact_to_dict(art)})

    async def _apply_error(self, db: AsyncSession, task: Task, run: TaskRun, error_info: dict,
                           feedback: list, acc: dict) -> None:
        code = str(error_info.get("code") or "provider_error")
        msg = clip(redact(str(error_info.get("message") or code)), 600)
        run.status = "failed"
        run.error_code = code
        run.error = msg
        run.finished_at = utcnow()
        run.summary = clip(acc.get("result_text") or run.summary or "", 4000)
        project = await db.get(Project, task.project_id)
        account = await db.get(Account, run.account_id) if run.account_id else None

        if code in ("budget_zero_cap", "budget_frozen", "budget_exceeded", "currency_mismatch",
                    "budget_currency_mismatch", "invalid_reservation", "invalid_actual"):
            task.error_code = code
            await self._set_status(db, task, "quota_exceeded", f"硬预算阻止执行（{code}）：{msg}",
                                   error_code=code)
            return
        if code == "quota_exceeded":
            task.error_code = "quota_exceeded"
            await self._set_status(db, task, "quota_exceeded", f"额度不足：{msg}；任务已暂停等待恢复，未完成任何提交",
                                   error_code="quota_exceeded")
            if account is not None:
                account.status = "quota_exceeded"
                account.status_detail = f"额度不足：{msg}"
                account.quota_updated_at = utcnow()
                self.bus.publish("account_update", {"account_id": account.id})
            return
        if code == "auth_expired":
            task.error_code = "auth_expired"
            await self._set_status(db, task, "blocked", f"授权过期：{msg}；请重新登录或更新凭据后恢复任务",
                                   error_code="auth_expired")
            if account is not None:
                account.status = "auth_expired"
                account.status_detail = f"授权过期：{msg}"
                self.bus.publish("account_update", {"account_id": account.id})
            return
        if code == "cancelled":
            task.finished_at = utcnow()
            await self._set_status(db, task, "cancelled", "执行方确认任务已取消", error_code="cancelled")
            return
        retryable = bool(error_info.get("retryable"))
        if retryable and task.retry_count < task.max_retries:
            task.retry_count += 1
            task.feedback = [*feedback, f"第 {run.attempt} 次执行失败（{code}）：{msg}"][:12]
            task.resume_requested = bool(task.session_id) and code in (
                "provider_crashed", "timeout", "rate_limited", "provider_error", "cli_error", "connection_error")
            task.finished_at = None
            await self._set_status(db, task, "rework",
                                   f"执行失败（{code}），自动重试第 {task.retry_count}/{task.max_retries} 次",
                                   error_code=code)
            await self._emit(db, task, run.id, "retry", f"执行失败（{code}），将自动重试（{task.retry_count}/{task.max_retries}）",
                             {"code": code, "retry_count": task.retry_count})
            return
        task.finished_at = utcnow()
        await self._set_status(db, task, "failed", f"执行失败（{code}）：{msg}；重试次数 {task.retry_count}/{task.max_retries}",
                               error_code=code)

    async def _handle_test_failure(self, db: AsyncSession, task: Task, run: TaskRun, report: dict,
                                   feedback: list) -> None:
        summary = summarize_test_failures(report)
        if task.retry_count < task.max_retries:
            task.retry_count += 1
            task.feedback = [*feedback, f"自动测试未通过：{summary}"][:12]
            task.resume_requested = False
            task.finished_at = None
            await self._set_status(db, task, "rework",
                                   f"验证未通过，自动返工（第 {task.retry_count}/{task.max_retries} 次重试）：{summary}",
                                   error_code="tests_failed")
            await self._emit(db, task, run.id, "retry",
                             f"验证未通过，触发返工（{task.retry_count}/{task.max_retries}）：{summary}",
                             {"retry_count": task.retry_count, "reason": summary})
            return
        task.finished_at = utcnow()
        await self._set_status(db, task, "failed",
                               f"验证未通过且重试次数已用尽（{task.retry_count}/{task.max_retries}）：{summary}",
                               error_code="tests_failed")

    # ------------------------------------------------------------------
    # audit phase
    # ------------------------------------------------------------------
    async def _audit_phase(self, db: AsyncSession, task: Task, project: Project, executor_role: Role,
                           wt_path: str, base_commit: str, diff: str, test_report: dict, exec_run: TaskRun, *, security: bool = False, required: bool = False) -> None:
        plan = await db.get(Plan, task.plan_id) if task.plan_id else None
        gated = required or (plan and plan.planner in ("ceo-v2", "ceo-v3") and (plan.raw or {}).get("delegated_dot"))
        reviewer = None
        if task.team_id:
            reviewer = await db.scalar(
                select(Role).where(Role.team_id == task.team_id, Role.template_key == ("security_engineer" if security else "reviewer")).limit(1)
            )
            if reviewer is not None and reviewer.id == executor_role.id:
                reviewer = None
        if reviewer is None:
            await self._set_status(db, task, "failed" if gated else "awaiting_approval", "团队未配置审计角色，跳过自动审计，等待用户验收",
                                   error_code=None)
            await db.commit()
            return
        account = await db.get(Account, reviewer.account_id) if reviewer.account_id else None
        model = await db.get(ModelRecord, reviewer.model_id) if reviewer.model_id else None
        provider = await db.get(Provider, reviewer.provider_id) if reviewer.provider_id else None
        if (account is None or model is None or provider is None or not provider.enabled
                or not model.available or account.provider_id != provider.id or model.provider_id != provider.id
                or ((provider.is_mock or provider.kind == "mock") and not self.settings.allow_mock)):
            await self._set_status(db, task, "failed" if gated else "awaiting_approval",
                                   "审计角色绑定不完整或平台已停用，转人工验收", error_code=None)
            await db.commit()
            return
        if account.status == "auth_expired":
            await self._set_status(db, task, "blocked",
                                   f"审计账号「{account.label}」授权已过期，请恢复后继续审计",
                                   error_code="auth_expired")
            await self._emit(db, task, exec_run.id, "audit_error", "审计账号授权过期", {"code": "auth_expired"}, level="warning")
            return
        if account.status in ("disabled", "unavailable"):
            await self._set_status(db, task, "blocked", f"审计账号「{account.label}」已停用", error_code="account_disabled")
            return
        quota = await self._quota(db, account)
        if account.status == "quota_exceeded" or (
                quota["limit"] is not None and quota["remaining"] is not None and quota["remaining"] <= 0):
            if account.status != "quota_exceeded":
                account.status = "quota_exceeded"
                account.status_detail = "额度已用尽"
                account.quota_updated_at = utcnow()
            await self._set_status(db, task, "quota_exceeded",
                                   f"审计账号「{account.label}」额度不足（剩余 0 {quota['unit']}），等待恢复后继续审计",
                                   error_code="quota_exceeded")
            self.bus.publish("account_update", {"account_id": account.id})
            return

        audit_round = int((task.audit_report or {}).get("round") or 0) + 1
        run = TaskRun(
            task_id=task.id, attempt=task.retry_count + 1, phase="security" if security else "audit", status="running",
            role_id=reviewer.id, account_id=account.id, model_id=model.id,
            worktree_path=wt_path, branch=task.branch, base_commit=base_commit,
        )
        db.add(run)
        await db.flush()
        audit_purpose = "security" if security else "review"
        binding = await sessions.resolve_binding(
            db, project_id=project.id, task_id=task.id, chain_id=f"task:{task.id}", purpose=audit_purpose,
            role=reviewer, provider_id=provider.id, account_id=account.id, model_key=model.model_key,
            base_commit=base_commit, candidate_session_id=None, run_id=run.id)
        params = self._resolved_params(task, reviewer, model, provider)
        manifest = tools_service.build_manifest(task)
        snapshot = RunSnapshot(
            run_id=run.id, task_id=task.id, phase=audit_purpose, provider_kind=provider.kind,
            provider_id=provider.id, account_id=account.id, model_key=model.model_key,
            role_id=reviewer.id, tier=params["tier"]["tier"], params=params,
            guard=params["guard"], manifest=manifest, call_id=f"run-{run.id}",
            session_binding_id=binding.get("bindingId"),
            plan_digest=hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest(),
        )
        db.add(snapshot)
        await self._set_status(db, task, "auditing",
                               f"待审计：{reviewer.name} / {model.model_key}（第 {audit_round} 轮）",
                               error_code=None)
        await db.commit()

        context = {
            "diff": clip(diff, 14000),
            "test_report": compact_test_report(test_report),
            "audit_round": audit_round,
            "feedback": list(task.feedback or []),
            "execution_params": params,
            "priorReview": list((task.audit_report or {}).get("issues") or [])[:20],
        }
        req = self._request_of(task, project, reviewer, account, model, run.id, "audit", run.attempt,
                               wt_path, base_commit, context, None)
        effort.apply_to_request(req, params)
        adapter = build_adapter(provider, account)
        guard = watchdog.Watchdog(
            params["tier"]["tier"], overrides=params["guard"]["limits"],
            requested_effort=params["effort"].get("requested"),
            effort_source=str(params["effort"].get("source") or "tier"), require_artifact=False)
        guard.sent_params = {"effort": params["effort"].get("sent")}
        acc: dict[str, Any] = {"result_text": "", "test_result": None, "error": None, "session_id": None,
                               "guard": guard, "plan": params, "budgetActual": {}, "budgetUnits": []}
        task_id, run_id = task.id, run.id
        budget_block = await self._reserve_budget(db, task, reviewer, account, model, provider, run, acc)
        if budget_block is not None:
            await db.rollback()
            async with self.sf() as fresh:
                fresh_task = await fresh.get(Task, task_id)
                fresh_run = await fresh.get(TaskRun, run_id)
                if fresh_run is not None:
                    fresh_run.status = "failed"
                    fresh_run.error_code = budget_block[0]
                    fresh_run.error = budget_block[1]
                    fresh_run.finished_at = utcnow()
                if fresh_task is not None:
                    await self._block(fresh, fresh_task, budget_block[0], budget_block[1], status="quota_exceeded")
            return
        lease = None
        guard_fired: dict | None = None
        try:
            from . import delegation
            lease = await delegation.check(db, self, task, project)
            stream = delegation.restricted(self, adapter, req, lease, acc) if lease else adapter.start_task(req)
            async def handle_event(ev):
                await self._handle_event(db, task, run, ev, acc, reviewer, account, model, provider)
                return self._guard_observe(acc, ev, wt_path)
            await watchdog.consume_guarded(stream, guard, handle_event)
            if guard_fired is None and self._should_sync_quota(db, account, provider, acc):
                await quota_service.sync_after_run(self.sf, self.bus, account.id, provider.id)
                await self._refresh_account(db, account)
        except watchdog.GuardStopped as exc:
            guard_fired = exc.trigger
        except CapabilityUnavailable:
            acc["error"] = {"code": "capability_unavailable", "message": "平台不支持审计调用", "retryable": False}
        except Exception as exc:  # Safe, typed diagnostics, including ProviderError.
            acc["error"] = {**audit_diagnostics.from_exception(exc), "retryable": False}
        acc["guard_fired"] = guard_fired
        await self._settle_budget(db, run.id, acc, (task, run, reviewer, account, model, provider, project, exec_run))
        if guard_fired is not None:
            await self._guard_stop(db, task, run, acc, guard_fired, adapter)
            task.audit_report = {"round": audit_round, "verdict": "unavailable",
                                 "summary": f"审计执行被守卫中止：{guard_fired.get('message')}",
                                 "issues": [], "audited_at": iso(utcnow()), "error_code": "guard_triggered"}
            await db.commit()
            return
        error_info = acc.get("error")
        if gated and not error_info:
            try:
                pinned=test_report.get("reviewed_head") or test_report.get("dual_review_head")
                if (not pinned or (lease and not lease.valid()) or await git_ops.rev_parse(wt_path,"HEAD")!=pinned
                        or await git_ops.is_dirty(wt_path)):
                    raise PermissionError
            except (PermissionError,OSError,RuntimeError):
                error_info={**audit_diagnostics.public_error("audit_authority_changed"),"retryable":False}

        if error_info:
            diagnostic = audit_diagnostics.public_error(error_info.get("code"))
            code, msg = diagnostic["code"], diagnostic["message"]
            run.status = "failed"
            run.error_code = code
            run.error = msg
            run.finished_at = utcnow()
            task.audit_report = {"round": audit_round, "verdict": "unavailable", "summary": f"审计执行失败：{msg}",
                                 "issues": [], "audited_at": iso(utcnow()), "error_code": code,
                                 "error_stage": "review_stream"}
            await self._emit(db,task,run.id,"audit_error",msg,
                             {**diagnostic,"stage":"review_stream","audit_round":audit_round},level="warning")
            if code == "quota_exceeded":
                account.status = "quota_exceeded"
                account.status_detail = f"审计调用额度不足：{msg}"
                account.quota_updated_at = utcnow()
                await self._set_status(db, task, "quota_exceeded",
                                       f"审计阶段额度不足：{msg}；等待恢复后继续", error_code="quota_exceeded")
                self.bus.publish("account_update", {"account_id": account.id})
                await db.commit()
            elif code == "auth_expired":
                account.status = "auth_expired"
                account.status_detail = f"审计调用授权过期：{msg}"
                await self._set_status(db, task, "blocked",
                                       f"审计阶段授权过期：{msg}", error_code="auth_expired")
                self.bus.publish("account_update", {"account_id": account.id})
                await db.commit()
            else:
                await self._set_status(db, task, "failed" if gated else "awaiting_approval",
                                       f"审计执行失败（{code}）：{msg}", error_code=code)
                await db.commit()
            return

        text = str(acc.get("result_text") or "")
        run.summary = "已接收最终审查报告，等待校验" if gated else clip(text, 4000)
        try:
            head_sha = await git_ops.rev_parse(wt_path, "HEAD")
        except git_ops.GitError:
            head_sha = base_commit
        if gated:
            from .delivery_protocol import no_protocol, unique_object
            try:
                no_protocol(text)
                parsed=json.loads(text,object_pairs_hook=unique_object)
                def check_strings(value):
                    if isinstance(value,str):
                        no_protocol(value)
                    elif isinstance(value,list):
                        for v in value: check_strings(v)
                    elif isinstance(value,dict):
                        for k,v in value.items():
                            no_protocol(k); check_strings(v)
                check_strings(parsed)
                if not isinstance(parsed,dict):
                    parsed=None
            except (ValueError,RecursionError,ProviderError):
                parsed=None
        else:
            parsed, _ = review._parse(text) if text.strip() else (None, "")
        expected_review_role = review.SECURITY_ROLE if security else review.CODE_ROLE
        if review.is_new_format(parsed):
            # Evidence-bound structured review (P1-04): invalid output or missing
            # fields can never pass; reviewer independence is checked explicitly.
            lead_reviewer_role_id = None
            if not security:
                from ..models import ReviewDecision
                lead = await db.scalar(
                    select(ReviewDecision).where(ReviewDecision.task_id == task.id,
                                                ReviewDecision.reviewer_role == review.SECURITY_ROLE)
                    .order_by(ReviewDecision.id.desc()).limit(1)
                )
                lead_reviewer_role_id = lead.reviewer_role_id if lead is not None else None
            recorded = await review.record_decision(
                db, task_id=task.id, run_id=run.id,
                reviewer_name=reviewer.name, reviewer_role=expected_review_role,
                reviewer_role_id=reviewer.id, executor_role_id=executor_role.id,
                base_sha=base_commit, head_sha=head_sha, diff=diff, report=parsed, legacy=False,
                lead_reviewer_role_id=lead_reviewer_role_id,
                executor_name=executor_role.name,
                session_id=run.session_id, executor_session_id=exec_run.session_id,
            )
            validation = recorded["validation"]
            action = review.next_action(validation)
            decision = str(validation.get("decision") or "invalid")
            mapped_verdict = {"pass": "pass", "rework": "rework"}.get(action, "blocked")
            errors = list(validation.get("errors") or [])
            findings = list(validation.get("findings") or [])
            summary = "审查通过" if action == "pass" else (
                f"审查要求返工（{decision}）" if action == "rework" else
                f"审查报告无效，拒绝通过（{','.join(errors[:4])}）" if action == "invalid" else "审查阻断（blocked）")
            run.audit = {"verdict": mapped_verdict, "decision": decision, "summary": summary,
                         "issues": findings, "errors": errors, "review_id": recorded["review"]["id"]}
            run.status = "succeeded" if action == "pass" else "failed"
            if action == "invalid":
                run.error_code = "review_invalid"
                run.error = "；".join(errors[:6])[:400]
            elif action == "blocked":
                run.error_code = "audit_blocked"
                run.error = summary
            elif action == "rework":
                run.error_code = "audit_rework"
                run.error = summary
            run.finished_at = utcnow()
            task.audit_report = {
                "round": audit_round, "verdict": mapped_verdict, "summary": summary,
                "issues": findings, "raw_text": "" if gated else clip(text, 3000), "audited_at": iso(utcnow()),
                "model_key": model.model_key, "reviewer_role_id": reviewer.id,
                "reviewer_name": reviewer.name, "decision": decision,
                "errors": errors, "review_id": recorded["review"]["id"],
                "base_sha": base_commit, "head_sha": head_sha,
                "diff_digest": review.diff_digest(diff),
            }
            await self._emit(db, task, run.id, "audit",
                             f"审查结论（{decision}）：{summary}",
                             task.audit_report, level="info" if action == "pass" else "warning")
            if action == "invalid":
                task.finished_at = utcnow()
                await self._set_status(db, task, "failed",
                                       f"审查报告无效（{','.join(errors[:6]) or 'unparsable'}），已拒绝通过",
                                       error_code="review_invalid")
                await db.commit()
                return
            if security:
                task.audit_report = dict(task.audit_report, security_pass=(action == "pass"))
                await db.commit()
                return
            if action == "blocked":
                task.finished_at = utcnow()
                await self._set_status(db, task, "failed", f"审查阻断：{summary}", error_code="audit_blocked")
                await db.commit()
                return
            if action == "rework":
                await self._finish_rework(db, task, {"verdict": "rework", "summary": summary, "issues": findings})
                await db.commit()
                return
            await self._set_status(db, task, "awaiting_approval", "审计通过，等待用户验收后合并", error_code=None)
            await db.commit()
            if not lease:
                await self._maybe_auto_merge(db, task)
            return

        verdict = parse_audit_verdict(text, strict=gated) if not gated or parsed is not None else None
        run.status = "succeeded" if verdict is not None else "failed"
        if verdict is None:
            run.error_code = "audit_unparsable"
            run.error = "审计输出无法解析为 JSON"
        run.finished_at = utcnow()
        if verdict is None:
            task.audit_report = {"round": audit_round, "verdict": "unknown",
                                 "summary": "审计输出无法解析为约定的 JSON，转人工验收",
                                 "issues": [], "raw_text": "" if gated else clip(text, 3000), "audited_at": iso(utcnow()),
                                 "model_key": model.model_key, "reviewer_role_id": reviewer.id,
                                 "error_code": "audit_unparsable", "error_stage": "review_parse"}
            await self._emit(db, task, run.id, "audit_error",audit_diagnostics.MESSAGES["audit_unparsable"],
                             {"code":"audit_unparsable","stage":"review_parse"},level="warning")
            await self._emit(db, task, run.id, "audit",
                             "审计输出无法解析为 JSON，转人工验收", task.audit_report, level="warning")
            await self._set_status(db, task, "failed" if gated else "awaiting_approval", "审计输出无法解析，等待用户验收", error_code="audit_unparsable")
            await db.commit()
            return

        prior_security_id = None
        if not security:
            from ..models import ReviewDecision
            lead = await db.scalar(select(ReviewDecision).where(
                ReviewDecision.task_id == task.id, ReviewDecision.reviewer_role == review.SECURITY_ROLE
            ).order_by(ReviewDecision.id.desc()).limit(1))
            prior_security_id = lead.reviewer_role_id if lead is not None else None
        recorded = await review.record_decision(
            db, task_id=task.id, run_id=run.id,
            reviewer_name=reviewer.name, reviewer_role=expected_review_role,
            reviewer_role_id=reviewer.id, executor_role_id=executor_role.id,
            base_sha=base_commit, head_sha=head_sha, diff=diff, report=verdict, legacy=True,
            executor_name=executor_role.name,
            session_id=run.session_id, executor_session_id=exec_run.session_id,
            lead_reviewer_role_id=prior_security_id,
        )
        if not recorded["validation"]["valid"]:
            run.status = "failed"
            run.error_code = "review_not_independent"
            run.error = "审计角色或会话不独立"
            run.audit = {"verdict": "invalid", "issues": verdict["issues"]}
            await self._set_status(db, task, "failed", run.error, error_code=run.error_code)
            await db.commit()
            return
        run.audit = verdict
        task.audit_report = {
            "round": audit_round, "verdict": verdict["verdict"], "summary": verdict["summary"],
            "issues": verdict["issues"], "raw_text": "" if gated else clip(text, 3000), "audited_at": iso(utcnow()),
            "model_key": model.model_key, "reviewer_role_id": reviewer.id, "reviewer_name": reviewer.name,
            "legacy_format": True, "review_id": recorded["review"]["id"],
        }
        await self._emit(db, task, run.id, "audit",
                         f"审计结论：{'通过' if verdict['verdict'] == 'pass' else '需要返工'} — {verdict['summary']}",
                         task.audit_report, level="info" if verdict["verdict"] == "pass" else "warning")

        if security:
            # A pass is local to this execution; no completion/merge path here.
            task.audit_report = dict(task.audit_report, security_pass=verdict["verdict"] == "pass")
            await db.commit()
            return

        if verdict["verdict"] == "rework":
            await self._finish_rework(db, task, verdict)
            await db.commit()
            return

        await self._set_status(db, task, "awaiting_approval", "审计通过，等待用户验收后合并", error_code=None)
        await db.commit()
        if not lease:
            await self._maybe_auto_merge(db, task)

    async def _finish_rework(self, db: AsyncSession, task: Task, verdict: dict) -> None:
        if task.retry_count < task.max_retries:
            task.retry_count += 1
            task.feedback = [*list(task.feedback or []), *audit_feedback_items(verdict)][:12]
            task.resume_requested = False
            task.finished_at = None
            await self._set_status(db, task, "rework",
                                   f"审计要求返工（第 {task.retry_count}/{task.max_retries} 次重试）：{verdict['summary']}",
                                   error_code="audit_rework")
        else:
            task.finished_at = utcnow()
            await self._set_status(db, task, "failed",
                                   f"审计未通过且重试次数已用尽（{task.retry_count}/{task.max_retries}）：{verdict['summary']}",
                                   error_code="audit_rejected")

    async def _maybe_auto_merge(self, db: AsyncSession, task: Task) -> None:
        require = await self._setting(db, "require_merge_approval", self.settings.require_merge_approval)
        if require or (task.test_report or {}).get("dual_review_required") or (
                (task.test_report or {}).get("dual_review_status") == "security_unconfigured_manual_only"):
            return
        try:
            await self.merge_task(task.id, actor="auto", note="设置已关闭人工审批，自动合并")
        except EngineError as exc:
            logger.warning("auto merge failed for task %s: %s", task.id, exc)

    # ------------------------------------------------------------------
    # user operations
    # ------------------------------------------------------------------
    async def _cancel_adapter(self, task_id: int) -> None:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                return
            run = await db.scalar(select(TaskRun).where(TaskRun.task_id == task_id, TaskRun.status == "running")
                                  .order_by(TaskRun.id.desc()).limit(1))
            if run and run.phase in ("security", "audit"):
                account = await db.get(Account, run.account_id) if run.account_id else None
                if account and run.session_id:
                    try:
                        adapter = build_adapter(await db.get(Provider, account.provider_id), account)
                        await adapter.cancel_task(run.session_id)
                    except Exception:
                        pass
                return
            if not task.session_id:
                return
            bundle = await self._bundle(db, task)
            if not bundle["provider"] or not bundle["account"]:
                return
            try:
                adapter = build_adapter(bundle["provider"], bundle["account"])
                await adapter.cancel_task(task.session_id)
            except (CapabilityUnavailable, Exception):
                pass

    def _release_runner(self, task_id: int) -> None:
        """Only the runner that owns the active slot may clear it.

        A cancelled or finished runner must never evict a newer entry written for
        the same task id (for example a replacement slot installed while stopping).
        """
        if self._active.get(task_id) is asyncio.current_task():
            self._active.pop(task_id, None)

    def _mark_control(self, task_id: int, reason: str) -> None:
        """Record why an active run is being interrupted; cancel wins over pause/shutdown."""
        if self._control.get(task_id) == "cancel" and reason != "cancel":
            return
        self._control[task_id] = reason

    async def _interrupt_active(self, task_id: int, reason: str) -> None:
        self._mark_control(task_id, reason)
        await self._cancel_adapter(task_id)
        runner = self._active.get(task_id)
        if runner is not None and not runner.done():
            runner.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(runner), timeout=8)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    async def _cleanup_worktree(self, db: AsyncSession, task: Task) -> None:
        project = await db.get(Project, task.project_id)
        if project is not None and task.worktree_path:
            await git_ops.worktree_remove(project.path, task.worktree_path, task.branch)
        task.worktree_path = None
        task.branch = None

    async def pause_task(self, task_id: int) -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task_id in self._active:
                pass
            elif task.status in ("pending", "rework"):
                await self._set_status(db, task, "paused", "用户暂停（尚未开始执行）")
                await db.commit()
                return task
            else:
                raise EngineError(f"当前状态（{task.status}）不能暂停", "invalid_state", 409)
        await self._interrupt_active(task_id, "pause")
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is not None and task.status in ("running", "auditing"):
                # Runner may not have processed cancellation yet; force state.
                await self._set_status(db, task, "paused", "用户暂停，保留会话与工作区")
                await db.commit()
            return task

    async def cancel_task(self, task_id: int) -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task.status in ("done", "cancelled"):
                raise EngineError(f"任务已处于终态（{task.status}），不能取消", "invalid_state", 409)
            active = task_id in self._active
            if not active:
                if task.status == "failed" and task.error_code != "merge_conflict":
                    raise EngineError("失败任务无需取消，可重试或删除", "invalid_state", 409)
                await self._set_status(db, task, "cancelled",
                                       "用户取消" if task.status != "failed" else "用户放弃合并冲突的任务，已清理隔离工作区")
                task.finished_at = utcnow()
                await self._cleanup_worktree(db, task)
                await db.commit()
                return task
        await self._interrupt_active(task_id, "cancel")
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is not None and task.status not in ("cancelled", "done", "failed"):
                await self._set_status(db, task, "cancelled", "用户取消")
                task.finished_at = utcnow()
                await self._cleanup_worktree(db, task)
                await db.commit()
            return task

    async def resume_task(self, task_id: int) -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task.status not in ("paused", "quota_exceeded", "blocked"):
                raise EngineError(f"当前状态（{task.status}）不能恢复；失败任务请使用重试", "invalid_state", 409)
            if task.error_code == "dependency_blocked":
                ok, _ = await self._deps_done(db, task)
                if not ok:
                    raise EngineError("前置任务尚未全部完成，暂时无法恢复", "deps_pending", 409)
            else:
                bundle = await self._bundle(db, task)
                account = bundle["account"]
                if account is not None:
                    if account.status == "auth_expired":
                        raise EngineError("账号仍处于授权过期状态，请先在「平台与账号」更新凭据并检查连接", "auth_expired", 409)
                    if account.status == "disabled":
                        raise EngineError("账号已停用，请先启用账号", "account_disabled", 409)
                    quota = await self._quota(db, account)
                    if account.status == "quota_exceeded":
                        raise EngineError(
                            "账号仍处于额度不足状态，请补充额度、调整角色绑定或使用「重新分配」后再恢复任务",
                            "quota_exceeded", 409)
                    if self._quota_exhausted(account, quota):
                        raise EngineError(
                            f"账号额度仍然不足（{self._quota_summary(quota)}），请补充额度或调整角色绑定",
                            "quota_exceeded", 409)
                    await self._notify_quota(db, account, quota)
            task.resume_requested = bool(task.session_id)
            await self._set_status(db, task, "pending", "用户恢复，等待调度继续执行", error_code=None)
            await db.commit()
            self.notify()
            return task

    async def _refresh_account(self, db: AsyncSession, account: Account) -> None:
        """Re-read the account row after an out-of-band quota sync (keep the session coherent)."""
        try:
            await db.refresh(account)
        except Exception:  # pragma: no cover
            logger.debug("refresh account failed", exc_info=True)

    def _should_sync_quota(self, db: AsyncSession, account: Account, provider: Provider, acc: dict) -> bool:
        """Refresh official quota blocks after a run on a real provider (skip mock & after quota errors)."""
        err = acc.get("error") or {}
        if err.get("code") in ("quota_exceeded", "rate_limited"):
            return False
        return bool(provider is not None and not provider.is_mock and account is not None)

    def _model_is_api_money(self, provider: Provider, account: Account) -> bool:
        return bool(provider.is_mock is False and (
            account.auth_mode == "api_key" or provider.kind == "openai_compatible"
        ) and provider.kind != "workbuddy")

    async def reassign_candidates(self, db: AsyncSession, task: Task, source: str = "") -> list[dict]:
        """Legal alternatives for a task: same provider, another enabled account with remaining quota.

        Never crosses platforms, never touches an exhausted/expired account's official limits;
        a candidate must be ``active`` and, when quota is known, not exhausted.
        """
        role = await db.get(Role, task.role_id) if task.role_id else None
        if role is None or role.provider_id is None or role.account_id is None:
            return []
        provider = await db.get(Provider, role.provider_id)
        source_account = await db.get(Account, role.account_id)
        model = await db.get(ModelRecord, role.model_id) if role.model_id else None
        if provider is None or source_account is None or not provider.enabled:
            return []
        accounts = (await db.execute(
            select(Account).where(Account.provider_id == provider.id, Account.id != source_account.id)
            .order_by(Account.id))).scalars().all()
        goal_text = str(task.goal or "")
        task_complexity = "complex" if len(goal_text) > 600 else ("standard" if len(goal_text) > 120 else "simple")
        existing_runs = set((await db.execute(
            select(TaskRun.account_id).where(TaskRun.task_id == task.id))).scalars().all())
        now = utcnow()
        out: list[dict] = []
        for acc in accounts:
            if acc.status not in ("active", "unknown"):
                continue
            quota = await self._quota(db, acc)
            if self._quota_exhausted(acc, quota):
                continue
            block = quota_model.pick_scheduling_block(quota.get("blocks") or [])
            reason_parts = [f"剩余 {quota.get('remaining')} {quota.get('unit')}"
                            if quota.get("remaining") is not None else "额度未知（不阻断）"]
            if quota.get("next_reset_at"):
                reason_parts.append(f"最近窗口重置 {quota['next_reset_at']}")
            if quota.get("expiring"):
                reason_parts.append("含即将到期额度块")
            score = quota_model.account_priority(
                blocks=quota.get("blocks") or [],
                model_capabilities=list(model.capabilities or []) if model else [],
                model_context_window=model.context_window if model else None,
                role_key=role.template_key,
                task_complexity=task_complexity,
                now=now,
                is_mock=bool(provider.is_mock),
                is_api_money=self._model_is_api_money(provider, acc),
            )
            out.append({
                "account_id": acc.id, "label": acc.label, "status": acc.status,
                "remaining": quota.get("remaining"), "unit": quota.get("unit"),
                "quota_source": quota.get("source"), "next_reset_at": quota.get("next_reset_at"),
                "expiring": bool(quota.get("expiring")), "used_before": acc.id in existing_runs,
                "score": score, "reason": "；".join(reason_parts),
                "status_detail": acc.status_detail,
            })
        out.sort(key=lambda c: (c["score"], 0 if c["used_before"] else 1, -c["account_id"]), reverse=True)
        return out

    async def reassign_task(self, task_id: int, account_id: int, actor: str = "user", note: str = "") -> Task:
        """User-approved legal reallocation to another account on the same platform.

        Records an explicit Approval, never bypasses platform limits: only an active account
        with remaining quota is accepted and the task is requeued.
        """
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task.status not in ("quota_exceeded", "blocked", "pending", "paused"):
                raise EngineError(f"当前状态（{task.status}）不能重新分配", "invalid_state", 409)
            role = await db.get(Role, task.role_id) if task.role_id else None
            if role is None or role.provider_id is None:
                raise EngineError("任务未绑定角色或平台", "role_unbound", 409)
            old_account = await db.get(Account, role.account_id) if role.account_id else None
            new_account = await db.get(Account, account_id)
            if new_account is None:
                raise EngineError("目标账号不存在", "not_found", 404)
            if new_account.provider_id != role.provider_id:
                raise EngineError("只能重新分配到同一平台下的其他账号，不能跨平台绕过额度限制", "invalid_account", 409)
            if not await self._provider_enabled(role.provider_id):
                raise EngineError("绑定平台已被禁用，不能重新分配", "provider_disabled", 409)
            if old_account is not None and new_account.id == old_account.id:
                raise EngineError("目标账号与当前绑定账号相同", "invalid_account", 409)
            if new_account.status not in ("active", "unknown"):
                raise EngineError(f"目标账号当前状态为 {new_account.status}，不可用于执行", "account_unavailable", 409)
            quota = await self._quota(db, new_account)
            if self._quota_exhausted(new_account, quota):
                raise EngineError("目标账号额度不可用（已用尽），请先补充额度或选择其他账号", "quota_exceeded", 409)
            role.account_id = new_account.id
            old_label = old_account.label if old_account else "?"
            db.add(Approval(task_id=task.id, action="reassign", actor=actor,
                            note=clip(f"账号 {old_label} → {new_account.label}: {note}", 1000)))
            await self._emit(db, task, None, "reassign",
                             f"用户批准重新分配：{old_label} → {new_account.label}（同平台合法切换，不绕过平台限制）",
                             {"from_account_id": old_account.id if old_account else None,
                              "to_account_id": new_account.id, "actor": actor, "note": note})
            task.error_code = None
            await self._set_status(db, task, "pending", "已重新分配到其他账号，等待调度继续执行")
            await db.commit()
            self.notify()
            return task

    async def approve_overrun(self, task_id: int, approved: bool = True, actor: str = "user", note: str = "",
                              scope: str = "task") -> Task:
        """Record a user decision on continuing a task/account past its budget.

        ``scope`` is ``"task"`` (default) or ``"account"``; an account-scoped approval marks
        the bound account so other tasks bound to that account are not blocked by its budget
        (and an account-budget block on the current task is released). Task-scoped approval
        never touches the account flag, so it cannot lift the account budget for anything else.
        """
        if scope not in ("task", "account"):
            raise EngineError("scope 仅支持 task 或 account", "invalid_request", 400)
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            db.add(Approval(task_id=task.id,
                            action=("overrun_approve" if approved else "overrun_reject")
                            + ("_account" if scope == "account" else ""),
                            actor=actor, note=clip(note, 1000)))
            report = dict(task.audit_report or {})
            report["budget_overrun_approved"] = bool(approved)
            report["budget_overrun_scope"] = scope
            report["budget_overrun_decided_at"] = iso(utcnow())
            task.audit_report = report
            bundle = await self._bundle(db, task)
            account = bundle["account"]
            if account is not None and scope == "account":
                cfg = dict(account.config or {})
                cfg["budget_overrun_approved"] = bool(approved)
                account.config = cfg
            # Only a task actually paused by a budget check is touched here; quota_exhausted
            # tasks from official quota sync stay as they are. A budget-paused task is always
            # released to ``pending`` when the user approves: if the other budget (task vs
            # account) still blocks, the scheduler will immediately re-block it with the
            # accurate remaining blocker on its next tick.
            if approved and task.status == "quota_exceeded" and task.error_code in _BUDGET_CODES:
                await self._set_status(db, task, "pending", "用户已批准超预算继续执行")
            await self._emit(db, task, None, "budget_overrun",
                             ("用户批准超出预算继续执行" if approved else "用户未批准超预算")
                             + ("（范围：账号）" if scope == "account" else "（范围：任务）"),
                             {"approved": approved, "actor": actor, "note": note, "scope": scope},
                             level="info" if approved else "warning")
            await db.commit()
            self.notify()
            return task

    async def retry_task(self, task_id: int) -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task.status not in ("failed",):
                raise EngineError(f"当前状态（{task.status}）不能重试；请使用恢复或返工", "invalid_state", 409)
            if task.error_code == "merge_conflict":
                raise EngineError("合并冲突请先解决冲突，再使用「重试合并」", "merge_conflict", 409)
            task.max_retries = max(task.max_retries, task.retry_count) + 1
            task.resume_requested = False
            task.session_id = None
            task.finished_at = None
            task.feedback = [*list(task.feedback or []), "用户手动重试"][:12]
            await self._set_status(db, task, "rework",
                                   f"用户手动重试（允许重试上限调整为 {task.max_retries}）", error_code=None)
            await db.commit()
            self.notify()
            return task

    async def reject_task(self, task_id: int, note: str = "", actor: str = "user") -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            if task.status != "awaiting_approval":
                raise EngineError("仅待审批任务可以被驳回", "invalid_state", 409)
            db.add(Approval(task_id=task.id, action="reject", actor=actor, note=clip(note, 1000)))
            if task.retry_count < task.max_retries:
                task.retry_count += 1
                task.feedback = [*list(task.feedback or []), f"用户验收驳回：{note or '未填写原因'}"][:12]
                task.resume_requested = False
                task.finished_at = None
                await self._set_status(db, task, "rework",
                                       f"用户驳回，返工（第 {task.retry_count}/{task.max_retries} 次重试）：{note or '未填写原因'}",
                                       error_code="user_rejected")
            else:
                task.finished_at = utcnow()
                await self._set_status(db, task, "cancelled",
                                       f"用户驳回且重试次数已用尽：{note or '未填写原因'}", error_code="user_rejected")
                await self._cleanup_worktree(db, task)
            await db.commit()
            self.notify()
            return task

    async def merge_task(self, task_id: int, actor: str = "user", note: str = "") -> Task:
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                raise EngineError("任务不存在", "not_found", 404)
            allowed = task.status == "awaiting_approval" or (
                task.status == "failed" and task.error_code == "merge_conflict")
            if not allowed:
                raise EngineError(f"当前状态（{task.status}）不能审批合并", "invalid_state", 409)
            if find_violations(task.deliverables or [], task.allowed_paths or []):
                raise EngineError("交付物超出任务允许路径", "permission_denied", 403)
            if not task.branch or not task.worktree_path:
                raise EngineError("任务缺少分支或工作区信息，无法合并", "invalid_state", 409)
            project = await db.get(Project, task.project_id)
            if project is None:
                raise EngineError("项目不存在", "not_found", 404)
            message = f"qf: merge {task.title} (#{task.id})"
            try:
                role = await db.get(Role, task.role_id) if task.role_id else None
                if not role or role.team_id != task.team_id or runtime.task_denial(role, task):
                    raise EngineError("执行角色已失去权限，请重新检查任务", "permission_denied", 409)
                head = await git_ops.rev_parse(project.path, task.branch)
                plan = await db.get(Plan, task.plan_id) if task.plan_id else None
                is_ceo = bool(plan and plan.planner in ("ceo-v2", "ceo-v3") and plan.raw.get("delegated_dot"))
                test_report = task.test_report or {}
                if actor == "auto" and test_report.get("dual_review_status") == "security_unconfigured_manual_only":
                    raise EngineError("未配置独立安全审查，必须由用户检查后合并", "permission_denied", 403)
                _, files, _ = await git_ops.run_git(
                    ["diff", "--name-only", "--no-renames", "-z", task.base_commit, head], cwd=project.path)
                changed = [p for p in files.split("\0") if p]
                if is_ceo or test_report.get("dual_review_required") or self._strict_risk(task, changed):
                    runs = list(await db.scalars(select(TaskRun).where(TaskRun.task_id == task.id)
                                                 .order_by(TaskRun.id.desc()).limit(3)))
                    if is_ceo and plan.planner=="ceo-v3":
                        from .audit_recovery import pinned_review
                        try:
                            await pinned_review(db,task,project,plan)
                        except (ValueError,PermissionError,OSError,RuntimeError) as exc:
                            raise EngineError("原始交付、测试或独立审查证据无效", "permission_denied", 403) from exc
                        if actor=="auto":
                            raise EngineError("须人工批准", "permission_denied", 403)
                    elif (actor == "auto" or await git_ops.rev_parse(project.path, project.base_branch) != task.base_commit
                            or head != (test_report.get("reviewed_head") if is_ceo else test_report.get("dual_review_head"))
                            or [r.phase for r in runs] != ["audit", "security", "execute"]
                            or len({r.role_id for r in runs}) != 3
                            or any(r.status != "succeeded" for r in runs)
                            or any((r.audit or {}).get("verdict") != "pass" for r in runs[:2])):
                        raise EngineError("需对当前提交完成安全预审、独立审计和人工批准", "permission_denied", 403)
                if find_violations(changed, task.allowed_paths):
                    raise EngineError("分支包含工作范围外的修改", "scope_violation", 409)
                sha = await git_ops.merge_branch(project.path, project.base_branch, head, message)
            except git_ops.DirtyWorktreeError as exc:
                raise EngineError(str(exc), "dirty_worktree", 409) from exc
            except git_ops.MergeConflictError as exc:
                task.status = "failed"
                task.error_code = "merge_conflict"
                task.status_detail = f"合并冲突：{exc}；工作区与分支已保留，可手动解决后重试合并"
                task.merged_at = None
                await self._emit(db, task, None, "merge_conflict", str(exc), {"branch": task.branch}, level="error")
                self.bus.publish("task_status", {"task_id": task.id, "project_id": task.project_id,
                                                 "status": "failed", "error_code": "merge_conflict"})
                await db.commit()
                raise EngineError(str(exc), "merge_conflict", 409) from exc
            except git_ops.GitError as exc:
                raise EngineError(str(exc), "git_error", 500) from exc

            now = utcnow()
            task.status = "done"
            task.merged_at = now
            task.merge_commit = sha
            task.approved_at = task.approved_at or now
            task.finished_at = now
            task.error_code = None
            task.status_detail = f"已合并到 {project.base_branch}（{sha[:8]}）；未推送到远程"
            project.base_commit = sha
            db.add(Approval(task_id=task.id, action="approve", actor=actor, note=clip(note, 1000)))
            await self._emit(db, task, None, "merge",
                             f"已合并分支 {task.branch} 到 {project.base_branch}（提交 {sha[:8]}），未推送远程",
                             {"merge_commit": sha, "base_branch": project.base_branch, "actor": actor})
            await git_ops.worktree_remove(project.path, task.worktree_path, task.branch)
            self.bus.publish("task_status", {"task_id": task.id, "project_id": task.project_id,
                                             "status": "done", "detail": task.status_detail})
            self.bus.publish("project_update", {"project_id": project.id})
            await db.commit()
            return task

    async def _handle_cancel(self, task_id: int) -> None:
        reason = self._control.pop(task_id, None) or ("shutdown" if self._stopping else "cancel")
        async with self.sf() as db:
            task = await db.get(Task, task_id)
            if task is None:
                return
            runs = await db.execute(select(TaskRun).where(TaskRun.task_id == task_id, TaskRun.status == "running"))
            reason_text = {"pause": "用户暂停", "cancel": "用户取消", "shutdown": "应用关闭"}.get(reason, reason)
            for run in runs.scalars().all():
                run.status = "cancelled" if reason == "cancel" else "interrupted"
                run.finished_at = utcnow()
                run.error = reason_text
            if reason == "pause":
                await self._set_status(db, task, "paused", "用户暂停，保留会话与工作区；恢复后继续")
            elif reason == "cancel":
                task.finished_at = utcnow()
                await self._set_status(db, task, "cancelled", "用户取消，已清理隔离工作区")
                await self._cleanup_worktree(db, task)
            else:
                task.resume_requested = bool(task.session_id)
                task.finished_at = None
                await self._set_status(db, task, "pending", "应用关闭，状态与成果已保存，重启后自动恢复")
            await db.commit()
            self.bus.publish("task_status", {"task_id": task_id, "project_id": task.project_id, "status": task.status})


def summarize_test_failures(report: dict) -> str:
    parts: list[str] = []
    for cmd in report.get("commands") or []:
        if not cmd.get("passed"):
            out = (cmd.get("output") or "").strip().splitlines()
            tail = " | ".join(out[-3:]) if out else f"exit={cmd.get('exit_code')}"
            parts.append(f"命令 `{cmd.get('command')}` 未通过（exit={cmd.get('exit_code')}）：{clip(tail, 240)}")
    missing = (report.get("deliverables") or {}).get("missing") or []
    if missing:
        parts.append(f"缺少交付物：{', '.join(missing)}")
    adapter = report.get("adapter_selfcheck") or {}
    if adapter and not adapter.get("passed", True):
        fails = adapter.get("failures") or []
        parts.append("执行方自检未通过" + (f"：{'；'.join(str(x) for x in fails)}" if fails else ""))
    return "；".join(parts) or "验证未通过"


def compact_test_report(report: dict) -> dict:
    return {
        "passed": report.get("passed"),
        "commands": [{"command": c.get("command"), "passed": c.get("passed"),
                      "exit_code": c.get("exit_code"), "output": clip(c.get("output") or "", 1500)}
                     for c in (report.get("commands") or [])],
        "deliverables": report.get("deliverables"),
    }


def task_config_forbidden(provider_config: dict) -> list[str]:
    """Extra substrings to reject in commands from provider config (defensive, optional)."""
    raw = provider_config.get("forbidden_command_tokens") if isinstance(provider_config, dict) else None
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return []
