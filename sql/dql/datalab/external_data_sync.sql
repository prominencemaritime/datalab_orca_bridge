-- sql/dql/datalab/external_data_sync.sql
-- ============================================================================
-- External Data Contract v1 — FIELD VALUE sync (pipeline / execute_script form)
-- Target: external_data.field_values
-- Source: analytics.purchasing_case_risk_assignments  (band + hover_details)
-- ============================================================================
--
-- SAME logic as 02_field_values_load.sql, adapted to run via the template's
--   db.execute_script("datalab", "sql/dql/datalab/external_data_sync.sql")
-- which wraps the whole file in ONE engine-managed transaction. Therefore this
-- file carries NO explicit BEGIN/COMMIT (an inner COMMIT would commit early and
-- drop the ON COMMIT DROP temp tables mid-script). execute_script sends the SQL
-- with no bind-parameter parsing, so the ':' in '::jsonb' / '::text' casts and
-- jsonb_each_text are literal and safe.
--
-- Full reconcile, atomic:
--   UPSERT every (field, case) that should exist now, then
--   DELETE any (field, case) row for OUR fields that should no longer exist
--   (component dropped out of hover_details, or the case disappeared).
-- Scoped strictly to _owned_fields, so other teams' fields on
-- purchasing_requisition are never touched (no TRUNCATE / no mode='replace').
--
-- entity_id (bigint) = pr.id, joined from varchar case_id. All fields are
-- data_type='string', so value_text carries the value and the other three
-- value columns stay NULL. computed_at comes from the engine, not now().
-- Idempotent: safe to run after every engine run.
-- ============================================================================

-- 0. Fields this sync owns, resolved to their ids. Scopes every write below.
CREATE TEMP TABLE _owned_fields ON COMMIT DROP AS
SELECT id AS field_id, key
FROM external_data.fields
WHERE entity_type = 'purchasing_requisition'
  AND key IN (
      'total_risk',
      'cost_risk', 'lifetime_risk', 'not_cheapest_risk', 'new_supplier_risk',
      'supplier_score_risk', 'spare_quality_risk', 'unplanned_risk',
      'one_supplier_risk'
  );

-- 1. Desired rows: total_risk (always) + one row per present hover_details key.
CREATE TEMP TABLE _desired ON COMMIT DROP AS
WITH assignments AS (
    SELECT a.case_id, a.risk_band, a.hover_details, a.computed_at
    FROM analytics.purchasing_case_risk_assignments a
),
cases AS (
    SELECT pr.code AS case_id, pr.id AS entity_id
    FROM core_prominence_public.purchasing_requisitions pr
    WHERE pr.deleted_at IS NULL
      AND pr.is_template = false
),
total_rows AS (
    SELECT 'total_risk'::text AS key, c.entity_id,
           a.risk_band::text   AS value_text, a.computed_at
    FROM assignments a
    JOIN cases c ON c.case_id = a.case_id
    WHERE a.risk_band IS NOT NULL
),
component_rows AS (
    SELECT kv.key, c.entity_id, kv.value AS value_text, a.computed_at
    FROM assignments a
    JOIN cases c ON c.case_id = a.case_id
    CROSS JOIN LATERAL jsonb_each_text(COALESCE(a.hover_details, '{}'::jsonb)) AS kv(key, value)
    WHERE kv.value IS NOT NULL
      AND btrim(kv.value) <> ''
)
SELECT key, entity_id, value_text, computed_at FROM total_rows
UNION ALL
SELECT key, entity_id, value_text, computed_at FROM component_rows;

-- 1b. Keep only rows whose key has a registered field. An unregistered key
--     (new engine component not yet in 01_fields_seed.sql) is skipped, not an error.
CREATE TEMP TABLE _desired_resolved ON COMMIT DROP AS
SELECT f.field_id, d.entity_id, d.value_text, d.computed_at
FROM _desired d
JOIN _owned_fields f ON f.key = d.key;

-- 2. UPSERT (ON CONFLICT on the contract key). All non-text value columns NULL.
INSERT INTO external_data.field_values
    (field_id, entity_id, value_text, value_number, value_bool, value_timestamp, computed_at)
SELECT field_id, entity_id, value_text, NULL, NULL, NULL, computed_at
FROM _desired_resolved
ON CONFLICT (field_id, entity_id) DO UPDATE
    SET value_text      = EXCLUDED.value_text,
        value_number    = NULL,
        value_bool      = NULL,
        value_timestamp = NULL,
        computed_at     = EXCLUDED.computed_at;

-- 3. DELETE our-field rows no longer desired (rule 3). Scoped to _owned_fields.
DELETE FROM external_data.field_values fv
USING _owned_fields of
WHERE fv.field_id = of.field_id
  AND NOT EXISTS (
      SELECT 1 FROM _desired_resolved dr
      WHERE dr.field_id = fv.field_id AND dr.entity_id = fv.entity_id
  );
