# pipeline/sources.py
"""
Reading inputs: database queries and CSV files, each tagged with a 'source' column, stacked by combine().
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from . import settings as run_settings
from .errors import ConfigError, NoInputError

log = logging.getLogger(__name__)

SOURCE_COLUMN = "source"


def read_db(database: str, sql: str | Path, params: dict | None = None, *, required: bool = False
            ) -> pd.DataFrame | None:
    """
    Run a query on `database` and add a 'source' column with the database name.

    A database whose DB_HOST_<NAME> is empty in .env is skipped with a warning and gives None,
    which combine() ignores; with required=True it stops the run instead.

    >>> read_db("prominence", QUERY_FILE, params={"vessels": None, "since": since})
    >>> read_db("triton", QUERY_FILE, params={"vessels": None, "since": since})
    >>> read_db("datalab", "SELECT * FROM analytics.example_boiler_monthly WHERE month >= :m", {"m": m})
    """
    from db import is_configured, read_df  # imported here: projects without databases can delete db/

    if not is_configured(database):
        message = f"{database} is not configured (DB_HOST_{database.upper()} is empty in .env)"
        if required:
            raise ConfigError(message)
        log.warning("%s: skipped", message)
        return None
    return _tag(read_df(database, sql, params), database)


def read_csv_files(files: Iterable[str | Path] | None = None, **read_csv_kwargs) -> list[pd.DataFrame]:
    """
    Read CSV files and add a 'source' column 'csv:<file name>'. Returns one DataFrame per file.

    files            default: DATA_FILENAME_CSV in .env (none if it is empty). Relative names are
                     taken from DATA_DIR (data/).
    read_csv_kwargs  passed to pandas.read_csv. 'NULL', 'NA' and empty cells are read as missing.

    >>> read_csv_files(parse_dates=["utc_time"])                        # files from .env
    >>> read_csv_files(["sample/boiler_report_inputs.csv"], parse_dates=["utc_time"])
    >>> read_csv_files(sep=";", decimal=",")                            # European CSV
    """
    s = run_settings.load()
    paths = list(s.data_files) if files is None else [run_settings.resolve(f, s.data_dir) for f in files]
    frames = []
    for path in paths:
        if not path.is_file():
            raise ConfigError(f"CSV file not found: {path}")
        df = pd.read_csv(path, **read_csv_kwargs).copy()
        label = path.relative_to(s.data_dir) if path.is_relative_to(s.data_dir) else path
        log.info("read_csv_files: %d rows from %s", len(df), label)
        frames.append(_tag(df, f"csv:{label}"))
    return frames


def combine(frames: Iterable[pd.DataFrame | None]) -> pd.DataFrame:
    """
    Stack the DataFrames of several sources. Skipped sources (None) are ignored.
    All sources must have the same columns, in any order.

    Raises NoInputError if every source was skipped.
    """
    present = [f for f in frames if f is not None]
    if not present:
        raise NoInputError(
            "No input: every source was skipped. Configure a database in .env (DB_HOST_<NAME>), "
            "set DATA_FILENAME_CSV, or check DATABASES in main.py."
        )
    reference = present[0]
    for other in present[1:]:
        if set(other.columns) != set(reference.columns):
            first, second = _source_name(reference), _source_name(other)
            only_first = sorted(set(reference.columns) - set(other.columns))
            only_second = sorted(set(other.columns) - set(reference.columns))
            raise ValueError(
                f"Sources have different columns: only in {first}: {only_first or '-'}; "
                f"only in {second}: {only_second or '-'}"
            )
    non_empty = [f[reference.columns] for f in present if not f.empty]
    if not non_empty:
        return reference.iloc[0:0]
    combined = pd.concat(non_empty, ignore_index=True)
    if len(present) > 1:
        counts = combined[SOURCE_COLUMN].value_counts(sort=False).to_dict()
        log.info("combine: %d rows (%s)", len(combined), ", ".join(f"{k}: {v}" for k, v in counts.items()))
    return combined


def _tag(df: pd.DataFrame, source: str) -> pd.DataFrame:
    if SOURCE_COLUMN in df.columns:
        raise ValueError(f"The input already has a '{SOURCE_COLUMN}' column ({source}); rename it in the query or file")
    df.insert(0, SOURCE_COLUMN, source)
    return df


def _source_name(df: pd.DataFrame) -> str:
    return str(df[SOURCE_COLUMN].iloc[0]) if len(df) else "an empty source"
