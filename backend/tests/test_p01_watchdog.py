"""P0-11 guard logic: fake-clock replays of #3-style events and delivery cases."""
from __future__ import annotations

import pytest

from app.services.watchdog import TIERS, Watchdog


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_tiers_and_parameter_contract():
    assert TIERS["S"] == {"effort": "low", "noProgressSeconds": 45, "firstArtifactSeconds": 90,
                          "deadlineSeconds": 180, "maxTools": 8, "maxTurns": 3}
    assert TIERS["M"]["effort"] == "medium" and TIERS["M"]["deadlineSeconds"] == 600
    assert TIERS["L"]["effort"] == "high" and TIERS["L"]["maxTurns"] == 10
    clock = Clock()
    guard = Watchdog("M", clock=clock, requested_effort="medium", effort_source="explicit")
    params = guard.describe_params()
    assert params["requestedEffort"] == "medium" and params["resolvedEffort"] == "medium"
    assert params["sent"] == {} and params["confirmed"] == {}
    assert params["effortSource"] == "explicit"


def test_heartbeat_only_never_refreshes_progress_and_stops_at_45s():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    for _ in range(10):
        clock.now += 4
        guard.touch_activity(kind="heartbeat")
        assert guard.check() is None
    clock.now = 44.9
    assert guard.check() is None
    clock.now = 45.0
    trigger = guard.check()
    assert trigger["code"] == "NO_PROGRESS"
    assert trigger["lastProgressAgoSeconds"] == 45.0


def test_distinct_locations_make_progress_but_no_artifact_stops_by_90s():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    for i, t in enumerate((10, 25, 40, 55, 70, 85)):
        clock.now = t
        assert guard.record_progress("locate", f"file-{i}") is True
        assert guard.check() is None
    clock.now = 89.9
    assert guard.check() is None
    clock.now = 90.0
    trigger = guard.check()
    assert trigger["code"] == "NO_ARTIFACT"
    # Repeating the same location does not count as progress.
    clock.now = 95
    assert guard.record_progress("locate", "file-0") is False


def test_timely_artifact_validation_ignores_empty_and_duplicate_writes():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    assert guard.record_artifact("src/a.py", "   ") is False
    assert guard.record_artifact("src/a.py", "") is False
    clock.now = 20
    assert guard.record_artifact("src/a.py", "a = 1\n") is True
    assert guard.record_artifact("src/a.py", "a = 1\n") is False  # identical write does not refresh
    clock.now = 60
    assert guard.check() is None
    assert guard.snapshot()["artifactCount"] == 1


def test_deadline_still_applies_when_progress_continues():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    clock.now = 30
    guard.record_progress("patch", "p1")
    guard.record_artifact("src/a.py", "a = 1")
    clock.now = 100
    guard.record_progress("test_pass", "unit")
    assert guard.check() is None
    clock.now = 180
    assert guard.check()["code"] == "DEADLINE"
    # Approved bounded test extension moves only the deadline.
    clock2 = Clock()
    guard2 = Watchdog("S", clock=clock2)
    guard2.extend(120, "approved long test")
    clock2.now = 10
    guard2.record_artifact("src/a.py", "a = 1")
    clock2.now = 190
    guard2.record_progress("test_pass", "slow")
    assert guard2.check() is None
    clock2.now = 270
    guard2.record_progress("test_pass", "slow-2")
    clock2.now = 299.9
    assert guard2.check() is None
    clock2.now = 300
    assert guard2.check()["code"] == "DEADLINE"


def test_approved_extension_keeps_long_test_alive():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    clock.now = 10
    guard.record_artifact("src/a.py", "a = 1")
    guard.extend(120, "approved long compile")
    for t in (40, 75, 110, 150, 190):
        clock.now = t
        guard.record_progress("test_pass", f"step-{t}")
        assert guard.check() is None
    clock.now = 301
    assert guard.check()["code"] == "NO_PROGRESS" or guard.check()["code"] == "DEADLINE"


def test_tool_loop_blocks_third_identical_call_and_converges():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    clock.now = 5
    assert guard.record_tool("Glob", "pattern=x", "result=abc")["allowed"] is True
    clock.now = 10
    second = guard.record_tool("Glob", "pattern=x", "result=abc")
    assert second["allowed"] is True and second["repeat"] == 1
    clock.now = 15
    third = guard.record_tool("Glob", "pattern=x", "result=abc")
    assert third["allowed"] is False and third["convergenceRequired"] is True
    trigger = guard.check()
    assert trigger["code"] == "TOOL_LOOP"
    # A different result resets the loop.
    fourth = guard.record_tool("Glob", "pattern=x", "result=different")
    assert fourth["allowed"] is True and fourth["repeat"] == 0


def test_stream_disconnect_triggers_even_with_recent_activity():
    clock = Clock()
    guard = Watchdog("M", clock=clock)
    clock.now = 5
    guard.touch_activity()
    guard.on_stream_disconnected()
    trigger = guard.check()
    assert trigger["code"] == "NO_PROGRESS" and trigger["reason"] == "stream_disconnected"


def test_long_pause_freezes_clocks_and_resume_restores():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    clock.now = 20
    guard.record_artifact("src/a.py", "a = 1")
    guard.pause()
    clock.now = 5000  # machine sleep / long pause
    assert guard.check() is None
    guard.resume()
    clock.now = 5025  # 25s of active time since last progress
    assert guard.check() is None
    clock.now = 5045  # 45s active time
    assert guard.check()["code"] == "NO_PROGRESS"


def test_tool_and_turn_budget_block():
    clock = Clock()
    guard = Watchdog("S", clock=clock)
    for i in range(4):
        guard.touch_activity(kind="turn")
    clock.now = 10
    guard.record_artifact("src/a.py", "a = 1")
    trigger = guard.check()
    assert trigger["code"] == "BUDGET_BLOCKED"
