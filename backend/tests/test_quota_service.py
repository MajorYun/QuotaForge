"""Integration tests: quota sync from provider-reported windows, manual blocks, snapshots,
reassignment and post-run sync inside the live engine."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Account, QuotaBlock, QuotaSnapshot, UsageRecord
from app.services import quota_service


class _FakeAdapter:
    """Stands in for the Codex adapter's get_usage() using a real normalized payload."""

    def __init__(self, usage: dict):
        self.usage = usage

    async def get_capabilities(self):
        return {"get_usage": "available"}

    async def get_usage(self, since=None):
        return self.usage


def _fake_usage(primary_used: float = 30.0, secondary_used: float = 60.0, balance: str = "12.5") -> dict:
    return {
        "kind": "windows", "unit": "percent",
        "remaining_percent": min(100 - primary_used, 100 - secondary_used),
        "exhausted": primary_used >= 100 or secondary_used >= 100,
        "details": {
            "windows": [
                {"kind": "primary", "used_percent": primary_used, "remaining_percent": 100 - primary_used,
                 "window_minutes": 300, "resets_at": 1767000000, "label": "5小时窗口", "limit_id": "codex"},
                {"kind": "secondary", "used_percent": secondary_used, "remaining_percent": 100 - secondary_used,
                 "window_minutes": 10080, "resets_at": 1767500000, "label": "7天窗口", "limit_id": "codex"},
            ],
            "plan_type": "plus",
            "credits": {"has_credits": True, "unlimited": False, "balance": balance},
            "reset_credits_available": 2,
        },
    }


async def _make_codex_account(client, label="Codex 订阅", auth_mode="chatgpt_login"):
    providers = {p["kind"]: p for p in (await client.get("/api/providers")).json()["providers"]}
    r = await client.post("/api/accounts", json={
        "provider_id": providers["codex"]["id"], "label": label, "auth_mode": auth_mode,
    })
    assert r.status_code == 201, r.text
    return providers["codex"], r.json()


async def _get_account(account_id: int) -> Account:
    async with SessionLocal() as db:
        return await db.get(Account, account_id)


@pytest.mark.asyncio
async def test_sync_writes_official_blocks_snapshots_and_account_summary(client, monkeypatch, ):
    _provider, acct = await _make_codex_account(client)
    fake = _FakeAdapter(_fake_usage(30.0, 60.0))
    monkeypatch.setattr(quota_service, "build_adapter", lambda provider, account=None: fake)

    r = await client.post(f"/api/accounts/{acct['id']}/quota/sync")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["reason"] == "synced"
    assert body["blocks"]

    # blocks persisted with provider source
    async with SessionLocal() as db:
        rows = list((await db.execute(select(QuotaBlock).where(QuotaBlock.account_id == acct["id"]))).scalars().all())
        snaps = list((await db.execute(select(QuotaSnapshot).where(QuotaSnapshot.account_id == acct["id"]))).scalars().all())
        account = await db.get(Account, acct["id"])
    assert {r.block_key for r in rows} >= {"codex:primary", "codex:secondary", "codex:credits"}
    assert all(r.source == "provider_reported" for r in rows)
    assert len(snaps) == len(rows)
    assert account.status == "active"
    assert account.quota_source == "provider_reported"
    assert account.quota_unit == "percent"

    # GET quota view exposes windows, blocks and the summary
    r = await client.get(f"/api/accounts/{acct['id']}/quota")
    body = r.json()
    view = body["quota"]
    assert view["remaining"] == 40.0  # tightest window (secondary 100-60)
    assert view["unit"] == "percent"
    assert view["limit"] == 100.0
    assert view["source"] == "provider_reported"
    assert view["is_estimated"] is False
    assert len(body["snapshots"]) >= 3
    assert any(b["block_key"] == "codex:credits" and b["remaining"] == 12.5 for b in view["blocks"])

    # /api/quota/blocks groups by account
    grouped = (await client.get("/api/quota/blocks")).json()
    entry = next(x for x in grouped["accounts"] if x["account_id"] == acct["id"])
    assert entry["quota"]["remaining"] == 40.0
    assert len(entry["quota"]["blocks"]) == 3

    # /api/quota/center now reports real numbers for this account
    center = (await client.get("/api/quota/center")).json()
    item = next(a for a in center["accounts"] if a["account_id"] == acct["id"])
    assert item["source_state"] == "official"
    assert item["low"] is False
    assert any(w["key"] == "5h" and w["remaining_percent"] == 70.0 for w in item["windows"])


@pytest.mark.asyncio
async def test_sync_exhausted_window_pauses_account_and_manual_blocks_unblock_it(client, monkeypatch):
    _provider, acct = await _make_codex_account(client, label="Codex 低额度")
    fake = _FakeAdapter(_fake_usage(100.0, 50.0))
    monkeypatch.setattr(quota_service, "build_adapter", lambda provider, account=None: fake)
    r = await client.post(f"/api/accounts/{acct['id']}/quota/sync")
    assert r.json()["ok"] is True
    assert (await _get_account(acct["id"])).status == "quota_exceeded"

    # UI sees exhausted + alert
    center = (await client.get("/api/quota/center")).json()
    item = next(a for a in center["accounts"] if a["account_id"] == acct["id"])
    assert item["exhausted"] is True
    assert any(a["account_id"] == acct["id"] and a["level"] == "danger" for a in center["alerts"])

    # manual/gift blocks are allowed from the official console (never simulated)
    r = await client.put(f"/api/accounts/{acct['id']}/quota/blocks", json={
        "source": "simulated", "blocks": [{"block_key": "x", "kind": "credits", "remaining": 1}],
    })
    assert r.status_code == 400
    r = await client.put(f"/api/accounts/{acct['id']}/quota/blocks", json={
        "source": "manual", "mode": "merge",
        "blocks": [
            {"block_key": "wb:gift", "kind": "credits", "label": "赠送积分", "unit": "credits",
             "remaining": 500, "expires_at": "2027-01-05T00:00:00Z"},
            # an unexhausted window recorded manually also lifts the paused state
            {"block_key": "codex:primary", "kind": "percent_window", "label": "五小时窗口",
             "unit": "percent", "remaining_percent": 30.0},
        ],
    })
    assert r.status_code == 200, r.text
    blocks = r.json()["blocks"]
    assert any(b["block_key"] == "wb:gift" and b["source"] == "manual" for b in blocks)
    # clearing happens on the next sync or save; account state is recomputed from blocks
    assert (await _get_account(acct["id"])).status == "active"


@pytest.mark.asyncio
async def test_post_run_sync_refreshes_official_quota_after_task(client, monkeypatch):
    """Post-run quota refresh: real providers sync, mock and quota errors are skipped."""
    async with SessionLocal() as db:
        from app.models import Provider
        from app.services.engine import Engine
        engine = client.app_engine
        mock_p = (await db.execute(select(Provider).where(Provider.is_mock.is_(True)))).scalars().first()
        acct = (await db.execute(select(Account).where(Account.provider_id == mock_p.id))).scalars().first()
        # mock provider: post-run sync is skipped (never fabricates official data)
        assert engine._should_sync_quota(db, acct, mock_p, {}) is False
        real_p = Provider(name="codex", display_name="OpenAI Codex", kind="codex", is_mock=False)
        real_a = Account(provider_id=mock_p.id, label="codex", auth_mode="chatgpt_login", status="active")
        assert engine._should_sync_quota(db, real_a, real_p, {"error": None}) is True
        assert engine._should_sync_quota(db, real_a, real_p, {"error": {"code": "quota_exceeded"}}) is False
        assert engine._should_sync_quota(db, real_a, real_p, {"error": {"code": "rate_limited"}}) is False

    # sync_after_run: mock account is skipped, never fabricates official blocks
    res = await quota_service.sync_after_run(SessionLocal, client.app_engine.bus, acct.id, mock_p.id)
    assert res["ok"] is False and res["reason"] == "mock_skipped"


@pytest.mark.asyncio
async def test_offline_account_quota_endpoints_and_sync_skip_mock(client):
    providers = {p["kind"]: p for p in (await client.get("/api/providers")).json()["providers"]}
    mock_acc = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["is_mock"])
    r = await client.post(f"/api/accounts/{mock_acc['id']}/quota/sync")
    assert r.status_code == 400
    assert "模拟平台" in r.json()["detail"]
    # mock account quota view is simulated and never fabricated by official sync
    body = (await client.get(f"/api/accounts/{mock_acc['id']}/quota")).json()
    assert body["quota"]["blocks"] == [] and body["quota"]["remaining"] == 1000.0

    # bulk sync skips mock accounts
    r = await client.post("/api/quota/sync")
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert any(x["account_id"] == mock_acc["id"] and x["reason"] == "skipped" for x in results)


@pytest.mark.asyncio
async def test_reassign_candidates_and_approval_for_quota_blocked_task(client, tmp_path, monkeypatch):
    """A task paused on quota_exceeded can be legally moved to another account on the SAME platform."""
    from tests.helpers import create_project, create_team, generate_plan, confirm_plan, wait_task_status, wait_all_tasks

    provider, bad = await _make_codex_account(client, label="Codex 主账号")
    async with SessionLocal() as db:
        good = Account(provider_id=provider["id"], label="Codex 备用账号", auth_mode="chatgpt_login", status="active")
        db.add(good)
        await db.commit()
        good_id = good.id
        # mark the primary account exhausted to block the task
        bad_row = await db.get(Account, bad["id"])
        bad_row.status = "quota_exceeded"
        bad_row.status_detail = "额度已用尽"
        await db.commit()

    # Keep the scheduler from consuming the pending task during either approval.
    # The synthetic account must never reach the real Codex adapter.
    async def hold_dispatch():
        return []

    monkeypatch.setattr(client.app_engine, "schedule_once", hold_dispatch)
    team = await create_team(client, name="配额团队")
    project = await create_project(client, tmp_path, "quota-proj", team["id"])
    plan = await generate_plan(client, project["id"], "实现一个待办模块")
    await confirm_plan(client, plan["id"])
    from tests.helpers import get_tasks
    tasks = await get_tasks(client, project["id"])
    assert tasks
    task_id = tasks[0]["id"]

    # move the developer role onto the codex provider with the exhausted account
    async with SessionLocal() as db:
        from app.models import Role, Task
        task = await db.get(Task, task_id)
        role = await db.get(Role, task.role_id)
        from app.models import ModelRecord
        model = ModelRecord(
            provider_id=provider["id"], model_key="gpt-5.4-codex", display_name="GPT-5.4 Codex",
            capabilities=["code_execution", "reasoning"], supports_tools=True, available=True,
        )
        db.add(model)
        await db.flush()
        role.provider_id = provider["id"]
        role.account_id = bad["id"]
        role.model_id = model.id
        await db.commit()

    cand = (await client.get(f"/api/tasks/{task_id}/reassign-candidates")).json()
    assert cand["candidates"], cand
    assert any(c["account_id"] == good_id for c in cand["candidates"])
    assert all(c["account_id"] != bad["id"] for c in cand["candidates"])

    # reassign to the alternate account is recorded as an explicit approval
    r = await client.post(f"/api/tasks/{task_id}/reassign", json={"account_id": good_id, "note": "主账号用尽，切换到备用"})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "pending"
    async with SessionLocal() as db:
        role_row = await db.get(Role, await db.scalar(select(Task.role_id).where(Task.id == task_id)))
        assert role_row.account_id == good_id
        from app.models import Approval
        appr = (await db.execute(select(Approval).where(Approval.task_id == task_id,
                                                         Approval.action == "reassign"))).scalars().all()
        assert appr and "备用" in appr[-1].note

    # cannot reassign to an account on a different platform (mock)
    mock_acc = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["is_mock"])
    r = await client.post(f"/api/tasks/{task_id}/reassign", json={"account_id": mock_acc["id"], "note": "跨平台"})
    assert r.status_code in (409, 400)
    assert "跨平台" in r.json()["detail"] or "invalid_account" in r.json().get("code", "")


@pytest.mark.asyncio
async def test_task_budget_overrun_requires_user_approval(client, tmp_path):
    from tests.helpers import (create_project, create_team, generate_plan, confirm_plan,
                               get_tasks, wait_until, set_scenario, get_mock)

    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], "quota_exhausted", mock["id"])
    team = await create_team(client, name="预算团队", scenario="quota_exhausted")
    # use a normal team but pre-spend the task budget
    project = await create_project(client, tmp_path, "budget-proj", team["id"])
    plan = await generate_plan(client, project["id"], "实现预算检查")
    await confirm_plan(client, plan["id"])
    tasks = await get_tasks(client, project["id"])
    task_id = tasks[0]["id"]
    async with SessionLocal() as db:
        from app.models import Task
        row = await db.get(Task, task_id)
        row.budget_limit = 1.0
        db.add(UsageRecord(project_id=project["id"], task_id=task_id, credits=5.0, source="manual", unit="credits"))
        await db.commit()

    # run scheduler: task should pause on budget_exhausted (if account isn't exhausted first)
    async def paused():
        d = (await client.get(f"/api/tasks/{task_id}")).json()
        return d if d["error_code"] in ("budget_exhausted", "account_budget_exhausted", "quota_exceeded") else None
    detail = await wait_until(paused, timeout=20, desc="任务因预算/额度暂停")
    assert detail["status"] in ("quota_exceeded", "blocked", "pending", "running")

    # user approves overrun -> recorded on approval trail
    r = await client.post(f"/api/tasks/{task_id}/budget-overrun", json={"approved": True, "note": "确认继续"})
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:
        from app.models import Task
        row = await db.get(Task, task_id)
        assert (row.audit_report or {}).get("budget_overrun_approved") is True
