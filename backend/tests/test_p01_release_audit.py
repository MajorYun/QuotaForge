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
    last=done["test_report"]["guard"]["lastStep"]
    assert last["type"]=="no_observed_step" and last["effectiveProgress"] is False
    assert "未观测" in last["detail"]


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


@pytest.mark.asyncio
async def test_ceo_subscriptions_remain_pinned_and_group_choices_allow_codex_developer(client, project_tmp, monkeypatch):
    team = await create_team(client, "订阅分工", with_security=True)
    project = await create_project(client, project_tmp, "audit-ceo-pool", team["id"])
    cx,ca,cm = await catalog_login(client,monkeypatch,"codex", default_model="codex-synthetic")
    wb,wa,wm = await catalog_login(client,monkeypatch,"workbuddy")
    async with SessionLocal() as db:
        for role in await db.scalars(select(Role).where(Role.team_id==team["id"])):
            role.provider_id,role.account_id,role.model_id = (wb,wa,wm) if role.template_key=="reviewer" else (cx,ca,cm)
        await db.commit()
    async with paired(client, project, pairs=[[ca,cm],[wa,wm]], taskLimit=1, requestLimit=3,
                      ops=["models","roles","draft","schedule","execute","bind"]) as (call,owner):
        models = await call("models")
        assert len(models)==2 and all(m["selectable"] and m["execution"] for m in models)
        from app.models import Account
        async with SessionLocal() as db:
            (await db.get(Account, wa)).status = "quota_exceeded"
            await db.commit()
        groups = await call("models")
        assert next(m for m in groups if m["account"]==wa)["selectable"] is False
        assert next(m for m in groups if m["account"]==ca)["selectable"] is True
        from app.models import ModelRecord
        async with SessionLocal() as db:
            (await db.get(ModelRecord,wm)).available=False
            await db.commit()
        groups=await call("models")
        assert next(m for m in groups if m["account"]==wa)["requiresReauthorization"] is True
        assert next(m for m in groups if m["account"]==ca)["selectable"] is True
        async with SessionLocal() as db:
            developer = await db.scalar(select(Role).where(Role.team_id==team["id"], Role.template_key=="developer"))
            rid, version = developer.id, developer.version
        await call("bind",rid,version,wa,wm,code=403)
        assert (await call("bind",rid,version,ca,cm))["version"]==version+1
        await owner("revoke")
        await call("models",code=403)


@pytest.mark.asyncio
async def test_ceo_api_model_manage_only_never_authorizes_paid_dispatch(client,project_tmp):
    from app.models import Account, Provider, ModelRecord
    from tests.test_ceo_v2 import desktop
    team=await create_team(client,"管理付费模型")
    project=await create_project(client,project_tmp,"audit-paid-manage",team["id"])
    async with SessionLocal() as db:
        p=Provider(kind="openai_compatible",name="fixture-paid",display_name="Fixture",config={"base_url":"https://example.invalid/v1"})
        db.add(p);await db.flush()
        a=Account(provider_id=p.id,label="测试账号",auth_mode="api_key",credential_ref="vault:fixture-reference",status="active")
        m=ModelRecord(provider_id=p.id,model_key="fixture-model",display_name="Fixture")
        db.add_all([a,m]);await db.flush()
        aid,mid,pid=a.id,m.id,p.id
        await db.commit()
    role=team["roles"][0]
    async with desktop(client) as (owner,http,target):
        fields=dict(project=project["id"],team=team["id"],minutes=10,persistent=False,edits=[],profiles=[],
                    pairs=[[aid,mid]],ops=["models","draft","schedule","execute"],taskLimit=1,requestLimit=3)
        denied=await owner("preflight",**fields)
        assert denied.status_code==400 and "密钥账号" in denied.text
    async with paired(client,project,pairs=[[aid,mid]],ops=["models","roles","bind"]) as (call,owner):
        received=await call("models")
        assert len(received)==1 and received[0]["selectable"] and not received[0]["execution"]
        assert "fixture-reference" not in str(received)
        assert (await call("bind",role["id"],role["version"],aid,mid))["version"]==role["version"]+1
        await call("execute",1,1,"fixture",code=403)
        async with SessionLocal() as db:
            assert (await db.get(Role,role["id"])).provider_id==pid


@pytest.mark.asyncio
async def test_owner_budget_configuration_and_manual_reconciliation_uses_actual_path(client, project_tmp, monkeypatch):
    async def no_usage(self, req):
        target=Path(req.worktree_path)/"src/a.py"
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text("x = 1\n",encoding="utf8")
        yield ProviderEvent("file_changed",data={"path":"src/a.py"})
        yield ProviderEvent("result",data={"text":json.dumps({"verdict":"pass","summary":"fixture","issues":[]})})
    monkeypatch.setattr(MockAdapter,"start_task",no_usage)
    team=await create_team(client,"预算配置")
    project=await create_project(client,project_tmp,"audit-budget-api",team["id"])
    provider=team["roles"][0]["provider_id"]
    policy=dict(scope="project",scopeId=project["id"],unit="credits",cap=10,window="total")
    assert (await client.put("/api/budgets/policies",json=policy)).status_code==409
    assert (await client.put("/api/budgets/policies",json=dict(policy,confirmed=True))).status_code==200
    assert (await client.put("/api/budgets/bounds",json={"providerId":provider,"bounds":{"credits":6},"confirmed":True})).status_code==200
    task=await task_for(client,project,team,execution_plan={"callUpperBound":{"credits":1}})
    done=await status(client,task["id"],("quota_exceeded","failed","awaiting_approval"))
    b=(await client.get("/api/budgets")).json()
    assert b["externalHardCap"] is False and len(b["pending"])==1
    assert b["pending"][0]["reserved"]==6  # task estimate cannot lower owner reserve
    call=b["pending"][0]["callId"]
    charge={"callId":call,"actual":3,"evidence":"依据测试账单核对"}
    assert (await client.post("/api/budgets/reconcile",json=charge)).status_code==409
    charge["confirmed"]=True
    response=await client.post("/api/budgets/reconcile",json=charge)
    assert response.status_code==200,response.text
    assert (await client.post("/api/budgets/reconcile",json=charge)).json()["duplicate"]
    assert not (await client.get("/api/budgets")).json()["pending"]
    async with SessionLocal() as db:
        assert (await budget.reserve_dispatch(db,run_id=999,estimates={"credits":7},context={"project":project["id"]}))==["credits"]
        with pytest.raises(budget.BudgetError):
            await budget.reserve_dispatch(db,run_id=1000,estimates={"credits":1},context={"project":project["id"]})


@pytest.mark.asyncio
async def test_normal_high_risk_task_preflights_real_dual_review(client, project_tmp):
    team=await create_team(client,"高风险按需团队")
    project=await create_project(client,project_tmp,"audit-risk-preflight",team["id"])
    task=await task_for(client,project,team,execution_plan={"taskType":"governance","risk":"high"})
    done=await status(client,task["id"],("failed","blocked"))
    assert done["error_code"]=="security_review_required" and not done["runs"]


@pytest.mark.asyncio
async def test_normal_high_risk_task_runs_both_reviews_and_pins_merge_head(client,project_tmp):
    team=await create_team(client,"高风险双审团队",with_security=True)
    project=await create_project(client,project_tmp,"audit-risk-dual",team["id"])
    task=await task_for(client,project,team,execution_plan={"taskType":"governance","risk":"high"})
    done=await status(client,task["id"],("failed","awaiting_approval"))
    assert done["status"]=="awaiting_approval",done.get("status_detail")
    assert {run["phase"] for run in done["runs"]}=={"execute","security","audit"}
    assert done["test_report"]["dual_review_required"] and done["test_report"]["dual_review_head"]
    # Changing the reviewed branch after audit fails approval.
    from app.services import git_ops
    async with SessionLocal() as db:
        wt=(await db.get(Task,task["id"])).worktree_path
    (Path(wt)/"src/a.py").write_text("changed = True\n",encoding="utf8")
    await git_ops.commit_all(wt,"changed after review")
    assert (await client.post(f"/api/tasks/{task['id']}/approve")).status_code==403


@pytest.mark.asyncio
async def test_wildcard_actual_protected_change_requires_review(client,project_tmp,monkeypatch):
    async def write_protected(self,req):
        (Path(req.worktree_path)/"README.md").write_text("fixture\n",encoding="utf8")
        f=Path(req.worktree_path)/".github/workflows/fixture.yml"
        f.parent.mkdir(parents=True,exist_ok=True);f.write_text("# fixture\n",encoding="utf8")
        yield ProviderEvent("file_changed",data={"path":"README.md"})
        yield ProviderEvent("result",data={"text":"fixture"})
    monkeypatch.setattr(MockAdapter,"start_task",write_protected)
    team=await create_team(client,"通配路径安全门禁")
    project=await create_project(client,project_tmp,"audit-risk-wildcard",team["id"])
    task=await task_for(client,project,team,allowed_paths=["**"],deliverables=["README.md"],
                        execution_plan={"taskType":"docs_style","risk":"low"})
    done=await status(client,task["id"],("failed","awaiting_approval"))
    assert done["status"]=="failed" and done["error_code"]=="security_review_required"
    assert (await client.post(f"/api/tasks/{task['id']}/approve")).status_code==409


@pytest.mark.asyncio
async def test_unverified_extensions_never_execute_in_production(client,project_tmp,tmp_path,monkeypatch):
    import sys
    from tests.test_extensions_mcp import FAKE,reviewed_source
    from app.services import mcp_service,runtime
    from app.models import MCPServer
    source=await reviewed_source(client)
    # Register local metadata and import an owner-selected pack for inspection.
    body={"source_id":source,"label":"审计门禁","command":[sys.executable,FAKE,"ok"]}
    saved=await client.post("/api/extensions/mcp",json=body);assert saved.status_code==201
    sid=saved.json()["id"]
    assert (await client.post(f"/api/extensions/mcp/{sid}/check")).json()["status"]=="connected"
    team=await create_team(client,"技能隔离")
    project=await create_project(client,project_tmp,"audit-skill-quarantine",team["id"])
    folder=tmp_path/"audit-pack";folder.mkdir();(folder/"SKILL.md").write_text("fixture only",encoding="utf8")
    installed=await client.post("/api/skills/install",json={"source_dir":str(folder),"key":"audit-pack"})
    assert installed.status_code==201
    rid=next(r["id"] for r in team["roles"] if r["template_key"]=="developer")
    await client.put("/api/skills/audit-pack/scope",json={"project_ids":[project["id"]],"expert_ids":[rid]})
    remote=await client.post("/api/skills/install",json={"url":"https://example.invalid/pack.git"})
    assert remote.status_code==403 and "核验" in remote.text
    # Production has no fixture exemption, including old "connected" databases.
    monkeypatch.setattr(get_settings(),"allow_mock",False)
    def forbidden(*args,**kwargs): pytest.fail("unverified process must not start")
    monkeypatch.setattr(mcp_service,"_prepare_launch",forbidden)
    assert (await client.post(f"/api/extensions/mcp/{sid}/check")).status_code==403
    assert (await client.post("/api/extensions/mcp/test",json=body)).status_code==403
    listed=(await client.get(f"/api/extensions/mcp/{sid}")).json()
    assert listed["status"]=="unsupported" and listed["tools"]==[]
    async with SessionLocal() as db:
        role=await db.get(Role,rid)
        with client.app_engine._sync_engine.begin() as conn:
            assert runtime.skill_context(conn,role,project["id"])=={}
            assert not mcp_service.is_usable(await db.get(MCPServer,sid))
    assert (folder/"SKILL.md").read_text()=="fixture only"
