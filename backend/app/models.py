"""SQLAlchemy ORM models for QuotaForge."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .utils import utcnow


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Provider(TimestampMixin, Base):
    __tablename__ = "providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # mock / codex / workbuddy / openai_compatible
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="unknown", nullable=False)
    status_detail: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Account(TimestampMixin, Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    external_id: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(40), default="none", nullable=False)
    credential_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="unknown", nullable=False)
    status_detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    quota_type: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    quota_unit: Mapped[str] = mapped_column(String(20), default="credits", nullable=False)
    quota_limit: Mapped[float | None] = mapped_column(Float, nullable=True)
    quota_used_manual: Mapped[float | None] = mapped_column(Float, nullable=True)
    quota_source: Mapped[str] = mapped_column(String(30), default="unknown", nullable=False)
    quota_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class ModelRecord(Base):
    __tablename__ = "models"
    __table_args__ = (UniqueConstraint("provider_id", "model_key", name="uq_model_provider_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"), nullable=False, index=True)
    model_key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reasoning_levels: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    capabilities: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


    def security_metadata(self):
        """Stable model behavior/source metadata; display labels are not authority."""
        return (self.context_window, tuple(sorted(self.reasoning_levels or [])), self.supports_tools,
                tuple(sorted(self.capabilities or [])), self.available, self.source)


class Team(TimestampMixin, Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Role(TimestampMixin, Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=True, index=True)
    template_key: Mapped[str] = mapped_column(String(60), default="custom", nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    provider_id: Mapped[int | None] = mapped_column(ForeignKey("providers.id", ondelete="SET NULL"), nullable=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"), nullable=True)
    reasoning_level: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)
    allowed_tools: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    permissions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    budget_limit: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class RoleVersion(Base):
    __tablename__ = "role_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    note: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    path: Mapped[str] = mapped_column(String(600), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    base_branch: Mapped[str] = mapped_column(String(120), default="main", nullable=False)
    base_commit: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="new", nullable=False)  # new / import
    code_dir: Mapped[str] = mapped_column(String(120), default="src", nullable=False)
    art_dir: Mapped[str] = mapped_column(String(120), default="assets", nullable=False)
    test_command: Mapped[str | None] = mapped_column(String(400), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)


class Plan(TimestampMixin, Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    requirement: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)  # draft/confirmed/rejected
    planner: Mapped[str] = mapped_column(String(30), default="rule_based", nullable=False)
    raw: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    goal: Mapped[str] = mapped_column(Text, default="", nullable=False)
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    role_id: Mapped[int | None] = mapped_column(ForeignKey("roles.id", ondelete="SET NULL"), nullable=True)
    role_hint: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    depends_on: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    allowed_paths: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    deliverables: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    verify_commands: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    budget_limit: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_retries: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    status_detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    assigned_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    assigned_model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"), nullable=True)

    base_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(160), nullable=True)
    worktree_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    resume_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    test_report: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    audit_report: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    feedback: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    diff_stat: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    execution_plan: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    merge_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskRun(Base):
    __tablename__ = "task_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    phase: Mapped[str] = mapped_column(String(20), default="execute", nullable=False)  # execute / audit
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)  # running/succeeded/failed/cancelled/interrupted
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    worktree_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(160), nullable=True)
    base_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    usage: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    tests: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    audit: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    diff: Mapped[str] = mapped_column(Text, default="", nullable=False)


class TaskEvent(Base):
    __tablename__ = "task_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    level: Mapped[str] = mapped_column(String(12), default="info", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="code", nullable=False)  # code/doc/art/test_report
    path: Mapped[str] = mapped_column(String(600), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    credits: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(20), default="credits", nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="provider_reported", nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # approve / reject / plan_confirm
    actor: Mapped[str] = mapped_column(String(60), default="user", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class QuotaBlock(Base):
    """Unified quota block: percentage windows, credits, tokens or money.

    An account can own several blocks (e.g. a Codex account holds the 5-hour
    window, the weekly window and the spend-control limit; a credit account
    holds a points balance and an expiry). Every block records where its data
    came from so official data, manual entries and estimates stay distinct.
    """

    __tablename__ = "quota_blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    block_key: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # percent_window | credits | tokens | money
    label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="percent", nullable=False)  # percent | credits | tokens | usd | cny
    limit_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    used_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    remaining_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    remaining_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    window_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resets_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reset_credits_available: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)  # provider_reported | manual | estimated | simulated
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class QuotaSnapshot(Base):
    """Historical quota state kept for trend display and verification."""

    __tablename__ = "quota_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_key: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(30), default="provider_reported", nullable=False)
    data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class MCPServer(TimestampMixin, Base):
    """Model Context Protocol server registry entry (stdio only; no fake connections)."""

    __tablename__ = "mcp_servers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    transport: Mapped[str] = mapped_column(String(20), default="stdio", nullable=False)
    command: Mapped[list] = mapped_column(JSON, default=list, nullable=False)  # argv array, never a shell string
    args: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    cwd: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # {"env": {KEY: value|secret-ref}}
    allowed_tools: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)  # unknown|connected|error|unsupported
    status_detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    server_info: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    tools: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # optional TrustedSource link
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class EventCursor(Base):
    """Reserved for future multi-consumer event offsets (kept minimal)."""

    __tablename__ = "event_cursors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consumer: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    last_event_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class TrustedSource(TimestampMixin, Base):
    """Security governance record for an extension source (repository, skill pack, connector).

    ``signature_state`` is honest: when no signing pipeline exists it stays
    ``unknown`` and the UI shows "未核验" rather than a green check.
    """

    __tablename__ = "trusted_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(40), default="extension", nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    publisher: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    commit: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    checksum: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    signature: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    signature_state: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)
    review_state: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    dependencies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pinned_version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    scan_state: Mapped[str] = mapped_column(String(20), default="not_run", nullable=False)
    scan_detail: Mapped[str] = mapped_column(Text, default="", nullable=False)


class SecurityAuditEvent(Base):
    """Append-only security audit log (sensitive values are redacted)."""

    __tablename__ = "security_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), default="permission", nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), default="info", nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(60), default="user", nullable=False)
    subject: Mapped[str] = mapped_column(String(160), default="", nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scope: Mapped[str] = mapped_column(String(80), default="global", nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), default="ok", nullable=False)
    extra: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class SecurityApproval(TimestampMixin, Base):
    """Operation approval grant: the backend checks it before enabling risky targets.

    ``state`` is one of ``pending`` / ``approved`` / ``rejected`` / ``expired``.
    Only ``approved`` grants that match the exact action, target and scope are
    honoured (see ``services.policy.approval_matches``).
    """

    __tablename__ = "security_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(160), default="", nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(80), default="global", nullable=False)
    risk: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)
    requested_permission: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    decided_by: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# Phase 3 extension: managed skills, scopes, version snapshots, connectors
# ---------------------------------------------------------------------------
class SkillRecord(TimestampMixin, Base):
    """A managed (installed / imported) skill pack stored under ``<data_dir>/skills/<key>``."""

    __tablename__ = "skill_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(40), default="development", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scenarios: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    example: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(40), default="managed", nullable=False)
    source_ref: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    license: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    dependencies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    platforms: Mapped[list] = mapped_column(JSON, default=lambda: ["windows", "macos", "linux"], nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class SkillVersionRecord(Base):
    """Version snapshot of a managed skill (files are copied under ``<data_dir>/skill_history``)."""

    __tablename__ = "skill_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    snapshot_dir: Mapped[str] = mapped_column(String(500), nullable=False)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SkillScope(TimestampMixin, Base):
    """Per-skill enable scope: experts (roles) and projects allowed to use the skill."""

    __tablename__ = "skill_scopes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expert_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    project_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class McpVersion(Base):
    """Snapshot of an MCP server configuration (never contains secrets, only env key names)."""

    __tablename__ = "mcp_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    server_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class TrustedSourceVersion(Base):
    """Snapshot of a trusted source's metadata for diff / rollback."""

    __tablename__ = "trusted_source_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ConnectorRecord(TimestampMixin, Base):
    """External connector state (credential reference lives in SecretStore, never in DB)."""

    __tablename__ = "connectors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="unauthorized", nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(20), default="token", nullable=False)
    credential_ref: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class ExtensionInstallRecord(TimestampMixin, Base):
    """Installed extension record from the trusted-source catalog."""

    __tablename__ = "extension_installs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    version: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="installed", nullable=False)
    local_dir: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    files: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


# ---------------------------------------------------------------------------
# P0-07/08: append-only usage ledger and hard budget reservations
# ---------------------------------------------------------------------------
class UsageObservation(Base):
    """Append-only raw usage evidence. Never mutate; derive postings from it."""

    __tablename__ = "usage_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    phase: Mapped[str | None] = mapped_column(String(30), nullable=True)
    session_ref: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    event_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    epoch: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metric: Mapped[str] = mapped_column(String(60), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(30), default="tokens", nullable=False)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    basis: Mapped[str] = mapped_column(String(30), default="delta", nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="provider_reported", nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), default="reported", nullable=False)
    price_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="posted", nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class UsagePosting(Base):
    """Rebuildable accounting entries derived from observations (delta amounts)."""

    __tablename__ = "usage_postings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    observation_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    call_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    session_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    metric: Mapped[str] = mapped_column(String(60), nullable=False)
    delta: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    basis: Mapped[str] = mapped_column(String(30), nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    price_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reversed_of_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    legacy_id: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class UsageSessionAlias(Base):
    """Map provisional platform session/thread ids to one stable identity."""

    __tablename__ = "usage_session_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provisional: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    stable: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BudgetPolicy(Base):
    """Versioned hard cap per scope/unit/currency/window. cap 0 means hard stop."""

    __tablename__ = "budget_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # task/account/project/global/role/model/grant
    scope_id: Mapped[str] = mapped_column(String(80), default="", nullable=False, index=True)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)  # tokens/credits/money/calls
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    window: Mapped[str] = mapped_column(String(20), default="total", nullable=False)
    cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Reservation(Base):
    """Outstanding upper-bound reservation for one call against one policy."""

    __tablename__ = "budget_reservations"
    __table_args__ = (UniqueConstraint("call_id", "policy_id", name="uq_reservation_call_policy"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    policy_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    consumed: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="reserved", nullable=False, index=True)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ControlIntent(Base):
    """Idempotent control commands for tasks (pause/resume/cancel/steer)."""

    __tablename__ = "control_intents"
    __table_args__ = (UniqueConstraint("task_id", "command_id", name="uq_control_task_command"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    command_id: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str] = mapped_column(String(60), default="user", nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="accepted", nullable=False)
    result: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RunSnapshot(Base):
    """Immutable per-run execution snapshot: resolved params, guard limits, call binding."""

    __tablename__ = "run_snapshots"
    __table_args__ = (UniqueConstraint("run_id", name="uq_run_snapshot_run"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    phase: Mapped[str] = mapped_column(String(20), default="execute", nullable=False)
    provider_kind: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_key: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tier: Mapped[str] = mapped_column(String(4), default="S", nullable=False)
    params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    guard: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    call_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    session_binding_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SessionBinding(Base):
    """Isolation key for provider conversations (project/base/permission/model/purpose)."""

    __tablename__ = "session_bindings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    chain_id: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(30), default="execute", nullable=False)
    role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    permission_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    provider_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_key: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    worktree_base: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    provider_session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False, index=True)
    decision: Mapped[str] = mapped_column(String(24), default="new", nullable=False)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Evidence(Base):
    """Auditable evidence row linked to a task/run (files, tests, review, guard)."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    review_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # file/test/review/guard/manifest/params
    path: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    command: Mapped[str] = mapped_column(Text, default="", nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="engine", nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class ReviewDecision(Base):
    """Independent review conclusion bound to base/head/diff digest."""

    __tablename__ = "review_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewer_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    reviewer_role: Mapped[str] = mapped_column(String(30), nullable=False)  # security_review / code_review
    reviewer_role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    executor_role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    head_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    diff_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    checks: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    findings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False)  # pass / changes_requested / blocked / invalid
    report: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    invalid_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    legacy_format: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class SupplyReview(Base):
    """Review cache row for installing/updating/enabling third-party content."""

    __tablename__ = "supply_reviews"
    __table_args__ = (UniqueConstraint("item_key", name="uq_supply_review_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    item_key: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    source: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    commit: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    artifact_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="discovered", nullable=False, index=True)
    cache_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    policy_version: Mapped[str] = mapped_column(String(30), default="v1", nullable=False)
    checks: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    findings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    data_scope: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    approved_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
