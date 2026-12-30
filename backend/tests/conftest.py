"""Pytest fixtures: isolated data dir, fresh migrated database, live engine, ASGI client."""
from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

import pytest
import pytest_asyncio

ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = ROOT / ".tmp" / "pytest-data"
# A fresh data dir per pytest run avoids deleting the previous SQLite file, which is slow
# and can be blocked on Windows (file still held / sandbox recycle-bin policy). The app's
# Settings cache is already bound to the env vars below when ``app.config`` is imported,
# so the run directory must be chosen before any ``app`` import.
RUN_ID = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
DATA_DIR = TMP_ROOT / "data" / RUN_ID
# Test projects MUST live outside the repository: a project directory inside this git
# worktree inherits the repository's .git (``git init`` is skipped because it already
# looks like a repo), so project git operations would commit/worktree the real repo.
# The system temp dir is outside any repo, and pytest cleans its own temp trees.
WORKSPACE_DIR = Path(tempfile.gettempdir()) / "quotaforge-pytest" / "projects" / RUN_ID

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
from app.providers.mock import MockAdapter  # noqa: E402

# The sandbox blocks bulk file deletion per session (>=50 unlinks triggers a safe-delete
# guard). A full pytest run deletes 100+ mock checkpoint files; they live in this run's
# isolated DATA_DIR and session ids are unique, so keeping them does not affect test
# correctness and keeps the whole suite runnable in the sandbox.
MockAdapter._clear_checkpoint = lambda self, session_id: None  # type: ignore[method-assign]


def _git(args: list[str]) -> str:
    import subprocess

    res = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True)
    return res.stdout if res.returncode == 0 else ""


def _cleanup_repo_task_dir() -> None:
    """Remove qf/task-* worktrees/branches leaked into the workspace repo by tests.

    Test projects live under ``.tmp/pytest-data/...`` inside this git repository, so a
    project that is not ``git init``-ed on its own inherits this repo as its git dir.
    """
    leaked = False
    for line in _git(["worktree", "list", "--porcelain"]).splitlines():
        if line.startswith("worktree ") and "pytest-data" in line:
            leaked = True
            _git(["worktree", "remove", "--force", line[len("worktree "):].strip()])
    _git(["worktree", "prune"])
    for br in _git(["branch", "--list", "qf/*", "--format=%(refname:short)"]).splitlines():
        if br.strip():
            leaked = True
            _git(["branch", "-D", br.strip()])
    if leaked:
        _git(["worktree", "prune"])


def _git(args: list[str]) -> str:
    import subprocess

    res = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True)
    return res.stdout if res.returncode == 0 else ""


def _cleanup_repo_task_dir() -> None:
    """Remove qf/task-* worktrees/branches leaked into the workspace repo by tests.

    Test projects live under ``.tmp/pytest-data/...`` inside this git repository, so a
    project that is not ``git init``-ed on its own inherits this repo as its git dir.
    """
    leaked = False
    for line in _git(["worktree", "list", "--porcelain"]).splitlines():
        if line.startswith("worktree ") and "pytest-data" in line:
            leaked = True
            _git(["worktree", "remove", "--force", line[len("worktree "):].strip()])
    _git(["worktree", "prune"])
    for br in _git(["branch", "--list", "qf/*", "--format=%(refname:short)"]).splitlines():
        if br.strip():
            leaked = True
            _git(["branch", "-D", br.strip()])
    if leaked:
        _git(["worktree", "prune"])


@pytest.fixture(scope="session")
def project_tmp() -> Path:
    # Fresh per run, like DATA_DIR: project creation requires an empty directory and
    # leftovers from a previous run must not leak into this one.
    path = WORKSPACE_DIR / "test-projects"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest_asyncio.fixture
async def client():
    await db_engine.dispose()
    # Hard reset of the run's SQLite database instead of unlinking it: on Windows a delete
    # can fail while a handle is still closing, while truncating an unopened file is safe.
    for db_file in DATA_DIR.glob("quotaforge.db*"):
        with open(db_file, "wb"):
            pass
    run_migrations()
    async with SessionLocal() as db:
        await seed_defaults(db)
    engine = Engine(SessionLocal, get_settings(), bus)
    app.state.engine = engine
    app.state.bus = bus
    await engine.start()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            ac.app_engine = engine  # type: ignore[attr-defined]
            yield ac
    finally:
        await engine.stop()
        _cleanup_repo_task_dir()
        await db_engine.dispose()


def pytest_sessionfinish(session, exitstatus):  # pragma: no cover - cleanup hook
    pass
