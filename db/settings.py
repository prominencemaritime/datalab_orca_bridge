"""
Connection settings per database, read from the environment and .env on first use (not at import).

A database is named by the suffix of its settings: DB_HOST_PROMINENCE belongs to "prominence",
DB_HOST_DATALAB to "datalab". Any name works; this template uses prominence, triton and datalab.
Only the databases in WRITABLE_DATABASES accept writes.

Per database (<NAME> = the name in upper case)        Default
    DB_HOST_<NAME>                                     required; empty = database switched off
    DB_PORT_<NAME>                                     5432
    DB_NAME_<NAME>                                     required
    DB_USER_<NAME>                                     required
    DB_AUTH_<NAME>                                     password   (password | iam)
    DB_PASS_<NAME>                                     required when DB_AUTH_<NAME>=password
    DB_REGION_<NAME>                                   required when DB_AUTH_<NAME>=iam
    DB_AWS_PROFILE_<NAME>                              empty = default AWS credentials
    DB_SSLMODE_<NAME>                                  verify-full
    DB_SSLROOTCERT_<NAME>                              certs/global-bundle.pem (relative to the project root)
    DB_SCHEMA_<NAME>                                   empty = server default search_path
    DB_CONNECT_TIMEOUT_<NAME>                          10 (seconds)
    DB_STATEMENT_TIMEOUT_<NAME>                        empty = no limit (seconds)
    DB_TIMEZONE_<NAME>                                 UTC

SSH tunnel: each setting falls back to the unsuffixed name, so one block in .env serves every database.
    USE_SSH_TUNNEL_<NAME>   -> USE_SSH_TUNNEL          False
    SSH_HOST_<NAME>         -> SSH_HOST                required when the tunnel is on (host name or IP)
    SSH_PORT_<NAME>         -> SSH_PORT                22
    SSH_USER_<NAME>         -> SSH_USER                required when the tunnel is on
    SSH_KEY_PATH_<NAME>     -> SSH_KEY_PATH            required when the tunnel is on; ~ is expanded

Shared
    DB_APPLICATION_NAME                                project folder name (shown in pg_stat_activity)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from . import _env
from .errors import DatabaseConfigError

PROJECT_ROOT = _env.PROJECT_ROOT
DEFAULT_SSLROOTCERT = PROJECT_ROOT / "certs" / "global-bundle.pem"

#: The only databases that accept writes. Every other database gets read-only sessions.
WRITABLE_DATABASES = frozenset({"datalab"})

#: Listed first by `python -m db`, in this order, even when not configured.
KNOWN_DATABASES = ("prominence", "triton", "datalab")

SSLMODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")
AUTH_MODES = ("password", "iam")

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class TunnelSettings:
    host: str
    port: int
    user: str
    key_path: Path


@dataclass(frozen=True)
class DatabaseSettings:
    name: str
    host: str
    port: int
    dbname: str
    user: str
    password: str | None = field(repr=False)
    auth: str
    region: str | None
    aws_profile: str | None
    sslmode: str
    sslrootcert: Path | None
    schema: str | None
    connect_timeout: int
    statement_timeout: int | None
    timezone: str | None
    application_name: str
    tunnel: TunnelSettings | None

    @property
    def writable(self) -> bool:
        return self.name in WRITABLE_DATABASES


def normalise_name(name: str) -> str:
    """'Prominence' -> 'prominence'. Raises DatabaseConfigError for names that cannot be a .env suffix."""
    normalised = str(name).strip().lower()
    if not _NAME_PATTERN.match(normalised):
        raise DatabaseConfigError(
            f"Invalid database name {name!r}: use letters, digits and underscores, starting with a letter"
        )
    return normalised


def is_configured(name: str) -> bool:
    """True if DB_HOST_<NAME> is set and not empty."""
    return _env.get(f"DB_HOST_{normalise_name(name).upper()}") is not None


def configured_databases() -> list[str]:
    """Names of all databases whose DB_HOST_<NAME> is set: known names first, then the rest sorted."""
    found = {
        key[len("DB_HOST_"):].lower()
        for key in _env.keys()
        if key.startswith("DB_HOST_") and _env.get(key) is not None
    }
    found = {name for name in found if _NAME_PATTERN.match(name)}
    known = [name for name in KNOWN_DATABASES if name in found]
    return known + sorted(found - set(known))


def load(name: str) -> DatabaseSettings:
    """Settings of database `name`, read once per process."""
    return _load(normalise_name(name))


def reset() -> None:
    """Forget cached settings (tests, or after changing the environment)."""
    _load.cache_clear()
    _env.clear_cache()


@cache
def _load(name: str) -> DatabaseSettings:
    n = name.upper()
    host = _env.get(f"DB_HOST_{n}")
    if host is None:
        raise DatabaseConfigError(f"Database '{name}' is not configured: set DB_HOST_{n} in .env")

    missing = [key for key in (f"DB_NAME_{n}", f"DB_USER_{n}") if _env.get(key) is None]

    auth = (_env.get(f"DB_AUTH_{n}") or "password").lower()
    if auth not in AUTH_MODES:
        raise DatabaseConfigError(f"DB_AUTH_{n} must be one of {', '.join(AUTH_MODES)}, got {auth!r}")
    password = _env.get(f"DB_PASS_{n}")
    region = _env.get(f"DB_REGION_{n}")
    if auth == "password" and password is None:
        missing.append(f"DB_PASS_{n}")
    if auth == "iam" and region is None:
        missing.append(f"DB_REGION_{n}")

    sslmode = (_env.get(f"DB_SSLMODE_{n}") or "verify-full").lower()
    if sslmode not in SSLMODES:
        raise DatabaseConfigError(f"DB_SSLMODE_{n} must be one of {', '.join(SSLMODES)}, got {sslmode!r}")
    sslrootcert = None
    if sslmode in ("verify-ca", "verify-full"):
        sslrootcert = _project_path(_env.get(f"DB_SSLROOTCERT_{n}")) or DEFAULT_SSLROOTCERT
        if not sslrootcert.is_file():
            raise DatabaseConfigError(
                f"Certificate bundle for database '{name}' not found: {sslrootcert}. "
                f"Copy AWS's global-bundle.pem into certs/ (see README), or set DB_SSLROOTCERT_{n}."
            )

    tunnel = _tunnel_settings(name, missing)
    if missing:
        raise DatabaseConfigError(f"Database '{name}': missing in .env: {', '.join(missing)}")

    schema = _env.get(f"DB_SCHEMA_{n}")
    timezone = _env.get(f"DB_TIMEZONE_{n}", "UTC")
    application_name = _env.get("DB_APPLICATION_NAME", PROJECT_ROOT.name)
    for key, value in ((f"DB_SCHEMA_{n}", schema), (f"DB_TIMEZONE_{n}", timezone)):
        if value is not None and re.search(r"\s", value):
            raise DatabaseConfigError(f"{key} must not contain spaces, got {value!r}")

    return DatabaseSettings(
        name=name,
        host=host,
        port=_env.get_int(f"DB_PORT_{n}", 5432, minimum=1),
        dbname=_env.get(f"DB_NAME_{n}"),
        user=_env.get(f"DB_USER_{n}"),
        password=password if auth == "password" else None,
        auth=auth,
        region=region,
        aws_profile=_env.get(f"DB_AWS_PROFILE_{n}"),
        sslmode=sslmode,
        sslrootcert=sslrootcert,
        schema=schema,
        connect_timeout=_env.get_int(f"DB_CONNECT_TIMEOUT_{n}", 10, minimum=1),
        statement_timeout=_env.get_int(f"DB_STATEMENT_TIMEOUT_{n}", None, minimum=1),
        timezone=timezone,
        application_name=application_name[:63],
        tunnel=tunnel,
    )


def _tunnel_settings(name: str, missing: list[str]) -> TunnelSettings | None:
    n = name.upper()

    def setting(base: str) -> tuple[str, str | None]:
        """(key that was used, value): the per-database key if set, else the shared one."""
        own = f"{base}_{n}"
        if _env.get(own) is not None:
            return own, _env.get(own)
        return base, _env.get(base)

    use_key, _ = setting("USE_SSH_TUNNEL")
    if not _env.get_bool(use_key, False):
        return None

    host_key, host = setting("SSH_HOST")
    user_key, user = setting("SSH_USER")
    key_key, key_path = setting("SSH_KEY_PATH")
    port_key, _ = setting("SSH_PORT")
    for key, value in ((host_key, host), (user_key, user), (key_key, key_path)):
        if value is None:
            missing.append(f"{key} (USE_SSH_TUNNEL is on for '{name}')")
    if host is None or user is None or key_path is None:
        return None
    return TunnelSettings(
        host=host,
        port=_env.get_int(port_key, 22, minimum=1),
        user=user,
        key_path=_project_path(key_path),
    )


def _project_path(value: str | None) -> Path | None:
    """Expand ~ and resolve a relative path against the project root."""
    if value is None:
        return None
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path
