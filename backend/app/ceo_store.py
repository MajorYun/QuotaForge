"""Public state pinned by a separate QF-only Windows Credential Manager entry."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .config import get_settings

SERVICE = "QuotaForge.CEO.v2"


class Store:
    def __init__(self, vault, target, *, filename="ceo-v2.json", service=SERVICE):
        self.vault = vault
        self.path = Path(get_settings().data_dir) / filename
        self.service = service
        self.slot = hashlib.sha256((str(self.path.absolute()) + target).encode()).hexdigest()

    def load(self):
        if not self.path.exists():
            return None
        if self.path.is_symlink() or self.path.stat().st_size > 524288:
            raise PermissionError
        raw = self.path.read_bytes()
        if self.vault.get_password(self.service, self.slot) != hashlib.sha256(raw).hexdigest():
            raise PermissionError
        return json.loads(raw)

    def clear(self):
        # Either invalidator suffices. Never report successful revocation
        # if neither could be written.
        try:
            self.path.unlink(missing_ok=True)
        finally:
            self.vault.set_password(self.service, self.slot, "revoked")

    def save(self, state):
        raw = json.dumps(state, separators=(",", ":"), sort_keys=True).encode()
        if len(raw) > 524288:
            raise PermissionError
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, self.path)
        self.vault.set_password(self.service, self.slot, hashlib.sha256(raw).hexdigest())
        if self.load() != state:
            raise PermissionError
