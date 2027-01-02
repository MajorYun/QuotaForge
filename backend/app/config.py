"""Application configuration (environment driven, local-first)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QF_", env_file=".env", extra="ignore")

    app_name: str = "QuotaForge"
    version: str = "1.1.0-rc.6"
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".quotaforge")
    database_url: Optional[str] = None
    workspace_dir: Path = Field(default_factory=lambda: Path.home() / "QuotaForgeProjects")

    # Comma separated extra origins for the Vite dev server / packaged UI.
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173"

    # Credential backend: auto (keyring then encrypted vault), keyring, vault
    secret_backend: str = "auto"
    extension_public_key: str = ""
    github_client_id: str = ""
    github_client_secret_ref: str = ""
    # GitHub endpoints stay pinned to the official hosts in production.
    github_api_base: str = "https://api.github.com"
    github_oauth_base: str = "https://github.com"
    github_web_base: str = "https://github.com"
    github_oauth_scope: str = "read:user"
    # Test-only: allow loopback HTTP stubs / local file remotes for GitHub flows.
    github_allow_local_stub: bool = False
    # Desktop updater capability markers. The installed installer build sets both;
    # source/dev builds keep them empty so signed updates stay disabled.
    updater_public_key: str = ""
    update_installed: bool = False

    max_parallel: int = 2
    require_merge_approval: bool = True
    verify_timeout_seconds: int = 120
    provider_timeout_seconds: int = 1800
    mock_step_delay: float = 0.12
    # Test-only switch: production builds never seed or accept the simulated provider.
    allow_mock: bool = False

    log_level: str = "INFO"
    frontend_dist: Optional[Path] = None

    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_path = (self.data_dir / "quotaforge.db").as_posix()
        return f"sqlite+aiosqlite:///{db_path}"

    def sync_database_url(self) -> str:
        return self.resolved_database_url().replace("+aiosqlite", "")

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "mock_sessions").mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
