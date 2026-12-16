"""
main.py: sync risk-engine output into external_data.field_values (ORCA).

Read -> reconcile -> write, once or on a schedule. Switches live in .env:
    DRY_RUN, DATALAB_WRITE, LOG_*            (pipeline/settings.py)
    USE_SCHEDULER, SCHEDULE_*                (scheduler/settings.py)
    DB_*, SSH_*                              (db/settings.py)

Run:            python -m main
One-off value:  DRY_RUN=True python -m main          (the environment wins over .env)

The whole job lives in risk_external/sync.py: an atomic UPSERT + scoped DELETE
reconcile run via db.execute_script. There is no DataFrame source/compute/sink
path here, so the example's DATABASES / QUERY_FILE / DatalabTarget scaffolding
is gone.
"""
from __future__ import annotations

import sys

from pipeline import setup_logging
from risk_external.sync import run
from scheduler import start

if __name__ == "__main__":
    setup_logging()
    sys.exit(start(run))
