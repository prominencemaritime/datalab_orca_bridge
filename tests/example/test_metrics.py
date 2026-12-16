import re
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from db import load_sql
from example import metrics

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "data" / "sample" / "boiler_report_inputs.csv"


def reports(power, boiler, report_type="noon", **columns):
    n = len(power)
    frame = {
        "source": "test", "vessel": "V", "report_type": report_type,
        "utc_time": pd.date_range("2026-03-01", periods=n, freq="D"),
        "me_power_kw": power, "boiler_lsmgo_mt_day": boiler,
    }
    for column in metrics.INPUT_NUMERIC_COLUMNS:
        frame.setdefault(column, [np.nan] * n)
    frame.update(columns)
    return pd.DataFrame(frame)


def test_correlation_and_slope_on_an_exact_line():
    power = [1000.0 * i for i in range(1, 9)]                   # 1..8 MW
    boiler = [3.0 - 0.25 * i for i in range(1, 9)]              # B = 3 - 0.25 * P[MW]
    g = reports(power, boiler)
    assert metrics.n_sea_reports(g) == 8
    assert metrics.mean_me_power_kw(g) == pytest.approx(4500.0)
    assert metrics.corr_power_boiler_fuel(g) == pytest.approx(-1.0)
    assert metrics.boiler_fuel_slope(g) == pytest.approx(-0.25)


def test_too_few_reports_give_null():
    g = reports([1000.0, 2000.0, 3000.0], [1.0, 0.8, 0.5])
    assert metrics.corr_power_boiler_fuel(g) is None
    assert metrics.boiler_fuel_slope(g) is None


def test_constant_values_give_null():
    g = reports([3000.0] * 8, [1.0 + i for i in range(8)])
    assert metrics.corr_power_boiler_fuel(g) is None
    assert metrics.boiler_fuel_slope(g) is None


def test_only_noon_reports_count():
    g = reports([4000.0] * 4, [1.0] * 4, report_type=["noon", "port_noon", "arrival", "noon"])
    assert metrics.n_sea_reports(g) == 2


def test_eg_dp_per_mw_median_above_1_mw():
    g = reports([500.0, 2000.0, 4000.0, 5000.0], [1.0] * 4, boiler_eg_diff_pressure=[90.0, 20.0, 40.0, 100.0])
    assert metrics.eg_dp_per_mw(g) == pytest.approx(10.0)       # median of 10, 10, 20; 500 kW left out


def test_share_out_of_range():
    g = reports([1.0] * 4, [1.0] * 4,
                me_tc_outlet_temp_c=[220.0, 22.0, np.nan, 230.0],
                engine_room_temp_c=[30.0, 30.0, 3.0, np.nan])
    assert metrics.share_out_of_range(g) == pytest.approx(0.5)


def test_all_null_columns_from_a_query_do_not_break_the_metrics():
    raw = reports([4000.0] * 8, [1.0 - 0.1 * i for i in range(8)])
    raw["engine_room_temp_c"] = pd.Series([None] * 8, dtype=object)    # how pandas returns an all-NULL column
    result = metrics.compute_monthly_metrics(raw)
    assert result.loc[0, "share_out_of_range"] == 0.0


def test_monthly_result_shape_and_keys():
    raw = pd.concat([reports([3000.0] * 2, [1.0] * 2), reports([3000.0] * 2, [1.0] * 2, source="other")])
    when = datetime(2026, 11, 30, tzinfo=timezone.utc)
    result = metrics.compute_monthly_metrics(raw, computed_at=when)
    assert result.columns.tolist() == list(metrics.OUTPUT_COLUMNS)
    assert result[["source", "vessel", "month"]].to_dict("records") == [
        {"source": "other", "vessel": "V", "month": date(2026, 3, 1)},
        {"source": "test", "vessel": "V", "month": date(2026, 3, 1)},
    ]
    assert (result["computed_at"] == when).all()


def test_sample_csv():
    raw = pd.read_csv(SAMPLE, parse_dates=["utc_time"]).assign(source="csv")
    result = metrics.compute_monthly_metrics(raw).set_index("month")
    assert len(result) == 14 and result.index.min() == date(2025, 10, 1) and result.index.max() == date(2026, 11, 1)

    # The typing slips in the sample are caught in the right months
    assert result.loc[date(2025, 10, 1), "share_out_of_range"] == pytest.approx(1 / 6)    # all-zero arrival
    assert result.loc[date(2025, 11, 1), "share_out_of_range"] > 0                         # engine room 3 degC
    assert result.loc[date(2026, 4, 1), "share_out_of_range"] > 0                          # TC outlet 22 degC
    assert result.loc[date(2026, 10, 1), "share_out_of_range"] > 0                         # steam 0.45 bar

    # Pearson r equals numpy's, computed independently
    feb = raw[(raw["utc_time"].dt.strftime("%Y-%m") == "2026-02") & (raw["report_type"] == "noon")]
    feb = feb[["me_power_kw", "boiler_lsmgo_mt_day"]].dropna()
    expected = np.corrcoef(feb["me_power_kw"], feb["boiler_lsmgo_mt_day"])[0, 1]
    assert result.loc[date(2026, 2, 1), "corr_power_boiler_fuel"] == pytest.approx(expected)

    # dp/P steps up around the 19 Oct 2026 port call
    assert result.loc[date(2026, 9, 1), "eg_dp_per_mw"] < 5 < 20 < result.loc[date(2026, 10, 1), "eg_dp_per_mw"]


def test_query_has_exactly_the_intended_bind_parameters():
    sql = load_sql(ROOT / "sql" / "dql" / "core" / "boiler_report_inputs.sql")
    assert set(text(sql)._bindparams) == {"vessels", "since"}


def test_ddl_columns_match_the_output_columns():
    ddl = load_sql(ROOT / "sql" / "ddl" / "datalab" / "example_boiler_monthly.sql")
    body = re.search(r"CREATE TABLE IF NOT EXISTS analytics\.example_boiler_monthly \((.*?)\n\);", ddl, re.S).group(1)
    columns = [line.split()[0] for line in body.strip().splitlines() if not line.strip().startswith("PRIMARY")]
    assert tuple(columns) == metrics.OUTPUT_COLUMNS
    assert "PRIMARY KEY (source, vessel, month)" in body
