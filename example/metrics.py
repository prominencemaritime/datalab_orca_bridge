"""
Example processing: monthly boiler metrics per vessel, one function per output column.

Input: the rows of sql/dql/core/boiler_report_inputs.sql (or its CSV export), one row per captain
report, plus the 'source' column added by read_db()/read_csv_files().
Output: one row per (source, vessel, month), with one column per entry of METRICS, plus computed_at.
The datalab table is sql/ddl/datalab/example_boiler_monthly.sql.

Each metric function receives the reports of one vessel in one month (all report types) and returns
one number, or None when there are too few values (stored as NULL). Notation, per month:
    P = me_power_kw, B = boiler_lsmgo_mt_day, dp = boiler_eg_diff_pressure; noon = at-sea noon reports

To add a column: write a function below, add it to METRICS, and add the column to the DDL file
(then run: python -m db apply sql/ddl/datalab/example_boiler_monthly.sql, after an ALTER TABLE ...
ADD COLUMN for an existing table). More function examples, to copy:

    def p90_tc_outlet_temp_c(g):
        '''90th percentile of the turbocharger outlet temperature at sea.'''
        values = _noon(g)["me_tc_outlet_temp_c"].dropna()
        return float(values.quantile(0.9)) if len(values) else None

    def share_dump_valve_open(g):
        '''Share of reports with the dump valve opening above 0.'''
        values = g["dump_valve_opening"].dropna()
        return float((values > 0).mean()) if len(values) else None

    def steam_pressure_cv(g):
        '''Coefficient of variation s / mean of the boiler steam pressure (stability).'''
        values = g["boiler_steam_pressure_bar"].dropna()
        return float(values.std() / values.mean()) if len(values) >= 2 and values.mean() else None

    def boiler_fuel_trend_t_per_day_per_week(g):
        '''Least-squares slope of B against time, in t/day per week: rising or falling within the month.'''
        rows = g[["utc_time", "boiler_lsmgo_mt_day"]].dropna()
        if len(rows) < MIN_REPORTS:
            return None
        weeks = (rows["utc_time"] - rows["utc_time"].min()).dt.total_seconds() / (7 * 86400)
        return _slope(weeks, rows["boiler_lsmgo_mt_day"])
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import datetime, timezone

import pandas as pd

#: Below this many value pairs, correlation and slope are NULL: with few points they mean little.
MIN_REPORTS = 8

#: Numeric input columns. Converted with pd.to_numeric before the metrics run: a column whose values
#: are all NULL in a query result arrives as Python None objects, which cannot be compared with numbers.
INPUT_NUMERIC_COLUMNS = (
    "boiler_steam_pressure_bar", "me_tc_outlet_temp_c", "sea_temp_c", "engine_room_temp_c", "me_power_kw",
    "dump_valve_opening", "boiler_eg_diff_pressure", "fo_max_storage_temp_c", "me_fuel_sulfur_pct",
    "boiler_lsmgo_mt_day",
)

#: Plausible ranges (low, high) for share_out_of_range. Examples to adapt: they catch typing slips such
#: as 22 for 220 degC, or a report filled with zeros.
PLAUSIBLE_RANGES: dict[str, tuple[float, float]] = {
    "boiler_steam_pressure_bar": (2.0, 10.0),
    "me_tc_outlet_temp_c": (100.0, 450.0),
    "sea_temp_c": (-2.0, 36.0),
    "engine_room_temp_c": (10.0, 60.0),
}


# ---------------------------------------------------------------------------
# One function per output column
# ---------------------------------------------------------------------------

def n_sea_reports(g: pd.DataFrame) -> int:
    """n: noon reports with both P and B. The sample size behind the correlation and the slope."""
    return len(_noon(g)[["me_power_kw", "boiler_lsmgo_mt_day"]].dropna())


def mean_me_power_kw(g: pd.DataFrame) -> float | None:
    """Mean main engine shaft power at sea, kW:  P_bar = (1/n) sum_i P_i."""
    values = _noon(g)["me_power_kw"].dropna()
    return float(values.mean()) if len(values) else None


def corr_power_boiler_fuel(g: pd.DataFrame) -> float | None:
    """
    Pearson correlation of P and B over the noon reports:

        r = sum_i (P_i - P_bar)(B_i - B_bar) / sqrt( sum_i (P_i - P_bar)^2 * sum_i (B_i - B_bar)^2 )

    With an exhaust gas economiser, more engine load gives more steam from exhaust heat, so the
    oil-fired boiler should burn less, which makes r < 0. Values near 0 mean boiler fuel depends on
    other things too (heating, port stays). NULL if n < MIN_REPORTS or either variance is 0.
    """
    pairs = _noon(g)[["me_power_kw", "boiler_lsmgo_mt_day"]].dropna()
    if len(pairs) < MIN_REPORTS:
        return None
    dp = pairs["me_power_kw"] - pairs["me_power_kw"].mean()
    db = pairs["boiler_lsmgo_mt_day"] - pairs["boiler_lsmgo_mt_day"].mean()
    denominator = math.sqrt(float((dp ** 2).sum()) * float((db ** 2).sum()))
    return float((dp * db).sum()) / denominator if denominator else None


def boiler_fuel_slope(g: pd.DataFrame) -> float | None:
    """
    Least-squares slope of B against P, in t/day per MW (P converted from kW to MW):

        beta = sum_i (P_i - P_bar)(B_i - B_bar) / sum_i (P_i - P_bar)^2

    How much less boiler fuel per extra MW of engine power. NULL if n < MIN_REPORTS or P is constant.
    """
    pairs = _noon(g)[["me_power_kw", "boiler_lsmgo_mt_day"]].dropna()
    if len(pairs) < MIN_REPORTS:
        return None
    return _slope(pairs["me_power_kw"] / 1000.0, pairs["boiler_lsmgo_mt_day"])


def eg_dp_per_mw(g: pd.DataFrame) -> float | None:
    """
    Median exhaust gas differential pressure per MW of engine power, over noon reports with P > 1 MW:

        median_i ( dp_i / (P_i / 1000) )

    Unit: the unit of boiler_eg_diff_pressure per MW. A rising value at similar load is the usual sign of
    economiser fouling; a sudden step more often means the value is now reported differently.
    """
    rows = _noon(g)[["boiler_eg_diff_pressure", "me_power_kw"]].dropna()
    rows = rows[rows["me_power_kw"] > 1000]
    if rows.empty:
        return None
    return float((rows["boiler_eg_diff_pressure"] / (rows["me_power_kw"] / 1000.0)).median())


def share_out_of_range(g: pd.DataFrame) -> float | None:
    """
    Share of all reports (any type) with at least one value outside its PLAUSIBLE_RANGES:

        (1/N) sum_j 1[ exists column c: x_jc < low_c or x_jc > high_c ]

    Missing values do not count as out of range. A data quality figure: 0 is clean.
    """
    if g.empty:
        return None
    outside = pd.Series(False, index=g.index)
    for column, (low, high) in PLAUSIBLE_RANGES.items():
        values = g[column]
        outside |= values.notna() & ((values < low) | (values > high))
    return float(outside.mean())


#: Output column -> function. The order here is the column order of the result.
METRICS: dict[str, Callable[[pd.DataFrame], float | int | None]] = {
    "n_sea_reports": n_sea_reports,
    "mean_me_power_kw": mean_me_power_kw,
    "corr_power_boiler_fuel": corr_power_boiler_fuel,
    "boiler_fuel_slope": boiler_fuel_slope,
    "eg_dp_per_mw": eg_dp_per_mw,
    "share_out_of_range": share_out_of_range,
}

#: Primary key of the output table: one row per source database (or CSV file), vessel and month.
KEY_COLUMNS = ("source", "vessel", "month")

#: Every column of the output, as in sql/ddl/datalab/example_boiler_monthly.sql.
OUTPUT_COLUMNS = (*KEY_COLUMNS, *METRICS, "computed_at")


# ---------------------------------------------------------------------------
# Applying the functions
# ---------------------------------------------------------------------------

def compute_monthly_metrics(
    raw: pd.DataFrame,
    metrics: Mapping[str, Callable[[pd.DataFrame], float | int | None]] = METRICS,
    computed_at: datetime | None = None,
) -> pd.DataFrame:
    """
    One row per (source, vessel, UTC calendar month) of `raw`, with one column per function in `metrics`.

    >>> compute_monthly_metrics(raw)                                       # all of METRICS
    >>> compute_monthly_metrics(raw, {"n_sea_reports": n_sea_reports})     # a subset
    """
    if raw.empty:
        return pd.DataFrame(columns=[*KEY_COLUMNS, *metrics, "computed_at"])
    df = raw.copy()
    for column in INPUT_NUMERIC_COLUMNS:
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df["utc_time"] = _as_naive_utc(df["utc_time"])
    df["month"] = df["utc_time"].dt.to_period("M").dt.start_time.dt.date

    rows = []
    for (source, vessel, month), g in df.groupby(["source", "vessel", "month"], sort=True):
        row = {"source": source, "vessel": vessel, "month": month}
        for column, function in metrics.items():
            row[column] = function(g)
        rows.append(row)

    result = pd.DataFrame(rows, columns=[*KEY_COLUMNS, *metrics])
    result["computed_at"] = computed_at or datetime.now(timezone.utc)
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _noon(g: pd.DataFrame) -> pd.DataFrame:
    """The at-sea noon reports: full main engine data, unlike port noon, arrival and departure."""
    return g[g["report_type"] == "noon"]


def _slope(x: pd.Series, y: pd.Series) -> float | None:
    """Least-squares slope of y on x; None if x is constant."""
    dx = x - x.mean()
    sxx = float((dx ** 2).sum())
    return float((dx * (y - y.mean())).sum()) / sxx if sxx else None


def _as_naive_utc(times: pd.Series) -> pd.Series:
    """Datetimes as naive UTC (from text, naive, or time-zone-aware input)."""
    times = pd.to_datetime(times)
    return times.dt.tz_convert("UTC").dt.tz_localize(None) if times.dt.tz is not None else times
