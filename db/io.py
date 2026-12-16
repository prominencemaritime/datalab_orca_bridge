# db/io.py
"""
Reading and writing: queries into DataFrames, transactions, DDL files, DataFrames into tables, checks.

Read from any configured database; write only to the databases in WRITABLE_DATABASES (datalab).
"""
from __future__ import annotations

import datetime as dt
import decimal
import logging
import math
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import MetaData, Table, inspect, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.exc import NoSuchTableError
from sqlalchemy.types import JSON

from . import settings as db_settings
from .engine import get_engine
from .errors import (
    DuplicateKeyError,
    ReadOnlyDatabaseError,
    TableMismatchError,
    TableNotFoundError,
)

log = logging.getLogger(__name__)

WRITE_MODES = ("append", "upsert", "replace")


# ---------------------------------------------------------------------------
# SQL files
# ---------------------------------------------------------------------------

def load_sql(path: str | Path) -> str:
    """
    Read a .sql file.

    Raises FileNotFoundError if it does not exist, ValueError if it is not a .sql file.
    """
    path = Path(path)
    if path.suffix != ".sql":
        raise ValueError(f"Only .sql files are allowed, got: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"SQL file not found: {path}")
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------

@contextmanager
def connect(name: str) -> Iterator[Connection]:
    """
    A connection to database `name`. Nothing is committed: use transaction() to write.

    >>> with connect("prominence") as conn:
    ...     n = conn.execute(text("SELECT count(*) FROM public.vessels WHERE active")).scalar_one()
    """
    with get_engine(name).connect() as conn:
        yield conn


@contextmanager
def transaction(name: str) -> Iterator[Connection]:
    """
    A connection in one transaction: committed on a clean exit, rolled back on an exception.
    Only for writable databases (datalab).

    >>> with transaction("datalab") as conn:
    ...     conn.execute(text("DELETE FROM analytics.my_table WHERE month < :cutoff"), {"cutoff": cutoff})
    ...     conn.execute(text("INSERT INTO analytics.my_log (note) VALUES (:note)"), {"note": "cleaned"})
    """
    _require_writable(name)
    with get_engine(name).begin() as conn:
        yield conn


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def read_df(name: str, sql: str | Path, params: dict | None = None, **read_sql_kwargs) -> pd.DataFrame:
    """
    Run a query on database `name` and return the rows as a DataFrame.

    sql     a Path is read from that .sql file; a str is the SQL text itself
    params  bind parameters, written in the SQL as a colon followed by the name. A Python list
            becomes a PostgreSQL array, None becomes NULL.

    SQLAlchemy reads a colon directly followed by a word as a bind parameter anywhere in the text,
    comments included; '::numeric' casts are safe. NUMERIC columns arrive as float (pandas'
    coerce_float); pass coerce_float=False to keep Decimal, e.g. for money.

    >>> read_df("prominence", "SELECT id, name FROM public.vessels WHERE active")
    >>> read_df("prominence", Path("sql/dql/core_prominence/boiler_report_inputs.sql"),
    ...         params={"vessels": ["EREIKOUSA"], "since": datetime(2026, 1, 1, tzinfo=timezone.utc)})
    >>> read_df("datalab", "SELECT * FROM analytics.example_boiler_monthly WHERE month >= :m",
    ...         params={"m": date(2026, 1, 1)})
    """
    query = load_sql(sql) if isinstance(sql, Path) else sql
    started = time.monotonic()
    with connect(name) as conn:
        df = pd.read_sql_query(text(query), conn, params=params, **read_sql_kwargs)
    source = sql.name if isinstance(sql, Path) else "query"
    log.info("read_df(%s, %s): %d rows in %.1f s", name, source, len(df), time.monotonic() - started)
    return df


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def execute_script(name: str, path: str | Path) -> None:
    """
    Run a .sql file (DDL: CREATE TABLE, CREATE VIEW, COMMENT, GRANT ...) in one transaction.

    The file is passed to PostgreSQL as it is: no bind parameters, so colons and percent signs
    need no escaping, and several statements, including $$ function bodies, run in one call.
    """
    _require_writable(name)
    sql = load_sql(path)
    with transaction(name) as conn:
        conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
    log.info("execute_script(%s): ran %s", name, Path(path).name)


def write_df(
    name: str,
    df: pd.DataFrame,
    table: str,
    schema: str | None = None,
    *,
    mode: str = "append",
    key: Sequence[str] | None = None,
    update_columns: Sequence[str] | None = None,
    chunk_size: int = 1000,
) -> int:
    """
    Write a DataFrame into an existing table of a writable database, in one transaction.
    Returns the number of rows written.

    mode
        "append"   INSERT every row. Running twice inserts the rows twice.
        "upsert"   INSERT, and UPDATE rows whose `key` already exists (ON CONFLICT DO UPDATE).
                   Needs a primary key or unique constraint on exactly the `key` columns, and
                   no two rows of the DataFrame may share a key.
        "replace"  DELETE all rows, then INSERT. Never DROP: views on the table keep working,
                   and readers see the old rows until the transaction commits.
    key             upsert key columns
    update_columns  columns an upsert overwrites; default: every DataFrame column not in `key`.
                    Leave out columns that must keep their first value, e.g. created_at.

    The table must exist (create it with a DDL file and execute_script); write_df never creates
    tables. Every DataFrame column must exist in the table; table columns missing from the
    DataFrame get their default. NaN, NaT, pd.NA and None become NULL; numpy values become
    Python values; dict and list values of JSON/JSONB columns are stored as JSON, with NaN inside
    them stored as null. Naive datetimes are stored as they are, which a timestamptz column reads
    as UTC (sessions use TimeZone=UTC).

    >>> write_df("datalab", df, "my_table", "analytics")                      # append
    >>> write_df("datalab", df, "my_table", "analytics", mode="upsert", key=["vessel", "month"])
    >>> write_df("datalab", df, "my_table", "analytics", mode="upsert", key=["case_id"],
    ...          update_columns=["risk_score", "computed_at"])               # keep other columns
    >>> write_df("datalab", df, "my_table", "analytics", mode="replace")      # full refresh
    """
    _require_writable(name)
    if mode not in WRITE_MODES:
        raise ValueError(f"mode must be one of {', '.join(WRITE_MODES)}, got {mode!r}")
    key = list(key or [])
    if mode == "upsert" and not key:
        raise ValueError("mode='upsert' needs key=[...]: the columns of the table's primary key or "
                         "unique constraint")
    qualified = _qualified(table, schema)
    if df.empty:
        log.info("write_df(%s): no rows for %s; nothing written", name, qualified)
        return 0

    started = time.monotonic()
    with transaction(name) as conn:
        target = _reflect(conn, name, table, schema)
        unknown = [str(c) for c in df.columns if c not in target.c]
        if unknown:
            raise TableMismatchError(
                f"{qualified} has no column(s) {', '.join(unknown)}: "
                f"add them to its DDL or drop them from the DataFrame"
            )
        if mode == "upsert":
            _check_upsert(conn, df, target, key, qualified)
        records = _records(df, target)
        if mode == "replace":
            conn.execute(target.delete())
        if update_columns is None:
            update_columns = [c for c in df.columns if c not in key]
        for start in range(0, len(records), chunk_size):
            chunk = records[start:start + chunk_size]
            if mode == "upsert":
                statement = pg_insert(target).values(chunk)
                if update_columns:
                    statement = statement.on_conflict_do_update(
                        index_elements=key,
                        set_={c: statement.excluded[c] for c in update_columns},
                    )
                else:
                    statement = statement.on_conflict_do_nothing(index_elements=key)
            else:
                statement = target.insert().values(chunk)
            conn.execute(statement)
    log.info("write_df(%s): %s %d rows into %s in %.1f s", name, mode, len(records), qualified,
             time.monotonic() - started)
    return len(records)


def to_native(value):
    """A DataFrame cell as a value psycopg2 can send: NaN/NaT/NA -> None, numpy -> Python."""
    if isinstance(value, (dict, list, tuple, set)):
        return value
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, pd.Timedelta):
        return value.to_pytimedelta()
    if isinstance(value, np.datetime64):
        return None if np.isnat(value) else pd.Timestamp(value).to_pydatetime()
    if isinstance(value, np.timedelta64):
        return None if np.isnat(value) else pd.Timedelta(value).to_pytimedelta()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def json_safe(value):
    """A value made valid for JSON: NaN/Inf -> None, numpy -> Python, Decimal -> float, dates -> ISO text."""
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    value = to_native(value)
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    return value


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def check_table(
    name: str,
    table: str,
    schema: str | None = None,
    *,
    columns: Sequence[str] = (),
    key: Sequence[str] | None = None,
) -> list[str]:
    """
    Problems that would stop a write to `table`, as messages; an empty list means none.

    columns  columns the job writes; each must exist in the table
    key      upsert key; needs a primary key or unique constraint on exactly these columns
    """
    qualified = _qualified(table, schema)
    with connect(name) as conn:
        inspector = inspect(conn)
        if not inspector.has_table(table, schema=schema):
            return [f"table {qualified} does not exist in {name}"]
        existing = {c["name"] for c in inspector.get_columns(table, schema=schema)}
        problems = []
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append(f"table {qualified} has no column(s) {', '.join(missing)}")
        if key and not _has_unique_key(conn, table, schema, key):
            problems.append(f"table {qualified} has no primary key or unique constraint on ({', '.join(key)}), "
                            f"which an upsert needs")
        return problems


@dataclass
class ConnectionStatus:
    """Result of check_connection(): what was tried and what the server reported."""

    name: str
    configured: bool
    ok: bool = False
    error: str | None = None
    host: str | None = None
    via: str | None = None
    auth: str | None = None
    sslmode: str | None = None
    tls: str | None = None
    read_only: bool | None = None
    user: str | None = None
    server_version: str | None = None
    seconds: float | None = None


def check_connection(name: str) -> ConnectionStatus:
    """Connect to `name` and report the result. Never raises: errors are in .error."""
    name = db_settings.normalise_name(name)
    if not db_settings.is_configured(name):
        return ConnectionStatus(name, configured=False)
    status = ConnectionStatus(name, configured=True)
    started = time.monotonic()
    try:
        s = db_settings.load(name)
        status.host = s.host
        status.via = f"tunnel {s.tunnel.host}" if s.tunnel else "direct"
        status.auth = s.auth
        status.sslmode = s.sslmode
        with connect(name) as conn:
            row = conn.execute(text(
                "SELECT current_user, current_setting('server_version'), current_setting('transaction_read_only'), "
                "s.ssl, s.version FROM pg_stat_ssl s WHERE s.pid = pg_backend_pid()"
            )).one()
        status.user, status.server_version = row[0], row[1].split()[0]
        status.read_only = row[2] == "on"
        status.tls = row[4] if row[3] else "none"
        status.ok = True
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        status.error = _first_line(exc)
    status.seconds = time.monotonic() - started
    return status


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _require_writable(name: str) -> db_settings.DatabaseSettings:
    s = db_settings.load(name)
    if not s.writable:
        allowed = ", ".join(sorted(db_settings.WRITABLE_DATABASES))
        raise ReadOnlyDatabaseError(f"Database '{s.name}' is read-only; only {allowed} accepts writes")
    return s


def _qualified(table: str, schema: str | None) -> str:
    return f"{schema}.{table}" if schema else table


def _reflect(conn: Connection, name: str, table: str, schema: str | None) -> Table:
    try:
        return Table(table, MetaData(), schema=schema, autoload_with=conn)
    except NoSuchTableError:
        raise TableNotFoundError(
            f"Table {_qualified(table, schema)} does not exist in {name}: run its DDL file first "
            f"(python -m db apply sql/ddl/{name}/<file>.sql)"
        ) from None


def _has_unique_key(conn: Connection, table: str, schema: str | None, key: Sequence[str]) -> bool:
    wanted = set(key)
    inspector = inspect(conn)
    if set(inspector.get_pk_constraint(table, schema=schema).get("constrained_columns") or []) == wanted:
        return True
    if any(set(u["column_names"]) == wanted for u in inspector.get_unique_constraints(table, schema=schema)):
        return True
    return any(
        index.get("unique")
        and set(index["column_names"]) == wanted
        and not index.get("dialect_options", {}).get("postgresql_where")
        for index in inspector.get_indexes(table, schema=schema)
    )


def _check_upsert(conn: Connection, df: pd.DataFrame, target: Table, key: list[str], qualified: str) -> None:
    missing = [c for c in key if c not in df.columns]
    if missing:
        raise TableMismatchError(f"Upsert key column(s) {', '.join(missing)} are not in the DataFrame")
    if not _has_unique_key(conn, target.name, target.schema, key):
        raise TableMismatchError(
            f"{qualified} has no primary key or unique constraint on ({', '.join(key)}), which an upsert needs"
        )
    duplicated = df[df.duplicated(subset=key, keep=False)]
    if not duplicated.empty:
        examples = duplicated[key].drop_duplicates().head(5).to_dict("records")
        raise DuplicateKeyError(
            f"{len(duplicated)} rows share an upsert key ({', '.join(key)}); each key may appear once. "
            f"First duplicated keys: {examples}"
        )


def _records(df: pd.DataFrame, target: Table) -> list[dict]:
    json_columns = {c.name for c in target.columns if isinstance(c.type, JSON)}
    columns = list(df.columns)
    convert = [json_safe if c in json_columns else to_native for c in columns]
    return [
        {c: f(v) for c, f, v in zip(columns, convert, row, strict=True)}
        for row in df.itertuples(index=False, name=None)
    ]


def _first_line(exc: BaseException) -> str:
    message = str(getattr(exc, "orig", None) or exc).strip()
    return message.splitlines()[0] if message else type(exc).__name__
