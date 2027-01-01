"""Shared Codex helpers: binary/env resolution, app-server pool cache, path checks."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from ..command_guard import scrubbed_env
from ..secrets_store import SecretStore
from .codex_appserver import AppServerHost
from .cli_common import delegated_env

_HOSTS: dict[tuple, AppServerHost] = {}


def codex_binary(config: dict) -> str:
    return str(config.get("cli_path") or "codex")


def codex_available(binary: str) -> bool:
    if Path(binary).exists():
        return True
    return shutil.which(binary) is not None


def codex_env(provider: Any, account: Any) -> dict[str, str]:
    env = scrubbed_env()
    account_config = dict(getattr(account, "config", None) or {}) if account is not None else {}
    home = account_config.get("codex_home")
    if home:
        env["CODEX_HOME"] = str(home)
    if account is not None and getattr(account, "auth_mode", "") == "api_key":
        key = SecretStore().get_secret(getattr(account, "credential_ref", None))
        if key:
            env["CODEX_API_KEY"] = key
    return env


def host_key(provider: Any, account: Any, binary: str | None = None) -> tuple:
    """Cache key identifying one pooled app-server host (one login / one account)."""
    config = dict(getattr(provider, "config", None) or {})
    binary = binary or codex_binary(config)
    env = codex_env(provider, account)
    home = env.get("CODEX_HOME") or ""
    return (binary, str(getattr(provider, "id", "")), str(getattr(account, "id", "") if account else ""), home)


def get_host(provider: Any, account: Any, binary: str | None = None, roots: list[str] | None = None) -> AppServerHost:
    """Return (or create) the shared app-server pool for a provider/account pair."""
    config = dict(getattr(provider, "config", None) or {})
    binary = binary or codex_binary(config)
    env = codex_env(provider, account)
    key = host_key(provider, account, binary)
    if roots is not None:
        env = delegated_env(env,roots)
        key += ("delegated",env["PATH"])
    host = _HOSTS.get(key)
    if host is None:
        host = AppServerHost(binary, str(Path.home()), lambda _exc, _env=env: dict(_env))
        _HOSTS[key] = host
    return host


async def close_hosts() -> None:
    for host in list(_HOSTS.values()):
        try:
            await host.close()
        except Exception:
            pass
    _HOSTS.clear()


def is_inside(root: str | Path, target: str | Path) -> bool:
    try:
        root_p = Path(root).resolve()
        target_p = Path(target).resolve()
    except OSError:
        return False
    return target_p == root_p or root_p in target_p.parents
