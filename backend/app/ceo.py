"""Desktop-only public-key grants. Optional vault-pinned restart state, never client secrets."""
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
from .dot_views import tag
from .models import Account, ModelRecord, Plan, Project, Provider, Role, Task, Team
from .schemas import RoleUpdate, TaskCreate, TeamCreate
from .services import ceo_scope
from .services.bridge_evidence import public_text
from .services.title_policy import TitleRejected, validate_title
from .services.delegation import GrantError, Lease, binding_identity, fingerprint, identity, model_pin, read_identity

ROUTE = "/api/ceo/v2"
PAIR_DOMAIN = b"QuotaForge.CEO.pair.v2\n"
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
    require(project and team and team.archived_at is None and project.team_id == team_id and project.status == "active")
    return project.created_at, team.created_at, project.path


async def model_pair(db, aid, mid, *, list_only=False):
    account, model = await db.get(Account, aid), await db.get(ModelRecord, mid)
    require(account and model and account.provider_id == model.provider_id)
    provider = await db.get(Provider, account.provider_id)
    require(provider)
    if not list_only:
        require(provider.enabled and account.status == "active" and model.available)
    # Native mock providers are useful for isolated provisioning. All real
    # accounts must pass the same subscription-only identity policy as Dot.
    if provider.kind == "mock" and provider.is_mock and not account.credential_ref:
        from .config import get_settings
        require(get_settings().allow_mock)
        stamp = (provider.created_at, account.created_at, model.model_key)
    else:
        stamp = binding_identity(provider, account, model, permit_unavailable=list_only)
    return (stamp, model_pin(model)), account, model, provider


async def business(db, engine, grant, op, args):
    pid, tid = grant["project"], grant["team"]
    require(await scope(db, pid, tid) == grant["scope"])
    require(all(type(x) is str and len(x) <= (6000 if op == "card" else 1024) for x in args))
    targets = {pid: (tid, *grant["scope"])}
    if op == "team_create":
        # Provision an unbound team only. The owner must attach it and re-pair.
        require(len(args) == 1)
        name = validate_title(args[0], field="name")
        created = await create_team(TeamCreate(name=name), db)
        return {"team": created["id"], "bound": False}
    if op == "models":
        models = []
        valid_pins = 0
        for (aid, mid), expected in grant["pairs"].items():
            try:
                stamp, account, model, provider = await model_pair(db, aid, mid, list_only=True)
                require(stamp == expected)
            except (GrantError, PermissionError):
                # A stale pin revokes that choice, not access to other pinned models.
                models.append(dict(account=aid, model=mid, key="", selectable=False,
                                   execution=False, requiresReauthorization=True))
                continue
            valid_pins += 1
            selectable = bool(provider.enabled and account.status == "active" and model.available)
            models.append(dict(account=aid, model=mid, key=tag(model.model_key), selectable=selectable,
                               execution=not account.credential_ref and provider.kind in ("codex", "workbuddy"),
                               requiresReauthorization=False))
        require(not args and (valid_pins or not grant["pairs"]))
        return models
    if op in ("bind", "prompt"):
        # A change to an unrelated unavailable model must not block binding a
        # different model. Enforce the pinned identity of the selected model.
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
            stamp, account, model, provider = await model_pair(db, aid, mid)
            require(stamp == grant["pairs"][aid, mid])
            if grant.get("lease") and not provider.is_mock:
                identity(provider, account, model)
            change = RoleUpdate(provider_id=account.provider_id, account_id=aid, model_id=mid)
        else:
            require(args[2].strip() and (role.account_id, role.model_id) in grant["pairs"])
            stamp, account, model, provider = await model_pair(db, role.account_id, role.model_id)
            require(stamp == grant["pairs"][role.account_id, role.model_id])
            if grant.get("lease") and not provider.is_mock:
                identity(provider, account, model)
            change = RoleUpdate(system_prompt=args[2])
        change.note = "CEO v2 " + grant["client"][:12]
        await update_role(rid, change, db)
        return dict(role=rid, version=role.version)
    if op in ("draft", "card", "repair"):
        meta, goal, criteria = {}, "", []
        rules = {"edit": [], "verify": []}
        if op == "card":
            require(len(args) == 1)
            card = json.loads(args[0])
            for k in rules:
                rules[k] = card.pop(k, [])
            require(type(rules["edit"]) is list and len(rules["edit"]) <= 8
                    and all(f in grant["spec"]["edits"] for f in rules["edit"])
                    and rules["verify"] in ([], grant["spec"]["profiles"]))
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
            rules = grant["lease"].rules[old.id]
            meta["repair_of"] = old.id
        else:
            require(4 <= len(args) <= 11)
            role, title, instruction, *files = args
        require(1 <= len(files) <= 8)
        if op != "repair":
            title = validate_title(title, field="title")
        require(len(title) <= 120 and instruction.strip())
        require(all(ceo_scope.allowed(f) for f in files))
        require(set(rules["edit"]) <= set(files))
        require(not rules["edit"] or grant.get("lease"))
        require(not rules["verify"] or grant.get("lease"))
        if grant.get("lease"):
            require(rules["verify"] == grant["spec"]["profiles"])
            for f in files:
                ceo_scope.inspect(grant["scope"][2], f, f in rules["edit"])
        meta["rules"] = rules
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
            grant["lease"].rules[task.id] = rules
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
            require(len(args) == 1)
            active_runner = engine._active.get(task.id)
            if active_runner is not None and not active_runner.done():
                require(task.status in ("running", "auditing"))
                # The signed handler holds the engine mutex. Defer interruption
                # until the nonce and transaction commit; runner cleanup needs SQLite.
                return {"task": task.id, "status": "stop_requested", "confirmed": False}
            require(task.status in ("pending", "draft", "paused"))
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


def install(app, port, log, vault):
    from .ceo_store import Store
    active = challenge = None
    serial = asyncio.Lock()
    target = f"127.0.0.1:{port}"
    store = Store(vault, target)
    loaded = False
    generation = 0

    def live(g):
        return (g is not None and active is g and time.monotonic() < g["deadline"]
                and (not g["end"] or time.time() < g["end"]))

    def invalidate():
        nonlocal active, generation, challenge
        generation += 1
        challenge = None
        g, active = active, None
        if g and g.get("lease"):
            engine = app.state.engine
            engine.ceo_lease = None
            for tid in g["lease"].started:
                if tid in engine._active:
                    asyncio.create_task(engine._interrupt_active(tid, "cancel"))

    def persist(g):
        if not g["spec"]["persistent"]:
            return
        require(live(g))
        lease = g.get("lease")
        state = dict(spec=g["spec"], id=g["id"], end=g["end"], seen=g["seen"],
                     snapshot=g["snapshot"], last=int(time.time()),
                     limits=[lease.tasks, lease.calls] if lease else [])
        try:
            store.save(state)
            g["saved"] = canonical(state)
        except Exception:
            invalidate()
            store.clear()
            raise

    async def prepare(spec):
        """Owner-only scope validation, without consuming a challenge or granting authority."""
        fields = {"project","team","minutes","ops","pairs","edits","profiles","persistent"}
        ops = spec.get("ops")
        if type(ops) is not list or not ops or any(type(op) is not str or op not in READ | WRITE for op in ops):
            raise GrantError("请选择有效的权限范围")
        execute = "execute" in ops
        if set(spec) != fields | ({"taskLimit","requestLimit"} if execute else set()):
            raise GrantError("授权范围参数不完整，请重新选择权限")
        pid,tid,minutes = spec["project"],spec["team"],spec["minutes"]
        if not all(type(n) is int and n > 0 for n in (pid,tid)):
            raise GrantError("请选择已绑定团队的项目")
        if type(minutes) is not int or not 0 <= minutes <= 31*1440 or type(spec["persistent"]) is not bool or (not minutes and not spec["persistent"]):
            raise GrantError("请选择有效的授权时长")
        if type(spec["pairs"]) is not list or len(spec["pairs"]) > 24 or any(type(pair) is not list or len(pair)!=2 or any(type(n) is not int or n<=0 for n in pair) for pair in spec["pairs"]):
            raise GrantError("最多选择 24 个有效的账号与模型组合")
        if not execute and (spec["edits"] or spec["profiles"]):
            raise GrantError("只有执行开发权限可以指定已有文件或项目测试")
        pairs,accounts,compatibility = {},{},[]
        async with SessionLocal() as db:
            try:
                binding = await scope(db,pid,tid)
            except PermissionError:
                raise GrantError("项目已停用或团队已变更，请重新选择") from None
            project = await db.get(Project,pid)
            try:
                files = await ceo_scope.baseline(project,spec["edits"],spec["profiles"])
            except (PermissionError, TypeError, ValueError, OSError, ceo_scope.git_ops.GitError):
                raise GrantError("项目基线或文件校验失败；请确认已有文件与项目测试已审查并提交") from None
            for aid,mid in spec["pairs"]:
                try:
                    stamp,account,model,provider = await model_pair(db,aid,mid)
                except PermissionError:
                    raise GrantError("账号或模型已不可用，请刷新后重新选择") from None
                reason = None
                try:
                    identity(provider,account,model)
                except GrantError as exc:
                    reason = str(exc)
                label = f"{public_text(account.label) or '所选账号'} · {public_text(model.display_name) or '所选模型'}"
                compatibility.append(dict(label=label,execution_error=reason))
                if execute and reason:
                    raise GrantError(f"{label}：{reason}。可改选只读查看，原配置不会被修改")
                pairs[aid,mid] = stamp
                accounts[aid] = account.provider_id,account.created_at
            snapshot = hashlib.sha256(repr((binding,project.base_branch,pairs,files)).encode()).hexdigest()
            lease = None
            if execute:
                try:
                    lease = Lease(dict(spec,mode="control"),lambda:False)
                except ValueError:
                    raise GrantError("执行开发需要有效的任务和调用次数上限") from None
                lease.ceo = True
                lease.kinds = ("developer","security_engineer","reviewer")
                lease.pairs, lease.scope, lease.rules = pairs,files,{}
                if lease.calls < 3 or not {"schedule","draft"}.issubset(ops):
                    raise GrantError("执行开发需要任务编排权限及至少三次调用额度")
                await lease.bind(db,[tid],accounts)
        return binding,pairs,accounts,snapshot,lease,compatibility

    async def activate(spec,saved=None,prepared=None):
        nonlocal active
        epoch = generation
        pid,tid,minutes,ops = spec["project"],spec["team"],spec["minutes"],spec["ops"]
        until = saved["end"] if saved else int(time.time()) + minutes*60 if minutes else 0
        require(not until or until > time.time())
        raw = bytes.fromhex(spec["public"])
        binding,pairs,accounts,snapshot,lease,_ = prepared if prepared is not None else await prepare({k:v for k,v in spec.items() if k!="public"})
        if saved:
            require(saved["snapshot"] == snapshot and saved["last"] <= time.time()+5)
        candidate = dict(id=saved["id"] if saved else secrets.token_hex(24),
                         client=hashlib.sha256(raw).hexdigest(),project=pid,team=tid,
                         end=until,ops=ops,spec=spec,snapshot=snapshot,
                         deadline=time.monotonic()+until-time.time() if until else float("inf"),
                         key=Ed25519PublicKey.from_public_bytes(raw),seen=saved["seen"] if saved else {},
                         scope=binding,pairs=pairs,accounts=accounts)
        if lease:
            lease.valid = lambda:live(candidate)
            if saved:
                lease.tasks,lease.calls = saved["limits"]
            candidate["lease"] = lease
        require(epoch == generation and (not until or until > time.time()))
        active = candidate
        persist(candidate)
        if "lease" in candidate:
            app.state.engine.ceo_lease = candidate["lease"]
        if until:
            def expire():
                if active is candidate:
                    invalidate()
                    if spec["persistent"]:
                        store.clear()
            asyncio.get_running_loop().call_later(max(0, until-time.time()), expire)
        log.warning("ceo %s client=%s project=%s team=%s ops=%s", "restore" if saved else "pair",
                    candidate["client"], pid, tid, ops)

    async def restore():
        nonlocal loaded
        if not loaded:
            loaded = True
            try:
                state = store.load()
                if state and (not state["end"] or state["end"] > time.time()):
                    await activate(state["spec"], state)
                elif state:
                    store.clear()
            except Exception:
                invalidate()
                store.clear()
                raise
        elif live(active) and active["spec"]["persistent"]:
            try:
                state = store.load()
                require(canonical(state) == active["saved"] and state["last"] <= time.time()+5)
            except Exception:
                invalidate()
                store.clear()
                raise

    def status():
        if not live(active):
            return {"active": False}
        return dict(active=True, target=target, persistent=active["spec"]["persistent"], pairs=active["spec"]["pairs"],
                    **{k: active[k] for k in ("id", "client", "project", "team", "end", "ops")})

    def disable_legacy():
        nonlocal loaded
        invalidate()
        loaded = True
        store.clear()

    app.state.ceo_disable_legacy = disable_legacy

    @app.post("/api/desktop/ceo", include_in_schema=False)
    async def owner(request: Request):
        nonlocal challenge, loaded
        try:
            data = await request.json()
            action = data.pop("action")
            if action == "revoke":
                invalidate()
                loaded = True
                store.clear()
                async with serial:
                    log.warning("ceo revoked")
                return {"active":False}
            async with serial:
                await restore()
                if action == "status":
                    return status()
                if live(active):
                    raise GrantError("已有授权，请先撤销旧授权")
                if action == "challenge":
                    challenge = (secrets.token_hex(24),time.monotonic()+180)
                    return dict(challenge=challenge[0],target=target)
                if action == "preflight":
                    *_, compatibility = await prepare(data)
                    return {"ready":True,"models":compatibility}
                if action!="pair" or not challenge or challenge[1]<=time.monotonic():
                    raise GrantError("配对码已过期或已用完，请生成新的配对码")
                if getattr(app.state, "ceo_routine_blocks_legacy", lambda: False)():
                    raise GrantError("新版授权仍有效，请先在新版授权中撤销")
                public,fingerprint,proof = data.pop("public",""),data.pop("fingerprint",""),data.pop("proof","")
                prepared = await prepare(data)
                issued,challenge = challenge,None
                if not issued or issued[1]<=time.monotonic():
                    raise GrantError("配对码已过期或已撤销，请生成新的配对码")
                try:
                    require(re.fullmatch("[0-9a-f]{64}",public) and re.fullmatch("[0-9a-f]{128}",proof))
                    raw = bytes.fromhex(public)
                    require(fingerprint==hashlib.sha256(raw).hexdigest())
                    Ed25519PublicKey.from_public_bytes(raw).verify(bytes.fromhex(proof),PAIR_DOMAIN+(target+"\n"+issued[0]).encode())
                except Exception:
                    raise GrantError("客户端证明不匹配；请核对指纹后重新生成配对码") from None
                if getattr(app.state, "ceo_routine_blocks_legacy", lambda: False)():
                    raise GrantError("新版授权已经生效，请先撤销新版授权")
                invalidate()
                if store.path.exists():
                    store.clear()
                await activate({**data,"public":public},prepared=prepared)
                return status()
        except GrantError as exc:
            return JSONResponse({"error": str(exc)}, 400)
        except Exception:
            return JSONResponse({"error": "配对或存储验证失败，请检查凭据库、授权范围和基线，重新生成挑战"}, 400)

    @app.post(ROUTE, include_in_schema=False)
    async def call(request: Request):
        op, status, client = "invalid", 403, "-"
        try:
            require(request.client.host == "127.0.0.1" and request.headers.get("host") == target
                    and not request.url.query and "origin" not in request.headers
                    and "transfer-encoding" not in request.headers
                    and 0 < int(request.headers.get("content-length", 0)) <= 8192)
            body = await request.body()
            async with serial:
                await restore()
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
                    and type(d["time"]) is int and -10 <= time.time()-d["time"] <= 120)
            require(re.fullmatch("[0-9a-f]{32}", d["nonce"])
                    and d["nonce"] not in g["seen"])

            require(d["op"] in g["ops"] and type(d["args"]) is list)
            op = d["op"]
            async with serial, app.state.engine._mutex, database.connect() as conn:
                require(live(g) and -10 <= time.time()-d["time"] <= 120)
                require(d["nonce"] not in g["seen"])
                g["seen"] = {k:v for k,v in g["seen"].items() if v >= time.time()-130}
                require(len(g["seen"]) < 4096)
                g["seen"][d["nonce"]] = d["time"]
                persist(g)
                # Route helpers commit internally. Keep those commits inside
                # savepoints so revocation can roll back the entire request.
                await conn.exec_driver_sql("BEGIN IMMEDIATE" if op in WRITE else "BEGIN")
                async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                    result = await business(db, app.state.engine, g, op, d["args"])
                    await db.commit()
                response = JSONResponse(result, headers={"Cache-Control": "no-store"})
                require(live(g))
                if op in WRITE:
                    persist(g)
                    await conn.commit()
                    if op == "stop" and result.get("status") == "stop_requested":
                        runner = app.state.engine._active.get(result["task"])
                        if runner is not None and not runner.done():
                            app.state.engine._mark_control(result["task"], "cancel")
                            runner.cancel()
            require(live(g))
            status = 200
            return response
        except TitleRejected as exc:
            payload = exc.to_dict(request.headers.get("x-request-id"))
            status = exc.status_code
            return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse({"error": "denied", "code": "denied"}, 403)
        finally:
            log.warning("ceo client=%s op=%s status=%s", client, op, status)
