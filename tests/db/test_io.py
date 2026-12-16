import datetime as dt
import decimal
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine

from db import io as db_io
from db.errors import ReadOnlyDatabaseError


def test_load_sql_checks_extension_and_existence(tmp_path):
    with pytest.raises(ValueError, match="Only .sql files"):
        db_io.load_sql(tmp_path / "query.txt")
    with pytest.raises(FileNotFoundError):
        db_io.load_sql(tmp_path / "missing.sql")
    (tmp_path / "q.sql").write_text("SELECT 1")
    assert db_io.load_sql(tmp_path / "q.sql") == "SELECT 1"


def test_read_df_reads_files_and_binds_parameters(prominence_env, monkeypatch, tmp_path):
    sqlite = create_engine("sqlite://")
    monkeypatch.setattr(db_io, "get_engine", lambda name: sqlite)
    (tmp_path / "q.sql").write_text("/* a file */ SELECT :a + 1 AS x, :b AS y")
    df = db_io.read_df("prominence", tmp_path / "q.sql", params={"a": 41, "b": "text"})
    assert df.to_dict("records") == [{"x": 42, "y": "text"}]
    df = db_io.read_df("prominence", "SELECT 2 AS x")         # a str is SQL text, not a path
    assert df["x"].tolist() == [2]


def test_writes_to_core_databases_are_refused(prominence_env):
    df = pd.DataFrame({"a": [1]})
    with pytest.raises(ReadOnlyDatabaseError, match="read-only; only datalab"):
        db_io.write_df("prominence", df, "t", "public")
    with pytest.raises(ReadOnlyDatabaseError):
        db_io.execute_script("prominence", Path("x.sql"))
    with pytest.raises(ReadOnlyDatabaseError), db_io.transaction("prominence"):
        pass


def test_write_df_argument_checks(datalab_env):
    df = pd.DataFrame({"a": [1]})
    with pytest.raises(ValueError, match="mode must be one of"):
        db_io.write_df("datalab", df, "t", mode="merge")
    with pytest.raises(ValueError, match="needs key="):
        db_io.write_df("datalab", df, "t", mode="upsert")


def test_write_df_with_no_rows_does_not_connect(datalab_env, monkeypatch):
    monkeypatch.setattr(db_io, "get_engine", lambda name: pytest.fail("must not connect"))
    assert db_io.write_df("datalab", pd.DataFrame({"a": []}), "t", "analytics") == 0


@pytest.mark.parametrize("value, expected", [
    (np.int64(3), 3),
    (np.float64(2.5), 2.5),
    (np.bool_(True), True),
    (float("nan"), None),
    (np.float64("nan"), None),
    (pd.NA, None),
    (pd.NaT, None),
    (None, None),
    (pd.Timestamp("2026-01-02 03:04:05"), dt.datetime(2026, 1, 2, 3, 4, 5)),
    (np.datetime64("2026-01-02T03:04:05"), dt.datetime(2026, 1, 2, 3, 4, 5)),
    (np.datetime64("NaT", "ns"), None),
    (dt.date(2026, 1, 1), dt.date(2026, 1, 1)),
    ("text", "text"),
    (decimal.Decimal("1.5"), decimal.Decimal("1.5")),
])
def test_to_native(value, expected):
    result = db_io.to_native(value)
    assert result == expected and type(result) is type(expected)


def test_to_native_keeps_time_zones():
    value = db_io.to_native(pd.Timestamp("2026-01-02 03:04", tz="UTC"))
    assert value.tzinfo is not None and value.hour == 3


def test_json_safe():
    value = {"a": float("nan"), "b": [np.int64(1), math.inf], "c": decimal.Decimal("0.5"),
             "d": dt.date(2026, 1, 1), 5: pd.NaT}
    assert db_io.json_safe(value) == {"a": None, "b": [1, None], "c": 0.5, "d": "2026-01-01", "5": None}


def test_check_connection_never_raises(env):
    assert db_io.check_connection("triton").configured is False
    env(DB_HOST_LOCAL="127.0.0.1", DB_PORT_LOCAL="1", DB_NAME_LOCAL="x", DB_USER_LOCAL="x", DB_PASS_LOCAL="x",
        DB_SSLMODE_LOCAL="disable", DB_CONNECT_TIMEOUT_LOCAL="2")
    status = db_io.check_connection("local")
    assert status.configured and not status.ok
    assert status.via == "direct" and status.error
