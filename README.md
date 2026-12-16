# Project template: databases, scheduler, read → process → write

A starter repository for data jobs that read core_prominence, core_triton, datalab and/or CSV files,
process the data in Python, and write the results to datalab and/or CSV, once or on a schedule.
Copy it for each new project (GitHub: "Use this template"), adapt `main.py`, run.

It contains three self-contained modules, copied unchanged into every project, and one example:

| Folder | What it does | Needs |
|---|---|---|
| `db/` | Database access: read from any configured database, write to datalab only. TLS, SSH tunnel, IAM login, read-only sessions, timeouts. | `.env` DB_* and SSH_* |
| `scheduler/` | Runs a function once, or on a schedule set in `.env` (every N hours, times on days, cron). | `.env` USE_SCHEDULER, SCHEDULE_* |
| `pipeline/` | Run helpers for `main.py`: switches from `.env`, logging, sources (database, CSV), outputs (datalab, CSV), checks before a run. | `.env` DRY_RUN, DATALAB_WRITE, *_CSV, LOG_*; uses `db/` |
| `example/` | Worked example: monthly boiler metrics per vessel from captain reports, one function per output column. | replace or delete |

```
data-pipeline-template/
├── main.py                       what the project does: SETTINGS block + run()
├── db/                           module: databases                     (copy unchanged)
├── scheduler/                    module: once or on a schedule         (copy unchanged)
├── pipeline/                     module: run helpers                   (copy unchanged)
├── example/metrics.py            the example's processing              (adapt or delete)
├── sql/
│   ├── dql/core/                 queries for core_prominence and core_triton
│   ├── dql/datalab/              queries for datalab (none yet)
│   └── ddl/datalab/              tables and views in datalab
├── certs/global-bundle.pem       AWS RDS certificate bundle (public, committed)
├── data/                         CSV input and output (gitignored, except data/sample/)
├── logs/                         log files and scheduler status (gitignored)
├── tests/                        pytest; tests/integration needs a local PostgreSQL
├── .env.example                  every setting, with examples → copy to .env
├── Dockerfile, docker-compose.yml, docker-compose.override.yml.example
└── requirements.txt, requirements-dev.txt
```

Each module folder has a `__version__` in its `__init__.py`, so copies in older projects can be compared
with the template (see [Updating a project from the template](#updating-a-project-from-the-template)).

---

## 1. One-time: set up the template repository

1. On GitHub, create an empty private repository `dskliros/data-pipeline-template` (no README, no .gitignore).
2. On the Mac, put the files in place and add the certificate bundle (the one the risk engine uses):

   ```zsh
   cd ~/Projects                                   # or wherever your projects live
   unzip ~/Downloads/template.zip                  # creates ./template
   mv template data-pipeline-template && cd data-pipeline-template
   cp /path/to/purchasing-risk-engine/secrets/global-bundle.pem certs/
   git init -b main
   git add -A
   git commit -m "Project template: db, scheduler, pipeline, example"
   git remote add origin git@github.com:dskliros/data-pipeline-template.git
   git push -u origin main
   ```

3. On GitHub: repository **Settings → General → tick "Template repository"**.

`global-bundle.pem` is AWS's public certificate bundle, not a secret; it is committed so that every
project verifies the database certificates without extra setup. `.gitignore` excludes every other `.pem`.

---

## 2. New project, step by step

### On GitHub
**dskliros/data-pipeline-template → Use this template → Create a new repository**: owner dskliros, name, Private.

### On the Mac

```zsh
cd ~/Projects
git clone git@github.com:dskliros/<project>.git
cd <project>

# Python 3.14 virtualenv (pyenv-virtualenv)
pyenv virtualenv 3.14.5 <project>_env
pyenv local <project>_env
pip install -r requirements-dev.txt

# Settings for the Mac
cp .env.example .env
vim .env
```

In `.env` on the Mac, fill in at least:
- `USE_SSH_TUNNEL=True`, `SSH_HOST` (datalab_t3a), `SSH_USER`, `SSH_KEY_PATH=/Users/YOU/.ssh/datalab_prominence_prod.pem`
- `DB_PASS_PROMINENCE`; for Triton `DB_NAME_TRITON`, `DB_USER_TRITON`, `DB_PASS_TRITON` (or empty `DB_HOST_TRITON`)
- `DB_NAME_DATALAB`, `DB_USER_DATALAB` (IAM login: no password; the keys come from `~/.aws/credentials`)

Then check, in this order:

```zsh
python -m db                    # each database: route, login, TLS, read-only, OK or the error
pytest                          # unit tests, no database needed
python -m main                  # the example: query, compute, show the result; writes nothing yet
```

To write the example to datalab:

```zsh
python -m db apply sql/ddl/datalab/example_boiler_monthly.sql    # once: creates table and view
DATALAB_WRITE=True python -m main                                  # one run with writing switched on
```

To try it without database access: `DATA_FILENAME_CSV=sample/boiler_report_inputs.csv` in `.env` and
`DATABASES = []` in `main.py`.

### Make it your project
1. `main.py`: the SETTINGS block (databases, query, parameters, datalab target) and `run()`.
2. `sql/dql/...`: your queries. `sql/ddl/datalab/...`: your tables and views.
3. Your processing, in place of `example/metrics.py` (keep the pattern: one function per output column).
4. Delete what you don't use ([section 10](#10-deleting-what-a-project-does-not-use)).
5. `.env`: switches and schedule.
6. Commit and push ([section 12](#12-git-commands)).

---

## 3. Where each setting lives

**`.env`**: what differs between machines, or what you switch without touching code.
**`main.py`**: what the job does.

| Setting | Where | Default |
|---|---|---|
| Database connections `DB_*_<NAME>`, `SSH_*` | `.env` | see `.env.example` |
| `DRY_RUN`: read, compute and check, write nothing | `.env` | False |
| `DATALAB_WRITE`: write results to datalab | `.env` | False |
| `DATA_FILENAME_CSV`: input CSV file(s) | `.env` | empty = none |
| `OUTPUT_FILENAME_CSV`: output CSV file | `.env` | empty = none |
| `USE_SCHEDULER`, `SCHEDULE_*` | `.env` | False |
| `LOG_LEVEL`, `LOG_FILE` | `.env` | INFO; console only (`.env.example`: main.log) |
| Databases to read, query file, query parameters | `main.py` | prominence; all active vessels; last 365 days |
| Datalab table, write mode, key | `main.py` (`DATALAB`) | analytics.example_boiler_monthly, upsert |
| Processing | `example/metrics.py` (yours) | |

Rules for `.env`:
- **No comments on the same line as a value**: python-decouple keeps them as part of the value.
- **Special characters** (passwords with `$`, `#`, spaces): wrap the value in single quotes, `DB_PASS_X='p@ss$w#rd'`.
  python-decouple and Docker Compose both read single-quoted values literally.
- **Empty = not set**: the default applies.
- **The environment wins over `.env`**, for one-off changes without editing the file:
  `DRY_RUN=True python -m main`, or in Docker `docker compose run --rm -e DRY_RUN=True app`.

---

## 4. main.py

`main.py` reads top to bottom:

1. **SETTINGS**: constants for what the job reads and writes. Each has commented-out alternatives
   underneath: to switch, comment out the active line and uncomment the alternative.
2. **`run()`**: the steps, each one line, with commented-out alternatives:
   - **check**: `check_before_run(databases=DATABASES, datalab=DATALAB)` fails in seconds, with a
     message saying what to fix, if a database is unreachable, a CSV file is missing, or (with
     `DATALAB_WRITE=True`) the datalab table is missing or lacks columns.
   - **read**: `read_db(...)` per database and `read_csv_files(...)`; `combine()` stacks them into one
     DataFrame with a `source` column. All sources must have the same columns.
   - **process**: `compute_monthly_metrics(raw)`.
   - **write**: `write_outputs(result, datalab=DATALAB)`: datalab if `DATALAB_WRITE=True`, CSV if
     `OUTPUT_FILENAME_CSV` is set, nothing (but a log of what would happen) if `DRY_RUN=True`.
3. **`sys.exit(start(run))`**: runs `run()` once, or on the schedule if `USE_SCHEDULER=True`.

Why explicit steps rather than one `pipeline(db=..., since=..., write=...)` function with flags: each
project's `main.py` then shows exactly what it does, and each option sits on the call it affects.

Exit codes: 0 success, 1 failed run, 2 setup problem (message only, no traceback), 130 Ctrl+C,
143 stopped by `docker stop` during a single run (the database rolls back an unfinished write).

---

## 5. Running

### Mac, in the venv (development)

```zsh
python -m main                  # once (USE_SCHEDULER=False)
DRY_RUN=True python -m main     # once, writing nothing
python -m scheduler             # the schedule in .env and the next 5 run times
pytest                          # tests
```

### Mac, in Docker

```zsh
cp docker-compose.override.yml.example docker-compose.override.yml
vim docker-compose.override.yml           # replace /Users/YOU (echo $HOME) in the two paths
docker compose build
docker compose run --rm app python -m db  # check the databases from inside the container
docker compose run --rm app               # one run
```

The override file mounts the SSH key and `~/.aws` (read-only) and points `SSH_KEY_PATH` at the mounted
key. It is gitignored: Compose merges it automatically, so it must never exist on a server.

### Server (datalab_m7i)

The servers connect directly: `USE_SSH_TUNNEL=False`, and datalab's IAM login uses the server's instance
role, so nothing is mounted. Projects live in `/srv/repos/<group>/<project>`.

First deployment:

```zsh
cd /srv/repos/<group>
git clone git@github.com:dskliros/<project>.git
cd <project>
cp .env.example .env
vim .env                                            # server values: USE_SSH_TUNNEL=False, passwords, switches
docker compose build
docker compose run --rm app python -m db            # all databases OK?
docker compose run --rm app python -m db apply sql/ddl/datalab/<table>.sql   # new tables, once
docker compose run --rm -e DRY_RUN=True -e USE_SCHEDULER=False app      # dry run of one pass
```

Then, depending on `USE_SCHEDULER` in the server's `.env`:

| `USE_SCHEDULER` | `restart:` in docker-compose.yml | Start |
|---|---|---|
| False (one run per call) | `"no"` | `docker compose run --rm app` |
| True (scheduled) | `unless-stopped` | `docker compose up -d --build` |

With `unless-stopped` and `USE_SCHEDULER=False`, Docker restarts each finished run: it runs in a loop.
With `"no"` and `USE_SCHEDULER=True`, the scheduler does not come back after a reboot.

Updates (after `git push` on the Mac):

```zsh
cd /srv/repos/<group>/<project>
git pull --ff-only
docker compose build
docker compose run --rm -e DRY_RUN=True -e USE_SCHEDULER=False app     # dry run of one pass
docker compose up -d                                                    # scheduled projects
```

Watching it:

```zsh
docker compose ps                     # state and health (healthy = scheduler heartbeat < 3 min old)
docker compose logs -f --tail 100     # console output
tail -f logs/main.log                 # log file (rotated at 10 MB)
cat logs/scheduler_status.json        # heartbeat, next run, last run and its exit code
```

---

## 6. Scheduler

Set in `.env`. `USE_SCHEDULER=False` (default): `python -m main` runs once and exits.
`USE_SCHEDULER=True`: it runs `run()` on the schedule, which is exactly one of:

| Kind | Settings | Example |
|---|---|---|
| Every N hours | `SCHEDULE_FREQUENCY_HOURS`, optional `SCHEDULE_START_AT` | `6` and `00:15` → 00:15, 06:15, 12:15, 18:15 |
| Times on days | `SCHEDULE_TIMES`, optional `SCHEDULE_DAYS` | `06:30,18:30` and `mon-fri` |
| Cron | `SCHEDULE_CRON` | `0 7 1 * *` (07:00 on the 1st); `0 */2 * * mon-fri` |

Check a schedule before deploying: `python -m scheduler` prints it and the next 5 run times.

Behaviour:
- **One run at a time**: a run due while the previous one still runs is skipped and logged.
- **Late runs**: a run may start up to `SCHEDULE_MISFIRE_GRACE_MINUTES` (10) late, e.g. after the Mac
  slept; later than that it is skipped. Several missed runs become one.
- **Failures**: an exception in a run is logged with its traceback; the next run still happens.
- **Fresh connections**: `run()` ends with `close_all()`, so each run opens new connections and tunnels.
- **Days by name only** (`mon-fri`, `sun`): APScheduler 3 counts day 0 as Monday, standard cron as
  Sunday, so numbers are refused.
- **Daylight saving time**: `SCHEDULE_FREQUENCY_HOURS` counts real hours, so after a clock change the run
  times on the clock shift by an hour; use `SCHEDULE_TIMES` when the clock time matters. Avoid 03:00–03:59
  Athens time: it is skipped in March and repeated in October (the scheduler warns at start).
- **docker stop**: the schedule stops and a running job finishes (up to `stop_grace_period`, 2 min).
- **Settings** are read at start: after changing `.env`, restart (`docker compose up -d` recreates the
  container).

The scheduler is independent of the rest: in another project, copy `scheduler/`, the SCHEDULER block of
`.env.example`, the scheduler group of `requirements.txt`, and end your script with `sys.exit(start(job))`.

---

## 7. Databases: db/

A database is named by the suffix of its `.env` settings: `DB_HOST_PROMINENCE` → `"prominence"`.
Any name works; a new database only needs its block in `.env`.

```python
from pathlib import Path
from db import read_df, write_df, transaction, execute_script, connect, close_all

df = read_df("prominence", "SELECT id, name FROM public.vessels WHERE active")
df = read_df("triton", Path("sql/dql/core/boiler_report_inputs.sql"),
             params={"vessels": ["EREIKOUSA"], "since": since})       # list → array, None → NULL
write_df("datalab", df, "my_table", "analytics", mode="upsert", key=["vessel", "month"])
with transaction("datalab") as conn:                                  # several statements, one commit
    conn.execute(text("DELETE FROM analytics.my_table WHERE month < :m"), {"m": cutoff})
```

| Function | |
|---|---|
| `read_df(db, sql, params)` | query → DataFrame; `sql` is a `Path` (file) or the SQL text |
| `write_df(db, df, table, schema, mode=, key=)` | DataFrame → existing table; `append`, `upsert`, `replace` (DELETE + INSERT, never DROP) |
| `execute_script(db, path)` | run a DDL file in one transaction, as it is (no bind parameters) |
| `transaction(db)` / `connect(db)` | connection with commit/rollback / without commit |
| `check_connection(db)`, `check_table(...)` | used by `python -m db` and `check_before_run()` |
| `close_all()` | close every engine and tunnel |

Docstrings in `db/io.py` describe the details: what `write_df` assumes and checks (table exists,
columns match, upsert key is unique in the table and in the DataFrame), and how values are converted
(NaN/NaT → NULL, numpy → Python, dict/list → JSON).

Commands:

```zsh
python -m db                                               # check every configured database
python -m db apply sql/ddl/datalab/example_boiler_monthly.sql   # run on the database named by the folder
```

What every connection gets:
- **Read-only** on every database but datalab (`default_transaction_read_only=on`), and `write_df`,
  `transaction`, `execute_script` refuse other databases. The core users have no write rights anyway.
- **TLS** `verify-full` against `certs/global-bundle.pem`, also through the tunnel: the connection goes
  to the tunnel's local port (`hostaddr=127.0.0.1`) while the certificate is checked against the real
  host name. `DB_SSLMODE_<NAME>=require` encrypts without checking.
- **Timeouts**: 10 s to connect (`DB_CONNECT_TIMEOUT_<NAME>`); optional `DB_STATEMENT_TIMEOUT_<NAME>`.
- **Session time zone UTC** (`DB_TIMEZONE_<NAME>`): timestamps without time zone are read as UTC.
- **Passwords** with any characters (`@ / : %`): the connection URL is built with `URL.create`.
- **IAM login** (`DB_AUTH_DATALAB=iam`): a fresh token per new connection. Servers: the instance role.
  Mac: `~/.aws/credentials` (`DB_AWS_PROFILE_DATALAB` for a named profile).
- **SSH tunnel** (`USE_SSH_TUNNEL=True`): opened on first use, restarted if it dropped; the SSH host is
  probed first, so an unreachable host fails within the connect timeout.

**Bind parameters**: SQLAlchemy reads a colon directly followed by a word as a bind parameter anywhere
in a query, comments included. Write such a colon only where a value goes; `::numeric` casts are safe.
DDL files run through `execute_script` are not parsed for bind parameters.

---

## 8. Inputs and outputs

- `read_db(db, sql, params)`: a query; skipped with a warning (→ `None`) if `DB_HOST_<NAME>` is empty.
- `read_csv_files(parse_dates=[...])`: the files in `DATA_FILENAME_CSV` (comma-separated, relative to
  `data/`). `NULL`, `NA` and empty cells are read as missing.
- `combine(frames)`: one DataFrame; every row has its `source`: `prominence`, `triton`, `csv:<file>`.
- `write_outputs(result, datalab=DATALAB)`: datalab if `DATALAB_WRITE=True`; CSV if `OUTPUT_FILENAME_CSV`
  is set (`{date}`, `{datetime}` replaced, UTC); nothing if `DRY_RUN=True`.
- Extra outputs: `to_csv(df, "raw_{date}.csv")`, `to_datalab(df, OTHER_TARGET)`; both obey `DRY_RUN`
  (and `to_datalab` obeys `DATALAB_WRITE`).

In Docker only `data/` and `logs/` of the project are visible (mounted at `/app/data`, `/app/logs`):
put CSV input in `data/`.

---

## 9. The example: monthly boiler metrics

`sql/dql/core/boiler_report_inputs.sql` returns one row per captain report (noon, port noon, arrival,
departure) with boiler inputs. `example/metrics.py` turns it into one row per source, vessel and month,
one column per function (`METRICS`), with P = ME shaft power, B = boiler fuel (LSMGO), dp = exhaust gas
differential pressure, over at-sea noon reports:

| Column | Definition |
|---|---|
| `n_sea_reports` | noon reports with P and B |
| `mean_me_power_kw` | mean P |
| `corr_power_boiler_fuel` | Pearson r of P and B; NULL below 8 reports |
| `boiler_fuel_slope` | least-squares slope of B on P, t/day per MW; NULL below 8 reports |
| `eg_dp_per_mw` | median dp / P (P in MW, P > 1 MW) |
| `share_out_of_range` | share of all reports with a value outside `PLAUSIBLE_RANGES` |

The table and view: `sql/ddl/datalab/example_boiler_monthly.sql` (`analytics.example_boiler_monthly`,
`analytics.v_example_boiler_monthly`). Module docstring of `example/metrics.py`: more function examples
and how to add a column.

---

## 10. Deleting what a project does not use

- **The example** (always, once you have your own processing): `example/`, `sql/dql/core/boiler_report_inputs.sql`,
  `sql/ddl/datalab/example_boiler_monthly.sql`, `data/sample/`, `tests/example/`; in `main.py` the example
  import and settings. If you created them in datalab:
  `DROP VIEW analytics.v_example_boiler_monthly; DROP TABLE analytics.example_boiler_monthly;`
- **No databases** (CSV only): `db/`, `sql/`, `tests/db/`, `tests/integration/`, the db group of
  `requirements.txt`; in `main.py` `from db import close_all` and its call, and `DATABASES = []`.
- **No scheduler**: keeping it costs nothing (`USE_SCHEDULER=False`). To remove it: `scheduler/`,
  `tests/scheduler/`, its requirements group, the healthcheck in `docker-compose.yml`; in `main.py`
  replace `sys.exit(start(run))` with `run()`.

---

## 11. Tests

```zsh
pytest                    # unit tests: settings, SQL, write checks, scheduler, example, main.py (no database)
pytest -m postgres        # integration tests against a local PostgreSQL (skipped unless TEST_PG_* is set)
```

Integration tests need an empty database you own, e.g. with Homebrew:

```zsh
brew install postgresql@16 && brew services start postgresql@16
createdb template_test
TEST_PG_HOST=localhost TEST_PG_DBNAME=template_test TEST_PG_USER=$USER TEST_PG_PASSWORD=x pytest -m postgres
```

Tests never read your `.env`: `tests/conftest.py` clears every setting and points the modules at a
non-existent `.env`, so each test sets exactly what it needs.

---

## 12. Git commands

Mac (where all changes are made):

```zsh
git clone git@github.com:dskliros/<project>.git   # first time
git status                                        # what changed
git diff                                          # the changes themselves
git add main.py sql/ example/                     # stage files (or: git add -A for everything)
git commit -m "Describe the change"
git push                                          # to GitHub
git pull                                          # get commits made elsewhere
git log --oneline -15                             # recent history
git restore <file>                                # discard uncommitted changes to a file
```

Server (never commit there):

```zsh
git clone git@github.com:dskliros/<project>.git   # first time, in /srv/repos/<group>
git pull --ff-only                                # update; fails instead of merging if the copies differ
```

**Never `git commit --amend` (or rebase) a commit that is already pushed**: the server's copy then no
longer matches GitHub and `git pull --ff-only` fails. Make a new commit instead.

`.gitignore` keeps `.env`, `secrets/`, keys (`*.pem` except the certificate bundle),
`docker-compose.override.yml`, `data/` (except `data/sample/`), `logs/`, Vim swap files, `.DS_Store`
and `.aider*` out of git. `.dockerignore` keeps settings, keys, data, logs and tests out of the image.

---

## 13. Updating a project from the template

Projects are copies: a fix to `db/`, `scheduler/` or `pipeline/` in the template does not reach them by
itself. To bring a module up to date in a project:

```zsh
git remote add template git@github.com:prominencemaritime/data-pipeline-template.git    # once per project
git fetch template
git diff HEAD template/main -- db/                              # what would change
git checkout template/main -- db/                               # take the template's db/
pytest && git commit -m "Update db/ from template"         # checkout already staged the files
```

The same works for `scheduler/`, `pipeline/`, `Dockerfile`. Compare `__version__` in each module's
`__init__.py` to see which projects lag behind.

---

## 14. QuickSight access to new tables

QuickSight's read access to `analytics` covers new tables and views only if default privileges were set
for the user that creates them (the datalab user). Check once, connected to datalab:

```sql
SELECT pg_get_userbyid(defaclrole) AS creator, defaclacl
FROM pg_default_acl
WHERE defaclnamespace = 'analytics'::regnamespace;
```

If the datalab user is not listed as `creator`, an admin grants each new view to QuickSight, or sets the
default once: `ALTER DEFAULT PRIVILEGES FOR ROLE <datalab user> IN SCHEMA analytics GRANT SELECT ON TABLES TO <quicksight user>;`

---

## 15. Troubleshooting

| Message | Cause and fix |
|---|---|
| `Certificate bundle ... not found` | `certs/global-bundle.pem` missing: copy it in (section 1) |
| `server certificate for "x" does not match host name` | `DB_HOST_<NAME>` must be the RDS endpoint name, not an IP |
| `SSH key path is a directory` | Docker mounted a path that does not exist on the host: fix `docker-compose.override.yml` |
| `Cannot reach SSH host ...` | `SSH_HOST`/`SSH_PORT` wrong, or no network route from here |
| `timeout expired` (direct connection) | network or security group blocks the database from this machine |
| `No AWS credentials for the IAM login` | Mac: `~/.aws/credentials`; server: the instance role |
| `PAM authentication failed` (datalab) | IAM: wrong `DB_REGION_DATALAB`, wrong user, or the role lacks `rds-db:connect` |
| `DATALAB_WRITE=True, but table ... does not exist` | run the DDL: `python -m db apply sql/ddl/datalab/<file>.sql` |
| `... has no column(s) ...` | the DataFrame and the DDL differ: add the column (`ALTER TABLE`) or drop it from the DataFrame |
| `cannot execute ... in a read-only transaction` | a write to prominence/triton: only datalab accepts writes |
| `A value is required for bind parameter 'x'` | a colon followed by `x` in a query (often in a comment): rephrase it |
| Container restarts every few seconds | `restart: unless-stopped` with `USE_SCHEDULER=False` (section 5) |
| Password works in the venv but not in Docker | special characters: wrap the value in single quotes in `.env` |
