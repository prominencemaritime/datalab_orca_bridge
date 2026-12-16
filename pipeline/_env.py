"""
Read settings the way python-decouple does: the process environment first, then the project's .env.

A value that is missing or empty counts as not set. A copy of this file sits in db/, scheduler/ and
pipeline/, so that each folder can be copied into another project on its own.
"""
from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from decouple import RepositoryEmpty, RepositoryEnv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}


class SettingError(ValueError):
    """A setting has a value that cannot be used. exit_code is read by scheduler.start()."""

    exit_code = 2


@cache
def _repository(path: str) -> RepositoryEnv | RepositoryEmpty:
    return RepositoryEnv(path) if Path(path).is_file() else RepositoryEmpty()


def get(key: str, default: str | None = None) -> str | None:
    """The value of `key`, stripped; `default` if it is missing or empty."""
    if key in os.environ:
        value = os.environ[key]
    else:
        repository = _repository(str(ENV_FILE))
        value = repository[key] if key in repository else None
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def keys() -> set[str]:
    """Every key set in the environment or in .env."""
    repository = _repository(str(ENV_FILE))
    return set(os.environ) | set(getattr(repository, "data", {}))


def get_bool(key: str, default: bool) -> bool:
    value = get(key)
    if value is None:
        return default
    if value.lower() in _TRUE:
        return True
    if value.lower() in _FALSE:
        return False
    raise SettingError(f"{key} must be True or False, got {value!r}")


def get_int(key: str, default: int | None, minimum: int | None = None) -> int | None:
    value = get(key)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise SettingError(f"{key} must be a whole number, got {value!r}") from None
    if minimum is not None and number < minimum:
        raise SettingError(f"{key} must be at least {minimum}, got {number}")
    return number


def get_float(key: str, default: float | None, minimum: float | None = None) -> float | None:
    value = get(key)
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise SettingError(f"{key} must be a number, got {value!r}") from None
    if minimum is not None and number <= minimum:
        raise SettingError(f"{key} must be greater than {minimum}, got {number}")
    return number


def get_list(key: str) -> list[str]:
    """Comma-separated values, stripped, empty items dropped."""
    value = get(key)
    return [item.strip() for item in value.split(",") if item.strip()] if value else []


def clear_cache() -> None:
    _repository.cache_clear()
