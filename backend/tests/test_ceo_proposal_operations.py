"""Signed proposal → owner decision → one-shot initialization; no live GitHub."""
import asyncio
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app import ceo_project_init as init, ceo_routine_ops as ops
from app.config import get_settings
from app.db import SessionLocal
from app.models import Project
from app.services import git_ops, github_import
from tests.helpers import create_team
from tests.test_ceo_project_init import connector, proposal
from tests.test_ceo_routine import routine, fixture_vault, make_proposal, allow


@pytest.mark.asyncio
@pytest.mark.parametrize("revoking",[False,True])
async def test_signed_one_shot_initialization(client,tmp_path,monkeypatch,revoking):
    team=await create_team(client,"真实初始化入口",empty_roles=True)
    source=tmp_path/"remote"
    await git_ops.init_repo(source,"main")
    (source/"src").mkdir()
    (source/"src"/"a.py").write_text("a=1\n",encoding="utf8")
    head=await git_ops.commit_all(str(source),"fixture")
    monkeypatch.setattr(get_settings(),"github_allow_local_stub",True)
    async def token(db):
        return "fixture"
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
    started,resume=asyncio.Event(),asyncio.Event()
    if revoking:
        original=ops.business
        async def delayed(*args):
            value=await original(*args)
            if args[3]=="project.initialize":
                started.set()
                await resume.wait()
            return value
        monkeypatch.setattr(ops,"business",delayed)
    async with SessionLocal() as db:
        await connector(db)
    slug="signed-init-"+str(revoking).lower()
    # Owner views and DB store the checked canonical path, even with DOS 8.3 TEMP.
    target=get_settings().workspace_dir.resolve(strict=True)/slug
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    spec=make_proposal([],[],taskLimit=0,operations=["project.initialize","project.list","project.get"],
                       initializations=[proposal(team["id"],slug=slug)])
    async with routine(client,vault,key) as (owner,pair,call,h,target_url):
        await pair(spec=spec)
        pending=(await owner("status"))["pending"]["proposal"]
        assert not calls and not target.exists()
        item=pending["initializations"][0]
        assert item["repo"]=="https://github.com/fixture/Repo.git" and item["ref"]=="main"
        assert item["branch"]=="qf/candidate-fixture" and item["targetPath"]==str(target)
        grant=(await allow(owner))["grant"]["id"]
        p=(await pair("status"))["grant"]
        approved=p["initializations"][0]["id"]
        assert approved==item["id"]
        await call(grant,"project.initialize",{"proposal":approved,"directory":"../escape"},expected=403)
        assert not calls
        if revoking:
            writing=asyncio.create_task(call(grant,"project.initialize",{"proposal":approved},expected=403))
            await asyncio.wait_for(started.wait(),10)
            assert target.exists()
            revocation=asyncio.create_task(owner("revoke"))
            await asyncio.sleep(.03)
            resume.set()
            await asyncio.gather(writing,revocation)
            assert not target.exists()
            async with SessionLocal() as db:
                assert not await db.scalar(select(Project.id).where(Project.path==str(target)))
            assert not (await owner("status"))["grant"]
        else:
            result=await call(grant,"project.initialize",{"proposal":approved})
            assert result["commit"]==head and not result["pushed"] and not result["merged"]
            assert (await call(grant,"project.get",{"project":result["project"]["id"]}))["team"]==team["id"]
            assert (await git_ops.current_branch(target))=="qf/candidate-fixture"
            assert (await git_ops.current_branch(source))=="main"
            assert len(calls)==1
            assert (await pair("status"))["grant"]["initializations"]==[]
            await call(grant,"project.initialize",{"proposal":approved},expected=403)
        await owner("forget")


@pytest.mark.asyncio
async def test_signed_maintenance_permit_is_single_use_and_vault_pinned(client,project_tmp):
    from app.models import Role,Task,Plan
    from tests.helpers import create_project
    from tests.test_ceo_routine_ops import card

    team=await create_team(client,"签名维护入口")
    project=await create_project(client,project_tmp,"signed-maintenance",team["id"])
    root=Path(project["path"])
    protected="backend/app/ceo_scope.py"
    path=root/protected
    path.parent.mkdir(parents=True)
    path.write_text("value = 1\n",encoding="utf8")
    head=await git_ops.commit_all(str(root),"fixture")
    await git_ops.run_git(["switch","-c","candidate/signed-maintenance"],cwd=str(root))
    update=await client.patch("/api/projects/"+str(project["id"]),json={"base_branch":"candidate/signed-maintenance"})
    assert update.status_code==200,update.text
    async with SessionLocal() as db:
        dev=await db.scalar(select(Role).where(Role.team_id==team["id"],Role.template_key=="developer"))
        dev_id=dev.id
    scope=dict(project=project["id"],head=head,files=[protected],reason="修复候选安全接口")
    spec=make_proposal([project["id"]],[],taskLimit=0,
                       operations=["task.card","task.maintenance_card","task.status"],
                       maintenance=[scope])
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        await pair(spec=spec)
        shown=(await owner("status"))["pending"]["proposal"]["maintenance"][0]
        assert shown["branch"]=="candidate/signed-maintenance" and shown["head"]==head
        assert shown["paths"]==[protected] and shown["reason"]==scope["reason"]
        assert shown["fixedTests"] is False and shown["manualMerge"] is True
        grant=(await allow(owner))["grant"]["id"]
        permit=shown["id"]
        args=card(project["id"],dev_id,[protected])
        await call(grant,"task.card",args,expected=None)
        await call(grant,"task.maintenance_card",{**args,"proposal":permit,"verify":True},expected=None)
        draft=await call(grant,"task.maintenance_card",{**args,"proposal":permit})
        assert draft["state"]=="draft" and draft["deliverables"]==[protected]
        assert (await pair("status"))["grant"]["maintenance"]==[]
        await call(grant,"task.maintenance_card",{**args,"proposal":permit},expected=None)
        assert (await call(grant,"task.status",{"task":draft["id"]}))["state"]=="draft"
        async with SessionLocal() as db:
            task=await db.get(Task,draft["id"])
            plan=await db.get(Plan,task.plan_id)
            plan.raw={**plan.raw,"maintenance":{**plan.raw["maintenance"],"reason":"扩大未经批准的范围"}}
            await db.commit()
        await call(grant,"task.status",{"task":draft["id"]},expected=None)
        assert path.read_text()=="value = 1\n"
        await owner("forget")
