"""
check_before_run(): find setup problems before anything is read, so a run fails in seconds with a clear
message instead of after a long query.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence

from . import settings as run_settings
from .errors import ConfigError
from .sinks import DatalabTarget

log = logging.getLogger(__name__)


def check_before_run(*, databases: Sequence[str] = (), datalab: DatalabTarget | None = None) -> None:
    """
    Check what this run needs. Raises ConfigError listing every problem found.

    - each CSV file in DATA_FILENAME_CSV exists
    - each database in `databases` that is configured accepts a connection (unconfigured ones are
      skipped with a warning, as read_db() does)
    - with DATALAB_WRITE=True (also during a dry run): datalab accepts a connection, and the target
      table exists with the target's columns and, for an upsert, a unique key on its key columns
    """
    s = run_settings.load()
    log.info("Run settings: %s", s.describe())
    problems: list[str] = []

    for path in s.data_files:
        if not path.is_file():
            problems.append(f"DATA_FILENAME_CSV: file not found: {path}")

    needed = list(dict.fromkeys(databases))
    if s.datalab_write and "datalab" not in needed:
        needed.append("datalab")
    reachable: set[str] = set()
    if needed:
        problems += _check_databases(needed, s.datalab_write, reachable)

    if s.datalab_write:
        if datalab is None:
            problems.append("DATALAB_WRITE=True in .env, but main.py names no datalab target")
        elif "datalab" in reachable:
            problems += _check_target(datalab)

    if problems:
        raise ConfigError("The run cannot start:\n  - " + "\n  - ".join(problems))


def _check_databases(names: list[str], datalab_write: bool, reachable: set[str]) -> list[str]:
    """Problems found; the names that accepted a connection are added to `reachable`."""
    from db import check_connection, is_configured  # imported here: projects without databases can delete db/

    problems = []
    for name in names:
        if not is_configured(name):
            if name == "datalab" and datalab_write:
                problems.append("DATALAB_WRITE=True, but datalab is not configured (DB_HOST_DATALAB is empty)")
            else:
                log.warning("%s is not configured (DB_HOST_%s is empty): it will be skipped", name, name.upper())
            continue
        status = check_connection(name)
        if status.ok:
            reachable.add(name)
        else:
            problems.append(f"cannot connect to {name}: {status.error}")
    return problems


def _check_target(target: DatalabTarget) -> list[str]:
    from db import check_table

    key = target.key if target.mode == "upsert" else None
    problems = check_table("datalab", target.table, target.schema, columns=target.columns, key=key)
    if problems and target.ddl is not None:
        ddl = target.ddl.relative_to(run_settings.PROJECT_ROOT) if target.ddl.is_relative_to(
            run_settings.PROJECT_ROOT) else target.ddl
        problems[-1] += f". Create or update the table with: python -m db apply {ddl}"
    return [f"DATALAB_WRITE=True, but {p}" for p in problems]
