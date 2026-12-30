"""Security audit records: trusted sources, permission entries and audit log.

This module is a *record* layer, not a policy engine: the backend enforces the
real boundaries (command guard, path allow-list, secret store, approval flow).
The rows here make those decisions visible and auditable to the user.

No fabricated security claims:

* A source is only ``trusted_builtin`` when it is the repository itself.
* Signature/checksum columns stay ``None``/``unknown`` when no signing pipeline
  exists; the UI shows "未核验" instead of a green check.
* ``scan_state`` is about local static checks that actually ran. A passing scan
  is never described as "safe".
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MCPServer, SecurityApproval, SecurityAuditEvent, TrustedSource, TrustedSourceVersion
from ..secrets_store import redact
from ..utils import iso, utcnow
from . import capability as cap
from . import policy

SOURCE_STATES: dict[str, str] = {
    "trusted_builtin": "内置可信（本仓库自带，随代码一起提交与审核）",
    "reviewed": "已审核（人工或自动化审核通过，可启用）",
    "pending": "待审核（尚未完成审核，不可启用）",
    "disabled": "已禁用（被用户或管理员停用）",
    "risk": "风险发现（存在未解决的权限或行为风险）",
    "unknown": "来源未知（无法确认发布者与完整性）",
}

REVIEW_STATES = ("trusted_builtin", "reviewed", "pending", "disabled", "risk", "unknown")


def _iso(dt: Any) -> str | None:
    return iso(dt) if dt is not None else None


def _source_dict(row: TrustedSource) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "url": row.url,
        "publisher": row.publisher,
        "version": row.version,
        "commit": row.commit,
        "checksum": row.checksum,
        "signature": row.signature,
        "signature_state": row.signature_state,
        "review_state": row.review_state,
        "reviewed_at": _iso(row.reviewed_at),
        "note": redact(row.note or ""),
        "dependencies": list(row.dependencies or []),
        "permissions": list(row.permissions or []),
        "locked": bool(row.locked),
        "pinned_version": row.pinned_version,
        "scan_state": row.scan_state,
        "scan_detail": redact(row.scan_detail or ""),
        "updated_at": _iso(row.updated_at),
    }


def _event_dict(row: SecurityAuditEvent) -> dict[str, Any]:
    return {
        "id": row.id,
        "at": _iso(row.created_at),
        "kind": row.kind,
        "severity": row.severity,
        "actor": row.actor,
        "subject": row.subject,
        "action": row.action,
        "detail": redact(row.detail or ""),
        "scope": row.scope,
        "outcome": row.outcome,
        "extra": redact(row.extra or ""),
    }


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="extension", max_length=40)
    url: str = Field(default="", max_length=500)
    publisher: str = Field(default="", max_length=120)
    version: str = Field(default="", max_length=80)
    commit: str = Field(default="", max_length=80)
    checksum: str = Field(default="", max_length=160)
    signature: str = Field(default="", max_length=240)
    review_state: str = Field(default="pending", max_length=30)
    note: str = Field(default="", max_length=2000)
    dependencies: list[str] = Field(default_factory=list, max_length=80)
    permissions: list[str] = Field(default_factory=list, max_length=80)
    locked: bool = False
    pinned_version: str = Field(default="", max_length=80)


class SourceUpdate(BaseModel):
    review_state: str | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=2000)
    locked: bool | None = None
    pinned_version: str | None = Field(default=None, max_length=80)
    scan_state: str | None = Field(default=None, max_length=30)
    scan_detail: str | None = Field(default=None, max_length=2000)
    permissions: list[str] | None = Field(default=None, max_length=80)
    # metadata fields (editable so version diff / rollback are meaningful)
    url: str | None = Field(default=None, max_length=500)
    publisher: str | None = Field(default=None, max_length=160)
    version: str | None = Field(default=None, max_length=80)
    commit: str | None = Field(default=None, max_length=80)
    checksum: str | None = Field(default=None, max_length=200)
    signature: str | None = Field(default=None, max_length=200)
    dependencies: list[str] | None = Field(default=None, max_length=80)


def _require_review_state(state: str) -> str:
    if state not in REVIEW_STATES:
        raise HTTPException(status_code=400, detail=f"未知的来源状态：{state}（可选：{' / '.join(REVIEW_STATES)}）")
    return state


async def security_overview(db: AsyncSession):
    """Aggregate panel: source states, permission entries, pending items, alerts."""
    sources = (await db.execute(select(TrustedSource).order_by(TrustedSource.id))).scalars().all()
    events = (await db.execute(
        select(SecurityAuditEvent).order_by(SecurityAuditEvent.id.desc()).limit(50)
    )).scalars().all()
    mcp_rows = (await db.execute(select(MCPServer))).scalars().all()

    state_counts = {s: 0 for s in REVIEW_STATES}
    for row in sources:
        state_counts[row.review_state] = state_counts.get(row.review_state, 0) + 1

    pending = [s for s in sources if s.review_state == "pending"]
    risky = [s for s in sources if s.review_state == "risk"]
    unknown = [s for s in sources if s.review_state == "unknown"]

    # An MCP server that is enabled but has never passed a handshake is a real
    # "not yet verified" risk, not a hidden detail.
    unverified_mcp = [m for m in mcp_rows if m.enabled and m.status != "connected"]
    disabled_mcp = [m for m in mcp_rows if not m.enabled]

    approvals = (await db.execute(
        select(SecurityApproval).order_by(SecurityApproval.id.desc()).limit(200)
    )).scalars().all()
    now = utcnow()
    approval_views = [_approval_dict(a, now) for a in approvals]
    pending_approvals = [a for a in approval_views if a["state"] == "pending"]

    return {
        "state_counts": state_counts,
        "source_count": len(sources),
        "pending_count": len(pending),
        "risk_count": len(risky),
        "unknown_count": len(unknown),
        "sources": [_source_dict(s) for s in sources],
        "pending_sources": [_source_dict(s) for s in pending],
        "risk_sources": [_source_dict(s) for s in risky],
        "mcp_unverified": [
            {"id": m.id, "name": m.name, "label": m.label, "status": m.status,
             "status_detail": redact(m.status_detail or "")}
            for m in unverified_mcp
        ],
        "mcp_disabled": [
            {"id": m.id, "name": m.name, "label": m.label, "status": m.status}
            for m in disabled_mcp
        ],
        "approval_counts": {
            state: sum(1 for a in approval_views if a["state"] == state)
            for state in policy.APPROVAL_STATES
        },
        "pending_approvals": pending_approvals[:20],
        "recent_events": [_event_dict(e) for e in events],
        "review_states": SOURCE_STATES,
        "honesty": {
            "signature": "远程 ZIP 安装校验 SHA-256；仅 verified 表示已通过本机信任公钥的 Ed25519 签名验证。未核验不代表安全或已签名。",
            "scan": "本地扫描只覆盖可枚举的静态检查，扫描通过不等于绝对安全。",
            "trust_basis": "不以下载量、星标或第三方安全徽章作为可信依据。",
        },
    }


async def list_sources(db: AsyncSession):
    rows = (await db.execute(select(TrustedSource).order_by(TrustedSource.id))).scalars().all()
    return {"sources": [_source_dict(s) for s in rows], "states": SOURCE_STATES}



# ---------------------------------------------------------------------------
# Source metadata version snapshots (diff / rollback / file inventory)
# ---------------------------------------------------------------------------
_SOURCE_SNAPSHOT_FIELDS = (
    "name", "kind", "url", "publisher", "version", "commit", "checksum", "signature",
    "signature_state", "review_state", "locked", "pinned_version", "note",
    "dependencies", "permissions", "scan_state", "scan_detail",
)
# Rollback restores metadata only: review_state / locked / reviewed_at stay as they are so a
# rollback can never silently re-trust a disabled or risky source.
_ROLLBACK_FIELDS = (
    "url", "publisher", "version", "commit", "checksum", "signature", "pinned_version",
    "note", "dependencies", "permissions", "scan_state", "scan_detail",
)


def source_snapshot(row: TrustedSource) -> dict[str, Any]:
    snap: dict[str, Any] = {}
    for key in _SOURCE_SNAPSHOT_FIELDS:
        val = getattr(row, key, None)
        snap[key] = list(val) if isinstance(val, (list, tuple)) else val
    return snap


async def record_source_version(db: AsyncSession, row: TrustedSource, note: str = "更新来源") -> int:
    last = (
        await db.execute(
            select(TrustedSourceVersion)
            .where(TrustedSourceVersion.source_id == row.id)
            .order_by(TrustedSourceVersion.version.desc())
        )
    ).scalars().first()
    if last:
        changed = any(last.snapshot.get(k) != getattr(row, k) for k in (
            "url", "publisher", "version", "commit", "checksum", "signature", "dependencies", "permissions"
        ))
        if changed:
            row.signature_state = "unknown"
        if changed and row.review_state in policy.SOURCE_ENABLE_ALLOWED:
            row.review_state = "pending"
            row.reviewed_at = None
        if changed or last.snapshot.get("review_state") != row.review_state:
            grants = await db.scalars(select(SecurityApproval).where(
                SecurityApproval.action == "source.enable", SecurityApproval.target == row.name,
                SecurityApproval.state.in_(["approved", "pending"])))
            for grant in grants:
                grant.state = "expired"
    version = (last.version if last is not None else 0) + 1
    db.add(TrustedSourceVersion(source_id=row.id, version=version, note=note[:240], snapshot=source_snapshot(row)))
    return version


async def _source_or_404(db: AsyncSession, source_id: int) -> TrustedSource:
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    return row


async def list_source_versions(db: AsyncSession, source_id: int) -> dict[str, Any]:
    await _source_or_404(db, source_id)
    rows = (
        await db.execute(
            select(TrustedSourceVersion)
            .where(TrustedSourceVersion.source_id == source_id)
            .order_by(TrustedSourceVersion.version.desc())
        )
    ).scalars().all()
    return {
        "source_id": source_id,
        "current_version": rows[0].version if rows else 0,
        "versions": [
            {"version": r.version, "note": r.note, "created_at": iso(r.created_at), "snapshot": r.snapshot or {}}
            for r in rows
        ],
    }


def _line_diff(before: str, after: str, budget: int = 120) -> list[dict[str, str]]:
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


async def diff_source_versions(db: AsyncSession, source_id: int, from_version: int, to_version: int) -> dict[str, Any]:
    await _source_or_404(db, source_id)
    rows = (
        await db.execute(select(TrustedSourceVersion).where(TrustedSourceVersion.source_id == source_id))
    ).scalars().all()
    by_v = {r.version: r for r in rows}
    a, b = by_v.get(from_version), by_v.get(to_version)
    if a is None or b is None:
        raise HTTPException(status_code=404, detail="指定的版本快照不存在")
    sa, sb = dict(a.snapshot or {}), dict(b.snapshot or {})
    labels = {
        "url": "来源仓库 / 地址", "publisher": "发布者", "version": "版本", "commit": "Commit",
        "checksum": "校验值", "signature": "签名", "pinned_version": "版本锁定", "note": "备注",
        "review_state": "审核状态", "locked": "锁定状态", "scan_state": "扫描状态", "scan_detail": "扫描详情",
        "kind": "类型", "name": "名称",
    }
    code_diff: list[dict[str, Any]] = []
    total_added = total_removed = 0
    for field, label in labels.items():
        before, after = sa.get(field), sb.get(field)
        if before == after:
            continue
        tb = before if isinstance(before, str) else str(before)
        ta = after if isinstance(after, str) else str(after)
        lines = _line_diff(tb, ta)
        added = sum(1 for l in lines if l["type"] == "add")
        removed = sum(1 for l in lines if l["type"] == "del")
        total_added += added
        total_removed += removed
        code_diff.append({"path": label, "field": field, "status": "changed", "added": added, "removed": removed, "lines": lines})

    def _list_diff(key: str) -> dict[str, list[str]]:
        before, after = set(sa.get(key) or []), set(sb.get(key) or [])
        return {"added": sorted(after - before), "removed": sorted(before - after)}

    return {
        "source_id": source_id,
        "from_version": from_version,
        "to_version": to_version,
        "summary": {"fields_changed": len(code_diff), "lines_added": total_added, "lines_removed": total_removed},
        "code_diff": code_diff,
        "dependency_diff": _list_diff("dependencies"),
        "permission_diff": _list_diff("permissions"),
        "note": "比较两次来源元数据快照：元数据差异、依赖变化与声明权限变化；不包含凭据（来源记录从不保存凭据）。",
    }


async def rollback_source(db: AsyncSession, source_id: int, to_version: int) -> dict[str, Any]:
    row = await _source_or_404(db, source_id)
    snap_row = (
        await db.execute(
            select(TrustedSourceVersion).where(
                TrustedSourceVersion.source_id == source_id, TrustedSourceVersion.version == to_version
            )
        )
    ).scalars().first()
    if snap_row is None:
        raise HTTPException(status_code=404, detail=f"未找到 v{to_version} 的来源版本快照")
    snap = dict(snap_row.snapshot or {})
    restored: list[str] = []
    for field in _ROLLBACK_FIELDS:
        if field in snap:
            setattr(row, field, list(snap[field]) if isinstance(snap[field], list) else snap[field])
            restored.append(field)
    db.add(SecurityAuditEvent(
        kind="source", severity="warn", actor="user", subject=row.name, action="source.rollback",
        detail=f"回滚元数据到 v{to_version}（{'、'.join(restored)}）；信任信息变化后需重新审核",
        scope="global", outcome="ok",
    ))
    await record_source_version(db, row, f"回滚到 v{to_version}")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def source_local_files(db: AsyncSession, source_id: int) -> dict[str, Any]:
    """List files for local-directory sources (or sources naming an installed skill directory)."""
    import hashlib
    from pathlib import Path

    row = await _source_or_404(db, source_id)
    local: Path | None = None
    url = (row.url or "").strip()
    if url.startswith("file://"):
        candidate = Path(url[7:])
        if candidate.is_dir():
            local = candidate.resolve()
    elif url and Path(url).is_dir():
        local = Path(url).resolve()
    if local is None and row.kind == "skill":
        name_key = (row.name or "").split("/")[-1].strip().lower()
        local = cap.resolve_skill_dir(name_key) or cap.resolve_skill_dir(row.name or "")
    if local is None:
        raise HTTPException(
            status_code=400,
            detail="该来源不是本机目录（也不是已安装的技能目录），后端无法列出文件清单；仅支持 file:// / 本机目录路径 / 已安装技能来源",
        )
    files: list[dict[str, Any]] = []
    base = local.resolve()
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        if any(part.startswith(".") or part in {"__pycache__", "node_modules", ".git"} for part in rel.parts):
            continue
        if len(files) >= 200:
            break
        try:
            size = path.stat().st_size
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if size <= 1_000_000 else ""
        except OSError:
            continue
        files.append({"path": rel.as_posix(), "kind": cap._file_kind(rel), "size": size, "sha256": digest})
    return {"source_id": source_id, "name": row.name, "root": str(base), "files": files, "total": len(files),
            "note": "仅列出本机目录内的真实文件元数据（上限 200 个）；不执行、不加载任何脚本。"}


async def create_source(payload: SourceCreate, db: AsyncSession):
    state = _require_review_state(payload.review_state)
    if state in policy.SOURCE_ENABLE_ALLOWED:
        raise HTTPException(status_code=400, detail="来源必须先登记再单独审核")
    existing = (await db.execute(select(TrustedSource).where(TrustedSource.name == payload.name.strip()))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="同名来源已存在")
    row = TrustedSource(
        name=payload.name.strip(), kind=payload.kind, url=payload.url, publisher=payload.publisher,
        version=payload.version, commit=payload.commit, checksum=payload.checksum,
        signature=payload.signature, signature_state="unknown",
        review_state=state, note=payload.note, dependencies=list(payload.dependencies),
        permissions=list(payload.permissions), locked=payload.locked,
        pinned_version=payload.pinned_version, scan_state="not_run",
    )
    db.add(row)
    await db.flush()
    db.add(SecurityAuditEvent(
        kind="source", severity="info", actor="user", subject=payload.name, action="source.create",
        detail=f"登记来源 {payload.name}（状态：{state}）", scope="global", outcome="ok",
    ))
    await record_source_version(db, row, "登记来源")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def update_source(source_id: int, payload: SourceUpdate, db: AsyncSession):
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    changed: list[str] = []
    if payload.review_state is not None:
        _require_review_state(payload.review_state)
        if payload.review_state in policy.SOURCE_ENABLE_ALLOWED:
            raise HTTPException(status_code=400, detail="请通过审核操作批准来源")
        row.review_state = payload.review_state
        changed.append(f"状态→{payload.review_state}")
    if payload.note is not None:
        row.note = payload.note
    for meta_field, meta_label in (
        ("url", "仓库地址"),
        ("publisher", "发布者"),
        ("version", "版本"),
        ("commit", "Commit"),
        ("checksum", "校验值"),
        ("signature", "签名"),
    ):
        val = getattr(payload, meta_field)
        if val is not None:
            setattr(row, meta_field, val.strip())
            changed.append(f"{meta_label}→{val.strip() or '无'}")
    if payload.dependencies is not None:
        row.dependencies = [str(d) for d in payload.dependencies][:80]
        changed.append("依赖更新")
    if payload.locked is not None:
        row.locked = payload.locked
        changed.append("已锁定" if payload.locked else "解锁")
    if payload.pinned_version is not None:
        row.pinned_version = payload.pinned_version
        changed.append(f"版本锁定→{payload.pinned_version or '无'}")
    if payload.scan_state is not None:
        row.scan_state = payload.scan_state
    if payload.scan_detail is not None:
        row.scan_detail = payload.scan_detail
    if payload.permissions is not None:
        row.permissions = list(payload.permissions)
        changed.append("权限更新")
    if "状态" in " ".join(changed):
        row.reviewed_at = utcnow()
    db.add(SecurityAuditEvent(
        kind="source", severity="warn" if payload.review_state in ("risk", "disabled") else "info",
        actor="user", subject=row.name, action="source.update",
        detail="；".join(changed) or "更新来源", scope="global", outcome="ok",
    ))
    await record_source_version(db, row, "更新来源")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def approve_source(source_id: int, db: AsyncSession):
    """Human approval: pending/unknown/risk -> reviewed (disabled must be unlocked first)."""
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    if row.review_state == "trusted_builtin":
        raise HTTPException(status_code=400, detail="内置可信来源无需再次审核")
    if row.review_state == "disabled":
        raise HTTPException(status_code=400, detail="来源已禁用并锁定，请先撤销停用并解除锁定后再审核")
    if row.review_state == "reviewed":
        raise HTTPException(status_code=400, detail="来源已是已审核状态，无需重复审核")
    row.review_state = "reviewed"
    row.reviewed_at = utcnow()
    db.add(SecurityAuditEvent(
        kind="source", severity="info", actor="user", subject=row.name, action="source.approve",
        detail="审核通过并标记为已审核", scope="global", outcome="ok",
    ))
    await record_source_version(db, row, "审核通过")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def quarantine_source(source_id: int, db: AsyncSession):
    """Quarantine: block enabling immediately, lock the source and keep the record as evidence."""
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    if row.review_state == "trusted_builtin":
        raise HTTPException(status_code=400, detail="内置可信来源不可隔离")
    row.review_state = "disabled"
    row.locked = True
    row.note = (row.note or "").strip()
    db.add(SecurityAuditEvent(
        kind="source", severity="danger", actor="user", subject=row.name, action="source.quarantine",
        detail="隔离处置：立即阻止启用并锁定来源，保留记录作为证据", scope="global", outcome="blocked",
    ))
    await record_source_version(db, row, "隔离处置")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def disable_source(source_id: int, db: AsyncSession):
    """Emergency stop: disable and lock so it cannot be re-enabled accidentally."""
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    row.review_state = "disabled"
    row.locked = True
    db.add(SecurityAuditEvent(
        kind="source", severity="warn", actor="user", subject=row.name, action="source.disable",
        detail="紧急停用并锁定", scope="global", outcome="ok",
    ))
    await record_source_version(db, row, "紧急停用")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


async def revoke_source_trust(source_id: int, db: AsyncSession):
    """Revoke trust: back to unknown and unlocked."""
    row = await db.get(TrustedSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="来源不存在")
    row.review_state = "unknown"
    row.locked = False
    db.add(SecurityAuditEvent(
        kind="source", severity="warn", actor="user", subject=row.name, action="source.revoke",
        detail="撤销信任，状态回到来源未知", scope="global", outcome="ok",
    ))
    await record_source_version(db, row, "撤销信任")
    await db.commit()
    await db.refresh(row)
    return _source_dict(row)


def _like_pattern(query: str) -> str:
    """Escape SQL LIKE wildcards so user input is matched literally."""
    escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _events_filters(kind: str | None, severity: str | None, query: str | None) -> list[Any]:
    """SQL WHERE conditions shared by the list, count and export queries."""
    conds: list[Any] = []
    if kind:
        conds.append(SecurityAuditEvent.kind == kind)
    if severity:
        conds.append(SecurityAuditEvent.severity == severity)
    if query:
        pattern = _like_pattern(query)
        conds.append(or_(
            func.lower(SecurityAuditEvent.subject).like(pattern, escape="\\"),
            func.lower(SecurityAuditEvent.action).like(pattern, escape="\\"),
            func.lower(SecurityAuditEvent.detail).like(pattern, escape="\\"),
        ))
    return conds


async def list_events(
    db: AsyncSession,
    kind: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    query: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    before_id: int | None = Query(default=None, ge=1),
):
    """Filtered audit log query. Filtering and paging happen in SQL (``id < before_id``)."""
    conds = _events_filters(kind, severity, query)
    total = int((await db.scalar(
        select(func.count()).select_from(SecurityAuditEvent).where(*conds)
    )) or 0)
    stmt = select(SecurityAuditEvent).where(*conds)
    if before_id is not None:
        stmt = stmt.where(SecurityAuditEvent.id < before_id)
    stmt = stmt.order_by(SecurityAuditEvent.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    out = [_event_dict(r) for r in rows]
    return {
        "events": out,
        "total": total,
        "has_more": has_more,
        "next_before_id": out[-1]["id"] if (has_more and out) else None,
    }


async def export_events(
    db: AsyncSession,
    kind: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    query: str | None = Query(default=None),
    limit: int = Query(default=1000, ge=1, le=5000),
):
    """Filtered export rows (already redacted by ``_event_dict``)."""
    conds = _events_filters(kind, severity, query)
    stmt = select(SecurityAuditEvent).where(*conds).order_by(SecurityAuditEvent.id.desc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [_event_dict(r) for r in rows]


EXPORT_COLUMNS = ("id", "at", "kind", "severity", "actor", "subject", "action", "detail", "scope", "outcome", "extra")


def _csv_safe(value: Any) -> str:
    """Neutralise spreadsheet formula injection for exported text cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def events_to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    for row in rows:
        writer.writerow([_csv_safe(row.get(col)) for col in EXPORT_COLUMNS])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Operation approvals (policy enforcement grants)
# ---------------------------------------------------------------------------
def _approval_dict(row: SecurityApproval, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    expired = row.expires_at is not None and row.expires_at < now
    state = "expired" if (row.state == "approved" and expired) else row.state
    return {
        "id": row.id,
        "action": row.action,
        "target": row.target,
        "scope": row.scope,
        "risk": row.risk,
        "requested_permission": row.requested_permission,
        "reason": redact(row.reason or ""),
        "state": state,
        "decided_by": row.decided_by,
        "decided_at": _iso(row.decided_at),
        "note": redact(row.note or ""),
        "expires_at": _iso(row.expires_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


class ApprovalCreate(BaseModel):
    action: str = Field(min_length=1, max_length=80)
    target: str = Field(default="", max_length=160)
    scope: str = Field(default="global", max_length=80)
    risk: str = Field(default="medium", max_length=20)
    requested_permission: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=2000)
    expires_at: datetime | None = None


class ApprovalDecide(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=2000)
    decided_by: str = Field(default="user", max_length=60)


async def list_approvals(
    db: AsyncSession,
    state: str | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    stmt = select(SecurityApproval).order_by(SecurityApproval.id.desc())
    if state:
        stmt = stmt.where(SecurityApproval.state == state)
    if action:
        stmt = stmt.where(SecurityApproval.action == action)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    now = utcnow()
    return {"approvals": [_approval_dict(r, now) for r in rows], "total": len(rows),
            "actions": list(policy.APPROVAL_ACTIONS), "states": list(policy.APPROVAL_STATES)}


async def create_approval(payload: ApprovalCreate, db: AsyncSession):
    action = payload.action.strip()
    if action not in policy.APPROVAL_ACTIONS:
        raise HTTPException(status_code=400,
                            detail=f"未知审批动作：{action}（可选：{' / '.join(policy.APPROVAL_ACTIONS)}）")
    risk = payload.risk.strip().lower()
    if risk not in policy.APPROVAL_RISKS:
        raise HTTPException(status_code=400,
                            detail=f"未知风险等级：{risk}（可选：{' / '.join(policy.APPROVAL_RISKS)}）")
    if not payload.target.strip():
        raise HTTPException(status_code=400, detail="必须填写审批目标（target），否则审批无法绑定到具体对象")
    if payload.expires_at is not None and payload.expires_at <= utcnow():
        raise HTTPException(status_code=400, detail="过期时间必须晚于当前时间")
    row = SecurityApproval(
        action=action, target=payload.target.strip(), scope=payload.scope.strip() or "global",
        risk=risk, requested_permission=payload.requested_permission.strip(),
        reason=payload.reason.strip(), state="pending", expires_at=payload.expires_at,
    )
    db.add(row)
    await db.flush()
    db.add(SecurityAuditEvent(
        kind="approval", severity="warn" if risk == "high" else "info", actor="user",
        subject=row.target, action="approval.request",
        detail=f"申请操作审批：{row.action}（目标：{row.target}，范围：{row.scope}，风险：{row.risk}）",
        scope=row.scope, outcome="ok",
    ))
    await db.commit()
    await db.refresh(row)
    return _approval_dict(row)


async def decide_approval(approval_id: int, payload: ApprovalDecide, db: AsyncSession):
    row = await db.get(SecurityApproval, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    if row.state != "pending":
        raise HTTPException(status_code=409, detail=f"审批已处理（当前状态：{row.state}），不能重复决策")
    if row.expires_at is not None and row.expires_at <= utcnow():
        row.state = "expired"
        await db.commit()
        raise HTTPException(status_code=409, detail="审批已过期，请重新发起申请")
    row.state = "approved" if payload.approved else "rejected"
    row.decided_by = payload.decided_by.strip() or "user"
    row.decided_at = utcnow()
    row.note = payload.note.strip()
    db.add(SecurityAuditEvent(
        kind="approval", severity="info" if payload.approved else "warn", actor=row.decided_by,
        subject=row.target,
        action="approval.approve" if payload.approved else "approval.reject",
        detail=(f"批准操作审批：{row.action}（目标：{row.target}）" if payload.approved
                else f"拒绝操作审批：{row.action}（目标：{row.target}）")
               + (f"；备注：{row.note}" if row.note else ""),
        scope=row.scope, outcome="ok" if payload.approved else "blocked",
    ))
    await db.commit()
    await db.refresh(row)
    return _approval_dict(row)


async def find_valid_approval(db: AsyncSession, action: str, target: str, scope: str = "global") -> SecurityApproval | None:
    """Newest approved, unexpired grant for the exact (action, target, scope)."""
    rows = (await db.execute(
        select(SecurityApproval)
        .where(SecurityApproval.action == action, SecurityApproval.target == target,
               SecurityApproval.state == "approved")
        .order_by(SecurityApproval.id.desc())
    )).scalars().all()
    now = utcnow()
    for row in rows:
        if policy.approval_matches(row, action, target, scope, now):
            return row
    return None


def _approval_from_raw(raw: Any) -> SecurityApproval | None:
    if raw is None:
        return None
    if isinstance(raw, SecurityApproval):
        return raw
    cols = [c.name for c in SecurityApproval.__table__.columns]
    values = raw[0] if (not isinstance(raw, SecurityApproval) and len(raw) == 1) else raw
    try:
        data = dict(zip(cols, values))
        return SecurityApproval(**{k: v for k, v in data.items() if k in cols})
    except Exception:
        return None


def find_valid_approval_sync(conn: Any, action: str, target: str, scope: str = "global") -> SecurityApproval | None:
    """Sync variant for engine-owned SQLAlchemy connections (``select`` only, fail-closed)."""
    if conn is None or not hasattr(conn, "execute"):
        return None
    try:
        rows = conn.execute(
            select(SecurityApproval)
            .where(SecurityApproval.action == action, SecurityApproval.target == target,
                   SecurityApproval.state == "approved")
            .order_by(SecurityApproval.id.desc())
        ).fetchall()
    except Exception:
        return None
    now = utcnow()
    for raw in rows:
        cand = _approval_from_raw(raw)
        if cand is not None and policy.approval_matches(cand, action, target, scope, now):
            return cand
    return None


class EventCreate(BaseModel):
    kind: str = Field(default="permission", max_length=40)
    severity: str = Field(default="info", max_length=20)
    actor: str = Field(default="user", max_length=60)
    subject: str = Field(default="", max_length=160)
    action: str = Field(min_length=1, max_length=80)
    detail: str = Field(default="", max_length=4000)
    scope: str = Field(default="global", max_length=80)
    outcome: str = Field(default="ok", max_length=20)


async def append_event(payload: EventCreate, db: AsyncSession):
    """Append an audit record. Sensitive values are redacted on write and read."""
    clean = EventCreate(
        kind=payload.kind, severity=payload.severity, actor=payload.actor,
        subject=payload.subject, action=payload.action, detail=redact(payload.detail),
        scope=payload.scope, outcome=payload.outcome,
    )
    row = SecurityAuditEvent(
        kind=clean.kind, severity=clean.severity, actor=clean.actor, subject=clean.subject,
        action=clean.action, detail=clean.detail, scope=clean.scope, outcome=clean.outcome,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _event_dict(row)


async def record_event(
    db: AsyncSession,
    *,
    kind: str = "permission",
    severity: str = "info",
    actor: str = "user",
    subject: str = "",
    action: str = "",
    detail: str = "",
    scope: str = "global",
    outcome: str = "ok",
) -> dict[str, Any]:
    """Append a redacted audit event and commit (shared helper for other modules)."""
    row = SecurityAuditEvent(
        kind=kind[:40],
        severity=severity[:20],
        actor=actor[:60],
        subject=subject[:160],
        action=action[:80],
        detail=redact(detail)[:2000],
        scope=scope[:80],
        outcome=outcome[:20],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _event_dict(row)
