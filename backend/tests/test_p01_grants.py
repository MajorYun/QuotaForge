"""P0-01/02/03: pairing, title policy, errors and explicit model pool policies."""
from __future__ import annotations

import hashlib
import secrets
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app import ceo
from app.db import SessionLocal
from app.models import Role, Task
from app.services.bridge_evidence import public_text
from app.services.title_policy import TitleRejected, validate_title
from tests.helpers import create_project, create_team
from tests.test_ceo_v2 import desktop, paired, proof_fields


@pytest.mark.parametrize("title", ["开发：双文件验收", "QF：授权", "修复『菜单』遮挡，保留 100% 窗口", "A、B 测试计划？"])
def test_title_policy_accepts_safe_chinese_punctuation(title):
    assert validate_title(title) == title.strip()


@pytest.mark.parametrize("title", [
    "", "   ", "x" * 121, "title\u202ename", "bad\x00title", "C:\\Users\\secret",
    "C:/Users/secret", "docs/a.md", "https://example.com", "token=abc", "sk-1234567890",
])
def test_title_policy_rejects_unsafe_titles(title):
    with pytest.raises(TitleRejected) as exc:
        validate_title(title)
    assert exc.value.code == "invalid_title" and exc.value.message_zh


def test_generic_public_text_stays_strict():
    # NFKC turns full-width colon into ':' and old drive-letter rule rejects it.
    assert public_text("QF：授权") is None
    assert validate_title("QF：授权") == "QF：授权"


@pytest.mark.asyncio
async def test_ceo_title_preserved_and_structured_error(client, project_tmp):
    team = await create_team(client, "title")
    project = await create_project(client, project_tmp, "p01-title", team["id"])
    role = team["roles"][0]
    async with paired(client, project, pairs=[[role["account_id"], role["model_id"]]],
                      ops=["models", "roles", "tasks", "draft", "card", "team_create", "status"]) as (call, owner):
        created = await call("team_create", "QF：授权")
        assert created["bound"] is False
        draft = await call("draft", role["id"], "开发：双文件验收", "Write docs", "docs/a.md", "docs/b.md")
        async with SessionLocal() as db:
            assert (await db.get(Task, draft["task"])).title == "开发：双文件验收"
        card = {"role": role["id"], "title": "开发：双文件验收", "goal": "g", "plan": "p",
                "nonGoals": "n", "tests": ["t"], "files": ["src/a.py"], "dependencies": []}
        card_result = await call("card", __import__("json").dumps(card, ensure_ascii=False))
        assert card_result["status"] == "draft"
        async with SessionLocal() as db:
            assert (await db.get(Task, card_result["task"])).title == "开发：双文件验收"
        bad = await call("draft", role["id"], "C:\\Users\\secret", "Write", "docs/a.md", code=422)
        assert bad["code"] == "invalid_title" and bad["field"] == "title"
        assert bad["messageZh"] and bad["action"] and bad["requestId"] and bad["retryable"] is False
        # Raw signature is still checked over canonical bytes; bad signature stays generic 403.
        await owner("revoke")
        await call("status", draft["task"], code=403)


@pytest.mark.asyncio
async def test_pair_rejects_wrong_fingerprint_and_replay(client, project_tmp):
    team = await create_team(client, "pairing")
    project = await create_project(client, project_tmp, "p01-pair", team["id"])
    signer = Ed25519PrivateKey.generate()
    raw = signer.public_key().public_bytes_raw()
    async with desktop(client) as (owner, http, target):
        challenge = (await owner("challenge")).json()
        bad = await owner("pair", public=raw.hex(), fingerprint="0" * 64,
                          proof=signer.sign(ceo.PAIR_DOMAIN + (target + "\n" + challenge["challenge"]).encode()).hex(),
                          project=project["id"], team=team["id"], minutes=5, persistent=False,
                          edits=[], profiles=[], pairs=[], ops=["models", "roles"])
        assert bad.status_code == 400
        # The challenge was consumed by the failed attempt above.
        reused = await owner("pair", public=raw.hex(), fingerprint=hashlib.sha256(raw).hexdigest(),
                             proof=proof_fields(signer, challenge)["proof"], project=project["id"],
                             team=team["id"], minutes=5, persistent=False, edits=[], profiles=[],
                             pairs=[], ops=["models", "roles"])
        assert reused.status_code == 400
        fresh = (await owner("challenge")).json()
        ok = await owner("pair", **proof_fields(signer, fresh), project=project["id"], team=team["id"],
                         minutes=5, persistent=False, edits=[], profiles=[], pairs=[], ops=["models", "roles"])
        assert ok.status_code == 200
        grant = ok.json()
        data = dict(grant=grant["id"], target=target, project=project["id"], team=team["id"],
                    time=int(time.time()), nonce=secrets.token_hex(16), op="roles", args=[])
        body = ceo.canonical(data)
        sig = signer.sign(ceo.DOMAIN + body).hex()
        assert (await http.post(ceo.ROUTE, headers={"x-qf-ceo": sig}, content=body)).status_code == 200
        replay = await http.post(ceo.ROUTE, headers={"x-qf-ceo": sig}, content=body)
        assert replay.status_code == 403
        forged = dict(data, nonce=secrets.token_hex(16))
        forged_body = ceo.canonical(forged)
        wrong = signer.sign(ceo.DOMAIN + body).hex()
        assert (await http.post(ceo.ROUTE, headers={"x-qf-ceo": wrong}, content=forged_body)).status_code == 403
        assert (await owner("revoke")).status_code == 200
        assert (await http.post(ceo.ROUTE, headers={"x-qf-ceo": sig}, content=body)).status_code == 403


@pytest.mark.asyncio
async def test_model_pool_groups_and_explicit_policy(client, project_tmp):
    team = await create_team(client, "pool")
    pool = (await client.get("/api/model-pool")).json()
    assert pool["mockEnabled"] is True
    mock_platform = next(p for p in pool["platforms"] if p["kind"] == "mock")
    account = mock_platform["accounts"][0]
    assert account["models"] and all(m["billing"] == "simulated" for m in account["models"])
    # Empty policy matches nothing and is rejected (no implicit select-all).
    assert (await client.post("/api/model-pool/preview", json={"policy": {}})).status_code == 422
    policy = {"platformKind": "mock", "accountId": account["accountId"], "modelFamilies": ["mock-dev"],
              "billing": "simulated", "includeNewModels": False}
    preview = (await client.post("/api/model-pool/preview", json={"policy": policy})).json()
    assert preview["count"] >= 1
    assert all(m["modelKey"].startswith("mock-dev") for m in preview["matches"])
    assert preview["previewDigest"]
    # Unknown family yields zero matches, never falls back.
    none = (await client.post("/api/model-pool/preview", json={
        "policy": {**policy, "modelFamilies": ["no-such-family"]}})).json()
    assert none["count"] == 0 and none["matches"] == []
    # Disabled account models are not selectable.
    async with SessionLocal() as db:
        acc_id = account["accountId"]
        from app.models import Account
        acc = await db.get(Account, acc_id)
        acc.status = "disabled"
        await db.commit()
    after = (await client.get("/api/model-pool")).json()
    disabled = next(a for p in after["platforms"] if p["kind"] == "mock" for a in p["accounts"]
                    if a["accountId"] == acc_id)
    assert all(m["selectable"] is False for m in disabled["models"])
    zero = (await client.post("/api/model-pool/preview", json={"policy": policy})).json()
    assert zero["count"] == 0


@pytest.mark.asyncio
async def test_production_mask_hides_simulated_pool(client, monkeypatch):
    from app.services import pool as pool_service
    monkeypatch.setattr(pool_service, "mock_enabled", lambda: False)
    pool = (await client.get("/api/model-pool")).json()
    assert pool["mockEnabled"] is False
    assert all(p["kind"] != "mock" for p in pool["platforms"])
    providers = (await client.get("/api/providers")).json()["providers"]
    assert all(p["kind"] != "mock" for p in providers)
    denied = await client.post("/api/providers", json={"kind": "mock", "name": "another-mock"})
    assert denied.status_code == 403
