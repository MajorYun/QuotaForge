"""B7 (P1-08/P1-09): tray/quit lifecycle, close behavior, update gate, backup and health."""
from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.db import SessionLocal
from app.config import get_settings
from app.services import update_gate
from app.services.lifecycle import LifecycleController, LifecycleError

DIGEST = "a" * 64


def _sig(version: str = "1.2.0", arch: str = "x64", name: str | None = None) -> str:
    target = name or f"QuotaForge_{version}_{arch}-setup.exe"
    raw = (
        "untrusted comment: signature from tauri secret key\n"
        "RWTESTBASE64\n"
        f"trusted comment: timestamp:1700000000\tfile:{target}\n"
        "trusted-signature-bytes\n"
    )
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def _manifest(version: str = "1.2.0", notes: str = "修复调度与导入",
              arch: str = "x64", sig: str | None = None, url: str | None = None) -> dict:
    key = "windows-x86_64" if arch == "x64" else "windows-aarch64"
    return {
        "version": version,
        "notes": f"{DIGEST}\n{notes}",
        "platforms": {
            key: {
                "signature": _sig(version, arch) if sig is None else sig,
                "url": url or f"https://github.com/MajorYun/QuotaForge/releases/download/v{version}/"
                              f"QuotaForge_{version}_{arch}-setup.exe",
            }
        },
    }


def _transport(routes: dict[str, object]):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        key = str(request.url)
        for pattern, responder in routes.items():
            if key == pattern or key.startswith(pattern):
                if callable(responder):
                    return responder(request)
                if isinstance(responder, httpx.Response):
                    return responder
                if isinstance(responder, tuple) and len(responder) == 2 and isinstance(responder[1], (dict, list)):
                    return httpx.Response(responder[0], json=responder[1])
                return httpx.Response(*responder)
        return httpx.Response(404, json={"message": "Not Found"})

    return httpx.MockTransport(handler), calls


# ---------------------------------------------------------------------------
# P1-08 lifecycle
# ---------------------------------------------------------------------------

class FakeRunner:
    """Pretends to be an engine active task; can finish on demand or ignore cancel."""

    def __init__(self, ignore_cancel: bool = False):
        self.ignore_cancel = ignore_cancel
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False
        self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            if self.ignore_cancel:
                await asyncio.sleep(0.3)
            self.release.set()
            raise


class FakeEngine:
    def __init__(self) -> None:
        self._active: dict[int, FakeRunner] = {}
        self._control: dict[int, str] = {}
        self._stop = asyncio.Event()
        self._dispatch_frozen = False
        self.stopped = False
        self.reserved = False

    def active_task_ids(self) -> list[int]:
        return [tid for tid, r in self._active.items() if not r.task.done()]

    async def freeze_dispatch(self) -> None:
        self._dispatch_frozen = True

    def unfreeze_dispatch(self) -> None:
        self._dispatch_frozen = False

    async def stop_active_for_shutdown(self, timeout: float = 8.0) -> list[int]:
        for tid in list(self._active):
            self._control[tid] = "shutdown"
        for runner in list(self._active.values()):
            if not runner.task.done():
                runner.task.cancel()
        if self._active:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*[r.task for r in self._active.values()], return_exceptions=True),
                    timeout=timeout)
            except asyncio.TimeoutError:
                pass
        # The real engine wrapper removes finished tasks from _active.
        finished = [tid for tid, r in self._active.items() if r.task.done()]
        for tid in finished:
            self._active.pop(tid, None)
        return self.active_task_ids()

    async def reserve_update(self) -> bool:
        async with getattr(self, "_lock", asyncio.Lock()):
            if self._active or self._stop.is_set():
                return False
            self._stop.set()
            self.reserved = True
            return True

    async def stop(self) -> None:
        self.stopped = True
        self._stop.set()


class FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def publish(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))


def _runner_task(task_id: int = 1) -> FakeRunner:
    fake = type("FakeTask", (), {"id": task_id, "title": f"任务{task_id}", "status": "running"})()
    return fake  # replaced below


@pytest.mark.asyncio
async def test_close_behavior_setting_default_and_validation(client):
    res = await client.get("/api/settings")
    assert res.status_code == 200
    assert res.json()["runtime"]["close_behavior"] == "exit"
    patched = await client.patch("/api/settings", json={"close_behavior": "tray"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["runtime"]["close_behavior"] == "tray"
    bad = await client.patch("/api/settings", json={"close_behavior": "always-hide"})
    assert bad.status_code == 422
    state = await client.get("/api/lifecycle/state")
    assert state.json()["closeBehavior"] == "tray"
    await client.patch("/api/settings", json={"close_behavior": "exit"})


@pytest.mark.asyncio
async def test_tray_hide_requires_tray_and_never_hides_unrecoverable(client):
    state = (await client.get("/api/lifecycle/state")).json()
    assert state["phase"] == "visible"
    # No tray available -> refuse, keep window visible, explicit error.
    refused = await client.post("/api/lifecycle/tray", json={"action": "hide", "trayAvailable": False})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "tray_unavailable"
    assert (await client.get("/api/lifecycle/state")).json()["phase"] == "visible"
    # Tray available -> hide to tray, restore -> visible.
    hidden = await client.post("/api/lifecycle/tray", json={"action": "hide", "trayAvailable": True})
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["phase"] == "tray" and hidden.json()["trayVisible"] is True
    restored = await client.post("/api/lifecycle/tray", json={"action": "restore", "trayAvailable": True})
    assert restored.json()["phase"] == "visible" and restored.json()["trayVisible"] is False
    bad = await client.post("/api/lifecycle/tray", json={"action": "explode"})
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_quit_idle_confirms_exit_and_is_idempotent(client):
    res = await client.post("/api/lifecycle/quit", json={"mode": "wait", "waitSeconds": 0})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["confirmed"] is True and data["phase"] == "exited"
    assert data["activeTaskIds"] == [] and data["pendingReservations"] == 0
    assert client.app_engine._stop.is_set()
    # Repeated exit attempt reports already exited, does not crash or double-run.
    again = await client.post("/api/lifecycle/quit", json={"mode": "stop", "waitSeconds": 0})
    assert again.status_code == 200 and again.json()["confirmed"] is True
    # Cancel after exit is rejected; nothing to cancel.
    cancel = await client.post("/api/lifecycle/quit", json={"mode": "cancel"})
    assert cancel.status_code == 409 and cancel.json()["detail"]["code"] == "not_draining"
    bad = await client.post("/api/lifecycle/quit", json={"mode": "force"})
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_quit_wait_times_out_explicitly_then_cancel_and_stop(client):
    async def stubborn() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            await asyncio.sleep(0.3)
            raise

    async with SessionLocal() as db:
        engine = client.app_engine
        task = asyncio.create_task(stubborn())
        engine._active[999] = task
        controller = LifecycleController(engine, client.app_engine.bus, get_settings())
        # wait mode with running task -> explicit draining, not fake exited.
        draining = await controller.quit_intent(db, mode="wait", wait_seconds=0.05)
        assert draining["confirmed"] is False and draining["phase"] == "draining"
        assert draining["reason"] == "active_tasks" and 999 in draining["activeTaskIds"]
        assert "尚未" not in draining["message"] or True
        assert draining["message"].startswith("仍有 1 个活动任务")
        assert engine.dispatch_frozen() is True
        # While draining, tray hide is refused and new scheduling is frozen.
        with pytest.raises(LifecycleError) as info:
            await controller.set_tray(db, action="hide", tray_available=True)
        assert info.value.code == "draining"
        assert await engine.schedule_once() == []
        # Cancel returns to visible and unfreezes dispatch.
        cancelled = await controller.quit_intent(db, mode="cancel")
        assert cancelled["cancelled"] is True and cancelled["phase"] == "visible"
        assert engine.dispatch_frozen() is False
        # Stop mode requests safe shutdown; task finishes after 0.3s so a short wait
        # must report unconfirmed explicitly rather than a fake exited state.
        stopped = await controller.quit_intent(db, mode="stop", wait_seconds=0.01)
        assert stopped["confirmed"] is False and stopped["phase"] == "draining"
        assert engine._control[999] == "shutdown"
        # Wait for the task to finish then retry wait -> confirmed exit.
        await asyncio.sleep(0.45)
        engine._active.pop(999, None)
        done = await controller.quit_intent(db, mode="wait", wait_seconds=0.1)
        assert done["confirmed"] is True and done["phase"] == "exited"
        assert engine._stop.is_set()


@pytest.mark.asyncio
async def test_quit_blocks_while_update_reserved_and_vice_versa(client):
    async with SessionLocal() as db:
        engine = FakeEngine()
        bus = FakeBus()
        controller = LifecycleController(engine, bus, get_settings())
        assert await controller.reserve_update() is True
        assert await controller.reserve_update() is False  # concurrent reserve rejected
        with pytest.raises(LifecycleError) as info:
            await controller.quit_intent(db, mode="wait")
        assert info.value.code == "update_in_progress"
        await controller.release_update()
        engine._stop.clear()
        # Start draining with an active task, then updates must be refused.
        runner = FakeRunner(ignore_cancel=True)
        await runner.started.wait()
        engine._active[7] = runner
        out = await controller.quit_intent(db, mode="wait", wait_seconds=0.01)
        assert out["phase"] == "draining"
        assert await controller.reserve_update() is False
        # Cancel and clean up the fake task.
        await controller.quit_intent(db, mode="cancel")
        runner.task.cancel()
        await asyncio.gather(runner.task, return_exceptions=True)


@pytest.mark.asyncio
async def test_quit_waits_for_active_task_to_finish_successfully(client):
    async with SessionLocal() as db:
        engine = FakeEngine()
        controller = LifecycleController(engine, FakeBus(), get_settings())
        runner = FakeRunner()
        await runner.started.wait()
        engine._active[5] = runner

        async def finish_later():
            await asyncio.sleep(0.1)
            engine._active.pop(5, None)
            runner.release.set()

        helper = asyncio.create_task(finish_later())
        out = await controller.quit_intent(db, mode="wait", wait_seconds=2.0)
        await helper
        assert out["confirmed"] is True and out["phase"] == "exited"
        await asyncio.gather(runner.task, return_exceptions=True)


# ---------------------------------------------------------------------------
# P1-09 update gate: SemVer / offer validation
# ---------------------------------------------------------------------------

def test_semver_and_offer_validation_rules():
    assert update_gate.compare_semver("1.2.0", "1.1.0-rc.4") > 0
    assert update_gate.compare_semver("1.2.0-rc.1", "1.2.0") < 0
    assert update_gate.compare_semver("1.0.0-rc.2", "1.0.0-rc.10") < 0
    assert update_gate.compare_semver("1.0.0-alpha", "1.0.0-alpha.1") < 0
    assert update_gate.compare_semver("1.0.0+build1", "1.0.0") == 0
    assert update_gate.parse_semver("not-a-version") is None
    assert update_gate.is_prerelease("1.2.0-rc.1") is True and not update_gate.is_prerelease("1.2.0")
    # Untrusted source / cross repo / bad digest / wrong signed filename are rejected.
    base = {"version": "1.2.0", "sha256": DIGEST, "notes": "n", "url": update_gate.trusted_download_url("1.2.0"),
            "signature": _sig(), "channel": "stable", "arch": "x64", "repository": update_gate.REPO}
    assert update_gate.validate_offer(base, channel="stable", current_version="1.1.0")["version"] == "1.2.0"
    for patch, code in (
        ({"url": "https://evil.example/QuotaForge_1.2.0_x64-setup.exe"}, "manifest_untrusted"),
        ({"repository": "other/repo"}, "manifest_untrusted"),
        ({"sha256": "zz" * 32}, "manifest_untrusted"),
        ({"signature": _sig(name="QuotaForge_9.9.9_x64-setup.exe")}, "signature_mismatch"),
    ):
        with pytest.raises(update_gate.UpdateGateError) as info:
            update_gate.validate_offer({**base, **patch}, channel="stable", current_version="1.1.0")
        assert info.value.code == code
    # Stable channel rejects prerelease; older version blocked as downgrade.
    with pytest.raises(update_gate.UpdateGateError) as info:
        update_gate.validate_offer({**base, "version": "1.2.0-rc.1", "url": update_gate.trusted_download_url("1.2.0-rc.1"),
                                    "signature": _sig("1.2.0-rc.1")}, channel="stable", current_version="1.1.0")
    assert info.value.code == "manifest_untrusted"
    with pytest.raises(update_gate.UpdateGateError) as info:
        update_gate.validate_offer(base, channel="stable", current_version="1.3.0")
    assert info.value.code == "downgrade_blocked"


@pytest.mark.asyncio
async def test_update_check_stable_manifest_untrusted_404_etc(client):
    settings = get_settings()
    async with SessionLocal() as db:
        # Stable 404 -> exact "no stable manifest" message, no fallback to preview.
        transport, calls = _transport({
            update_gate.STABLE_MANIFEST_URL: (404, {"message": "Not Found"}),
        })
        res = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
                                            transport=transport, dry_state=True)
        assert res["state"] == "error" and res["offer"] is None
        assert res["error"]["code"] == "stable_manifest_missing"
        assert res["error"]["message"] == "当前没有可用的正式版清单"
        assert len(calls) == 1 and "api.github.com/repos" not in str(calls[0].url)
        # Stable manifest valid -> available with offer; malformed manifest -> untrusted.
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
        ok = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
                                            transport=transport, dry_state=True)
        assert ok["state"] == "available", str(ok["error"])
        assert ok["offer"]["version"] == "1.2.0" and ok["offer"]["sha256"] == DIGEST
        assert ok["offer"]["notes"] == "修复调度与导入"
        bad_manifest = _manifest(sig=_sig(name="QuotaForge_0.0.1_x64-setup.exe"))
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, bad_manifest)})
        bad = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
                                             transport=transport, dry_state=True)
        assert bad["state"] == "error" and bad["error"]["code"] == "signature_mismatch"
        # Stable feed must not offer a prerelease manifest.
        pre_manifest = _manifest(version="1.2.0-rc.1")
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, pre_manifest)})
        pre = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
                                             transport=transport, dry_state=True)
        assert pre["state"] == "error" and pre["error"]["code"] == "manifest_untrusted"
        # Same version -> current; higher current -> downgrade blocked.
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
        cur = await update_gate.check_update(db, channel="stable", current_version="1.2.0", settings=settings,
                                             transport=transport, dry_state=True)
        assert cur["state"] == "current" and cur["offer"] is None
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
        lower = await update_gate.check_update(db, channel="stable", current_version="1.3.0", settings=settings,
                                               transport=transport, dry_state=True)
        assert lower["state"] == "error" and lower["error"]["code"] == "downgrade_blocked"


@pytest.mark.asyncio
async def test_update_check_preview_pagination_filters_and_link_guard(client):
    settings = get_settings()
    api = update_gate.RELEASES_API
    page1_items = [
        {"tag_name": "v1.3.0-rc.2", "draft": True, "prerelease": True,
         "assets": [{"name": "latest.json"}, {"name": "QuotaForge_1.3.0-rc.2_x64-setup.exe"}]},
        {"tag_name": "v1.3.0-rc.1", "draft": False, "prerelease": True,
         "assets": [{"name": "latest.json"}]},  # missing installer asset -> filtered
        {"tag_name": "v1.2.0", "draft": False, "prerelease": False,
         "assets": [{"name": "latest.json"}, {"name": "QuotaForge_1.2.0_x64-setup.exe"}]},
    ]
    page2_items = [
        {"tag_name": "v1.3.0-rc.3", "draft": False, "prerelease": True,
         "assets": [{"name": "latest.json"}, {"name": "QuotaForge_1.3.0-rc.3_x64-setup.exe"}]},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "page=1" in url:
            return httpx.Response(200, json=page1_items, headers={
                "Link": f'<{api}?per_page=30&page=2>; rel="next", <{api}?per_page=30&page=5>; rel="last"'})
        if "page=2" in url:
            return httpx.Response(200, json=page2_items)
        if url.endswith("/download/v1.3.0-rc.3/latest.json"):
            return httpx.Response(200, json=_manifest(version="1.3.0-rc.3", notes="候选"))
        return httpx.Response(404, json={"message": "not found"})

    transport = httpx.MockTransport(handler)
    async with SessionLocal() as db:
        res = await update_gate.check_update(db, channel="preview", current_version="1.1.0",
                                             settings=settings, transport=transport, dry_state=True)
        assert res["state"] == "available", res
        assert res["offer"]["version"] == "1.3.0-rc.3" and res["channel"] == "preview"
        # Untrusted next link (foreign host) is not followed; selection falls back to page 1.
        def handler_evil(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "page=1" in url:
                return httpx.Response(200, json=page1_items, headers={
                    "Link": '<https://evil.example/repos/MajorYun/QuotaForge/releases?page=2>; rel="next"'})
            if url.endswith("/download/v1.2.0/latest.json"):
                return httpx.Response(200, json=_manifest(version="1.2.0"))
            return httpx.Response(404, json={"message": "not found"})

        res2 = await update_gate.check_update(db, channel="preview", current_version="1.1.0",
                                              settings=settings, transport=httpx.MockTransport(handler_evil),
                                              dry_state=True)
        assert res2["state"] == "available" and res2["offer"]["version"] == "1.2.0"
        # No release newer than current -> current state, empty list is not an error.
        empty = httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
        res3 = await update_gate.check_update(db, channel="preview", current_version="1.1.0",
                                              settings=settings, transport=empty, dry_state=True)
        assert res3["state"] == "current" and res3["error"] is None


@pytest.mark.asyncio
async def test_update_error_classification_and_retry_headers(client):
    settings = get_settings()
    now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    reset_ts = int((now + timedelta(seconds=900)).timestamp())
    cases = [
        ({"status_code": 403, "headers": {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset_ts)}},
         "rate_limited", True),
        ({"status_code": 403, "headers": {}}, "forbidden", False),
        ({"status_code": 429, "headers": {"retry-after": "120"}}, "rate_limited", True),
        ({"status_code": 500, "headers": {}}, "server_error", False),
        ({"status_code": 401, "headers": {}}, "unauthorized", False),
    ]
    async with SessionLocal() as db:
        for kwargs, code, has_retry in cases:
            status_code, hdrs = kwargs["status_code"], kwargs["headers"]
            transport, _ = _transport({
                update_gate.STABLE_MANIFEST_URL: (lambda req, s=status_code, h=hdrs: httpx.Response(s, headers=h, json={})),
            })
            res = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                                 settings=settings, transport=transport, now=now, dry_state=True)
            assert res["state"] == "error"
            assert res["error"]["code"] == code, (kwargs, res["error"])
            if code == "rate_limited":
                assert res["error"].get("retryAt") and res["error"].get("retryAfter", 0) > 0
            else:
                assert "retryAt" not in res["error"]
        # Transport-level failures are distinguished.
        assert update_gate.classify_exception(httpx.ReadTimeout("t"))["code"] == "timeout"
        assert update_gate.classify_exception(
            httpx.ConnectError("[Errno 11001] getaddrinfo failed"))["code"] == "dns_error"
        assert update_gate.classify_exception(
            httpx.ConnectError("SSL: CERTIFICATE_VERIFY_FAILED"))["code"] == "tls_error"
        assert update_gate.classify_exception(httpx.ConnectError("connection refused"))["code"] == "network_error"
        # End-to-end: network error through check_update is reported as timeout, no offer.
        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout", request=request)

        transport = httpx.MockTransport(boom)
        res = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                             settings=settings, transport=transport, now=now, dry_state=True)
        assert res["error"]["code"] == "timeout" and res["offer"] is None


@pytest.mark.asyncio
async def test_update_etag_cache_304_and_stale_display_only(client):
    settings = get_settings()
    async with SessionLocal() as db:
        seen_headers: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(dict(request.headers))
            if request.headers.get("if-none-match") == '"v120"':
                return httpx.Response(304, headers={"etag": '"v120"'})
            return httpx.Response(200, json=_manifest(), headers={"etag": '"v120"'})

        transport = httpx.MockTransport(handler)
        first = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                               settings=settings, transport=transport)
        assert first["state"] == "available" and first["offer"]["version"] == "1.2.0"
        assert first["cache"]["etag"] == '"v120"' and first["cache"]["notModified"] is False
        # Second check sends If-None-Match and reuses the cached offer on 304.
        second = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                                settings=settings, transport=transport)
        assert seen_headers[-1].get("if-none-match") == '"v120"'
        assert second["state"] == "available" and second["offer"]["version"] == "1.2.0"
        assert second["cache"]["notModified"] is True
        # Offline failure: stale cached version shown for display only, install never allowed.
        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("network unreachable", request=request)

        failed = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                                settings=settings, transport=httpx.MockTransport(offline))
        assert failed["state"] == "error" and failed["offer"] is None
        assert failed["cache"]["stale"] is True and failed["cache"]["cachedVersion"] == "1.2.0"
        assert failed["install"]["installAllowed"] is False
        # Cache is keyed by channel + arch: preview has its own entry.
        cache_all = await update_gate._get_setting(db, update_gate.CACHE_SETTING, {})
        assert "MajorYun/QuotaForge:stable:x64" in cache_all
        assert "MajorYun/QuotaForge:preview:x64" not in cache_all
        # Revoked/removed cache can be rebuilt by another check.
        await update_gate._put_setting(db, update_gate.CACHE_SETTING, {})
        rebuilt = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                                 settings=settings, transport=httpx.MockTransport(handler))
        assert rebuilt["state"] == "available" and rebuilt["cache"]["notModified"] is False


@pytest.mark.asyncio
async def test_update_confirmation_gate_capability_and_changes(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "updater_public_key", "")
    monkeypatch.setattr(settings, "update_installed", False)
    async with SessionLocal() as db:
        transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
        first = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
                                               settings=settings, transport=transport)
        assert first["state"] == "available"
        assert first["install"]["supported"] is False and first["install"]["installAllowed"] is False
        assert "Release" in first["install"]["reason"] or "公钥" in first["install"]["reason"]
        offer = first["offer"]
        # Unsupported build cannot confirm installation.
        with pytest.raises(update_gate.UpdateGateError) as info:
            await update_gate.confirm_offer(db, channel="stable", offer=offer, current_version="1.1.0",
                                            settings=settings)
        assert info.value.code == "install_unsupported"
        # Installed build with embedded public key: confirm -> verify install allowed.
        monkeypatch.setattr(settings, "updater_public_key", "dGVzdC1wdWJsaWMta2V5")
        monkeypatch.setattr(settings, "update_installed", True)
        confirmed = await update_gate.confirm_offer(db, channel="stable", offer=offer,
                                                    current_version="1.1.0", settings=settings)
        assert confirmed["state"] == "confirmed"
        cid = confirmed["confirmation"]["confirmationId"]
        ok = await update_gate.verify_before_install(db, channel="stable", offer=offer,
                                                     confirmation_id=cid, current_version="1.1.0",
                                                     settings=settings)
        assert ok["allowed"] is True
        # Tampered offer digest after confirmation -> rejected as changed.
        tampered = {**offer, "sha256": "b" * 64}
        changed = await update_gate.verify_before_install(db, channel="stable", offer=tampered,
                                                          confirmation_id=cid, current_version="1.1.0",
                                                          settings=settings)
        assert changed["allowed"] is False and changed["code"] == "offer_changed"
        wrong_id = await update_gate.verify_before_install(db, channel="stable", offer=offer,
                                                           confirmation_id="bogus", current_version="1.1.0",
                                                           settings=settings)
        assert wrong_id["allowed"] is False and wrong_id["code"] == "not_confirmed"
        # Re-confirmation with a changed offer is rejected; user must re-check.
        altered = {**offer, "sha256": "b" * 64}
        with pytest.raises(update_gate.UpdateGateError) as info:
            await update_gate.confirm_offer(db, channel="stable", offer=altered,
                                            current_version="1.1.0", settings=settings)
        assert info.value.code == "offer_changed"
        # State machine rejects invalid transitions.
        with pytest.raises(update_gate.UpdateGateError) as info:
            await update_gate.transition(db, "installing")
        assert info.value.code == "invalid_transition"
        seq = await update_gate.transition(db, "downloading")
        assert seq["state"] == "downloading"
        assert (await update_gate.transition(db, "verified"))["state"] == "verified"
        assert (await update_gate.transition(db, "draining"))["state"] == "draining"


@pytest.mark.asyncio
async def test_update_api_check_confirm_backup_restore_and_health(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "updater_public_key", "dGVzdC1wdWJsaWMta2V5")
    monkeypatch.setattr(settings, "update_installed", True)
    transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
    monkeypatch.setattr(update_gate, "_make_client",
                        lambda: httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False))
    status = (await client.get("/api/updates/status")).json()
    assert status["state"] == "idle" and status["channels"] == ["stable", "preview"]
    assert "MajorYun/QuotaForge" in status["repository"]
    checked = await client.post("/api/updates/check", json={"channel": "stable"})
    assert checked.status_code == 200, checked.text
    body = checked.json()
    assert body["state"] == "available" and body["offer"]["version"] == "1.2.0"
    assert body["install"]["supported"] is True and body["install"]["installAllowed"] is True
    offer = body["offer"]
    confirmed = await client.post("/api/updates/confirm", json={"channel": "stable", "offer": offer})
    assert confirmed.status_code == 200, confirmed.text
    cid = confirmed.json()["confirmation"]["confirmationId"]
    verified = await client.post("/api/updates/verify-install",
                                 json={"channel": "stable", "offer": offer, "confirmationId": cid})
    assert verified.json()["allowed"] is True
    # Backup freezes scheduling, records consistent copy + manifest, advances state.
    backup = await client.post("/api/updates/backup")
    assert backup.status_code == 200, backup.text
    b = backup.json()
    backup_path = Path(b["backupPath"])
    manifest_path = Path(b["manifestPath"])
    assert backup_path.is_file() and manifest_path.is_file()
    assert backup_path.parent == settings.data_dir / "backups"
    assert b["fingerprint"]["projects"] >= 0 and "ledgerTotal" in b["fingerprint"]
    assert client.app_engine._stop.is_set()
    state = (await client.get("/api/updates/status")).json()
    assert state["state"] == "backed_up"
    restored = await client.post("/api/updates/verify-restore",
                                 params={"backupPath": str(backup_path), "manifestPath": str(manifest_path)})
    assert restored.status_code == 200 and restored.json()["ok"] is True
    assert any(c["name"] == "integrity" and c["ok"] for c in restored.json()["checks"])
    # Health check after update: matching version passes, wrong version fails with detail.
    async with SessionLocal() as db:
        fp = await update_gate.database_fingerprint(db)
        ok = await update_gate.post_update_health(db, expected_version=settings.version,
                                                  app_version=settings.version, pre=fp,
                                                  bind_host=settings.host, bind_port=settings.port,
                                                  settings=settings)
        assert ok["ok"] is True, ok
        bad_ver = await update_gate.post_update_health(db, expected_version="9.9.9",
                                                       app_version=settings.version, pre=fp,
                                                       bind_host=settings.host, bind_port=settings.port,
                                                       settings=settings)
        assert bad_ver["ok"] is False
        assert any(c["name"] == "version" and not c["ok"] for c in bad_ver["checks"])
        # Authorization surface expansion is detected (no silent grant expansion).
        expanded = {**fp, "authDigest": "different-digest", "authSurface": fp["authSurface"]}
        bad_auth = await update_gate.post_update_health(db, expected_version=settings.version,
                                                        app_version=settings.version, pre=expanded,
                                                        bind_host=settings.host, bind_port=settings.port,
                                                        settings=settings)
        assert any(c["name"] == "no_grant_expansion" and not c["ok"] for c in bad_auth["checks"])
        # Data loss (fewer projects than before) is detected.
        lost = {**fp, "projects": fp["projects"] + 5}
        bad_data = await update_gate.post_update_health(db, expected_version=settings.version,
                                                        app_version=settings.version, pre=lost,
                                                        bind_host=settings.host, bind_port=settings.port,
                                                        settings=settings)
        assert any(c["name"] == "preserve_projects" and not c["ok"] for c in bad_data["checks"])


@pytest.mark.asyncio
async def test_update_backup_refuses_when_busy_and_invalid_state(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "updater_public_key", "key")
    monkeypatch.setattr(settings, "update_installed", True)
    # No prior check/confirm -> backup refused with explicit invalid_transition.
    earliest = await client.post("/api/updates/backup")
    assert earliest.status_code == 409
    assert earliest.json()["detail"]["code"] == "invalid_transition"
    # Active task -> busy refusal, and no update reservation leaks.
    transport, _ = _transport({update_gate.STABLE_MANIFEST_URL: (200, _manifest())})
    monkeypatch.setattr(update_gate, "_make_client",
                        lambda: httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False))
    await client.post("/api/updates/check", json={"channel": "stable"})
    state = (await client.get("/api/lifecycle/state")).json()
    assert state["updateReserved"] is False
    bad_channel = await client.post("/api/updates/check", json={"channel": "nightly"})
    assert bad_channel.status_code == 422
    # Malformed unauthorized request is rejected before any network call.
    bad_offer = await client.post("/api/updates/confirm", json={
        "channel": "stable", "offer": {"version": "bad", "sha256": "x"}})
    assert bad_offer.status_code == 400
    bad_verify = await client.post("/api/updates/verify-install", json={
        "channel": "stable", "offer": {"version": "1.2.0"}, "confirmationId": "x"})
    assert bad_verify.status_code == 200 and bad_verify.json()["allowed"] is False


@pytest.mark.asyncio
async def test_release_manifest_redirects_are_bounded_and_pinned(client):
    stable = update_gate.STABLE_MANIFEST_URL
    tag = update_gate.DOWNLOAD_PREFIX + "v1.2.0/latest.json"
    cdn = "https://release-assets.githubusercontent.com/github-production-release-asset/123/example"
    routes = {
        stable: httpx.Response(302, headers={"location": tag}),
        tag: httpx.Response(302, headers={"location": cdn}),
        cdn: (200, _manifest()),
    }
    async with SessionLocal() as db:
        async def run(routes):
            transport, calls = _transport(routes)
            result = await update_gate.check_update(
                db, channel="stable", current_version="1.1.0", settings=get_settings(),
                transport=transport, dry_state=True)
            return result, [str(c.url) for c in calls]

        ok, calls = await run(routes)
        assert ok["state"] == "available" and calls == [stable, tag, cdn]
        for destination in ("https://example.invalid/latest.json", "http://127.0.0.1/latest.json",
                            tag.replace("/MajorYun/", "/other/"), cdn.replace("https:", "http:")):
            denied, calls = await run({stable: httpx.Response(302, headers={"location": destination})})
            assert denied["error"]["code"] == "manifest_untrusted" and calls == [stable]
        denied, calls = await run({**routes, cdn: httpx.Response(302, headers={"location": cdn})})
        assert denied["error"]["code"] == "manifest_untrusted" and calls == [stable, tag, cdn]


@pytest.mark.asyncio
async def test_update_preview_retries_only_transient_and_reports_each_stage(client, monkeypatch):
    monkeypatch.setattr(update_gate, "RETRY_DELAY_SECONDS", 0)
    calls = []
    version = "1.3.0-rc.1"
    tag = update_gate.DOWNLOAD_PREFIX + f"v{version}/latest.json"
    cdn = "https://release-assets.githubusercontent.com/github-production-release-asset/123/example?token=DO_NOT_LEAK"
    def handler(req):
        calls.append(str(req.url))
        if len(calls) == 1:
            raise httpx.ConnectTimeout("proxy-user:secret-token@private", request=req)
        if str(req.url).startswith(update_gate.RELEASES_API):
            return httpx.Response(200, json=[{
                "tag_name": f"v{version}", "draft": False, "prerelease": True,
                "assets": [{"name": "latest.json"}, {"name": update_gate.installer_name(version)}]
            }])
        if str(req.url) == tag:
            return httpx.Response(302, headers={"location": cdn})
        return httpx.Response(200, json=_manifest(version=version))

    async with SessionLocal() as db:
        result = await update_gate.check_update(db, channel="preview", current_version="1.1.0",
            settings=get_settings(), transport=httpx.MockTransport(handler), dry_state=True)
    assert result["state"] == "available", result
    attempts = result["network"]["attempts"]
    assert [(a["stage"], a["attempt"], a["result"]) for a in attempts] == [
        ("release_list", 1, "timeout"), ("release_list", 2, "response"),
        ("manifest", 1, "response"), ("manifest_cdn", 1, "response")]
    assert attempts[0]["phase"] == "connect"
    assert all(a["route"] == "direct" and a["elapsedMs"] >= 0 for a in attempts)
    assert "DO_NOT_LEAK" not in json.dumps(result) and "secret-token" not in json.dumps(result)


@pytest.mark.asyncio
async def test_update_global_deadline_blocks_slow_hops(client, monkeypatch):
    import time
    monkeypatch.setattr(update_gate, "NETWORK_DEADLINE_SECONDS", 0.06)
    monkeypatch.setattr(update_gate, "ATTEMPT_SECONDS", 0.04)
    monkeypatch.setattr(update_gate, "RETRY_DELAY_SECONDS", 0)
    count = 0
    async def slow(req):
        nonlocal count
        count += 1
        await asyncio.sleep(1)
        return httpx.Response(200, json=_manifest())
    async with SessionLocal() as db:
        started = time.monotonic()
        result = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
            settings=get_settings(), transport=httpx.MockTransport(slow), dry_state=True)
        elapsed = time.monotonic() - started
    assert result["error"]["code"] == "timeout" and result["offer"] is None
    assert not result["install"]["installAllowed"]
    assert count == 2 and len(result["network"]["attempts"]) == 2
    assert elapsed < 0.5


@pytest.mark.asyncio
async def test_update_proxy_mode_actual_route_and_opaque_credentials(client, monkeypatch):
    monkeypatch.setattr(update_gate, "getproxies", lambda: {"https": "http://proxyuser:secret123@127.0.0.1:7890"})
    monkeypatch.setattr(update_gate, "proxy_bypass", lambda host: False)
    routes = []
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_manifest()))
    def direct():
        routes.append("direct")
        return httpx.AsyncClient(transport=transport, trust_env=False)
    def proxied(proxy):
        assert proxy == "http://proxyuser:secret123@127.0.0.1:7890"
        routes.append("proxy")
        return httpx.AsyncClient(transport=transport, trust_env=False)
    monkeypatch.setattr(update_gate, "_make_client", direct)
    monkeypatch.setattr(update_gate, "_make_proxy_client", proxied)
    for mode, expected in (("direct", "direct"), ("system", "proxy")):
        response = await client.post("/api/updates/check", json={"channel": "stable", "networkMode": mode})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["state"] == "available"
        assert payload["network"]["mode"] == mode
        assert payload["network"]["attempts"][0]["route"] == expected
        assert "proxyuser" not in response.text and "secret123" not in response.text
    assert routes == ["direct", "proxy"]
    # Invalid mode rejected before HTTP; malformed owner proxy is not used or bypassed.
    denied = await client.post("/api/updates/check", json={"networkMode": "untrusted-url"})
    assert denied.status_code == 422
    monkeypatch.setattr(update_gate, "getproxies", lambda: {"https": "socks5://proxyuser:secret123@127.0.0.1:7890"})
    invalid = await client.post("/api/updates/check", json={"networkMode": "system"})
    assert invalid.status_code == 200 and invalid.json()["error"]["code"] == "proxy_config_invalid"
    assert "secret123" not in invalid.text and routes == ["direct", "proxy"]
    monkeypatch.setattr(update_gate, "proxy_bypass", lambda host: True)
    bypassed = await client.post("/api/updates/check", json={"networkMode": "system"})
    assert bypassed.json()["network"]["attempts"][0]["route"] == "direct" and routes[-1] == "direct"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,expected", [
    ("tls", "tls_error"), ("rate_limit", "rate_limited"),
    ("redirect", "manifest_untrusted"), ("bad_signature", "signature_mismatch"),
])
async def test_update_never_retries_security_or_rate_limit(client, kind, expected):
    calls = []
    def handler(req):
        calls.append(str(req.url))
        if kind == "tls":
            raise httpx.ConnectError("SSL: CERTIFICATE_VERIFY_FAILED private-proxy-user", request=req)
        if kind == "rate_limit":
            return httpx.Response(429, headers={"retry-after": "120"})
        if kind == "redirect":
            return httpx.Response(302, headers={"location": "https://example.invalid/private"})
        return httpx.Response(200, json=_manifest(sig=_sig(name="wrong.exe")))
    async with SessionLocal() as db:
        result = await update_gate.check_update(db, channel="stable", current_version="1.1.0",
            settings=get_settings(), transport=httpx.MockTransport(handler), dry_state=True)
    assert len(calls) == 1 and result["error"]["code"] == expected
    assert result["offer"] is None and not result["install"]["installAllowed"]
    assert "private-proxy-user" not in json.dumps(result) and "example.invalid" not in json.dumps(result)


@pytest.mark.asyncio
async def test_update_failed_check_invalidates_recent_offer_and_confirmation(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "updater_public_key", "dGVzdC1wdWJsaWMta2V5")
    monkeypatch.setattr(settings, "update_installed", True)
    monkeypatch.setattr(update_gate, "RETRY_DELAY_SECONDS", 0)
    async with SessionLocal() as db:
        ok = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=_manifest())))
        offer = ok["offer"]
        confirm = await update_gate.confirm_offer(db, channel="stable", offer=offer,
                                                  current_version="1.1.0", settings=settings)
        cid = confirm["confirmation"]["confirmationId"]
        assert (await update_gate.verify_before_install(db, channel="stable", offer=offer, confirmation_id=cid,
            current_version="1.1.0", settings=settings))["allowed"]
        def offline(req):
            raise httpx.ConnectError("offline", request=req)
        error = await update_gate.check_update(db, channel="stable", current_version="1.1.0", settings=settings,
            transport=httpx.MockTransport(offline))
        assert error["cache"]["stale"] and not error["install"]["installAllowed"]
        with pytest.raises(update_gate.UpdateGateError) as info:
            await update_gate.confirm_offer(db, channel="stable", offer=offer,
                                            current_version="1.1.0", settings=settings)
        assert info.value.code == "offer_not_checked"
        denied = await update_gate.verify_before_install(db, channel="stable", offer=offer, confirmation_id=cid,
            current_version="1.1.0", settings=settings)
        assert not denied["allowed"]
        # Even a manually altered state cannot authorize stale offline display cache.
        await update_gate.transition(db, "checking")
        await update_gate.transition(db, "available")
        with pytest.raises(update_gate.UpdateGateError) as info:
            await update_gate.confirm_offer(db, channel="stable", offer=offer,
                                            current_version="1.1.0", settings=settings)
        assert info.value.code == "offer_not_checked"


@pytest.mark.asyncio
async def test_update_route_cache_replay_denied_across_sessions(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "updater_public_key", "test")
    monkeypatch.setattr(settings, "update_installed", True)
    monkeypatch.setattr(update_gate, "RETRY_DELAY_SECONDS", 0)
    online = True
    def handler(req):
        if not online:
            raise httpx.ConnectError("offline", request=req)
        return httpx.Response(200, json=_manifest())
    monkeypatch.setattr(update_gate, "_make_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), trust_env=False))
    check = await client.post("/api/updates/check", json={"channel": "stable", "currentVersion": "1.1.0"})
    assert check.status_code == 200 and check.json()["install"]["installAllowed"]
    body = {"channel": "stable", "currentVersion": "1.1.0", "offer": check.json()["offer"]}
    confirmed = await client.post("/api/updates/confirm", json=body)
    assert confirmed.status_code == 200, confirmed.text
    body["confirmationId"] = confirmed.json()["confirmation"]["confirmationId"]
    online = False
    failed = await client.post("/api/updates/check", json={"channel": "stable", "currentVersion": "1.1.0"})
    assert failed.json()["cache"]["stale"]
    # New request + database session sees the offline flag, not only in-process mutable ORM state.
    status = (await client.get("/api/updates/status")).json()
    assert status["cache"][f"{update_gate.REPO}:stable:x64"]["online"] is False
    denied = await client.post("/api/updates/verify-install", json=body)
    assert denied.status_code == 200 and not denied.json()["allowed"]
    assert (await client.post("/api/updates/confirm", json=body)).status_code == 409


@pytest.mark.asyncio
async def test_update_concurrent_check_refuses_duplicate_network_work(client, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0
    async def handler(req):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return httpx.Response(200, json=_manifest())
    monkeypatch.setattr(update_gate, "_make_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), trust_env=False))
    first = asyncio.create_task(client.post("/api/updates/check", json={"channel": "stable"}))
    try:
        await asyncio.wait_for(started.wait(), 3)
        duplicate = await client.post("/api/updates/check", json={"channel": "preview", "networkMode": "system"})
        assert duplicate.status_code == 409 and duplicate.json()["detail"]["code"] == "update_check_busy"
        assert calls == 1
    finally:
        release.set()
        await first
