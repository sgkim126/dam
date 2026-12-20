"""Validate data before using registry names, identities or paths."""

import re

from .errors import UsageError


def _name(value, pattern, kind):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise UsageError(f"Invalid {kind} name: {value!r}")
    return value


def validate_name(value, kind="object"):
    pattern = r"[a-z0-9][a-z0-9_.-]{0,63}"
    return _name(value, pattern, kind)


def validate_yard_name(value):
    return _name(value, r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", "yard")


def validate_container_path(value):
    if not isinstance(value, str) or not value.startswith("/") or "\0" in value:
        raise UsageError("Container paths must be absolute and contain no NUL bytes")
    return value


def new_yard(name, blueprint, username, uid, group, gid):
    state = {
        "name": name,
        "blueprint": blueprint,
        "username": username,
        "uid": uid,
        "group": group,
        "gid": gid,
    }
    return validate_object("yard", state)


def _validate_yard(state):
    validate_yard_name(state.get("name"))
    validate_name(state.get("blueprint"), "blueprint")
    for key in ("username", "group"):
        value = _name(state.get(key), r"[A-Za-z_][A-Za-z0-9_.-]{0,31}", key)
        if value == "root":
            raise UsageError(f"Invalid {key}: root")
    for key in ("uid", "gid"):
        if type(state.get(key)) is not int or not 0 < state[key] < 2**32 - 1:
            raise UsageError(f"Invalid yard {key}")


def validate_object(kind, state):
    if not isinstance(state, dict):
        raise UsageError("Invalid registry record")
    if kind == "yard":
        _validate_yard(state)
    else:
        raise UsageError(f"Unknown state kind: {kind}")
    return state
