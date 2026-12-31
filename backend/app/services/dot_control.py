"""Dot scheduling and bounded per-execution user messages."""
import hashlib
import json
from time import time as now_seconds

from sqlalchemy import select, text

from ..models import AppSetting, Plan, Task, TaskEvent, TaskRun
from ..secrets_store import redact
from ..utils import iso
from .planner import validate_dag


async def record(db, task, kind, payload, run=None):
    event = TaskEvent(project_id=task.project_id, task_id=task.id, run_id=run, type=kind,
                      message="Dot " + payload["state"], payload=dict(payload, source="dot"))
    db.add(event)
    await db.flush()
    return event


async def schedule(db, engine, task, op, args):
    plan = await db.get(Plan, task.plan_id) if task.plan_id else None
    if not plan or plan.project_id != task.project_id or plan.team_id != task.team_id:
        raise PermissionError
    tasks = list(await db.scalars(select(Task).where(Task.plan_id == plan.id).order_by(Task.id)))
    if any((t.project_id, t.team_id) != (plan.project_id, plan.team_id) for t in tasks):
        raise PermissionError
    graph = {t.id: list(t.depends_on or []) for t in tasks}
    def view():
        nodes = [dict(id=t.id, priority=t.priority, depends_on=graph[t.id], state=t.status,
                      role=t.role_id, updated=str(t.updated_at)) for t in tasks]
        version = hashlib.sha256(json.dumps([plan.id, plan.status, nodes]).encode()).hexdigest()
        return dict(plan=plan.id, approval=plan.status, version=version, nodes=nodes)
    before = view()
    if op == "schedule":
        changes = await db.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id,
            TaskEvent.project_id == task.project_id, TaskEvent.type == "dot_schedule")
            .order_by(TaskEvent.id.desc()).limit(20))
        return dict(before, changes=[dict(at=iso(e.ts), seq=e.id, **{k:e.payload.get(k)
                    for k in ("state", "old", "new", "version")}) for e in changes])
    if (args[2] != before["version"] or task.status not in ("draft", "pending")
            or (plan.status, task.status) not in (("draft", "draft"), ("confirmed", "pending"))
            or task.started_at or task.id in engine._active
            or await db.scalar(select(TaskRun.id).where(TaskRun.task_id == task.id).limit(1))):
        raise PermissionError
    priority = int(args[3])
    deps = sorted(set(map(int, args[4:])))
    old = [task.priority, graph[task.id]]
    if (not 0 <= priority <= 10 or not set(deps).issubset(graph)
            or any(t.id in deps and t.status in ("cancelled", "failed") for t in tasks)
            or (task.status == "pending" and not set(old[1]).issubset(deps))
            or old == [priority, deps]):
        raise PermissionError
    graph[task.id] = deps
    if validate_dag(graph):
        raise PermissionError
    task.priority, task.depends_on = priority, deps
    state = "pending_approval" if task.status == "draft" else "applied"
    event = await record(db, task, "dot_schedule", dict(state=state, version=args[2],
                         old=old, new=[priority, deps]))
    result = dict(view(), seq=event.id, state=state, old=old, new=[priority, deps])
    await db.commit()
    engine.bus.publish("plan_update", {"plan_id": plan.id, "project_id": task.project_id})
    engine.notify()
    return result


def prefix(task):
    return f"dot.msg.{task.project_id}.{task.id}."


async def mailbox(db, task, op, args=(), run_id=None, accepted=()):
    current = await db.scalar(select(TaskRun).where(TaskRun.task_id == task.id,
        TaskRun.phase == "execute", TaskRun.status == "running").order_by(TaskRun.id.desc()).limit(1))
    active = current.id if current and task.status == "running" else None
    entries = list(await db.scalars(select(AppSetting).where(AppSetting.key.startswith(prefix(task)))
                                    .order_by(AppSetting.key.desc()).limit(50)))
    now = now_seconds()
    messages, history = [], []
    for entry in reversed(entries):
        item = entry.value.copy()
        if item.get("created") != str(task.created_at):
            continue
        prior = item["state"]
        if prior in ("queued", "received"):
            if now > item["expires"]:
                item["state"] = "timeout"
            elif active != item["run"] or task.role_id != item["role"] or task.team_id != item["team"]:
                item["state"] = "rejected"
            elif active == run_id and op == "take" and prior == "queued" and len(messages) < 4:
                messages.append((item["seq"], item["body"]))
                item["state"] = "received"
            elif active == run_id and op == "ack" and prior == "received" and item["seq"] in accepted:
                item["state"] = "applied"
            if item["state"] != prior:
                item.pop("body", None)
                item["changed"] = now
                entry.value = item
                await record(db, task, "dot_delivery", {"state":item["state"], "seq":item["seq"]}, item["run"])
        history.append({k:v for k,v in item.items() if k not in ("body", "created")})
    if op == "steer":
        body = args[2].strip()
        if not body or len(body) > 300 or not body.isprintable() or redact(body) != body:
            raise PermissionError
        state = "queued" if active and task.role_id and current.role_id == task.role_id else "rejected"
        if sum(i["state"] in ("queued", "received") for i in history) >= 8:
            raise PermissionError
        event = await record(db, task, "dot_instruction", dict(state=state, role=task.role_id), active)
        item = dict(seq=event.id, state=state, at=now, changed=now, expires=now+300, source="dot",
                    team=task.team_id, role=task.role_id, run=active)
        db.add(AppSetting(key=prefix(task)+f"{event.id:020d}",
                          value=dict(item, created=str(task.created_at), body=body if state == "queued" else "")))
        history.append(item)
    await db.commit()
    if op == "steer":
        return history[-1]
    return history if op == "inbox" else messages


async def checkpoint(sf, task_id, run_id, accepted=None):
    async with sf() as db:
        if accepted is None:
            task = await db.get(Task, task_id)
            if not await db.scalar(select(AppSetting.key).where(
                    AppSetting.key.startswith(prefix(task))).limit(1)):
                return []
            await db.rollback()
        await db.execute(text("BEGIN IMMEDIATE"))
        task = await db.get(Task, task_id)
        return await mailbox(db, task, "take" if accepted is None else "ack",
                             run_id=run_id, accepted=accepted)
