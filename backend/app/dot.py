"""Opt-in Windows local CLI. No routes are added to normal desktop launches."""
import argparse
import hashlib
import hmac
import json
import logging
import re
import secrets
import socket
import time

from .config import get_settings

ROUTE = "/api/dot"
TEAM = ("roles", "accounts", "skills")
DETAIL = ("usage", "events", "evidence", "file", "diff")
CONTROL = ("adjust", "steer", "inbox", "schedule")
OPS = ("execute", *CONTROL, *TEAM, *DETAIL, "instruct", "replan", "projects", "teams", "tasks", "status", "draft", "review", "cancel", "revoke")
SERVICE = "QuotaForge.Dot.v1"


def signature(key, body):
    return hmac.new(key.encode(), body, hashlib.sha256).hexdigest()


def snapshot(grants):
    """Never grant an absent or subsequently recycled project/team ID."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from .models import Project, Team

    db_engine = create_engine(get_settings().sync_database_url())
    try:
        with Session(db_engine) as db:
            scope = {}
            for pid, tid in grants.items():
                project, team = db.get(Project, pid), db.get(Team, tid)
                if not project or not team or project.team_id != tid:
                    raise SystemExit("Unknown project/team binding")
                scope[pid] = (tid, project.created_at, team.created_at, project.path)
            return scope
    finally:
        db_engine.dispose()


def account_scope(ids):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from .models import Account
    engine = create_engine(get_settings().sync_database_url())
    try:
        with Session(engine) as db:
            return {a.id: (a.provider_id, a.created_at) for a in
                    db.query(Account).filter(Account.id.in_(ids))}
    finally:
        engine.dispose()


async def dispatch(db, engine, grants, write, op, args, accounts, shares, *, details=False):
    from .dot_views import task_view, team_view, safe_name
    from sqlalchemy import select
    from .api.projects import add_plan_task
    from .models import Plan, Project, Role, Task, Team
    from .schemas import TaskCreate
    from .secrets_store import redact

    if op in ("instruct", "replan", "draft", "review", "cancel") and not write:
        raise PermissionError
    rows = []
    listing = op in ("projects", "teams")
    targets = grants if listing else [int(args[0])]
    for pid in targets:
        if pid not in grants:
            raise PermissionError
        tid = grants[pid][0]
        project = await db.get(Project, pid)
        team = await db.get(Team, tid)
        if (not project or not team or
                (project.team_id, project.created_at, team.created_at, project.path) != grants[pid]):
            raise PermissionError
        obj = project if op == "projects" else team
        rows.append(dict(project=pid, team=tid, name=redact(obj.name)))
    if listing:
        return rows
    query = select(Task).where(Task.project_id == pid, Task.team_id == tid)
    if op in TEAM:
        return await team_view(db, op, pid, tid, accounts)
    if op == "tasks":
        cursor = int(args[1]) if len(args) > 1 else 0
        return [dict(task=t.id, status=t.status, plan=t.plan_id, role=t.role_id,
                     depends_on=[i for i in (t.depends_on or []) if type(i) is int])
                for t in await db.scalars(query.where(Task.id > cursor).order_by(Task.id).limit(100))]
    if op not in ("draft", "instruct"):
        task = await db.scalar(query.where(Task.id == int(args[1])))
        if not task:
            raise PermissionError
        if op == "execute":
            return await engine.dot_lease.start(db,engine,task,project,args)
        if op in CONTROL:
            from .services.dot_control import mailbox, schedule
            if op in ("steer", "inbox"):
                return await mailbox(db, task, op, args)
            return await schedule(db, engine, task, op, args)
        if op in DETAIL:
            return await task_view(db, task, project, op, args, accounts, shares, details=details)
        if op == "status":
            return dict(task=task.id, status=task.status, plan=task.plan_id,
                        started=bool(task.started_at), finished=bool(task.finished_at),
                        test_report=bool(task.test_report), audit_report=bool(task.audit_report),
                        changes=bool(task.diff_stat), merged=bool(task.merged_at))
        if op == "cancel":
            plan = await db.get(Plan, task.plan_id) if task.plan_id else None
            if not plan or plan.planner != "dot" or task.status == "failed":
                raise PermissionError  # never discard a merge conflict worktree
            await db.rollback()
            result = await engine.cancel_task(int(args[1]))
            return dict(task=result.id, status=result.status)
        if op == "review" and task.status in ("done", "awaiting_approval"):
            title, path, role_key = f"Dot review request for task #{task.id}", args[2], "reviewer"
        elif op == "replan":
            path, role_key = args[2], "architect"
            title = f"Replan task #{task.id}: {args[3]}"
        else:
            raise PermissionError
    else:
        path, title = args[-2:]
        role_key = "developer"
    if not title.strip() or len(title) > 200 or redact(title) != title or not title.isprintable():
        raise ValueError
    if not safe_name(path):
        raise PermissionError
    match = Role.id == int(args[1]) if op == "instruct" else Role.template_key == role_key
    role = await db.scalar(select(Role).where(Role.team_id == tid, match))
    if not role:
        raise PermissionError
    plan = Plan(project_id=pid, team_id=tid, requirement=title, summary=title, planner="dot", status="draft")
    db.add(plan)
    await db.flush()
    payload = TaskCreate(title=title, role_id=role.id, allowed_paths=[path], deliverables=[path], max_retries=0)
    item = await add_plan_task(plan.id, payload, db)
    return dict(task=item["id"], plan=item["plan_id"], status=item["status"])


def install(app, grants, write, ttl, key, vault, port, accounts=None, shares=(), control=False, desktop=False):
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from .db import SessionLocal

    deadline = 0 if desktop else time.monotonic() + ttl
    seen = set()
    starts, ends = 0, time.time()+ttl
    lease = None


    def current():
        return starts <= time.time() < ends and time.monotonic() < deadline

    def invalidate():
        nonlocal lease
        if lease:
            old = lease
            lease = None
            for tid in old.started:
                if tid in app.state.engine._active:
                    asyncio.create_task(app.state.engine._interrupt_active(tid,"cancel"))
            app.state.engine.dot_lease = None
    # Alembic configures global logging during startup. Keep audit independent.
    from contextlib import asynccontextmanager
    from logging.handlers import RotatingFileHandler
    import asyncio
    log = logging.Logger("qf.dot")
    serial = asyncio.Lock()
    lifespan = app.router.lifespan_context

    def clear():
        nonlocal deadline
        deadline = 0
        invalidate()
        if key and vault.get_password(SERVICE, str(port)) == key:
            vault.delete_password(SERVICE, str(port))

    if desktop:
        app.state.ceo_disable_legacy_dot = clear
        from . import ceo, ceo_routine
        ceo.install(app, port, log, vault)
        ceo_routine.install(app, port, log, vault)

        @app.post("/api/desktop/dot", include_in_schema=False)
        async def manage(request: Request):
            data = await request.json()
            async with serial:
                return await manage_locked(data)

        async def manage_locked(data):
            from .services.delegation import window, stamp, Lease, GrantError
            nonlocal starts, ends, lease
            nonlocal key, deadline, grants, accounts, control, write, timer
            try:
                action = data["action"]
                if action == "enable":
                    if getattr(app.state,"ceo_routine_blocks_legacy",lambda:False)():
                        raise GrantError("新版日常授权仍有效；请先撤销新版授权")
                    if deadline > time.monotonic():
                        return JSONResponse({"error":"already active"}, status_code=409)
                    pairs = {int(p): int(t) for p,t in data["bindings"]}
                    ids = list(map(int, data["accounts"]))
                    if type(data.get("execute",False)) is not bool:
                        raise ValueError
                    now = time.time()
                    start,end = window(data,now)
                    if not pairs or len(pairs)>100 or len(ids)>100:
                        raise ValueError
                    scope = snapshot(pairs)
                    allowed = account_scope(ids)
                    if set(ids) != set(allowed):
                        raise ValueError
                    candidate = None
                    if data.get("execute"):
                        candidate = Lease(data,lambda: lease is candidate and current())
                        async with SessionLocal() as db:
                            await candidate.bind(db, list(pairs.values()), allowed)
                    if getattr(app.state,"ceo_routine_blocks_legacy",lambda:False)():
                        raise GrantError("新版日常授权已生效；旧版未开启")
                    clear()
                    key = secrets.token_hex(32)
                    vault.set_password(SERVICE, str(port), key)
                    grants, accounts = scope, allowed
                    write = data["mode"] in ("write","control")
                    control = data["mode"] == "control"
                    seen.clear()
                    starts, ends = start,end
                    lease = app.state.engine.dot_lease = candidate
                    deadline = time.monotonic() + (ends-time.time())
                    if timer:
                        timer.cancel()
                    timer = asyncio.create_task(expire())
                    log.warning("desktop enabled projects=%s accounts=%s mode=%s start=%s end=%s execute=%s",
                                sorted(grants), sorted(accounts), data["mode"],stamp(starts),stamp(ends),bool(lease))
                elif action == "revoke":
                    clear()
                    log.warning("desktop revoked")
                elif action != "status":
                    raise ValueError
                active = deadline > time.monotonic() and time.time() < ends
                return {"active": active, "scheduled": active and time.time()<starts,
                        "start":stamp(starts), "end":stamp(ends), "execute":active and bool(lease),
                        "tasks":lease.tasks if lease else 0,"requests":lease.calls if lease else 0,
                        "seconds": max(0,int(deadline-time.monotonic())) if active else 0,
                        "projects": sorted(grants) if active else [], "accounts": sorted(accounts or {}) if active else [],
                        "mode": "control" if control else "write" if write else "read"}
            except GrantError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
            except (Exception, SystemExit):
                return JSONResponse({"error":"invalid scope or unavailable vault"}, status_code=400)

    timer = None
    async def expire():
        while time.monotonic()<deadline and time.time()<ends:
            await asyncio.sleep(min(1,max(0,deadline-time.monotonic())))
        if deadline:
            clear()
            log.warning("dot expired")

    @asynccontextmanager
    async def audited(application):
        nonlocal timer
        async with lifespan(application) as state:
            handler = RotatingFileHandler(get_settings().data_dir / "dot-audit.log",
                                          maxBytes=512000, backupCount=2, encoding="utf8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            log.addHandler(handler)
            timer = asyncio.create_task(expire())
            try:
                if not desktop:
                    log.warning("dot enabled projects=%s write=%s control=%s ttl=%s", sorted(grants), write, control, ttl)
                yield state
            finally:
                if desktop:
                    clear()
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
                log.removeHandler(handler)
                handler.close()

    app.router.lifespan_context = audited

    @app.post(ROUTE, include_in_schema=False)
    async def dot(request: Request):
        async with serial:
            return await signed(request)

    async def signed(request: Request):
        nonlocal deadline
        op, code, target = "invalid", 403, "-"
        try:
            if (request.client.host != "127.0.0.1" or "origin" in request.headers
                    or request.headers.get("host") != f"127.0.0.1:{port}"
                    or request.url.query or "transfer-encoding" in request.headers
                    or not 0 < int(request.headers.get("content-length", 0)) <= 2048
                    or time.monotonic() >= deadline or len(seen) >= 4096):
                raise PermissionError
            body = await request.body()
            session_key = key
            if not current() or not hmac.compare_digest(signature(key, body), request.headers.get("x-qf-dot", "")):
                raise PermissionError
            data = json.loads(body)
            nonce = data["nonce"]
            if nonce in seen or abs(time.time() - int(data["time"])) > 15:
                raise PermissionError
            seen.add(nonce)
            if data["op"] not in OPS:
                raise PermissionError
            op, args = data["op"], data["args"]
            if args and re.fullmatch("[0-9]{1,12}", args[0]):
                target = args[0]
            if op == "revoke":
                clear()
                result = {"revoked": True}
            else:
                async with SessionLocal() as db:
                    engine = app.state.engine
                    if op == "execute":
                        if not lease or not write or len(args)!=4:
                            raise PermissionError
                    if op in CONTROL or op == "execute":
                        from sqlalchemy import text
                        if op in ("steer", "adjust") and not (write and control):
                            raise PermissionError
                        async with engine._mutex:
                            await db.execute(text("BEGIN IMMEDIATE"))
                            if session_key != key or not current():
                                raise PermissionError
                            result = await dispatch(db, engine, grants, write, op, args, accounts or {}, shares)
                    else:
                        result = await dispatch(db, engine, grants, write, op, args, accounts or {}, shares)
                    if lease and op in ("draft","instruct"):
                        from .models import Project,Task
                        from .services.delegation import fingerprint
                        t = await db.get(Task, result["task"])
                        lease.drafts[t.id] = fingerprint(await db.get(Project,t.project_id),t)
            if op != "revoke" and (session_key != key or not current()):
                raise PermissionError
            code = 200
            return JSONResponse(result)
        except Exception as exc:
            log.warning("dot rejection type=%s", type(exc).__name__)
            return JSONResponse({"error": "denied or invalid request"}, status_code=403)
        finally:
            log.warning("dot action=%s project=%s status=%s", op, target, code)


def main():
    from keyring.backends.Windows import WinVaultKeyring
    vault = WinVaultKeyring()
    port = get_settings().port
    parser = argparse.ArgumentParser()
    parser.add_argument("op", choices=("serve", *OPS))
    parser.add_argument("args", nargs="*")
    parser.add_argument("--account", type=int, action="append", default=[])
    parser.add_argument("--share", action="append", default=[])
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--minutes", type=int, default=15, choices=range(1, 61), metavar="1..60")
    ns = parser.parse_args()
    if ns.op == "serve":
        import uvicorn
        from .main import app
        if not ns.args or not all(re.fullmatch("[1-9][0-9]*:[1-9][0-9]*", a) for a in ns.args):
            parser.error("serve PROJECT:TEAM [PROJECT:TEAM ...] [--write]")
        grants = dict(tuple(map(int, a.split(":"))) for a in ns.args)
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            key = secrets.token_hex(32)
            install(app, snapshot(grants), ns.write, ns.minutes * 60, key, vault, port,
                    account_scope(ns.account), set(ns.share), ns.control)
            vault.set_password(SERVICE, str(port), key)
            try:
                server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                                       proxy_headers=False, access_log=False))
                server.run(sockets=[sock])
            finally:
                if vault.get_password(SERVICE, str(port)) == key:
                    vault.delete_password(SERVICE, str(port))
        return
    import httpx
    key = vault.get_password(SERVICE, str(port))
    if not key:
        raise SystemExit("Dot offline or revoked")
    body = json.dumps(dict(op=ns.op, args=ns.args, time=int(time.time()), nonce=secrets.token_hex(16))).encode()
    try:
        response = httpx.post(f"http://127.0.0.1:{port}{ROUTE}", content=body,
                              headers={"X-QF-Dot": signature(key, body)}, trust_env=False, timeout=10)
        if response.status_code != 200:
            raise SystemExit("Dot denied: check session, grant, arguments and task state")
        print(json.dumps(response.json(), ensure_ascii=True))
    except (httpx.HTTPError, ValueError):
        raise SystemExit("Dot unavailable; check task state before retrying") from None


if __name__ == "__main__":
    main()
