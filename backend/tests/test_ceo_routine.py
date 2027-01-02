"""Actual desktop signed API, persistent device, root scope and delegated workflow."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import secrets
import time
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app import ceo, ceo_routine
from app.db import SessionLocal
from app.desktop_session import protect
from app.main import create_app
from app.models import Account, ModelRecord, Provider, Role, Task, TaskRun, Team
from app.providers.base import ProviderEvent, ModelInfo
from app.providers.workbuddy import WorkBuddyAdapter
from app.services import engine, git_ops
from tests.helpers import create_project, create_team, wait_until
from tests.test_ceo_v2 import catalog_login, proof_fields


def fixture_vault():
    pins = {}
    return SimpleNamespace(get_password=lambda s,k:pins.get((s,k)),
                           set_password=lambda s,k,v:pins.update({(s,k):v}),
                           delete_password=lambda s,k:pins.pop((s,k),None))


@asynccontextmanager
async def routine(client, vault, signer):
    app = create_app()
    token = secrets.token_hex(32)
    app.state.engine = client.app_engine
    protect(app, token, 36473, vault)
    target = "127.0.0.1:36473"
    public = signer.public_key().public_bytes_raw().hex()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://"+target) as h:
        async def owner(action, expected=200, legacy=False, **kwargs):
            res = await h.post("/api/desktop/dot" if legacy=="dot" else "/api/desktop/ceo" if legacy else ceo_routine.OWNER,
                               headers={"x-qf-desktop":token}, json=dict(action=action,**kwargs))
            assert res.status_code == expected, res.text
            return res.json()

        async def pair(action="request", key=signer, expected=200, spec=None, **changes):
            fields = dict(target=target,public=key.public_key().public_bytes_raw().hex(),
                          action=action,time=int(time.time()),nonce=secrets.token_hex(16))
            if spec is not None:
                fields["proposal"]=spec
            fields.update(changes)
            body = ceo.canonical(fields)
            r=await h.post(ceo_routine.PAIR,content=body,
                           headers={"x-qf-ceo":key.sign(ceo_routine.PAIR_DOMAIN+body).hex()})
            assert r.status_code==expected,r.text
            return r.json()

        async def call(grant, op, args=None, expected=200, key=signer, **changes):
            fields=dict(target=target,grant=grant,op=op,args=args or {},time=int(time.time()),nonce=secrets.token_hex(16))
            fields.update(changes)
            body=ceo.canonical(fields)
            r=await h.post(ceo_routine.ROUTE,content=body,headers={"x-qf-ceo":key.sign(ceo_routine.DOMAIN+body).hex()})
            if expected is None:
                assert 400 <= r.status_code < 500, r.text
            else:
                assert r.status_code==expected,(op,r.text)
            return r.json()
        try:
            yield owner,pair,call,h,target
        except BaseException:
            # Failure of one isolated fixture must not leave its pinned device
            # files to invalidate unrelated tests with a different fake vault.
            await h.post(ceo_routine.OWNER,headers={"x-qf-desktop":token},json={"action":"forget"})
            raise


def make_proposal(projects,accounts,tests=(),taskLimit=6,minutes=0,operations=None,budgets=(),**extra):
    from app.ceo_routine_ops import OPS
    return dict(projects=projects,accounts=accounts,tests=list(tests),minutes=minutes,
                taskLimit=taskLimit,operations=sorted(OPS) if operations is None else operations,
                budget=list(budgets),**extra)


async def allow(owner):
    pending=(await owner("status"))["pending"]
    assert pending
    return await owner("allow",pending=pending["id"],fingerprint=pending["fingerprint"],preview=pending["preview"])


async def deny(owner):
    pending=(await owner("status"))["pending"]
    assert pending
    return await owner("deny",pending=pending["id"],fingerprint=pending["fingerprint"],preview=pending["preview"])


@pytest.mark.asyncio
async def test_pair_persist_root_preview_replay_revoke(client, project_tmp, monkeypatch):
    team=await create_team(client,"root-one")
    p=await create_project(client,project_tmp,"routine-one",team["id"])
    other=await create_project(client,project_tmp,"routine-two",team["id"])
    provider_id,aid,_=await catalog_login(client,monkeypatch,"workbuddy")
    key, attacker, vault=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate(),fixture_vault()
    fp=hashlib.sha256(key.public_key().public_bytes_raw()).hexdigest()
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        assert (await h.post(ceo_routine.OWNER,json={"action":"status"})).status_code==403
        assert (await owner("status"))["pending"] is None
        nonce=secrets.token_hex(16)
        assert (await pair(expected=400))["code"]=="proposal_required"
        spec=make_proposal([p["id"]],[aid])
        first=await pair(nonce=nonce,spec=spec)
        assert first["fingerprint"]==fp and not first["trusted"] and first["grant"] is None
        await pair(nonce=nonce,spec=spec,expected=403)
        await pair(key=attacker,spec=spec,expected=403)
        assert (await pair("status"))["pending"]==first["pending"]
        old=(await owner("status"))["pending"]
        assert [x["id"] for x in old["proposal"]["projects"]]==[p["id"]]
        # The owner cannot substitute scopes into the signed request.
        await owner("allow",expected=400,pending=old["id"],fingerprint=fp,preview=old["preview"],
                    projects=[p["id"],other["id"]])
        # Change an actual selected account identity, not unrelated inventory.
        async with SessionLocal() as db:
            provider=await db.get(Provider,provider_id)
            provider.config={**provider.config,"effort":"high"}
            await db.commit()
        await owner("allow",expected=409,pending=old["id"],fingerprint=fp,preview=old["preview"])
        assert (await owner("status"))["pending"]["stale"]
        fresh=await pair(spec=spec)
        assert fresh["pending"]!=first["pending"]
        state=await allow(owner)
        grant=state["grant"]["id"]
        assert state["device"]["fingerprint"]==fp
        status_nonce=secrets.token_hex(16)
        assert (await pair("status",nonce=status_nonce))["grant"]["id"]==grant
        n=secrets.token_hex(16)
        assert [r["id"] for r in await call(grant,"project.list",nonce=n)]==[p["id"]]
        await call(grant,"project.list",nonce=n,expected=403)
        await call(grant,"project.get",{"project":other["id"]},expected=None)
        await call(grant,"project.list",key=attacker,expected=403)
        await call(grant,"file.read",{"path":"/etc/passwd"},expected=403)
        await call(grant,"project.list",target="127.0.0.1:1",expected=403)
        await call(grant,"project.list",time=0,expected=403)
        # Even a valid pairing signature cannot authorize a routine action.
        raw=ceo.canonical(dict(target=target,grant=grant,op="project.list",args={},
                               time=int(time.time()),nonce=secrets.token_hex(16)))
        bad=await h.post(ceo_routine.ROUTE,content=raw,headers={"x-qf-ceo":key.sign(ceo_routine.PAIR_DOMAIN+raw).hex()})
        assert bad.status_code==403
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        assert (await owner("status"))["grant"]["id"]==grant
        await pair(nonce=nonce,spec=spec,expected=403)
        await pair("status",nonce=status_nonce,expected=403)
        await call(grant,"project.list",nonce=n,expected=403)
        assert await call(grant,"project.list")
        revoked=await owner("revoke")
        assert not revoked["grant"] and revoked["device"]["fingerprint"]==fp
        await call(grant,"project.list",expected=403)
        assert (await pair(spec=make_proposal([p["id"],other["id"]],[aid],taskLimit=3)))["trusted"]
        again=await allow(owner)
        assert again["grant"]["id"]!=grant
        assert len(await call(again["grant"]["id"],"project.list"))==2
        await owner("forget")
        await call(again["grant"]["id"],"project.list",expected=403)
        assert not (await pair(spec=spec))["trusted"]
        await owner("forget")


@pytest.mark.asyncio
async def test_legacy_public_identity_migrates_without_challenge(client,project_tmp):
    team=await create_team(client,"legacy")
    p=await create_project(client,project_tmp,"legacy-migration",team["id"])
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        legacy_dot=dict(legacy="dot",bindings=[[p["id"],team["id"]]],accounts=[],mode="read",minutes=10,execute=False)
        assert (await owner("enable",**legacy_dot))["active"]
        challenge=await owner("challenge",legacy=True)
        old=await owner("pair",legacy=True,**proof_fields(key,challenge),project=p["id"],team=team["id"],
                        minutes=0,persistent=True,ops=["roles"],pairs=[],edits=[],profiles=[])
        assert old["active"]
        assert (await pair(spec=make_proposal([p["id"]],[])))["trusted"]
        grant=await allow(owner)
        assert grant["device"]["fingerprint"]==old["client"]
        assert not (await owner("status",legacy=True))["active"]
        assert not (await owner("status",legacy="dot"))["active"]
        await owner("enable",expected=400,**legacy_dot)
        challenge=await owner("challenge",legacy=True)
        await owner("pair",legacy=True,expected=400,**proof_fields(key,challenge),project=p["id"],team=team["id"],
                    minutes=0,persistent=True,ops=["roles"],pairs=[],edits=[],profiles=[])
        await owner("forget")


@pytest.mark.asyncio
async def test_routine_revoke_rolls_back_in_flight_mutation(client,project_tmp,monkeypatch):
    from app import ceo_routine_ops as ops
    team=await create_team(client,"rollback")
    p=await create_project(client,project_tmp,"rollback",team["id"])
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    started,resume=asyncio.Event(),asyncio.Event()
    original=ops.business
    async def delayed(*args):
        value=await original(*args)
        if args[3]=="team.create":
            started.set()
            await resume.wait()
        return value
    monkeypatch.setattr(ops,"business",delayed)
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        await pair(spec=make_proposal([p["id"]],[]))
        g=(await allow(owner))["grant"]["id"]
        writing=asyncio.create_task(call(g,"team.create",{"name":"不会保存"},expected=403))
        await asyncio.wait_for(started.wait(),5)
        revoking=asyncio.create_task(owner("revoke"))
        await asyncio.sleep(.03)
        resume.set()
        await asyncio.gather(writing,revoking)
        async with SessionLocal() as db:
            assert not await db.scalar(select(Team.id).where(Team.name=="不会保存"))
        await owner("forget")


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_final",[False,True])
async def test_signed_routine_two_projects_existing_and_new_files(client,project_tmp,monkeypatch,bad_final):
    calls=[]
    class Stub:
        async def start_task(self,req):
            assert not req.role_allowed_tools and not req.session_id
            calls.append((req.task_id,req.template_key))
            if req.mode=="execute":
                if "src/old.py" in req.deliverables:
                    assert "ORIGINAL" in req.description
                body=json.dumps({p: ("<｜DSML｜invoke>" if bad_final and p=="src/new.py" else "value = 2\n")
                                 for p in req.deliverables})
            else:
                body=json.dumps({"verdict":"pass","summary":"独立检查完成","issues":[]})
            yield ProviderEvent("usage",data={"source":"provider_reported","tokens_in":42,"tokens_out":7})
            yield ProviderEvent("result",data={"text":body})
    monkeypatch.setattr(engine,"build_adapter",lambda *a:Stub())
    monkeypatch.setattr(client.app_engine,"_should_sync_quota",lambda *a:False)
    _,wa,wm=await catalog_login(client,monkeypatch,"workbuddy")
    _,ca,cm=await catalog_login(client,monkeypatch,"codex")
    t1=await create_team(client,"first",with_security=True)
    t2=await create_team(client,"second",with_security=True)
    p1=await create_project(client,project_tmp,"routine-first-"+str(bad_final),t1["id"])
    p2=await create_project(client,project_tmp,"routine-second-"+str(bad_final),t2["id"])
    root=Path(p1["path"])
    (root/"src").mkdir(exist_ok=True)
    (root/"src/old.py").write_text("value = 0 # ORIGINAL\n",encoding="utf8")
    await git_ops.commit_all(str(root),"fixture original")
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        await pair(spec=make_proposal([p1["id"],p2["id"]],[wa,ca],taskLimit=2))
        g=(await allow(owner))["grant"]["id"]
        pool=await call(g,"model.list")
        assert {(x["account"],x["model"]) for x in pool if x["execution"]}>={(wa,wm),(ca,cm)}
        developers={}
        for t in (t1,t2):
            for r in await call(g,"role.list",{"team":t["id"]}):
                if r["template"] in ("developer","security_engineer","reviewer"):
                    a,m=(ca,cm) if r["template"]=="reviewer" else (wa,wm)
                    changed=await call(g,"role.update",dict(role=r["id"],version=r["version"],account=a,model=m))
                    if r["template"]=="developer":
                        developers[t["id"]]=changed["id"]
        def card(p,t,files):
            return dict(project=p["id"],role=developers[t["id"]],title="双文件普通开发",
                        goal="Make two small modules",plan="Implement simple values",
                        nonGoals="No external access",tests=["Inspect source and diff"],files=files,dependencies=[],verify=False)
        for path in ("../escape.py","backend/app/ceo.py","src/secret.py"):
            await call(g,"task.card",card(p1,t1,[path]),expected=None)
        first=await call(g,"task.card",card(p1,t1,["src/old.py","src/new.py"]))
        tid=first["id"]
        version=(await call(g,"task.schedule",{"task":tid}))["version"]
        await call(g,"task.execute",{"task":tid,"version":version})
        async def done():
            state=await call(g,"task.status",{"task":tid})
            return state if state["state"] in ("awaiting_approval","failed") else None
        state=await wait_until(done,timeout=20,desc="v3 delegated review")
        assert (root/"src/old.py").read_text()=="value = 0 # ORIGINAL\n"
        assert not (root/"src/new.py").exists()
        if bad_final:
            assert state["state"]=="failed" and state["errorCode"]=="delivery_protocol_markup",state
            assert state["statusDetail"] and calls==[(tid,"developer")]
            await call(g,"task.result",{"task":tid,"path":"src/old.py"},expected=None)
            async with SessionLocal() as db:
                row=await db.get(Task,tid)
                assert row.retry_count==0
                assert (Path(row.worktree_path)/"src/old.py").read_text()=="value = 0 # ORIGINAL\n"
                assert not (Path(row.worktree_path)/"src/new.py").exists()
        else:
            assert state["state"]=="awaiting_approval",state
            assert [x[1] for x in calls]==["developer","security_engineer","reviewer"]
            result=await call(g,"task.result",{"task":tid,"path":"src/old.py"})
            assert result["content"]=="value = 2\n"
            diff=await call(g,"task.diff",{"task":tid,"path":"src/old.py"})
            assert "+value = 2" in diff["content"]
            assert await call(g,"task.events",{"task":tid})
            assert (await call(g,"task.evidence",{"task":tid}))["verification"]["delivery_ok"]
            async with SessionLocal() as db:
                completed=await db.get(Task,tid)
                changed_file=Path(completed.worktree_path)/"src/old.py"
            changed_file.write_text("value = 99\n",encoding="utf8")
            await call(g,"task.result",{"task":tid,"path":"src/old.py"},expected=None)
        # Second project and new file: same one-time owner grant.
        second=await call(g,"task.card",card(p2,t2,["src/second.py"]))
        v=(await call(g,"task.schedule",{"task":second["id"]}))["version"]
        await call(g,"task.execute",{"task":second["id"],"version":v})
        async def done2():
            s=await call(g,"task.status",{"task":second["id"]})
            return s if s["state"]=="awaiting_approval" else None
        await wait_until(done2,timeout=20,desc="second project")
        assert (await owner("status"))["grant"]["remaining"]==0
        third=await call(g,"task.card",card(p2,t2,["src/third.py"]))
        v=(await call(g,"task.schedule",{"task":third["id"]}))["version"]
        await call(g,"task.execute",{"task":third["id"],"version":v},expected=None)
        await owner("revoke")
        await call(g,"task.list",{"project":p1["id"]},expected=403)
        await owner("forget")


@pytest.mark.asyncio
async def test_exact_operations_budget_and_denial(client,project_tmp):
    from app.services import budget
    team=await create_team(client,"budget")
    p=await create_project(client,project_tmp,"proposal-budget",team["id"])
    signer,vault=Ed25519PrivateKey.generate(),fixture_vault()
    async with SessionLocal() as db:
        await budget.set_policy(db,scope="project",scope_id=p["id"],unit="tokens",cap=100)
        await db.commit()
    spec=make_proposal([p["id"]],[],taskLimit=0,operations=["project.list","budget.list"],
                       budgets=[{"project":p["id"],"unit":"tokens","window":"total","cap":60}])
    async with routine(client,vault,signer) as (owner,pair,call,h,target):
        await pair(spec=spec)
        async with SessionLocal() as db:
            assert (await budget._latest_policies(db))[0].cap==100
        state=await owner("status")
        assert {r["id"] for r in state["pending"]["proposal"]["operations"]}=={"project.list","budget.list"}
        assert state["pending"]["proposal"]["budget"][0]["cap"]==60
        await deny(owner)
        assert (await owner("status"))["pending"] is None
        async with SessionLocal() as db:
            assert (await budget._latest_policies(db))[0].cap==100
        await pair(spec=spec)
        g=(await allow(owner))["grant"]["id"]
        assert (await call(g,"budget.list",{"project":p["id"]}))["policies"][0]["cap"]==60
        assert (await call(g,"team.create",{"name":"越权"},expected=409))["code"]=="operation_rejected"
        # Reject new requests without changing the existing grant.
        await pair(spec=make_proposal([p["id"]],[],taskLimit=0,operations=["project.list"]))
        assert (await deny(owner))["grant"]["id"]==g
        assert await call(g,"project.list")
        await owner("forget")


@pytest.mark.asyncio
async def test_snapshot_all_current_and_rc6_grant_migration(client,project_tmp):
    from app.ceo_store import Store
    team=await create_team(client,"snapshot")
    p=await create_project(client,project_tmp,"proposal-snapshot",team["id"])
    key,vault=Ed25519PrivateKey.generate(),fixture_vault()
    spec=make_proposal("all_current","all_current",taskLimit=0,operations=["project.list"])
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        await pair(spec=spec)
        pending=(await owner("status"))["pending"]
        assert len(pending["proposal"]["projects"])==1
        await create_project(client,project_tmp,"proposal-snapshot-new",team["id"])
        await owner("allow",pending=pending["id"],fingerprint=pending["fingerprint"],preview=pending["preview"],expected=409)
        assert (await owner("status"))["pending"]["stale"]
        await deny(owner)
        await pair(spec=spec)
        g=(await allow(owner))["grant"]["id"]
        assert len(await call(g,"project.list"))==2
        # Emulate an old persistent RC.6 implicit-op state with a valid pin.
        store=Store(vault,target,filename="ceo-grant-v3.json",service="QuotaForge.CEO.Grant.v3")
        old=store.load()
        for field in ("proposal_version","ops","budget","initializations","maintenance"):
            old.pop(field)
        store.save(old)
    async with routine(client,vault,key) as (owner,pair,call,h,target):
        status=await owner("status")
        assert status["device"] and status["grant"] is None
        await call(g,"project.list",expected=403)
        assert (await pair(spec=spec))["trusted"]
        assert (await allow(owner))["grant"]["remaining"]==0
        await owner("forget")


@pytest.mark.asyncio
async def test_proposal_bounded_and_idempotent(client,project_tmp):
    team=await create_team(client,"bounded")
    p=await create_project(client,project_tmp,"bounded-proposal",team["id"])
    signer,vault=Ed25519PrivateKey.generate(),fixture_vault()
    spec=make_proposal([p["id"]],[],operations=["project.list"],taskLimit=0)
    async with routine(client,vault,signer) as (owner,pair,call,h,target):
        excessive=await h.post(ceo_routine.PAIR,content=b"x"*32769,headers={"x-qf-ceo":"0"*128})
        assert excessive.status_code==403
        first=await pair(spec=spec)
        assert (await pair(spec=spec))["pending"]==first["pending"]
        # Unprocessed request cannot be silently replaced or extended.
        await pair(spec={**spec,"minutes":1},expected=403)
        for _ in range(5):
            assert (await pair(spec=spec))["pending"]==first["pending"]
        assert (await pair(spec=spec,expected=429))["code"]=="pair_rate_limited"
        await deny(owner)
        assert (await owner("status"))["pending"] is None
        await owner("forget")
