"""Versioned workspace contracts shared by all commands."""

import re

from .errors import UsageError


def _name(value, pattern, kind):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise UsageError(f"Invalid {kind} name: {value!r}")
    return value


def validate_container_path(value):
    if not isinstance(value, str) or not value.startswith("/") or "\0" in value:
        raise UsageError("Container paths must be absolute and contain no NUL bytes")
    return value
