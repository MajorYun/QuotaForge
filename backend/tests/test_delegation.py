import asyncio
import json
import secrets
import time
import httpx
import pytest
from sqlalchemy import select
from app import dot
from app.main import create_app
from app.desktop_session import protect
from app.db import SessionLocal
from app.models import Account, Provider, Role, ModelRecord, Approval, Task
from app.services import engine, delegation as d
from app.providers.base import ProviderEvent
from tests.helpers import create_project, create_team


@pytest.mark.parametrize("minutes",[0,-1,True,0.5,44641,"30"])
def test_invalid(minutes):
    with pytest.raises(ValueError):
        d.window(dict(mode="read",minutes=minutes),100)


def test_window():
    for n in (1,60,1440,10080,43200,44640):
        assert d.window(dict(mode="read",minutes=n),100)==(100,100+60*n)
    with pytest.raises(ValueError):
        d.window(dict(mode="owner",minutes=1),100)
    assert d.window(dict(mode="write",start="1970-01-01T08:02:00+08:00",end=d.stamp(240)),100)==(120,240)


class Vault:
    key = None
    def set_password(self,s,p,k): self.key=k
    def get_password(self,s,p): return self.key
    def delete_password(self,s,p): self.key=None


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["valid", "markup", "escaped_markup", "syntax", "duplicate",
                                      "wrong_path", "two_finals", "no_final", "tool", "plain"])
async def test_delegated(client, project_tmp, monkeypatch, scenario):
    calls=[]
    class Stub:
        async def start_task(self,req):
            assert not req.role_allowed_tools and not req.session_id
            calls.append(req.mode)
            if req.mode != "execute":
                yield ProviderEvent("result", data={"text": '{"passed":true,"summary":"ok","issues":[]}'})
                return
            valid = json.dumps({"src/hello.py": "x = 7\n"})
            yield ProviderEvent("message", "untrusted assistant text", data={"text": valid})
            if scenario == "no_final":
                return
            if scenario == "tool":
                yield ProviderEvent("tool", "unauthorized tool invocation", data={"tool": "Write"})
            bodies = {
                "valid": valid, "markup": 'x=7\n<｜DSML｜invoke name="Write">',
                "escaped_markup": json.dumps({"src/hello.py": "# <｜DSML｜invoke>\nx=7"}),
                "syntax": json.dumps({"src/hello.py": "x = @"}),
                "duplicate": '{"src/hello.py":"x=1", "src/hello.py":"x=7"}',
                "wrong_path": json.dumps({"src/other.py": "x=7"}),
                "two_finals": valid, "tool": valid, "plain": "x=7",
            }
            yield ProviderEvent("result", data={"text": bodies[scenario]})
            if scenario == "two_finals":
                yield ProviderEvent("result", data={"text": valid})
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    team=await create_team(client,"stub")
    p=await create_project(client,project_tmp,"synthetic-" + scenario,team["id"])
    pid=p["id"]
    async with SessionLocal() as db:
        prov=Provider(kind="workbuddy",name="stub-only",display_name="Stub")
        db.add(prov)
        await db.flush()
        a=Account(provider_id=prov.id,label="fixture",auth_mode="cli_login",status="active")
        m=ModelRecord(provider_id=prov.id,model_key="stub",display_name="stub",supports_tools=True,capabilities=["repo_edit","review","chat"])
        db.add_all([a,m])
        await db.flush()
        for r in await db.scalars(select(Role).where(Role.team_id==team["id"])):
            r.account_id,r.provider_id,r.model_id=a.id,prov.id,m.id
        await db.commit()
    app=create_app()
    app.state.engine=client.app_engine
    vault=Vault()
    protect(app,"a"*64,36473,vault)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:36473") as h:
        async def owner(action,**kw):
            return await h.post("/api/desktop/dot",headers={"x-qf-desktop":"a"*64},json=dict(action=action,**kw))
        async def rpc(op,*args,code=200,nonce=None):
            body=json.dumps(dict(op=op,args=list(map(str,args)),nonce=nonce or secrets.token_hex(),time=int(time.time()))).encode()
            res=await h.post("/api/dot",content=body,headers={"x-qf-dot":dot.signature(key,body)})
            assert res.status_code==code,(op,res.text)
            return res.json()
        settings=dict(bindings=[[pid,team["id"]]],mode="write",accounts=[a.id],execute=True,taskLimit=1,requestLimit=2)
        assert (await owner("enable",**dict(settings,accounts=[]),minutes=1)).status_code==400
        now=time.time()
        assert (await owner("enable",**settings,start=d.stamp(now+60),end=d.stamp(now+120))).json()["scheduled"]
        key=vault.key
        await rpc("projects",code=403)
        await owner("revoke")
        assert (await owner("enable",**settings,minutes=1)).status_code==200
        key=vault.key
        await rpc("projects",nonce="one")
        await rpc("projects",nonce="one",code=403)
        draft=await rpc("draft",pid,"src/hello.py","Fixture")
        t=draft["task"]
        ver=(await rpc("schedule",pid,t))["version"]
        args=(pid,t,draft["plan"],ver)
        await rpc("execute",*args[:-1],"wrong",code=403)
        await rpc("execute",pid+1,*args[1:],code=403)
        for op in ("approve","merge","release","enable"):
            await rpc(op,*args,code=403)
        async with SessionLocal() as db:
            role=await db.get(Role,(await db.get(Task,t)).role_id)
            old=role.system_prompt
            role.system_prompt="changed"
            await db.commit()
            await rpc("execute",*args,code=403)
            role.system_prompt=old
            await db.commit()
        assert not (await rpc("execute",*args))["duplicate"]
        assert (await rpc("execute",*args))["duplicate"]
        for _ in range(100):
            await asyncio.sleep(.1)
            async with SessionLocal() as db:
                row=await db.get(Task,t)
                if row.status not in ("pending","running","auditing"):
                    break
        from pathlib import Path
        if scenario != "valid":
            codes = {
                "markup": "delivery_protocol_markup", "escaped_markup": "delivery_protocol_markup",
                "syntax": "delivery_syntax", "duplicate": "delivery_duplicate_path",
                "wrong_path": "delivery_path_mismatch", "two_finals": "delivery_multiple_finals",
                "no_final": "delivery_final_missing", "tool": "delivery_tool_forbidden",
                "plain": "delivery_invalid_json",
            }
            assert row.status == "failed" and row.error_code == codes[scenario], (row.status, row.status_detail, calls)
            assert not (Path(row.worktree_path)/"src/hello.py").exists()
            assert not (Path(p["path"])/"src/hello.py").exists()
            assert row.retry_count == 0 and calls == ["execute"]
            await owner("revoke")
            return
        assert row.status=="awaiting_approval",(row.status,row.status_detail,calls)
        assert (Path(row.worktree_path)/"src/hello.py").read_text().strip()=="x = 7"
        assert not (Path(p["path"])/"src/hello.py").exists()
        assert len(calls)==2
        async with SessionLocal() as db:
            assert await db.scalar(select(Approval.actor).where(Approval.task_id==t))=="delegated_dot"
        second=await rpc("draft",pid,"src/next.py","Second")
        v=(await rpc("schedule",pid,second["task"]))["version"]
        await rpc("execute",pid,second["task"],second["plan"],v,code=403)
        await owner("revoke")
        await rpc("execute",*args,code=403)
        await owner("enable",**dict(settings,execute=False),minutes=1)
        key=vault.key
        await rpc("execute",*args,code=403)
        await owner("revoke")

def test_delivery_parser_preserves_exact_multiple_files():
    from app.services.delivery_protocol import parse_delivery, DeliveryRejected

    files = {"src/a.py": "a = '中文'\n", "src/b.py": "b = 2\n"}
    assert parse_delivery(json.dumps(files, ensure_ascii=False), list(files)) == files
    invalid_cases = [
        ({"src/a.py": files["src/a.py"], "src/b.py": "b = @"}, "delivery_syntax"),
        ({"src/a.py": files["src/a.py"], "src/b.py": "# <｜DSML｜invoke>\nb=2"}, "delivery_protocol_markup"),
        ({"src/a.py": files["src/a.py"], "src/b.py": "界" * 15000}, "delivery_size"),
        ({"src/a.py": files["src/a.py"], "src/b.py": "\0"}, "delivery_protocol_markup"),
        ({"src/a.py": files["src/a.py"], "src/b.py": 7}, "delivery_invalid_content"),
        ({"src/a.py": files["src/a.py"], "src/b.py": "\ud800"}, "delivery_encoding"),
    ]
    for invalid, code in invalid_cases:
        with pytest.raises(DeliveryRejected) as exc:
            parse_delivery(json.dumps(invalid), list(files))
        assert exc.value.code == code and not exc.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_result", [None, {}, "", "valid"])
async def test_workbuddy_stream_separates_final_from_assistant(monkeypatch, tmp_path, terminal_result):
    from types import SimpleNamespace
    from app.providers import workbuddy
    from app.providers.base import TaskRequest
    import sys

    adapter = workbuddy.WorkBuddyAdapter(SimpleNamespace(config={}))
    monkeypatch.setattr(workbuddy, "delegated_binary", lambda *a, **kw: sys.executable)
    monkeypatch.setattr(adapter, "_command", lambda *a: [sys.executable])

    class FakeProc:
        returncode = 0
    proc = FakeProc()

    async def spawn(*args, **kwargs):
        return proc

    answer = json.dumps({"src/hello.py": "x=7"})
    async def stream(*args):
        yield "stdout", json.dumps({"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "not an artifact"},
            {"type": "text", "text": answer},
        ]}})
        if terminal_result is not None:
            yield "stdout", json.dumps({"type": "result", "subtype": "success",
                                       "result": answer if terminal_result == "valid" else terminal_result,
                                       "usage": {"input_tokens": 10, "output_tokens": 5}})

    monkeypatch.setattr(workbuddy, "spawn_cli", spawn)
    monkeypatch.setattr(workbuddy, "stream_cli_lines", stream)
    req = TaskRequest(1, 2, 3, mode="execute", worktree_path=str(tmp_path),
                      context={"_delegated_cli_roots": [str(tmp_path)]})
    events = [event async for event in adapter.start_task(req)]
    assert any(e.type == "thinking" for e in events)
    assert any(e.type == "message" for e in events)
    finals = [e for e in events if e.type == "result"]
    errors = [e for e in events if e.type == "error"]
    if terminal_result == "valid":
        assert len(finals) == 1 and finals[0].data["text"] == answer and not errors
    else:
        assert not finals and len(errors) == 1 and errors[0].data["code"] == "delivery_final_missing"
        assert errors[0].data["retryable"] is False
