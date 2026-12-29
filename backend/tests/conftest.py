"""Pytest fixtures: isolated data dir, fresh migrated database, live engine, ASGI client."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
import pytest_asyncio

ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = ROOT / ".tmp" / "pytest-data"
DATA_DIR = TMP_ROOT / "data"
WORKSPACE_DIR = TMP_ROOT / "projects"

shutil.rmtree(TMP_ROOT, ignore_errors=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

os.environ["QF_DATA_DIR"] = str(DATA_DIR)
os.environ["QF_WORKSPACE_DIR"] = str(WORKSPACE_DIR)
os.environ["QF_SECRET_BACKEND"] = "vault"
os.environ["QF_MOCK_STEP_DELAY"] = "0.01"
os.environ["QF_MAX_PARALLEL"] = "2"
os.environ["QF_REQUIRE_MERGE_APPROVAL"] = "true"

from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, engine as db_engine  # noqa: E402
from app.events import bus  # noqa: E402
from app.main import app, run_migrations  # noqa: E402
from app.services.engine import Engine  # noqa: E402
from app.services.seed import seed_defaults  # noqa: E402


@pytest.fixture(scope="session")
def project_tmp() -> Path:
    path = TMP_ROOT / "test-projects"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest_asyncio.fixture
async def client():
    await db_engine.dispose()
    for item in DATA_DIR.glob("*"):
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            item.unlink(missing_ok=True)
    run_migrations()
    async with SessionLocal() as db:
        await seed_defaults(db)
    engine = Engine(SessionLocal, get_settings(), bus)
    app.state.engine = engine
    app.state.bus = bus
    await engine.start()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        ac.app_engine = engine  # type: ignore[attr-defined]
        yield ac
    await engine.stop()
    await db_engine.dispose()


def pytest_sessionfinish(session, exitstatus):  # pragma: no cover - cleanup hook
    pass
