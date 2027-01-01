"""Basic smoke checks for the API surface and seed data."""
from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_health_and_seed(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r = await client.get("/api/providers")
    assert r.status_code == 200
    providers = {p["kind"]: p for p in r.json()["providers"]}
    assert {"mock", "codex", "workbuddy", "openai_compatible"} <= set(providers)
    mock = providers["mock"]
    assert mock["is_mock"] is True
    assert mock["status"] == "available"
    caps = mock["capabilities"]
    assert caps["start_task"] == "available"
    # Codex now talks to the official App Server: model discovery + rate-limit windows are real.
    assert providers["codex"]["capabilities"]["discover_models"] == "available"
    assert providers["codex"]["capabilities"]["get_usage"] == "available"
    # WorkBuddy CLI exposes no official balance/credit query; honesty is preserved.
    assert providers["workbuddy"]["capabilities"]["get_usage"] == "unavailable"
    assert providers["workbuddy"]["capabilities"]["discover_models"] == "available"

    r = await client.get("/api/accounts")
    accounts = r.json()["accounts"]
    assert any(a["label"].startswith("模拟账号") and a["is_mock"] for a in accounts)
    mock_account = next(a for a in accounts if a["is_mock"])
    assert mock_account["quota"]["limit"] == 1000
    assert mock_account["quota"]["remaining"] == 1000
    assert mock_account["quota"]["is_estimated"] is True

    r = await client.get("/api/role-templates")
    keys = {t["template_key"] for t in r.json()["templates"]}
    assert keys == {"architect", "art_director", "developer", "qa", "reviewer", "release_engineer", "security_engineer"}
    for t in r.json()["templates"]:
        assert t["system_prompt"].strip()


@pytest.mark.asyncio
async def test_unknown_balance_is_never_zero(client):
    providers = {p["kind"]: p for p in (await client.get("/api/providers")).json()["providers"]}
    codex = providers["codex"]
    r = await client.post("/api/accounts", json={
        "provider_id": codex["id"], "label": "Codex 账号", "auth_mode": "chatgpt_login",
        "quota_type": "subscription_credits",
    })
    assert r.status_code == 201, r.text
    account = r.json()
    assert account["quota"]["limit"] is None
    assert account["quota"]["remaining"] is None
    assert account["quota"]["unknown"] is True
    assert account["has_credential"] is False


async def test_unused_demo_removal_survives_bootstrap(client):
    from app.db import SessionLocal
    from app.services.seed import seed_defaults

    providers = (await client.get("/api/providers")).json()["providers"]
    demo = next(p for p in providers if p["kind"] == "mock")
    assert (await client.delete(f"/api/providers/{demo['id']}")).status_code == 200
    async with SessionLocal() as db:
        await seed_defaults(db)
    after = (await client.get("/api/providers")).json()["providers"]
    assert {p["id"] for p in after} == {p["id"] for p in providers if not p["is_mock"]}
    assert not any(a["is_mock"] for a in (await client.get("/api/accounts")).json()["accounts"])


async def test_demo_removal_guards_existing_team(client):
    from tests.helpers import create_team

    team = await create_team(client)
    pid = team["roles"][0]["provider_id"]
    assert (await client.delete(f"/api/providers/{pid}")).status_code == 409
    assert (await client.get(f"/api/teams/{team['id']}")).json()["roles"][0]["provider_id"] == pid
