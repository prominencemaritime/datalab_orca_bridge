-- sql/ddl/datalab/01_fields_seed.sql
-- ============================================================================
-- External Data Contract v1 — FIELD CATALOG seed
-- Target: external_data.fields
-- ============================================================================
--
-- Registers the risk-engine metrics as platform fields on the
-- `purchasing_requisition` entity (confirmed already an allowed entity_type).
--
-- Design (Option 2 — fields-as-structure):
--   * total_risk           -> the overall band string, drives the chip colour.
--   * one field per risk component -> that component's explanation string,
--                            rendered as the hover bullets (display_name: value).
--
-- All fields are data_type = 'string' and therefore carry their value in
-- field_values.value_text ONLY. The contract forbids filling more than one
-- value column per row, so band (chip) and explanation (hover) are kept as
-- separate fields, not two value columns on one field.
--
-- (entity_type, key) is unique, so re-running this script is safe: the
-- ON CONFLICT clause leaves display_name / data_type editable without error
-- and never duplicates a field. data_type is intentionally NOT updated on
-- conflict — the contract forbids changing a field's data_type while it has
-- values (rule 4), so a type change must be done deliberately, not silently.
--
-- Run this ONCE (and again only to add/relabel fields). It is independent of
-- the per-case value load in 02_field_values_load.sql.
-- ============================================================================

INSERT INTO external_data.fields (entity_type, key, display_name, data_type, options)
VALUES
    -- Chip driver: the overall risk band (HIGH / MEDIUM / LOW / INSUFFICIENT_DATA)
    ('purchasing_requisition', 'total_risk',           'Total Risk',                'string', '{}'),

    -- Hover bullets: one per component, carrying that component's explanation.
    ('purchasing_requisition', 'cost_risk',            'Cost Risk',                 'string', '{}'),
    ('purchasing_requisition', 'lifetime_risk',        'Lifetime Risk',             'string', '{}'),
    ('purchasing_requisition', 'not_cheapest_risk',    'Not Cheapest Risk',         'string', '{}'),
    ('purchasing_requisition', 'new_supplier_risk',    'New Supplier Risk',         'string', '{}'),
    ('purchasing_requisition', 'supplier_score_risk',  'Supplier Score Risk',       'string', '{}'),
    ('purchasing_requisition', 'spare_quality_risk',   'Spare Quality Risk',        'string', '{}'),
    ('purchasing_requisition', 'unplanned_risk',       'Unplanned Maintenance Risk','string', '{}'),
    ('purchasing_requisition', 'one_supplier_risk',    'Single Supplier Risk',      'string', '{}')
ON CONFLICT (entity_type, key) DO UPDATE
    SET display_name = EXCLUDED.display_name,
        options      = EXCLUDED.options;
    -- NB: data_type deliberately NOT updated here (contract rule 4).
