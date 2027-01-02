"""Owner-approved initialization; actual local Git fixture, no external network."""
from pathlib import Path
import pytest
from sqlalchemy import select

from app import ceo_project_init as init
from app.ceo_routine_ops import business, scopes
from app.config import get_settings
from app.db import SessionLocal
from app.models import ConnectorRecord, Project
from app.services import git_ops, github_import
from app.services.delegation import GrantError
from tests.helpers import create_team
from tests.test_ceo_routine_ops import grant


async def connector(db):
    row=await db.scalar(select(ConnectorRecord).where(ConnectorRecord.kind=="github"))
    if not row:
        row=ConnectorRecord(kind="github"); db.add(row)
    row.status="authorized"; row.auth_mode="token"; row.credential_ref="fixture-ref"; row.config={"login":"fixture"}
    await db.commit()
    return row


def proposal(team, slug="init-fixture", **kw):
    return {"repositoryId":123,"fullName":"fixture/Repo","ref":"main","branch":"qf/candidate-fixture",
            "directory":slug,"team":team,"name":"候选测试项目",**kw}


def test_workspace_root_canonical_identity(monkeypatch):
    # On Windows Actions the configured TEMP uses an actual DOS 8.3 path.
    # The normalized long-name spelling must produce the exact same pin.
    settings=get_settings()
    raw=settings.workspace_dir
    canonical=raw.resolve(strict=True)
    actual,pin=init.root_identity()
    assert actual==canonical
    monkeypatch.setattr(settings,"workspace_dir",canonical)
    assert init.root_identity()==(canonical,pin)


def test_workspace_root_denies_traversal_and_reparse(tmp_path,monkeypatch):
    import stat
    from types import SimpleNamespace

    root=tmp_path.resolve(strict=True)/"workspace"
    root.mkdir()
    monkeypatch.setattr(get_settings(),"workspace_dir",root)
    _,pin=init.root_identity()
    monkeypatch.setattr(get_settings(),"workspace_dir",root/".."/root.name)
    with pytest.raises(GrantError):
        init.root_identity()
    monkeypatch.setattr(get_settings(),"workspace_dir",root)
    original_lstat=type(root).lstat

    def reparse(self,*args,**kwargs):
        info=original_lstat(self,*args,**kwargs)
        if self==root:
            return SimpleNamespace(st_mode=info.st_mode,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    # A directory reparse point that resolves back to the same location
    # must still be blocked before any canonical-path comparison.
    with monkeypatch.context() as patch:
        patch.setattr(type(root),"lstat",reparse)
        with pytest.raises(GrantError,match="重解析点"):
            init.root_identity()
    assert init.root_identity()==(root,pin)
    root.rename(root.with_name("old-workspace"))
    root.mkdir()
    assert init.root_identity()[1]!=pin


def test_workspace_root_rejects_actual_symlink(tmp_path,monkeypatch):
    root=tmp_path.resolve(strict=True)/"workspace"
    root.mkdir()
    alias=root.with_name("alias")
    try:
        alias.symlink_to(root,target_is_directory=True)
    except OSError:
        pytest.skip("test filesystem does not permit symlink creation")
    monkeypatch.setattr(get_settings(),"workspace_dir",alias)
    with pytest.raises(GrantError,match="重解析点"):
        init.root_identity()


@pytest.mark.asyncio
async def test_init_real_git_fixture(client,tmp_path,monkeypatch):
    t=await create_team(client,"init-team",empty_roles=True)
    source=tmp_path/"remote"
    await git_ops.init_repo(source,"main")
    (source/"src").mkdir()
    (source/"src"/"a.py").write_text("a=1\n",encoding="utf8")
    head=await git_ops.commit_all(str(source),"fixture")
    monkeypatch.setattr(get_settings(),"github_allow_local_stub",True)
    async def token(db): return "fixture"
    async def verify(tok,rid):
        assert tok=="fixture" and rid==123
        return {"fullName":"fixture/Repo","canRead":True,"archived":False,"sizeKiB":1}
    monkeypatch.setattr(github_import,"_github_token",token)
    monkeypatch.setattr(github_import,"verify_repository",verify)
    actual_clone=init._clone
    calls=[]
    async def local_clone(url,ref,branch,target,private,tok,valid):
        calls.append((url,ref,branch))
        assert url=="https://github.com/fixture/Repo.git"
        return await actual_clone(source.as_uri(),ref,branch,target,private,tok,valid)
    monkeypatch.setattr(init,"_clone",local_clone)
    async with SessionLocal() as db:
        await connector(db)
        selected=await scopes(db,[],[])
        assert str(t["id"]) in selected["teams"]
        proposals=await init.prepare(db,[proposal(t["id"])],selected)
        assert proposals==await init.prepare(db,[proposal(t["id"])],selected)
        assert init.proposal_view(proposals)[0]["teamName"]=="init-team"
        assert not calls
        pid=next(iter(proposals))
        g=grant(selected); g.update(initializations=proposals,_rollback=[])
        result=await business(db,client.app_engine,g,"project.initialize",{"proposal":pid})
        await db.commit()
        assert calls==[("https://github.com/fixture/Repo.git","main","qf/candidate-fixture")]
        assert result["commit"]==head and not result["merged"] and not result["pushed"]
        root=get_settings().workspace_dir/"init-fixture"
        assert await git_ops.current_branch(root)=="qf/candidate-fixture"
        assert await git_ops.current_branch(source)=="main"
        assert (root/"src/a.py").read_text()=="a=1\n"
        assert not g["initializations"]
        assert str(result["project"]["id"]) in g["projects"]
        assert (await business(db,client.app_engine,g,"project.get",{"project":result["project"]["id"]}))["team"]==t["id"]
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"project.initialize",{"proposal":pid})


@pytest.mark.asyncio
async def test_init_denial_and_rollback(client,tmp_path,monkeypatch):
    t=await create_team(client,"init-denial",empty_roles=True)
    source=tmp_path/"remote"
    await git_ops.init_repo(source,"main")
    monkeypatch.setattr(get_settings(),"github_allow_local_stub",True)
    actual=init._clone
    async def token(db): return "fixture"
    async def verify(tok,rid): return {"fullName":"fixture/Repo","canRead":True,"archived":False,"sizeKiB":1}
    monkeypatch.setattr(github_import,"_github_token",token)
    monkeypatch.setattr(github_import,"verify_repository",verify)
    async def local_clone(url,ref,branch,target,private,tok,valid):
        return await actual(source.as_uri(),ref,branch,target,private,tok,valid)
    monkeypatch.setattr(init,"_clone",local_clone)
    async with SessionLocal() as db:
        con=await connector(db)
        selected=await scopes(db,[],[])
        for kwargs in ({"directory":"../bad"},{"directory":"CON"},{"branch":"main"},
                       {"fullName":"fixture/Repo?x=1"},{"ref":"--foo"}):
            with pytest.raises(GrantError):
                await init.prepare(db,[{**proposal(t["id"],slug="denial"),**kwargs}],selected)
        occupied=get_settings().workspace_dir/"occupied"
        occupied.mkdir()
        with pytest.raises(GrantError):
            await init.prepare(db,[proposal(t["id"],slug="occupied")],selected)
        selected_map=await init.prepare(db,[proposal(t["id"],slug="rollback")],selected)
        key=next(iter(selected_map))
        g=grant(selected); g.update(initializations=selected_map,_rollback=[])
        con.config={"login":"changed"}; await db.commit()
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"project.initialize",{"proposal":key})
        assert not (get_settings().workspace_dir/"rollback").exists()
        # Restore fixture identity only to exercise rollback after the outer DB transaction aborts.
        con.config={"login":"fixture"}; await db.commit()
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"project.initialize",{"proposal":key,"url":"https://evil.invalid"})
        async def huge(tok,rid):
            return {"fullName":"fixture/Repo","canRead":True,"archived":False,"sizeKiB":init.MAX_REPO_KIB+1}
        monkeypatch.setattr(github_import,"verify_repository",huge)
        with pytest.raises(GrantError,match="大小未知或超过"):
            await business(db,client.app_engine,g,"project.initialize",{"proposal":key})
        monkeypatch.setattr(github_import,"verify_repository",verify)
        result=await business(db,client.app_engine,g,"project.initialize",{"proposal":key})
        target=get_settings().workspace_dir/"rollback"
        assert target.exists()
        await db.rollback()
        for callback in reversed(g["_rollback"]): callback()
        assert not target.exists()
        assert not await db.get(Project,result["project"]["id"])
        assert list(get_settings().workspace_dir.glob(".qf-init-rollback-*"))


@pytest.mark.asyncio
@pytest.mark.parametrize("stale",[False,True])
async def test_owner_maintenance_exact_candidate_only(client,project_tmp,monkeypatch,stale):
    import json
    from app.models import Role, Task, Plan
    from app.providers.base import ProviderEvent
    from app.services import engine
    from tests.helpers import create_project, wait_until
    from tests.test_ceo_v2 import catalog_login
    from tests.test_ceo_routine_ops import card, call

    wb,wa,wm=await catalog_login(client,monkeypatch,"workbuddy")
    codex,ca,cm=await catalog_login(client,monkeypatch,"codex")
    t=await create_team(client,"maintenance",with_security=True)
    p=await create_project(client,project_tmp,"maintenance_"+str(stale),t["id"])
    root=Path(p["path"])
    protected="backend/app/ceo_routine.py"
    f=root/protected
    f.parent.mkdir(parents=True)
    f.write_text("value = 1\n",encoding="utf8")
    await git_ops.commit_all(str(root),"fixture")
    await git_ops.run_git(["switch","-c","candidate/maintenance-fixture"],cwd=str(root))
    res=await client.patch("/api/projects/"+str(p["id"]),json={"base_branch":"candidate/maintenance-fixture"})
    assert res.status_code==200,res.text
    head=await git_ops.rev_parse(root)
    calls=[]
    class Stub:
        async def start_task(self,req):
            calls.append(req.template_key)
            assert not req.role_allowed_tools and not req.session_id
            if req.mode=="execute":
                assert "Owner approved protected maintenance reason" in req.description
                text=json.dumps({protected:"value = 2\n"})
            else:
                text=json.dumps({"verdict":"pass","summary":"审核通过","issues":[]})
            yield ProviderEvent("usage",data={"tokens_in":20,"tokens_out":8,"source":"provider_reported"})
            yield ProviderEvent("result",data={"text":text})
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    async with SessionLocal() as db:
        g=grant(await scopes(db,[p["id"]],[wa,ca]))
        for r in await db.scalars(select(Role).where(Role.team_id==t["id"],Role.template_key.in_(("developer","security_engineer","reviewer")))):
            chosen=(ca,cm) if r.template_key=="reviewer" else (wa,wm)
            await call(db,client.app_engine,g,"role.update",role=r.id,version=r.version,account=chosen[0],model=chosen[1])
            if r.template_key=="developer": dev=r.id
        exact=dict(project=p["id"],files=[protected],head=head,reason="修复候选控制接口")
        for bad in ({**exact,"files":["backend/app/config.py"]},{**exact,"files":["backend/app/*.py"]},{**exact,"head":"0"*40}):
            with pytest.raises((GrantError,PermissionError)):
                await init.prepare_maintenance(db,[bad],g)
        g["maintenance"]=await init.prepare_maintenance(db,[exact],g)
        assert g["maintenance"]==await init.prepare_maintenance(db,[exact],g)
        key=next(iter(g["maintenance"]))
        args=card(p["id"],dev,[protected])
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.card",args)
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.maintenance_card",{**args,"proposal":key,"verify":True})
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.maintenance_card",{**args,"proposal":key,"files":[protected,"src/new.py"]})
        draft=await business(db,client.app_engine,g,"task.maintenance_card",{**args,"proposal":key})
        await db.commit()
        assert not g["maintenance"] and draft["deliverables"]==[protected]
        with pytest.raises(GrantError):
            await business(db,client.app_engine,g,"task.maintenance_card",{**args,"proposal":key})
        taskid=draft["id"]
        pinned=g["maintenanceUsed"].pop(str(taskid))
        with pytest.raises(GrantError):
            await call(db,client.app_engine,g,"task.status",task=taskid)
        g["maintenanceUsed"][str(taskid)]=pinned
        row=await db.get(Task,taskid)
        plan=await db.get(Plan,row.plan_id)
        original=dict(plan.raw)
        plan.raw={**original,"maintenance":{**original["maintenance"],"reason":"未获批准的修改"}}
        await db.commit()
        with pytest.raises(GrantError):
            await call(db,client.app_engine,g,"task.status",task=taskid)
        plan.raw=original
        await db.commit()
        version=(await call(db,client.app_engine,g,"task.schedule",task=taskid))["version"]
        if stale:
            (root/"src").mkdir(exist_ok=True)
            (root/"src"/"new.py").write_text("a=1\n",encoding="utf8")
            await git_ops.commit_all(str(root),"changed owner branch")
            with pytest.raises(GrantError):
                await business(db,client.app_engine,g,"task.execute",{"task":taskid,"version":version})
            assert not calls and not (root/".quotaforge"/"worktrees"/f"task-{taskid}").exists()
            return
        async with client.app_engine._mutex:
            started=await call(db,client.app_engine,g,"task.execute",task=taskid,version=version)
        assert started["state"]=="pending"
    async def terminal():
        async with SessionLocal() as db:
            result=await call(db,client.app_engine,g,"task.status",task=taskid)
            return result if result["state"] in ("awaiting_approval","failed") else None
    result=await wait_until(terminal,timeout=15)
    assert result["state"]=="awaiting_approval",result
    assert calls==["developer","security_engineer","reviewer"]
    assert f.read_text()=="value = 1\n"
    async with SessionLocal() as db:
        row=await db.get(Task,taskid)
        plan=await db.get(Plan,row.plan_id)
        assert plan.raw["maintenance"]["head"]==head
        assert row.test_report["functional_tests"]=="not_run"
        delivery=await call(db,client.app_engine,g,"task.result",task=taskid,path=protected)
        assert delivery["content"]=="value = 2\n"
        diff=await call(db,client.app_engine,g,"task.diff",task=taskid,path=protected)
        assert "+value = 2" in diff["content"]
        renewed={**g,"id":"unrelated-later-grant"}
        with pytest.raises(GrantError):
            await call(db,client.app_engine,renewed,"task.result",task=taskid,path=protected)

def test_clone_stage_size_watchdog(tmp_path,monkeypatch):
    (tmp_path/"pack").write_bytes(b"12345")
    monkeypatch.setattr(init,"MAX_STAGE_BYTES",4)
    with pytest.raises(GrantError,match="磁盘占用超过"):
        init._check_stage(tmp_path)
