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

from app.main import app  # noqa: E402
import uvicorn  # noqa: E402


def main() -> None:
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--qf-tools"]:
        from app.services.tool_bridge import serve
        asyncio.run(serve(sys.argv[2:]))
        return
    host = os.environ.get("QF_HOST", "127.0.0.1")
    port = int(os.environ.get("QF_PORT", "8765"))
    level = os.environ.get("QF_LOG_LEVEL", "info").lower()
    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                print("QF_SIDECAR_READY", flush=True)

    server = DesktopServer(uvicorn.Config(app, host=host, port=port, log_level=level, access_log=False))
    if sys.argv[1:2] == ["--desktop"]:
        def monitor_parent():
            for line in sys.stdin:
                if line.strip() == "shutdown":
                    break
            server.should_exit = True

        threading.Thread(target=monitor_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
