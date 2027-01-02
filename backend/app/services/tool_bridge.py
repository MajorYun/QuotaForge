"""Run-bound stdio MCP bridge. Recheck authorization before each invocation."""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ConnectorRecord, Role, SecurityAuditEvent, Task, TaskRun
from ..secrets_store import SecretStore, redact
from . import mcp_service, policy, security_audit
from .connectors import CONNECTORS
from .mcp_client import PROTOCOL_VERSION, StdioSession
from .runtime import grants

READ_TOOLS = {
    "github.repo.get": ("repo", ""),
    "github.issues.list": ("repo", "/issues"),
    "github.pulls.list": ("repo", "/pulls"),
    "design.file.read": ("key", ""),
    "docs.search": ("q", ""), "docs.page.fetch": ("id", ""),
    "search.web": ("q", ""), "search.fetch": ("url", ""),
    "research.papers.search": ("q", ""), "research.dataset.get": ("id", ""),
}


def connector_tools(conn, role):
    connected = set(conn.scalars(select(ConnectorRecord.kind).where(ConnectorRecord.status == "connected")))
    return {tool["name"]: (kind, tool) for kind in connected if kind in CONNECTORS
            for tool in CONNECTORS[kind]["tools"] if tool["name"] in READ_TOOLS
            and "connector:" + tool["name"] in (role.allowed_tools or [])
            and not policy.permission_gaps(grants(role), [tool["permission"]])}


def configure(conn, role, run_id, configs):
    tools = connector_tools(conn, role)
    if tools:
        configs.append({"name": f"qf_connectors_{run_id}", "filtered_tools": list(tools)})
    task_id = conn.scalar(select(TaskRun.task_id).where(TaskRun.id == run_id)) if run_id else None
    if run_id and not task_id:
        configs.clear()
        return
    settings = get_settings()
    for cfg in configs:
        if task_id:
            cfg["filtered_tools"] = [tool for tool in cfg["filtered_tools"]
                                     if approved(conn, task_id, cfg["name"], tool)]
        args = [str(run_id), cfg["name"], *cfg["filtered_tools"]]
        prefix = ["--qf-tools"] if getattr(sys, "frozen", False) else ["-I", str(Path(__file__).resolve().parents[1] / "bridge_main.py")]
        cfg.update(command=sys.executable, args=prefix + args, cwd=str(Path(__file__).resolve().parents[2]),
                   env={"QF_DATA_DIR": str(settings.data_dir.resolve()), "QF_SECRET_BACKEND": settings.secret_backend,
                        "PYTHONUTF8": "1"})
        # Test-only fixture selection must survive the bridge's deliberately
        # stripped environment. artifact_ready still verifies the exact in-tree
        # fixture before every launch; production never sets this flag.
        if settings.allow_mock and not cfg["name"].startswith("qf_connectors_"):
            cfg["env"]["QF_ALLOW_MOCK"] = "1"

    configs[:] = [cfg for cfg in configs if cfg["filtered_tools"]]


def approved(conn, task_id, server, name):
    target = f"connector:{name}" if server.startswith("qf_connectors_") else f"mcp:{server}:{name}"
    return security_audit.find_valid_approval_sync(conn, "tool.run", target, f"task:{task_id}") is not None


async def read_connector(row, name, arguments):
    field, suffix = READ_TOOLS[name]
    value = arguments[field]
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise ValueError
    token = SecretStore().get_secret(row.credential_ref) if row.credential_ref else None
    headers = {"Authorization": "Bearer " + token} if token else {}
    params = {}
    if row.kind == "github":
        if not re.fullmatch(r"[\w-]+/[\w-][\w.-]*", value, re.ASCII):
            raise ValueError
        url = "https://api.github.com/repos/" + value + suffix
    elif row.kind == "design":
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", value) or not token:
            raise ValueError
        headers = {"X-Figma-Token": token}
        url = "https://api.figma.com/v1/files/" + value
    else:
        url = row.config["base_url"]
        params = {"tool": name, field: value}
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        async with client.stream("GET", url, params=params, headers=headers) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 512_000:
                    raise ValueError
    return {"content": [{"type": "text", "text": redact(data.decode("utf-8"))}]}


async def dispatch(engine, run_id, server, initial, method, params):
    name = params.get("name")
    if method not in ("tools/list", "tools/call"):
        raise PermissionError
    with Session(engine, expire_on_commit=False) as db:
        run = db.get(TaskRun, run_id)
        if not run or run.phase != "execute" or run.status != "running":
            raise PermissionError
        task = db.get(Task, run.task_id)
        role = db.get(Role, run.role_id)
        if (not task or task.status != "running" or not role or role.team_id != task.team_id
                or task.role_id != role.id or "files.write" not in grants(role)):
            raise PermissionError
        conn = db.connection()
        initial = [tool for tool in initial if approved(conn, task.id, server, tool)]
        if server == f"qf_connectors_{run_id}":
            tools = connector_tools(conn, role)
            if method == "tools/list":
                return {"tools": [{"name": key, "description": spec["description"],
                                   "inputSchema": {"type": "object", "required": [READ_TOOLS[key][0]],
                                                   "properties": {READ_TOOLS[key][0]: {"type": "string"}}}}
                                  for key, (_, spec) in tools.items() if key in initial]}
            if name not in tools or name not in initial:
                raise PermissionError
            connector = db.scalar(select(ConnectorRecord).where(ConnectorRecord.kind == tools[name][0]))
            db.expunge(connector)
            db.close()
            return await read_connector(connector, name, params.get("arguments", {}))
        row, names = next(((r, ns) for r, ns in mcp_service.usable_servers_for_role(conn, role)
                           if r.name == server), (None, []))
        if row is None:
            raise PermissionError
        allowed = set(names).intersection(initial)
        if method == "tools/list":
            return {"tools": [{"name": t["name"], "description": t.get("description", ""),
                               "inputSchema": t.get("input_schema") or {"type": "object"}}
                              for t in row.tools if t["name"] in allowed]}
        if name not in allowed:
            raise PermissionError
        launcher = mcp_service._resolve_launcher(row)
        if not launcher:
            raise ValueError
        argv = [launcher, *row.command[1:], *row.args]
        session = StdioSession(argv, env=mcp_service._resolve_env(row.config.get("env", {})), cwd=row.cwd)
    try:
        await session.start()
        await session.send("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                          "clientInfo": {"name": "quotaforge", "version": "0.5"}})
        await session.send("notifications/initialized", {}, notification=True)
        return await session.send("tools/call", {"name": name, "arguments": params.get("arguments", {})})
    finally:
        await session.close()


async def serve(args):
    run, server, *initial = args
    engine = create_engine(get_settings().sync_database_url())
    for raw in sys.stdin.buffer:
        msg = json.loads(raw)
        if "id" not in msg:
            continue
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            if msg.get("method") == "initialize":
                result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                          "serverInfo": {"name": "quotaforge", "version": "0.5"}}
            elif msg.get("method") == "ping":
                result = {}
            else:
                result = await dispatch(engine, int(run), server, initial, msg["method"], msg.get("params") or {})
            reply["result"] = result
        except Exception:
            reply["error"] = {"code": -32000, "message": "工具未授权或调用失败"}
        if msg.get("method") == "tools/call":
            name = (msg.get("params") or {}).get("name")
            failed = "error" in reply or not isinstance(reply["result"], dict) or reply["result"].get("isError")
            with Session(engine) as db:
                db.add(SecurityAuditEvent(actor="engine", action="tool.run", scope=f"run:{run}",
                                          subject=f"{server}:{name if name in initial else 'unauthorized'}"[:160],
                                          severity="warn" if failed else "info", outcome="failed" if failed else "ok"))
                db.commit()
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1:]))
