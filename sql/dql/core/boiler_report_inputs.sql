/* boiler_report_inputs.sql
   One row per captain report (noon, port noon, arrival, departure) with the boiler inputs listed below.
   Runs on core_prominence and core_triton (schema public): main.py reads it with read_db().
   Field labels are those of cpt_report_fields.label; values are text in cpt_report_values.value.

   Bind parameters, set in main.py (VESSELS, SINCE or LOOKBACK):
     vessels   list of vessel names, or None for all active vessels
     since     timestamp; reports from this UTC time on
   SQLAlchemy reads a colon directly followed by a word as a bind parameter anywhere in this file,
   comments included, so write such a colon only where a bind parameter goes ('::numeric' casts are safe).
   Because of the bind parameters, this copy does not run in QuickSight as it is. */
WITH reports AS (
    SELECT r.id,
           v.name        AS vessel,
           t.type        AS report_type,
           r."timestamp" AS utc_time
    FROM public.cpt_reports r
    JOIN public.vessels v        ON v.id = r.vessel_id
    JOIN public.cpt_templates t  ON t.id = r.template_id
    WHERE t.type IN ('noon', 'port_noon', 'arrival', 'departure')
      AND r.deleted_at IS NULL
      AND r.status <> 'draft'
      AND v.active
      AND v.name NOT LIKE '%TEST%'
      /* Filtering here, not at the end: this CTE is used three times, so PostgreSQL computes it once,
         and vals and fuel below then only read the reports of the selected vessels and period. */
      AND (CAST(:vessels AS text[]) IS NULL OR v.name = ANY (CAST(:vessels AS text[])))
      AND r."timestamp" >= :since
),

/* Ungrouped fields, main engine No. 1 fields, and the turbochargers of main engine No. 1 */
vals AS (
    SELECT cv.cpt_report_id,
           f.label,
           CASE WHEN btrim(cv.value) ~ '^[-+]?([0-9]+[.]?[0-9]*|[.][0-9]+)([eE][-+]?[0-9]+)?$'
                THEN btrim(cv.value)::numeric
           END AS num
    FROM public.cpt_report_values cv
    JOIN reports r                    ON r.id = cv.cpt_report_id
    JOIN public.cpt_report_fields f   ON f.id = cv.cpt_report_field_id
    WHERE (    (cv.parent_group_label = ''
                AND (cv.group_label = ''
                     OR (cv.group_label = 'engines' AND cv.group_index = 0)))
           OR (cv.parent_group_label = 'engines' AND cv.parent_group_index = 0
               AND cv.group_label = 'turbos'))
      AND f.label IN ('boiler_steam_pressure', 'me_tc_outlet_max_temperature', 'sea_surface_temperature',
                      'me_engine_room_temperature', 'me_shaft_power', 'boiler_system_dump_valve_opening',
                      'boiler_exhaust_gas_differential_pressure')
),

fields AS (
    SELECT cpt_report_id AS report_id,
           max(num) FILTER (WHERE label = 'boiler_steam_pressure')                    AS boiler_steam_pressure_bar,
           max(num) FILTER (WHERE label = 'me_tc_outlet_max_temperature')             AS me_tc_outlet_temp_c,
           max(num) FILTER (WHERE label = 'sea_surface_temperature')                  AS sea_temp_c,
           max(num) FILTER (WHERE label = 'me_engine_room_temperature')               AS engine_room_temp_c,
           max(num) FILTER (WHERE label = 'me_shaft_power')                           AS me_power_kw,
           max(num) FILTER (WHERE label = 'boiler_system_dump_valve_opening')         AS dump_valve_opening,
           max(num) FILTER (WHERE label = 'boiler_exhaust_gas_differential_pressure') AS boiler_eg_diff_pressure
    FROM vals
    GROUP BY cpt_report_id
),

/* Fuel figures, one row per report over all its fuel grades */
fuel AS (
    SELECT b.cpt_report_id AS report_id,
           max(c.max_storage_temperature) FILTER (WHERE fg.category = 'fo')          AS fo_max_storage_temp_c,
           sum(c.sulfur_content * c.me_consumption_rate)
               FILTER (WHERE c.me_consumption_rate > 0 AND c.sulfur_content IS NOT NULL)
             / NULLIF(sum(c.me_consumption_rate)
               FILTER (WHERE c.me_consumption_rate > 0 AND c.sulfur_content IS NOT NULL), 0) AS me_fuel_sulfur_pct,
           sum(c.boiler_consumption_rate) FILTER (WHERE fg.category IN ('go', 'do')) AS boiler_lsmgo_mt_day
    FROM public.cpt_report_bunkers b
    JOIN reports r                                ON r.id = b.cpt_report_id
    JOIN public.fuel_grades fg                    ON fg.id = b.fuel_grade_id
    JOIN public.cpt_report_bunker_consumptions c  ON c.cpt_report_bunker_id = b.id
    GROUP BY b.cpt_report_id
)

SELECT r.vessel,
       k.boiler_steam_pressure_bar,
       k.me_tc_outlet_temp_c,
       k.sea_temp_c,
       k.engine_room_temp_c,
       k.me_power_kw,
       k.dump_valve_opening,
       k.boiler_eg_diff_pressure,
       u.fo_max_storage_temp_c,
       round(u.me_fuel_sulfur_pct::numeric, 3)    AS me_fuel_sulfur_pct,
       u.boiler_lsmgo_mt_day,
       r.utc_time,
       r.report_type,
       r.id                                       AS report_id
FROM reports r
LEFT JOIN fields k ON k.report_id = r.id
LEFT JOIN fuel u   ON u.report_id = r.id
ORDER BY r.vessel, r.utc_time, r.id;
