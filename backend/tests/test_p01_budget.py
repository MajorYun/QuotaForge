"""P0-08: hard budget reservations across layers, concurrency and failures."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from app.db import SessionLocal
from app.services import budget, ledger


async def _spend(db, value, *, task_id=1, unit="credits", event_key="spend", account_id=1):
    result = await ledger.record_observation(db, dict(
        call_id=f"spend-{event_key}", task_id=task_id, account_id=account_id, project_id=1,
        provider_id=1, metric="credits" if unit == "credits" else "tokens", unit=unit,
        basis="delta", value=value, event_key=event_key, source="provider_reported",
    ))
    await db.commit()
    return result


@pytest.mark.asyncio
async def test_concurrent_reservations_never_oversell(client):
    async with SessionLocal() as db:
        await _spend(db, 60, event_key="seed60")
        await budget.set_policy(db, scope="task", scope_id=1, unit="credits", window="total", cap=100)
        await db.commit()
    results = []

    async def attempt(call_id):
        async with SessionLocal() as db:
            try:
                result = await budget.reserve(db, call_id=call_id, upper_bound=30,
                                              unit="credits", context={"task": 1})
                results.append(("ok", result))
            except budget.BudgetError as exc:
                results.append(("err", exc.code))

    await asyncio.gather(attempt("race-a"), attempt("race-b"))
    assert sorted(x[0] for x in results) == ["err", "ok"]
    assert next(x[1] for x in results if x[0] == "err") == "budget_exceeded"
    winner = next(x[1] for x in results if x[0] == "ok")["call_id"]
    async with SessionLocal() as db:
        await budget.settle(db, winner, 18, final=True)
        await _spend(db, 18, event_key="actual18")
        # Total committed: 60 + 18 = 78, remaining cap = 22.
        ok = await budget.reserve(db, call_id="next-22", upper_bound=22, unit="credits", context={"task": 1})
        assert ok["state"] == "reserved"
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve(db, call_id="next-23", upper_bound=23, unit="credits", context={"task": 1})
        assert exc.value.code == "budget_exceeded"


@pytest.mark.asyncio
async def test_four_layers_zero_and_unconfigured_and_multi_currency(client):
    async with SessionLocal() as db:
        # Global, project, account, task layers all apply simultaneously.
        await budget.set_policy(db, scope="global", scope_id="", unit="credits", window="total", cap=50)
        await budget.set_policy(db, scope="project", scope_id=1, unit="credits", window="total", cap=40)
        await budget.set_policy(db, scope="account", scope_id=1, unit="credits", window="total", cap=30)
        await budget.set_policy(db, scope="task", scope_id=1, unit="credits", window="total", cap=100)
        await db.commit()
    async with SessionLocal() as db:
        ok = await budget.reserve(db, call_id="layers-ok", upper_bound=20, unit="credits",
                                  context={"task": 1, "account": 1, "project": 1, "global": True})
        assert ok["state"] == "reserved" and len(ok["reservations"]) == 4
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve(db, call_id="layers-over", upper_bound=15, unit="credits",
                                 context={"task": 1, "account": 1, "project": 1, "global": True})
        assert exc.value.code == "budget_exceeded"
        # All-or-nothing: failed call left no partial reservation.
        assert await budget.reservation_status(db, "layers-over") == []
        await budget.release(db, "layers-ok")
    # Zero cap is a hard stop, not unlimited. Null/absent policy is unconfigured.
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="task", scope_id=2, unit="credits", window="total", cap=0)
        await db.commit()
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve(db, call_id="zero", upper_bound=1, unit="credits", context={"task": 2})
        assert exc.value.code == "budget_zero_cap"
        unconfigured = await budget.reserve(db, call_id="free-layer", upper_bound=999, unit="credits",
                                            context={"task": 999})
        assert unconfigured["state"] == "reserved"
    # Cross-currency money auto-pay is refused when policy currency differs.
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="global", scope_id="", unit="money", currency="USD",
                                window="total", cap=100)
        await db.commit()
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve(db, call_id="fx", upper_bound=1, unit="money", currency="EUR",
                                 context={"task": 1, "global": True})
        assert exc.value.code == "currency_mismatch"


@pytest.mark.asyncio
async def test_restart_outstanding_timeout_and_overage_freeze(client):
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="task", scope_id=3, unit="credits", window="total", cap=100)
        await db.commit()
    async with SessionLocal() as db:
        first = await budget.reserve(db, call_id="crash-call", upper_bound=60, unit="credits",
                                     context={"task": 3}, expires_at=datetime.utcnow() - timedelta(seconds=1))
        assert first["state"] == "reserved"
    # Simulated restart: new session still sees the outstanding reservation (never auto-released).
    async with SessionLocal() as db:
        same = await budget.reserve(db, call_id="crash-call", upper_bound=60, unit="credits", context={"task": 3})
        assert same["duplicate"] is True
        with pytest.raises(budget.BudgetError):
            await budget.reserve(db, call_id="after-restart", upper_bound=50, unit="credits", context={"task": 3})
        # Dispatched reservation cannot be silently released.
        await budget.mark_dispatched(db, "crash-call")
        assert await budget.release(db, "crash-call") == 0
        # Over-estimate: actual exceeds the upper bound -> freeze bucket and show deviation.
        result = await budget.settle(db, "crash-call", 75, final=True)
        assert result["overage"] is True
        status = await budget.reservation_status(db, "crash-call")
        assert status[0]["state"] == "reconciling" and status[0]["consumed"] == 75
        with pytest.raises(budget.BudgetError) as exc:
            await budget.reserve(db, call_id="after-overage", upper_bound=1, unit="credits", context={"task": 3})
        assert exc.value.code in ("budget_frozen", "budget_exceeded")


@pytest.mark.asyncio
async def test_policy_revision_and_partial_settlement(client):
    async with SessionLocal() as db:
        p1 = await budget.set_policy(db, scope="task", scope_id=4, unit="tokens", window="total", cap=100)
        p2 = await budget.set_policy(db, scope="task", scope_id=4, unit="tokens", window="total", cap=30)
        assert (p1.revision, p2.revision) == (1, 2)
        await db.commit()
        await budget.reserve(db, call_id="part", upper_bound=20, unit="tokens", context={"task": 4})
        partial = await budget.settle(db, "part", 5, final=False)
        assert partial["updated"] == 1 and partial["overage"] is False
        rows = await budget.reservation_status(db, "part")
        assert rows[0]["state"] == "partial" and rows[0]["consumed"] == 5
        # Outstanding is 15, so a 10 reservation fits in cap 30 (5 + 15 + 10 = 30 exactly).
        await budget.reserve(db, call_id="part-2", upper_bound=10, unit="tokens", context={"task": 4})
        with pytest.raises(budget.BudgetError):
            await budget.reserve(db, call_id="part-3", upper_bound=6, unit="tokens", context={"task": 4})
        final = await budget.settle(db, "part", 6, final=True)
        assert final["updated"] == 1
        assert (await budget.reservation_status(db, "part"))[0]["state"] == "settled"
