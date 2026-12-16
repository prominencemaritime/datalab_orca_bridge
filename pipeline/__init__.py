"""
Run helpers for main.py: settings from .env, logging, reading inputs, writing outputs, checks before a run.

    check_before_run(databases=DATABASES, datalab=DATALAB)      fail fast on setup problems
    frames = [read_db("prominence", QUERY_FILE, params=...)]    a database query (None if not configured)
    frames += read_csv_files(parse_dates=["utc_time"])          the CSV files in DATA_FILENAME_CSV
    raw = combine(frames)                                       one DataFrame with a 'source' column
    write_outputs(result, datalab=DATALAB)                      datalab and/or CSV, as .env says
    to_csv(df, "extra_{date}.csv"), to_datalab(df, TARGET)      extra outputs

.env switches (reference: pipeline/settings.py): DRY_RUN, DATALAB_WRITE, DATA_FILENAME_CSV,
OUTPUT_FILENAME_CSV, DATA_DIR, LOG_LEVEL, LOG_FILE.

Uses db/ for database sources and datalab writes; with CSV files only, db/ can be deleted.
"""
__version__ = "1.0.0"

from .checks import check_before_run
from .errors import ConfigError, NoInputError
from .logs import setup_logging
from .settings import RunSettings
from .settings import load as load_settings
from .sinks import DatalabTarget, to_csv, to_datalab, write_outputs
from .sources import SOURCE_COLUMN, combine, read_csv_files, read_db

__all__ = [
    "__version__",
    "check_before_run",
    "setup_logging",
    "load_settings",
    "RunSettings",
    "read_db",
    "read_csv_files",
    "combine",
    "SOURCE_COLUMN",
    "write_outputs",
    "to_datalab",
    "to_csv",
    "DatalabTarget",
    "ConfigError",
    "NoInputError",
]
