# pipeline/settings.py
"""
Run switches from .env, read on first use.

DRY_RUN              False      True: read, compute and check everything, then write nothing
                                (overrides DATALAB_WRITE and OUTPUT_FILENAME_CSV)
DATALAB_WRITE        False      True: write results to datalab (the table must already exist)
DATA_FILENAME_CSV               input CSV file(s), comma-separated, relative to DATA_DIR; empty = none
OUTPUT_FILENAME_CSV             output CSV file, relative to DATA_DIR; empty = none.
                                {date} and {datetime} in the name are replaced (UTC):
                                results_{date}.csv -> results_2026-11-30.csv
DATA_DIR             data       folder for CSV files, relative to the project root
LOG_LEVEL            INFO       DEBUG | INFO | WARNING | ERROR
LOG_FILE                        log file under logs/, e.g. main.log; empty = console only
LOG_MAX_BYTES        10485760   size at which the log file is rotated
LOG_BACKUP_COUNT     5          rotated files kept
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from pathlib import Path

from . import _env
from .errors import ConfigError

PROJECT_ROOT = _env.PROJECT_ROOT
LOGS_DIR = PROJECT_ROOT / "logs"


@dataclass(frozen=True)
class RunSettings:
    dry_run: bool
    datalab_write: bool
    data_files: tuple[Path, ...]
    output_file: str | None
    data_dir: Path
    log_level: str
    log_file: Path | None
    log_max_bytes: int
    log_backup_count: int

    def describe(self) -> str:
        files = ", ".join(str(p.relative_to(self.data_dir)) if p.is_relative_to(self.data_dir) else str(p)
                          for p in self.data_files) or "-"
        return (f"DRY_RUN={self.dry_run}, DATALAB_WRITE={self.datalab_write}, "
                f"DATA_FILENAME_CSV={files}, OUTPUT_FILENAME_CSV={self.output_file or '-'}")


def load() -> RunSettings:
    """The run settings, read once per process."""
    return _load()


def reset() -> None:
    """Forget cached settings (tests, or after changing the environment)."""
    _load.cache_clear()
    _env.clear_cache()


@cache
def _load() -> RunSettings:
    try:
        data_dir = project_path(_env.get("DATA_DIR", "data"))
        log_level = _env.get("LOG_LEVEL", "INFO").upper()
        if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ConfigError(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {log_level!r}")
        log_file = _env.get("LOG_FILE")
        return RunSettings(
            dry_run=_env.get_bool("DRY_RUN", False),
            datalab_write=_env.get_bool("DATALAB_WRITE", False),
            data_files=tuple(resolve(name, data_dir) for name in _env.get_list("DATA_FILENAME_CSV")),
            output_file=_env.get("OUTPUT_FILENAME_CSV"),
            data_dir=data_dir,
            log_level=log_level,
            log_file=resolve(log_file, LOGS_DIR) if log_file else None,
            log_max_bytes=_env.get_int("LOG_MAX_BYTES", 10_485_760, minimum=1024),
            log_backup_count=_env.get_int("LOG_BACKUP_COUNT", 5, minimum=0),
        )
    except _env.SettingError as exc:
        raise ConfigError(str(exc)) from None


def project_path(value: str) -> Path:
    """~ expanded; a relative path is taken from the project root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def resolve(name: str | Path, folder: Path) -> Path:
    """~ expanded; a relative name is taken from `folder`."""
    path = Path(name).expanduser()
    return path if path.is_absolute() else folder / path


def output_path(pattern: str, now: datetime | None = None) -> Path:
    """The output file for a name pattern: {date} and {datetime} replaced (UTC), relative to DATA_DIR."""
    now = now or datetime.now(timezone.utc)
    name = pattern.replace("{date}", f"{now:%Y-%m-%d}").replace("{datetime}", f"{now:%Y%m%d_%H%M%S}")
    return resolve(name, load().data_dir)


def log_level_number() -> int:
    return getattr(logging, load().log_level)
