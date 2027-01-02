"""One trusted local device, separate owner-scoped routine grants.

Neither establishing identity nor requesting a grant establishes authority.
Only the desktop-session owner endpoint can grant/revoke. The signed transport
is an explicit operation catalogue, not a proxy to arbitrary desktop routes.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import re
import secrets
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from .ceo import canonical
from . import ceo_routine_proposal as proposal
from .ceo_store import Store
from .db import SessionLocal, engine as database
from .services.delegation import GrantError
from .services.title_policy import TitleRejected

PAIR = "/api/ceo/v3/pair"
ROUTE = "/api/ceo/v3"
OWNER = "/api/desktop/ceo-v3"
PAIR_DOMAIN = b"QuotaForge.CEO.v3\nPOST\n/api/ceo/v3/pair\n"
DOMAIN = b"QuotaForge.CEO.v3\nPOST\n/api/ceo/v3\n"
TTL = 180


def require(ok):
    if not ok:
        raise PermissionError


def fail(code, message, status=403):
    return JSONResponse({"code": code, "error": message}, status_code=status,
                        headers={"Cache-Control": "no-store"})


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def fingerprint(public):
    return hashlib.sha256(bytes.fromhex(public)).hexdigest()


def verify_message(public, signature, domain, body):
    require(re.fullmatch("[0-9a-f]{64}", public) and re.fullmatch("[0-9a-f]{128}", signature))
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(signature), domain + body)


async def bounded_body(request,limit):
    declared=int(request.headers.get("content-length",0))
    require(0<declared<=limit and "transfer-encoding" not in request.headers)
    body=bytearray()
    async for chunk in request.stream():
        require(len(body)+len(chunk)<=declared<=limit)
        body.extend(chunk)
    require(len(body)==declared)
    return bytes(body)


async def signed_body(request, target, fields, optional=()):
    require(request.client and request.client.host == "127.0.0.1"
            and request.headers.get("host") == target
            and not request.url.query and "origin" not in request.headers
            and "transfer-encoding" not in request.headers
            and 0 < int(request.headers.get("content-length", 0)) <= 32768)
    body=await bounded_body(request,32768)
    data = json.loads(body)
    require(type(data) is dict and fields <= set(data) <= fields | set(optional) and canonical(data) == body)
    require(data["target"] == target and type(data["time"]) is int
            and -10 <= time.time() - data["time"] <= 120
            and type(data["nonce"]) is str and re.fullmatch("[0-9a-f]{32}", data["nonce"]))
    return data, body, request.headers["x-qf-ceo"]


def remember(seen, d, limit):
    recent = {k: v for k, v in seen.items() if v >= time.time() - 130}
    require(d["nonce"] not in recent and len(recent) < limit
            and -10 <= time.time() - d["time"] <= 120)
    recent[d["nonce"]] = d["time"]
    return recent


def ids(values):
    require(type(values) is list and len(values) <= 1000
            and all(type(x) is int and x > 0 for x in values)
            and len(values) == len(set(values)))
    return values


def install(app, port, log, vault):
    """Install only under the packaged desktop's authenticated loopback session."""
    from . import ceo_routine_ops as ops

    target = f"127.0.0.1:{port}"
    device_store = Store(vault, target, filename="ceo-device-v3.json", service="QuotaForge.CEO.Device.v3")
    grant_store = Store(vault, target, filename="ceo-grant-v3.json", service="QuotaForge.CEO.Grant.v3")
    legacy_store = Store(vault, target)
    serial = asyncio.Lock()
    active = pending = None
    loaded = False
    pair_seen = {}
    request_times=[]
    generation = 0

    def live(g):
        return (g is not None and active is g and time.monotonic() < g["_deadline"]
                and (not g["end"] or time.time() < g["end"]))

    def public_state(g):
        return {k: v for k, v in g.items() if not k.startswith("_")}

    def invalidate():
        nonlocal active, pending, generation
        generation += 1
        pending = None
        old, active = active, None
        if old:
            engine = app.state.engine
            for tid, lease in list(getattr(engine, "ceo_routine_leases", {}).items()):
                # Scope leases belong to the invalidated grant. Queued work
                # fails closed on its next delegation check; active work stops.
                if getattr(lease, "grant_id", None) == old["id"]:
                    if tid in engine._active:
                        asyncio.create_task(engine._interrupt_active(tid, "cancel"))
                    engine.ceo_routine_leases.pop(tid, None)

    def clear_grant():
        invalidate()
        grant_store.clear()

    def persist(g):
        require(live(g))
        g["last"] = int(time.time())
        try:
            state = public_state(g)
            grant_store.save(state)
            g["_saved"] = canonical(state)
        except Exception:
            clear_grant()
            raise

    def device():
        current = device_store.load()
        if current:
            require({"public", "fingerprint"} <= set(current) <= {"public","fingerprint","seen","last"}
                    and current["fingerprint"] == fingerprint(current["public"])
                    and current.get("last", 0) <= time.time() + 5)
            return current
        # A previously verified v2 persistent public identity is eligible for
        # migration, but its *grant* is not. No private key is read/transferred.
        legacy = legacy_store.load()
        if legacy:
            public = legacy["spec"]["public"]
            require(re.fullmatch("[0-9a-f]{64}", public))
            return {"public": public, "fingerprint": fingerprint(public)}
        return None

    def activate(state):
        nonlocal active
        remaining = state["end"] - time.time() if state["end"] else float("inf")
        require(remaining > 0)
        g = dict(state, _deadline=time.monotonic() + remaining, _saved=canonical(state))
        g["_valid"] = lambda: live(g)
        active = g
        if state["end"]:
            def expire():
                if active is g:
                    try:
                        clear_grant()
                    except Exception:
                        log.error("ceo v3 expiry persistence failure")
            asyncio.get_running_loop().call_later(max(0, remaining), expire)
        return g

    def restore():
        nonlocal loaded
        try:
            if not loaded:
                loaded = True
                state = grant_store.load()
                # RC.6 grants had owner-selected, implicit operations. Keep
                # trusted identity, but never synthesize the new explicit scope.
                if state and state.get("proposal_version") != 2:
                    grant_store.clear()
                    state = None
                if state and (not state["end"] or state["end"] > time.time()):
                    trusted = device()
                    require(trusted and trusted["fingerprint"] == state["client"]
                            and trusted["public"] == state["public"] and state["last"] <= time.time() + 5)
                    activate(state)
                elif state:
                    grant_store.clear()
            elif active:
                if not live(active):
                    clear_grant()
                else:
                    state = grant_store.load()
                    trusted = device()
                    require(state and canonical(state) == active["_saved"]
                            and trusted and trusted["public"] == active["public"]
                            and state["last"] <= time.time() + 5)
        except Exception:
            clear_grant()
            raise

    def pending_now():
        nonlocal pending
        if pending and pending["expires"] <= time.time():
            pending = None
        return pending

    def approved_initializations(g):
        if not g.get("initializations"):
            return []
        from . import ceo_project_init
        return ceo_project_init.proposal_view(g["initializations"])

    def approved_maintenance(g):
        if not g.get("maintenance"):
            return []
        from . import ceo_project_init
        return ceo_project_init.maintenance_view(g["maintenance"])

    def client_grant(g):
        if not live(g):
            return None
        return dict(id=g["id"],end=g["end"],remaining=g["remaining"],ops=g["ops"],
                    initializations=approved_initializations(g),maintenance=approved_maintenance(g))

    async def owner_status(db):
        trusted = device()
        pending_request = pending_now()
        empty={"projects":[],"accounts":[]}
        grant=None
        inv=empty
        if live(active):
            raw=await ops.inventory(db,include_tests=False)
            # Only eligible currently-approved identities are considered here;
            # missing or changed entries are displayed as unavailable.
            projects=[{k:v for k,v in p.items() if k!="test_digest"} | {"name":p["name"] or f"项目 #{p['id']}"}
                      for p in raw["projects"] if str(p["id"]) in active["projects"]]
            accounts=[a | {"provider":a.get("provider",a.get("kind","")),"label":a["label"] or f"账号 #{a['id']}"}
                      for a in raw["accounts"] if str(a["id"]) in active["accounts"]]
            for p in projects:
                try:
                    pins=await ops.scopes(db,[p["id"]],[])
                    p["available"]=active["projects"][str(p["id"])]==pins["projects"].get(str(p["id"]))
                except Exception:
                    p["available"]=False
            for a in accounts:
                try:
                    pins=await ops.scopes(db,[],[a["id"]])
                    a["available"]=active["accounts"][str(a["id"])]==pins["accounts"].get(str(a["id"]))
                except Exception:
                    a["available"]=False
            projects.extend({"id":int(i),"name":f"项目 #{i}","path":"当前不可用","available":False}
                            for i in active["projects"] if int(i) not in {p["id"] for p in projects})
            accounts.extend({"id":int(i),"label":f"账号 #{i}","provider":"当前不可用","execution":False,"available":False}
                            for i in active["accounts"] if int(i) not in {a["id"] for a in accounts})
            grant=dict(id=active["id"],end=active["end"],remaining=active["remaining"],
                       projects=projects,accounts=accounts,tests=[int(k) for k in active["tests"]],
                       operations=proposal.operation_views(active["ops"]),
                       budget=proposal.budget_views(active["budget"],projects),
                       initializations=approved_initializations(active),maintenance=approved_maintenance(active))
        return {"target":target,"device":{"fingerprint":trusted["fingerprint"]} if trusted else None,
                "pending":({"id":pending_request["id"],"fingerprint":pending_request["fingerprint"],
                            "trusted":bool(trusted and pending_request["public"]==trusted["public"]),
                            "expires":pending_request["expires"],"preview":pending_request["preview"],
                            "proposal":pending_request["view"],"stale":bool(pending_request.get("stale"))}
                           if pending_request else None),
                "grant":grant,"inventory":inv}

    # A new v2 grant can't bypass an active v3 policy. If the v3 record is
    # expired or damaged, its owner may explicitly revoke it in the new UI.
    app.state.ceo_routine_blocks_legacy = lambda: bool(active or grant_store.path.exists())

    @app.post(PAIR, include_in_schema=False)
    async def pair(request: Request):
        nonlocal pending, pair_seen, request_times
        trusted_request=False
        try:
            d,body,signature=await signed_body(request,target,{"target","time","nonce","public","action"},{"proposal"})
            require(d["action"] in ("request","status"))
            verify_message(d["public"],signature,PAIR_DOMAIN,body)
            async with serial:
                restore()
                trusted=device()
                p=pending_now()
                require(not trusted or trusted["public"]==d["public"])
                require(not p or p["public"]==d["public"])
                trusted_request=bool(trusted)
                pair_seen=remember({**(trusted or {}).get("seen",{}),**pair_seen},d,1024)
                # A signed status response can disclose the current approved
                # scope. Persist every trusted pairing nonce before returning,
                # so a restart within the signature lifetime cannot replay it.
                if trusted and device_store.path.exists():
                    device_store.save({"public":trusted["public"],"fingerprint":trusted["fingerprint"],
                                       "seen":pair_seen,"last":int(time.time())})
                if d["action"]=="request":
                    # Bound proposal preparation (which may inspect Git roots)
                    # independent of identity: unknown local keys cannot flood it.
                    now=time.monotonic()
                    request_times=[v for v in request_times if now-v<30]
                    if len(request_times)>=8:
                        return fail("pair_rate_limited","授权申请过于频繁，请稍后再试",429)
                    request_times.append(now)
                    if "proposal" not in d:
                        return fail("proposal_required","签名端须提交完整的授权申请，不再由主人逐项勾选",400)
                    if p and not p.get("stale"):
                        require(p["spec"]==d["proposal"])
                        # A repeat request is idempotent, not an invitation to
                        # re-evaluate or extend the existing signed proposal.
                    else:
                        epoch=generation
                        async with SessionLocal() as db:
                            prepared,view=await proposal.prepare(db,d["proposal"])
                        require(epoch==generation and -10<=time.time()-d["time"]<=120)
                        pending=p={"id":secrets.token_hex(24),"public":d["public"],
                                   "fingerprint":fingerprint(d["public"]),"expires":int(time.time())+TTL,
                                   "spec":copy.deepcopy(d["proposal"]),"view":view,
                                   "preview":digest([d["proposal"],prepared,view]),"stale":False}
                else:
                    require("proposal" not in d)
                return JSONResponse({"fingerprint":fingerprint(d["public"]),"pending":p["id"] if p else None,
                                     "expires":p["expires"] if p else None,"trusted":bool(trusted),
                                     "grant":client_grant(active) if live(active) and active["public"]==d["public"] else None},
                                    headers={"Cache-Control":"no-store"})
        except GrantError as exc:
            if trusted_request:
                return fail("proposal_invalid",str(exc),409)
            return fail("pair_denied","配对申请或范围校验失败")
        except Exception:
            return fail("pair_denied","配对请求校验失败、已过期或已有其他受信设备")

    @app.post(OWNER, include_in_schema=False)
    async def owner(request: Request):
        nonlocal pending, loaded, pair_seen
        try:
            d=json.loads(await bounded_body(request,8192))
            action=d["action"]
            if action in ("revoke", "forget"):
                require(set(d) == {"action"})
                # Invalidate immediately before waiting for in-flight signed calls.
                invalidate()
                loaded = True
                grant_store.clear()
                if action == "forget":
                    app.state.ceo_disable_legacy()
                    app.state.ceo_disable_legacy_dot()
                    device_store.clear()
                async with serial, SessionLocal() as db:
                    log.warning("ceo v3 owner %s", action)
                    return await owner_status(db)
            async with serial:
                restore()
                if action == "status":
                    require(set(d) == {"action"})
                    async with SessionLocal() as db:
                        return await owner_status(db)
                # Approval is one exact decision. No owner-side scope
                # values can be substituted into a signed proposal.
                require(action in ("allow","deny") and set(d)=={"action","pending","fingerprint","preview"})
                p=pending_now()
                require(p and p["id"]==d["pending"] and p["fingerprint"]==d["fingerprint"]
                        and p["preview"]==d["preview"])
                if action=="deny":
                    pending=None
                    log.warning("ceo v3 owner denied pending client=%s",p["fingerprint"])
                    async with SessionLocal() as db:
                        return await owner_status(db)
                trusted=device()
                require(not trusted or trusted["public"]==p["public"])
                require(not p.get("stale"))
                epoch=generation
                engine=app.state.engine
                activated=None
                try:
                    async with engine._mutex,database.connect() as conn:
                        await conn.exec_driver_sql("BEGIN IMMEDIATE")
                        async with AsyncSession(bind=conn,expire_on_commit=False,join_transaction_mode="create_savepoint") as db:
                            try:
                                prepared,view=await proposal.prepare(db,p["spec"])
                                if digest([p["spec"],prepared,view])!=p["preview"]:
                                    raise GrantError("申请范围已变化，请让奶龙重新发起")
                            except Exception:
                                p["stale"]=True
                                raise
                            require(epoch==generation and p is pending_now())
                            # Budget entries are explicit persistent project
                            # restrictions, only new finite caps or reductions.
                            await proposal.apply_budgets(db,prepared["budget"])
                            await db.commit()
                        require(epoch==generation and p is pending_now())
                        app.state.ceo_disable_legacy()
                        app.state.ceo_disable_legacy_dot()
                        clear_grant()
                        device_store.save({"public":p["public"],"fingerprint":p["fingerprint"],
                                           "seen":pair_seen,"last":int(time.time())})
                        minutes,count=view["minutes"],view["taskLimit"]
                        state=dict(id=secrets.token_hex(24),client=p["fingerprint"],public=p["public"],
                                   end=int(time.time())+minutes*60 if minutes else 0,remaining=count,
                                   seen={},last=int(time.time()),**prepared)
                        activated=activate(state)
                        persist(activated)
                        require(live(activated))
                        await conn.commit()
                except Exception:
                    if activated and live(activated):
                        clear_grant()
                    raise
                log.warning("ceo v3 granted client=%s projects=%d accounts=%d runs=%d",
                            p["fingerprint"],len(prepared["projects"]),len(prepared["accounts"]),count)
                async with SessionLocal() as db:
                    return await owner_status(db)
        except GrantError as exc:
            return fail("scope_changed", str(exc), 409)
        except Exception:
            return fail("owner_denied", "授权校验失败，请刷新并核对设备、项目和账户范围", 400)

    @app.post(ROUTE, include_in_schema=False)
    async def call(request: Request):
        op, client, status = "invalid", "-", 403
        working=None
        committed=False
        try:
            d, body, signature = await signed_body(request, target, {"target","grant","time","nonce","op","args"})
            async with serial:
                restore()
                g = active
                require(live(g) and d["grant"] == g["id"])
                verify_message(g["public"], signature, DOMAIN, body)
                require(type(d["op"]) is str and d["op"] in ops.OPS and type(d["args"]) is dict)
                client, op = g["client"], d["op"]
                g["seen"] = remember(g["seen"], d, 4096)
                persist(g)  # Consume nonce before any business action.
                if op not in g["ops"]:
                    raise GrantError("本次签名授权未批准该操作")
                engine = app.state.engine
                # Business changes (new local teams/remaining calls) stay in a
                # separate copy until the operation completes. Exceptions
                # consume the nonce only, never add in-memory scope.
                working = copy.deepcopy(public_state(g))
                working["_valid"]=g["_valid"]
                working["_rollback"]=[]
                working["_post_commit"]=[]
                if op=="project.initialize":
                    # Explicit network/clone proposal is a one-attempt grant.
                    # Persist consumption before opening any side effects.
                    args=d["args"]
                    require(set(args)=={"proposal"} and type(args["proposal"]) is str
                            and args["proposal"] in g["initializations"])
                    g["initializations"].pop(args["proposal"])
                    persist(g)
                async with engine._mutex, database.connect() as conn:
                    require(live(g))
                    await conn.exec_driver_sql("BEGIN IMMEDIATE" if op in ops.WRITE else "BEGIN")
                    # Savepoint-aware API helpers remain within the signed
                    # transaction. A revoked/expired request cannot begin commit.
                    async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                        result = await ops.business(db, engine, working, op, d["args"])
                        await db.commit()
                    response = JSONResponse(result, headers={"Cache-Control":"no-store"})
                    require(len(response.body) <= 524288 and live(g))
                    if op in ops.WRITE:
                        g.update(public_state(working))
                        persist(g)
                        try:
                            await conn.commit()
                            committed=True
                        except Exception:
                            # The persisted scope cannot outlive a failed DB commit.
                            clear_grant()
                            raise
                        if op == "task.stop" and result.get("status") == "stop_requested":
                            runner = engine._active.get(result["task"])
                            if runner is not None and not runner.done():
                                engine._mark_control(result["task"], "cancel")
                                runner.cancel()
                        for callback in working["_post_commit"]:
                            try:
                                value=callback()
                                if inspect.isawaitable(value):
                                    await value
                            except Exception:
                                status=409
                                return JSONResponse({"code":"committed_start_unconfirmed","committed":True,
                                    "error":"记录已提交，启动确认失败；请读取任务状态，勿重复启动"},status_code=409,
                                    headers={"Cache-Control":"no-store"})
                require(live(g))
                status = 200
                return response
        except TitleRejected as exc:
            status = exc.status_code
            return JSONResponse(exc.to_dict(request.headers.get("x-request-id")), status_code=status,
                                headers={"Cache-Control":"no-store"})
        except GrantError as exc:
            # GrantError messages must be fixed, owner-facing diagnostics.
            status = 409
            return fail("operation_rejected", str(exc), status)
        except Exception:
            return fail("operation_denied", "操作超出授权范围、对象已变更或状态无效")
        finally:
            if working and not committed:
                for callback in reversed(working["_rollback"]):
                    try:
                        value=callback()
                        if inspect.isawaitable(value):
                            await value
                    except Exception:
                        log.error("ceo routine rollback callback failed; inspect isolated recovery")
            log.warning("ceo v3 client=%s op=%s status=%s", client, op, status)
