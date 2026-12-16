"""Lookups shared by CLI commands."""

import os
import stat
from pathlib import Path

from ..errors import DamError


def blueprint(store, name, *, follow_symlinks=True):
    path = store.blueprint_dir(name)
    if not follow_symlinks and path.is_symlink():
        return path
    if not path.is_dir():
        raise DamError(f"Blueprint does not exist: {name}")
    return path


def _uses_blueprint(path, removed):
    # Inspect each entry before following it. Resolving the whole path would
    # hide intermediate links and directories that the Yard depends on.
    parent = Path()
    stack = [(None, iter(path.absolute().parts))]
    while stack:
        _, parts = stack[-1]
        name = next(parts, None)
        if name is None:
            stack.pop()
            continue
        if name == "..":
            parent = parent.parent
            continue
        current = parent / name
        try:
            entry = current.lstat()
        except FileNotFoundError:
            # Every existing ancestor has already been checked.
            return False
        if os.path.samestat(entry, removed):
            return True
        if stat.S_ISDIR(entry.st_mode):
            parent = current
            continue
        if not stat.S_ISLNK(entry.st_mode):
            return False

        # Finish the link target before resuming the remaining path components.
        key = entry.st_dev, entry.st_ino
        if any(active == key for active, _ in stack):
            raise DamError(f"Cycle in Blueprint links: {current}")
        stack.append((key, iter(current.readlink().parts)))
    return False


def reject_referenced_blueprint(store, name):
    removed = store.blueprint_dir(name).lstat()
    for yard_name in store.list_objects("yard"):
        used = store.load_object("yard", yard_name)["blueprint"]
        if _uses_blueprint(store.blueprint_dir(used), removed):
            raise DamError(f"Blueprint is used by yard: {yard_name}")
