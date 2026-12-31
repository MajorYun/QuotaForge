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
async def test_delegated(client, project_tmp, monkeypatch):
    calls=[]
    class Stub:
        async def start_task(self,req):
            assert not req.role_allowed_tools and not req.session_id
            calls.append(req.mode)
            yield ProviderEvent("result",data={"text":"x = 7\n" if req.mode=="execute" else '{"passed":true,"summary":"ok","issues":[]}'})
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    team=await create_team(client,"stub")
    p=await create_project(client,project_tmp,"synthetic",team["id"])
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
        assert row.status=="awaiting_approval",(row.status,row.status_detail,calls)
        from pathlib import Path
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
