"""GitHub repository listing and repository import (P1-06).

Security model
--------------
* Server-side only: tokens come from SecretStore through the ``ConnectorRecord``
  reference; tokens are never returned, never embedded in URLs/argv/logs.
* Endpoints are fixed to the official GitHub origins (https://api.github.com,
  https://github.com). A test-only switch (``QF_GITHUB_ALLOW_LOCAL_STUB``) allows
  loopback HTTP stubs / local ``file://`` remotes so the whole flow can be tested
  offline. Production defaults always point at the official hosts.
* Pagination follows only ``Link: rel="next"`` URLs that stay on the configured
  API origin; cursors are opaque, single-use, bound to the account login and
  query, expire, and are cleared together with the protected page cache on
  revoke/authorize.
* Imports clone into an isolated temporary directory (no hooks, no submodules,
  no external filters, no system/global git config, no credential prompts),
  verify HEAD against the remote ref, and only then move the tree into the
  approved empty target path and create the project record. Failures only clean
  up temporary items created by this request.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..command_guard import scrubbed_env
from ..config import get_settings
from ..events import bus
from ..models import AppSetting, ConnectorRecord, Project, SecurityAuditEvent, Team
from ..secrets_store import SecretStore, redact
from ..utils import clip, iso, utcnow

OFFICIAL_BASES = {
    "api": "https://api.github.com",
    "oauth": "https://github.com",
    "web": "https://github.com",
}
RECORDED_VERIFICATION = {
    "verifiedOn": "2027-01-01",
    "docs": [
        "https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/differences-between-github-apps-and-oauth-apps",
        "https://docs.github.com/en/rest/repos/repos",
    ],
    "notes": "离线合同按 2027-01-01 的官方文档核对：OAuth App scope、GET /user/repos、GET /orgs/{org}/repos、GET /repositories/{id}、Link 分页；真实注册与授权待批准后联调。",
}


class GitHubError(Exception):
    """Structured error mapped to an HTTP response by the API layer."""

    def __init__(self, status: int, code: str, message: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        out.update(self.extra)
        return out


def _audit(db: AsyncSession, action: str, detail: str, *, outcome: str = "ok", severity: str = "info") -> None:
    db.add(
        SecurityAuditEvent(
            kind="permission",
            severity=severity,
            actor="user",
            subject="connector:github"[:160],
            action=action[:80],
            detail=redact(detail)[:2000],
            scope="global",
            outcome=outcome,
        )
    )


# ---------------------------------------------------------------------------
# Origin validation
# ---------------------------------------------------------------------------
def _base_for(kind: str) -> str:
    settings = get_settings()
    raw = {
        "api": settings.github_api_base,
        "oauth": settings.github_oauth_base,
        "web": settings.github_web_base,
    }[kind]
    value = str(raw or "").strip().rstrip("/")
    official = OFFICIAL_BASES[kind]
    try:
        parsed = urlsplit(value)
    except ValueError:
        parsed = None
    if parsed is None or not parsed.scheme or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise GitHubError(503, "github_base_untrusted", f"GitHub 地址配置不合法，必须为官方地址 {official}")
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" and value == official:
        return value
    if settings.github_allow_local_stub:
        if scheme in ("http", "https") and host in ("127.0.0.1", "localhost", "::1") and parsed.path in ("", "/"):
            return value
        if kind == "web" and scheme == "file" and not parsed.netloc and parsed.path:
            return value
    raise GitHubError(503, "github_base_untrusted", f"GitHub 地址必须为官方地址 {official}（仅测试模式允许本机 stub）")


def api_base() -> str:
    return _base_for("api")


def oauth_base() -> str:
    return _base_for("oauth")


def web_base() -> str:
    return _base_for("web")


def _origin(url: str) -> tuple[str, str]:
    p = urlsplit(url)
    return p.scheme.lower(), p.netloc.lower()


def _url_under_base(url: str, base: str) -> bool:
    try:
        p = urlsplit(url)
        b = urlsplit(base)
    except ValueError:
        return False
    if p.username or p.password or p.fragment:
        return False
    if (p.scheme.lower(), p.netloc.lower()) != (b.scheme.lower(), b.netloc.lower()):
        return False
    bp = b.path.rstrip("/")
    if not bp:
        return True
    return p.path == bp or p.path.startswith(bp + "/")


# ---------------------------------------------------------------------------
# Cursor + protected page cache (cleared on revoke/authorize)
# ---------------------------------------------------------------------------
_CURSOR_TTL = 1800.0
_MAX_CURSORS = 100
_MAX_SEEN = 5000
_PAGE_CACHE_TTL = 30.0
_MAX_PAGE_CACHE = 100
_cursors: dict[str, dict[str, Any]] = {}
_page_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]], str | None]] = {}


def clear_caches() -> None:
    _cursors.clear()
    _page_cache.clear()


def cache_sizes() -> dict[str, int]:
    return {"cursors": len(_cursors), "pages": len(_page_cache)}


def _prune_cursors(now: float) -> None:
    for key in [k for k, v in _cursors.items() if v["expires"] <= now]:
        _cursors.pop(key, None)


def _remember_page(login: str, url: str, items: list[dict[str, Any]], next_url: str | None, now: float) -> None:
    if len(_page_cache) >= _MAX_PAGE_CACHE:
        oldest = min(_page_cache, key=lambda k: _page_cache[k][0])
        _page_cache.pop(oldest, None)
    _page_cache[(login, url)] = (now + _PAGE_CACHE_TTL, items, next_url)


# ---------------------------------------------------------------------------
# Token + HTTP helpers
# ---------------------------------------------------------------------------
def _row_token_sync(row: ConnectorRecord | None) -> str:
    if row is None or not row.credential_ref:
        raise GitHubError(409, "github_not_connected", "尚未连接 GitHub，请先完成授权")
    try:
        token = SecretStore().get_secret(row.credential_ref)
    except Exception:  # noqa: BLE001 - vault failures must not leak details
        token = None
    if not token:
        raise GitHubError(409, "github_not_connected", "GitHub 授权凭据不可用，请重新授权")
    return token


async def _github_token(db: AsyncSession) -> str:
    row = (await db.execute(select(ConnectorRecord).where(ConnectorRecord.kind == "github"))).scalar_one_or_none()
    return _row_token_sync(row)


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _retry_after(headers: httpx.Headers) -> int | None:
    raw = headers.get("retry-after")
    if raw and raw.strip().isdigit():
        return int(raw.strip())
    reset = headers.get("x-ratelimit-reset")
    if reset and reset.strip().isdigit():
        return max(0, int(reset.strip()) - int(time.time()))
    return None


def _rate_limited(status: int, headers: httpx.Headers) -> bool:
    if status == 429:
        return True
    if status == 403:
        if (headers.get("x-ratelimit-remaining") or "").strip() == "0":
            return True
        if headers.get("retry-after"):
            return True
    return False


def _upstream_message(body: Any) -> str:
    if isinstance(body, dict):
        return str(body.get("message") or "")
    return ""


def _raise_for_status(status: int, headers: httpx.Headers, body: Any) -> None:
    if 200 <= status < 300:
        return
    message = _upstream_message(body)
    sso = headers.get("x-github-sso") or ""
    retry = _retry_after(headers)
    if _rate_limited(status, headers):
        extra = {"retryAfter": retry} if retry is not None else {}
        raise GitHubError(429, "github_rate_limited", "GitHub 接口限流，请稍后重试", extra=extra)
    if status == 401:
        raise GitHubError(401, "github_unauthorized", "GitHub 授权已失效或被拒绝，请重新授权")
    if status == 403:
        if "required" in sso.lower() or "saml" in message.lower() or "sso" in message.lower():
            raise GitHubError(403, "github_sso_required", "组织要求 SAML SSO 授权，请先完成组织 SSO 授权后重试")
        raise GitHubError(403, "github_forbidden", "当前 GitHub 授权无权访问该资源（可能需要组织批准或更大的 scope）")
    if status == 404:
        raise GitHubError(404, "github_not_found", "GitHub 资源不存在或无权限访问")
    if status >= 500:
        raise GitHubError(502, "github_upstream_error", f"GitHub 服务返回 HTTP {status}")
    raise GitHubError(502, "github_upstream_error", f"GitHub 返回未预期状态 HTTP {status}")


async def _api_request(
    token: str,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    form: dict[str, Any] | None = None,
    accept: str = "application/vnd.github+json",
) -> tuple[int, httpx.Headers, Any]:
    base = api_base()
    if not _url_under_base(url, base):
        raise GitHubError(502, "github_untrusted_link", "请求地址不在受信的 GitHub API 源内，已拒绝")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "QuotaForge",
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0), follow_redirects=False, trust_env=False) as client:
            resp = await client.request(method, url, params=params, json=json_body, data=form, headers=headers)
    except httpx.TimeoutException:
        raise GitHubError(502, "github_unreachable", "GitHub API 请求超时") from None
    except httpx.HTTPError as exc:
        raise GitHubError(502, "github_unreachable", f"无法连接 GitHub API（{type(exc).__name__}）") from None
    return resp.status_code, resp.headers, resp


async def oauth_exchange(code: str, verifier: str, redirect_uri: str, client_id: str, client_secret: str) -> str:
    """Exchange an authorization code at the configured (official by default) OAuth origin."""
    base = oauth_base()
    url = f"{base}/login/oauth/access_token"
    if not _url_under_base(url, base):
        raise GitHubError(502, "github_untrusted_link", "OAuth 地址不在受信源内")
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False, trust_env=False) as client:
            resp = await client.post(
                url,
                headers={"Accept": "application/json", "User-Agent": "QuotaForge"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "code_verifier": verifier,
                    "redirect_uri": redirect_uri,
                },
            )
    except httpx.TimeoutException:
        raise GitHubError(502, "github_unreachable", "GitHub 授权交换超时") from None
    except httpx.HTTPError as exc:
        raise GitHubError(502, "github_unreachable", f"GitHub 授权交换失败（{type(exc).__name__}）") from None
    body = _json_or_none(resp)
    if resp.status_code >= 500:
        raise GitHubError(502, "github_upstream_error", f"GitHub 授权服务返回 HTTP {resp.status_code}")
    if not (200 <= resp.status_code < 300):
        raise GitHubError(400, "github_oauth_failed", "GitHub 未批准授权")
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token or not isinstance(token, str):
        detail = str(body.get("error_description") or body.get("error") or "") if isinstance(body, dict) else ""
        raise GitHubError(400, "github_oauth_failed", f"GitHub 未批准授权{('：' + clip(detail, 160)) if detail else ''}")
    return token


async def _fetch_user(token: str) -> dict[str, Any]:
    status, headers, resp = await _api_request(token, "GET", f"{api_base()}/user")
    body = _json_or_none(resp)
    if not (200 <= status < 300):
        _raise_for_status(status, headers, body)
    if not isinstance(body, dict):
        raise GitHubError(502, "github_upstream_error", "GitHub 用户信息响应格式异常")
    login = body.get("login")
    if not isinstance(login, str) or not login.strip():
        raise GitHubError(502, "github_upstream_error", "GitHub 用户信息缺少 login")
    return {
        "login": login.strip(),
        "id": body.get("id"),
        "name": str(body.get("name") or ""),
        "avatarUrl": str(body.get("avatar_url") or ""),
    }


async def _fetch_orgs(token: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    url: str | None = f"{api_base()}/user/orgs?per_page=100"
    orgs: list[dict[str, Any]] = []
    seen: set[str] = set()
    partial: dict[str, Any] | None = None
    pages = 0
    while url and pages < 5:
        pages += 1
        try:
            status, headers, resp = await _api_request(token, "GET", url)
            body = _json_or_none(resp)
            if not (200 <= status < 300):
                _raise_for_status(status, headers, body)
            if not isinstance(body, list):
                raise GitHubError(502, "github_upstream_error", "GitHub 组织列表响应格式异常")
            for raw in body:
                if not isinstance(raw, dict):
                    continue
                login = raw.get("login")
                if not isinstance(login, str) or not login or login.lower() in seen:
                    continue
                seen.add(login.lower())
                orgs.append({"login": login, "id": raw.get("id")})
            url = _next_link(headers, api_base())
        except GitHubError as exc:
            if not orgs and pages == 1:
                raise
            partial = exc.as_dict()
            break
    return orgs, partial


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------
def _next_link(headers: httpx.Headers, base: str) -> str | None:
    raw = headers.get("link") or ""
    for match in re.finditer(r"<([^>]*)>\s*;\s*([^,<]*)", raw):
        url = match.group(1).strip()
        attrs = match.group(2)
        rel_match = re.search(r'rel\s*=\s*"?([^";]+)"?', attrs)
        if not rel_match or "next" not in rel_match.group(1).split():
            continue
        if not _url_under_base(url, base):
            raise GitHubError(502, "github_untrusted_link", "GitHub 分页链接指向非受信地址，已停止跟随")
        return url
    return None


def _first_url(api: str, login: str, owner: str) -> str:
    if not owner:
        return f"{api}/user/repos?per_page=100&sort=updated&affiliation=owner%2Ccollaborator%2Corganization_member"
    if owner.lower() == login.lower():
        return f"{api}/user/repos?per_page=100&sort=updated&affiliation=owner"
    return f"{api}/orgs/{quote(owner, safe='')}/repos?per_page=100&type=all&sort=updated"


_FULL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def _normalize_repo(raw: dict[str, Any]) -> dict[str, Any] | None:
    rid = raw.get("id")
    if isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0:
        return None
    full = raw.get("full_name")
    if not isinstance(full, str) or not _FULL_NAME_RE.match(full):
        return None
    perms = raw.get("permissions") if isinstance(raw.get("permissions"), dict) else {}
    can_read = bool(perms.get("pull")) if "pull" in perms else True
    visibility = raw.get("visibility")
    if visibility not in ("public", "private", "internal"):
        visibility = "private" if raw.get("private") else "public"
    default_branch = raw.get("default_branch")
    if not isinstance(default_branch, str):
        default_branch = ""
    return {
        "repositoryId": rid,
        "fullName": full,
        "visibility": visibility,
        "defaultBranch": default_branch,
        "canRead": can_read,
        "archived": bool(raw.get("archived")),
        "owner": full.split("/")[0],
        "fork": bool(raw.get("fork")),
        "_description": str(raw.get("description") or ""),
    }


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "repositoryId": item["repositoryId"],
        "fullName": item["fullName"],
        "visibility": item["visibility"],
        "defaultBranch": item["defaultBranch"],
        "canRead": item["canRead"],
        "archived": item["archived"],
        "owner": item["owner"],
    }


def _match_query(item: dict[str, Any], terms: list[str]) -> bool:
    if not terms:
        return True
    haystack = f"{item['fullName']} {item.get('_description', '')}".lower()
    return all(term in haystack for term in terms)


async def list_repositories(db: AsyncSession, *, cursor: str = "", q: str = "", owner: str = "") -> dict[str, Any]:
    token = await _github_token(db)
    q = (q or "").strip()
    owner = (owner or "").strip()
    if len(q) > 100:
        raise GitHubError(400, "github_invalid_query", "搜索关键词过长（最多 100 字符）")
    if owner and not _OWNER_RE.match(owner):
        raise GitHubError(400, "github_invalid_query", "owner 参数不合法")
    terms = [t for t in q.lower().split() if t]
    me = await _fetch_user(token)
    login = me["login"]
    now = time.monotonic()
    _prune_cursors(now)
    query_key = f"{owner.lower()}\n{q}"
    state: dict[str, Any] | None = None
    if cursor:
        state = _cursors.get(cursor)
        if state is None or state["expires"] <= now:
            _cursors.pop(cursor, None)
            raise GitHubError(400, "github_cursor_invalid", "分页游标已失效，请重新加载仓库列表")
        if state["login"].lower() != login.lower() or state["query"] != query_key:
            raise GitHubError(400, "github_cursor_mismatch", "分页游标与当前 GitHub 账号或查询条件不匹配")
        url = state["next_url"]
        seen: list[int] = list(state["seen"])
    else:
        url = _first_url(api_base(), login, owner)
        seen = []

    note = "仓库列表来自当前 GitHub 授权可访问范围；使用 q 搜索时仅在本次已加载的分页项中匹配（searchScope=loaded）。"
    if q:
        note += " 搜索未覆盖未加载页，nextCursor 可继续加载。"
    base_result = {
        "query": {"q": q, "owner": owner},
        "searchScope": "loaded" if q else "not_applied",
        "observedAt": iso(utcnow()),
        "verification": RECORDED_VERIFICATION,
    }

    raw_items: list[dict[str, Any]] | None = None
    next_url: str | None = None
    cached = _page_cache.get((login.lower(), url))
    if cached is not None and cached[0] > now:
        raw_items, next_url = cached[1], cached[2]
    else:
        try:
            status, headers, resp = await _api_request(token, "GET", url)
            body = _json_or_none(resp)
            if not (200 <= status < 300):
                _raise_for_status(status, headers, body)
            if not isinstance(body, list):
                raise GitHubError(502, "github_upstream_error", "GitHub 仓库列表响应格式异常")
            raw_items = [x for x in body if isinstance(x, dict)]
            try:
                next_url = _next_link(headers, api_base())
            except GitHubError as exc:
                # Items were read successfully, but the next link is untrusted: report partial and stop.
                items = _collect_items(raw_items, seen, terms)
                if state is not None:
                    _cursors.pop(cursor, None)
                return {
                    **base_result,
                    "items": items,
                    "nextCursor": None,
                    "partial": True,
                    "error": exc.as_dict(),
                    "note": note + " 下一页链接未通过受信校验，已停止翻页；当前结果不是全量。",
                }
            _remember_page(login.lower(), url, raw_items, next_url, now)
        except GitHubError as exc:
            if state is None:
                raise
            # Later page failed: keep cursor intact so the caller can retry, and never claim full data.
            return {
                **base_result,
                "items": [],
                "nextCursor": cursor,
                "partial": True,
                "error": exc.as_dict(),
                "note": note + " 加载后续分页失败，已保留游标可重试；当前结果不是全量。",
            }

    items = _collect_items(raw_items, seen, terms)
    if state is not None:
        _cursors.pop(cursor, None)
    next_cursor: str | None = None
    if next_url:
        while len(_cursors) >= _MAX_CURSORS:
            oldest = min(_cursors, key=lambda k: _cursors[k]["created"])
            _cursors.pop(oldest, None)
        cid = secrets.token_urlsafe(18)
        _cursors[cid] = {
            "login": login,
            "query": query_key,
            "next_url": next_url,
            "seen": seen[:_MAX_SEEN],
            "created": now,
            "expires": now + _CURSOR_TTL,
        }
        next_cursor = cid
    return {
        **base_result,
        "items": items,
        "nextCursor": next_cursor,
        "partial": False,
        "error": None,
        "note": note,
    }


def _collect_items(raw_items: list[dict[str, Any]], seen: list[int], terms: list[str]) -> list[dict[str, Any]]:
    seen_set = set(seen)
    out: list[dict[str, Any]] = []
    for raw in raw_items:
        item = _normalize_repo(raw)
        if item is None:
            continue
        rid = item["repositoryId"]
        if rid in seen_set:
            continue
        seen_set.add(rid)
        if len(seen) < _MAX_SEEN:
            seen.append(rid)
        if _match_query(item, terms):
            out.append(_public_item(item))
    return out


# ---------------------------------------------------------------------------
# Account identity
# ---------------------------------------------------------------------------
async def account_identity(db: AsyncSession) -> dict[str, Any]:
    token = await _github_token(db)
    status, headers, resp = await _api_request(token, "GET", f"{api_base()}/user")
    body = _json_or_none(resp)
    if not (200 <= status < 300):
        _raise_for_status(status, headers, body)
    if not isinstance(body, dict) or not isinstance(body.get("login"), str):
        raise GitHubError(502, "github_upstream_error", "GitHub 用户信息响应格式异常")
    scope_header = headers.get("x-oauth-scopes")
    scopes = [s.strip() for s in (scope_header or "").split(",") if s.strip()]
    organizations: list[dict[str, Any]] = []
    org_partial: dict[str, Any] | None = None
    try:
        organizations, org_partial = await _fetch_orgs(token)
    except GitHubError as exc:
        org_partial = exc.as_dict()
    return {
        "connected": True,
        "login": body.get("login"),
        "id": body.get("id"),
        "name": str(body.get("name") or ""),
        "avatarUrl": str(body.get("avatar_url") or ""),
        "scopes": scopes,
        "scopeSource": "x-oauth-scopes" if scope_header is not None else "unavailable",
        "organizations": organizations,
        "organizationsPartial": org_partial is not None,
        "organizationsError": org_partial,
        "observedAt": iso(utcnow()),
        "verification": RECORDED_VERIFICATION,
        "note": "私有仓库需要 OAuth scope 包含 repo（或改用只读 GitHub App / 细粒度令牌）。X-OAuth-Scopes 仅经典 OAuth/PAT 返回；细粒度令牌与 GitHub App 不返回该头，scopeSource=unavailable。",
    }


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
def normalize_ref(ref: str | None) -> str | None:
    if ref is None:
        return None
    value = str(ref).strip()
    if not value:
        return None
    if value.startswith("refs/heads/"):
        value = value[len("refs/heads/"):]
    if (
        not value
        or value.startswith("-")
        or value.startswith("refs/")
        or value.endswith("/")
        or value.endswith(".")
        or value.endswith(".lock")
        or ".." in value
        or "//" in value
        or "@{" in value
        or re.search(r"[\x00-\x20~^:?*\[\\]", value)
        or any(part in ("", ".", "..") or part.startswith(".") for part in value.split("/"))
    ):
        raise GitHubError(400, "github_invalid_ref", "分支名不合法")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", value):
        raise GitHubError(400, "github_invalid_ref", "分支名不合法")
    return value


def resolve_target_base(raw: str) -> Path:
    """Resolve the target path with safety checks only (no existence checks)."""
    settings = get_settings()
    text = (raw or "").strip()
    if not text or "\x00" in text:
        raise GitHubError(400, "github_invalid_target", "请提供有效的导入目标路径")
    p = Path(text).expanduser()
    relative = not p.is_absolute()
    if relative:
        p = settings.workspace_dir / text
    try:
        p = p.resolve()
    except OSError as exc:
        raise GitHubError(400, "github_invalid_target", f"无效的导入目标路径：{exc}") from None
    if relative:
        workspace = settings.workspace_dir.resolve()
        if p != workspace and workspace not in p.parents:
            raise GitHubError(400, "github_invalid_target", "相对导入目标必须位于工作区目录内")
    data_dir = settings.data_dir.resolve()
    if p == data_dir or data_dir in p.parents:
        raise GitHubError(400, "github_invalid_target", "导入目标不能位于 QuotaForge 数据目录内")
    if p == Path(p.anchor):
        raise GitHubError(400, "github_invalid_target", "导入目标不能是磁盘根目录")
    return p


def ensure_target_available(p: Path) -> None:
    if p.exists():
        if not p.is_dir():
            raise GitHubError(409, "github_target_conflict", "导入目标路径已存在同名文件，已拒绝覆盖")
        try:
            non_empty = any(p.iterdir())
        except OSError as exc:
            raise GitHubError(400, "github_invalid_target", f"无法读取导入目标目录：{exc}") from None
        if non_empty:
            raise GitHubError(409, "github_target_not_empty", "导入目标目录非空，已拒绝覆盖；请选择空目录或不存在的路径")


def resolve_target_path(raw: str) -> Path:
    p = resolve_target_base(raw)
    ensure_target_available(p)
    return p


async def verify_repository(token: str, repository_id: int) -> dict[str, Any]:
    if isinstance(repository_id, bool) or not isinstance(repository_id, int) or repository_id <= 0:
        raise GitHubError(400, "github_invalid_request", "repositoryId 必须是正整数")
    url = f"{api_base()}/repositories/{repository_id}"
    status, headers, resp = await _api_request(token, "GET", url)
    body = _json_or_none(resp)
    if status == 404:
        raise GitHubError(404, "github_not_found", "GitHub 仓库不存在或当前授权无权访问")
    if not (200 <= status < 300):
        _raise_for_status(status, headers, body)
    if not isinstance(body, dict) or body.get("id") != repository_id:
        raise GitHubError(502, "github_upstream_error", "GitHub 仓库响应与请求的 repositoryId 不一致")
    full = body.get("full_name")
    if not isinstance(full, str) or not _FULL_NAME_RE.match(full):
        raise GitHubError(502, "github_upstream_error", "GitHub 返回的仓库名称不合法")
    perms = body.get("permissions") if isinstance(body.get("permissions"), dict) else {}
    can_read = bool(perms.get("pull")) if "pull" in perms else True
    visibility = body.get("visibility")
    if visibility not in ("public", "private", "internal"):
        visibility = "private" if body.get("private") else "public"
    default_branch = body.get("default_branch")
    return {
        "repositoryId": repository_id,
        "fullName": full,
        "visibility": visibility,
        "defaultBranch": default_branch if isinstance(default_branch, str) else "",
        "canRead": can_read,
        "archived": bool(body.get("archived")),
        "sizeKiB": body.get("size") if type(body.get("size")) is int and body["size"] >= 0 else None,
    }


import_lock = asyncio.Lock()


def _git_env(base_url: str, token: str, hooks_dir: str, template_dir: str, empty_config: str) -> dict[str, str]:
    is_file = base_url.startswith("file:")
    env = scrubbed_env(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_ALLOW_PROTOCOL": "file" if is_file else "https:http",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": empty_config,
        }
    )
    config: list[tuple[str, str]] = [
        ("core.hooksPath", hooks_dir),
        ("init.templateDir", template_dir),
        ("core.fsmonitor", "false"),
        ("core.autocrlf", "false"),
        ("core.symlinks", "false"),
        ("credential.helper", ""),
        ("submodule.recurse", "false"),
        ("protocol.ext.allow", "never"),
    ]
    if token and not is_file:
        basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        config.append((f"http.{base_url}/.extraheader", f"AUTHORIZATION: Basic {basic}"))
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for idx, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{idx}"] = key
        env[f"GIT_CONFIG_VALUE_{idx}"] = value
    return env


async def _run_git_isolated(args: list[str], cwd: str, env: dict[str, str], timeout: float = 180.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except FileNotFoundError:
        raise GitHubError(503, "github_git_missing", "未找到 git，请先安装 Git 并加入 PATH") from None
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise GitHubError(502, "github_clone_timeout", "git 操作超时") from None
    out = (out_b or b"").decode("utf-8", errors="replace")
    err = (err_b or b"").decode("utf-8", errors="replace")
    return proc.returncode or 0, out, err


async def _clone_repository(full_name: str, ref: str, target: Path, token: str) -> tuple[str, list[Path]]:
    """Clone ``full_name`` at ``ref`` into ``target``; returns (HEAD sha, temp roots to clean)."""
    web = web_base()
    remote_url = f"{web}/{full_name}.git"
    created_parents: list[Path] = []
    parent = target.parent
    missing: list[Path] = []
    cursor_dir = parent
    while not cursor_dir.exists():
        missing.append(cursor_dir)
        if cursor_dir.parent == cursor_dir:
            break
        cursor_dir = cursor_dir.parent
    for d in reversed(missing):
        try:
            d.mkdir()
        except OSError as exc:
            raise GitHubError(500, "github_import_failed", f"无法创建导入目标父目录：{exc}") from None
        created_parents.append(d)
    try:
        temp = Path(tempfile.mkdtemp(prefix=".qf-import-", dir=str(parent)))
    except OSError as exc:
        for d in reversed(created_parents):
            try:
                d.rmdir()
            except OSError:
                pass
        raise GitHubError(500, "github_import_failed", f"无法创建隔离克隆目录：{exc}") from None

    cleanup_roots = [temp]
    meta = temp / ".qf-import-meta"
    hooks = meta / "hooks"
    template = meta / "template"
    hooks.mkdir(parents=True)
    template.mkdir()
    empty_cfg = meta / "gitconfig"
    empty_cfg.write_text("", encoding="utf-8")
    env = _git_env(web, token, hooks.as_posix(), template.as_posix(), empty_cfg.as_posix())
    clone_dir = temp / "repo"
    moved = False
    try:
        code, out, err = await _run_git_isolated(["ls-remote", remote_url, f"refs/heads/{ref}"], str(parent), env)
        if code == 2 or (code == 0 and not out.strip()):
            raise GitHubError(404, "github_ref_not_found", f"远程仓库不存在分支 {ref}")
        if code != 0:
            raise GitHubError(502, "github_clone_failed", f"无法读取远程仓库引用：{clip(redact(err), 300)}")
        expected = out.strip().splitlines()[0].split()[0]
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", expected):
            raise GitHubError(502, "github_clone_failed", "远程分支引用格式异常")
        args = [
            "-c", f"core.hooksPath={hooks}",
            "-c", "credential.helper=",
            "-c", "core.fsmonitor=false",
            "-c", "submodule.recurse=false",
            "clone",
            "--depth", "1",
            "--single-branch",
            "--branch", ref,
            "--no-tags",
            "--no-recurse-submodules",
            "--",
            remote_url,
            str(clone_dir),
        ]
        code, out, err = await _run_git_isolated(args, str(parent), env)
        if code != 0:
            raise GitHubError(502, "github_clone_failed", f"克隆失败：{clip(redact(err or out), 300)}")
        code, out, err = await _run_git_isolated(["-c", f"core.hooksPath={hooks}", "rev-parse", "HEAD"], str(clone_dir), env)
        head = out.strip().splitlines()[0].strip() if code == 0 and out.strip() else ""
        if head != expected:
            raise GitHubError(502, "github_head_mismatch", f"克隆后 HEAD 与远端分支不一致（期望 {expected[:12]}，实际 {head[:12] or '未知'}）")
        code, out, _ = await _run_git_isolated(["remote", "get-url", "origin"], str(clone_dir), env)
        if code != 0 or out.strip() != remote_url:
            raise GitHubError(502, "github_clone_failed", "克隆后的 origin 地址与受信地址不一致")
        code, out, _ = await _run_git_isolated(
            ["-c", f"core.hooksPath={hooks}", "-c", "core.fsmonitor=false", "status", "--porcelain"],
            str(clone_dir),
            env,
        )
        if code != 0 or out.strip():
            raise GitHubError(502, "github_clone_failed", "克隆后的工作区不干净或无法校验")
        shutil.rmtree(meta)
        if target.exists():
            if not target.is_dir() or any(target.iterdir()):
                raise GitHubError(409, "github_target_conflict", "导入目标在导入过程中被占用，已保留现场并停止")
            target.rmdir()
        os.replace(str(clone_dir), str(target))
        try:
            temp.rmdir()
        except OSError:
            pass
        moved = True
        cleanup_roots = []
        return head, created_parents
    finally:
        if not moved:
            for root in cleanup_roots:
                shutil.rmtree(root, ignore_errors=True)
            for d in reversed(created_parents):
                try:
                    d.rmdir()
                except OSError:
                    pass


async def import_repository(
    db: AsyncSession,
    *,
    repository_id: int,
    ref: str | None,
    path: str,
    idempotency_key: str,
    name: str | None = None,
    description: str = "",
    team_id: int | None = None,
    code_dir: str = "src",
    art_dir: str = "assets",
) -> dict[str, Any]:
    if isinstance(repository_id, bool) or not isinstance(repository_id, int) or repository_id <= 0:
        raise GitHubError(400, "github_invalid_request", "repositoryId 必须是正整数")
    key = str(idempotency_key or "")
    if not key or len(key) > 128 or re.search(r"[\x00-\x1f\x7f]", key):
        raise GitHubError(400, "github_invalid_request", "幂等键不合法")
    requested_ref = normalize_ref(ref)
    # Directory settings mirror project creation validation.
    from .worktree import normalize_rel

    code_value = (code_dir or "src").strip().strip("/") or "src"
    art_value = (art_dir or "assets").strip().strip("/") or "assets"
    for label, value in (("code_dir", code_value), ("art_dir", art_value)):
        try:
            normalize_rel(value)
        except ValueError as exc:
            raise GitHubError(400, "github_invalid_request", f"目录配置无效（{label}）：{exc}") from None
    if code_value == art_value:
        raise GitHubError(400, "github_invalid_request", "代码目录与美术资源目录不能相同")

    async with import_lock:
        target = resolve_target_base(path)
        rec_key = "ghimport:" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:40]
        existing_rec = await db.get(AppSetting, rec_key)
        if existing_rec is not None:
            rec = dict(existing_rec.value or {})
            if rec.get("repositoryId") == repository_id and rec.get("path") == str(target) and rec.get("requestedRef") == requested_ref:
                project = await db.get(Project, rec.get("projectId"))
                if project is not None:
                    from ..api.projects import _project_payload

                    return {
                        "project": await _project_payload(db, project),
                        "import": {
                            "repositoryId": rec.get("repositoryId"),
                            "fullName": rec.get("fullName"),
                            "ref": rec.get("ref"),
                            "requestedRef": rec.get("requestedRef"),
                            "headSha": rec.get("headSha"),
                            "path": rec.get("path"),
                            "projectId": project.id,
                            "webUrl": rec.get("webUrl"),
                            "importedAt": rec.get("createdAt"),
                        },
                        "idempotent": True,
                    }
                raise GitHubError(409, "github_import_conflict", "该幂等键对应的项目已不存在，请使用新的幂等键重试")
            raise GitHubError(409, "github_import_conflict", "幂等键已用于不同的导入请求")

        ensure_target_available(target)
        existing_project = await db.scalar(select(Project).where(Project.path == str(target)))
        if existing_project is not None:
            raise GitHubError(409, "github_target_conflict", "该项目路径已被现有项目使用")
        if team_id is not None:
            team = await db.get(Team, team_id)
            if team is None:
                raise GitHubError(400, "github_invalid_request", "所选团队不存在")

        token = await _github_token(db)
        await _fetch_user(token)
        repo = await verify_repository(token, repository_id)
        if not repo["canRead"]:
            raise GitHubError(403, "github_forbidden", "当前 GitHub 授权没有该仓库的读取权限")
        resolved_ref = requested_ref or normalize_ref(repo["defaultBranch"])
        if not resolved_ref:
            raise GitHubError(400, "github_invalid_ref", "仓库缺少默认分支，请明确指定 ref")
        full_name = repo["fullName"]
        if not _FULL_NAME_RE.match(full_name):
            raise GitHubError(502, "github_upstream_error", "GitHub 返回的仓库名称不合法")

        head: str | None = None
        created_target = False
        created_parents: list[Path] = []
        try:
            head, created_parents = await _clone_repository(full_name, resolved_ref, target, token)
            created_target = True
            from . import git_ops

            try:
                await git_ops.ensure_exclude(target)
            except git_ops.GitError:
                pass
            project = Project(
                name=clip((name or "").strip() or full_name, 120),
                path=str(target),
                description=(description or "").strip(),
                base_branch=resolved_ref,
                base_commit=head,
                team_id=team_id,
                source="import",
                code_dir=code_value,
                art_dir=art_value,
                status="active",
            )
            db.add(project)
            await db.flush()
            web_url = f"{web_base()}/{full_name}"
            created_at = iso(utcnow())
            db.add(
                AppSetting(
                    key=rec_key,
                    value={
                        "repositoryId": repository_id,
                        "fullName": full_name,
                        "requestedRef": requested_ref,
                        "ref": resolved_ref,
                        "headSha": head,
                        "path": str(target),
                        "projectId": project.id,
                        "webUrl": web_url,
                        "createdAt": created_at,
                    },
                )
            )
            db.add(
                AppSetting(
                    key=f"github_project:{project.id}",
                    value={
                        "repositoryId": repository_id,
                        "fullName": full_name,
                        "visibility": repo["visibility"],
                        "ref": resolved_ref,
                        "headSha": head,
                        "webUrl": web_url,
                        "importedAt": created_at,
                    },
                )
            )
            _audit(db, "github.import", f"导入仓库 {full_name}@{resolved_ref} → {target}（HEAD {head[:12]}）")
            await db.commit()
            await db.refresh(project)
            bus.publish("project_update", {"project_id": project.id})
            from ..api.projects import _project_payload

            return {
                "project": await _project_payload(db, project),
                "import": {
                    "repositoryId": repository_id,
                    "fullName": full_name,
                    "ref": resolved_ref,
                    "requestedRef": requested_ref,
                    "headSha": head,
                    "path": str(target),
                    "projectId": project.id,
                    "webUrl": web_url,
                    "importedAt": created_at,
                },
                "idempotent": False,
            }
        except GitHubError:
            await db.rollback()
            _cleanup_created(target, created_target, created_parents)
            raise
        except Exception as exc:  # noqa: BLE001 - map unexpected failures without leaking secrets
            await db.rollback()
            _cleanup_created(target, created_target, created_parents)
            raise GitHubError(500, "github_import_failed", f"导入失败：{type(exc).__name__}") from None


def _cleanup_created(target: Path, created_target: bool, created_parents: list[Path]) -> None:
    if created_target:
        shutil.rmtree(target, ignore_errors=True)
    for d in reversed(created_parents):
        try:
            d.rmdir()
        except OSError:
            pass


def record_failure(db: AsyncSession, action: str, message: str) -> None:
    """Best-effort failure audit (callers commit or ignore)."""
    _audit(db, action, message, outcome="failed", severity="warn")
