"""Trusted account/model pool helpers for explicit owner-approved selection.

Policy matching is fail-closed: an empty policy matches nothing and there is no
implicit "select all". Production hides simulated providers unless the
test-only mock flag is enabled.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select

from ..config import get_settings
from ..models import Account, ModelRecord, Provider


class PoolError(ValueError):
    pass


def mock_enabled() -> bool:
    """Simulated providers are test-only; never enabled by default in production."""
    return bool(getattr(get_settings(), "allow_mock", False))


def billing_for(provider: Provider, account: Account, model: ModelRecord) -> str:
    if provider.is_mock or provider.kind == "mock":
        return "simulated"
    if account.credential_ref or account.auth_mode == "api_key":
        return "api"
    if account.auth_mode in ("cli_login", "chatgpt_login"):
        return "subscription"
    return "unknown"


def disabled_reason(provider: Provider, account: Account, model: ModelRecord) -> str | None:
    if provider.is_mock and not mock_enabled():
        return "生产环境禁用模拟平台"
    if not provider.enabled:
        return "平台已禁用"
    if account.status != "active":
        return "账号不可用"
    if not model.available:
        return "模型不可用"
    return None


async def list_pool(db) -> dict:
    """Return platform → account → model groups with honest status and billing."""
    providers = list(await db.scalars(select(Provider).order_by(Provider.id)))
    accounts = list(await db.scalars(select(Account).order_by(Account.id)))
    models = list(await db.scalars(select(ModelRecord).order_by(ModelRecord.id)))
    accounts_by_provider: dict[int, list[Account]] = {}
    for account in accounts:
        if not mock_enabled() and _provider_is_mock(providers, account.provider_id):
            continue
        accounts_by_provider.setdefault(account.provider_id, []).append(account)
    models_by_provider: dict[int, list[ModelRecord]] = {}
    for model in models:
        models_by_provider.setdefault(model.provider_id, []).append(model)

    grouped = []
    for provider in providers:
        if provider.is_mock and not mock_enabled():
            continue
        platform_accounts = []
        for account in accounts_by_provider.get(provider.id, []):
            account_models = []
            for model in models_by_provider.get(provider.id, []):
                reason = disabled_reason(provider, account, model)
                account_models.append({
                    "modelId": model.id,
                    "modelKey": model.model_key,
                    "displayName": model.display_name,
                    "billing": billing_for(provider, account, model),
                    "capabilities": list(model.capabilities or []),
                    "supportsTools": bool(model.supports_tools),
                    "contextWindow": model.context_window,
                    "lastCheckedAt": (provider.updated_at.isoformat() if provider.updated_at else None),
                    "disabledReason": reason,
                    "selectable": reason is None,
                })
            platform_accounts.append({
                "accountId": account.id,
                "alias": account.label,
                "status": account.status,
                "authMode": account.auth_mode,
                "disabledReason": disabled_reason(provider, account, _AnyModel) if not account_models else None,
                "models": account_models,
            })
        grouped.append({
            "platformId": provider.id,
            "kind": provider.kind,
            "name": provider.name,
            "displayName": provider.display_name,
            "enabled": provider.enabled,
            "isMock": provider.is_mock,
            "accounts": platform_accounts,
        })
    return {"platforms": grouped, "mockEnabled": mock_enabled()}


class _AnyModelType:
    available = True


_AnyModel = _AnyModelType()


def _provider_is_mock(providers: list[Provider], provider_id: int) -> bool:
    return any(p.id == provider_id and (p.is_mock or p.kind == "mock") for p in providers)


POLICY_FIELDS = {
    "platformKind", "accountId", "billing", "modelFamilies",
    "allowedCapabilities", "budget", "includeNewModels",
}


def validate_policy(policy) -> dict:
    if not isinstance(policy, dict) or not policy:
        raise PoolError("策略不能为空；默认不选择任何模型")
    if set(policy) - POLICY_FIELDS:
        raise PoolError("策略包含未识别字段")
    platform = policy.get("platformKind")
    account_id = policy.get("accountId")
    families = policy.get("modelFamilies")
    if not isinstance(platform, str) or not platform:
        raise PoolError("策略须固定可信平台")
    if not isinstance(account_id, int) or isinstance(account_id, bool) or account_id <= 0:
        raise PoolError("策略须固定账号身份")
    if not isinstance(families, list) or not families or not all(isinstance(f, str) and f for f in families):
        raise PoolError("策略须固定允许的模型族")
    billing = policy.get("billing", "subscription")
    if billing not in ("subscription", "api", "simulated"):
        raise PoolError("不支持的计费类别")
    caps = policy.get("allowedCapabilities", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise PoolError("能力上限格式无效")
    budget = policy.get("budget")
    if budget is not None and (not isinstance(budget, (int, float)) or isinstance(budget, bool) or budget < 0):
        raise PoolError("预算必须是非负数")
    if not isinstance(policy.get("includeNewModels", False), bool):
        raise PoolError("includeNewModels 必须是布尔值")
    return {
        "platformKind": platform,
        "accountId": account_id,
        "billing": billing,
        "modelFamilies": list(families),
        "allowedCapabilities": list(caps),
        "budget": budget,
        "includeNewModels": bool(policy.get("includeNewModels", False)),
    }


def _family_match(model_key: str, families: list[str]) -> bool:
    key = model_key.lower()
    return any(key == f.lower() or key.startswith(f.lower() + "/") or key.startswith(f.lower() + "-")
               or key.startswith(f.lower() + ":") for f in families)


def match_policy(pool: dict, policy) -> dict:
    """Preview matches for an explicit policy. Returns zero matches for empty/unknown."""
    checked = validate_policy(policy)
    matches = []
    for platform in pool.get("platforms", []):
        if platform["kind"] != checked["platformKind"]:
            continue
        for account in platform["accounts"]:
            if account["accountId"] != checked["accountId"]:
                continue
            for model in account["models"]:
                if model["disabledReason"]:
                    continue
                if model["billing"] != checked["billing"]:
                    continue
                if not _family_match(model["modelKey"], checked["modelFamilies"]):
                    continue
                if checked["allowedCapabilities"] and not set(model["capabilities"]) <= set(checked["allowedCapabilities"]):
                    continue
                matches.append({
                    "platformKind": platform["kind"],
                    "accountId": account["accountId"],
                    "accountAlias": account["alias"],
                    "modelId": model["modelId"],
                    "modelKey": model["modelKey"],
                    "billing": model["billing"],
                    "capabilities": model["capabilities"],
                })
    digest = hashlib.sha256(
        json.dumps({"policy": checked, "matches": matches}, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return {"policy": checked, "matches": matches, "count": len(matches), "previewDigest": digest}
