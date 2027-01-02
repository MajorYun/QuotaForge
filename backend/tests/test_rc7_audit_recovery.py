"""Deterministic RC.6 technical audit failures and explicit code-review-only recovery."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.ceo_routine_ops import business, scopes
from app.db import SessionLocal
from app.models import Plan, Task, TaskRun
from app.providers.base import ProviderError, ProviderEvent, TaskRequest
from app.services import engine, git_ops, delegation
from tests.helpers import create_project, create_team, wait_until
from tests.test_ceo_v2 import catalog_login
from tests.test_ceo_routine_ops import call, card, grant


@pytest.mark.asyncio
@pytest.mark.parametrize("failure",["cleanup","late_provider_error","malformed","diff_only"])
async def test_audit_recovery(client,project_tmp,monkeypatch,failure):
    wb,wa,wm=await catalog_login(client,monkeypatch,"workbuddy")
    codex,ca,cm=await catalog_login(client,monkeypatch,"codex")
    calls=[]
    review_attempts=0
    class Stub:
        async def start_task(self,req):
            nonlocal review_attempts
            calls.append(req.template_key)
            if req.mode=="execute":
                text=json.dumps({"src/new.py":"b = 3\n"})
            else:
                text=json.dumps({"verdict":"pass","summary":"验证通过","issues":[]})
            if req.template_key=="reviewer":
                review_attempts+=1
                if review_attempts==1 and failure in ("malformed","diff_only"):
                    text="commentary "+text
            yield ProviderEvent("usage",data={"tokens_in":20,"tokens_out":8,
                                   "source":"provider_reported","credits_reported":False})
            yield ProviderEvent("result",data={"text":text})
            if req.template_key=="reviewer" and review_attempts==1 and failure=="late_provider_error":
                raise PermissionError("C:/Users/private/account.json")
    original=delegation.tempfile.TemporaryDirectory
    class BrokenCleanup:
        def __init__(self,*args,**kwargs):
            self.inner=original(*args,**kwargs)
            self.name=self.inner.name
        def cleanup(self):
            self.inner.cleanup()
            if calls[-1:]==["reviewer"] and review_attempts==1 and failure=="cleanup":
                raise PermissionError("C:/Users/private/account.json")
        def __enter__(self): return self.name
        def __exit__(self,*args): self.cleanup()
    monkeypatch.setattr(delegation.tempfile,"TemporaryDirectory",BrokenCleanup)
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    team=await create_team(client,"reaudit",with_security=True)
    p=await create_project(client,project_tmp,"reaudit_"+failure,team["id"])
    root=Path(p["path"])
    if failure!="diff_only":
        # A real, owner-pinned functional test was executed on the original
        # commit. Re-review must preserve it without rerunning it.
        (root/"tests").mkdir(exist_ok=True)
        (root/"tests/qf_verify.py").write_text(
            "import pathlib\nassert pathlib.Path('src/new.py').read_text().strip() == 'b = 3'\n",encoding="utf8")
        await git_ops.commit_all(str(root),"owner-approved test")
    e=client.app_engine
    from app.models import Role
    async with SessionLocal() as db:
        g=grant(await scopes(db,[p["id"]],[wa,ca]))
        if failure!="diff_only":
            from app.services import ceo_scope
            from app.models import Project
            baseline=await ceo_scope.baseline(await db.get(Project,p["id"]),[],[ceo_scope.PROFILE])
            g["tests"][str(p["id"])]=baseline["inputs"][ceo_scope.TEST]
        for r in await db.scalars(select(Role).where(Role.team_id==team["id"],Role.template_key.in_(("developer","security_engineer","reviewer")))):
            chosen=(ca,cm) if r.template_key=="reviewer" else (wa,wm)
            await call(db,e,g,"role.update",role=r.id,version=r.version,account=chosen[0],model=chosen[1])
            if r.template_key=="developer": dev=r.id
        args=card(p["id"],dev,["src/new.py"])
        args["verify"]=failure!="diff_only"
        draft=await call(db,e,g,"task.card",**args)
        tid=draft["id"]
        version=(await call(db,e,g,"task.schedule",task=tid))["version"]
        async with e._mutex: await call(db,e,g,"task.execute",task=tid,version=version)
    async def terminal():
        async with SessionLocal() as db:
            t=await db.get(Task,tid)
            return t.status if tid not in e._active and t.status in ("failed","awaiting_approval") else None
    assert await wait_until(terminal,timeout=15,desc="first technical audit failure")=="failed"
    async with SessionLocal() as db:
        t=await db.get(Task,tid)
        evidence=await call(db,e,g,"task.evidence",task=tid)
        expected={"cleanup":"audit_cleanup_failed","late_provider_error":"audit_local_permission",
                  "malformed":"audit_unparsable","diff_only":"audit_unparsable"}[failure]
        assert t.error_code==expected,evidence
        assert evidence["auditError"]["code"]==expected and evidence["auditError"]["message"]
        messages=(await call(db,e,g,"task.events",task=tid))
        # A safe diagnostic is visible, no absolute path or credential leakage.
        assert "C:/Users/private" not in json.dumps(messages)
        head=t.test_report["reviewed_head"]
        prior=evidence["runs"][0]["id"]
        assert calls==["developer","security_engineer","reviewer"]
        wt=Path(t.worktree_path)
        assert (wt/"src/new.py").read_text()=="b = 3\n"
        assert not (root/"src/new.py").exists()
        plan=await db.get(Plan,t.plan_id)
        assert len(plan.raw["role_versions"])==3
        if failure=="cleanup":
            # Emulate RC.6 persisted plan missing the role pin due to JSON
            # autoflush; reconstruct only from immutable role history/run data.
            assert t.test_report["functional_tests"]=="passed"
            legacy_scope={k:v for k,v in plan.raw["scope"].items() if k!="checkout"}
            plan.raw={**{k:v for k,v in plan.raw.items() if k!="role_versions"},"scope":legacy_scope}
            await db.commit()
        # New grant (e.g. after an application update) authorizes the same project.
        g["id"]="newly-approved-grant"
        g["_post_commit"]=[]
        if failure=="diff_only":
            from app.services.delegation import GrantError
            assert t.test_report["functional_tests"]=="not_run" and t.test_report["passed"]
            with pytest.raises(GrantError,match="固定功能测试"):
                await business(db,e,g,"task.reaudit",{"task":tid,"prior":prior,"head":head})
            assert not g["_post_commit"] and g["remaining"]==1
            assert calls==["developer","security_engineer","reviewer"]
            return
        # Restore exactly the delivered bytes, not text-mode output
        # (which translates LF to CRLF on Windows and rightly changes the pin).
        delivered = wt/"src/new.py"
        original_bytes = delivered.read_bytes()
        tampered = original_bytes.replace(b"3", b"9")
        assert tampered != original_bytes
        delivered.write_bytes(tampered)
        with pytest.raises(Exception):
            await business(db,e,g,"task.reaudit",{"task":tid,"prior":prior,"head":head})
        assert not g["_post_commit"]
        delivered.write_bytes(original_bytes)
        assert delivered.read_bytes()==original_bytes
        assert not await git_ops.is_dirty(str(wt))
        latest=await db.get(TaskRun,prior)
        reviewer=await db.get(Role,latest.role_id)
        old_prompt=reviewer.system_prompt
        reviewer.system_prompt="mutated reviewer prompt"
        await db.flush()
        with pytest.raises(Exception):
            await business(db,e,g,"task.reaudit",{"task":tid,"prior":prior,"head":head})
        reviewer.system_prompt=old_prompt
        await db.flush()
        assert not g["_post_commit"]
        async with e._mutex:
            result=await business(db,e,g,"task.reaudit",{"task":tid,"prior":prior,"head":head})
            await db.commit()
            for callback in g["_post_commit"]: callback()
        assert result["developerCalls"]==0 and result["reviewCalls"]==1 and g["remaining"]==0
    assert await wait_until(terminal,timeout=15,desc="explicit review-only recovery")=="awaiting_approval"
    assert calls==["developer","security_engineer","reviewer","reviewer"]
    async with SessionLocal() as db:
        t=await db.get(Task,tid)
        assert t.test_report["reviewed_head"]==head and t.retry_count==0
        assert await git_ops.rev_parse(t.worktree_path,"HEAD")==head
        assert not (root/"src/new.py").exists()
        runs=list(await db.scalars(select(TaskRun).where(TaskRun.task_id==tid).order_by(TaskRun.id)))
        assert [r.phase for r in runs]==["execute","security","audit","audit"]
        assert [r.status for r in runs]==["succeeded","succeeded","failed","succeeded"]
    assert (await client.post(f"/api/tasks/{tid}/approve")).status_code==200
    assert (root/"src/new.py").read_text()=="b = 3\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario",["success","closed","no_final","multiple","wrong_turn","failed"])
async def test_codex_terminal_protocol(tmp_path,monkeypatch,scenario):
    from app.providers import codex
    class Stream:
        cancel_requested=False
        def __init__(self): self.closed=False
        async def open_stream(self,*args): return self
        async def request(self,method,params,timeout):
            return {"thread":{"id":"thread"},"turn":{"id":"turn"}}
        async def events(self,timeout):
            def item(i,phase,text):
                return {"method":"item/completed","params":{"threadId":"thread","turnId":"turn",
                        "item":{"type":"agentMessage","id":i,"phase":phase,"text":text}}}
            yield item("a","commentary","thinking or progress")
            if scenario!="no_final":
                yield item("b","final_answer",'{"verdict":"pass","summary":"ok","issues":[]}')
            if scenario=="multiple": yield item("c","final_answer","{}")
            yield {"method":"thread/tokenUsage/updated","params":{"tokenUsage":{"last":{"inputTokens":17}}}}
            if scenario!="closed":
                yield {"method":"turn/completed","params":{"turn":{"id":"other" if scenario=="wrong_turn" else "turn",
                       "status":"failed" if scenario=="failed" else "completed"}}}
        def close(self): self.closed=True
    stream=Stream()
    monkeypatch.setattr(codex,"get_host",lambda *_:stream)
    monkeypatch.setattr(codex,"delegated_binary",lambda *a,**k:"codex")
    async def supports(*a): return True
    monkeypatch.setattr(codex,"supports_ephemeral",supports)
    adapter=codex.CodexAdapter(SimpleNamespace(config={}))
    req=TaskRequest(1,2,3,mode="audit",worktree_path=str(tmp_path),
                    context={"_delegated_cli_roots":[str(tmp_path)]})
    events=[]
    if scenario in ("success","failed"):
        events=[e async for e in adapter._run_appserver(req,False)]
    else:
        with pytest.raises(ProviderError):
            async for e in adapter._run_appserver(req,False): events.append(e)
    assert stream.closed
    assert sum(e.type=="result" for e in events)==int(scenario=="success")
    if scenario=="success":
        assert json.loads(next(e.data["text"] for e in events if e.type=="result"))["verdict"]=="pass"
        assert any(e.type=="usage" for e in events)
