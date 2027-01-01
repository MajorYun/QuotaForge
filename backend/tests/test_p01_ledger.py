"""P0-07: usage ledger acceptance vectors, idempotency and rebuild."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import UsageObservation, UsagePosting
from app.services import ledger


def obs(**extra):
    base = dict(call_id="call-1", task_id=1, project_id=1, account_id=1, provider_id=1, model_id=1,
                role_id=1, session_ref="sess-1", metric="tokens", unit="tokens",
                source="provider_reported", basis="session_total")
    base.update(extra)
    return base


@pytest.mark.asyncio
async def test_cumulative_watermark_and_final_reconciliation(client):
    async with SessionLocal() as db:
        events = [
            dict(event_key="start", value=10),
            dict(event_key="e12", value=12),
            dict(event_key="e12b", value=12),
            dict(event_key="late11", value=11),
            dict(event_key="e15", value=15),
            dict(event_key="result", value=15),
            dict(event_key="late11-again", value=11),
        ]
        deltas = []
        for event in events:
            result = await ledger.record_observation(db, obs(**event))
            deltas.append(result["delta"])
        await db.commit()
        assert deltas == [0.0, 2.0, 0.0, 0.0, 3.0, 0.0, 0.0]
        summary = await ledger.summary(db, task_id=1)
        total = sum(x["total"] for x in summary["confirmed"] if x["metric"] == "tokens")
        assert total == 5.0
        statuses = [o.status for o in await db.scalars(select(UsageObservation).order_by(UsageObservation.id))]
        assert statuses[0] == "baseline"
        assert statuses[3] == "ignored_decrease"
        assert statuses[5] == "duplicate_value"


@pytest.mark.asyncio
async def test_cancel_retains_confirmed_and_late_result_adds_difference(client):
    async with SessionLocal() as db:
        for event in (("start", 10), ("up", 12)):
            await ledger.record_observation(db, obs(call_id="cancel", event_key=event[0], value=event[1]))
        # Cancellation: interim result reports same cumulative 12 (no double count).
        r = await ledger.record_observation(db, obs(call_id="cancel", event_key="result-12", value=12,
                                                    source="provider_reported"))
        assert r["delta"] == 0.0
        # Authoritative late settlement for the same request adds only the difference.
        r = await ledger.record_observation(db, obs(call_id="cancel", event_key="late-15", value=15))
        assert r["delta"] == 3.0
        await db.commit()
        summary = await ledger.summary(db, task_id=1)
        assert sum(x["total"] for x in summary["confirmed"] if x["metric"] == "tokens") == 5.0


@pytest.mark.asyncio
async def test_two_distinct_ids_count_and_replay_ten_times_counts_once(client):
    async with SessionLocal() as db:
        a = await ledger.record_observation(db, obs(call_id="a", event_key="e1", basis="delta", value=5))
        b = await ledger.record_observation(db, obs(call_id="b", event_key="e1", basis="delta", value=5))
        assert a["delta"] == 5.0 and b["delta"] == 5.0
        for _ in range(10):
            again = await ledger.record_observation(db, obs(call_id="a", event_key="e1", basis="delta", value=5))
            assert again["duplicate"] is True and again["delta"] == 0.0
        await db.commit()
        summary = await ledger.summary(db)
        assert sum(x["total"] for x in summary["confirmed"] if x["metric"] == "tokens") == 10.0


@pytest.mark.asyncio
async def test_unkeyed_delta_pending_and_missing_values_stay_null(client):
    async with SessionLocal() as db:
        pending = await ledger.record_observation(db, obs(call_id="c", basis="delta", value=9))
        assert pending["status"] == "pending_review" and pending["posting_id"] is None
        missing = await ledger.record_observation(db, obs(call_id="c", event_key="m1", value=None))
        assert missing["status"] == "pending_review"
        await db.commit()
        row = await db.scalar(select(UsageObservation).where(UsageObservation.event_key == "m1"))
        assert row.value is None and row.status == "pending_review"
        summary = await ledger.summary(db)
        assert summary["pending"]["observations"] == 2
        assert all(x["total"] == 0 for x in summary["confirmed"])


@pytest.mark.asyncio
async def test_components_kept_separate_and_epoch_reset(client):
    async with SessionLocal() as db:
        await ledger.record_observation(db, obs(metric="tokens_in", event_key="in", basis="delta", value=100))
        await ledger.record_observation(db, obs(metric="tokens_out", event_key="out", basis="delta", value=20))
        await ledger.record_observation(db, obs(metric="cache_read", event_key="cr", basis="delta", value=40))
        await ledger.record_observation(db, obs(metric="reasoning", event_key="rs", basis="delta", value=8))
        # Counter reset requires an explicit new epoch; old epoch decrease is ignored.
        await ledger.record_observation(db, obs(event_key="base", value=10, epoch="e1"))
        low = await ledger.record_observation(db, obs(event_key="low", value=3, epoch="e1"))
        assert low["status"] == "ignored_decrease" and low["delta"] == 0.0
        reset = await ledger.record_observation(db, obs(event_key="reset", value=3, epoch="e2"))
        assert reset["status"] == "baseline" and reset["delta"] == 0.0
        then = await ledger.record_observation(db, obs(event_key="then", value=5, epoch="e2"))
        assert then["delta"] == 2.0
        await db.commit()
        summary = await ledger.summary(db, task_id=1)
        totals = {x["metric"]: x["total"] for x in summary["confirmed"]}
        assert totals["tokens_in"] == 100 and totals["tokens_out"] == 20
        assert totals["cache_read"] == 40 and totals["reasoning"] == 8
        # tokens_in 100 already includes cache 40; summing tokens_in+tokens_out gives 120, never 160.
        assert totals["tokens_in"] + totals["tokens_out"] == 120


@pytest.mark.asyncio
async def test_session_alias_and_rebuild_from_observations(client):
    async with SessionLocal() as db:
        await ledger.record_observation(db, obs(call_id="p", session_ref="provisional-1", event_key="p1", value=10))
        await ledger.register_session_alias(db, "provisional-1", "real-session")
        moved = await ledger.record_observation(db, obs(call_id="p", session_ref="real-session", event_key="p2", value=13))
        assert moved["delta"] == 3.0
        await db.commit()
        before = await ledger.summary(db, task_id=1)
        await ledger.rebuild_postings(db)
        await db.commit()
        after = await ledger.summary(db, task_id=1)
        assert before == after
        sum_before = sum(x["total"] for x in before["confirmed"] if x["metric"] == "tokens")
        assert sum_before == 3.0
        count = len(list(await db.scalars(select(UsagePosting))))
        assert count >= 2
