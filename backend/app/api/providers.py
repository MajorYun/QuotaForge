"""Provider, model and account management endpoints."""
from __future__ import annotations

import re
import httpx
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..events import bus
from ..models import (Account, AppSetting, ModelRecord, Provider, QuotaBlock, QuotaSnapshot,
                      Role, Task, TaskRun, Team, UsageRecord)
from ..providers.base import CapabilityUnavailable
from ..providers.mock import MOCK_MODELS
from ..services import pool as pool_service
from ..providers.registry import PROVIDER_KINDS, build_adapter
from ..schemas import (
    AccountCreate,
    AccountUpdate,
    CredentialUpdate,
    ModelCreate,
    ProviderCreate,
    ProviderUpdate,
)
from ..secrets_store import SecretStore, SecretStoreError, mask_secret
from ..serializers import account_to_dict, model_to_dict, provider_to_dict
from ..services.usage_calc import compute_account_quota
from ..utils import clip, utcnow
from .deps import get_db

router = APIRouter(prefix="/api", tags=["providers"])

AUTH_MODES_BY_KIND = {
    "mock": {"none"},
    "codex": {"chatgpt_login", "api_key"},
    "workbuddy": {"cli_login"},
    "openai_compatible": {"api_key", "none"},
}
ACCOUNT_STATUSES = {"active", "unknown", "auth_expired", "quota_exceeded", "unavailable", "disabled"}


class AccountStatusUpdate(BaseModel):
    status: str
    detail: str = ""


async def _quota_for(db: AsyncSession, account: Account) -> dict:
    """Unified quota view: percentage windows / credits blocks + legacy summary."""
    from ..services import quota_service

    return await quota_service.quota_view(db, account)


async def _capabilities(provider: Provider) -> dict[str, str]:
    adapter = build_adapter(provider)
    return await adapter.get_capabilities()


# ---------------------------------------------------------------------------
# providers
# ---------------------------------------------------------------------------
@router.get("/providers/kinds")
async def provider_kinds():
    return {"kinds": PROVIDER_KINDS}


@router.get("/providers")
async def list_providers(db: AsyncSession = Depends(get_db)):
    providers = (await db.execute(select(Provider).order_by(Provider.id))).scalars().all()
    out = []
    for p in providers:
        if p.is_mock and not pool_service.mock_enabled():
            continue
        models = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == p.id)
                                   .order_by(ModelRecord.id))).scalars().all()
        count = await db.scalar(select(func.count(Account.id)).where(Account.provider_id == p.id))
        out.append(provider_to_dict(p, capabilities=await _capabilities(p),
                                    models=[model_to_dict(m) for m in models], account_count=int(count or 0)))
    return {"providers": out}


def _validate_api_config(cfg):
    base = str(cfg.get("base_url") or "").strip().rstrip("/")
    if base:
        try:
            url = httpx.URL(base)
        except httpx.InvalidURL:
            raise HTTPException(400, "无效 API 地址") from None
        if (not url.host or url.userinfo or url.query or url.fragment or "\\" in base
                or not (url.scheme == "https" or url.scheme == "http" and url.host in ("127.0.0.1", "::1"))):
            raise HTTPException(400, "仅支持 HTTPS 或本机回环地址，不可包含凭据、查询参数或片段")
    for key, upper in (("max_tokens", 8192), ("token_budget", 100000), ("timeout_seconds", 300)):
        if cfg.get(key) is not None and (type(cfg[key]) is not int or not 1 <= cfg[key] <= upper):
            raise HTTPException(400, f"{key} 应为 1 到 {upper} 的整数")
    if cfg.get("thinking") not in (None, "", "enabled", "disabled"):
        raise HTTPException(400, "无效思考模式")
    if cfg.get("workspace_tools") is True and not cfg.get("token_budget"):
        raise HTTPException(400, "启用文件工具前必须设置单次运行 token 预算")


def _reject_credentials(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if re.search("api.?key|password|secret|credential|authorization|access.?token|^token$", key, re.I):
                raise HTTPException(400, "密钥仅可通过账号凭据字段提交")
            _reject_credentials(child)
    elif isinstance(value, list):
        for child in value:
            _reject_credentials(child)
    elif isinstance(value, str) and re.search(r"(?i)\b(?:sk-[A-Za-z0-9_-]{10,}|bearer\s+\S+)", value):
        raise HTTPException(400, "配置中包含疑似密钥")


@router.post("/providers", status_code=201)
async def create_provider(payload: ProviderCreate, db: AsyncSession = Depends(get_db)):
    spec = next((k for k in PROVIDER_KINDS if k["kind"] == payload.kind), None)
    if spec is None:
        raise HTTPException(status_code=400, detail="不支持的平台类型")
    if payload.kind == "mock" and not pool_service.mock_enabled():
        raise HTTPException(status_code=403, detail="生产环境已禁用模拟平台；仅隔离测试显式注入")
    name = (payload.name or payload.kind).strip().lower().replace(" ", "-")
    if await db.scalar(select(Provider).where(Provider.name == name)) is not None:
        raise HTTPException(status_code=409, detail=f"平台标识 {name} 已存在")
    config = dict(spec["default_config"])
    config.update(payload.config or {})
    if payload.kind == "openai_compatible":
        _reject_credentials(config)
        _validate_api_config(config)
    provider = Provider(
        kind=payload.kind, name=name, display_name=payload.display_name or spec["display_name"],
        enabled=payload.enabled, is_mock=bool(spec["is_mock"]), config=config,
        status="available" if spec["is_mock"] else "unknown",
        status_detail="模拟平台已就绪" if spec["is_mock"] else "尚未检查连接",
    )
    db.add(provider)
    await db.flush()
    if payload.kind == "mock":
        for mi in MOCK_MODELS:
            db.add(ModelRecord(provider_id=provider.id, model_key=mi.model_key, display_name=mi.display_name,
                               context_window=mi.context_window, reasoning_levels=list(mi.reasoning_levels),
                               supports_tools=mi.supports_tools, capabilities=list(mi.capabilities),
                               available=True, source="builtin"))
    await db.commit()
    models = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == provider.id))).scalars().all()
    return provider_to_dict(provider, capabilities=await _capabilities(provider),
                            models=[model_to_dict(m) for m in models], account_count=0)


@router.get("/providers/{provider_id}")
async def get_provider(provider_id: int, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    models = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == p.id))).scalars().all()
    count = await db.scalar(select(func.count(Account.id)).where(Account.provider_id == p.id))
    return provider_to_dict(p, capabilities=await _capabilities(p),
                            models=[model_to_dict(m) for m in models], account_count=int(count or 0))


@router.patch("/providers/{provider_id}")
async def update_provider(provider_id: int, payload: ProviderUpdate, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    if payload.display_name is not None:
        p.display_name = payload.display_name
    if payload.enabled is not None:
        p.enabled = payload.enabled
    if payload.config is not None:
        cfg = dict(p.config or {})
        cfg.update(payload.config)
        if p.kind == "openai_compatible":
            _reject_credentials(cfg)
            _validate_api_config(cfg)
            if cfg.get("base_url") != (p.config or {}).get("base_url") and await db.scalar(
                select(Account.id).where(Account.provider_id == p.id, Account.credential_ref.is_not(None)).limit(1)
            ):
                raise HTTPException(409, "此平台已有密钥。修改地址前请先移除密钥，或创建新平台")
        p.config = cfg
    await db.commit()
    bus.publish("provider_update", {"provider_id": p.id})
    models = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == p.id))).scalars().all()
    count = await db.scalar(select(func.count(Account.id)).where(Account.provider_id == p.id))
    return provider_to_dict(p, capabilities=await _capabilities(p),
                            models=[model_to_dict(m) for m in models], account_count=int(count or 0))


@router.delete("/providers/{provider_id}")
async def delete_provider(provider_id: int, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    accounts = (await db.execute(select(Account).where(Account.provider_id == provider_id))).scalars().all()
    if p.is_mock and p.kind == "mock" and p.name == "mock":
        models = (await db.scalars(select(ModelRecord).where(ModelRecord.provider_id == p.id))).all()
        aids = [a.id for a in accounts]
        mids = [m.id for m in models]
        if (any(a.external_id != "mock-default" or a.credential_ref for a in accounts)
                or any(m.source != "builtin" for m in models)):
            raise HTTPException(409, "演示平台含自定义账号或模型，请先检查配置")
        dependencies = (
            (Role, (Role.provider_id == p.id) | Role.account_id.in_(aids) | Role.model_id.in_(mids)),
            (Task, Task.assigned_account_id.in_(aids) | Task.assigned_model_id.in_(mids)),
            (TaskRun, TaskRun.account_id.in_(aids) | TaskRun.model_id.in_(mids)),
            (UsageRecord, (UsageRecord.provider_id == p.id) | UsageRecord.account_id.in_(aids)
             | UsageRecord.model_id.in_(mids)),
            (QuotaBlock, QuotaBlock.account_id.in_(aids)),
            (QuotaSnapshot, (QuotaSnapshot.provider_id == p.id) | QuotaSnapshot.account_id.in_(aids)),
        )
        for table, condition in dependencies:
            if await db.scalar(select(table.id).where(condition).limit(1)) is not None:
                raise HTTPException(409, "演示平台仍有角色、任务或用量记录，已保留原数据")
        await db.merge(AppSetting(key="mock_seed_removed", value=True))
        for row in [*accounts, *models]:
            await db.delete(row)
        await db.flush()
    secrets = SecretStore()
    for acc in accounts:
        secrets.delete_secret(acc.credential_ref)
    await db.delete(p)
    await db.commit()
    bus.publish("provider_update", {"provider_id": provider_id, "deleted": True})
    return {"ok": True}


@router.post("/providers/{provider_id}/check")
async def check_provider(provider_id: int, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    account = await db.scalar(select(Account).where(Account.provider_id == provider_id).order_by(Account.id).limit(1))
    adapter = build_adapter(p, account)
    result = await adapter.check_connection()
    p.status = "available" if result.ok else result.status
    p.status_detail = clip(result.message, 500)
    await db.commit()
    bus.publish("provider_update", {"provider_id": p.id})
    return {"ok": result.ok, "status": result.status, "message": result.message, "details": result.details}


@router.post("/providers/{provider_id}/discover-models")
async def discover_models(provider_id: int, account_id: Optional[int] = Query(default=None),
                          db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    account = None
    if account_id is not None:
        account = await db.get(Account, account_id)
        if account is None or account.provider_id != p.id:
            raise HTTPException(status_code=400, detail="账号不属于该平台")
    else:
        account = await db.scalar(select(Account).where(Account.provider_id == p.id).order_by(Account.id).limit(1))
    adapter = build_adapter(p, account)
    try:
        found = await adapter.discover_models()
    except CapabilityUnavailable as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # ProviderError
        raise HTTPException(status_code=400, detail=f"获取模型列表失败：{exc}") from exc
    created = updated = 0
    for mi in found:
        existing = await db.scalar(select(ModelRecord).where(
            ModelRecord.provider_id == p.id, ModelRecord.model_key == mi.model_key))
        if existing is None:
            db.add(ModelRecord(provider_id=p.id, model_key=mi.model_key, display_name=mi.display_name,
                               context_window=mi.context_window, reasoning_levels=list(mi.reasoning_levels),
                               supports_tools=mi.supports_tools, capabilities=list(mi.capabilities),
                               available=mi.available, source=mi.source))
            created += 1
        else:
            before = existing.security_metadata()
            existing.display_name = mi.display_name
            existing.context_window = mi.context_window
            existing.reasoning_levels = list(mi.reasoning_levels)
            existing.supports_tools = mi.supports_tools
            existing.capabilities = list(mi.capabilities)
            existing.available = mi.available
            existing.source = mi.source
            if existing.security_metadata() != before:
                existing.discovered_at = utcnow()
            updated += 1
    await db.commit()
    bus.publish("provider_update", {"provider_id": p.id})
    rows = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == p.id)
                             .order_by(ModelRecord.id))).scalars().all()
    return {"created": created, "updated": updated, "models": [model_to_dict(m) for m in rows]}


@router.get("/providers/{provider_id}/models")
async def provider_models(provider_id: int, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == provider_id)
                             .order_by(ModelRecord.id))).scalars().all()
    return {"models": [model_to_dict(m) for m in rows]}


@router.post("/providers/{provider_id}/models", status_code=201)
async def add_model(provider_id: int, payload: ModelCreate, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    key = payload.model_key.strip()
    if p.kind == "openai_compatible":
        _reject_credentials(key)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,159}", key):
            raise HTTPException(400, "无效的模型 ID")
    if await db.scalar(select(ModelRecord).where(ModelRecord.provider_id == provider_id,
                                                 ModelRecord.model_key == key)) is not None:
        raise HTTPException(status_code=409, detail="该模型标识已存在")
    m = ModelRecord(provider_id=provider_id, model_key=key, display_name=payload.display_name or key,
                    context_window=payload.context_window, reasoning_levels=payload.reasoning_levels,
                    supports_tools=payload.supports_tools, capabilities=payload.capabilities,
                    available=payload.available, source="manual")
    db.add(m)
    await db.commit()
    return model_to_dict(m)


@router.patch("/models/{model_id}")
async def update_model(model_id: int, payload: dict, db: AsyncSession = Depends(get_db)):
    m = await db.get(ModelRecord, model_id)
    if m is None:
        raise HTTPException(status_code=404, detail="模型不存在")
    allowed = {"display_name", "available", "context_window", "capabilities", "supports_tools", "reasoning_levels"}
    before = m.security_metadata()
    for key, value in payload.items():
        if key in allowed:
            setattr(m, key, value)
    if m.security_metadata() != before:
        m.discovered_at = utcnow()
    await db.commit()
    return model_to_dict(m)


@router.delete("/models/{model_id}")
async def delete_model(model_id: int, db: AsyncSession = Depends(get_db)):
    m = await db.get(ModelRecord, model_id)
    if m is None:
        raise HTTPException(status_code=404, detail="模型不存在")
    await db.delete(m)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# accounts
# ---------------------------------------------------------------------------
def _validate_auth_mode(kind: str, auth_mode: str) -> None:
    allowed = AUTH_MODES_BY_KIND.get(kind)
    if allowed is None:
        raise HTTPException(status_code=400, detail="未知的平台类型")
    if auth_mode not in allowed:
        raise HTTPException(status_code=400,
                            detail=f"平台 {kind} 不支持认证方式 {auth_mode}，可选：{', '.join(sorted(allowed))}")


@router.get("/accounts")
async def list_accounts(db: AsyncSession = Depends(get_db)):
    accounts = (await db.execute(select(Account).order_by(Account.id))).scalars().all()
    out = []
    for a in accounts:
        p = await db.get(Provider, a.provider_id)
        if p and (p.is_mock or p.kind == "mock") and not pool_service.mock_enabled():
            continue
        out.append(account_to_dict(a, p, quota=await _quota_for(db, a)))
    return {"accounts": out}


@router.post("/accounts", status_code=201)
async def create_account(payload: AccountCreate, db: AsyncSession = Depends(get_db)):
    p = await db.get(Provider, payload.provider_id)
    if p is None or (p.is_mock and not pool_service.mock_enabled()):
        raise HTTPException(status_code=404, detail="平台不存在")
    _validate_auth_mode(p.kind, payload.auth_mode)
    if p.kind == "openai_compatible":
        _reject_credentials(payload.config)
    credential_ref = None
    if payload.credential:
        try:
            credential_ref = SecretStore().set_secret(payload.credential)
        except SecretStoreError as exc:
            raise HTTPException(status_code=400, detail=f"凭据保存失败：{exc}") from exc
    elif payload.auth_mode == "api_key":
        raise HTTPException(status_code=400, detail="API Key 认证方式必须提供凭据（仅保存到系统安全存储，不写入数据库）")
    status = "active" if p.kind == "mock" else "unknown"
    detail = ("Mock 模拟账号：额度与用量均为模拟数据" if p.kind == "mock"
              else "已创建，尚未检查连接；请点击「检查连接」验证授权")
    account = Account(
        provider_id=p.id, label=payload.label.strip(), external_id=payload.external_id.strip(),
        auth_mode=payload.auth_mode, credential_ref=credential_ref, status=status, status_detail=detail,
        quota_type=payload.quota_type, quota_unit=payload.quota_unit, quota_limit=payload.quota_limit,
        quota_used_manual=payload.quota_used_manual,
        quota_source="simulated" if p.kind == "mock" else ("manual" if payload.quota_limit is not None else "unknown"),
        quota_updated_at=utcnow(), max_concurrency=payload.max_concurrency, config=payload.config or {},
    )
    db.add(account)
    await db.commit()
    bus.publish("account_update", {"account_id": account.id})
    return account_to_dict(account, p, quota=await _quota_for(db, account))


@router.patch("/accounts/{account_id}")
async def update_account(account_id: int, payload: AccountUpdate, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    fields = payload.model_dump(exclude_unset=True)
    credential = fields.pop("credential", None)
    old_ref = account.credential_ref
    if p.kind == "openai_compatible":
        _reject_credentials(fields.get("config"))
    if "auth_mode" in fields and fields["auth_mode"] is not None:
        _validate_auth_mode(p.kind, fields["auth_mode"])
    if credential:
        try:
            account.credential_ref = SecretStore().set_secret(credential)
        except SecretStoreError as exc:
            raise HTTPException(status_code=400, detail=f"凭据保存失败：{exc}") from exc
        account.status = "unknown"
        account.status_detail = "凭据已更新，请检查连接"
    quota_fields = {"quota_limit", "quota_used_manual", "quota_unit", "quota_type"}
    if quota_fields & set(fields.keys()):
        for key in quota_fields & set(fields.keys()):
            setattr(account, key, fields[key])
        account.quota_source = fields.get("quota_source") or "manual"
        account.quota_updated_at = utcnow()
        quota = await _quota_for(db, account)
        if account.status == "quota_exceeded" and quota["remaining"] is not None and quota["remaining"] > 0:
            account.status = "active"
            account.status_detail = "额度已补充，可恢复额度不足的任务"
    for key in ("label", "external_id", "quota_source", "max_concurrency", "config"):
        if key in fields and fields[key] is not None:
            setattr(account, key, fields[key])
    await db.commit()
    if credential and old_ref and old_ref != account.credential_ref:
        SecretStore().delete_secret(old_ref)
    bus.publish("account_update", {"account_id": account.id})
    return account_to_dict(account, p, quota=await _quota_for(db, account))


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    SecretStore().delete_secret(account.credential_ref)
    roles = (await db.execute(select(Role).where(Role.account_id == account_id))).scalars().all()
    for r in roles:
        r.account_id = None
        r.model_id = None
    await db.delete(account)
    await db.commit()
    bus.publish("account_update", {"account_id": account_id, "deleted": True})
    return {"ok": True}


@router.post("/accounts/{account_id}/credential")
async def set_credential(account_id: int, payload: CredentialUpdate, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    store = SecretStore()
    old_ref = account.credential_ref
    try:
        account.credential_ref = store.set_secret(payload.credential)
    except SecretStoreError as exc:
        raise HTTPException(status_code=400, detail=f"凭据保存失败：{exc}") from exc
    account.status = "unknown"
    account.status_detail = "凭据已更新，请检查连接"
    await db.commit()
    if old_ref and old_ref != account.credential_ref:
        store.delete_secret(old_ref)
    bus.publish("account_update", {"account_id": account.id})
    p = await db.get(Provider, account.provider_id)
    return account_to_dict(account, p, quota=await _quota_for(db, account))


@router.delete("/accounts/{account_id}/credential")
async def delete_credential(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    SecretStore().delete_secret(account.credential_ref)
    account.credential_ref = None
    account.status = "unknown"
    account.status_detail = "凭据已移除"
    await db.commit()
    p = await db.get(Provider, account.provider_id)
    return account_to_dict(account, p, quota=await _quota_for(db, account))


@router.post("/accounts/{account_id}/check")
async def check_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    adapter = build_adapter(p, account)
    result = await adapter.check_connection()
    was_status = account.status
    if result.ok:
        account.status = "active" if result.status == "available" else "unknown"
    else:
        account.status = result.status if result.status in ("auth_expired", "unavailable", "quota_exceeded", "unknown") else "unavailable"
    account.status_detail = clip(result.message, 500) or account.status_detail
    if result.ok and was_status != "active":
        account.status_detail = clip(result.message, 500)
    p.status = "available" if result.ok else result.status
    p.status_detail = clip(result.message, 500)
    await db.commit()
    bus.publish("account_update", {"account_id": account.id})
    bus.publish("provider_update", {"provider_id": p.id})
    return {"ok": result.ok, "status": result.status, "message": result.message, "details": result.details,
            "account": account_to_dict(account, p, quota=await _quota_for(db, account))}


@router.post("/accounts/{account_id}/quota/sync")
async def sync_account_quota(account_id: int, db: AsyncSession = Depends(get_db)):
    """Manually refresh the account's real quota from the official platform."""
    from ..services import quota_service

    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    if p.is_mock:
        raise HTTPException(status_code=400, detail="模拟平台没有官方额度接口，不参与官方额度同步")
    result = await quota_service.sync_account_usage(db, account, p)
    await db.commit()
    if result.get("ok"):
        bus.publish("quota_update", {"account_id": account.id, "source": "provider_reported"})
        bus.publish("account_update", {"account_id": account.id})
    return {
        "ok": bool(result.get("ok")),
        "reason": result.get("reason"),
        "message": result.get("message"),
        "blocks": result.get("blocks") or [],
        "account": account_to_dict(account, p, quota=await _quota_for(db, account)),
    }


@router.get("/accounts/{account_id}/quota")
async def get_account_quota(account_id: int, db: AsyncSession = Depends(get_db)):
    """Unified quota blocks + snapshot history for one account."""
    from ..services import quota_service

    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    quota = await quota_service.quota_view(db, account)
    return {
        "account": account_to_dict(account, p, quota=quota),
        "quota": quota,
        "snapshots": await quota_service.account_snapshots(db, account_id, limit=120),
    }


class QuotaBlockIn(BaseModel):
    block_key: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="credits")
    label: str = ""
    unit: str = ""
    limit: Optional[float] = None
    used: Optional[float] = None
    remaining: Optional[float] = None
    remaining_percent: Optional[float] = None
    window_minutes: Optional[int] = None
    resets_at: Optional[str] = None
    expires_at: Optional[str] = None
    source: str = "manual"
    is_estimated: bool = False
    meta: dict[str, Any] = Field(default_factory=dict)


class QuotaBlocksUpdate(BaseModel):
    blocks: list[QuotaBlockIn] = Field(default_factory=list)
    source: str = "manual"
    is_estimated: bool = False
    mode: str = "replace"  # replace | merge (merge keeps official blocks not touched by the manual edit)


@router.put("/accounts/{account_id}/quota/blocks")
async def set_manual_quota_blocks(account_id: int, payload: QuotaBlocksUpdate, db: AsyncSession = Depends(get_db)):
    """Set manual / estimated quota blocks (e.g. WorkBuddy points balance & expiry)."""
    from ..services import quota_model, quota_service

    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    if p is not None and p.is_mock:
        raise HTTPException(status_code=400, detail="模拟平台的额度由 Mock 场景生成，不能手动覆盖")
    if payload.source not in ("manual", "estimated"):
        raise HTTPException(status_code=400, detail="手动额度块来源只能是 manual 或 estimated；官方额度由适配器同步，不能伪造")
    incoming: list[dict] = []
    seen: set[str] = set()
    for b in payload.blocks:
        key = b.block_key.strip()
        if not key or key in seen:
            raise HTTPException(status_code=400, detail="block_key 必须唯一且非空")
        seen.add(key)
        kind = b.kind if b.kind in (quota_model.KIND_PERCENT, quota_model.KIND_CREDITS,
                                    quota_model.KIND_TOKENS, quota_model.KIND_MONEY) else quota_model.KIND_CREDITS
        resets_at = quota_model._parse_ts(b.resets_at)
        expires_at = quota_model._parse_ts(b.expires_at)
        if b.remaining_percent is not None and not (0 <= b.remaining_percent <= 100):
            raise HTTPException(status_code=400, detail="remaining_percent 必须在 0-100 之间")
        incoming.append({
            "block_key": key, "kind": kind, "label": b.label or key,
            "unit": b.unit or ("percent" if kind == quota_model.KIND_PERCENT else "credits"),
            "limit": b.limit, "used": b.used, "remaining": b.remaining,
            "remaining_percent": b.remaining_percent, "window_minutes": b.window_minutes,
            "resets_at": resets_at, "expires_at": expires_at,
            "source": b.source if b.source in ("manual", "estimated") else payload.source,
            "is_estimated": bool(b.is_estimated or payload.is_estimated),
            "is_simulated": False, "meta": b.meta or {},
        })
    if payload.mode == "merge":
        # update the blocks the user touched, keep other (e.g. official) blocks as-is
        existing_rows = await quota_service.list_blocks_rows(db, account.id)
        by_key = {row.block_key: {"block_key": row.block_key, "kind": row.kind, "label": row.label,
                                  "unit": row.unit, "limit": row.limit_value, "used": row.used_value,
                                  "remaining": row.remaining_value,
                                  "remaining_percent": row.remaining_percent,
                                  "window_minutes": row.window_minutes,
                                  "resets_at": row.resets_at, "expires_at": row.expires_at,
                                  "reset_credits_available": row.reset_credits_available,
                                  "source": row.source, "is_estimated": bool(row.is_estimated),
                                  "is_simulated": bool(row.is_simulated), "meta": row.meta or {}}
                         for row in existing_rows}
        for item in incoming:
            by_key[item["block_key"]] = item
        await quota_service.replace_blocks(db, account, p, list(by_key.values()), source=payload.source,
                                            snapshot=True, keep_stale=False)
    else:
        await quota_service.replace_blocks(db, account, p, incoming, source=payload.source,
                                            snapshot=True, keep_stale=False)
    account.quota_source = "manual" if payload.source == "manual" else "estimated"
    account.quota_updated_at = utcnow()
    if account.status == "quota_exceeded":
        quota = await _quota_for(db, account)
        if not quota.get("exhausted"):
            account.status = "active"
            account.status_detail = "手动更新额度后解除额度不足状态"
    await db.commit()
    bus.publish("account_update", {"account_id": account.id})
    bus.publish("quota_update", {"account_id": account.id, "source": payload.source})
    quota = await _quota_for(db, account)
    return {"account": account_to_dict(account, p, quota=quota), "quota": quota,
            "blocks": await quota_service.list_blocks_dicts(db, account_id)}


@router.post("/accounts/{account_id}/status")
async def set_account_status(account_id: int, payload: AccountStatusUpdate, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    if payload.status not in ACCOUNT_STATUSES:
        raise HTTPException(status_code=400, detail=f"无效状态，可选：{', '.join(sorted(ACCOUNT_STATUSES))}")
    account.status = payload.status
    account.status_detail = clip(payload.detail, 500) or f"状态由用户设置为 {payload.status}"
    account.quota_updated_at = utcnow()
    await db.commit()
    p = await db.get(Provider, account.provider_id)
    bus.publish("account_update", {"account_id": account.id})
    return account_to_dict(account, p, quota=await _quota_for(db, account))


@router.get("/accounts/{account_id}/usage")
async def account_usage(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    p = await db.get(Provider, account.provider_id)
    records = (await db.execute(select(UsageRecord).where(UsageRecord.account_id == account_id)
                                .order_by(UsageRecord.id.desc()).limit(200))).scalars().all()
    return {"account": account_to_dict(account, p, quota=await _quota_for(db, account)),
            "records": [{"id": r.id, "task_id": r.task_id, "project_id": r.project_id, "credits": r.credits,
                         "cost_usd": r.cost_usd, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                         "unit": r.unit, "source": r.source, "is_estimated": r.is_estimated,
                         "note": r.note, "recorded_at": r.recorded_at.isoformat() + "Z"} for r in records]}
