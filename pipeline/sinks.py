# pipeline/sinks.py
"""
Writing results: to datalab (DATALAB_WRITE) and/or to a CSV file (OUTPUT_FILENAME_CSV); nothing with DRY_RUN.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import settings as run_settings
from .errors import ConfigError

log = logging.getLogger(__name__)

_FROM_ENV = object()


@dataclass(frozen=True)
class DatalabTarget:
    """
    A datalab table a job writes to. Defined once in main.py, used by check_before_run() and write_outputs().

    schema, table  the table, created beforehand by its DDL file
    mode           "append" | "upsert" | "replace" (see db.write_df)
    key            upsert key: the table's primary key or unique columns
    columns        columns the job writes; checked against the table before the run starts
    ddl            the DDL file, named in the error message when the table is missing or differs
    update_columns columns an upsert overwrites; None = every column not in key

    >>> DatalabTarget(schema="analytics", table="vessel_daily", mode="append")
    >>> DatalabTarget(schema="analytics", table="vessel_monthly", mode="upsert", key=("vessel", "month"),
    ...               columns=OUTPUT_COLUMNS, ddl=Path("sql/ddl/datalab/vessel_monthly.sql"))
    """

    schema: str
    table: str
    mode: str = "append"
    key: Sequence[str] | None = None
    columns: Sequence[str] = ()
    ddl: Path | None = None
    update_columns: Sequence[str] | None = None

    def __post_init__(self) -> None:
        if self.mode not in ("append", "upsert", "replace"):
            raise ConfigError(f"DatalabTarget mode must be append, upsert or replace, got {self.mode!r}")
        if self.mode == "upsert" and not self.key:
            raise ConfigError(f"DatalabTarget {self.qualified}: mode='upsert' needs key=(...)")

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.table}"


def write_outputs(df: pd.DataFrame, *, datalab: DatalabTarget | None = None, csv_file=_FROM_ENV) -> None:
    """
    Write the result where .env says: datalab if DATALAB_WRITE=True, a CSV file if OUTPUT_FILENAME_CSV
    is set, nothing if DRY_RUN=True (then it logs what it would have written).

    datalab   the target table; required when DATALAB_WRITE=True
    csv_file  default: OUTPUT_FILENAME_CSV from .env. A name overrides it, None switches CSV off.

    >>> write_outputs(result, datalab=DATALAB)                         # as .env says
    >>> write_outputs(result, datalab=DATALAB, csv_file=None)          # never a CSV
    >>> write_outputs(result, datalab=DATALAB, csv_file="monthly_{date}.csv")
    """
    s = run_settings.load()
    if s.datalab_write and datalab is None:
        raise ConfigError("DATALAB_WRITE=True in .env, but main.py passes no datalab target to write_outputs()")
    csv_name = s.output_file if csv_file is _FROM_ENV else csv_file

    if df.empty:
        log.warning("The result is empty: nothing to write")
        return
    if s.dry_run:
        log.info("DRY_RUN=True: nothing is written. Result: %d rows x %d columns\n%s",
                 len(df), df.shape[1], _preview(df))
    elif not s.datalab_write and not csv_name:
        log.info("No output switched on (DATALAB_WRITE=False, OUTPUT_FILENAME_CSV empty). "
                 "Result: %d rows x %d columns\n%s", len(df), df.shape[1], _preview(df))
    if s.datalab_write:
        to_datalab(df, datalab)
    if csv_name:
        to_csv(df, csv_name)


def to_datalab(df: pd.DataFrame, target: DatalabTarget) -> int:
    """
    Write `df` into a datalab table if DATALAB_WRITE=True and DRY_RUN=False. Returns rows written.
    Use it directly for a second table:  to_datalab(daily, DAILY_TARGET)
    """
    s = run_settings.load()
    if not s.datalab_write:
        log.debug("DATALAB_WRITE=False: %s not written", target.qualified)
        return 0
    if s.dry_run:
        log.info("DRY_RUN: would %s %d rows into datalab %s", target.mode, len(df), target.qualified)
        return 0
    from db import write_df  # imported here: projects without databases can delete db/

    return write_df("datalab", df, target.table, target.schema, mode=target.mode, key=target.key,
                    update_columns=target.update_columns)


def to_csv(df: pd.DataFrame, name: str, **to_csv_kwargs) -> Path | None:
    """
    Write `df` to a CSV file under DATA_DIR unless DRY_RUN=True. {date}/{datetime} in the name are replaced.
    Use it directly for an extra file:  to_csv(raw, "raw_inputs_{date}.csv")
    """
    path = run_settings.output_path(name)
    if run_settings.load().dry_run:
        log.info("DRY_RUN: would write %d rows to %s", len(df), path)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    df.to_csv(partial, index=False, **to_csv_kwargs)
    partial.replace(path)  # readers never see a half-written file
    log.info("to_csv: wrote %d rows to %s", len(df), path)
    return path


def _preview(df: pd.DataFrame, rows: int = 10) -> str:
    with pd.option_context("display.max_columns", None, "display.width", 250):
        return df.head(rows).to_string()
