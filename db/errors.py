"""
Errors raised by db/. Each has an exit_code, which scheduler.start() uses as the process exit code:
2 for a setup problem (settings, tables, permissions), 1 for anything else.
"""
from ._env import SettingError


class DatabaseError(Exception):
    exit_code = 1


class DatabaseConfigError(DatabaseError, ValueError):
    """A database setting in .env is missing or invalid."""

    exit_code = 2


class ReadOnlyDatabaseError(DatabaseError, PermissionError):
    """A write was attempted on a database other than datalab."""

    exit_code = 2


class TableNotFoundError(DatabaseError, LookupError):
    """The table to write to does not exist (its DDL has not been run)."""

    exit_code = 2


class TableMismatchError(DatabaseError, ValueError):
    """The DataFrame does not fit the table: unknown columns, or no unique key for an upsert."""

    exit_code = 2


class DuplicateKeyError(DatabaseError, ValueError):
    """Rows of the DataFrame share an upsert key."""

    exit_code = 1


class TunnelError(DatabaseError):
    """The SSH tunnel could not be opened."""

    exit_code = 1


__all__ = [
    "DatabaseError",
    "DatabaseConfigError",
    "ReadOnlyDatabaseError",
    "TableNotFoundError",
    "TableMismatchError",
    "DuplicateKeyError",
    "TunnelError",
    "SettingError",
]
