"""External connectors: token authorization (SecretStore), real connection tests and
declared tool catalogs.

The connectors are deliberately thin: they manage credentials, prove reachability and
publish the tools each connector would expose. They never claim a connector is connected
without a successful live check, and they keep credentials only in the SecretStore
(``credential_ref`` is stored, never the token itself).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import urlencode
import importlib.util
import shutil
import socket
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import ConnectorRecord, SecurityAuditEvent
from ..secrets_store import SecretStore, SecretStoreError, redact
from ..utils import iso, utcnow
from . import github_import

# ---------------------------------------------------------------------------
# Catalog (real definitions; ``tools`` are declared capabilities, not fake results)
# ---------------------------------------------------------------------------
CONNECTORS: dict[str, dict[str, Any]] = {
    "github": {
        "label": "GitHub",
        "category": "dev",
        "description": "代码仓库、Issue 与 Pull Request（使用 Personal Access Token）",
        "auth_mode": "token",
        "token_label": "Personal Access Token",
        "token_placeholder": "ghp_… 或 github_pat_…",
        "needs_base_url": False,
        "base_url_label": "",
        "tools": [
            {"name": "github.repo.get", "description": "读取仓库元数据与默认分支", "permission": "network.read"},
            {"name": "github.issues.list", "description": "列出仓库 Issue", "permission": "network.read"},
            {"name": "github.pulls.list", "description": "列出 Pull Request", "permission": "network.read"},
            {"name": "github.pr.create", "description": "创建 Pull Request", "permission": "network.write"},
        ],
    },
    "docs": {
        "label": "官方文档",
        "category": "docs",
        "description": "厂商官方文档与 API 参考检索（需填写文档服务地址 base_url；可选 Bearer Token）",
        "auth_mode": "token",
        "token_label": "访问令牌（可选）",
        "token_placeholder": "可选：Bearer Token",
        "needs_base_url": True,
        "base_url_label": "文档服务地址（http/https）",
        "tools": [
            {"name": "docs.search", "description": "按关键词检索官方文档", "permission": "network.read"},
            {"name": "docs.page.fetch", "description": "读取指定文档页面", "permission": "network.read"},
        ],
    },
    "search": {
        "label": "网页搜索",
        "category": "search",
        "description": "网页搜索与知识检索（需填写搜索服务地址 base_url 与 API Key）",
        "auth_mode": "token",
        "token_label": "API Key",
        "token_placeholder": "搜索服务 API Key",
        "needs_base_url": True,
        "base_url_label": "搜索服务地址（http/https）",
        "tools": [
            {"name": "search.web", "description": "执行网页搜索", "permission": "network.read"},
            {"name": "search.fetch", "description": "抓取并提取网页正文", "permission": "network.read"},
        ],
    },
    "research": {
        "label": "科研数据",
        "category": "research",
        "description": "论文、数据集与实验平台（需填写数据服务地址 base_url；可选 API Key）",
        "auth_mode": "token",
        "token_label": "API Key（可选）",
        "token_placeholder": "可选：API Key",
        "needs_base_url": True,
        "base_url_label": "数据服务地址（http/https）",
        "tools": [
            {"name": "research.papers.search", "description": "检索论文元数据", "permission": "network.read"},
            {"name": "research.dataset.get", "description": "读取数据集描述", "permission": "network.read"},
        ],
    },
    "design": {
        "label": "设计工具（Figma）",
        "category": "design",
        "description": "Figma 设计与文件读取（使用 Personal Access Token）",
        "auth_mode": "token",
        "token_label": "Figma Personal Access Token",
        "token_placeholder": "figd_…",
        "needs_base_url": False,
        "base_url_label": "",
        "tools": [
            {"name": "design.files.list", "description": "列出可访问的设计文件", "permission": "network.read"},
            {"name": "design.file.read", "description": "读取设计文件节点树", "permission": "network.read"},
        ],
    },
    "database": {
        "label": "数据库",
        "category": "database",
        "description": "数据库服务连通性（填写 host:port 或 tcp://host:port；仅做 TCP 可达性检查，不执行 SQL）",
        "auth_mode": "token",
        "token_label": "数据库密码（可选，仅保存于凭据库）",
        "token_placeholder": "可选：密码 / Token",
        "needs_base_url": True,
        "base_url_label": "数据库地址（host:port 或 tcp://host:port）",
        "tools": [
            {"name": "db.schema.describe", "description": "读取表结构（需任务链路集成）", "permission": "network.read"},
            {"name": "db.query.readonly", "description": "执行只读查询（需任务链路集成）", "permission": "network.read"},
        ],
    },
    "playwright": {
        "label": "浏览器自动化（Playwright）",
        "category": "browser",
        "description": "本机 Playwright 运行时探测（不下载浏览器，不自动启动）",
        "auth_mode": "local",
        "token_label": "",
        "token_placeholder": "",
        "needs_base_url": False,
        "base_url_label": "",
        "tools": [
            {"name": "browser.navigate", "description": "打开页面并等待加载", "permission": "network.read"},
            {"name": "browser.click", "description": "点击页面元素", "permission": "network.write"},
            {"name": "browser.screenshot", "description": "截取页面截图", "permission": "files.write"},
        ],
    },
}


def _audit(db: AsyncSession, kind: str, action: str, detail: str, *, severity: str = "info", outcome: str = "ok") -> None:
    db.add(
        SecurityAuditEvent(
            kind="permission",
            severity=severity,
            actor="user",
            subject=f"connector:{kind}"[:160],
            action=action[:80],
            detail=redact(detail)[:2000],
            scope="global",
            outcome=outcome,
        )
    )


# One outstanding loopback authorization per single-user backend.
_pending_github: dict[str, tuple[float, str]] = {}


def github_redirect() -> str:
    return f"http://127.0.0.1:{get_settings().port}/api/connectors/github/oauth/callback"


def github_app() -> tuple[str, str]:
    cfg = get_settings()
    if cfg.github_client_id or cfg.github_client_secret_ref:
        return cfg.github_client_id, cfg.github_client_secret_ref
    try:
        data = json.loads((cfg.data_dir / "github-oauth.json").read_text("utf-8"))
        return data["client_id"], data["secret_ref"]
    except (OSError, ValueError, KeyError, TypeError):
        return "", ""


def github_oauth_start(client_id: str = "", client_secret: str = "") -> dict[str, str]:
    configured_id, ref = github_app()
    if client_id or client_secret:
        if configured_id or ref:
            raise HTTPException(409, "本机已配置 GitHub OAuth 应用")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", client_id) or not 16 <= len(client_secret) <= 256:
            raise HTTPException(400, "请检查 OAuth 应用 ID 与密钥")
        store = SecretStore()
        ref = store.set_secret(client_secret)
        try:
            with (get_settings().data_dir / "github-oauth.json").open("x", encoding="utf-8") as file:
                json.dump({"client_id": client_id, "secret_ref": ref}, file)
        except OSError:
            store.delete_secret(ref)
            raise HTTPException(409, "无法保存 OAuth 应用配置") from None
        configured_id = client_id
    if not configured_id or not ref:
        raise HTTPException(409, "请先配置本机 GitHub OAuth 应用")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    _pending_github.clear()
    _pending_github[state] = (time.monotonic() + 600, verifier)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    scope = (get_settings().github_oauth_scope or "read:user").strip()
    if not re.fullmatch(r"[A-Za-z0-9_:, ]{1,160}", scope):
        raise HTTPException(500, "GitHub OAuth scope 配置不合法")
    query = urlencode({"client_id": configured_id, "redirect_uri": github_redirect(),
                       "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                       "scope": scope})
    try:
        base = github_import.oauth_base()
    except github_import.GitHubError as exc:
        raise HTTPException(exc.status, detail=exc.as_dict()) from None
    return {"url": f"{base}/login/oauth/authorize?" + query, "scope": scope,
            "redirect_uri": github_redirect(), "expires_in": 600}


async def github_oauth_finish(db, state: str, code: str, error: str = ""):
    pending = _pending_github.pop(state, None)
    if not pending or pending[0] <= time.monotonic():
        raise HTTPException(400, {"code": "github_oauth_state_invalid", "message": "授权已过期或状态不匹配"})
    if error or not code:
        raise HTTPException(400, {"code": "github_oauth_cancelled", "message": "授权已取消或被拒绝"})
    client_id, ref = github_app()
    secret = SecretStore().get_secret(ref)
    if not secret:
        raise HTTPException(409, {"code": "github_app_missing", "message": "本机 GitHub 应用凭据不可用"})
    try:
        token = await github_import.oauth_exchange(code, pending[1], github_redirect(), client_id, secret)
    except github_import.GitHubError as exc:
        raise HTTPException(exc.status, detail=exc.as_dict()) from None
    await authorize(db, "github", token, None)
    return True


def connector_spec(kind: str) -> dict[str, Any]:
    spec = CONNECTORS.get(kind)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"未知连接器：{kind}（支持：{' / '.join(CONNECTORS)}）")
    return spec


async def _record(db: AsyncSession, kind: str) -> ConnectorRecord | None:
    return (await db.execute(select(ConnectorRecord).where(ConnectorRecord.kind == kind))).scalar_one_or_none()


def _detect_local(kind: str) -> tuple[bool, str]:
    if kind == "playwright":
        py = importlib.util.find_spec("playwright")
        cli = shutil.which("playwright")
        if py is not None or cli:
            return True, "本机检测到 Playwright 运行时（Python 包或 CLI）；未自动启动浏览器"
        return False, "本机未安装 Playwright（Python 包与 CLI 均未检测到）"
    return False, "本地检测未实现"


def _view(kind: str, row: ConnectorRecord | None) -> dict[str, Any]:
    spec = CONNECTORS[kind]
    if spec["auth_mode"] == "local":
        ok, msg = _detect_local(kind)
        return {
            "kind": kind,
            "label": spec["label"],
            "category": spec["category"],
            "description": spec["description"],
            "auth_mode": "local",
            "status": "available" if ok else "unavailable",
            "authorized": ok,
            "needs_base_url": False,
            "base_url": "",
            "has_secret": False,
            "token_label": spec["token_label"],
            "last_checked_at": None,
            "last_error": "" if ok else msg,
            "tools": spec["tools"],
            "note": "本地运行时无需授权；状态为实时探测结果，不会显示为已连接或已下载浏览器。",
        }
    status = row.status if row is not None else "unauthorized"
    return {
        "kind": kind,
        "label": spec["label"],
        "category": spec["category"],
        "description": spec["description"],
        "auth_mode": spec["auth_mode"],
        "status": status,
        "authorized": bool(row is not None and row.credential_ref),
        "oauth_available": kind == "github" and all(github_app()),
        "oauth_scope": (get_settings().github_oauth_scope or "read:user") if kind == "github" else "",
        "needs_base_url": bool(spec["needs_base_url"]),
        "base_url": str((row.config or {}).get("base_url", "")) if row is not None else "",
        "has_secret": bool(row is not None and row.credential_ref),
        "token_label": spec["token_label"],
        "last_checked_at": iso(row.last_checked_at) if row is not None else None,
        "last_error": row.last_error if row is not None else "",
        "tools": spec["tools"],
        "note": "授权令牌只保存在本机凭据库（SecretStore），接口只回显是否已配置；连接测试执行真实探测，失败时不会显示为已连接。",
    }


async def list_connectors(db: AsyncSession) -> dict[str, Any]:
    rows = {r.kind: r for r in (await db.execute(select(ConnectorRecord))).scalars().all()}
    items = [_view(kind, rows.get(kind)) for kind in CONNECTORS]
    return {
        "connectors": items,
        "total": len(items),
        "connected": sum(1 for c in items if c["status"] in ("connected", "available")),
        "note": "连接器提供凭据授权、真实连接测试与工具定义查询；任务仅注入已连接且获授权的只读工具。",
    }


async def authorize(db: AsyncSession, kind: str, token: str | None, base_url: str | None) -> dict[str, Any]:
    spec = connector_spec(kind)
    if spec["auth_mode"] == "local":
        raise HTTPException(status_code=400, detail="本地运行时类连接器无需授权")
    token = (token or "").strip()
    base = (base_url or "").strip().rstrip("/")
    if spec["needs_base_url"]:
        if not base:
            raise HTTPException(status_code=400, detail=f"{spec['label']} 需要填写服务地址 base_url")
        if not (base.startswith("http://") or base.startswith("https://") or (kind == "database" and ":" in base)):
            raise HTTPException(status_code=400, detail="base_url 需为 http(s):// 地址（数据库可为 host:port 或 tcp://host:port）")
    row = await _record(db, kind)
    if row is None:
        row = ConnectorRecord(kind=kind, status="unauthorized", auth_mode=spec["auth_mode"], credential_ref="", config={})
        db.add(row)
        await db.flush()
    if row.credential_ref and spec["needs_base_url"] and base != (row.config or {}).get("base_url") and not token:
        raise HTTPException(status_code=400, detail="更换服务地址时请重新提供凭据或先撤销旧授权")
    if token:
        store = SecretStore()
        try:
            new_ref = store.set_secret(token)
        except SecretStoreError as exc:
            raise HTTPException(status_code=500, detail=f"凭据保存失败：{exc}") from exc
        if row.credential_ref and row.credential_ref != new_ref:
            try:
                store.delete_secret(row.credential_ref)
            except Exception:
                pass
        row.credential_ref = new_ref
    cfg = dict(row.config or {})
    if spec["needs_base_url"]:
        cfg["base_url"] = base
    row.config = cfg
    if not row.credential_ref and kind not in ("docs", "research", "database"):
        raise HTTPException(status_code=400, detail=f"请填写 {spec['token_label']}")
    row.status = "authorized"
    row.last_error = ""
    if kind == "github":
        github_import.clear_caches()
    _audit(db, kind, "connector.authorize", f"保存 {spec['label']} 授权凭据（值不回显、已脱敏）")
    await db.commit()
    await db.refresh(row)
    return _view(kind, row)


async def revoke(db: AsyncSession, kind: str) -> dict[str, Any]:
    if kind == "github":
        _pending_github.clear()
        github_import.clear_caches()
    spec = connector_spec(kind)
    if spec["auth_mode"] == "local":
        raise HTTPException(status_code=400, detail="本地运行时类连接器无需撤销授权")
    row = await _record(db, kind)
    if row is None:
        return _view(kind, None)
    if row.credential_ref:
        try:
            SecretStore().delete_secret(row.credential_ref)
        except Exception:
            pass
    row.credential_ref = ""
    row.status = "unauthorized"
    row.last_error = ""
    _audit(db, kind, "connector.revoke", f"撤销 {spec['label']} 授权并删除本机凭据", severity="warn")
    await db.commit()
    await db.refresh(row)
    return _view(kind, row)


async def _probe(kind: str, row: ConnectorRecord | None) -> tuple[bool, str]:
    spec = CONNECTORS[kind]
    if spec["auth_mode"] == "local":
        ok, msg = _detect_local(kind)
        return ok, msg
    token = SecretStore().get_secret(row.credential_ref) if row is not None and row.credential_ref else None
    base = str((row.config or {}).get("base_url", "")) if row is not None else ""
    try:
        if kind == "github":
            if not token:
                return False, "尚未配置 GitHub Token"
            try:
                base = github_import.api_base()
            except github_import.GitHubError as exc:
                return False, exc.message
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False, trust_env=False) as client:
                r = await client.get(f"{base}/user", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
            if r.status_code == 200:
                login = r.json().get("login", "")
                return True, f"GitHub API 认证成功（用户：{login or '未知'}）"
            return False, _http_reason(r.status_code)
        if kind == "design":
            if not token:
                return False, "尚未配置 Figma Token"
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get("https://api.figma.com/v1/me", headers={"X-Figma-Token": token})
            if r.status_code == 200:
                return True, "Figma API 认证成功"
            return False, _http_reason(r.status_code)
        if kind == "database":
            if not base:
                return False, "尚未填写数据库地址"
            target = base[6:] if base.startswith("tcp://") else base
            host, _, port_s = target.rpartition(":")
            if not host or not port_s.isdigit():
                return False, "数据库地址需为 host:port 形式"
            ok = await asyncio.to_thread(_tcp_probe, host, int(port_s), 3.0)
            return (True, f"TCP {host}:{port_s} 可达（仅连通性检查，未执行 SQL）") if ok else (False, f"无法连接 {host}:{port_s}")
        if base:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(base, headers=headers)
            if 200 <= r.status_code < 300:
                return True, f"{spec['label']} 服务可达（HTTP {r.status_code}）"
            if r.status_code in (401, 403):
                return False, _http_reason(r.status_code)
            # 404/405 still proves the host responded; report honestly without claiming success
            return False, f"服务有响应但返回 HTTP {r.status_code}，无法确认连接器接口可用"
        return False, "尚未填写服务地址 base_url"
    except httpx.TimeoutException:
        return False, "连接测试超时（8 秒内无响应）"
    except httpx.HTTPError as exc:
        return False, f"网络请求失败：{type(exc).__name__}"
    except Exception as exc:  # pragma: no cover - defensive
        return False, f"连接测试异常：{type(exc).__name__}"


def _tcp_probe(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_reason(code: int) -> str:
    if code in (401, 403):
        return f"授权被拒绝（HTTP {code}），请检查令牌或权限范围"
    return f"服务返回 HTTP {code}"


async def test_connector(db: AsyncSession, kind: str) -> dict[str, Any]:
    spec = connector_spec(kind)
    row = await _record(db, kind)
    if spec["auth_mode"] == "local":
        ok, msg = _detect_local(kind)
        _audit(db, kind, "connector.test", f"{spec['label']} 本地探测：{msg}", severity="info" if ok else "warn", outcome="ok" if ok else "failed")
        await db.commit()
        return {"kind": kind, "ok": ok, "status": "available" if ok else "unavailable", "message": msg, "checked_at": iso(utcnow())}
    if row is None or (not row.credential_ref and kind not in ("docs", "research", "database")):
        raise HTTPException(status_code=400, detail=f"{spec['label']} 尚未授权，请先保存凭据")
    ok, message = await _probe(kind, row)
    row.status = "connected" if ok else "error"
    row.last_checked_at = utcnow()
    row.last_error = "" if ok else redact(message)
    _audit(db, kind, "connector.test", f"{spec['label']} 连接测试{'成功' if ok else '失败'}：{message}", severity="info" if ok else "warn", outcome="ok" if ok else "failed")
    await db.commit()
    await db.refresh(row)
    return {"kind": kind, "ok": ok, "status": row.status, "message": message, "checked_at": iso(row.last_checked_at)}


async def connector_tools(db: AsyncSession, kind: str) -> dict[str, Any]:
    spec = connector_spec(kind)
    row = await _record(db, kind)
    view = _view(kind, row)
    connected = view["status"] in ("connected", "available")
    return {
        "kind": kind,
        "status": view["status"],
        "connected": connected,
        "tools": spec["tools"],
        "note": "工具为连接器声明的可用能力（含所需权限）；连接器未连接时不会在任务中注入，只读工具还需角色显式绑定和 network.read 权限。",
    }


def connectors_state() -> dict[str, Any]:
    return {
        "state": "available",
        "note": "连接器支持凭据授权（SecretStore）、真实连接测试与工具定义查询（GET /api/connectors）；支持向任务注入已授权的只读工具。",
        "kinds": sorted(CONNECTORS),
    }
