"""Extension catalog and guarded installation.

The catalog is built from the trusted-source registry: only sources in ``reviewed`` or
``trusted_builtin`` state may be installed — anything else is rejected by the backend
before any file is copied (pending / unknown / risk / disabled sources are ``installable=false``).

Installation kinds:

* ``skill`` — installs a local skill folder (``local_dir``) as a managed skill bound to the source
* ``mcp`` — registers an MCP server (``mcp`` payload) bound to the source
* ``extension`` / ``plugin`` — copies a local extension folder (``local_dir``) into
  ``<data_dir>/extensions/<name>/`` with a file manifest (no code is executed)
"""
from __future__ import annotations

import base64
import hashlib
import json
import tempfile

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import ExtensionInstallRecord, MCPServer, TrustedSource
from ..utils import new_id
from . import mcp_service, skill_manager
from .policy import source_enable_decision

INSTALL_KINDS = ("skill", "mcp", "extension", "plugin")
MAX_FILES = 200
MAX_TOTAL_BYTES = 5_000_000
_SKIP = {".git", "__pycache__", "node_modules"}


def _extensions_root() -> Path:
    return (get_settings().data_dir / "extensions").resolve()


def _require_installable(source: TrustedSource) -> None:
    decision = source_enable_decision(source)
    if not decision["allowed"]:
        raise HTTPException(
            status_code=403,
            detail=f"来源「{source.name}」当前状态为 {source.review_state}，未通过审核，禁止安装（{decision['reason']}）",
        )


def _entry(source: TrustedSource, installed: dict[str, int]) -> dict[str, Any]:
    allowed = source_enable_decision(source)["allowed"]
    return {
        "source_id": source.id,
        "name": source.name,
        "kind": source.kind,
        "url": source.url,
        "publisher": source.publisher,
        "version": source.version,
        "commit": source.commit,
        "checksum": source.checksum,
        "review_state": source.review_state,
        "installable": allowed,
        "dependencies": list(source.dependencies or []),
        "permissions": list(source.permissions or []),
        "signature_state": source.signature_state,
        "installs": installed.get(source.name, 0),
        "note": "" if allowed else "来源未通过审核（需为已审核 / 内置可信），后端拒绝安装",
    }


async def catalog(db: AsyncSession) -> dict[str, Any]:
    sources = (await db.execute(select(TrustedSource).order_by(TrustedSource.id))).scalars().all()
    records = (await db.execute(select(ExtensionInstallRecord))).scalars().all()
    counts: dict[str, int] = {}
    for r in records:
        counts[r.source_name] = counts.get(r.source_name, 0) + 1
    items = [_entry(s, counts) for s in sources]
    return {
        "items": items,
        "total": len(items),
        "installable_count": sum(1 for i in items if i["installable"]),
        "supported_kinds": list(INSTALL_KINDS),
        "note": "目录来自可信来源白名单；仅 reviewed / trusted_builtin 来源可安装。安装前请核对来源、依赖与声明权限。",
    }


def _copy_ext(src: Path, dst: Path) -> list[dict[str, Any]]:
    if not src.is_dir():
        raise HTTPException(status_code=400, detail=f"扩展目录不存在：{src}")
    files: list[dict[str, Any]] = []
    total = 0
    if dst.exists() or dst.is_symlink():
        raise HTTPException(status_code=409, detail="扩展目录已存在，请先卸载或更换名称")
    if src.resolve() in dst.resolve().parents:
        raise HTTPException(status_code=400, detail="源目录不能包含目标目录")
    dst.mkdir(parents=True)
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(p in _SKIP or p.startswith(".") for p in rel.parts):
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(src.resolve()):
            _clean(dst)
            raise HTTPException(status_code=400, detail="不允许扩展符号链接")
        if not path.is_file():
            continue
        size = path.stat().st_size
        files.append({"path": rel.as_posix(), "size": size})
        total += size
        if len(files) > MAX_FILES or total > MAX_TOTAL_BYTES:
            _clean(dst)
            raise HTTPException(status_code=400, detail="扩展文件数量或体积超过上限")
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    if not files:
        _clean(dst)
        raise HTTPException(status_code=400, detail="扩展目录为空")
    return files


def _clean(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def verify_archive(data: bytes, checksum: str, signature: str, public_key: str) -> str:
    if hashlib.sha256(data).hexdigest() != checksum.lower().removeprefix("sha256:"):
        raise HTTPException(status_code=400, detail="扩展 ZIP 的 SHA-256 校验失败")
    if not signature and not public_key:
        return "unknown"
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True))
        key.verify(base64.b64decode(signature.removeprefix("ed25519:"), validate=True), data)
    except (ValueError, InvalidSignature):
        raise HTTPException(status_code=400, detail="需要有效的 Ed25519 签名和本机信任公钥") from None
    return "verified"


async def download_archive(source):
    url = httpx.URL(source.url)
    if (url.scheme != "https" or not url.host or url.userinfo or
            not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", source.checksum, re.I)):
        raise HTTPException(status_code=400, detail="远程安装需要已审核的 HTTPS ZIP 地址及 SHA-256")
    data = bytearray()
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(65536):
                    data.extend(chunk)
                    if len(data) > MAX_TOTAL_BYTES:
                        raise HTTPException(status_code=400, detail="下载超过 5 MB")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="扩展下载失败，请检查 HTTPS 直链") from None
    return bytes(data)


async def install(
    db: AsyncSession,
    *,
    source_ref: str,
    kind: str | None = None,
    local_dir: str | None = None,
    name: str | None = None,
    mcp: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ref = (source_ref or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="必须指定来源（来源名称或 id）")
    source: TrustedSource | None = None
    if ref.isdigit():
        source = await db.get(TrustedSource, int(ref))
    if source is None:
        source = (await db.execute(select(TrustedSource).where(TrustedSource.name == ref))).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail=f"来源不存在：{ref}（请先在安全中心登记并审核）")
    _require_installable(source)
    final_kind = (kind or source.kind or "").strip().lower()
    if final_kind not in INSTALL_KINDS:
        raise HTTPException(status_code=400, detail=f"不支持的安装类别：{final_kind}（可选：{' / '.join(INSTALL_KINDS)}）")
    slug = re.sub(r"[^a-z0-9._-]+", "-", (name or source.name.split("/")[-1]).lower()).strip("-")[:60] or f"ext-{new_id()[:6]}"

    if slug in (".", "..") or slug.endswith("."):
        raise HTTPException(status_code=400, detail="扩展名称无效")
    if final_kind == "skill":
        if not local_dir:
            raise HTTPException(status_code=400, detail="安装技能需要提供本机技能目录 local_dir（包含 SKILL.md）")
        view = await skill_manager.install_from_dir(
            db,
            local_dir,
            name=name or source.name.split("/")[-1],
            source="extension_catalog",
            source_ref=source.url or source.name,
            source_id=source.id,
            note=f"从可信来源 {source.name} 安装（{source.review_state}）",
            version_note=f"从来源 {source.name} 安装",
        )
        record = ExtensionInstallRecord(
            name=view["key"], kind="skill", source_id=source.id, source_name=source.name,
            version=view.get("version", ""), status="installed", local_dir="",
            files=[], note=json.dumps({"skill_key": view["key"]}, ensure_ascii=False),
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
        return {"installed": True, "kind": "skill", "record": _record_dict(record), "skill": view}

    if final_kind == "mcp":
        if not isinstance(mcp, dict) or not mcp.get("label") or not mcp.get("command"):
            raise HTTPException(status_code=400, detail="安装 MCP 服务器需要提供 mcp: {label, command: [argv...], args?, cwd?, description?}")
        payload = {
            "name": mcp.get("name"),
            "label": str(mcp["label"]),
            "description": mcp.get("description", ""),
            "transport": "stdio",
            "command": mcp["command"],
            "args": mcp.get("args") or [],
            "cwd": mcp.get("cwd") or "",
            "source_id": source.id,
            "enabled": True,
        }
        try:
            row = await mcp_service.create_server(db, payload)
        except mcp_service.McpError as exc:
            raise HTTPException(status_code=exc.http_status, detail=str(exc)) from None
        record = ExtensionInstallRecord(
            name=row.name, kind="mcp", source_id=source.id, source_name=source.name,
            version=source.version or "", status="installed", local_dir="",
            files=[], note=json.dumps({"mcp_name": row.name}, ensure_ascii=False),
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
        return {"installed": True, "kind": "mcp", "record": _record_dict(record), "server": mcp_service.public_server(row)}

    # extension / plugin: copy a local folder into the managed extensions directory
    dst = _extensions_root() / slug
    if local_dir:
        files = _copy_ext(Path(local_dir), dst)
    else:
        original = (source.url, source.checksum, source.signature)
        data = await download_archive(source)
        await db.refresh(source)
        _require_installable(source)
        if original != (source.url, source.checksum, source.signature):
            raise HTTPException(status_code=409, detail="下载期间来源发生变化，请重新确认")
        source.signature_state = verify_archive(data, source.checksum, source.signature, get_settings().extension_public_key)
        with tempfile.TemporaryDirectory() as folder:
            root = skill_manager._extract_zip_root(data, Path(folder), skill=False)
            files = _copy_ext(root, dst)
    record = ExtensionInstallRecord(
        name=slug, kind=final_kind, source_id=source.id, source_name=source.name,
        version=source.version or "", status="installed", local_dir=str(dst), files=files,
        note=json.dumps({"managed_dir": str(dst)}, ensure_ascii=False),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return {"installed": True, "kind": final_kind, "record": _record_dict(record)}


def _record_dict(r: ExtensionInstallRecord) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "kind": r.kind,
        "source_id": r.source_id,
        "source_name": r.source_name,
        "version": r.version,
        "status": r.status,
        "local_dir": r.local_dir,
        "files": list(r.files or []),
        "installed_at": r.created_at.isoformat() if r.created_at else None,
        "note": r.note or "",
    }


async def list_installed(db: AsyncSession) -> dict[str, Any]:
    rows = (await db.execute(select(ExtensionInstallRecord).order_by(ExtensionInstallRecord.id.desc()))).scalars().all()
    return {"installed": [_record_dict(r) for r in rows], "total": len(rows)}


async def uninstall(db: AsyncSession, install_id: int) -> dict[str, Any]:
    record = await db.get(ExtensionInstallRecord, install_id)
    if record is None:
        raise HTTPException(status_code=404, detail="安装记录不存在")
    ref: dict[str, Any] = {}
    try:
        ref = json.loads(record.note or "{}")
    except ValueError:
        ref = {}
    if record.kind == "skill" and ref.get("skill_key"):
        await skill_manager.uninstall(db, ref["skill_key"])
    elif record.kind == "mcp" and ref.get("mcp_name"):
        row = (await db.execute(select(MCPServer).where(MCPServer.name == ref["mcp_name"]))).scalar_one_or_none()
        if row is not None:
            await mcp_service.delete_server(db, row)
    elif record.local_dir:
        managed = _extensions_root()
        target = Path(record.local_dir)
        try:
            if target.resolve().parent == managed and not target.is_symlink():
                _clean(target)
        except ValueError:
            pass
    await db.delete(record)
    await db.commit()
    return {"uninstalled": True, "id": install_id}


def catalog_kinds() -> list[dict[str, str]]:
    return [
        {"key": "skill", "label": "技能包（skill）", "hint": "从本机技能目录安装为托管技能（含版本、回滚、启用范围）"},
        {"key": "mcp", "label": "MCP 服务器（mcp）", "hint": "注册 stdio MCP 服务器并绑定到已审核来源"},
        {"key": "plugin", "label": "插件（plugin）", "hint": "把本机插件目录复制到托管扩展目录并登记文件清单"},
        {"key": "extension", "label": "扩展（extension）", "hint": "把本机扩展目录复制到托管扩展目录并登记文件清单"},
    ]
