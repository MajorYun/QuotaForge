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

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import MCPServer, TrustedSource
from ..services import capability as cap
from ..services import connectors as connector_svc
from ..services import github_import as github_import_svc
from ..services import extension_catalog as catalog_svc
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
    source_id: Optional[int] = None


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
    source_id: Optional[int] = None


class MCPTestBody(BaseModel):
    source_id: Optional[int] = None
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


async def _source_map(db: AsyncSession) -> dict[int, TrustedSource]:
    rows = (await db.execute(select(TrustedSource))).scalars().all()
    return {r.id: r for r in rows}


def _with_source(server: dict[str, Any], sources: dict[int, TrustedSource]) -> dict[str, Any]:
    """Attach the bound source's live review state (empty when the server is unbound)."""
    source_id = server.get("source_id")
    src = sources.get(source_id) if source_id else None
    server["source_name"] = src.name if src is not None else ""
    server["source_state"] = src.review_state if src is not None else ("unknown" if source_id else "")
    return server


@router.get("/extensions/summary")
async def extensions_summary(db: AsyncSession = Depends(get_db)):
    """Honest capability summary: what the backend actually provides today."""
    rows = await mcp_service.list_servers(db)
    connected = sum(1 for r in rows if mcp_service.is_usable(r))
    return {
        "mcp": {
            "state": "available" if get_settings().allow_mock else "待工件与权限核验",
            "supported_transports": [mcp_service.TRANSPORT_STDIO],
            "server_count": len(rows),
            "connected_count": connected,
            "note": "可注册并保存 stdio 配置。生产环境第三方 MCP 启动和模型绑定待实际工件与权限核验；内置连接器不受影响。",
        },
        "skills": {
            "state": "available",
            "read_only": False,
            "note": "可查看本地技能和托管导入、更新与回滚；生产环境 Git 拉取和自动向模型注入未经核验的技能暂不开放。配置范围不会绕过核验。",
            "capabilities": cap.SKILLS_CAPABILITIES,
        },
        "connectors": connector_svc.connectors_state(),
    }


@router.get("/extensions/mcp")
async def list_mcp_servers(db: AsyncSession = Depends(get_db)):
    rows = await mcp_service.list_servers(db)
    sources = await _source_map(db)
    return {
        "servers": [_with_source(mcp_service.public_server(r), sources) for r in rows],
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
async def test_mcp_server(payload: MCPTestBody, db: AsyncSession = Depends(get_db)):
    """Check a candidate configuration before saving it (spawns the server once)."""
    try:
        env = mcp_service._clean_env(payload.env, None)
    except McpError as exc:
        _raise(exc)
    probe = MCPServer(
        source_id=payload.source_id, name="probe", label="probe", description="", transport="stdio",
        command=[str(c) for c in payload.command], args=[str(a) for a in payload.args],
        cwd=payload.cwd or "", config={"env": env}, allowed_tools=[], enabled=True,
    )
    try:
        status, result = await mcp_service.run_check(db, probe)
    except McpError as exc:
        _raise(exc)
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
    return _with_source(mcp_service.public_server(row), await _source_map(db))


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
    try:
        row = await mcp_service.check_server(db, row)
    except McpError as exc:
        _raise(exc)
    _publish(bus, row)
    return {"server": mcp_service.public_server(row), "status": row.status,
            "checked": row.status == "connected", "error": row.last_error or None}


@router.get("/extensions/mcp/{server_id}/config")
async def export_mcp_server_config(server_id: int, db: AsyncSession = Depends(get_db)):
    row = await _server_or_404(db, server_id)
    data = mcp_service.export_config(row)
    data["codex_toml"] = "\n".join(mcp_service._toml_block(row.name, row))
    return data


# ---------------------------------------------------------------------------
# MCP configuration versions & diff
# ---------------------------------------------------------------------------
@router.get("/extensions/mcp/{server_id}/versions")
async def mcp_versions(server_id: int, db: AsyncSession = Depends(get_db)):
    await _server_or_404(db, server_id)
    return await mcp_service.list_versions(db, server_id)


@router.get("/extensions/mcp/{server_id}/diff")
async def mcp_diff(
    server_id: int,
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
):
    await _server_or_404(db, server_id)
    try:
        return await mcp_service.diff_versions(db, server_id, from_version, to_version)
    except McpError as exc:
        _raise(exc)


# ---------------------------------------------------------------------------
# Extension catalog & guarded installation
# ---------------------------------------------------------------------------
class ExtensionInstallIn(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    kind: Optional[str] = Field(default=None, max_length=30)
    local_dir: Optional[str] = Field(default=None, max_length=500)
    name: Optional[str] = Field(default=None, max_length=120)
    mcp: Optional[dict[str, Any]] = None


@router.get("/extensions/catalog")
async def extension_catalog(db: AsyncSession = Depends(get_db)):
    data = await catalog_svc.catalog(db)
    data["kinds"] = catalog_svc.catalog_kinds()
    return data


@router.post("/extensions/install", status_code=201)
async def extension_install(payload: ExtensionInstallIn, db: AsyncSession = Depends(get_db)):
    return await catalog_svc.install(
        db,
        source_ref=payload.source,
        kind=payload.kind,
        local_dir=payload.local_dir,
        name=payload.name,
        mcp=payload.mcp,
    )


@router.get("/extensions/installed")
async def extension_installed(db: AsyncSession = Depends(get_db)):
    return await catalog_svc.list_installed(db)


@router.delete("/extensions/installed/{install_id}")
async def extension_uninstall(install_id: int, db: AsyncSession = Depends(get_db)):
    return await catalog_svc.uninstall(db, install_id)


# ---------------------------------------------------------------------------
# Connectors: authorization (SecretStore), real connection test, declared tools
# ---------------------------------------------------------------------------
class ConnectorAuthorizeIn(BaseModel):
    token: Optional[str] = Field(default=None, max_length=4000)
    base_url: Optional[str] = Field(default=None, max_length=500)


@router.get("/connectors")
async def connectors_list(db: AsyncSession = Depends(get_db)):
    return await connector_svc.list_connectors(db)


class GitHubAppIn(BaseModel):
    client_id: str = ""
    client_secret: str = ""


@router.post("/connectors/github/oauth/start")
async def github_oauth_start(payload: GitHubAppIn | None = None):
    if payload is None:
        return connector_svc.github_oauth_start()
    return connector_svc.github_oauth_start(payload.client_id.strip(), payload.client_secret.strip())


@router.get("/connectors/github/oauth/callback")
async def github_oauth_finish(state: str = "", code: str = "", error: str = "", db: AsyncSession = Depends(get_db)):
    await connector_svc.github_oauth_finish(db, state, code, error)
    return PlainTextResponse("GitHub 授权已保存。请返回 QuotaForge 刷新并测试连接。",
                             headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _github_http_error(exc: github_import_svc.GitHubError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


@router.get("/connectors/github/account")
async def github_account(db: AsyncSession = Depends(get_db)):
    try:
        return await github_import_svc.account_identity(db)
    except github_import_svc.GitHubError as exc:
        raise _github_http_error(exc) from None


@router.get("/connectors/github/repositories")
async def github_repositories(cursor: str = "", q: str = "", owner: str = "", db: AsyncSession = Depends(get_db)):
    try:
        return await github_import_svc.list_repositories(db, cursor=cursor, q=q, owner=owner)
    except github_import_svc.GitHubError as exc:
        raise _github_http_error(exc) from None


@router.post("/connectors/{kind}/authorize")
async def connector_authorize(kind: str, payload: ConnectorAuthorizeIn, db: AsyncSession = Depends(get_db)):
    return await connector_svc.authorize(db, kind, payload.token, payload.base_url)


@router.post("/connectors/{kind}/test")
async def connector_test(kind: str, db: AsyncSession = Depends(get_db)):
    return await connector_svc.test_connector(db, kind)


@router.get("/connectors/{kind}/tools")
async def connector_tools(kind: str, db: AsyncSession = Depends(get_db)):
    return await connector_svc.connector_tools(db, kind)


@router.delete("/connectors/{kind}/authorization")
async def connector_revoke(kind: str, db: AsyncSession = Depends(get_db)):
    return await connector_svc.revoke(db, kind)
