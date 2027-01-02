"""Security engineer review of third-party content and update lifecycle (P1-05).

Lifecycle: discovered -> quarantined -> reviewed -> approved -> enabled.
Rejection or invalidation moves an item to ``blocked`` or ``revoked``. Static
checks are deterministic and offline: source protocol/host ownership, pinned
commit, checksum/digest, signature state, license, dependency pinning, install
hooks, external processes, permissions and data destination. Conclusions are
cached by a key covering source, version, content digest, dependencies,
permissions, target scope and policy version; any change or revocation
invalidates the previous conclusion.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import SupplyReview
from ..utils import iso, utcnow

STATES = ("discovered", "quarantined", "reviewed", "approved", "enabled", "blocked", "revoked")
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "discovered": {"quarantined", "blocked", "revoked"},
    "quarantined": {"reviewed", "blocked", "revoked"},
    "reviewed": {"approved", "blocked", "revoked"},
    "approved": {"enabled", "blocked", "revoked", "quarantined"},
    "enabled": {"blocked", "revoked"},
    "blocked": {"quarantined", "revoked"},
    "revoked": set(),
}
POLICY_VERSION = "v2-metadata"
KINDS = ("skill", "plugin", "extension", "mcp", "connector", "package")
OFFICIAL_HOSTS: dict[str, tuple[str, ...]] = {
    "skill": ("github.com",),
    "plugin": ("github.com",),
    "extension": ("github.com",),
    "mcp": ("github.com", "registry.npmjs.org"),
    "connector": ("github.com",),
    "package": ("registry.npmjs.org", "github.com"),
}
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0"}
ALLOWED_PERMISSIONS = {"files.read", "files.write", "network.read", "network.write", "exec", "process.spawn"}
BLOCKED_PERMISSIONS = {"secrets.read", "credentials.read", "admin", "system"}
HOOK_NAMES = ("preinstall", "install", "postinstall", "prepare", "preuninstall", "postuninstall")
DANGEROUS_EXTENSIONS = (".exe", ".bat", ".cmd", ".ps1", ".dll", ".scr", ".msi", ".sh")
ALLOWED_URL_SCHEMES = ("https://",)


class SupplyError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class SupplyNotFound(SupplyError):
    def __init__(self, message: str = "审核记录不存在") -> None:
        super().__init__("not_found", message, 404)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def check_url(url: str) -> dict[str, Any]:
    """Protocol / host / redirect guard for links before opening or fetching."""
    low = (url or "").strip()
    if not low:
        return {"passed": False, "code": "url_missing", "detail": "缺少来源地址"}
    if any(ord(ch) < 0x20 or ch in "\r\n\t" for ch in low):
        return {"passed": False, "code": "url_control_chars", "detail": "地址包含控制字符"}
    if "@" in low.split("/")[2] if low.count("//") >= 1 and len(low.split("/")) > 2 else False:
        return {"passed": False, "code": "url_credentials", "detail": "地址不得内嵌凭据"}
    if not any(low.lower().startswith(scheme) for scheme in ALLOWED_URL_SCHEMES):
        return {"passed": False, "code": "url_scheme", "detail": "仅允许 https 链接，拒绝 file/javascript/data 等协议"}
    host = low[len("https://"):].split("/", 1)[0].split(":", 1)[0].lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return {"passed": False, "code": "url_host_local", "detail": "禁止访问本机或内网主机"}
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
        return {"passed": False, "code": "url_host_invalid", "detail": "主机名无效或为裸地址"}
    return {"passed": True, "code": "ok", "detail": f"https 链接，主机 {host}", "host": host}


def redirect_allowed(original: str, target: str, allowed_hosts: tuple[str, ...] | None = None) -> dict[str, Any]:
    first = check_url(original)
    if not first["passed"]:
        return first
    second = check_url(target)
    if not second["passed"]:
        return {"passed": False, "code": "redirect_blocked", "detail": "重定向目标不在允许范围"}
    hosts = allowed_hosts or (first["host"],)
    if second["host"] not in hosts:
        return {"passed": False, "code": "redirect_cross_host",
                "detail": f"重定向到未允许的主机 {second['host']}"}
    return {"passed": True, "code": "ok", "detail": "同主机重定向允许", "host": second["host"]}


def cache_key(payload: dict) -> str:
    relevant = {
        "kind": payload.get("kind"), "name": payload.get("name"), "source": payload.get("source"),
        "version": payload.get("version"), "commit": payload.get("commit"),
        "checksum": payload.get("checksum"), "artifactDigest": payload.get("artifactDigest"),
        "dependencies": sorted(str(d) for d in (payload.get("dependencies") or [])),
        "permissions": sorted(str(p) for p in (payload.get("permissions") or [])),
        "dataScope": payload.get("dataScope") or "", "targetScope": payload.get("targetScope") or "",
        "policyVersion": POLICY_VERSION,
        "license": payload.get("license") or "", "hooks": sorted(str(h) for h in (payload.get("hooks") or [])),
        "processes": payload.get("processes") is True, "signatureState": payload.get("signatureState") or "",
        "signaturePresent": bool(payload.get("signature")),
    }
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def analyze(payload: dict) -> dict[str, Any]:
    """Run static checks; returns {checks, findings, blocking, allowedToApprove}."""
    checks: list[dict] = []
    findings: list[dict] = []
    kind = str(payload.get("kind") or "")
    if kind not in KINDS:
        findings.append({"severity": "blocking", "code": "kind_invalid", "detail": f"未知类型：{kind}"})
    source = str(payload.get("source") or "")
    url_result = check_url(source)
    checks.append({"id": "source.url", "passed": url_result["passed"], "detail": url_result.get("detail", "")})
    if not url_result["passed"]:
        findings.append({"severity": "blocking", "code": url_result["code"], "detail": url_result.get("detail", "")})
    elif kind in OFFICIAL_HOSTS and url_result.get("host") not in OFFICIAL_HOSTS[kind]:
        checks.append({"id": "source.official_host", "passed": False,
                       "detail": f"{kind} 的官方来源主机应为 {', '.join(OFFICIAL_HOSTS[kind])}"})
        findings.append({"severity": "blocking", "code": "source_not_official",
                         "detail": "来源并非该类型登记的官方归属主机"})
    else:
        checks.append({"id": "source.official_host", "passed": True, "detail": "来源主机符合登记归属"})

    commit = str(payload.get("commit") or "")
    pinned = bool(re.fullmatch(r"[0-9a-f]{40}", commit))
    checks.append({"id": "version.pinned_commit", "passed": pinned,
                   "detail": "固定到 40 位 commit" if pinned else "未固定到完整 commit；tag 可能被移动"})
    if not pinned:
        findings.append({"severity": "blocking", "code": "commit_not_pinned", "detail": "必须固定到具体 commit"})

    checksum = str(payload.get("checksum") or "")
    digest_ok = bool(re.fullmatch(r"[0-9a-f]{64}", checksum))
    checks.append({"id": "artifact.checksum", "passed": digest_ok,
                   "detail": "内容摘要有效" if digest_ok else "缺少 sha256 内容摘要"})
    if not digest_ok:
        findings.append({"severity": "blocking", "code": "checksum_missing", "detail": "缺少内容摘要"})
    if digest_ok and payload.get("artifactDigest") and payload["artifactDigest"] != checksum:
        checks.append({"id": "artifact.digest_match", "passed": False, "detail": "实际工件摘要与声明不符"})
        findings.append({"severity": "blocking", "code": "digest_mismatch", "detail": "工件摘要不一致"})
    else:
        checks.append({"id": "artifact.digest_match", "passed": False,
                       "detail": "仅核对声明格式/一致性，未从实际工件独立计算摘要"})

    sig_state = str(payload.get("signatureState") or "unknown")
    if payload.get("signature") or sig_state == "verified":
        checks.append({"id": "signature", "passed": False, "detail": "当前入口无真实公钥验证；声明不能证明签名"})
        findings.append({"severity": "blocking", "code": "signature_unverified", "detail": "签名未真实验证"})
    else:
        checks.append({"id": "signature", "passed": False, "detail": "未提供签名（仅告警，不视为已验证）"})
        findings.append({"severity": "warning", "code": "signature_missing", "detail": "未提供签名"})

    license_name = str(payload.get("license") or "").strip()
    license_ok = license_name in ALLOWED_LICENSES
    checks.append({"id": "license", "passed": license_ok,
                   "detail": license_name if license_name else "缺少许可证声明"})
    if not license_ok:
        findings.append({"severity": "blocking", "code": "license_unverified",
                         "detail": f"许可证 {license_name or '未知'} 不在允许列表"})

    deps = payload.get("dependencies") or []
    deps_ok = isinstance(deps, list) and all(isinstance(d, str) and ("@" in d or "==" in d) for d in deps)
    checks.append({"id": "dependencies.pinned", "passed": deps_ok,
                   "detail": "依赖已锁定版本" if deps_ok else "存在未锁定的传递依赖"})
    if not deps_ok:
        findings.append({"severity": "blocking", "code": "dependencies_unpinned", "detail": "依赖必须锁定版本"})

    hooks = payload.get("hooks") or []
    hook_names = {str(h).split("=")[0].strip().lower() for h in hooks} if isinstance(hooks, list) else set()
    hooks_ok = isinstance(hooks, list) and not (hook_names & set(HOOK_NAMES)) and all(
        not str(h).lower().endswith(DANGEROUS_EXTENSIONS) for h in hooks)
    checks.append({"id": "install.hooks", "passed": hooks_ok,
                   "detail": "未声明安装钩子或脚本" if hooks_ok else "声明了安装钩子或可执行脚本"})
    if not hooks_ok:
        findings.append({"severity": "blocking", "code": "install_hook_present", "detail": "安装钩子需人工拆包审核，默认拒绝"})

    processes = bool(payload.get("processes"))
    perms = sorted({str(p) for p in (payload.get("permissions") or [])})
    process_ok = not processes or "process.spawn" in perms or "exec" in perms
    checks.append({"id": "process.declared", "passed": process_ok,
                   "detail": "未启动外部进程或已声明 exec 权限" if process_ok else "运行外部进程但未声明权限"})
    if not process_ok:
        findings.append({"severity": "blocking", "code": "process_undeclared", "detail": "外部进程未声明"})

    blocked_perms = [p for p in perms if p in BLOCKED_PERMISSIONS]
    unknown_perms = [p for p in perms if p not in ALLOWED_PERMISSIONS and p not in BLOCKED_PERMISSIONS]
    perms_ok = not blocked_perms and not unknown_perms
    checks.append({"id": "permissions.allowed", "passed": perms_ok,
                   "detail": "权限在允许集合内" if perms_ok else f"越权或未知权限：{', '.join(blocked_perms + unknown_perms)}"})
    if not perms_ok:
        findings.append({"severity": "blocking", "code": "permissions_blocked",
                         "detail": f"禁止或未登记权限：{', '.join(blocked_perms + unknown_perms)}"})

    network = any(p.startswith("network.") for p in perms)
    data_scope = str(payload.get("dataScope") or "").strip()
    scope_ok = not network or 0 < len(data_scope) <= 200
    checks.append({"id": "data.scope", "passed": scope_ok,
                   "detail": data_scope if scope_ok else "需要网络权限但未声明数据去向与范围"})
    if not scope_ok:
        findings.append({"severity": "blocking", "code": "data_scope_missing", "detail": "网络访问未声明数据去向"})

    if payload.get("stars") or payload.get("badges"):
        checks.append({"id": "trust.badges_ignored", "passed": True,
                       "detail": "星标、徽章与排行不作为可信依据"})
    blocking = [f for f in findings if f["severity"] == "blocking"]
    return {"checks": checks, "findings": findings, "allowedToApprove": not blocking}


def view(row: SupplyReview) -> dict[str, Any]:
    return {
        "id": row.id, "itemKey": row.item_key, "kind": row.kind, "name": row.name,
        "source": row.source, "version": row.version, "commit": row.commit,
        "artifactDigest": row.artifact_digest, "state": row.state, "cacheKey": row.cache_key,
        "policyVersion": row.policy_version, "metadataOnly": True, "checks": list(row.checks or []),
        "findings": list(row.findings or []), "permissions": list(row.permissions or []),
        "dataScope": row.data_scope, "approvedBy": row.approved_by,
        "approvedAt": iso(row.approved_at) if row.approved_at else None,
        "revokedReason": row.revoked_reason, "createdAt": iso(row.created_at),
        "updatedAt": iso(row.updated_at),
        "blocked": any(f.get("severity") == "blocking" for f in (row.findings or [])),
    }


def _transition(row: SupplyReview, target: str) -> None:
    if target not in STATES:
        raise SupplyError("invalid_state", f"未知状态：{target}", 400)
    if target == row.state:
        return
    if target not in ALLOWED_TRANSITIONS.get(row.state, set()):
        raise SupplyError("invalid_transition", f"不允许的状态流转：{row.state} → {target}", 409)
    row.state = target
    row.updated_at = utcnow()


async def review(db: AsyncSession, payload: dict) -> dict[str, Any]:
    """Record a new review, reusing an unchanged cached conclusion when present."""
    kind = str(payload.get("kind") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 160 or not re.fullmatch(r"[\w.@:/-]{1,160}", name):
        raise SupplyError("invalid_name", "名称无效", 422)
    item_key = f"{kind}:{name}"
    key = cache_key(payload)
    analysis = analyze(payload)
    existing = await db.scalar(select(SupplyReview).where(SupplyReview.item_key == item_key))
    # Reuse only when the exact cache key was previously approved/enabled.
    cached = await db.scalar(
        select(SupplyReview).where(SupplyReview.cache_key == key,
                                   SupplyReview.state.in_(("approved", "enabled"))).limit(1)
    )
    if cached is not None and (existing is None or existing.state not in ("revoked",)):
        return {"reused": True, "cacheHit": True, "changed": False, "review": view(cached),
                "allowedToApprove": True, "analysis": {"checks": cached.checks, "findings": cached.findings,
                                                       "allowedToApprove": True}}
    row = existing
    previous_key = existing.cache_key if existing is not None else None
    if row is None:
        row = SupplyReview(item_key=item_key, kind=kind, name=name,
                           state="discovered", cache_key=key, policy_version=POLICY_VERSION)
        db.add(row)
        await db.flush()
        row.state = "quarantined"  # discovered -> quarantined before any analysis
    elif row.cache_key != key or row.state in ("revoked",):
        # Source/version/permission/dependency/policy change invalidates prior approval.
        row.state = "discovered"
        row.approved_by = ""
        row.approved_at = None
        row.revoked_reason = ""
        row.state = "quarantined"
    row.kind = kind
    row.name = name
    row.source = str(payload.get("source") or "")
    row.version = str(payload.get("version") or "")
    row.commit = str(payload.get("commit") or "")
    row.artifact_digest = str(payload.get("artifactDigest") or payload.get("checksum") or "")
    row.permissions = sorted({str(p) for p in (payload.get("permissions") or [])})
    row.data_scope = str(payload.get("dataScope") or "")
    row.cache_key = key
    row.policy_version = POLICY_VERSION
    row.checks = analysis["checks"]
    row.findings = analysis["findings"]
    row.updated_at = utcnow()
    if analysis["allowedToApprove"]:
        _transition(row, "reviewed")
    else:
        _transition(row, "blocked")
        row.revoked_reason = "static_checks_failed"
    await db.flush()
    return {"reused": False, "cacheHit": False,
            "changed": existing is not None and previous_key != key,
            "review": view(row), "allowedToApprove": analysis["allowedToApprove"], "analysis": analysis}


async def _get(db: AsyncSession, review_id: int) -> SupplyReview:
    row = await db.get(SupplyReview, review_id)
    if row is None:
        raise SupplyNotFound()
    return row


async def approve(db: AsyncSession, review_id: int, approved_by: str = "user") -> dict:
    row = await _get(db, review_id)
    if row.policy_version != POLICY_VERSION:
        raise SupplyError("review_stale", "安全审核规则已更新，请重新审核")
    if row.state not in ("reviewed",):
        raise SupplyError("not_reviewed", f"当前状态 {row.state} 不能批准（需为 reviewed）")
    if any(f.get("severity") == "blocking" for f in (row.findings or [])):
        raise SupplyError("blocking_findings", "存在阻断性风险，不能批准")
    _transition(row, "approved")
    row.approved_by = (approved_by or "user").strip()[:80]
    row.approved_at = utcnow()
    await db.flush()
    return view(row)


async def enable(db: AsyncSession, review_id: int, *, grant: dict | None = None,
                 actual_digest: str | None = None) -> dict:
    row = await _get(db, review_id)
    if row.state == "revoked":
        raise SupplyError("revoked", f"审核已撤销：{row.revoked_reason or 'revoked'}")
    if row.policy_version != POLICY_VERSION:
        raise SupplyError("review_stale", "安全审核规则已更新，请重新审核")
    if row.state != "approved":
        raise SupplyError("not_approved", f"当前状态 {row.state} 未批准启用")
    if grant is not None:
        tools = grant.get("tools")
        ops = grant.get("ops")
        if (tools is not None and row.kind not in tools and row.item_key not in tools) or (
                ops is not None and not set(ops) & {"install", "enable", "extension"}):
            raise SupplyError("grant_denied", "本次调用授权不包含启用该内容的范围", 403)
    if actual_digest is None:
        raise SupplyError("digest_unknown", "缺少安装工件摘要，拒绝启用；当前元数据审核不是验签")
    if actual_digest != row.artifact_digest:
        # Installed artifact differs from the reviewed one: invalidate immediately.
        row.state = "revoked"
        row.revoked_reason = "digest_mismatch"
        row.updated_at = utcnow()
        await db.flush()
        raise SupplyError("digest_mismatch", "安装前摘要校验失败，审核结论已失效")
    _transition(row, "enabled")
    await db.flush()
    return view(row)


async def revoke(db: AsyncSession, review_id: int, reason: str = "revoked") -> dict:
    row = await _get(db, review_id)
    row.state = "revoked"
    row.revoked_reason = (reason or "revoked")[:200]
    row.updated_at = utcnow()
    await db.flush()
    return view(row)


async def check_enable(db: AsyncSession, item_key: str, *, grant: dict | None = None,
                       actual_digest: str | None = None) -> dict:
    """Gate called right before installing/updating/enabling third-party content."""
    row = await db.scalar(select(SupplyReview).where(SupplyReview.item_key == item_key))
    if row is None:
        return {"allowed": False, "code": "not_reviewed", "reason": "该内容尚未经过安全审核"}
    if row.state == "revoked":
        return {"allowed": False, "code": "revoked", "reason": f"审核已撤销：{row.revoked_reason}"}
    if row.state == "blocked":
        return {"allowed": False, "code": "blocked", "reason": "静态检查存在阻断风险"}
    if row.policy_version != POLICY_VERSION:
        return {"allowed": False, "code": "review_stale", "reason": "需要按现行规则重新审核"}
    if row.state not in ("approved", "enabled"):
        return {"allowed": False, "code": "not_approved", "reason": f"当前状态 {row.state} 尚未批准"}
    if actual_digest is not None and actual_digest != row.artifact_digest:
        row.state = "revoked"
        row.revoked_reason = "digest_mismatch"
        row.updated_at = utcnow()
        await db.flush()
        return {"allowed": False, "code": "digest_mismatch", "reason": "工件摘要与审核记录不一致，已撤销"}
    if grant is not None:
        tools = grant.get("tools")
        ops = grant.get("ops")
        if (tools is not None and row.kind not in tools and row.item_key not in tools) or (
                ops is not None and not set(ops) & {"install", "enable", "extension"}):
            return {"allowed": False, "code": "grant_denied", "reason": "本次授权不包含启用该内容的范围"}
    if actual_digest is None:
        return {"allowed": False, "code": "digest_unknown", "reason": "缺少工件摘要，无法核对"}
    return {"allowed": True, "code": "ok", "reason": "元数据审核及提交摘要匹配；此接口不执行工件验签",
            "metadataOnly": True, "review": view(row)}


async def list_reviews(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(SupplyReview).order_by(SupplyReview.id.desc()).limit(200))).scalars().all()
    return [view(r) for r in rows]
