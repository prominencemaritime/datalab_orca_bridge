# datalab_orca_bridge — risk engine → ORCA external_data

A scheduled job that publishes the purchasing **risk-engine** results to the ORCA
platform. It reads the engine's output in DataLab
(`analytics.purchasing_case_risk_assignments`) and reconciles it into the ORCA
**External Data Contract** tables (`external_data.fields`,
`external_data.field_values`), which the platform renders as a **Risk** column on
the **Purchase → Case Approval List**: a coloured band chip per case, with a
hover listing the risk components that fired.

It is built on the `data-pipeline-template` (the `db/`, `scheduler/`, `pipeline/`
modules are copied unchanged), but the DataFrame read→process→write path is not
used: the whole job is one atomic SQL reconcile run through `db.execute_script`.

```
datalab_orca_bridge/
├── main.py                       entry point: setup_logging() + start(run)
├── risk_external/
│   ├── __init__.py
│   └── sync.py                   the job: pre-flight + execute_script reconcile
├── db/                           module: databases                     (copy unchanged)
├── scheduler/                    module: once or on a schedule         (copy unchanged)
├── pipeline/                     module: run helpers (settings, logging)(copy unchanged)
├── sql/
│   ├── ddl/datalab/
│   │   ├── external_data.sql         fields + field_values (test harness in DataLab)
│   │   └── 01_fields_seed.sql        registers the 9 risk fields (seed, run once)
│   └── dql/datalab/
│       ├── external_data_sync.sql    the reconcile (execute_script form, no BEGIN/COMMIT)
│       ├── 02_field_values_load.sql  the same reconcile, psql form (manual runs)
│       └── verify.sql                post-sync checks (read-only)
├── docs/
│   ├── ORCA_SCHEMA_NOTES.md
│   └── ORCA_admin_questions.md    open questions for the ORCA platform team
├── certs/global-bundle.pem        AWS RDS certificate bundle (public, committed)
├── logs/                          log files and scheduler status (gitignored)
├── tests/
├── .env.example
├── Dockerfile, docker-compose.yml, docker-compose.override.yml.example
└── requirements.txt, requirements-dev.txt
```

---

## 1. What it writes, and why that shape

The External Data Contract is entity-attribute-value: `fields` is the metric
catalog (one row per metric), `field_values` holds one value per metric per
entity. The entity here is the requisition/case: `entity_type =
'purchasing_requisition'`, `entity_id = pr.id` (the `core_prominence`
requisition id, a `bigint` — **not** the varchar `case_id`).

Design (one field per metric, all `string`, value in `value_text` only — the
contract forbids filling more than one value column per row):

| field key | carries | role on the platform |
|---|---|---|
| `total_risk` | the overall band (`HIGH`/`MEDIUM`/`LOW`/`INSUFFICIENT_DATA`) | the chip colour |
| `cost_risk`, `lifetime_risk`, `not_cheapest_risk`, `new_supplier_risk`, `supplier_score_risk`, `spare_quality_risk`, `unplanned_risk`, `one_supplier_risk` | that component's explanation | the hover bullets |

`total_risk` is written for every scored case. A component field is written only
for cases where that component produced a hover bullet (the engine's
`hover_details` already keeps MEDIUM/HIGH and drops the rest), so **no row = no
bullet**. `INSUFFICIENT_DATA` is a first-class chip state, shown, not blank.

Open items that depend on how the platform reads the contract are tracked in
`docs/ORCA_admin_questions.md` — read it before any production cutover.

---

## 2. The reconcile

`sql/dql/datalab/external_data_sync.sql`, run via `db.execute_script("datalab", …)`
in one transaction:

1. **UPSERT** every `(field_id, entity_id)` that should exist now
   (`ON CONFLICT (field_id, entity_id) DO UPDATE`).
2. **DELETE** any of **our** field rows no longer desired — a component dropped
   out of a case's `hover_details`, or the case disappeared. Scoped strictly to
   the nine field ids, so other teams' fields on `purchasing_requisition` are
   never touched. No `TRUNCATE`, no full-table `replace`.

The DataFrame sink is deliberately not used: its `upsert` mode can't express the
scoped delete, and `replace` would truncate the whole shared table (which the
contract forbids). `execute_script` gives one atomic, correctly-scoped reconcile.

`02_field_values_load.sql` is the same logic with explicit `BEGIN`/`COMMIT` for
running by hand in psql; `external_data_sync.sql` drops those because
`execute_script` manages the transaction itself.

---

## 3. Setup

```zsh
cp .env.example .env
vim .env
```

The job uses the **datalab** connection only (it reads `analytics.*` and
`core_prominence_public.*`, both schemas inside DataLab, and writes
`external_data.*`). `prominence`/`triton` need not be configured for this job,
though `python -m db` will check them if their `DB_HOST_*` is set.

In `.env`, fill in at least:
- `DB_NAME_DATALAB`, `DB_USER_DATALAB` (IAM login, no password; credentials from
  `~/.aws/credentials` on the Mac, the instance role on a server)
- On the Mac, the SSH tunnel for prominence/triton if you keep them configured
  (`USE_SSH_TUNNEL=True`, `SSH_HOST`, `SSH_USER`, `SSH_KEY_PATH`); DataLab is
  always reached directly (`USE_SSH_TUNNEL_DATALAB=False`).
- To write: `DATALAB_WRITE=True`.

The datalab user must be `data` or a member of it: `external_data` and its tables
are owned by `data`, so the UPSERT/DELETE need that role. `python -m db` prints
`current_user` — confirm it is `data@…`.

---

## 4. Running

```zsh
python -m db                                           # connections: route, login, TLS, OK/error
pytest                                                 # unit tests, no database needed

# one-time: create the tables (DataLab test harness) and register the fields
python -m db apply sql/ddl/datalab/external_data.sql   # fields + field_values + ownership to data
python -m db apply sql/ddl/datalab/01_fields_seed.sql  # the 9 risk fields

# a dry run validates the tables and writes nothing
DRY_RUN=True python -m main

# the real reconcile into external_data.field_values
DATALAB_WRITE=True python -m main

# verify (read-only): row counts per field, invariants, band distribution
psql "$DATALAB_URL" -f sql/dql/datalab/verify.sql      # or \i from a psql session
```

`verify.sql` checks B, D and E should each return 0 rows; A/C/F are summaries.

To run on a schedule, set `USE_SCHEDULER=True` and one `SCHEDULE_*` group in
`.env` (see §6), then `python -m main` (or `docker compose up -d`).

---

## 5. main.py and the job

`main.py` is minimal: `setup_logging()` then `sys.exit(start(run))`. All the work
is in `risk_external/sync.py`:

- **pre-flight** (always, even under `DRY_RUN`): `check_table` confirms both
  tables exist and `field_values` has the `(field_id, entity_id)` upsert key,
  failing fast with a clear message otherwise.
- **guards**: `DRY_RUN=True` logs intent and writes nothing; `DATALAB_WRITE=False`
  skips the write.
- **write**: `execute_script("datalab", external_data_sync.sql)`.
- **finally**: `close_all()` drops connections/tunnels, so the next scheduled run
  opens fresh ones.

Exit codes: 0 success, 1 failed run, 2 setup problem (message only), 130 Ctrl+C,
143 stopped by `docker stop` during a run (the write rolls back).

---

## 6. Scheduler

Set in `.env`. `USE_SCHEDULER=False` (default): `python -m main` runs once.
`USE_SCHEDULER=True`: it runs `run()` on exactly one of:

| Kind | Settings | Example |
|---|---|---|
| Every N hours | `SCHEDULE_FREQUENCY_HOURS`, optional `SCHEDULE_START_AT` | `6` and `00:15` → 00:15, 06:15, 12:15, 18:15 |
| Times on days | `SCHEDULE_TIMES`, optional `SCHEDULE_DAYS` | `06:30,18:30` and `mon-fri` |
| Cron | `SCHEDULE_CRON` | `0 7 1 * *`; `0 */2 * * mon-fri` |

Check a schedule before deploying: `python -m scheduler` prints it and the next 5
run times. Behaviour: one run at a time (an overlapping run is skipped and
logged); a run may start up to `SCHEDULE_MISFIRE_GRACE_MINUTES` (10) late; a
failed run is logged and the next still happens; settings are read at start, so
restart after changing `.env`. Pick a cadence to match how fresh ORCA needs the
values (question 7 in `docs/ORCA_admin_questions.md`).

---

## 7. Databases: db/

A database is named by the suffix of its `.env` settings
(`DB_HOST_DATALAB` → `"datalab"`). This job uses `execute_script` and
`check_table` on `datalab`; the full `db` API is available if needed:

```python
from db import read_df, write_df, transaction, execute_script, check_table, close_all
```

| Function | |
|---|---|
| `execute_script(db, path)` | run a `.sql` file in one transaction, as-is (no bind parameters) — used by the reconcile |
| `check_table(db, table, schema, columns=, key=)` | pre-flight: table exists, columns present, upsert key unique |
| `read_df(db, sql, params)` | query → DataFrame (not used by the job; handy for inspection) |
| `write_df(db, df, table, schema, mode=, key=)` | DataFrame → table (`append`/`upsert`/`replace`) |
| `transaction(db)` / `connect(db)` | connection with / without commit |
| `close_all()` | close every engine and tunnel |

Every connection gets: **read-only** on all databases but datalab; **TLS**
`verify-full` against `certs/global-bundle.pem` (also through the tunnel);
10 s connect timeout; session time zone UTC; **IAM login** for datalab (a fresh
token per connection); **SSH tunnel** when `USE_SSH_TUNNEL=True`.

Commands:

```zsh
python -m db                                   # check every configured database
python -m db apply sql/ddl/datalab/<file>.sql  # run a DDL/seed file on datalab
```

`db/io.py` docstrings have the details.

---

## 8. Tests

```zsh
pytest                    # unit tests (settings, SQL checks, scheduler) — no database
pytest -m postgres        # integration tests against a local PostgreSQL (skipped unless TEST_PG_* set)
```

`tests/conftest.py` clears every setting and points the modules at a non-existent
`.env`, so tests never read your real `.env`.

---

## 9. Deleting the template example

This project replaced the template's boiler-metrics example. Remove its leftovers
(the `example/` package is already deleted; these may remain): `tests/example/`,
`sql/dql/core/boiler_report_inputs.sql`, `sql/ddl/datalab/example_boiler_monthly.sql`,
`data/sample/boiler_report_inputs.csv`, and — if present — example references in
`tests/test_main.py`. (This project's `main.py` already imports nothing from the
example.)

---

## 10. Production cutover

The same SQL and `sync.py` run unchanged against the production ORCA database;
only the `datalab` connection target changes. Differences from the DataLab test:
- **Do not** apply `external_data.sql` (the test DDL) or any teardown there —
  `external_data` is the platform's real schema, owned by the platform.
- The field seed (`01_fields_seed.sql`) is applied only if admins accept direct
  `INSERT` registration (question 5).
- Confirm the connecting role has write rights on `external_data` (question 4).
- Resolve questions 1–3 in `docs/ORCA_admin_questions.md` first — each could
  change the field design.

---

## 11. Updating a module from the template

The `db/`, `scheduler/`, `pipeline/` modules are copies. To update one:

```zsh
git remote add template git@github.com:prominencemaritime/data-pipeline-template.git  # once
git fetch template
git diff HEAD template/main -- db/           # what would change
git checkout template/main -- db/            # take the template's db/
pytest && git commit -m "Update db/ from template"
```

Compare `__version__` in each module's `__init__.py` to see which lag behind.

---

## 12. Troubleshooting

| Message | Cause and fix |
|---|---|
| `external_data sync pre-flight failed: table … does not exist` | run the DDL/seed: `python -m db apply sql/ddl/datalab/external_data.sql` then `01_fields_seed.sql` |
| `… has no primary key or unique constraint on (field_id, entity_id)` | the `field_values` unique constraint is missing: re-apply `external_data.sql` |
| `permission denied for schema external_data` | the datalab user is not `data` or a member: see §3 |
| `new row … violates check constraint "field_values_exactly_one_value"` | a row set more than one `value_*` column (or none): the engine should set `value_text` only |
| `PAM authentication failed` (datalab) | IAM: wrong `DB_REGION_DATALAB`, wrong user, or the role lacks `rds-db:connect` |
| `Certificate bundle … not found` | `certs/global-bundle.pem` missing: copy it from the risk engine's `secrets/` |
| `A value is required for bind parameter 'x'` | a colon-word in a query parsed as a bind param — but the reconcile runs via `execute_script`, which does **not** parse bind parameters, so this should not arise there |
| Container restarts every few seconds | `restart: unless-stopped` with `USE_SCHEDULER=False` |
