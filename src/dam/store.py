"""Host-owned configuration with atomic writes and registry locking."""

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .errors import DamError
from .model import validate_state, validate_workspace_name


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else Path.home() / ".config" / "dam"

    def workspace_dir(self, name):
        validate_workspace_name(name)
        return self.root / "workspaces" / name

    def _prepare_root(self):
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.root.chmod(0o700)

    @contextmanager
    def registry_lock(self):
        self._prepare_root()
        path = self.root / ".registry.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def create(self, state):
        validate_state(state)
        with self.registry_lock():
            if (self.workspace_dir(state["name"]) / "workspace.json").exists():
                raise DamError(f"Workspace is already registered: {state['name']}")
            self._save_locked(state)

    def _save_locked(self, state):
        """Write validated state while the caller holds its workspace lock."""
        self._prepare_root()
        directory = self.workspace_dir(state["name"])
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        path = directory / "workspace.json"
        self._atomic_json(path, state)

    def _atomic_json(self, path, state):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as handle:
                temporary = Path(handle.name)
                json.dump(state, handle, ensure_ascii=True, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            temporary.chmod(0o644)
            temporary.replace(path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
