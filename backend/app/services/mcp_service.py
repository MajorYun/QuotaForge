"""MCP (Model Context Protocol) server registry and real stdio JSON-RPC client.

Design constraints (honest capability reporting, no fake connections):

* A server row only stores the command (argv array — never a shell string), an
  optional ``allowed_tools`` filter and metadata. Values that look like secrets
  (``*_TOKEN``, ``*_KEY`` ...) are written to the encrypted ``SecretStore`` and
  only an opaque reference is kept in ``config.env``; nothing is echoed back.
* ``check`` really spawns the server (``python -m app.services.mcp_client <name>``
  when the target is a Python module, otherwise the command itself), performs
  the MCP ``initialize`` / ``notifications/initialized`` handshake and
  ``tools/list``, and records the observed tools. A server that cannot start
  or handshake is reported as ``error`` with a redacted message — never as
  connected.
* Servers are never auto-started at application startup; checks are explicit
  (button / API) and no polling happens in the background.
* Execution injection for platforms is limited to the official Codex CLI
  configuration (``mcp_servers`` entries passed as ``-c`` overrides or
  ``config.toml`` fragments), only for servers whose check succeeded and whose
  name is referenced by the role's ``allowed_tools``. Other adapters get an
  honest text description in the task card and nothing is fabricated.
"""
from __future__ import annotations

import binascii
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from ..models import MCPServer, McpVersion, Role, SecurityAuditEvent, TrustedSource
from ..secrets_store import SecretStore, SecretStoreError, redact, register_secret_value
from ..utils import iso, new_id, utcnow
from . import policy, security_audit

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
TOOL_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SECRET_KEY_RE = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.IGNORECASE)
TRANSPORT_STDIO = "stdio"
TRANSPORT_UNSUPPORTED = ("http", "sse", "streamable_http", "websocket")

MAX_TOOLS = 200
MAX_NAME = 40
MAX_COMMAND_LEN = 40
MAX_TOOL_LINES = 12


class McpError(RuntimeError):
    def __init__(self, message: str, code: str = "mcp_error", http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


# ---------------------------------------------------------------------------
# row helpers
# ---------------------------------------------------------------------------
def is_secret_env_key(key: str) -> bool:
    return bool(SECRET_KEY_RE.search(key or ""))


def generate_name(label: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (label or "server").lower()).strip("-")[:30] or "server"
    candidate = base
    for _ in range(20):
        if NAME_RE.match(candidate) and len(candidate) >= 2:
            return candidate
        candidate = f"{base}-{re.sub(r'[^a-z0-9]', '', new_id())[:4]}"
    return f"mcp-{new_id()[:6]}"


async def list_servers(db: AsyncSession) -> list[MCPServer]:
    rows = (await db.execute(select(MCPServer).order_by(MCPServer.id))).scalars().all()
    return list(rows)


async def get_server(db: AsyncSession, server_id: int) -> MCPServer | None:
    return await db.get(MCPServer, server_id)


def public_server(row: MCPServer) -> dict[str, Any]:
    """Serialize a server without ever revealing secrets or secret references."""
    cfg = dict(row.config or {})
    env_keys = list(cfg.get("env") or {})
    return {
        "id": row.id,
        "name": row.name,
        "label": row.label,
        "description": row.description or "",
        "transport": row.transport,
        "command": list(row.command or []),
        "args": list(row.args or []),
        "cwd": row.cwd or "",
        "env_keys": sorted(env_keys),
        "has_env": bool(env_keys),
        "enabled": bool(row.enabled),
        "status": row.status,
        "status_detail": redact(row.status_detail or ""),
        "protocol_version": row.protocol_version or "",
        "server_info": dict(row.server_info or {}),
        "tools": list(row.tools or []),
        "allowed_tools": list(row.allowed_tools or []),
        "source_id": row.source_id,
        "last_checked_at": iso(row.last_checked_at),
        "last_error": redact(row.last_error or ""),
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def tool_entry(name: str, description: str = "", schema: Any = None) -> dict[str, Any]:
    desc = (description or "").strip()
    if len(desc) > 400:
        desc = desc[:400] + "…"
    entry: dict[str, Any] = {"name": name, "description": desc}
    if schema is not None:
        entry["input_schema"] = schema
    return entry


def sanitize_tool_list(raw: Any) -> list[dict[str, Any]]:
    """Normalize tools reported by a server; malformed entries are dropped, never invented."""
    out: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:MAX_TOOLS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or not TOOL_KEY_RE.match(name):
            continue
        desc = item.get("description")
        schema = item.get("inputSchema") or item.get("input_schema")
        if schema is not None and not isinstance(schema, (dict, list)):
            schema = None
        out.append(tool_entry(name, str(desc) if desc is not None else "", schema))
    return out


def is_usable(row: MCPServer) -> bool:
    """A server only counts as usable after a successful real check (no optimistic state)."""
    return bool(row.enabled and row.status == "connected")


# ---------------------------------------------------------------------------
# source binding / policy enforcement
# ---------------------------------------------------------------------------
async def _resolve_source(db: AsyncSession, source_id: int | None) -> TrustedSource | None:
    if source_id is None:
        return None
    row = await db.get(TrustedSource, int(source_id))
    if row is None:
        raise McpError(f"绑定的来源不存在：#{source_id}", "source_not_found", 400)
    return row


async def _enforce_source_enable(db: AsyncSession, source: TrustedSource | None) -> None:
    """Backend-enforced gate: unverified sources need approval; disabled/risk are hard-blocked."""
    if source is None:
        raise McpError("必须先绑定来源", "source_required", 403)
    decision = policy.source_enable_decision(source)
    if decision["allowed"]:
        return
    if decision["requires_approval"]:
        approval = await security_audit.find_valid_approval(db, "source.enable", source.name, "global")
        if approval is not None:
            db.add(SecurityAuditEvent(
                kind="permission", severity="warn", actor="system", subject=source.name,
                action="source.enable",
                detail=(f"使用操作审批 #{approval.id} 启用未审核来源（状态：{source.review_state}）；"
                        f"审批备注：{approval.note or '无'}"),
                scope="global", outcome="ok",
            ))
            return
    raise McpError(decision["reason"], decision["code"], 400)


def _source_sync(conn: Any, source_id: int | None) -> TrustedSource | None:
    if not source_id or conn is None or not hasattr(conn, "execute"):
        return None
    try:
        raw = conn.execute(select(TrustedSource).where(TrustedSource.id == source_id)).first()
    except Exception:
        return None
    if raw is None:
        return None
    if isinstance(raw, TrustedSource):
        return raw
    values = raw[0] if len(raw) == 1 else raw
    try:
        cols = [c.name for c in TrustedSource.__table__.columns]
        return TrustedSource(**{k: v for k, v in zip(cols, values) if k in cols})
    except Exception:
        return None


def _source_allowed_sync(conn: Any, row: MCPServer) -> bool:
    """Fail-closed source gate for engine-owned sync connections (dangling binding = unusable)."""
    if not row.source_id:
        return False
    src = _source_sync(conn, row.source_id)
    if src is None:
        return False
    decision = policy.source_enable_decision(src)
    if decision["allowed"]:
        return True
    if decision["requires_approval"]:
        return security_audit.find_valid_approval_sync(conn, "source.enable", src.name, "global") is not None
    return False


def _server_usable_sync(conn: Any, row: MCPServer) -> bool:
    return is_usable(row) and _source_allowed_sync(conn, row)


def tools_for(row: MCPServer, allowed: list[str] | None = None) -> list[str]:
    """Tool names the given filter may expose; filter entries are matched by exact name or prefix*."""
    if allowed is None:
        return [t["name"] for t in (row.tools or []) if isinstance(t, dict) and t.get("name")]
    out: list[str] = []
    for tool in row.tools or []:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "")
        if any(entry == name or (entry.endswith("*") and name.startswith(entry[:-1])) for entry in allowed):
            out.append(name)
    return out


def context_for(conn: Any, role: Role | None) -> dict[str, Any]:
    """MCP tools a role may use, for prompt cards. Only usable servers are listed."""
    if role is None:
        return {}
    allowed_tools = list(role.allowed_tools or [])
    refs = [t for t in allowed_tools if isinstance(t, str) and t.startswith("mcp:")]
    if not refs:
        return {}
    lines: list[str] = []
    for ref in refs:
        rest = ref[4:]
        if ":" in rest:
            server_name, tool_filter = rest.split(":", 1)
        else:
            server_name, tool_filter = rest, ""
        server_name = server_name.strip()
        if not server_name:
            continue
        row = _lookup_server(conn, server_name)
        if row is None:
            lines.append(f"mcp:{rest}（未注册）")
            continue
        if not is_usable(row):
            lines.append(f"{server_name}（状态：{row.status}，暂不可用）")
            continue
        if not _source_allowed_sync(conn, row):
            lines.append(f"{server_name}（来源未审核或已停用，暂不可用）")
            continue
        allowed = None if tool_filter in ("", "*") else [tool_filter]
        names = tools_for(row, allowed)
        if names:
            shown = ", ".join(names[:MAX_TOOL_LINES]) + (" …" if len(names) > MAX_TOOL_LINES else "")
            lines.append(f"{server_name}（{len(names)} 个工具：{shown}）")
        else:
            lines.append(f"{server_name}（无匹配工具）")
    return {"mcp_servers": lines} if lines else {}


def _lookup_server(conn: Any, name: str) -> MCPServer | None:
    """Read one server row (Session or Connection, select only) built from the RAW columns.

    ``Connection.execute(select(MCPServer))`` returns raw column tuples (no ORM identity
    mapping), so the row is rebuilt with ``MCPServer(**...)``; any error means "not usable".
    """
    if conn is None or not hasattr(conn, "execute"):
        return None
    try:
        raw = conn.execute(select(MCPServer).where(MCPServer.name == name)).first()
    except Exception:
        return None
    if raw is None:
        return None
    row = raw[0] if not isinstance(raw, MCPServer) and len(raw) == 1 else None
    if isinstance(raw, MCPServer):
        return raw
    try:
        cols = [c.name for c in MCPServer.__table__.columns]
        data = dict(zip(cols, raw))
        return MCPServer(**{k: v for k, v in data.items() if k in cols})
    except Exception:
        return None


# ---------------------------------------------------------------------------
# create / update / delete
# ---------------------------------------------------------------------------
def _clean_command(command: list[str]) -> list[str]:
    out = [str(c).strip() for c in (command or []) if str(c).strip()]
    if not out:
        raise McpError("请填写启动命令（argv 数组，第一个元素为可执行文件）", "invalid_command", 422)
    if len(out) > MAX_COMMAND_LEN:
        raise McpError("启动命令参数过多", "invalid_command", 422)
    for part in out:
        if len(part) > 600 or "\x00" in part or "\n" in part or "\r" in part:
            raise McpError("启动命令包含非法字符或过长", "invalid_command", 422)
    return out


def _clean_env(env: dict[str, str] | None, previous: dict[str, str] | None = None) -> dict[str, str]:
    """Store secret-looking env values in SecretStore; the config only keeps a reference."""
    if not env:
        return dict(previous or {})
    secrets = SecretStore()
    out: dict[str, str] = {}
    for key, value in env.items():
        k = str(key).strip()
        v = "" if value is None else str(value)
        if not ENV_KEY_RE.match(k):
            raise McpError(f"环境变量名不合法：{k}", "invalid_env", 422)
        if len(v) > 8000 or "\x00" in v or "\n" in v or "\r" in v:
            raise McpError(f"环境变量 {k} 的值包含非法字符或过长", "invalid_env", 422)
        if v == "":
            continue
        if is_secret_env_key(k):
            register_secret_value(v)
            try:
                out[k] = secrets.set_secret(v)
            except SecretStoreError as exc:
                raise McpError(f"无法安全保存凭据 {k}：{exc}", "vault_error", 500) from exc
        else:
            out[k] = v
    return out


def _resolve_env(cfg: dict[str, str] | None) -> dict[str, str]:
    """Expand stored values: ``scheme:ref`` goes through SecretStore, others pass through."""
    secrets = SecretStore()
    out: dict[str, str] = {}
    for key, raw in (cfg or {}).items():
        ref = str(raw)
        if ":" in ref and ref.split(":", 1)[0] in ("vault", "keyring", "auto"):
            value = secrets.get_secret(ref)
            if value:
                register_secret_value(value)
                out[key] = value
        else:
            out[key] = ref
    return out


def _validate_allowed_tools(allowed: list[str] | None, known: list[str] | None = None) -> list[str]:
    out: list[str] = []
    for raw in allowed or []:
        name = str(raw).strip()
        if not name:
            continue
        if not (TOOL_KEY_RE.match(name.rstrip("*")) and (name.endswith("*") or TOOL_KEY_RE.match(name))):
            raise McpError(f"工具名不合法：{name}", "invalid_tools", 422)
        out.append(name)
    return sorted(dict.fromkeys(out))


def _atomic_write(path: Path, content: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{new_id()}.tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    if mode is not None:
        try:
            tmp.chmod(mode)
        except OSError:
            pass
    tmp.replace(path)


async def create_server(db: AsyncSession, payload: dict[str, Any]) -> MCPServer:
    name = (payload.get("name") or "").strip().lower()
    label = (payload.get("label") or "").strip()
    if not name:
        name = generate_name(label or "server")
    if not NAME_RE.match(name):
        raise McpError("服务器名只能使用小写字母、数字、连字符（2-40 位）", "invalid_name", 422)
    if not label:
        raise McpError("请填写显示名称", "invalid_label", 422)
    command = _clean_command(payload.get("command") or [])
    transport = (payload.get("transport") or TRANSPORT_STDIO).strip().lower()
    if transport != TRANSPORT_STDIO:
        raise McpError(f"当前仅支持 stdio 传输；不支持：{transport}", "unsupported_transport", 422)
    existing = (await db.execute(select(MCPServer).where(MCPServer.name == name))).scalar_one_or_none()
    if existing is not None:
        raise McpError(f"服务器名已存在：{name}", "duplicate_name", 409)
    enabled = bool(payload.get("enabled", True))
    source = await _resolve_source(db, payload.get("source_id"))
    if enabled:
        await _enforce_source_enable(db, source)
    env = _clean_env(payload.get("env"), None)
    row = MCPServer(
        name=name, label=label[:120], description=(payload.get("description") or "")[:2000],
        transport=transport, command=command, args=[str(a) for a in (payload.get("args") or [])][:MAX_COMMAND_LEN],
        cwd=(payload.get("cwd") or "").strip(), config={"env": env},
        allowed_tools=_validate_allowed_tools(payload.get("allowed_tools")),
        enabled=enabled, status="unknown", status_detail="尚未连接检查",
        source_id=source.id if source is not None else None,
    )
    db.add(row)
    await db.flush()
    await record_version(db, row, "创建服务器")
    await db.commit()
    await db.refresh(row)
    return row


async def update_server(db: AsyncSession, row: MCPServer, payload: dict[str, Any]) -> MCPServer:
    for field in ("label", "description"):
        if field in payload and payload[field] is not None:
            setattr(row, field, str(payload[field]).strip()[:2000 if field == "description" else 120])
    if payload.get("command") is not None:
        row.command = _clean_command(payload["command"])
    if payload.get("args") is not None:
        row.args = [str(a) for a in payload["args"]][:MAX_COMMAND_LEN]
    if payload.get("cwd") is not None:
        row.cwd = str(payload["cwd"]).strip()
    if payload.get("allowed_tools") is not None:
        row.allowed_tools = _validate_allowed_tools(payload["allowed_tools"])
    # Source binding + enable gate: enabling a server tied to an unverified/blocked source is
    # rejected by the backend unless a valid operation approval exists.
    source_touched = "source_id" in payload
    new_source_id = row.source_id
    if source_touched:
        raw_source_id = payload.get("source_id")
        if raw_source_id is None:
            new_source_id = None
        else:
            src = await _resolve_source(db, raw_source_id)
            new_source_id = src.id if src is not None else None
    target_enabled = bool(payload["enabled"]) if payload.get("enabled") is not None else bool(row.enabled)
    if target_enabled:
        source = await _resolve_source(db, new_source_id)
        await _enforce_source_enable(db, source)
    if source_touched:
        row.source_id = new_source_id
    if payload.get("enabled") is not None:
        row.enabled = bool(payload["enabled"])
    if payload.get("env") is not None or payload.get("clear_env"):
        cfg = dict(row.config or {})
        prev = cfg.get("env") or {}
        cfg["env"] = {} if payload.get("clear_env") else _clean_env(payload.get("env"), prev)
        row.config = cfg
    # Changing how the server is launched invalidates the previous handshake result; the
    # user must run ``check`` again instead of trusting a stale ``connected`` status.
    if source_touched or any(payload.get(key) is not None for key in ("allowed_tools", "command", "args", "cwd", "env", "clear_env")):
        row.status = "unknown"
        row.status_detail = "配置已变更，需要重新连接检查"
        row.tools = []
        row.last_error = ""
    await db.flush()
    await record_version(db, row, str(payload.get("note") or "更新配置")[:240])
    await db.commit()
    await db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# configuration version snapshots (diff / audit), never contain secret values
# ---------------------------------------------------------------------------
def config_snapshot(row: MCPServer) -> dict[str, Any]:
    return {
        "label": row.label,
        "description": row.description or "",
        "transport": row.transport,
        "command": list(row.command or []),
        "args": list(row.args or []),
        "cwd": row.cwd or "",
        "env_keys": sorted((row.config or {}).get("env", {}).keys()),
        "allowed_tools": list(row.allowed_tools or []),
        "source_id": row.source_id,
        "enabled": bool(row.enabled),
        "tools": [t.get("name") for t in (row.tools or []) if isinstance(t, dict) and t.get("name")],
    }


async def record_version(db: AsyncSession, row: MCPServer, note: str = "配置变更") -> int:
    last = (
        await db.execute(
            select(McpVersion).where(McpVersion.server_id == row.id).order_by(McpVersion.version.desc())
        )
    ).scalars().first()
    version = (last.version if last is not None else 0) + 1
    db.add(McpVersion(server_id=row.id, version=version, note=note[:240], snapshot=config_snapshot(row)))
    return version


async def list_versions(db: AsyncSession, server_id: int) -> dict[str, Any]:
    rows = (
        await db.execute(select(McpVersion).where(McpVersion.server_id == server_id).order_by(McpVersion.version.desc()))
    ).scalars().all()
    return {
        "server_id": server_id,
        "current_version": rows[0].version if rows else 0,
        "versions": [
            {"version": r.version, "note": r.note, "created_at": iso(r.created_at),
             "snapshot": r.snapshot or {}}
            for r in rows
        ],
    }


def _diff_lines(before: str, after: str, budget: int = 120) -> list[dict[str, str]]:
    import difflib

    la, lb = before.splitlines(), after.splitlines()
    out: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=la, b=lb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for t in la[i1:i2]:
            if len(out) < budget:
                out.append({"type": "del", "text": t})
        for t in lb[j1:j2]:
            if len(out) < budget:
                out.append({"type": "add", "text": t})
    return out


async def diff_versions(db: AsyncSession, server_id: int, from_version: int, to_version: int) -> dict[str, Any]:
    rows = (
        await db.execute(select(McpVersion).where(McpVersion.server_id == server_id))
    ).scalars().all()
    by_v = {r.version: r for r in rows}
    a, b = by_v.get(from_version), by_v.get(to_version)
    if a is None or b is None:
        raise McpError("指定的版本快照不存在", "version_not_found", 404)
    sa, sb = dict(a.snapshot or {}), dict(b.snapshot or {})
    code_diff: list[dict[str, Any]] = []
    total_added = total_removed = 0

    def _field_entry(field: str, label: str, before: Any, after: Any) -> None:
        nonlocal total_added, total_removed
        if before == after:
            return
        tb = before if isinstance(before, str) else json_dumps(before)
        ta = after if isinstance(after, str) else json_dumps(after)
        lines = _diff_lines(tb, ta)
        added = sum(1 for l in lines if l["type"] == "add")
        removed = sum(1 for l in lines if l["type"] == "del")
        total_added += added
        total_removed += removed
        code_diff.append({"path": label, "field": field, "status": "changed", "added": added, "removed": removed, "lines": lines})

    _field_entry("label", "显示名称", sa.get("label", ""), sb.get("label", ""))
    _field_entry("description", "说明", sa.get("description", ""), sb.get("description", ""))
    _field_entry("enabled", "启用状态", sa.get("enabled"), sb.get("enabled"))
    _field_entry("command", "启动命令", [*(sa.get("command") or []), *(sa.get("args") or [])], [*(sb.get("command") or []), *(sb.get("args") or [])])
    _field_entry("cwd", "工作目录", sa.get("cwd", ""), sb.get("cwd", ""))
    _field_entry("env_keys", "环境变量键", sa.get("env_keys", []), sb.get("env_keys", []))

    def _list_diff(key: str) -> dict[str, list[str]]:
        before, after = set(sa.get(key) or []), set(sb.get(key) or [])
        return {"added": sorted(after - before), "removed": sorted(before - after)}

    return {
        "server_id": server_id,
        "from_version": from_version,
        "to_version": to_version,
        "summary": {"fields_changed": len(code_diff), "lines_added": total_added, "lines_removed": total_removed},
        "code_diff": code_diff,
        "dependency_diff": _list_diff("tools"),
        "permission_diff": {**_list_diff("allowed_tools"), "source_before": sa.get("source_id"), "source_after": sb.get("source_id")},
        "note": "比较两次配置快照：代码差异 = 命令 / 参数 / 说明等变化；依赖差异 = 已发现工具变化；权限差异 = allowed_tools 与来源绑定变化。",
    }


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


async def delete_server(db: AsyncSession, row: MCPServer) -> None:
    secrets = SecretStore()
    for ref in ((row.config or {}).get("env") or {}).values():
        ref_s = str(ref)
        if ":" in ref_s and ref_s.split(":", 1)[0] in ("vault", "keyring", "auto"):
            try:
                secrets.delete_secret(ref_s)
            except Exception:
                pass
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------------------
# check / handshake persistence
# ---------------------------------------------------------------------------
def _is_python_launcher(name: str) -> bool:
    if name in ("python", "python3") or name == sys.executable:
        return True
    return Path(name).name.lower() in ("python.exe", "python3", "python")


def _resolve_launcher(row: MCPServer) -> str | None:
    """Locate the executable; ``python``/``python3`` names map to the current interpreter."""
    command = list(row.command or [])
    if not command:
        return None
    first = command[0]
    if Path(first).exists():
        return first
    if _is_python_launcher(first):
        return sys.executable
    return shutil.which(first)


def _prepare_launch(command: list[str], args: list[str], cwd: str | None,
                    env: dict[str, str], resolved_launcher: str) -> tuple[list[str], dict[str, str]]:
    """Build the launch argv/env used by the real check.

    ``python`` / ``python3`` / ``python -m <module>`` targets run through ``mcp_client`` with
    the already-resolved interpreter; other executables are spawned directly. Never a shell string.
    """
    base_env = _resolve_env(env)
    backend_root = str(Path(__file__).resolve().parents[2])
    current_path = base_env.get("PYTHONPATH", "")
    base_env["PYTHONPATH"] = backend_root + ((os.pathsep + current_path) if current_path else "")
    if _is_python_launcher(command[0]):
        argv = [resolved_launcher, "-m", "app.services.mcp_client", "--server-literal"]
        if cwd:
            argv += ["--cwd", cwd]
        argv += ["--", *command, *args]
        return argv, base_env
    return [resolved_launcher, *args], base_env


async def run_check(db: AsyncSession, row: MCPServer) -> tuple[str, dict[str, Any]]:
    """Spawn the server, handshake and list tools. Always real, never optimistically successful."""
    if not row.enabled:
        raise McpError("已禁用的服务器不可试连", "server_disabled", 403)
    await _enforce_source_enable(db, await _resolve_source(db, row.source_id))
    from .mcp_client import McpClientError, StdioSession

    command = list(row.command or [])
    if not command:
        return "error", {"error": "未配置启动命令", "detail": "缺少 command"}
    transport = (row.transport or TRANSPORT_STDIO).lower()
    if transport != TRANSPORT_STDIO:
        return "unsupported", {"error": f"当前仅支持 stdio 传输，不支持 {transport}", "detail": "unsupported_transport"}
    launcher = _resolve_launcher(row)
    if launcher is None:
        return "error", {"error": f"找不到可执行文件：{command[0]}", "detail": "command_not_found"}
    argv, env = _prepare_launch(command, list(row.args or []), row.cwd, (row.config or {}).get("env") or {}, launcher)
    session = StdioSession(argv, env=env, cwd=row.cwd or str(Path.home()), timeout=60)
    try:
        result = await session.connect_and_list()
    except McpClientError as exc:
        return "error", {"error": redact(str(exc)), "detail": exc.code}
    except Exception as exc:  # noqa: BLE001 - any spawn/handshake failure must surface honestly
        return "error", {"error": redact(f"连接失败：{exc}"), "detail": "spawn_failed"}
    finally:
        try:
            await session.close()
        except Exception:
            pass
    return "connected", result


async def check_server(db: AsyncSession, row: MCPServer) -> MCPServer:
    """Run a real check and persist what was actually observed."""
    status, result = await run_check(db, row)
    row.last_checked_at = utcnow()
    if status == "connected":
        row.status = "connected"
        row.protocol_version = str(result.get("protocolVersion") or "")
        row.server_info = dict(result.get("serverInfo") or {})
        row.tools = sanitize_tool_list(result.get("tools"))
        row.last_error = ""
        row.status_detail = f"已完成 MCP 握手，发现 {len(row.tools)} 个工具"
        if row.cwd and not Path(row.cwd).is_dir():
            row.status_detail += "（注意：工作目录不存在）"
    else:
        row.status = status if status == "unsupported" else "error"
        row.last_error = redact(str(result.get("error") or "连接失败"))[:2000]
        row.status_detail = row.last_error
        row.tools = []
    await db.commit()
    await db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# execution injection (Codex official configuration only)
# ---------------------------------------------------------------------------
def role_mcp_refs(role: Role | None) -> list[str]:
    """``mcp:<server>`` or ``mcp:<server>:<tool-or-prefix*>`` entries from role.allowed_tools."""
    return [t for t in (role.allowed_tools or []) if isinstance(t, str) and t.startswith("mcp:")]


def usable_servers_for_role(db: Any, role: Role | None) -> list[tuple[MCPServer, list[str]]]:
    """(server, filtered tool names) for every bound server that is enabled AND checked OK."""
    out: list[tuple[MCPServer, list[str]]] = []
    seen: set[str] = set()
    for ref in role_mcp_refs(role):
        rest = ref[4:]
        server_name, _, tool_filter = rest.partition(":")
        server_name = server_name.strip()
        if not server_name or server_name in seen:
            continue
        row = _lookup_server(db, server_name)
        if row is None or not _server_usable_sync(db, row):
            continue
        names = tools_for(row, None if tool_filter in ("", "*") else [tool_filter])
        if not names:
            continue
        seen.add(server_name)
        out.append((row, names))
    return out




def codex_mcp_config(db: Any, role: Role | None) -> list[dict[str, Any]]:
    """Servers to inject into the official Codex CLI for this role.

    Only servers that are enabled, bound by ``allowed_tools`` and passed a real check are
    included; their environment (including resolved secrets) is handed over in ``env``
    and is never written to logs or the frontend.
    """
    out: list[dict[str, Any]] = []
    for row, names in usable_servers_for_role(db, role):
        private = type(db).__name__ == "Connection"  # engine-owned sync connection: may resolve secrets
        out.append({
            "name": row.name,
            "command": sys.executable,
            "args": ["-m", "app.services.mcp_client", "--server", row.name],
            "cwd": row.cwd or "",
            "env": codex_env_for_server(row, allow_secrets=private),
            "filtered_tools": names,
        })
    return out


def codex_env_for_server(row: MCPServer, allow_secrets: bool = False) -> dict[str, str]:
    """Environment passed to the Codex launch for one server.

    ``allow_secrets`` is only true for rows loaded through the engine's own connection
    (private session); public API objects never resolve secret references here.
    """
    cfg_env = (row.config or {}).get("env") or {}
    if allow_secrets:
        env = _resolve_env(cfg_env)
    else:
        env = {k: str(v) for k, v in cfg_env.items()
               if ":" not in str(v) or str(v).split(":", 1)[0] not in ("vault", "keyring", "auto")}
    env["QF_MCP_NAME"] = row.name
    env["QF_MCP_CWD"] = row.cwd or str(Path.home())
    return env


def _toml_value(value: Any) -> str:
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{text}"'


def _toml_block(name: str, row: MCPServer) -> list[str]:
    """Official Codex ``config.toml`` fragment for one server (env names only, never secret values)."""
    command = list(row.command or [])
    lines = [f"[mcp_servers.{name}]"]
    if command:
        lines.append(f"command = {_toml_value(command[0])}")
    args = [*command[1:], *list(row.args or [])]
    if args:
        lines.append("args = [" + ", ".join(_toml_value(a) for a in args) + "]")
    if row.cwd:
        lines.append(f"cwd = {_toml_value(row.cwd)}")
    env_names = sorted(((row.config or {}).get("env") or {}).keys())
    if env_names:
        lines.append("env = [" + ", ".join(_toml_value(k) for k in env_names) + "]  # 仅变量名；值请在本机填写")
    return lines


def export_config(row: MCPServer) -> dict[str, Any]:
    """Public configuration snippet for manual use in other MCP-capable clients."""
    env_names = sorted(((row.config or {}).get("env") or {}).keys())
    entry: dict[str, Any] = {
        "command": row.command[0] if row.command else "",
        "args": [*(row.command[1:] if row.command else []), *list(row.args or [])],
    }
    if row.cwd:
        entry["cwd"] = row.cwd
    if env_names:
        entry["env"] = env_names
    return {
        "name": row.name,
        "transport": row.transport,
        "server": entry,
        "codex_toml": "\n".join(_toml_block(row.name, row)),
        "note": "环境变量值（含凭据）保存在本机加密存储中，不会在接口中回显；其他客户端请自行填写。",
    }


__all__ = [
    "McpError", "TRANSPORT_STDIO", "is_secret_env_key", "generate_name", "list_servers", "get_server",
    "public_server", "sanitize_tool_list", "tool_entry", "is_usable", "tools_for", "context_for",
    "create_server", "update_server", "delete_server", "check_server", "run_check", "codex_mcp_config",
    "codex_env_for_server", "export_config", "role_mcp_refs", "usable_servers_for_role",
]
