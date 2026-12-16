# risk_external/sync.py
"""
Sync risk-engine output into external_data.field_values for the ORCA platform.

The entire reconcile (UPSERT desired rows + DELETE our-field rows no longer
desired) is one atomic SQL transaction in sql/dql/datalab/external_data_sync.sql,
run through db.execute_script. This honours the contract's "one transaction, no
half-loaded set" rule directly, and scopes the delete to the fields this engine
owns.

Wire it in main.py:

    from scheduler.runner import start
    from risk_external.sync import run

    if __name__ == "__main__":
        setup_logging()
        sys.exit(start(run))

Run switches (.env):
    DATALAB_WRITE=True   actually write; False = log intent and skip
    DRY_RUN=True         overrides the above: never writes
    USE_SCHEDULER + SCHEDULE_*   run once vs on a schedule
"""
from __future__ import annotations

import logging
from pathlib import Path

from pipeline import settings as run_settings

log = logging.getLogger(__name__)

SYNC_SQL = Path("sql/dql/datalab/external_data_sync.sql")

# The two tables the sync touches; checked before the (potentially long) write.
_FIELDS = ("external_data", "fields")
_FIELD_VALUES = ("external_data", "field_values")


def run() -> None:
    """Reconcile external_data.field_values with the current engine output."""
    s = run_settings.load()

    # Imported here so a checkout without db/ still imports this module.
    from db import check_table, close_all, execute_script

    try:
        # Pre-flight (always, even under DRY_RUN): fail fast with a clear message
        # if a table or the upsert key is missing, rather than part-way through
        # the write. Mirrors the template's check-before-run.
        problems = (
            check_table("datalab", _FIELDS[1], _FIELDS[0], columns=("id", "entity_type", "key"))
            + check_table("datalab", _FIELD_VALUES[1], _FIELD_VALUES[0],
                          columns=("field_id", "entity_id", "value_text",
                                   "value_number", "value_bool", "value_timestamp", "computed_at"),
                          key=("field_id", "entity_id"))
        )
        if problems:
            raise RuntimeError(
                "external_data sync pre-flight failed:\n  - "
                + "\n  - ".join(problems)
                + "\nApply the DDL first: python -m db apply sql/ddl/datalab/external_data.sql"
            )

        if s.dry_run:
            log.info("DRY_RUN=True: tables OK; external_data sync not run (would execute %s)", SYNC_SQL.name)
            return
        if not s.datalab_write:
            log.info("DATALAB_WRITE=False: tables OK; external_data sync skipped (would execute %s)", SYNC_SQL.name)
            return

        execute_script("datalab", SYNC_SQL)
        log.info("external_data sync: reconcile committed (%s)", SYNC_SQL.name)
    finally:
        close_all()  # drop connections/tunnels; the next scheduled run opens fresh ones
