/* example_boiler_monthly.sql
   The template's example table and view in datalab: monthly boiler metrics per vessel, written by main.py
   when DATALAB_WRITE=True. One column per function in example/metrics.py (METRICS).

   Apply (safe to run again):   python -m db apply sql/ddl/datalab/example_boiler_monthly.sql

   This file is run as it is, without bind parameters, so colons and percent signs need no escaping.
   CREATE TABLE IF NOT EXISTS does not change an existing table: to add a column later, add it here and
   run ALTER TABLE analytics.example_boiler_monthly ADD COLUMN ... once. CREATE OR REPLACE VIEW can add
   columns at the end of a view but cannot remove or retype them: DROP VIEW first for that.
   When adapting the template, delete this file and drop the table and the view. */

CREATE TABLE IF NOT EXISTS analytics.example_boiler_monthly (
    source                  text             NOT NULL,
    vessel                  text             NOT NULL,
    month                   date             NOT NULL,
    n_sea_reports           integer          NOT NULL,
    mean_me_power_kw        double precision,
    corr_power_boiler_fuel  double precision,
    boiler_fuel_slope       double precision,
    eg_dp_per_mw            double precision,
    share_out_of_range      double precision,
    computed_at             timestamptz      NOT NULL,
    PRIMARY KEY (source, vessel, month)
);

COMMENT ON TABLE analytics.example_boiler_monthly IS
    'Template example: monthly boiler metrics per vessel from captain reports. Written by main.py of the template project.';
COMMENT ON COLUMN analytics.example_boiler_monthly.source IS
    'Where the reports came from: prominence, triton, or csv:<file>';
COMMENT ON COLUMN analytics.example_boiler_monthly.month IS
    'First day of the UTC calendar month';
COMMENT ON COLUMN analytics.example_boiler_monthly.n_sea_reports IS
    'Noon (at sea) reports with both ME shaft power P and boiler fuel B';
COMMENT ON COLUMN analytics.example_boiler_monthly.mean_me_power_kw IS
    'Mean ME shaft power at sea, kW';
COMMENT ON COLUMN analytics.example_boiler_monthly.corr_power_boiler_fuel IS
    'Pearson correlation of P and B over noon reports; NULL below 8 reports. Negative = economiser takes over at load';
COMMENT ON COLUMN analytics.example_boiler_monthly.boiler_fuel_slope IS
    'Least-squares slope of B on P: t/day of boiler fuel per MW of ME power; NULL below 8 reports';
COMMENT ON COLUMN analytics.example_boiler_monthly.eg_dp_per_mw IS
    'Median exhaust gas differential pressure per MW of ME power (noon reports, P > 1 MW)';
COMMENT ON COLUMN analytics.example_boiler_monthly.share_out_of_range IS
    'Share of all reports with a value outside its plausible range (example/metrics.py PLAUSIBLE_RANGES); 0 = clean';
COMMENT ON COLUMN analytics.example_boiler_monthly.computed_at IS
    'When main.py computed the row (UTC)';

/* The view is what QuickSight reads: rounded values and a month label for the axis. */
CREATE OR REPLACE VIEW analytics.v_example_boiler_monthly AS
SELECT source,
       vessel,
       month,
       to_char(month, 'YYYY-MM')                   AS month_label,
       n_sea_reports,
       round(mean_me_power_kw::numeric, 0)         AS mean_me_power_kw,
       round(corr_power_boiler_fuel::numeric, 3)   AS corr_power_boiler_fuel,
       round(boiler_fuel_slope::numeric, 3)        AS boiler_fuel_slope,
       round(eg_dp_per_mw::numeric, 2)             AS eg_dp_per_mw,
       round(share_out_of_range::numeric, 3)       AS share_out_of_range,
       computed_at
FROM analytics.example_boiler_monthly;

/* QuickSight reads the analytics schema. If it cannot see this view, its read access does not extend to
   new objects (see README, QuickSight access); an admin can then grant it, for example:
   GRANT SELECT ON analytics.v_example_boiler_monthly TO <quicksight user>; */
