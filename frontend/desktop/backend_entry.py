"""Frozen sidecar entry point for the QuotaForge local backend.

Built by PyInstaller into `quotaforge-backend-<target-triple>.exe` and started by the
Tauri desktop shell. It only binds 127.0.0.1 and serves both the REST/WS API and, when
QF_FRONTEND_DIST is set, the built SPA for same-origin access inside the WebView.
"""
from __future__ import annotations

import multiprocessing
import os

from app.main import app  # noqa: E402
import uvicorn  # noqa: E402


def main() -> None:
    multiprocessing.freeze_support()
    host = os.environ.get("QF_HOST", "127.0.0.1")
    port = int(os.environ.get("QF_PORT", "8765"))
    level = os.environ.get("QF_LOG_LEVEL", "info").lower()
    uvicorn.run(app, host=host, port=port, log_level=level, access_log=False)


if __name__ == "__main__":
    main()
