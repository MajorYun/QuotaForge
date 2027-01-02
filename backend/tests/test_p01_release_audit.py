"""Adversarial regression tests for release-audit findings; isolated providers only."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Role, Task, Reservation
from app.providers.base import ProviderEvent
from app.providers.mock import MockAdapter
from app.services import budget, engine
from tests.helpers import create_team, create_project, wait_until
from tests.test_ceo_v2 import paired, catalog_login


async def task_for(client, project, team, **extra):
    developer = next(role for role in team["roles"] if role["template_key"] == "developer")
    response = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "独立审计回归", "role_id": developer["id"], "allowed_paths": ["src/"],
        "deliverables": ["src/a.py"], **extra})
    assert response.status_code == 201, response.text
    return response.json()


async def status(client, task_id, states):
    async def ready():
        body = (await client.get(f"/api/tasks/{task_id}")).json()
        return body if body["status"] in states else None
    return await wait_until(ready, timeout=12, interval=0.05, desc=str(states))


@pytest.mark.asyncio
async def test_silent_provider_is_interrupted_and_no_late_write(client, project_tmp, monkeypatch):
    interrupted = asyncio.Event()

    async def silent(self, req):
        try:
            yield ProviderEvent("session", data={"session_id": "fixture-silent"})
            await asyncio.sleep(30)
            raise AssertionError("silent stream should have been cancelled")
        finally:
            interrupted.set()

    monkeypatch.setattr(MockAdapter, "start_task", silent)
    team = await create_team(client, "静默供应商回归")
    project = await create_project(client, project_tmp, "audit-silence", team["id"])
    task = await task_for(client, project, team, execution_plan={"tier": "S", "timeoutSeconds": 1})
    done = await status(client, task["id"], ("failed",))
    assert done["error_code"] == "deadline"
    assert interrupted.is_set()
    assert done["test_report"]["guard"]["trigger"]["reason"] == "total_deadline"


@pytest.mark.asyncio
async def test_legacy_mock_account_never_dispatches_in_production(client, project_tmp, monkeypatch):
    team = await create_team(client, "历史模拟团队")
    project = await create_project(client, project_tmp, "audit-mock", team["id"])
    monkeypatch.setattr(get_settings(), "allow_mock", False)
    assert all(a["provider_id"] != team["roles"][0]["provider_id"]
               for a in (await client.get("/api/accounts")).json()["accounts"])
    task = await task_for(client, project, team)
    done = await status(client, task["id"], ("failed", "blocked"))
    assert done["error_code"] == "mock_disabled"
    assert not done["runs"]
    assert not any(e["type"] == "usage" for e in done["events"])


@pytest.mark.asyncio
async def test_missing_budget_bound_blocks_real_dispatch_path(client, project_tmp):
    team = await create_team(client, "正数预算门禁")
    project = await create_project(client, project_tmp, "audit-no-bound", team["id"])
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="project", scope_id=project["id"], unit="credits", cap=10)
        await db.commit()
    task = await task_for(client, project, team)
    done = await status(client, task["id"], ("quota_exceeded", "failed", "awaiting_approval"))
    assert done["error_code"] == "budget_bound_unknown"
    assert not any(e["type"] in ("session", "usage", "result") for e in done["events"])


@pytest.mark.asyncio
async def test_missing_reported_usage_preserves_dispatched_reservation(client, project_tmp, monkeypatch):
    async def no_usage(self, req):
        target = Path(req.worktree_path) / "src/a.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("value = 1\n", encoding="utf8")
        yield ProviderEvent("file_changed", data={"path": "src/a.py"})
        yield ProviderEvent("result", data={"text": json.dumps({"verdict":"pass","summary":"fixture","issues":[]})})

    monkeypatch.setattr(MockAdapter, "start_task", no_usage)
    team = await create_team(client, "未报用量")
    project = await create_project(client, project_tmp, "audit-missing-usage", team["id"])
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="project", scope_id=project["id"], unit="credits", cap=5)
        await db.commit()
    task = await task_for(client, project, team, execution_plan={"callUpperBound": {"credits":5}})
    await status(client, task["id"], ("quota_exceeded", "failed", "awaiting_approval"))
    async with SessionLocal() as db:
        rows = list(await db.scalars(select(Reservation)))
        assert rows and rows[0].state == "dispatched" and rows[0].amount == 5


@pytest.mark.asyncio
async def test_budget_check_atomic_across_units_and_policy_revisions(client):
    async with SessionLocal() as db:
        ctx = {"project": 1, "global": ""}
        await budget.set_policy(db, scope="project", scope_id=1, unit="credits", cap=10)
        await budget.set_policy(db, scope="global", scope_id="", unit="tokens", cap=100)
        await db.commit()
        with pytest.raises(budget.BudgetError, match="上界"):
            await budget.reserve_dispatch(db, run_id=11, estimates={"credits":1}, context=ctx)
        assert not list(await db.scalars(select(Reservation)))
        await db.rollback()
        assert await budget.reserve_dispatch(db, run_id=12, estimates={"credits":6,"tokens":60}, context=ctx) == ["credits","tokens"]
        await budget.set_policy(db, scope="project", scope_id=1, unit="credits", cap=10)
        await db.commit()
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve_dispatch(db, run_id=13, estimates={"credits":5,"tokens":1}, context=ctx)
        assert exc.value.code == "budget_exceeded"
        assert not await budget.reservation_status(db, "run-13:credits")


@pytest.mark.asyncio
async def test_context_pack_never_reads_unscoped_or_sensitive_inputs(tmp_path):
    (tmp_path/"safe.md").write_text("topic accepted", encoding="utf8")
    (tmp_path/"password.txt").write_text("topic synthetic private data", encoding="utf8")
    (tmp_path/".env").write_text("topic synthetic settings", encoding="utf8")
    role = SimpleNamespace(allowed_tools=["read_files"], permissions={"allowed_paths":["safe.md"]}, reasoning_level="low")
    task = SimpleNamespace(id=1, title="topic", description="", goal="", acceptance_criteria=[],
                           allowed_paths=["safe.md","password.txt",".env"], deliverables=["password.txt",".env","safe.md"])
    p = await engine.Engine._context_pack_for(None, task, role, str(tmp_path.resolve()), "baseline")
    assert p and {s["path"] for s in p["snippets"]} == {"safe.md"}
    role.allowed_tools = []
    assert await engine.Engine._context_pack_for(None, task, role, str(tmp_path.resolve()), "baseline") is None


@pytest.mark.asyncio
async def test_signed_ceo_stop_cancels_only_authorized_active_runner(client, project_tmp, monkeypatch):
    running = asyncio.Event()
    interrupted = asyncio.Event()

    class Adapter:
        async def start_task(self, req):
            assert req.role_allowed_tools == []
            try:
                yield ProviderEvent("session", data={"session_id":"fixture-ceo-stop"})
                running.set()
                await asyncio.sleep(30)
                raise AssertionError("signed stop did not interrupt")
            finally:
                interrupted.set()

    monkeypatch.setattr(engine, "build_adapter", lambda *args: Adapter())
    monkeypatch.setattr(client.app_engine, "_should_sync_quota", lambda *args: False)
    team = await create_team(client, "signed stop", with_security=True)
    project = await create_project(client, project_tmp, "audit-signed-stop", team["id"])
    wb,wa,wm = await catalog_login(client,monkeypatch,"workbuddy")
    cx,ca,cm = await catalog_login(client,monkeypatch,"codex")
    async with SessionLocal() as db:
        for r in await db.scalars(select(Role).where(Role.team_id==team["id"])):
            r.provider_id,r.account_id,r.model_id = (cx,ca,cm) if r.template_key=="reviewer" else (wb,wa,wm)
            if r.template_key == "developer":
                dev = r.id
        await db.commit()
    async with paired(client, project, pairs=[[wa,wm],[ca,cm]], taskLimit=1, requestLimit=3,
                      ops=["draft","schedule","execute","stop","status"]) as (call, owner):
        d = await call("draft",dev,"停止回归","Write one file","src/a.py")
        await call("execute",d["task"],d["plan"],(await call("schedule",d["task"]))["version"])
        await asyncio.wait_for(running.wait(), timeout=12)
        await call("stop",999999,code=403)
        stop = await call("stop",d["task"])
        assert stop == {"task":d["task"],"status":"stop_requested","confirmed":False}
        done = await status(client,d["task"],("cancelled",))
        assert interrupted.is_set()
        assert done["status"] == "cancelled"
        async with asyncio.timeout(5):
            while d["task"] in client.app_engine._active:
                await asyncio.sleep(0.05)
        await owner("revoke")
        await call("status",d["task"],code=403)


@pytest.mark.asyncio
async def test_provider_stream_preserves_single_task_across_yields():
    from app.services.watchdog import Watchdog, consume_guarded
    seen = []
    async def stream():
        original = asyncio.current_task()
        async with asyncio.timeout(2):
            for i in range(3):
                assert asyncio.current_task() is original
                yield i
    async def handle(event):
        seen.append(event)
    await consume_guarded(stream(), Watchdog("S"), handle)
    assert seen == [0, 1, 2]


@pytest.mark.asyncio
async def test_budget_honors_rc4_legacy_usage_and_deduplicates_new_run(client):
    from app.models import UsageRecord
    from app.services import ledger
    async with SessionLocal() as db:
        # The old database stores one usage record without a posting; the new
        # database dual-writes new runs. Count both runs, not both representations.
        db.add(UsageRecord(project_id=1, run_id=111, credits=4, source="provider_reported"))
        db.add(UsageRecord(project_id=1, run_id=222, credits=3, source="provider_reported"))
        await ledger.record_observation(db, {"project_id":1,"run_id":222,"call_id":"fixture",
            "metric":"credits","unit":"credits","basis":"delta","value":3,"event_key":"credits"})
        await budget.set_policy(db, scope="project", scope_id=1, unit="credits", cap=10)
        await db.commit()
    async with SessionLocal() as db:
        result = await budget.reserve_dispatch(db, run_id=333, estimates={"credits":3}, context={"project":1})
        assert result == ["credits"]  # 4 + 3 + 3 = 10
        with pytest.raises(budget.BudgetError):
            await budget.reserve_dispatch(db, run_id=444, estimates={"credits":1}, context={"project":1})
