"""Unit tests for the unified quota model, Codex App Server normalisation and WorkBuddy parsers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.providers._codex_core import codex_available
from app.providers.codex_appserver import _merge_rate_limits, classify_appserver_error, normalize_rate_limits
from app.providers.workbuddy import classify_workbuddy_error, parse_result_event, parse_session_cost
from app.services import quota_model
from app.services.quota_model import (
    KIND_CREDITS,
    KIND_MONEY,
    KIND_PERCENT,
    account_priority,
    account_quota_view,
    apply_blocks,
    pick_scheduling_block,
    windows_from_provider_usage,
)

NOW = datetime(2026, 12, 29, 12, 0, 0)


def _rate_limits_payload():
    """Shape of the official codex App Server ``account/rateLimits/read`` result."""
    return {
        "rateLimits": {
            "limitId": "codex",
            "limitName": None,
            "primary": {
                "usedPercent": 42.5,
                "windowDurationMins": 300,
                "resetsAt": 1767000000,
            },
            "secondary": {
                "usedPercent": 80.0,
                "windowDurationMins": 10080,
                "resetsAt": 1767500000,
            },
            "credits": {"hasCredits": True, "unlimited": False, "balance": "12.5"},
            "individualLimit": None,
            "spendControlReached": False,
            "planType": "plus",
            "rateLimitReachedType": None,
        },
        "rateLimitsByLimitId": None,
        "rateLimitResetCredits": {
            "availableCount": 2,
            "credits": [
                {"id": "c1", "status": "available", "expiresAt": 1767200000, "title": "reset",
                 "resetType": "codex_rate_limits"},
                {"id": "c2", "status": "used", "expiresAt": None, "title": None},
            ],
        },
        "ordinaryUsageAllowed": True,
    }


# ---------------------------------------------------------------------------
# Codex App Server normalisation
# ---------------------------------------------------------------------------
def test_normalize_rate_limits_extracts_real_windows_credits_and_reset_rights():
    out = normalize_rate_limits(_rate_limits_payload())
    assert out["available"] is True
    assert out["plan_type"] == "plus"
    assert out["credits"] == {"has_credits": True, "unlimited": False, "balance": "12.5"}
    assert out["reset_credits_available"] == 2
    assert out["reached"] is None and out["spend_control_reached"] is False
    assert out["ordinary_usage_allowed"] is True
    primary = next(w for w in out["windows"] if w["kind"] == "primary")
    assert primary["used_percent"] == 42.5
    assert primary["remaining_percent"] == 57.5
    assert primary["window_minutes"] == 300
    assert primary["limit_id"] == "codex"
    assert primary["resets_at"] == 1767000000
    assert primary["label"] == "5小时窗口"
    secondary = next(w for w in out["windows"] if w["kind"] == "secondary")
    assert secondary["remaining_percent"] == 20.0
    assert secondary["window_minutes"] == 10080
    assert len(out["reset_credits"]) == 2
    assert out["reset_credits"][0]["status"] == "available"
    assert out["reset_credits"][0]["expires_at"] == 1767200000
    assert out["raw_limit_ids"] == ["codex"]


def test_normalize_rate_limits_empty_is_not_fabricated():
    out = normalize_rate_limits({})
    assert out["available"] is False
    assert out["windows"] == []
    assert out["credits"] is None
    assert out["plan_type"] is None


def test_merge_rate_limits_keeps_previous_values_when_update_is_sparse():
    prev = normalize_rate_limits(_rate_limits_payload())["raw"]
    assert prev["rateLimits"]["primary"]["usedPercent"] == 42.5
    merged = _merge_rate_limits(prev, {"rateLimits": {"primary": {"usedPercent": 90.0}}})
    assert merged["rateLimits"]["primary"]["usedPercent"] == 90.0
    # untouched fields survive
    assert merged["rateLimits"]["secondary"]["usedPercent"] == 80.0
    assert merged["rateLimits"]["planType"] == "plus"
    assert merged["rateLimits"]["credits"]["balance"] == "12.5"
    out = normalize_rate_limits(merged)
    primary = next(w for w in out["windows"] if w["kind"] == "primary")
    assert primary["remaining_percent"] == 10.0
    # null in the update never clears a previously observed value
    merged2 = _merge_rate_limits(merged, {"rateLimits": {"planType": None}, "ordinaryUsageAllowed": None})
    assert merged2["rateLimits"]["planType"] == "plus"
    assert merged2["ordinaryUsageAllowed"] is True


def test_normalize_rate_limits_exhausted_window_and_multiple_limits():
    payload = _rate_limits_payload()
    payload["rateLimits"]["primary"]["usedPercent"] = 100.0
    payload["rateLimits"]["rateLimitReachedType"] = "rate_limit_reached"
    payload["rateLimitsByLimitId"] = {
        "codex": payload["rateLimits"],
        "codex_other": {
            "limitId": "codex_other", "limitName": "Codex Other", "planType": "plus",
            "primary": {"usedPercent": 10.0, "windowDurationMins": 10080, "resetsAt": 1767600000},
        },
    }
    out = normalize_rate_limits(payload)
    assert len(out["raw_limit_ids"]) == 2
    assert out["reached"] == "rate_limit_reached"
    exhausted = [w for w in out["windows"] if w["kind"] == "primary" and w["limit_id"] == "codex"]
    assert exhausted and exhausted[0]["remaining_percent"] == 0.0
    custom = next(w for w in out["windows"] if w["limit_id"] == "codex_other")
    assert custom["remaining_percent"] == 90.0
    assert "Codex Other" in custom["label"]


def test_normalize_rate_limits_spend_control_window():
    payload = _rate_limits_payload()
    payload["rateLimits"]["individualLimit"] = {"limit": "200", "used": "50", "remainingPercent": 75,
                                                "resetsAt": 1767000000, "unit": "credit"}
    out = normalize_rate_limits(payload)
    spend = next(w for w in out["windows"] if w["kind"] == "spend_control")
    assert spend["remaining_percent"] == 75
    assert spend["limit"] == "200" and spend["used"] == "50"
    # "unlimited" individual limit is not a spend window
    payload2 = _rate_limits_payload()
    payload2["rateLimits"]["individualLimit"] = {"limit": "unlimited"}
    out2 = normalize_rate_limits(payload2)
    assert not any(w["kind"] == "spend_control" for w in out2["windows"])


@pytest.mark.parametrize("codex_info,expected", [
    ({"httpConnectionFailed": {"httpStatusCode": 503}}, "provider_error"),
    ({"codexErrorInfo": "usageLimitExceeded"}, "provider_error"),
])
def test_classify_appserver_error_handles_connection_info(codex_info, expected):
    assert classify_appserver_error("", codex_info) == expected


@pytest.mark.parametrize("message,info,expected", [
    ("usage limit exceeded", {"code": "x"}, "quota_exceeded"),
    ("apiKeySpendLimitExceeded", None, "quota_exceeded"),
    ("rate limit exceeded, retry later", None, "rate_limited"),
    ("HTTP 429 too many requests", None, "rate_limited"),
    ("401 Unauthorized", None, "auth_expired"),
    ("not logged in", None, "auth_expired"),
    ("contextWindowExceeded", None, "context_exceeded"),
    ("request timed out", None, "timeout"),
    ("something unexpected", None, "provider_error"),
])
def test_classify_appserver_error_maps_messages(message, info, expected):
    assert classify_appserver_error(message, info) == expected


# ---------------------------------------------------------------------------
# unified quota blocks
# ---------------------------------------------------------------------------
def test_windows_from_provider_usage_builds_percent_and_credit_blocks():
    norm = normalize_rate_limits(_rate_limits_payload())
    usage = {
        "kind": "windows", "unit": "percent", "remaining_percent": 20.0, "exhausted": False,
        "details": {"windows": norm["windows"], "plan_type": "plus", "credits": norm["credits"],
                    "reset_credits_available": 2},
    }
    blocks = windows_from_provider_usage(usage, updated_at=NOW)
    keys = {(b["block_key"], b["kind"]) for b in blocks}
    assert ("codex:primary", KIND_PERCENT) in keys
    assert ("codex:secondary", KIND_PERCENT) in keys
    assert ("codex:credits", KIND_CREDITS) in keys
    primary = next(b for b in blocks if b["block_key"] == "codex:primary")
    assert primary["remaining_percent"] == 57.5
    assert primary["window_minutes"] == 300
    assert primary["source"] == "provider_reported"
    assert primary["is_estimated"] is False
    assert primary["window_minutes"] == 300 and primary["resets_at"] is not None
    credits = next(b for b in blocks if b["block_key"] == "codex:credits")
    assert credits["remaining"] == 12.5
    assert credits["meta"]["unlimited"] is False


def test_windows_from_provider_usage_ignores_non_window_payload():
    assert windows_from_provider_usage({"kind": "none"}) == []
    assert windows_from_provider_usage({"details": {"windows": []}}) == []
    # credits with has_credits=False are not reported as a block
    usage = {"details": {"windows": [], "credits": {"has_credits": False, "unlimited": False, "balance": None}}}
    assert windows_from_provider_usage(usage) == []


def test_apply_blocks_creates_updates_and_marks_missing_stale():
    existing = {"codex:primary": "row1", "codex:secondary": "row2"}
    incoming = [
        {"block_key": "codex:primary", "kind": KIND_PERCENT, "remaining_percent": 50},
        {"block_key": "codex:credits", "kind": KIND_CREDITS, "remaining": 3},
    ]
    plan = apply_blocks(existing, incoming, now=NOW)
    assert [b["block_key"] for b in plan["create"]] == ["codex:credits"]
    assert [b["block_key"] for b in plan["update"]] == ["codex:primary"]
    assert plan["stale"] == ["row2"]


def _account(**kw):
    base = {"quota_unit": "credits", "quota_limit": None, "quota_used_manual": None,
            "quota_source": "unknown", "quota_updated_at": None}
    base.update(kw)
    return base


def test_account_quota_view_exposes_official_windows_and_low_expiring_flags():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    blocks = [
        {"block_key": "codex:primary", "kind": KIND_PERCENT, "label": "五小时窗口", "unit": "percent",
         "remaining_percent": 8.0, "window_minutes": 300, "resets_at": now + timedelta(hours=1),
         "source": "provider_reported", "meta": {"kind": "primary", "used_percent": 92.0}},
        {"block_key": "codex:secondary", "kind": KIND_PERCENT, "label": "每周窗口", "unit": "percent",
         "remaining_percent": 70.0, "window_minutes": 10080, "resets_at": now + timedelta(days=3),
         "source": "provider_reported", "meta": {"kind": "secondary", "used_percent": 30.0}},
        {"block_key": "codex:credits", "kind": KIND_CREDITS, "label": "赠送积分", "unit": "credits",
         "remaining": 5.0, "expires_at": now + timedelta(days=2), "source": "manual"},
    ]
    view = account_quota_view(blocks, _account())
    assert view["remaining"] == 8.0  # tightest window
    assert view["unit"] == "percent"
    assert view["limit"] == 100.0
    assert view["used"] == 92.0
    assert view["exhausted"] is False
    assert view["low"] is True
    assert view["expiring"] is True
    assert view["expiring_blocks"] == ["codex:credits"]
    assert view["next_reset_at"] is not None
    assert view["next_expiry_at"] is not None
    assert view["source"] == "provider_reported"
    assert len(view["blocks"]) == 3


def test_account_quota_view_exhausted_window_marks_exhausted():
    blocks = [
        {"block_key": "codex:primary", "kind": KIND_PERCENT, "remaining_percent": 0.0,
         "source": "provider_reported", "meta": {"kind": "primary", "used_percent": 100.0}},
        {"block_key": "codex:secondary", "kind": KIND_PERCENT, "remaining_percent": 40.0,
         "source": "provider_reported", "meta": {"kind": "secondary", "used_percent": 60.0}},
    ]
    view = account_quota_view(blocks, _account())
    assert view["exhausted"] is True
    assert view["remaining"] == 0.0


def test_account_quota_view_unknown_never_zero():
    view = account_quota_view([], _account())
    assert view["remaining"] is None
    assert view["unknown"] is True
    assert view["exhausted"] is False
    assert view["blocks"] == []


def test_account_quota_view_keeps_manual_limit_flow():
    view = account_quota_view([], _account(quota_limit=100.0, quota_used_manual=30.0, quota_source="manual"))
    assert view["limit"] == 100.0
    assert view["remaining"] == 70.0
    assert view["used"] == 30.0
    assert view["unknown"] is False


def test_pick_scheduling_block_prefers_tightest_window_then_credits():
    blocks = [
        {"block_key": "a", "kind": KIND_PERCENT, "remaining_percent": 60, "window_minutes": 10080},
        {"block_key": "b", "kind": KIND_PERCENT, "remaining_percent": 20, "window_minutes": 300},
        {"block_key": "c", "kind": KIND_CREDITS, "remaining": 100},
    ]
    assert pick_scheduling_block(blocks)["block_key"] == "b"
    assert pick_scheduling_block([{"block_key": "c", "kind": KIND_CREDITS, "remaining": 100}])["block_key"] == "c"
    assert pick_scheduling_block([]) is None


def test_account_priority_prefers_expiring_resources_and_strong_models():
    soon = NOW + timedelta(hours=2)
    expiring = [{"block_key": "w", "kind": KIND_PERCENT, "remaining_percent": 60.0, "resets_at": soon.isoformat()}]
    fresh = [{"block_key": "w", "kind": KIND_PERCENT, "remaining_percent": 60.0,
              "resets_at": (NOW + timedelta(days=5)).isoformat()}]
    credits_expiring = [{"block_key": "c", "kind": KIND_CREDITS, "remaining": 50.0,
                         "expires_at": (NOW + timedelta(days=3)).isoformat()}]
    credits_late = [{"block_key": "c", "kind": KIND_CREDITS, "remaining": 50.0,
                     "expires_at": (NOW + timedelta(days=60)).isoformat()}]
    base = dict(model_capabilities=["code_execution"], model_context_window=None, role_key="developer",
                task_complexity="standard", now=NOW)
    assert account_priority(blocks=expiring, **base) > account_priority(blocks=fresh, **base)
    assert account_priority(blocks=credits_expiring, **base) > account_priority(blocks=credits_late, **base)
    strong = dict(base, model_capabilities=["reasoning", "planning"], role_key="architect", task_complexity="complex")
    weak = dict(base, model_capabilities=["chat"], role_key="architect", task_complexity="complex")
    assert account_priority(blocks=fresh, **strong) > account_priority(blocks=fresh, **weak)
    plain = account_priority(blocks=fresh, **base)
    assert account_priority(blocks=fresh, **base, is_mock=True) < plain
    low = [{"block_key": "w", "kind": KIND_PERCENT, "remaining_percent": 5.0, "resets_at": soon.isoformat()}]
    assert account_priority(blocks=low, **base) < account_priority(blocks=fresh, **base)
    # excess credits score higher than scarce ones
    rich = [{"block_key": "c", "kind": KIND_CREDITS, "remaining": 500.0}]
    scarce = [{"block_key": "c", "kind": KIND_CREDITS, "remaining": 5.0}]
    assert account_priority(blocks=rich, **base) > account_priority(blocks=scarce, **base)


def test_account_priority_unknown_quota_is_neutral_not_zero():
    base = dict(model_capabilities=["code_execution"], model_context_window=None, role_key="developer",
                task_complexity="standard", now=NOW)
    unknown = account_priority(blocks=[], **base)
    assert unknown == 2.0  # model score only, no resource penalty


def test_is_money_block_and_credit_estimate():
    assert quota_model.is_money_block({"kind": KIND_MONEY, "unit": "credits"}) is True
    assert quota_model.is_money_block(None, unit="usd") is True
    assert quota_model.is_money_block(None, unit="credits") is False
    from app.services.quota_service import record_credit_usage_estimate
    rate = [{"meta": {"credits_per_1k_tokens": 2.0}}]
    assert record_credit_usage_estimate(rate, 500, 500) == 2.0
    assert record_credit_usage_estimate([], 500, 500) is None


# ---------------------------------------------------------------------------
# Codex binary availability helper
# ---------------------------------------------------------------------------
def test_codex_available_detects_explicit_path_and_missing_binary(tmp_path):
    assert codex_available("definitely-not-a-real-codex-binary") is False
    exe = tmp_path / "codex.exe"
    exe.write_text("stub")
    assert codex_available(str(exe)) is True


# ---------------------------------------------------------------------------
# WorkBuddy stream-json parsing
# ---------------------------------------------------------------------------
def test_parse_session_cost_reads_official_credits_and_status():
    evt = {
        "type": "system", "subtype": "usage_update", "session_id": "s-1",
        "_meta": {"codebuddy.ai/sessionCost": {
            "total": {"credits": 245.19, "hasCredits": True},
            "turnUsage": {"total": {"creditStatus": "ok", "credits": 12.5}},
        }},
    }
    parsed = parse_session_cost(evt)
    assert parsed == {"credits": 245.19, "has_credits": True, "credit_status": "ok", "turn_credits": 12.5}
    assert parse_session_cost({"type": "assistant"}) is None


def test_parse_result_event_extracts_usage_cost_models_and_errors():
    evt = {
        "type": "result", "subtype": "success", "session_id": "s-2",
        "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 50},
        "total_cost_usd": 0.12, "modelUsage": {"deep-model": {"inputTokens": 1200}},
        "is_error": False, "errors": [],
    }
    parsed = parse_result_event(evt)
    assert parsed["tokens_in"] == 1200 and parsed["tokens_out"] == 300
    assert parsed["cache_read_input_tokens"] == 50
    assert parsed["cost_usd"] == 0.12
    assert parsed["model_usage"] == {"deep-model": {"inputTokens": 1200}}
    assert parsed["session_id"] == "s-2" and parsed["is_error"] is False
    err = parse_result_event({"subtype": "error_during_execution", "is_error": True, "errors": ["boom"]})
    assert err["is_error"] is True and err["errors"] == ["boom"]


@pytest.mark.parametrize("text,expected", [
    ("Authentication required. Please use /login command", "auth_expired"),
    ("Insufficient credits for this model", "quota_exceeded"),
    ("Rate limit reached, try again later", "rate_limited"),
    ("some unknown failure", "provider_error"),
])
def test_classify_workbuddy_error(text, expected):
    assert classify_workbuddy_error(text) == expected
