import logging

import pandas as pd
import pytest

import db
from pipeline import (
    ConfigError,
    DatalabTarget,
    NoInputError,
    check_before_run,
    combine,
    read_csv_files,
    read_db,
    write_outputs,
)

TARGET = DatalabTarget(schema="analytics", table="t", mode="upsert", key=("source", "k"),
                       columns=("source", "k", "v"))


# --- sources ---------------------------------------------------------------

def test_read_csv_files_from_env(env, data_dir):
    env(DATA_FILENAME_CSV="sample/boiler_report_inputs.csv")
    [df] = read_csv_files(parse_dates=["utc_time"])
    assert len(df) == 456
    assert df["source"].unique().tolist() == ["csv:sample/boiler_report_inputs.csv"]
    assert pd.api.types.is_datetime64_any_dtype(df["utc_time"])
    assert df["me_tc_outlet_temp_c"].isna().sum() > 0              # 'NULL' read as missing
    assert pd.api.types.is_float_dtype(df["me_tc_outlet_temp_c"])


def test_read_csv_files_without_setting_reads_nothing(data_dir):
    assert read_csv_files() == []


def test_missing_csv_file(env, data_dir):
    with pytest.raises(ConfigError, match="CSV file not found"):
        read_csv_files(["nope.csv"])


def test_unconfigured_database_is_skipped(caplog):
    with caplog.at_level(logging.WARNING):
        assert read_db("triton", "SELECT 1") is None
    assert "DB_HOST_TRITON" in caplog.text
    with pytest.raises(ConfigError, match="DB_HOST_TRITON"):
        read_db("triton", "SELECT 1", required=True)


def test_read_db_adds_the_source_column(prominence_env, monkeypatch):
    monkeypatch.setattr(db, "read_df", lambda name, sql, params: pd.DataFrame({"x": [1, 2]}))
    df = read_db("prominence", "SELECT x", {"p": 1})
    assert df.columns.tolist() == ["source", "x"] and set(df["source"]) == {"prominence"}


def test_combine():
    a = pd.DataFrame({"source": ["prominence"], "x": [1], "y": [2]})
    b = pd.DataFrame({"source": ["csv:f.csv"], "y": [4], "x": [3]})
    combined = combine([a, None, b])
    assert combined.to_dict("records") == [{"source": "prominence", "x": 1, "y": 2},
                                           {"source": "csv:f.csv", "x": 3, "y": 4}]
    assert combine([a.iloc[0:0]]).empty
    with pytest.raises(NoInputError, match="every source was skipped"):
        combine([None, None])
    with pytest.raises(ValueError, match="only in csv:f.csv: \\['z'\\]"):
        combine([a, b.assign(z=0)])


# --- sinks -----------------------------------------------------------------

RESULT = pd.DataFrame({"source": ["csv:f.csv"], "k": [1], "v": [0.5]})


def test_dry_run_writes_nothing(env, data_dir, monkeypatch, caplog):
    env(DRY_RUN="True", DATALAB_WRITE="True", OUTPUT_FILENAME_CSV="out.csv")
    monkeypatch.setattr(db, "write_df", lambda *a, **k: pytest.fail("must not write"))
    with caplog.at_level(logging.INFO):
        write_outputs(RESULT, datalab=TARGET)
    assert not (data_dir / "out.csv").exists()
    assert "DRY_RUN=True: nothing is written" in caplog.text
    assert "would upsert 1 rows into datalab analytics.t" in caplog.text


def test_csv_output_with_placeholder(env, data_dir):
    env(OUTPUT_FILENAME_CSV="output/result_{date}.csv")
    write_outputs(RESULT)
    [written] = list((data_dir / "output").glob("result_*.csv"))
    assert pd.read_csv(written).to_dict("records") == RESULT.to_dict("records")


def test_csv_can_be_switched_off_per_call(env, data_dir):
    env(OUTPUT_FILENAME_CSV="out.csv")
    write_outputs(RESULT, csv_file=None)
    assert not (data_dir / "out.csv").exists()


def test_datalab_write(env, data_dir, monkeypatch):
    env(DATALAB_WRITE="True")
    calls = []
    monkeypatch.setattr(db, "write_df", lambda *args, **kwargs: calls.append((args, kwargs)) or 1)
    write_outputs(RESULT, datalab=TARGET)
    (name, df, table, schema), kwargs = calls[0]
    assert (name, table, schema) == ("datalab", "t", "analytics")
    assert kwargs["mode"] == "upsert" and tuple(kwargs["key"]) == ("source", "k")


def test_datalab_write_needs_a_target(env):
    env(DATALAB_WRITE="True")
    with pytest.raises(ConfigError, match="no datalab target"):
        write_outputs(RESULT)


def test_target_validation():
    with pytest.raises(ConfigError, match="needs key"):
        DatalabTarget(schema="analytics", table="t", mode="upsert")
    with pytest.raises(ConfigError, match="append, upsert or replace"):
        DatalabTarget(schema="analytics", table="t", mode="merge")


# --- checks ----------------------------------------------------------------

def test_check_missing_csv(env, data_dir):
    env(DATA_FILENAME_CSV="nope.csv")
    with pytest.raises(ConfigError, match="file not found"):
        check_before_run()


def test_check_unconfigured_database_is_a_warning_only(caplog):
    with caplog.at_level(logging.WARNING):
        check_before_run(databases=["triton"])
    assert "will be skipped" in caplog.text


def test_check_datalab_write_without_datalab(env):
    env(DATALAB_WRITE="True")
    with pytest.raises(ConfigError, match="datalab is not configured"):
        check_before_run(datalab=TARGET)


def test_check_reports_table_problems_with_the_ddl_command(datalab_env, env, monkeypatch, tmp_path):
    env(DATALAB_WRITE="True")
    monkeypatch.setattr(db, "check_connection", lambda name: db.ConnectionStatus(name, True, ok=True))
    monkeypatch.setattr(db, "check_table", lambda *a, **k: ["table analytics.t does not exist in datalab"])
    target = DatalabTarget(schema="analytics", table="t", ddl=tmp_path / "t.sql")
    with pytest.raises(ConfigError) as info:
        check_before_run(datalab=target)
    assert "does not exist" in str(info.value) and "python -m db apply" in str(info.value)


def test_check_unreachable_database(prominence_env, monkeypatch):
    monkeypatch.setattr(db, "check_connection",
                        lambda name: db.ConnectionStatus(name, True, ok=False, error="timeout expired"))
    with pytest.raises(ConfigError, match="cannot connect to prominence: timeout expired"):
        check_before_run(databases=["prominence"])
