"""main.py end to end, with the sample CSV as the only source (no database needed)."""
import pandas as pd
import pytest

import main
from example.metrics import OUTPUT_COLUMNS
from pipeline import NoInputError
from scheduler import start


@pytest.fixture
def csv_only(env, data_dir, monkeypatch):
    monkeypatch.setattr(main, "DATABASES", [])
    env(DATA_FILENAME_CSV="sample/boiler_report_inputs.csv")
    return data_dir


def test_run_writes_the_csv_output(csv_only, env):
    env(OUTPUT_FILENAME_CSV="output/monthly.csv")
    main.run()
    result = pd.read_csv(csv_only / "output" / "monthly.csv")
    assert tuple(result.columns) == OUTPUT_COLUMNS
    assert len(result) == 14
    assert set(result["source"]) == {"csv:sample/boiler_report_inputs.csv"}


def test_dry_run_writes_nothing(csv_only, env):
    env(OUTPUT_FILENAME_CSV="output/monthly.csv", DRY_RUN="True")
    main.run()
    assert not (csv_only / "output").exists()


def test_no_source_at_all(env, monkeypatch):
    monkeypatch.setattr(main, "DATABASES", ["triton"])          # not configured, and no CSV
    with pytest.raises(NoInputError):
        main.run()
    assert start(main.run) == 2


def test_lookback_is_recomputed_at_each_run(csv_only, monkeypatch):
    seen = []
    monkeypatch.setattr(main, "read_db", lambda db, sql, params: seen.append(params["since"]))
    monkeypatch.setattr(main, "DATABASES", ["prominence"])
    main.run()
    main.run()
    assert len(seen) == 2 and seen[1] > seen[0]
