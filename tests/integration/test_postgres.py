"""
Integration tests against a real PostgreSQL database you own (never a production database).

Run with:
    TEST_PG_HOST=localhost TEST_PG_DBNAME=template_test TEST_PG_USER=$USER TEST_PG_PASSWORD=x pytest -m postgres
Optional: TEST_PG_PORT (5432), TEST_PG_SSLMODE (disable), TEST_PG_SSLROOTCERT.

The tests configure that one database twice: as "datalab" (writable) and as "prominence" (read-only
sessions). They create the schema analytics if needed, and drop the tables they create.
"""
import datetime as dt
import os

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

import db
import main
from example.metrics import OUTPUT_COLUMNS

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not os.environ.get("TEST_PG_HOST"), reason="TEST_PG_HOST not set: no test database"),
]


@pytest.fixture
def pg(env, tmp_path):
    settings = dict(
        HOST=os.environ.get("TEST_PG_HOST"),
        PORT=os.environ.get("TEST_PG_PORT", "5432"),
        NAME=os.environ.get("TEST_PG_DBNAME"),
        USER=os.environ.get("TEST_PG_USER"),
        PASS=os.environ.get("TEST_PG_PASSWORD", ""),
        SSLMODE=os.environ.get("TEST_PG_SSLMODE", "disable"),
    )
    values = {f"DB_{key}_{name}": value for name in ("DATALAB", "PROMINENCE") for key, value in settings.items()}
    if os.environ.get("TEST_PG_SSLROOTCERT"):
        values.update(DB_SSLROOTCERT_DATALAB=os.environ["TEST_PG_SSLROOTCERT"],
                      DB_SSLROOTCERT_PROMINENCE=os.environ["TEST_PG_SSLROOTCERT"])
    env(**values)
    ddl = tmp_path / "datalab" / "setup.sql"
    ddl.parent.mkdir()
    ddl.write_text(
        "CREATE SCHEMA IF NOT EXISTS analytics;\n"
        "/* colon words :like_this and 100% signs pass through untouched */\n"
        "DROP TABLE IF EXISTS analytics.template_test;\n"
        "DROP VIEW IF EXISTS analytics.v_example_boiler_monthly;\n"
        "DROP TABLE IF EXISTS analytics.example_boiler_monthly;\n"
        "CREATE TABLE analytics.template_test (k text, m date, v double precision, n integer, j jsonb,\n"
        "    t timestamptz, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (k, m));\n"
        "CREATE OR REPLACE FUNCTION analytics.template_test_fn() RETURNS text LANGUAGE sql\n"
        "    AS $$ SELECT format('%s:%s', 'a', 'b') $$;\n"
        "COMMENT ON TABLE analytics.template_test IS 'ratio a:b, 50% done';\n"
    )
    db.execute_script("datalab", ddl)
    yield
    with db.transaction("datalab") as conn:
        conn.execute(text("DROP TABLE IF EXISTS analytics.template_test"))
        conn.execute(text("DROP FUNCTION IF EXISTS analytics.template_test_fn()"))
        conn.execute(text("DROP VIEW IF EXISTS analytics.v_example_boiler_monthly"))
        conn.execute(text("DROP TABLE IF EXISTS analytics.example_boiler_monthly"))


FRAME = pd.DataFrame({
    "k": ["a", "b", "c"],
    "m": [dt.date(2026, 1, 1)] * 3,
    "v": [1.5, np.nan, 3.0],
    "n": pd.array([1, None, 3], dtype="Int64"),
    "j": [{"x": float("nan"), "y": np.int64(2)}, None, [1, 2]],
    "t": pd.to_datetime(["2026-01-01 12:00", None, "2026-01-02 00:00"]),
})


def table(order_by="k"):
    return db.read_df("datalab", f"SELECT k, v, n, j, t FROM analytics.template_test ORDER BY {order_by}")


def test_execute_script_passes_the_file_as_it_is(pg):
    df = db.read_df("datalab", "SELECT analytics.template_test_fn() AS f, "
                               "obj_description('analytics.template_test'::regclass) AS c")
    assert df.to_dict("records") == [{"f": "a:b", "c": "ratio a:b, 50% done"}]


def test_write_modes(pg):
    assert db.write_df("datalab", FRAME, "template_test", "analytics") == 3
    result = table()
    assert result.loc[0, "j"] == {"x": None, "y": 2}
    assert pd.isna(result.loc[1, "v"]) and pd.isna(result.loc[1, "n"])
    assert result.loc[0, "t"] == pd.Timestamp("2026-01-01 12:00", tz="UTC")      # naive stored as UTC

    changed = FRAME.iloc[:1].assign(v=9.9, n=7)
    db.write_df("datalab", changed, "template_test", "analytics", mode="upsert", key=["k", "m"],
                update_columns=["v"])
    assert table().loc[0, ["v", "n"]].tolist() == [9.9, 1]                     # n kept: not in update_columns

    db.write_df("datalab", FRAME.iloc[1:], "template_test", "analytics", mode="replace")
    assert table()["k"].tolist() == ["b", "c"]


def test_write_checks(pg):
    with pytest.raises(db.TableMismatchError, match="no column"):
        db.write_df("datalab", FRAME.assign(extra=1), "template_test", "analytics")
    with pytest.raises(db.DuplicateKeyError):
        db.write_df("datalab", pd.concat([FRAME, FRAME]), "template_test", "analytics", mode="upsert", key=["k", "m"])
    with pytest.raises(db.TableMismatchError, match="no primary key or unique constraint on \\(k\\)"):
        db.write_df("datalab", FRAME, "template_test", "analytics", mode="upsert", key=["k"])
    with pytest.raises(db.TableNotFoundError, match="python -m db apply"):
        db.write_df("datalab", FRAME, "missing_table", "analytics")
    assert db.check_table("datalab", "template_test", "analytics", columns=["k", "zz"], key=["k", "m"]) == [
        "table analytics.template_test has no column(s) zz"]


def test_list_and_null_parameters(pg):
    db.write_df("datalab", FRAME, "template_test", "analytics")
    query = ("SELECT k FROM analytics.template_test "
             "WHERE CAST(:ks AS text[]) IS NULL OR k = ANY(CAST(:ks AS text[])) ORDER BY k")
    assert db.read_df("datalab", query, {"ks": ["a", "c"]})["k"].tolist() == ["a", "c"]
    assert db.read_df("datalab", query, {"ks": None})["k"].tolist() == ["a", "b", "c"]
    assert db.read_df("datalab", query, {"ks": []})["k"].tolist() == []


def test_core_sessions_are_read_only(pg):
    with pytest.raises(Exception, match="read-only transaction"), db.connect("prominence") as conn:
        conn.execute(text("INSERT INTO analytics.template_test (k, m) VALUES ('z', '2026-01-01')"))
    status = db.check_connection("prominence")
    assert status.ok and status.read_only
    assert db.check_connection("datalab").read_only is False


def test_main_writes_the_example_to_datalab(pg, env, data_dir, monkeypatch):
    monkeypatch.setattr(main, "DATABASES", [])
    env(DATA_FILENAME_CSV="sample/boiler_report_inputs.csv", DATALAB_WRITE="True")
    with pytest.raises(Exception, match="python -m db apply sql/ddl/datalab/example_boiler_monthly.sql"):
        main.run()                                                       # table not created yet
    db.execute_script("datalab", main.DATALAB.ddl)
    main.run()
    main.run()                                                           # upsert: same rows again
    rows = db.read_df("datalab", "SELECT * FROM analytics.example_boiler_monthly")
    assert len(rows) == 14 and tuple(rows.columns) == OUTPUT_COLUMNS
    view = db.read_df("datalab", "SELECT month_label, corr_power_boiler_fuel FROM analytics.v_example_boiler_monthly "
                                 "WHERE month_label = '2026-02'")
    assert len(view) == 1
