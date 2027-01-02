"""Routine business operations use actual QF DB, project API and Git roots.
The signed dispatcher and real restricted delivery are integrated separately.
No subscription/paid calls are made by these tests.
"""
from pathlib import Path
from types import SimpleNamespace
import pytest
from sqlalchemy import select

from app.ceo_routine_ops import baseline, business, inventory, scopes
from app.db import SessionLocal
from app.models import Account, ModelRecord, Plan, Project, Provider, Role, Task, TaskEvent
from app.services import git_ops
from app.services.delegation import GrantError
from tests.helpers import create_project, create_team
from tests.test_ceo_v2 import catalog_login


def grant(scope):
    return dict(id="fixture-grant",client="fixture-client",remaining=2,tests={},_valid=lambda:True,**scope)


async def call(db,eng,g,op,**args):
    value=await business(db,eng,g,op,args)
    await db.commit()
    return value


def card(pid,rid,files,**kw):
    return dict(project=pid,role=rid,title="多文件验收",goal="Implement helpers",
             plan="Add a small helper function",nonGoals="No unrelated changes",
             tests=["Existing result correct"],files=files,dependencies=[],verify=False,**kw)


@pytest.mark.asyncio
async def test_multi_project_dynamic_path_and_model_scope(client,project_tmp,monkeypatch):
    _,aid,mid=await catalog_login(client,monkeypatch,"workbuddy")
    team1=await create_team(client,"routine1",empty_roles=True)
    team2=await create_team(client,"routine2",empty_roles=True)
    team3=await create_team(client,"routine_private",empty_roles=True)
    p1=await create_project(client,project_tmp,"routine1",team1["id"])
    p2=await create_project(client,project_tmp,"routine2",team2["id"])
    p3=await create_project(client,project_tmp,"routine_private",team3["id"])
    paths=[Path(p1["path"]),Path(p2["path"])]
    for root in paths:
        (root/"src").mkdir(exist_ok=True)
        (root/"src"/"old.py").write_text("value = 1\n")
        await git_ops.commit_all(str(root),"fixture")
    async with SessionLocal() as db:
        inv=await inventory(db)
        assert {p1["id"],p2["id"],p3["id"]} <= {p["id"] for p in inv["projects"]}
        assert aid in {a["id"] for a in inv["accounts"]}
        g=grant(await scopes(db,[p1["id"],p2["id"]],[aid]))
        # Newly advertised model on the already approved account needs no owner approval.
        a=await db.get(Account,aid)
        model=ModelRecord(provider_id=a.provider_id,model_key="new-fixture",display_name="新模型")
        db.add(model); await db.commit()
        model_id=model.id
        assert any(m["model"]==model_id for m in await call(db,client.app_engine,g,"model.list"))
        assert {r["id"] for r in await call(db,client.app_engine,g,"project.list")}=={p1["id"],p2["id"]}
        with pytest.raises(GrantError):
            await call(db,client.app_engine,g,"project.get",project=p3["id"])
        for p,t in [(p1,team1),(p2,team2)]:
            dev=await call(db,client.app_engine,g,"role.create",team=t["id"],template="developer",account=aid,model=mid)
            dev=await call(db,client.app_engine,g,"role.update",role=dev["id"],version=dev["version"],account=aid,model=model_id)
            assert dev["model"]==model_id
            draft=await business(db,client.app_engine,g,"task.card",card(p["id"],dev["id"],["src/old.py","src/new.py"]))
            await db.commit()
            task=await db.get(Task,draft["id"]); plan=await db.get(Plan,task.plan_id)
            assert task.status=="draft" and task.deliverables==["src/old.py","src/new.py"]
            assert plan.raw["rules"]["edit"]==["src/old.py"]
            assert len(plan.raw["scope"]["head"])==40 and plan.raw["scope"]["inputs"]["src/old.py"]
            assert not (Path(p["path"])/"src/new.py").exists()
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.card",card(p2["id"],dev["id"],["backend/app/ceo.py"]))
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.card",card(p2["id"],dev["id"],["src/../outside.py"]))
        with pytest.raises(GrantError):
            await call(db,client.app_engine,g,"role.update",role=dev["id"],version=1,account=aid,model=mid)
        a.config={"custom":"changed"}
        await db.commit()
        assert await call(db,client.app_engine,g,"model.list")==[]
        with pytest.raises(GrantError):
            await call(db,client.app_engine,g,"role.update",role=dev["id"],version=dev["version"],account=aid,model=mid)


@pytest.mark.asyncio
async def test_team_rebinding_and_stale_root_deny(client,project_tmp):
    t=await create_team(client,"base",empty_roles=True)
    p=await create_project(client,project_tmp,"base",t["id"])
    async with SessionLocal() as db:
        g=grant(await scopes(db,[p["id"]],[]))
        engine=client.app_engine
        new=await call(db,engine,g,"team.create",name="新团队")
        roles=await call(db,engine,g,"role.list",team=new["id"])
        assert any(r["template"]=="security_engineer" for r in roles)
        updated=await call(db,engine,g,"project.bind",project=p["id"],team=new["id"])
        assert updated["team"]==new["id"]
        with pytest.raises(GrantError):
            await call(db,engine,g,"team.archive",team=new["id"],revision=new["revision"])
        assert (await call(db,engine,g,"team.archive",team=t["id"],revision=1))["archived"]
        row=await db.get(Project,p["id"]); row.base_branch="other"; await db.commit()
        with pytest.raises(GrantError):
            await call(db,engine,g,"project.get",project=p["id"])


@pytest.mark.asyncio
async def test_scope_rejects_symlink_hardlink_and_changed_baseline(client,project_tmp):
    t=await create_team(client,"baseline",empty_roles=True)
    p=await create_project(client,project_tmp,"baseline",t["id"])
    root=Path(p["path"])
    (root/"src").mkdir(exist_ok=True)
    (root/"src"/"old.py").write_text("value=1\n")
    await git_ops.commit_all(str(root),"fixture")
    async with SessionLocal() as db:
        row=await db.get(Project,p["id"])
        rules,base=await baseline(row,["src/old.py","src/new.py"],False,None)
        assert rules["edit"]==["src/old.py"]
        (root/"src"/"old.py").write_text("value=2\n")
        with pytest.raises(GrantError):
            await baseline(row,["src/new.py"],False,None)
        await git_ops.run_git(["checkout","HEAD","--","src/old.py"],cwd=str(root))
        # Ignore symlinks from git status to test path boundary itself.
        import os
        dest=root/"src"/"link.py"
        try: dest.symlink_to(root/"src"/"old.py")
        except (OSError,NotImplementedError): pytest.skip("symlink unavailable")
        await git_ops.run_git(["add","src/link.py"],cwd=str(root))
        await git_ops.commit_all(str(root),"link fixture")
        with pytest.raises(PermissionError):
            await baseline(row,["src/link.py"],False,None)
        dest.unlink()
        await git_ops.run_git(["rm","--cached","src/link.py"],cwd=str(root))
        await git_ops.commit_all(str(root),"remove symlink")
        os.link(root/"src"/"old.py",dest)
        await git_ops.run_git(["add","src/link.py"],cwd=str(root))
        await git_ops.commit_all(str(root),"hardlink fixture")
        with pytest.raises(PermissionError):
            await baseline(row,["src/link.py"],False,None)


@pytest.mark.asyncio
async def test_budget_lower_and_event_projection(client,project_tmp):
    t=await create_team(client,"budget",empty_roles=True)
    p=await create_project(client,project_tmp,"budget",t["id"])
    async with SessionLocal() as db:
        g=grant(await scopes(db,[p["id"]],[]))
        e=client.app_engine
        r=await call(db,e,g,"budget.lower",project=p["id"],unit="tokens",window="total",cap=500,revision=0)
        assert r["policy"]["revision"]==1 and not r["externalHardCap"]
        with pytest.raises(GrantError):
            await call(db,e,g,"budget.lower",project=p["id"],unit="tokens",window="total",cap=501,revision=1)
        r=await call(db,e,g,"budget.lower",project=p["id"],unit="tokens",window="total",cap=400,revision=1)
        assert r["policy"]["cap"]==400
        task=Task(project_id=p["id"],team_id=t["id"],title="测试任务",status="failed",
                  status_detail="交付无效",error_code="delivery_protocol")
        db.add(task); await db.flush()
        db.add_all([TaskEvent(project_id=p["id"],task_id=task.id,type="thinking",message="private chain"),
                    TaskEvent(project_id=p["id"],task_id=task.id,type="status",message="交付无效"),
                    TaskEvent(project_id=p["id"],task_id=task.id,type="tool",message="Bearer token",
                              payload={"tool":"Read","exit_code":0,"credential":"sensitive"})])
        await db.commit()
        row=await call(db,e,g,"task.status",task=task.id)
        assert row["statusDetail"]=="交付无效" and row["errorCode"]=="delivery_protocol"
        rows=await call(db,e,g,"task.events",task=task.id)
        assert rows[0]["message"] is None and rows[1]["message"]=="交付无效"
        assert rows[2]["message"] is None and rows[2]["tool"]=="Read" and "payload" not in rows[2]

def test_schedule_projection_rejects_untrusted_history():
    from app.ceo_routine_ops import schedule_view
    legitimate=dict(at="fixture",seq=1,state="applied",old=[0,[]],new=[1,[]],version="a"*64)
    malicious=dict(at="fixture",seq=2,state="applied",old=["hidden text",[]],new=[1,[]],version="a"*64)
    data=schedule_view({"plan":1,"version":"b"*64,"approval":"draft","nodes":[],"changes":[legitimate,malicious]})
    assert data["changes"]==[legitimate]


@pytest.mark.asyncio
async def test_routine_git_does_not_run_hooks_or_local_filters(client,project_tmp):
    team=await create_team(client,"hook-fixture")
    p=await create_project(client,project_tmp,"hook-fixture",team["id"])
    root=Path(p["path"])
    marker=root/"unexpected-hook"
    hook=root/".git"/"hooks"/"post-commit"
    # A harmless marker proves that approved Git status/commit commands do not
    # implicitly launch local hooks. This fixture never starts a real tool.
    hook.write_text("#!/bin/sh\nprintf test > unexpected-hook\n",encoding="utf8")
    hook.chmod(0o700)
    (root/"src").mkdir(exist_ok=True)
    (root/"src/ordinary.py").write_text("value = 1\n",encoding="utf8")
    await git_ops.commit_all(str(root),"hook probe")
    assert not marker.exists()
    from app.ceo_routine_ops import trusted_git_root
    async with SessionLocal() as db:
        row=await db.get(Project,p["id"])
        assert await trusted_git_root(row)==root
        await git_ops.run_git(["config","--local","filter.fixture.smudge","echo unexpected"],cwd=str(root))
        with pytest.raises(GrantError,match="Git"):
            await trusted_git_root(row)


def test_compatibility_unicode_privacy():
    from app.ceo_routine_ops import safe_content,content
    for value in ("ＴＯＫＥＮ＝example","Authorization: Basic abc","/workspace/private/a",
                  "ｐａｓｓｗｏｒｄ：example"):
        assert safe_content(value) is None
        with pytest.raises(GrantError):
            content(value)
    assert safe_content("请检查 src/ordinary.py 的返回值")=="请检查 src/ordinary.py 的返回值"
