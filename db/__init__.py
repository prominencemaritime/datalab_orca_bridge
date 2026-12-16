# db/__init__.py
"""
Database access for core_prominence, core_triton and datalab: read from all of them, write to datalab.

A database is named by the suffix of its .env settings (DB_HOST_PROMINENCE -> "prominence").
Settings are read on first use, engines and SSH tunnels are opened once per process and reused,
and close_all() closes them. Settings reference: db/settings.py.

    from db import read_df, write_df, transaction, execute_script

    df = read_df("prominence", "SELECT id, name FROM public.vessels WHERE active")
    df = read_df("prominence", Path("sql/dql/core_prominence/boiler_report_inputs.sql"),
                 params={"vessels": ["EREIKOUSA"], "since": since})
    write_df("datalab", result, "example_boiler_monthly", "analytics",
             mode="upsert", key=["source", "vessel", "month"])

Command line:
    python -m db                     check every database configured in .env
    python -m db apply FILE.sql      run a DDL file on the database named by its folder

This folder is self-contained (it needs pandas, SQLAlchemy, psycopg2, sshtunnel, python-decouple,
and boto3 for IAM logins): copy it unchanged into other projects. __version__ tells copies apart.
"""
__version__ = "1.0.0"

from .engine import close_all, get_engine
from .errors import (
    DatabaseConfigError,
    DatabaseError,
    DuplicateKeyError,
    ReadOnlyDatabaseError,
    TableMismatchError,
    TableNotFoundError,
    TunnelError,
)
from .io import (
    ConnectionStatus,
    check_connection,
    check_table,
    connect,
    execute_script,
    load_sql,
    read_df,
    transaction,
    write_df,
)
from .settings import WRITABLE_DATABASES, configured_databases, is_configured

__all__ = [
    "__version__",
    "close_all",
    "get_engine",
    "connect",
    "transaction",
    "read_df",
    "write_df",
    "execute_script",
    "load_sql",
    "check_connection",
    "check_table",
    "ConnectionStatus",
    "is_configured",
    "configured_databases",
    "WRITABLE_DATABASES",
    "DatabaseError",
    "DatabaseConfigError",
    "ReadOnlyDatabaseError",
    "TableNotFoundError",
    "TableMismatchError",
    "DuplicateKeyError",
    "TunnelError",
]
