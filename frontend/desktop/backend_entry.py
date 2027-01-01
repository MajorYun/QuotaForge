"""Frozen sidecar entry point for the QuotaForge local backend.

Built by PyInstaller into `quotaforge-backend-<target-triple>.exe` and started by the
Tauri desktop shell. It only binds 127.0.0.1 and serves both the REST/WS API and, when
QF_FRONTEND_DIST is set, the built SPA for same-origin access inside the WebView.
"""
from __future__ import annotations

import asyncio
import sys
import multiprocessing
import threading
import os

import uvicorn  # noqa: E402


def main() -> None:
    multiprocessing.freeze_support()
    if sys.argv[1:] == ["--ceo-forward"]:
        from app.ceo_forward import forward
        return forward()
    from app.main import app
    if sys.argv[1:2] == ["--qf-tools"]:
        from app.services.tool_bridge import serve
        asyncio.run(serve(sys.argv[2:]))
        return
    if sys.argv[1:2] == ["--dot"]:
        from app.dot import main as client
        del sys.argv[1]
        if "serve" in sys.argv or not sys.argv[1:]:
            raise SystemExit("Use the desktop Dot panel to enable access")
        client()
        return
    host = "127.0.0.1"
    port = int(os.environ.get("QF_PORT", "8765"))
    if sys.argv[1:2] != ["--desktop"]:
        raise SystemExit("Launch through the QuotaForge desktop")
    from app.desktop_session import protect
    protect(app, sys.stdin.readline().strip(), port)
    level = os.environ.get("QF_LOG_LEVEL", "info").lower()
    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                self.loop = asyncio.get_running_loop()
                print("QF_SIDECAR_READY", flush=True)

    server = DesktopServer(uvicorn.Config(app, host=host, port=port, log_level=level, access_log=False, proxy_headers=False, timeout_graceful_shutdown=2))
    if sys.argv[1:2] == ["--desktop"]:
        server.updating = False
        def monitor_parent():
            for line in sys.stdin:
                if line.strip() == "update":
                    future = asyncio.run_coroutine_threadsafe(app.state.engine.reserve_update(), server.loop)
                    if not future.result():
                        print("QF_UPDATE_BUSY", flush=True)
                        continue
                    server.updating = True
                    break
                if line.strip() == "shutdown":
                    break
            server.should_exit = True

        threading.Thread(target=monitor_parent, daemon=True).start()
    server.run()
    if server.updating:
        import sqlite3
        import uuid
        from contextlib import closing
        from app.config import get_settings
        path = get_settings().data_dir / "quotaforge.db"
        backup = path.with_name(f"pre-update-{uuid.uuid4().hex}.db")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Backup integrity check failed")


if __name__ == "__main__":
    main()
