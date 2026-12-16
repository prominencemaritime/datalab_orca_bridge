"""
main.py: what this project does. Read -> process -> write, once or on a schedule.

Edit the SETTINGS block and run() below. Switches that differ between machines, or that you flip
without touching code, live in .env:
    DRY_RUN, DATALAB_WRITE, DATA_FILENAME_CSV, OUTPUT_FILENAME_CSV, LOG_*   (pipeline/settings.py)
    USE_SCHEDULER, SCHEDULE_*                                             (scheduler/settings.py)
    DB_*, SSH_*                                                           (db/settings.py)

Run:            python -m main
One-off value:  DRY_RUN=True python -m main          (the environment wins over .env)
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db import close_all
from example.metrics import KEY_COLUMNS, OUTPUT_COLUMNS, compute_monthly_metrics
from pipeline import DatalabTarget, check_before_run, combine, read_csv_files, read_db, setup_logging, write_outputs
from scheduler import start

log = logging.getLogger("main")

SQL_DIR = Path(__file__).resolve().parent / "sql"


# =============================================================================
# SETTINGS: what this job reads and writes.
# To switch to an alternative, comment out the active line and uncomment the alternative.
# =============================================================================

# Databases to run QUERY_FILE on, in this order. A database whose DB_HOST_<NAME> is empty in .env
# is skipped with a warning, so the same main.py works where Triton is not set up.
DATABASES = ["prominence"]
# DATABASES = ["prominence", "triton"]
# DATABASES = []                                       # no database: CSV input only (DATA_FILENAME_CSV)

QUERY_FILE = SQL_DIR / "dql" / "core" / "boiler_report_inputs.sql"

# Bind parameter vessels: a list of vessel names, or None for all active vessels.
VESSELS = None
# VESSELS = ["EREIKOUSA"]
# VESSELS = ["EREIKOUSA", "LEFKADA I", "ARKOUDI"]

# Bind parameter since: reports from (now - LOOKBACK) on. Recomputed at every run, so a scheduled
# job's window moves with time. SINCE, if set, is a fixed start instead.
LOOKBACK = timedelta(days=365)
# LOOKBACK = timedelta(days=30)
SINCE = None
# SINCE = datetime(2026, 1, 1, tzinfo=timezone.utc)

# The datalab table written when DATALAB_WRITE=True in .env. Create it first, once:
#     python -m db apply sql/ddl/datalab/example_boiler_monthly.sql
DATALAB = DatalabTarget(
    schema="analytics",
    table="example_boiler_monthly",
    mode="upsert",                                     # update rows whose key exists, insert the others
    # mode="replace",                                  # delete all rows, then insert (one transaction)
    # mode="append",                                   # insert only: every run adds its rows again
    key=KEY_COLUMNS,                                   # the table's primary key (source, vessel, month)
    columns=OUTPUT_COLUMNS,                            # checked against the table before the run
    ddl=SQL_DIR / "ddl" / "datalab" / "example_boiler_monthly.sql",
)


# =============================================================================
# THE RUN
# =============================================================================

def run() -> None:
    """One run: read, process, write. Called once, or by the scheduler at every scheduled time."""
    since = SINCE or datetime.now(timezone.utc) - LOOKBACK
    try:
        # 0. CHECK: databases reachable, CSV files present, datalab table ready (if DATALAB_WRITE=True)
        check_before_run(databases=DATABASES, datalab=DATALAB)

        # 1. READ: each source gives a DataFrame with a 'source' column; combine() stacks them.
        frames = [read_db(db, QUERY_FILE, params={"vessels": VESSELS, "since": since}) for db in DATABASES]
        frames += read_csv_files(parse_dates=["utc_time"])          # DATA_FILENAME_CSV; nothing if empty
        # frames.append(read_db("datalab", "SELECT ... FROM analytics.my_table WHERE month >= :m",
        #                       params={"m": since.date()}))      # also read from datalab (same columns!)
        raw = combine(frames)
        if raw.empty:
            log.warning("No input rows since %s: nothing to do", since.date())
            return

        # 2. PROCESS: one row per source, vessel and month; one column per function in example/metrics.py.
        result = compute_monthly_metrics(raw)
        # result = result[result["n_sea_reports"] > 0]           # e.g. keep months with sea passages only

        # 3. WRITE: datalab if DATALAB_WRITE=True, a CSV if OUTPUT_FILENAME_CSV is set, nothing if DRY_RUN=True.
        write_outputs(result, datalab=DATALAB)
        # write_outputs(result, datalab=DATALAB, csv_file=None)               # never a CSV, whatever .env says
        # to_csv(raw, "raw_inputs_{date}.csv")                                # also keep the raw input as CSV
        # to_datalab(other_df, OTHER_TARGET)                                  # a second datalab table
        #   (to_csv and to_datalab: from pipeline import to_csv, to_datalab; both obey DRY_RUN)
    finally:
        close_all()  # close database connections and tunnels: the next scheduled run opens fresh ones


if __name__ == "__main__":
    setup_logging()
    sys.exit(start(run))
