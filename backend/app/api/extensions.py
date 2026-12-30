"""Extension centre endpoints: MCP server registry, real stdio handshake checks and role binding.

Honesty rules:

* A server is only ``connected`` after ``check`` really spawned it and completed the
  MCP ``initialize`` / ``tools/list`` handshake; failures are persisted as ``error``.
* Secrets (``*_TOKEN`` / ``*_KEY`` ... env values) are stored in the encrypted
  SecretStore; the API only ever returns key names, never values or references.
* Servers that cannot be used are never silently reported as working; unsupported
  transports are rejected explicitly.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MCPServer
from ..services import mcp_service
from ..services.mcp_service import McpError
from .deps import get_bus, get_db

router = APIRouter(prefix="/api", tags=["extensions"])


class MCPServerCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=40)
    label: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    transport: str = Field(default="stdio", max_length=20)
    command: list[str] = Field(min_length=1, max_length=40)
    args: list[str] = Field(default_factory=list, max_length=40)
    cwd: str = Field(default="", max_length=500)
    env: Optional[dict[str, str]] = None
    allowed_tools: Optional[list[str]] = None
    enabled: bool = True


class MCPServerUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    command: Optional[list[str]] = Field(default=None, max_length=40)
    args: Optional[list[str]] = Field(default=None, max_length=40)
    cwd: Optional[str] = Field(default=None, max_length=500)
    env: Optional[dict[str, str]] = None
    clear_env: bool = False
    allowed_tools: Optional[list[str]] = None
    enabled: Optional[bool] = None


class MCPTestBody(BaseModel):
    command: list[str] = Field(min_length=1, max_length=40)
    args: list[str] = Field(default_factory=list, max_length=40)
    cwd: str = Field(default="", max_length=500)
    env: Optional[dict[str, str]] = None
    allowed_tools: Optional[list[str]] = None


def _raise(exc: McpError) -> None:
    raise HTTPException(status_code=exc.http_status, detail=str(exc)) from exc


async def _server_or_404(db: AsyncSession, server_id: int) -> MCPServer:
    row = await mcp_service.get_server(db, server_id)
    if row is None:
        raise HTTPException(status_code=404, detail="MCP 服务器不存在")
    return row


def _publish(bus: Any, row: MCPServer) -> None:
    if bus is None:
        return
    try:
        bus.publish("mcp_update", {"server_id": row.id, "name": row.name, "status": row.status})
    except Exception:
        pass


@router.get("/extensions/summary")
async def extensions_summary(db: AsyncSession = Depends(get_db)):
    """Honest capability summary: what the backend actually provides today."""
    rows = await mcp_service.list_servers(db)
    connected = sum(1 for r in rows if r.status == "connected" and r.enabled)
    return {
        "mcp": {
            "state": "available",
            "supported_transports": [mcp_service.TRANSPORT_STDIO],
            "server_count": len(rows),
            "connected_count": connected,
            "note": "支持 stdio 传输的 MCP 服务器注册、真实握手检查与角色绑定注入（Codex 官方配置）；HTTP/SSE 传输暂不支持。",
        },
        "skills": {
            "state": "unavailable",
            "note": "后端尚未提供 Skill 安装、发现或执行接口；当前可使用角色模板与系统提示词。",
        },
        "connectors": {
            "state": "unavailable",
            "note": "后端尚未提供连接器授权与 OAuth 回调接口；平台账号接入在「平台与账号」中完成。",
        },
    }


@router.get("/extensions/mcp")
async def list_mcp_servers(db: AsyncSession = Depends(get_db)):
    rows = await mcp_service.list_servers(db)
    return {
        "servers": [mcp_service.public_server(r) for r in rows],
        "supported_transports": [mcp_service.TRANSPORT_STDIO],
        "note": "仅 stdio 传输可真实握手；状态以实际连接检查结果为准，未检查保持 unknown。",
    }


@router.post("/extensions/mcp", status_code=201)
async def create_mcp_server(payload: MCPServerCreate, db: AsyncSession = Depends(get_db), bus=Depends(get_bus)):
    try:
        row = await mcp_service.create_server(db, payload.model_dump())
    except McpError as exc:
        _raise(exc)
    _publish(bus, row)
    return mcp_service.public_server(row)


@router.post("/extensions/mcp/test")
async def test_mcp_server(payload: MCPTestBody):
    """Check a candidate configuration before saving it (spawns the server once)."""
    try:
        env = mcp_service._clean_env(payload.env, None)
    except McpError as exc:
        _raise(exc)
    probe = MCPServer(
        name="probe", label="probe", description="", transport="stdio",
        command=[str(c) for c in payload.command], args=[str(a) for a in payload.args],
        cwd=payload.cwd or "", config={"env": env}, allowed_tools=[], enabled=True,
    )
    status, result = await mcp_service.run_check(probe)
    tools = mcp_service.sanitize_tool_list(result.get("tools")) if status == "connected" else []
    return {
        "status": status,
        "protocol_version": result.get("protocolVersion") if status == "connected" else "",
        "server_info": result.get("serverInfo") if status == "connected" else {},
        "tools": tools,
        "error": result.get("error") if status != "connected" else "",
        "detail": result.get("detail") if status != "connected" else "",
        "note": "测试会真实启动一次该服务器并完成 MCP 握手；不会保存任何配置。",
    }


@router.get("/extensions/mcp/{server_id}")
async def get_mcp_server(server_id: int, db: AsyncSession = Depends(get_db)):
    row = await _server_or_404(db, server_id)
    return mcp_service.public_server(row)


@router.patch("/extensions/mcp/{server_id}")
async def update_mcp_server(server_id: int, payload: MCPServerUpdate, db: AsyncSession = Depends(get_db),
                            bus=Depends(get_bus)):
    row = await _server_or_404(db, server_id)
    try:
        row = await mcp_service.update_server(db, row, payload.model_dump(exclude_unset=True))
    except McpError as exc:
        _raise(exc)
    _publish(bus, row)
    return mcp_service.public_server(row)


@router.delete("/extensions/mcp/{server_id}")
async def delete_mcp_server(server_id: int, db: AsyncSession = Depends(get_db), bus=Depends(get_bus)):
    row = await _server_or_404(db, server_id)
    name = row.name
    await mcp_service.delete_server(db, row)
    if bus is not None:
        try:
            bus.publish("mcp_update", {"server_id": server_id, "name": name, "status": "deleted"})
        except Exception:
            pass
    return {"deleted": True, "server_id": server_id, "name": name}


@router.post("/extensions/mcp/{server_id}/check")
async def check_mcp_server(server_id: int, db: AsyncSession = Depends(get_db), bus=Depends(get_bus)):
    """Real connection check: spawn + MCP initialize + tools/list; persists observed state."""
    row = await _server_or_404(db, server_id)
    row = await mcp_service.check_server(db, row)
    _publish(bus, row)
    return {"server": mcp_service.public_server(row), "status": row.status,
            "checked": row.status == "connected", "error": row.last_error or None}


@router.get("/extensions/mcp/{server_id}/config")
async def export_mcp_server_config(server_id: int, db: AsyncSession = Depends(get_db)):
    row = await _server_or_404(db, server_id)
    data = mcp_service.export_config(row)
    data["codex_toml"] = "\n".join(mcp_service._toml_block(row.name, row))
    return data
