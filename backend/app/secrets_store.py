"""Credential storage and redaction.

Credentials never touch SQLite, the repository, the frontend or logs:
- keyring (Windows Credential Manager / macOS Keychain / Secret Service), or
- an encrypted local vault (Fernet) whose key lives outside the repository.
Only an opaque ``credential_ref`` is stored in the database.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings
from .utils import new_id

_known_secrets: set[str] = set()

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{12,}", re.IGNORECASE),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    # Additional common credential shapes seen in audit details / error messages.
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd)"
        r"\s*[:=]\s*[\"']?[^\s\"',;]{4,}"
    ),
]


def register_secret_value(value: str) -> None:
    if value and len(value) >= 4:
        _known_secrets.add(value)


def redact(text: Optional[str]) -> str:
    """Remove registered secret values and common token shapes from text."""
    if not text:
        return ""
    out = text
    for secret in sorted(_known_secrets, key=len, reverse=True):
        if secret in out:
            out = out.replace(secret, "***REDACTED***")
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("***REDACTED***", out)
    return out


def redact_obj(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_obj(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    return value


class SecretStoreError(RuntimeError):
    pass


class SecretStore:
    SERVICE = "QuotaForge"

    def __init__(self, backend: str | None = None) -> None:
        self.settings = get_settings()
        self.backend = backend or self.settings.secret_backend
        self._vault_path = self.settings.data_dir / "vault.enc"
        self._key_path = self.settings.data_dir / "vault.key"

    # -- vault helpers -------------------------------------------------
    def _vault_key(self) -> bytes:
        if self._key_path.exists():
            return self._key_path.read_bytes().strip()
        key = Fernet.generate_key()
        self._key_path.write_bytes(key)
        try:
            os.chmod(self._key_path, 0o600)
        except OSError:
            pass
        return key

    def _vault_read(self) -> dict[str, str]:
        if not self._vault_path.exists():
            return {}
        try:
            data = Fernet(self._vault_key()).decrypt(self._vault_path.read_bytes())
        except (InvalidToken, ValueError):
            return {}
        import json

        try:
            return json.loads(data.decode("utf-8"))
        except ValueError:
            return {}

    def _vault_write(self, data: dict[str, str]) -> None:
        import json

        token = Fernet(self._vault_key()).encrypt(json.dumps(data).encode("utf-8"))
        self._vault_path.write_bytes(token)
        try:
            os.chmod(self._vault_path, 0o600)
        except OSError:
            pass

    # -- keyring helpers -----------------------------------------------
    def _keyring(self):
        try:
            import keyring  # type: ignore

            return keyring
        except Exception:  # pragma: no cover - depends on host
            return None

    # -- public API ----------------------------------------------------
    def generate_ref(self, backend: str | None = None) -> str:
        b = backend or self.backend
        if b == "auto":
            b = "keyring" if self._keyring() is not None else "vault"
        return f"{b}:{new_id('qf-')}"

    def set_secret(self, value: str, ref: str | None = None) -> str:
        if not value:
            raise SecretStoreError("凭据内容不能为空")
        register_secret_value(value)
        if ref is None:
            scheme = self.backend
            if scheme == "auto":
                scheme = "keyring" if self._keyring() is not None else "vault"
            ref = f"{scheme}:{new_id('qf-')}"
        scheme, _, name = ref.partition(":")
        if scheme == "keyring":
            kr = self._keyring()
            if kr is None:
                raise SecretStoreError("系统安全存储（keyring）不可用")
            try:
                kr.set_password(self.SERVICE, name, value)
                return ref
            except Exception as exc:  # fall back to vault on headless hosts
                if self.backend == "keyring":
                    raise SecretStoreError(f"写入系统安全存储失败: {exc}") from exc
                scheme = "vault"
                ref = f"vault:{name}"
        if scheme == "vault":
            data = self._vault_read()
            data[name] = value
            self._vault_write(data)
            return ref
        raise SecretStoreError(f"未知的凭据后端: {scheme}")

    def get_secret(self, ref: str | None) -> str | None:
        if not ref:
            return None
        scheme, _, name = ref.partition(":")
        if scheme == "keyring":
            kr = self._keyring()
            if kr is None:
                return None
            try:
                val = kr.get_password(self.SERVICE, name)
            except Exception:
                return None
            if val:
                register_secret_value(val)
            return val
        if scheme == "vault":
            val = self._vault_read().get(name)
            if val:
                register_secret_value(val)
            return val
        return None

    def delete_secret(self, ref: str | None) -> None:
        if not ref:
            return
        scheme, _, name = ref.partition(":")
        if scheme == "keyring":
            kr = self._keyring()
            if kr is not None:
                try:
                    kr.delete_password(self.SERVICE, name)
                except Exception:
                    pass
        elif scheme == "vault":
            data = self._vault_read()
            if name in data:
                del data[name]
                self._vault_write(data)


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "****"
    return "****" + value[-2:]


def vault_exists(path: Path | None = None) -> bool:
    p = path or (get_settings().data_dir / "vault.enc")
    return p.exists()
