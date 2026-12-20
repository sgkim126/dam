"""Host-owned configuration with atomic JSON writes and a registry lock."""

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path

from .errors import DamError
from .model import validate_name, validate_object, validate_yard_name


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else Path.home() / ".dam"

    def blueprint_dir(self, name):
        return self.root / "blueprints" / validate_name(name, "blueprint")

    def object_dir(self, kind, name):
        if kind != "yard":
            raise ValueError(f"Unknown object kind: {kind}")
        validate_yard_name(name)
        return self.root / f"{kind}s" / name

    def object_path(self, kind, name):
        return self.object_dir(kind, name) / f"{kind}.json"

    def check_delete_parent(self, directory):
        """Removing a child of a linked registry would modify its target."""
        for parent in (self.root, directory.parent):
            if parent.is_symlink():
                raise DamError(f"Cannot delete entries through a symlink: {parent}")

    def list_objects(self, kind):
        if kind != "yard":
            raise ValueError(f"Unknown object kind: {kind}")
        parent = self.root / f"{kind}s"
        if not parent.is_symlink() and not parent.exists():
            return []
        names = []
        for path in parent.iterdir():
            record = path / f"{kind}.json"
            if record.is_file():
                names.append(path.name)
            elif path.is_symlink() or record.is_symlink():
                # A missing link target cannot establish that a blueprint is unused.
                raise DamError(f"Cannot read {kind} registry: {path.name}")
        return sorted(names)

    def load_object(self, kind, name):
        try:
            state = json.loads(self.object_path(kind, name).read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise DamError(f"{kind} does not exist: {name}") from error
        except ValueError as error:
            raise DamError(f"Invalid {kind} registry: {name}") from error
        validate_object(kind, state)
        if state["name"] != name:
            raise DamError(f"{kind} name does not match its registry: {name}")
        return state

    def save_object(self, kind, state, *, create=False):
        """Caller holds registry_lock for mutating operations."""
        validate_object(kind, state)
        path = self.object_path(kind, state["name"])
        if not create and not path.is_file():
            raise DamError(f"{kind} does not exist: {state['name']}")
        if create and (path.parent.is_symlink() or path.is_symlink() or path.exists()):
            raise DamError(f"{kind} already exists: {state['name']}")
        self._prepare_root()
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self._atomic_json(path, state)

    def delete_object(self, kind, name):
        """Caller holds registry_lock for mutating operations."""
        path = self.object_path(kind, name)
        self.check_delete_parent(path.parent)
        if path.parent.is_symlink():
            path.parent.unlink()
            return
        if not path.is_symlink() and not path.is_file():
            raise DamError(f"{kind} does not exist: {name}")
        path.unlink()
        # Unregistration succeeded even if other files keep the directory in use.
        with suppress(OSError):
            path.parent.rmdir()

    def _prepare_root(self):
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)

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
            temporary.chmod(0o600)
            temporary.replace(path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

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
