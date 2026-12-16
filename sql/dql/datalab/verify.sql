-- ============================================================================
-- Post-sync verification for external_data (risk-engine fields).
-- Read-only. Run after external_data_sync.sql (or `python -m main` writing).
-- All checks are scoped to the fields THIS engine owns, via a join to fields.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- A. Row count per field.
--    total_risk should be the largest (one row per scored case). Component
--    fields are fewer (only where that component produced a hover bullet).
--    lifetime_risk = 0 is expected while the component is unwired.
-- ---------------------------------------------------------------------------
\echo 'A. rows per field'
SELECT f.id AS field_id, f.key, count(fv.*) AS n_values
FROM external_data.fields f
LEFT JOIN external_data.field_values fv ON fv.field_id = f.id
WHERE f.entity_type = 'purchasing_requisition'
  AND f.key IN ('total_risk','cost_risk','lifetime_risk','not_cheapest_risk',
                'new_supplier_risk','supplier_score_risk','spare_quality_risk',
                'unplanned_risk','one_supplier_risk')
GROUP BY f.id, f.key
ORDER BY n_values DESC, f.id;

-- ---------------------------------------------------------------------------
-- B. Contract invariant: exactly one value_* column is non-null per row.
--    Should return 0 rows. (The test table's CHECK also enforces this at write
--    time; prod ORCA enforces it via rule 5. This catches it either way.)
-- ---------------------------------------------------------------------------
\echo 'B. rows violating exactly-one-value (expect 0)'
SELECT fv.field_id, fv.entity_id,
       (fv.value_text      IS NOT NULL)::int
     + (fv.value_number    IS NOT NULL)::int
     + (fv.value_bool      IS NOT NULL)::int
     + (fv.value_timestamp IS NOT NULL)::int AS n_values_set
FROM external_data.field_values fv
JOIN external_data.fields f ON f.id = fv.field_id
WHERE f.entity_type = 'purchasing_requisition'
  AND ( (fv.value_text      IS NOT NULL)::int
      + (fv.value_number    IS NOT NULL)::int
      + (fv.value_bool      IS NOT NULL)::int
      + (fv.value_timestamp IS NOT NULL)::int ) <> 1;

-- ---------------------------------------------------------------------------
-- C. Band distribution on the chip field (total_risk). INSUFFICIENT_DATA is a
--    first-class, expected value (management-required chip state), not a fault.
-- ---------------------------------------------------------------------------
\echo 'C. total_risk band distribution'
SELECT fv.value_text AS band, count(*) AS n_cases
FROM external_data.field_values fv
JOIN external_data.fields f ON f.id = fv.field_id
WHERE f.entity_type = 'purchasing_requisition'
  AND f.key = 'total_risk'
GROUP BY fv.value_text
ORDER BY n_cases DESC;

-- ---------------------------------------------------------------------------
-- D. Coverage cross-check: every case that has ANY component bullet must also
--    have a total_risk chip row (total_risk is written for every scored case).
--    Should return 0 rows; any row means a component bullet exists for a case
--    with no chip, which would be an upstream inconsistency.
-- ---------------------------------------------------------------------------
\echo 'D. component bullet without a total_risk chip (expect 0)'
WITH owned AS (
    SELECT id, key FROM external_data.fields
    WHERE entity_type = 'purchasing_requisition'
      AND key IN ('cost_risk','lifetime_risk','not_cheapest_risk',
                  'new_supplier_risk','supplier_score_risk','spare_quality_risk',
                  'unplanned_risk','one_supplier_risk')
),
total_field AS (
    SELECT id FROM external_data.fields
    WHERE entity_type = 'purchasing_requisition' AND key = 'total_risk'
),
component_entities AS (
    SELECT DISTINCT fv.entity_id
    FROM external_data.field_values fv
    JOIN owned o ON o.id = fv.field_id
),
chip_entities AS (
    SELECT fv.entity_id
    FROM external_data.field_values fv
    JOIN total_field t ON t.id = fv.field_id
)
SELECT ce.entity_id
FROM component_entities ce
WHERE NOT EXISTS (SELECT 1 FROM chip_entities c WHERE c.entity_id = ce.entity_id);

-- ---------------------------------------------------------------------------
-- E. Orphan guard: any field_values row whose field_id is not a registered
--    field at all. Should return 0 (the FK prevents it, but cheap to confirm).
-- ---------------------------------------------------------------------------
\echo 'E. orphan field_values rows (expect 0)'
SELECT fv.field_id, count(*) AS n
FROM external_data.field_values fv
LEFT JOIN external_data.fields f ON f.id = fv.field_id
WHERE f.id IS NULL
GROUP BY fv.field_id;

-- ---------------------------------------------------------------------------
-- F. Freshness: distinct computed_at stamps present. After a clean sync these
--    should cluster at the latest engine run; a spread of old stamps alongside
--    new ones is normal (a case keeps its stamp until its value changes).
-- ---------------------------------------------------------------------------
\echo 'F. computed_at freshness'
SELECT min(computed_at) AS oldest, max(computed_at) AS newest,
       count(DISTINCT computed_at) AS distinct_stamps,
       count(*) AS total_rows
FROM external_data.field_values fv
JOIN external_data.fields f ON f.id = fv.field_id
WHERE f.entity_type = 'purchasing_requisition';
