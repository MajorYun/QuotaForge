"""Desktop-only public-key grants. No client secret, listener, or restored authority."""
import asyncio
import hashlib
import json
import re
import secrets
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .api.projects import add_plan_task
from .api.teams import create_team, update_role
from .db import SessionLocal, engine as database
from .dot import dispatch
from .dot_views import safe_name, tag
from .models import Account, ModelRecord, Plan, Project, Provider, Role, Task, Team
from .schemas import RoleUpdate, TaskCreate, TeamCreate
from .services.bridge_evidence import public_text
from .services.delegation import GrantError, Lease, fingerprint, identity

ROUTE = "/api/ceo/v2"
DOMAIN = b"QuotaForge.CEO.v2\nPOST\n/api/ceo/v2\n"
READ = {"tasks", "roles", "status", "schedule", "events", "usage", "evidence", "models"}
WRITE = {"card", "repair", "stop", "draft", "bind", "reassign", "adjust", "pause", "prompt", "execute", "team_create"}


def require(ok):
    if not ok:
        raise PermissionError


def canonical(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


async def scope(db, project_id, team_id):
    project, team = await db.get(Project, project_id), await db.get(Team, team_id)
    require(project and team and project.team_id == team_id and project.status == "active")
    return project.created_at, team.created_at, project.path


async def model_pair(db, aid, mid):
    account, model = await db.get(Account, aid), await db.get(ModelRecord, mid)
    require(account and model and account.provider_id == model.provider_id)
    provider = await db.get(Provider, account.provider_id)
    require(provider and provider.enabled and account.status == "active" and model.available)
    # Native mock providers are useful for isolated provisioning. All real
    # accounts must pass the same subscription-only identity policy as Dot.
    if provider.kind == "mock" and provider.is_mock and not account.credential_ref:
        stamp = (provider.created_at, account.created_at, model.model_key)
    else:
        stamp = identity(provider, account, model)
    return (stamp, model.discovered_at), account, model


async def business(db, engine, grant, op, args):
    pid, tid = grant["project"], grant["team"]
    require(await scope(db, pid, tid) == grant["scope"])
    require(all(type(x) is str and len(x) <= (6000 if op == "card" else 1024) for x in args))
    targets = {pid: (tid, *grant["scope"])}
    if op == "team_create":
        # Provision an unbound team only. The owner must attach it and re-pair.
        require(len(args) == 1 and public_text(args[0]) == args[0])
        created = await create_team(TeamCreate(name=args[0]), db)
        return {"team": created["id"], "bound": False}
    if op in ("models", "bind", "prompt"):
        models = []
        for (aid, mid), expected in grant["pairs"].items():
            stamp, account, model = await model_pair(db, aid, mid)
            require(stamp == expected)
            models.append(dict(account=aid, model=mid, key=tag(model.model_key)))
        if op == "models":
            require(not args)
            return models
        require(len(args) == (4 if op == "bind" else 3))
        rid, version = map(int, args[:2])
        role = await db.get(Role, rid)
        require(role and role.team_id == tid and role.version == version)
        # A team change must not redirect another project's work or pending tasks.
        require(not await db.scalar(select(Project.id).where(Project.team_id == tid, Project.id != pid)))
        require(not await db.scalar(select(Task.id).where(Task.team_id == tid,
                    Task.status.not_in(("done", "cancelled", "draft", "failed")))))
        if op == "bind":
            aid, mid = map(int, args[2:])
            require((aid, mid) in grant["pairs"])
            account = await db.get(Account, aid)
            change = RoleUpdate(provider_id=account.provider_id, account_id=aid, model_id=mid)
        else:
            require(args[2].strip() and (role.account_id, role.model_id) in grant["pairs"])
            change = RoleUpdate(system_prompt=args[2])
        change.note = "CEO v2 " + grant["client"][:12]
        await update_role(rid, change, db)
        return dict(role=rid, version=role.version)
    if op in ("draft", "card", "repair"):
        meta, goal, criteria = {}, "", []
        if op == "card":
            require(len(args) == 1)
            card = json.loads(args[0])
            require(set(card) == {"role", "title", "goal", "plan", "nonGoals", "tests", "files", "dependencies"})
            role, title, goal, files, criteria = (card[k] for k in ("role","title","goal","files","tests"))
            require(type(role) is int and type(files) is list and type(criteria) is list and 1 <= len(criteria) <= 10)
            require(all(isinstance(v,str) and v.strip() and len(v) <= 1600
                        for v in [goal, card["plan"], card["nonGoals"], *criteria]))
            deps = card["dependencies"]
            require(type(deps) is list and len(deps) <= 8)
            for dep in deps:
                require(type(dep) is int)
                parent = await db.get(Task, dep)
                require(parent and parent.project_id == pid and parent.team_id == tid and parent.merged_at)
            meta["card"] = card
            instruction = card["plan"] + "\nNon-goals: " + card["nonGoals"]
        elif op == "repair":
            require(len(args) == 2 and args[1].strip())
            old = await db.get(Task, int(args[0]))
            require(old and old.project_id == pid and old.team_id == tid and old.status == "failed")
            previous = await db.get(Plan, old.plan_id)
            require(previous and previous.planner == "ceo-v2" and previous.raw.get("grant") == grant["id"]
                    and not previous.raw.get("repair_of") and not previous.raw.get("replacement")
                    and old.id in grant["lease"].started and old.id not in engine._active)
            require(fingerprint(await db.get(Project,pid), old) == grant["lease"].drafts[old.id])
            role, title, files = old.role_id, old.title, old.deliverables
            goal, criteria = old.goal, old.acceptance_criteria
            instruction = old.description + "\nTargeted correction: " + args[1]
            meta["repair_of"] = old.id
        else:
            require(4 <= len(args) <= 11)
            role, title, instruction, *files = args
        require(1 <= len(files) <= 8)
        require(public_text(title) == title and len(title) <= 120 and instruction.strip())
        require(all(safe_name(f) and f.startswith(("docs/", "src/", "tests/")) for f in files))
        require(len({f.casefold() for f in files}) == len(files))
        plan = Plan(project_id=pid, team_id=tid, planner="ceo-v2", status="draft",
                    requirement=instruction, summary=title, raw={"grant": grant["id"], **meta})
        db.add(plan)
        await db.flush()
        payload = TaskCreate(title=title, description=instruction, goal=goal, acceptance_criteria=criteria, role_id=int(role),
                             allowed_paths=files, deliverables=files, max_retries=0)
        item = await add_plan_task(plan.id, payload, db)
        if op == "repair":
            previous.raw = {**previous.raw, "replacement": item["id"]}
        if grant.get("lease"):
            task = await db.get(Task, item["id"])
            grant["lease"].drafts[task.id] = fingerprint(await db.get(Project, pid), task)
        return dict(task=item["id"], plan=plan.id, status="draft")
    if op in ("reassign", "adjust", "pause", "stop", "execute"):
        require(args)
        task = await db.get(Task, int(args[0]))
        require(task and task.project_id == pid and task.team_id == tid and task.plan_id)
        plan = await db.get(Plan, task.plan_id)
        require(plan and plan.project_id == pid and plan.team_id == tid and plan.planner == "ceo-v2"
                and plan.raw.get("grant") == grant["id"])
        if op == "execute":
            require(len(args) == 3 and grant.get("lease") and engine.ceo_lease is grant["lease"])
            lease = grant["lease"]
            if not await db.scalar(select(Task.id).where(Task.id.in_(lease.started.keys()),
                    Task.status.not_in(("done","failed","cancelled")))):
                lease.roles.clear()
                await lease.bind(db, [tid], grant["accounts"])
            return await lease.start(db, engine, task, await db.get(Project, pid), [str(pid), *args])
        if op == "stop":
            require(len(args) == 1 and task.status in ("pending","draft","paused") and task.id not in engine._active)
            await engine._set_status(db, task, "cancelled", "CEO 已取消未运行任务")
            return {"task": task.id, "status": task.status}
        if op == "pause":
            require(len(args) == 1 and task.status in ("pending", "rework") and task.id not in engine._active)
            await engine._set_status(db, task, "paused", "CEO 已暂停排队任务")
            return {"task": task.id, "status": task.status}
        require(plan.status == task.status == "draft")
        if op == "reassign":
            require(len(args) == 2)
            role = await db.get(Role, int(args[1]))
            require(role and role.team_id == tid)
            lease = grant.get("lease")
            if lease:
                project = await db.get(Project, pid)
                require(lease.drafts.get(task.id) == fingerprint(project, task))
            task.role_id, task.role_hint = role.id, role.template_key
            if lease:
                lease.drafts[task.id] = fingerprint(project, task)
            return dict(task=task.id, role=role.id)
        require(len(args) == 3)  # priority only, never modify dependencies
    else:
        require(op in READ)
        require(len(args) in ({"roles": (0,), "tasks": (0, 1), "events": (1, 2)}.get(op, (1,))))
    return await dispatch(db, engine, targets, False, op, [str(pid), *args], grant["accounts"], (), details=True)


def install(app, port, log):
    active = None
    serial = asyncio.Lock()
    target = f"127.0.0.1:{port}"

    def live(g):
        return g is not None and active is g and time.monotonic() < g["deadline"] and time.time() < g["end"]

    def invalidate(g):
        nonlocal active
        if g is not active or not g:
            return
        active = None
        lease = g.get("lease")
        if lease:
            engine = app.state.engine
            engine.ceo_lease = None
            for tid in lease.started:
                if tid in engine._active:
                    asyncio.create_task(engine._interrupt_active(tid, "cancel"))

    @app.post("/api/desktop/ceo", include_in_schema=False)
    async def owner(request: Request):
        nonlocal active
        data = await request.json()
        if data.get("action") == "revoke":
            invalidate(active)  # close admission before draining outstanding work
            async with serial:
                log.warning("ceo revoked")
            return {"active": False}
        async with serial:
            if data.get("action") == "status":
                return (dict(active=True, **{k: active[k] for k in ("id", "client", "project", "team", "end", "ops")})
                        if live(active) else {"active": False})
            try:
                require(not live(active) and data["action"] == "pair")
                invalidate(active)
                execute = "execute" in data["ops"]
                fields = {"action", "project", "team", "public", "minutes", "ops", "pairs"}
                require(set(data) == (fields | {"taskLimit", "requestLimit"} if execute else fields))
                pid, tid, minutes = data["project"], data["team"], data["minutes"]
                require(all(type(n) is int and n > 0 for n in (pid, tid, minutes)) and minutes <= 31*1440)
                require(re.fullmatch("[0-9a-f]{64}", data["public"]))
                raw = bytes.fromhex(data["public"])
                key = Ed25519PublicKey.from_public_bytes(raw)
                ops = data["ops"]
                require(isinstance(ops, list) and ops and set(ops) <= READ | WRITE)
                require(isinstance(data["pairs"], list) and len(data["pairs"]) <= 24)
                pairs, accounts = {}, {}
                async with SessionLocal() as db:
                    binding = await scope(db, pid, tid)
                    for aid, mid in data["pairs"]:
                        require(type(aid) is int and type(mid) is int)
                        stamp, account, model = await model_pair(db, aid, mid)
                        pairs[aid, mid] = stamp
                        accounts[aid] = account.provider_id, account.created_at
                public = dict(id=secrets.token_hex(24), client=hashlib.sha256(raw).hexdigest(),
                              project=pid, team=tid, end=int(time.time()) + minutes*60, ops=ops)
                candidate = dict(public, deadline=time.monotonic()+minutes*60, key=key, seen=set(),
                              scope=binding, pairs=pairs, accounts=accounts)
                if execute:
                    lease = Lease(dict(data, mode="control"), lambda: live(candidate))
                    lease.ceo = True
                    lease.kinds = ("developer", "security_engineer", "reviewer")
                    lease.pairs = pairs
                    require(lease.calls >= 3 and "schedule" in ops and "draft" in ops)
                    async with SessionLocal() as db:
                        await lease.bind(db, [tid], accounts)
                    candidate["lease"] = lease
                    app.state.engine.ceo_lease = lease
                active = candidate
                asyncio.get_running_loop().call_later(minutes*60, invalidate, candidate)
                log.warning("ceo pair client=%s project=%s team=%s ops=%s", public["client"], pid, tid, ops)
                return dict(active=True, **public)
            except GrantError as exc:
                return JSONResponse({"error": str(exc)}, 400)
            except Exception:
                return JSONResponse({"error": "配对失败，请核对现有授权、公钥、项目和账号模型范围"}, 400)

    @app.post(ROUTE, include_in_schema=False)
    async def call(request: Request):
        op, status, client = "invalid", 403, "-"
        try:
            require(request.client.host == "127.0.0.1" and request.headers.get("host") == target
                    and not request.url.query and "origin" not in request.headers
                    and "transfer-encoding" not in request.headers
                    and 0 < int(request.headers.get("content-length", 0)) <= 8192)
            body = await request.body()
            g = active
            require(live(g))
            sig = request.headers["x-qf-ceo"]
            require(re.fullmatch("[0-9a-f]{128}", sig))
            g["key"].verify(bytes.fromhex(sig), DOMAIN + body)
            client = g["client"]
            d = json.loads(body)
            require(canonical(d) == body and set(d) == {"grant","target","project","team","nonce","time","op","args"})
            require(d["grant"] == g["id"] and d["target"] == target
                    and all(type(d[k]) is int and d[k] == g[k] for k in ("project","team"))
                    and type(d["time"]) is int and abs(time.time()-d["time"]) <= 15)
            require(re.fullmatch("[0-9a-f]{32}", d["nonce"]) and len(g["seen"]) < 4096
                    and d["nonce"] not in g["seen"])
            g["seen"].add(d["nonce"])
            require(d["op"] in g["ops"] and type(d["args"]) is list)
            op = d["op"]
            async with serial, app.state.engine._mutex, database.connect() as conn:
                require(live(g) and abs(time.time()-d["time"]) <= 15)
                # Route helpers commit internally. Keep those commits inside
                # savepoints so revocation can roll back the entire request.
                await conn.exec_driver_sql("BEGIN IMMEDIATE" if op in WRITE else "BEGIN")
                async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                    result = await business(db, app.state.engine, g, op, d["args"])
                    await db.commit()
                response = JSONResponse(result, headers={"Cache-Control": "no-store"})
                require(live(g))
                if op in WRITE:
                    await conn.commit()
            require(live(g))
            status = 200
            return response
        except Exception:
            return JSONResponse({"error": "denied"}, 403)
        finally:
            log.warning("ceo client=%s op=%s status=%s", client, op, status)
