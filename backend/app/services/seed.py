"""Seed default providers, models, mock account and runtime settings."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Account, AppSetting, ModelRecord, Provider
from ..providers.mock import MOCK_MODELS
from ..providers.registry import PROVIDER_KINDS

DEFAULT_SETTINGS: dict = {
    "max_parallel": 2,
    "require_merge_approval": True,
    "verify_timeout_seconds": 120,
    "log_level": "INFO",
    "theme": "dark",
    "language": "zh",
    "close_behavior": "exit",
}


async def seed_defaults(db: AsyncSession) -> None:
    existing_kinds = {p.kind for p in (await db.execute(select(Provider))).scalars().all()}
    for spec in PROVIDER_KINDS:
        kind = spec["kind"]
        if kind == "mock" and (not get_settings().allow_mock or await db.get(AppSetting, "mock_seed_removed") is not None):
            continue
        if kind in existing_kinds:
            continue
        if kind == "openai_compatible":
            # Allow multiple user-defined compatible endpoints; the first is seeded disabled until configured.
            provider = Provider(
                kind=kind, name="openai-compatible", display_name=spec["display_name"],
                enabled=False, is_mock=False, config=dict(spec["default_config"]),
                status="unknown", status_detail="尚未配置 Base URL 与 API Key",
            )
            db.add(provider)
            continue
        provider = Provider(
            kind=kind, name=kind, display_name=spec["display_name"], enabled=True,
            is_mock=bool(spec["is_mock"]), config=dict(spec["default_config"]),
            status="available" if spec["is_mock"] else "unknown",
            status_detail="模拟平台已就绪（不访问真实服务）" if spec["is_mock"] else "尚未检查连接",
        )
        db.add(provider)
        await db.flush()
        if kind == "mock":
            for mi in MOCK_MODELS:
                db.add(ModelRecord(
                    provider_id=provider.id, model_key=mi.model_key, display_name=mi.display_name,
                    context_window=mi.context_window, reasoning_levels=list(mi.reasoning_levels),
                    supports_tools=mi.supports_tools, capabilities=list(mi.capabilities),
                    available=True, source="builtin",
                ))
            db.add(Account(
                provider_id=provider.id, label="模拟账号（离线演示）", external_id="mock-default",
                auth_mode="none", status="active",
                quota_type="simulated", quota_unit="credits", quota_limit=1000.0,
                quota_used_manual=None, quota_source="simulated", max_concurrency=2,
                config={"scenario": "normal"},
                status_detail="Mock 模拟账号：所有额度与用量均为模拟数据，非真实平台额度",
            ))
    for key, value in DEFAULT_SETTINGS.items():
        if await db.get(AppSetting, key) is None:
            db.add(AppSetting(key=key, value=value))
    await db.commit()
