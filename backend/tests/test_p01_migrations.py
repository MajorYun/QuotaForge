"""P0-12: migration chain, idempotent upgrade from legacy head, integrity and recovery."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND_DIR = Path(__file__).resolve().parents[1]
OLD_HEAD = "9d4e6f8a1b23"
NEW_HEAD = "5e8c68bc826b"
LEGACY_TABLES = (
    "projects", "teams", "tasks", "usage_records", "providers", "accounts",
)
NEW_TABLES = (
    "budget_policies", "budget_reservations", "usage_observations", "usage_postings",
    "usage_session_aliases", "control_intents", "run_snapshots",
    "session_bindings", "evidence", "review_decisions", "supply_reviews",
)


def _config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["sqlalchemy_url"] = url
    return cfg


def _url(db_path: Path) -> str:
    return f"sqlite:///{db_path.as_posix()}"


def _seed_legacy(db_path: Path) -> None:
    ts = "2026-01-01 00:00:00"
    end = "2026-01-01 00:05:00"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO providers (id, kind, name, display_name, enabled, is_mock, config, status, status_detail, created_at, updated_at)"
            " VALUES (1, 'mock', 'mock', 'Mock', 1, 1, '{}', 'ok', '', ?, ?)", (ts, ts))
        conn.execute(
            "INSERT INTO accounts (id, provider_id, label, external_id, auth_mode, credential_ref, status, status_detail,"
            " quota_type, quota_unit, quota_limit, quota_used_manual, quota_source, quota_updated_at, max_concurrency,"
            " config, created_at, updated_at) VALUES (1, 1, '历史账号', 'ext-1', 'none', NULL, 'ok', '', 'credits', 'credits',"
            " 100.0, 10.0, 'manual', NULL, 2, '{}', ?, ?)", (ts, ts))
        conn.execute(
            "INSERT INTO teams (id, name, description, created_at, updated_at) VALUES (1, '历史团队', 'desc', ?, ?)",
            (ts, ts))
        conn.execute(
            "INSERT INTO projects (id, name, path, description, base_branch, base_commit, team_id, source, code_dir, art_dir,"
            " test_command, status, created_at, updated_at) VALUES (1, '历史项目', '/tmp/legacy-proj', 'desc', 'main',"
            " 'abc123', 1, 'import', 'src', 'assets', NULL, 'active', ?, ?)", (ts, ts))
        conn.execute(
            "INSERT INTO tasks (id, project_id, team_id, plan_id, title, description, goal, acceptance_criteria, role_id,"
            " role_hint, depends_on, allowed_paths, deliverables, verify_commands, budget_limit, max_retries, retry_count,"
            " status, status_detail, error_code, priority, order_index, assigned_account_id, assigned_model_id, base_commit,"
            " branch, worktree_path, session_id, resume_requested, summary, test_report, audit_report, feedback, diff_stat,"
            " approved_at, merged_at, merge_commit, started_at, finished_at, created_at, updated_at)"
            " VALUES (1, 1, 1, NULL, '历史任务', 'desc', 'goal', '[]', NULL, 'developer', '[]', '[\"src/\"]',"
            " '[\"src/a.py\"]', '[]', 50.0, 1, 0, 'done', '完成', NULL, 1, 0, NULL, NULL, 'abc123', 'qf/task-1', NULL,"
            " NULL, 0, '', '{}', '{}', '[]', '{}', NULL, NULL, NULL, ?, ?, ?, ?)",
            (ts, end, ts, ts))
        conn.execute(
            "INSERT INTO usage_records (id, project_id, task_id, run_id, provider_id, account_id, model_id, role_id,"
            " tokens_in, tokens_out, credits, cost_usd, unit, source, is_estimated, note, recorded_at)"
            " VALUES (1, 1, 1, NULL, 1, 1, NULL, NULL, 120, 80, 12.5, 0.25, 'credits', 'provider_reported', 0,"
            " 'note', '2026-01-01 00:06:00')")
        # A pending legacy task run exercises recovery projections after upgrade.
        conn.execute(
            "INSERT INTO task_runs (id, task_id, attempt, phase, status, role_id, account_id, model_id, session_id,"
            " summary, error, usage, tests, audit, diff, started_at)"
            " VALUES (1, 1, 1, 'execute', 'succeeded', NULL, 1, NULL, 'sess-1', '', '', '{}', '{}', '{}', '', ?)", (ts,))
        conn.commit()


def _snapshot(db_path: Path) -> dict:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        out = {}
        for table in LEGACY_TABLES:
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        row = conn.execute("SELECT SUM(credits), SUM(cost_usd), SUM(tokens_in), SUM(tokens_out) FROM usage_records").fetchone()
        out["usage_sum"] = tuple(float(x) for x in row)
        out["task_row"] = dict(conn.execute(
            "SELECT title, status, allowed_paths, deliverables, budget_limit FROM tasks WHERE id = 1").fetchone())
        out["version"] = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        return out


def _integrity(db_path: Path) -> tuple[str, list]:
    with closing(sqlite3.connect(db_path)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    return integrity, fk


def test_single_head_and_linear_chain():
    script = ScriptDirectory.from_config(_config(_url(Path(":memory:"))))
    heads = script.get_heads()
    assert heads == [NEW_HEAD]
    seen = []
    rev = script.get_revision(NEW_HEAD)
    while rev is not None:
        seen.append(rev.revision)
        parents = rev.down_revision if isinstance(rev.down_revision, tuple) else (rev.down_revision,)
        assert len([p for p in parents if p]) <= 1, "migration chain must not branch"
        rev = script.get_revision(parents[0]) if parents and parents[0] else None
    assert seen[-1] == "fcac41c50705"
    assert OLD_HEAD in seen
    assert len(seen) == len(set(seen)) >= 8


def test_upgrade_from_old_head_preserves_data_and_verifies(tmp_path):
    old_db = tmp_path / "legacy.db"
    url = _url(old_db)
    command.upgrade(_config(url), OLD_HEAD)
    _seed_legacy(old_db)
    before = _snapshot(old_db)
    assert before["projects"] == 1 and before["teams"] == 1 and before["tasks"] == 1
    assert before["usage_sum"][0] == 12.5

    # Consistent backup of the legacy database before upgrading (rollback point).
    backup = tmp_path / "legacy-before-upgrade.db"
    with closing(sqlite3.connect(old_db)) as src, closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)

    command.upgrade(_config(url), "head")
    after = _snapshot(old_db)
    assert after["version"] == NEW_HEAD
    for table in LEGACY_TABLES:
        assert after[table] == before[table], f"{table} row count changed during migration"
    assert after["usage_sum"] == before["usage_sum"]
    assert after["task_row"] == before["task_row"]

    with closing(sqlite3.connect(old_db)) as conn:
        for table in NEW_TABLES:
            exists = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
            assert exists == 1, f"missing table {table}"
        # New columns get safe defaults for existing rows (no silent grants or auto-run).
        task_cols = {r[1]: r for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        assert "execution_plan" in task_cols
        task_row = conn.execute("SELECT execution_plan, revision FROM tasks WHERE id = 1").fetchone()
        assert task_row[0] in ("{}", '{}') and task_row[1] == 1
        team_cols = {r[1]: r for r in conn.execute("PRAGMA table_info(teams)").fetchall()}
        assert "archived_at" in team_cols and "revision" in team_cols
        team_row = conn.execute("SELECT archived_at, revision FROM teams WHERE id = 1").fetchone()
        assert team_row[0] is None and team_row[1] == 1
        # Legacy usage rows stay untouched; the ledger tables start empty (no double count).
        for ledger_table in ("usage_observations", "usage_postings"):
            assert conn.execute(f"SELECT COUNT(*) FROM {ledger_table}").fetchone()[0] == 0

    # Idempotent re-run of upgrade head does not alter data or schema version.
    command.upgrade(_config(url), "head")
    again = _snapshot(old_db)
    assert again == after
    integrity, fk = _integrity(old_db)
    assert integrity == "ok" and fk == []

    # Downgrade one batch and re-upgrade keeps the legacy rows and integrity (expand-contract safe).
    command.downgrade(_config(url), OLD_HEAD)
    downgraded = _snapshot(old_db)
    assert downgraded["version"] == OLD_HEAD
    for table in LEGACY_TABLES:
        assert downgraded[table] == before[table]
    assert downgraded["usage_sum"] == before["usage_sum"]
    command.upgrade(_config(url), "head")
    assert _integrity(old_db) == ("ok", [])

    # Recovery drill: restoring the pre-upgrade copy yields a consistent legacy database.
    restored = tmp_path / "restored.db"
    with closing(sqlite3.connect(backup)) as src, closing(sqlite3.connect(restored)) as dst:
        src.backup(dst)
    assert _integrity(restored) == ("ok", [])
    restored_snap = _snapshot(restored)
    assert restored_snap["version"] == OLD_HEAD
    assert restored_snap["usage_sum"] == before["usage_sum"]
    assert restored_snap["projects"] == before["projects"]


def test_empty_database_upgrade_and_repeat(tmp_path):
    db = tmp_path / "empty.db"
    url = _url(db)
    cfg = _config(url)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # repeat upgrade is a no-op
    assert _integrity(db) == ("ok", [])
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == NEW_HEAD
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in LEGACY_TABLES + NEW_TABLES:
            assert table in tables
        # Every new table starts empty; unknown legacy state stays unknown (no fake zero rows).
        for table in NEW_TABLES:
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
