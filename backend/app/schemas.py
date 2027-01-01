"""Pydantic request models for the REST API."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ProviderCreate(BaseModel):
    kind: Literal["mock", "codex", "workbuddy", "openai_compatible"]
    name: Optional[str] = None
    display_name: Optional[str] = None
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class ProviderUpdate(BaseModel):
    display_name: Optional[str] = None
    enabled: Optional[bool] = None
    config: Optional[dict[str, Any]] = None


class ModelCreate(BaseModel):
    model_key: str = Field(min_length=1, max_length=160)
    display_name: Optional[str] = None
    context_window: Optional[int] = None
    reasoning_levels: list[str] = Field(default_factory=lambda: ["low", "medium", "high"])
    supports_tools: bool = True
    capabilities: list[str] = Field(default_factory=lambda: ["chat"])
    available: bool = True


class AccountCreate(BaseModel):
    provider_id: int
    label: str = Field(min_length=1, max_length=120)
    auth_mode: str = "none"
    credential: Optional[str] = None
    external_id: str = ""
    quota_type: str = "unknown"
    quota_unit: str = "credits"
    quota_limit: Optional[float] = None
    quota_used_manual: Optional[float] = None
    max_concurrency: int = Field(default=2, ge=1, le=16)
    config: dict[str, Any] = Field(default_factory=dict)


class AccountUpdate(BaseModel):
    label: Optional[str] = None
    external_id: Optional[str] = None
    auth_mode: Optional[str] = None
    credential: Optional[str] = None
    quota_type: Optional[str] = None
    quota_unit: Optional[str] = None
    quota_limit: Optional[float] = None
    quota_used_manual: Optional[float] = None
    quota_source: Optional[str] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=16)
    config: Optional[dict[str, Any]] = None


class CredentialUpdate(BaseModel):
    credential: str = Field(min_length=1)


class RoleBindingIn(BaseModel):
    template_key: str
    provider_id: Optional[int] = None
    account_id: Optional[int] = None
    model_id: Optional[int] = None


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    account_id: Optional[int] = None
    bindings: list[RoleBindingIn] = Field(default_factory=list)
    empty_roles: bool = False


class TeamUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    expected_revision: Optional[int] = None


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    template_key: str = "custom"
    title: str = ""
    description: str = ""
    system_prompt: str = Field(min_length=1)
    provider_id: Optional[int] = None
    account_id: Optional[int] = None
    model_id: Optional[int] = None
    reasoning_level: str = "medium"
    allowed_tools: list[str] = Field(default_factory=list)
    permissions: dict[str, Any] = Field(default_factory=dict)
    budget_limit: Optional[float] = None
    max_concurrency: int = Field(default=1, ge=1, le=16)


class RoleUpdate(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    provider_id: Optional[int] = None
    account_id: Optional[int] = None
    model_id: Optional[int] = None
    clear_binding: bool = False
    reasoning_level: Optional[str] = None
    allowed_tools: Optional[list[str]] = None
    permissions: Optional[dict[str, Any]] = None
    budget_limit: Optional[float] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=16)
    note: str = ""


class RoleCopy(BaseModel):
    team_id: Optional[int] = None
    name: Optional[str] = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    path: str = Field(min_length=1)
    description: str = ""
    source: Literal["new", "import"] = "new"
    base_branch: Optional[str] = None
    base_commit: Optional[str] = None
    team_id: Optional[int] = None
    code_dir: str = "src"
    art_dir: str = "assets"
    test_command: Optional[str] = None


class GitHubImportIn(BaseModel):
    repositoryId: int = Field(gt=0)
    ref: Optional[str] = Field(default=None, max_length=200)
    path: str = Field(min_length=1, max_length=600)
    idempotencyKey: str = Field(min_length=1, max_length=128)
    name: Optional[str] = Field(default=None, max_length=120)
    description: str = ""
    teamId: Optional[int] = None
    codeDir: str = "src"
    artDir: str = "assets"


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    team_id: Optional[int] = None
    base_branch: Optional[str] = None
    code_dir: Optional[str] = None
    art_dir: Optional[str] = None
    test_command: Optional[str] = None
    status: Optional[Literal["active", "archived"]] = None


class PlanGenerate(BaseModel):
    requirement: str = Field(min_length=2, max_length=8000)
    team_id: Optional[int] = None


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    role_id: Optional[int] = None
    role_key: Optional[str] = None
    description: str = ""
    goal: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    depends_on: list[int] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    deliverables: list[str] = Field(default_factory=list)
    verify_commands: list[str] = Field(default_factory=list)
    budget_limit: Optional[float] = None
    max_retries: int = Field(default=1, ge=0, le=5)
    priority: int = 0
    execution_plan: Optional[dict] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    goal: Optional[str] = None
    acceptance_criteria: Optional[list[str]] = None
    role_id: Optional[int] = None
    depends_on: Optional[list[int]] = None
    allowed_paths: Optional[list[str]] = None
    deliverables: Optional[list[str]] = None
    verify_commands: Optional[list[str]] = None
    budget_limit: Optional[float] = None
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)
    priority: Optional[int] = None
    execution_plan: Optional[dict] = None


class TaskReject(BaseModel):
    note: str = ""


class UsageManualCreate(BaseModel):
    account_id: Optional[int] = None
    project_id: Optional[int] = None
    role_id: Optional[int] = None
    task_id: Optional[int] = None
    credits: float = 0.0
    cost_usd: Optional[float] = None
    tokens_in: int = 0
    tokens_out: int = 0
    unit: Optional[str] = None
    note: str = ""


class SettingsUpdate(BaseModel):
    max_parallel: Optional[int] = Field(default=None, ge=1, le=8)
    require_merge_approval: Optional[bool] = None
    verify_timeout_seconds: Optional[int] = Field(default=None, ge=5, le=3600)
    log_level: Optional[Literal["DEBUG", "INFO", "WARNING", "ERROR"]] = None
    theme: Optional[Literal["dark", "light"]] = None
    language: Optional[Literal["zh", "en"]] = None
    close_behavior: Optional[Literal["exit", "tray"]] = None
