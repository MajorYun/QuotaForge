"""Managed skill packs: install / import / export / update / rollback / uninstall,
file writes with version snapshots, version diff and enable scopes.

Layout on disk (all under ``QF_DATA_DIR``):

* ``skills/<key>/`` — live files of a managed skill
* ``skill_history/<key>/v<version>-<id>/`` — full snapshot of every recorded version
* ``tmp/`` — extraction / git clone scratch space (cleaned after use)

Honesty rules: bundled or user-directory skills (``impeccable`` etc.) are read-only; editing,
rollback and uninstall require a managed copy. Every operation is committed to SQLite and
important changes append a redacted security audit event.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Project, Role, SecurityAuditEvent, SkillRecord, SkillScope, SkillVersionRecord
from ..utils import new_id, utcnow
from . import capability as cap

MAX_FILES = 200
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 5_000_000
MAX_ZIP_BYTES = 10_000_000
MAX_DIFF_LINES = 800
_HISTORY_SKIP = {".git", "__pycache__", "node_modules"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _audit(db: AsyncSession, action: str, subject: str, detail: str, *, severity: str = "info", outcome: str = "ok") -> None:
    db.add(
        SecurityAuditEvent(
            kind="permission",
            severity=severity,
            actor="user",
            subject=subject[:160],
            action=action[:80],
            detail=detail[:2000],
            scope="global",
            outcome=outcome,
        )
    )


def slugify_key(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")[:48]
    return base or f"skill-{new_id()[:6]}"


def _validate_key(key: str) -> str:
    key = (key or "").strip().lower()
    if not cap.SKILL_KEY_RE.match(key):
        raise HTTPException(status_code=400, detail="技能 key 不合法：需为 1-64 位小写字母、数字、下划线或连字符")
    if key in {s["key"] for s in cap.SKILLS_REGISTRY}:
        raise HTTPException(status_code=409, detail=f"技能 key「{key}」与内置技能重名，请更换")
    return key


def _live_dir(key: str) -> Path:
    root = cap.managed_skills_root()
    return root / key


def _history_root() -> Path:
    return (get_settings().data_dir / "skill_history").resolve()


def _clean_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _parse_front_matter(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return out
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        if key in {"name", "description", "version", "license", "category", "summary"}:
            out[key] = val.strip().strip('"').strip("'")
    return out


def _read_meta(skill_dir: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    skill_json = skill_dir / "skill.json"
    if skill_json.is_file():
        try:
            raw = json.loads(skill_json.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                meta.update(raw)
        except (OSError, ValueError):
            pass
    md = skill_dir / "SKILL.md"
    if md.is_file():
        try:
            fm = _parse_front_matter(md.read_text(encoding="utf-8", errors="replace")[:8000])
            for key in ("name", "description", "version", "license", "category", "summary"):
                if fm.get(key) and not meta.get(key):
                    meta[key] = fm[key]
        except OSError:
            pass
    return meta


def _copy_tree(src: Path, dst: Path) -> tuple[int, int]:
    """Copy a skill folder with limits; returns (file_count, total_bytes). Raises HTTPException."""
    src = src.resolve()
    if not src.is_dir():
        raise HTTPException(status_code=400, detail=f"技能目录不存在：{src}")
    if not (src / "SKILL.md").is_file():
        raise HTTPException(status_code=400, detail="目录中没有 SKILL.md，无法作为技能包")
    files = 0
    total = 0
    _clean_dir(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in _HISTORY_SKIP or part.startswith(".") for part in rel.parts):
            continue
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise HTTPException(status_code=400, detail=f"文件 {rel.as_posix()} 超过 {MAX_FILE_BYTES} 字节上限")
        files += 1
        total += size
        if files > MAX_FILES:
            raise HTTPException(status_code=400, detail=f"技能文件数超过 {MAX_FILES} 个上限")
        if total > MAX_TOTAL_BYTES:
            raise HTTPException(status_code=400, detail=f"技能总大小超过 {MAX_TOTAL_BYTES} 字节上限")
        try:
            resolved = path.resolve()
            resolved.relative_to(src)
        except ValueError:
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolved, target)
    return files, total


def _extract_zip_root(data: bytes, dest: Path, *, skill: bool = True) -> Path:
    """Safely extract a zip into ``dest`` and return the folder containing SKILL.md."""
    if not data:
        raise HTTPException(status_code=400, detail="压缩包为空")
    if len(data) > MAX_ZIP_BYTES:
        raise HTTPException(status_code=400, detail=f"压缩包超过 {MAX_ZIP_BYTES} 字节上限")
    try:
        zf = zipfile.ZipFile(__import__("io").BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="不是有效的 zip 压缩包") from None
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES + 50:
            raise HTTPException(status_code=400, detail="压缩包内文件数量过多")
        total = sum(i.file_size for i in infos)
        if total > MAX_TOTAL_BYTES * 2:
            raise HTTPException(status_code=400, detail="压缩包解压后体积过大")
        dest.mkdir(parents=True, exist_ok=True)
        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            if not parts or name.startswith("/") or ":" in name or any(p in ("..", ".") or p.endswith((" ", ".")) for p in parts):
                raise HTTPException(status_code=400, detail=f"压缩包包含不安全的路径：{info.filename}")
            if any(p.startswith(".") or p in _HISTORY_SKIP for p in parts):
                continue
            target = (dest.joinpath(*parts)).resolve()
            try:
                target.relative_to(dest.resolve())
            except ValueError:
                raise HTTPException(status_code=400, detail=f"压缩包路径越界：{info.filename}") from None
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    if not skill or (dest / "SKILL.md").is_file():
        return dest
    subdirs = [p.parent for p in dest.rglob("SKILL.md") if p.is_file()]
    if len(subdirs) == 1:
        return subdirs[0]
    if len(subdirs) > 1:
        raise HTTPException(status_code=400, detail="压缩包内包含多个 SKILL.md，无法确定技能根目录")
    raise HTTPException(status_code=400, detail="压缩包内没有 SKILL.md")


def _manifest(skill_dir: Path) -> dict[str, Any]:
    # list_skill_files resolves through the managed root; snapshot dirs live elsewhere, so
    # compute the listing directly from the given directory.
    out: list[dict[str, Any]] = []
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(skill_dir)
        if any(part.startswith(".") or part in _HISTORY_SKIP for part in rel.parts):
            continue
        if len(out) >= MAX_FILES:
            break
        try:
            resolved = path.resolve()
            resolved.relative_to(skill_dir)
            size = resolved.stat().st_size
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest() if size <= MAX_FILE_BYTES else ""
        except (OSError, ValueError):
            continue
        out.append({"path": rel.as_posix(), "kind": cap._file_kind(rel), "size": size, "sha256": digest})
    return {"files": out, "files_count": len(out), "total_bytes": sum(f["size"] for f in out)}


def _snapshot_dir(snapshot_dir: str | Path) -> Path:
    p = Path(snapshot_dir)
    return p if p.is_absolute() else (get_settings().data_dir / p)


def _record_snapshot(db: AsyncSession, record: SkillRecord, note: str) -> SkillVersionRecord:
    live = _live_dir(record.key)
    snap = _history_root() / record.key / f"v{record.version}-{new_id()[:8]}"
    _copy_tree(live, snap)
    manifest = {
        "name": record.name,
        "summary": record.summary,
        "category": record.category,
        "license": record.license,
        "dependencies": list(record.dependencies or []),
        "permissions": list(record.permissions or []),
        "files": _manifest(snap)["files"],
    }
    row = SkillVersionRecord(
        skill_key=record.key,
        version=record.version,
        note=note[:240],
        snapshot_dir=str(snap),
        manifest=manifest,
    )
    db.add(row)
    return row


def _record_dict(rec: SkillRecord) -> dict[str, Any]:
    return {
        "key": rec.key,
        "name": rec.name,
        "category": rec.category,
        "summary": rec.summary,
        "scenarios": list(rec.scenarios or []),
        "example": rec.example or "",
        "source": rec.source or "managed",
        "source_ref": rec.source_ref or f"托管技能 {rec.key}",
        "version": str(rec.version),
        "license": rec.license or "未声明",
        "dependencies": list(rec.dependencies or []),
        "permissions": list(rec.permissions or []),
        "platforms": list(rec.platforms or ["windows", "macos", "linux"]),
        "status": "installed",
        "enabled": True,
        "note": rec.note or "由 QuotaForge 托管安装（本机目录 / zip 导入 / Git 克隆），未经过第三方安全审核。",
        "managed": True,
        "writable": True,
        "current_version": rec.version,
    }


async def _get_record(db: AsyncSession, key: str, *, for_write: bool = False) -> SkillRecord:
    rec = (await db.execute(select(SkillRecord).where(SkillRecord.key == key))).scalar_one_or_none()
    if rec is not None:
        return rec
    if cap.managed_skill_dir(key) is not None or key in {s["key"] for s in cap.SKILLS_REGISTRY}:
        if for_write:
            raise HTTPException(
                status_code=403,
                detail="该技能来自仓库 / 用户目录（只读），请先「导出」后重新导入为托管技能，或安装新的托管技能后再编辑",
            )
        raise HTTPException(status_code=404, detail="技能不是托管技能，没有版本快照")
    raise HTTPException(status_code=404, detail="技能不存在")


async def list_managed(db: AsyncSession) -> list[dict[str, Any]]:
    rows = (await db.execute(select(SkillRecord).order_by(SkillRecord.id))).scalars().all()
    return [_record_dict(r) for r in rows if cap.managed_skill_dir(r.key) is not None]


# ---------------------------------------------------------------------------
# install / import / export / update / rollback / uninstall
# ---------------------------------------------------------------------------
async def install_from_dir(
    db: AsyncSession,
    src_dir: str | Path,
    *,
    key: str | None = None,
    name: str | None = None,
    category: str | None = None,
    summary: str | None = None,
    scenarios: list[str] | None = None,
    example: str | None = None,
    license: str | None = None,
    dependencies: list[str] | None = None,
    permissions: list[str] | None = None,
    note: str = "",
    source: str = "local_dir",
    source_ref: str = "",
    source_id: int | None = None,
    version_note: str = "安装",
) -> dict[str, Any]:
    src = Path(src_dir)
    meta = _read_meta(src) if src.is_dir() else {}
    raw_name = (name or str(meta.get("name") or "") or src.name).strip()
    skill_key = _validate_key(key or str(meta.get("key") or "") or slugify_key(raw_name or src.name))
    existing = (await db.execute(select(SkillRecord).where(SkillRecord.key == skill_key))).scalar_one_or_none()
    if existing is not None or cap.managed_skill_dir(skill_key) is not None:
        raise HTTPException(status_code=409, detail=f"托管技能「{skill_key}」已存在，请使用「更新」或更换 key")
    cats = {c["key"] for c in cap.SKILL_CATEGORIES}
    cat = category or str(meta.get("category") or "") or "development"
    if cat not in cats:
        cat = "development"
    record = SkillRecord(
        key=skill_key,
        name=raw_name[:160],
        category=cat,
        summary=(summary if summary is not None else str(meta.get("summary") or meta.get("description") or ""))[:4000],
        scenarios=list(scenarios if scenarios is not None else (meta.get("scenarios") if isinstance(meta.get("scenarios"), list) else []))[:20],
        example=(example if example is not None else str(meta.get("example") or ""))[:2000],
        source=source,
        source_ref=(source_ref or str(src))[:400],
        source_id=source_id,
        version=1,
        license=(license if license is not None else str(meta.get("license") or ""))[:80],
        dependencies=list(dependencies if dependencies is not None else (meta.get("dependencies") if isinstance(meta.get("dependencies"), list) else []))[:40],
        permissions=list(permissions if permissions is not None else (meta.get("permissions") if isinstance(meta.get("permissions"), list) else []))[:40],
        note=(note or "由 QuotaForge 托管安装，未经过第三方安全审核；请自行核对来源与脚本内容。")[:2000],
    )
    _copy_tree(src, _live_dir(skill_key))
    db.add(record)
    await db.flush()
    _record_snapshot(db, record, version_note)
    _audit(db, "skill.install", skill_key, f"安装托管技能 {raw_name}（来源：{source}）")
    await db.commit()
    await db.refresh(record)
    return _record_dict(record)


async def install_from_zip(db: AsyncSession, data: bytes, **kwargs: Any) -> dict[str, Any]:
    tmp_root = (get_settings().data_dir / "tmp").resolve()
    tmp = tmp_root / f"skill-zip-{new_id()}"
    try:
        root = _extract_zip_root(data, tmp)
        kwargs.setdefault("source", "zip_import")
        return await install_from_dir(db, root, **kwargs)
    finally:
        _clean_dir(tmp)


async def install_from_git(db: AsyncSession, url: str, ref: str | None = None, **kwargs: Any) -> dict[str, Any]:
    url = (url or "").strip()
    if not re.match(r"^(https?://|ssh://|git@|file://)", url):
        raise HTTPException(status_code=400, detail="仅支持 http(s)://、ssh://、git@ 或 file:// 形式的 Git 地址")
    tmp_root = (get_settings().data_dir / "tmp").resolve()
    tmp = tmp_root / f"skill-git-{new_id()}"
    try:
        args = ["git", "clone", "--depth", "1"]
        if ref:
            args += ["--branch", ref]
        args += [url, str(tmp)]
        proc = await asyncio.to_thread(subprocess.run, args, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout or "git clone 失败").strip().splitlines()[-1][:300]
            raise HTTPException(status_code=400, detail=f"无法克隆技能仓库：{msg}")
        kwargs.setdefault("source", "git")
        kwargs.setdefault("source_ref", f"{url}{' @ ' + ref if ref else ''}")
        return await install_from_dir(db, tmp, **kwargs)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=400, detail="克隆技能仓库超时") from None
    finally:
        _clean_dir(tmp)


def export_zip(db_key: str) -> tuple[bytes, str]:
    """Build a zip of the live skill directory plus ``skill-meta.json``."""
    skill_dir = cap.resolve_skill_dir(db_key)
    if skill_dir is None:
        raise HTTPException(status_code=404, detail="技能不存在或本机未安装")
    import io as _io

    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(skill_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(skill_dir)
            if any(part.startswith(".") or part in _HISTORY_SKIP for part in rel.parts):
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            zf.write(path, f"{db_key}/{rel.as_posix()}")
        meta = {"key": db_key, "exported_at": utcnow().isoformat()}
        zf.writestr(f"{db_key}/skill-meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return buf.getvalue(), f"{db_key}.zip"


async def _replace_live_dir(record: SkillRecord, src: Path) -> None:
    live = _live_dir(record.key)
    backup = live.parent / f".{record.key}.old-{new_id()[:6]}"
    try:
        if live.exists():
            shutil.move(str(live), str(backup))
        _copy_tree(src, live)
    except Exception:
        _clean_dir(live)
        if backup.exists():
            shutil.move(str(backup), str(live))
        raise
    finally:
        _clean_dir(backup)


async def update_from_dir(db: AsyncSession, key: str, src_dir: str | Path, *, note: str = "更新技能") -> dict[str, Any]:
    record = await _get_record(db, key, for_write=True)
    src = Path(src_dir)
    meta = _read_meta(src)
    await _replace_live_dir(record, src)
    record.version += 1
    if meta.get("name"):
        record.name = str(meta["name"])[:160]
    if isinstance(meta.get("dependencies"), list):
        record.dependencies = list(meta["dependencies"])[:40]
    if isinstance(meta.get("permissions"), list):
        record.permissions = list(meta["permissions"])[:40]
    _record_snapshot(db, record, note)
    _audit(db, "skill.update", key, f"更新托管技能到 v{record.version}")
    await db.commit()
    await db.refresh(record)
    return _record_dict(record)


async def update_from_zip(db: AsyncSession, key: str, data: bytes, *, note: str = "上传新版本") -> dict[str, Any]:
    tmp = (get_settings().data_dir / "tmp").resolve() / f"skill-update-{new_id()}"
    try:
        root = _extract_zip_root(data, tmp)
        return await update_from_dir(db, key, root, note=note)
    finally:
        _clean_dir(tmp)


async def rollback(db: AsyncSession, key: str, to_version: int) -> dict[str, Any]:
    record = await _get_record(db, key, for_write=True)
    row = (
        await db.execute(
            select(SkillVersionRecord).where(
                SkillVersionRecord.skill_key == key, SkillVersionRecord.version == to_version
            )
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"未找到版本 v{to_version} 的快照")
    snap = _snapshot_dir(row.snapshot_dir)
    if not snap.is_dir() or not (snap / "SKILL.md").is_file():
        raise HTTPException(status_code=400, detail="历史快照文件缺失，无法回滚")
    await _replace_live_dir(record, snap)
    record.version += 1
    manifest = row.manifest or {}
    if isinstance(manifest.get("dependencies"), list):
        record.dependencies = list(manifest["dependencies"])
    if isinstance(manifest.get("permissions"), list):
        record.permissions = list(manifest["permissions"])
    _record_snapshot(db, record, f"回滚到 v{to_version}")
    _audit(db, "skill.rollback", key, f"回滚托管技能到 v{to_version}（记录为 v{record.version}）", severity="warn")
    await db.commit()
    await db.refresh(record)
    return _record_dict(record)


async def uninstall(db: AsyncSession, key: str) -> dict[str, Any]:
    record = await _get_record(db, key, for_write=True)
    _clean_dir(_live_dir(key))
    for row in (
        await db.execute(select(SkillVersionRecord).where(SkillVersionRecord.skill_key == key))
    ).scalars().all():
        await db.delete(row)
    scope = (await db.execute(select(SkillScope).where(SkillScope.skill_key == key))).scalar_one_or_none()
    if scope is not None:
        await db.delete(scope)
    roles = (await db.execute(select(Role))).scalars().all()
    token = f"skill:{key}"
    for role in roles:
        tools = list(role.allowed_tools or [])
        if token in tools:
            role.allowed_tools = [t for t in tools if t != token]
    await db.delete(record)
    _audit(db, "skill.uninstall", key, "卸载托管技能并移除专家 allowed_tools 中的 skill 绑定", severity="warn")
    await db.commit()
    _clean_dir(_history_root() / key)
    return {"uninstalled": True, "skill_key": key}


# ---------------------------------------------------------------------------
# file writes / versions / diff
# ---------------------------------------------------------------------------
async def write_file(
    db: AsyncSession, key: str, path: str, content: str, expected_sha256: str | None = None
) -> dict[str, Any]:
    record = await _get_record(db, key, for_write=True)
    live = _live_dir(key)
    clean = (path or "SKILL.md").replace("\\", "/").strip()
    if not clean or clean.startswith("/") or "\x00" in clean:
        raise HTTPException(status_code=400, detail="文件路径不合法")
    if any(p in ("..", ".") for p in clean.split("/")) or any(p.startswith(".") or p in _HISTORY_SKIP for p in clean.split("/")):
        raise HTTPException(status_code=400, detail="文件路径不合法（禁止隐藏目录与上跳路径）")
    target = (live / clean).resolve()
    try:
        target.relative_to(live.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="文件路径越出技能目录") from None
    raw = (content or "").encode("utf-8")
    if len(raw) > MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail=f"文件超过 {MAX_FILE_BYTES} 字节上限")
    current_sha: str | None = None
    if target.is_file():
        current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if expected_sha256 and expected_sha256 != current_sha:
            raise HTTPException(status_code=409, detail="文件已被修改（sha256 不一致），请重新读取后再保存")
    elif expected_sha256:
        raise HTTPException(status_code=409, detail="文件不存在（可能已被删除），请重新读取后再保存")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    record.version += 1
    _record_snapshot(db, record, f"写入 {clean}")
    _audit(db, "skill.write", key, f"写入技能文件 {clean}（v{record.version}）")
    await db.commit()
    await db.refresh(record)
    return {
        "saved": True,
        "path": clean,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "version": record.version,
    }


async def list_versions(db: AsyncSession, key: str) -> dict[str, Any]:
    rec = (await db.execute(select(SkillRecord).where(SkillRecord.key == key))).scalar_one_or_none()
    if rec is None:
        if cap.resolve_skill_dir(key) is None and key not in {s["key"] for s in cap.SKILLS_REGISTRY}:
            raise HTTPException(status_code=404, detail="技能不存在")
        return {
            "skill_key": key,
            "managed": False,
            "current_version": None,
            "versions": [],
            "note": "内置 / 用户目录技能为只读，没有版本快照；安装为托管技能后才会记录版本。",
        }
    rows = (
        await db.execute(
            select(SkillVersionRecord)
            .where(SkillVersionRecord.skill_key == key)
            .order_by(SkillVersionRecord.id.desc())
        )
    ).scalars().all()
    return {
        "skill_key": key,
        "managed": True,
        "current_version": rec.version,
        "versions": [
            {
                "version": r.version,
                "note": r.note,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "files_count": len((r.manifest or {}).get("files", [])),
                "total_bytes": sum(f.get("size", 0) for f in (r.manifest or {}).get("files", [])),
            }
            for r in rows
        ],
    }


def _text_lines(path: Path) -> list[str] | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    try:
        return raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None


def _file_map(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part.startswith(".") or part in _HISTORY_SKIP for part in rel.parts):
            continue
        out[rel.as_posix()] = p
    return out


async def diff_versions(db: AsyncSession, key: str, from_version: int, to_version: int) -> dict[str, Any]:
    await _get_record(db, key)  # raises 404/403 for unknown or read-only static skills
    rows = (
        await db.execute(select(SkillVersionRecord).where(SkillVersionRecord.skill_key == key))
    ).scalars().all()
    by_version = {r.version: r for r in rows}
    a = by_version.get(from_version)
    b = by_version.get(to_version)
    if a is None or b is None:
        raise HTTPException(status_code=404, detail="指定的版本快照不存在")
    dir_a, dir_b = _snapshot_dir(a.snapshot_dir), _snapshot_dir(b.snapshot_dir)
    if not dir_a.is_dir() or not dir_b.is_dir():
        raise HTTPException(status_code=400, detail="版本快照文件缺失")
    map_a, map_b = _file_map(dir_a), _file_map(dir_b)
    code_diff: list[dict[str, Any]] = []
    budget = MAX_DIFF_LINES
    total_added = total_removed = 0
    for path in sorted(set(map_a) | set(map_b)):
        pa, pb = map_a.get(path), map_b.get(path)
        if pa is not None and pb is not None and pa.read_bytes() == pb.read_bytes():
            continue
        status = "added" if pa is None else "removed" if pb is None else "changed"
        la = _text_lines(pa) if pa is not None else []
        lb = _text_lines(pb) if pb is not None else []
        entry: dict[str, Any] = {"path": path, "status": status, "binary": la is None or lb is None, "added": 0, "removed": 0, "lines": []}
        if la is not None and lb is not None:
            sm = difflib.SequenceMatcher(a=la, b=lb, autojunk=False)
            lines: list[dict[str, str]] = []
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == "equal":
                    continue
                for text in la[i1:i2]:
                    entry["removed"] += 1
                    if budget > 0:
                        lines.append({"type": "del", "text": text})
                        budget -= 1
                for text in lb[j1:j2]:
                    entry["added"] += 1
                    if budget > 0:
                        lines.append({"type": "add", "text": text})
                        budget -= 1
            entry["lines"] = lines[:400]
        total_added += entry["added"]
        total_removed += entry["removed"]
        code_diff.append(entry)

    def _diff_lists(key_name: str) -> dict[str, list[str]]:
        before = set((a.manifest or {}).get(key_name, []) or [])
        after = set((b.manifest or {}).get(key_name, []) or [])
        return {"added": sorted(after - before), "removed": sorted(before - after)}

    return {
        "skill_key": key,
        "from_version": from_version,
        "to_version": to_version,
        "summary": {"files_changed": len(code_diff), "lines_added": total_added, "lines_removed": total_removed},
        "code_diff": code_diff,
        "dependency_diff": _diff_lists("dependencies"),
        "permission_diff": _diff_lists("permissions"),
        "note": "按版本快照逐文件比较；相同文件不列出，行数差异超过上限时截断。",
    }


# ---------------------------------------------------------------------------
# enable scope + expert-skill binding
# ---------------------------------------------------------------------------
def _skill_exists(key: str, managed: set[str]) -> bool:
    return key in managed or key in {s["key"] for s in cap.SKILLS_REGISTRY} or cap.managed_skill_dir(key) is not None


async def get_scope(db: AsyncSession, key: str) -> dict[str, Any]:
    managed = set((await db.execute(select(SkillRecord.key))).scalars().all())
    if not _skill_exists(key, managed):
        raise HTTPException(status_code=404, detail="技能不存在")
    row = (await db.execute(select(SkillScope).where(SkillScope.skill_key == key))).scalar_one_or_none()
    roles = (await db.execute(select(Role))).scalars().all()
    token = f"skill:{key}"
    bound_experts = [r.id for r in roles if token in (r.allowed_tools or [])]
    return {
        "skill_key": key,
        "expert_ids": list(row.expert_ids or []) if row else bound_experts,
        "project_ids": list(row.project_ids or []) if row else [],
        "effective_expert_ids": bound_experts,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


async def set_scope(db: AsyncSession, key: str, expert_ids: list[int], project_ids: list[int]) -> dict[str, Any]:
    managed = set((await db.execute(select(SkillRecord.key))).scalars().all())
    if not _skill_exists(key, managed):
        raise HTTPException(status_code=404, detail="技能不存在")
    experts = sorted({int(i) for i in expert_ids})
    projects = sorted({int(i) for i in project_ids})
    roles = (await db.execute(select(Role))).scalars().all()
    role_ids = {r.id for r in roles}
    missing = [i for i in experts if i not in role_ids]
    if missing:
        raise HTTPException(status_code=400, detail=f"专家（角色）不存在：{missing}")
    project_rows = (await db.execute(select(Project.id).where(Project.id.in_(projects)))) .scalars().all() if projects else []
    missing_p = [i for i in projects if i not in set(project_rows)]
    if missing_p:
        raise HTTPException(status_code=400, detail=f"项目不存在：{missing_p}")
    token = f"skill:{key}"
    changed = 0
    for role in roles:
        tools = list(role.allowed_tools or [])
        want = role.id in experts
        has = token in tools
        if want and not has:
            tools.append(token)
            role.allowed_tools = tools
            changed += 1
        elif not want and has:
            role.allowed_tools = [t for t in tools if t != token]
            changed += 1
    row = (await db.execute(select(SkillScope).where(SkillScope.skill_key == key))).scalar_one_or_none()
    if row is None:
        row = SkillScope(skill_key=key, expert_ids=experts, project_ids=projects)
        db.add(row)
    else:
        row.expert_ids = experts
        row.project_ids = projects
    _audit(db, "skill.scope", key, f"设置启用范围：专家 {experts}，项目 {projects}（角色 allowed_tools 变更 {changed} 个）")
    await db.commit()
    return await get_scope(db, key)


async def bind_expert_skills(db: AsyncSession, expert_id: str, skills: list[str]) -> dict[str, Any]:
    if not expert_id.startswith("role-"):
        raise HTTPException(status_code=400, detail="内置模板不能直接绑定；请复制为自定义专家或在 AI 团队中创建角色")
    try:
        role_id = int(expert_id.split("-", 1)[1])
    except ValueError:
        raise HTTPException(status_code=400, detail="专家标识不合法") from None
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="专家不存在")
    managed = set((await db.execute(select(SkillRecord.key))).scalars().all())
    wanted: list[str] = []
    for key in skills:
        k = str(key).strip()
        if not k:
            continue
        if not _skill_exists(k, managed):
            raise HTTPException(status_code=400, detail=f"技能不存在：{k}")
        if k not in wanted:
            wanted.append(k)
    tokens = [f"skill:{k}" for k in wanted]
    tools = [t for t in (role.allowed_tools or []) if not (isinstance(t, str) and t.startswith("skill:"))]
    role.allowed_tools = tools + tokens
    _audit(db, "expert.skills", f"role-{role_id}", f"绑定技能：{', '.join(wanted) or '（无）'}")
    await db.commit()
    await db.refresh(role)
    return {"expert_id": expert_id, "skills": wanted, "allowed_tools": list(role.allowed_tools or [])}
