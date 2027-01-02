"""Actual engine worktree execution via v3 routine operations, synthetic adapters only."""
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.ceo_routine_ops import business, scopes
from app.db import SessionLocal
from app.models import Project, Role, Task, TaskRun
from app.providers.base import ProviderEvent
from app.services import ceo_scope, engine, git_ops
from tests.helpers import create_project, create_team, wait_until
from tests.test_ceo_v2 import catalog_login
from tests.test_ceo_routine_ops import call, card, grant


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid",[False,True])
@pytest.mark.parametrize("autocrlf",[False,True])
async def test_routine_restricted_multifile_execution(client, project_tmp, monkeypatch, invalid, autocrlf):
    wb,wa,wm=await catalog_login(client,monkeypatch,"workbuddy")
    codex,ca,cm=await catalog_login(client,monkeypatch,"codex")
    calls=[]
    class Stub:
        async def start_task(self, req):
            calls.append(req.template_key)
            assert not req.role_allowed_tools and not req.session_id
            if req.mode=="execute":
                assert "ORIGINAL" in req.description
                # Actual checkout has CRLF despite the owner's root LF bytes.
                if autocrlf:
                    assert "a = 1 # ORIGINAL\\r\\n" in req.description
                text=json.dumps({"src/old.py":"a = 2\n","src/new.py":
                    "<｜DSML｜invoke>" if invalid else "b = 3\n"})
            else:
                text=json.dumps({"verdict":"pass","summary":"验证通过","issues":[]})
            yield ProviderEvent("usage",data={"tokens_in":20,"tokens_out":8,
                                  "source":"provider_reported","credits_reported":False})
            yield ProviderEvent("result",data={"text":text})
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    team=await create_team(client,"routine_ex",with_security=True)
    p=await create_project(client,project_tmp,"routine_ex_"+str(invalid)+"_"+str(autocrlf),team["id"])
    root=Path(p["path"])
    await git_ops.run_git(["config", "--local", "core.autocrlf", str(autocrlf).lower()], cwd=str(root))
    git_config=(root/".git/config").read_bytes()
    (root/"src").mkdir(exist_ok=True)
    (root/"tests").mkdir(exist_ok=True)
    (root/"src/old.py").write_bytes(b"a = 1 # ORIGINAL\n")
    (root/"tests/qf_verify.py").write_bytes(
        "import ast,pathlib,unittest\n"
        "class Contract(unittest.TestCase):\n"
        " def test_contract(self):\n"
        "  a=ast.literal_eval(pathlib.Path('src/old.py').read_text().split('=')[1].strip())\n"
        "  b=ast.literal_eval(pathlib.Path('src/new.py').read_text().split('=')[1].strip())\n"
        "  self.assertEqual(a+b,5)\n"
        "unittest.main()\n".encode("utf8"))
    await git_ops.commit_all(str(root),"owner fixture")
    e=client.app_engine
    async with SessionLocal() as db:
        g=grant(await scopes(db,[p["id"]],[wa,ca]))
        project=await db.get(Project,p["id"])
        baseline=await ceo_scope.baseline(project,[],[ceo_scope.PROFILE])
        g["tests"][str(p["id"])]=baseline["inputs"][ceo_scope.TEST]
        for r in await db.scalars(select(Role).where(Role.team_id==team["id"],Role.template_key.in_(("developer","security_engineer","reviewer")))):
            chosen=(ca,cm) if r.template_key=="reviewer" else (wa,wm)
            await call(db,e,g,"role.update",role=r.id,version=r.version,account=chosen[0],model=chosen[1])
            if r.template_key=="developer": dev=r.id
        args=card(p["id"],dev,["src/old.py","src/new.py"])
        args["verify"]=True
        draft=await business(db,e,g,"task.card",args)
        await db.commit()
        tid=draft["id"]
        version=(await call(db,e,g,"task.schedule",task=tid))["version"]
        async with e._mutex:
            started=await call(db,e,g,"task.execute",task=tid,version=version)
        assert started["state"]=="pending" and g["remaining"]==1

    async def status():
        async with SessionLocal() as db:
            state=await call(db,e,g,"task.status",task=tid)
            return state if state["state"] in ("failed","awaiting_approval") else None

    result=await wait_until(status,timeout=15,desc="v3 restricted execution")
    assert (root/"src/old.py").read_bytes()==b"a = 1 # ORIGINAL\n"
    assert (root/"tests/qf_verify.py").read_bytes().endswith(b"unittest.main()\n")
    assert (root/".git/config").read_bytes()==git_config
    assert not (root/"src/new.py").exists()
    async with SessionLocal() as db:
        row=await db.get(Task,tid)
        wt=Path(row.worktree_path)
        assert row.retry_count==0
        if invalid:
            assert result["state"]=="failed",result
            assert result["errorCode"]=="delivery_protocol_markup" and result["statusDetail"]
            assert calls==["developer"]
            assert (wt/"src/old.py").read_bytes()==(b"a = 1 # ORIGINAL\r\n" if autocrlf else b"a = 1 # ORIGINAL\n")
            assert not (wt/"src/new.py").exists()
        else:
            assert result["state"]=="awaiting_approval",result
            assert calls==["developer","security_engineer","reviewer"]
            assert (wt/"src/old.py").read_text().strip()=="a = 2"
            assert (wt/"src/new.py").read_text().strip()=="b = 3"
            evidence=await call(db,e,g,"task.evidence",task=tid)
            assert evidence["verified_real_commands"] and evidence["passed"]
            report=await call(db,e,g,"task.result",task=tid,path="src/new.py")
            assert report["content"]=="b = 3\n" and report["next"] is None
            diff=await call(db,e,g,"task.diff",task=tid,path="src/old.py")
            assert "+a = 2" in diff["content"]
            usage=await call(db,e,g,"task.usage",task=tid)
            assert usage and any(r["tokens_in"]==20 for r in usage)
        assert len(list(await db.scalars(select(TaskRun).where(TaskRun.task_id==tid))))==len(calls)
