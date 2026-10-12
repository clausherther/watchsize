-- Rectangular cases (Reverso, Santos, Tank) and discontinued references.
SET search_path = watchsize;

ALTER TABLE reference ADD COLUMN discontinued boolean;   -- brand marks the model as no longer in the collection

INSERT INTO attribute (name, kind, unit, tolerance, label, sort) VALUES
    ('case_width_mm',  'num', 'mm', 0.01, 'Case width (rect.)',  12),
    ('case_length_mm', 'num', 'mm', 0.01, 'Case length (rect.)', 14);

DROP VIEW mens_spec;
DROP VIEW reference_spec;

CREATE VIEW reference_spec AS
SELECT b.name AS brand,
       r.family,
       r.ref,
       r.title,
       r.gender,
       r.is_mens,
       r.discontinued,
       max(e.value_num)  FILTER (WHERE e.attribute = 'case_diameter_mm')   AS case_diameter_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'case_width_mm')      AS case_width_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'case_length_mm')     AS case_length_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'lug_to_lug_mm')      AS lug_to_lug_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'thickness_mm')       AS thickness_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'lug_width_mm')       AS lug_width_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'weight_g')           AS weight_g,
       max(e.value_num)  FILTER (WHERE e.attribute = 'water_resistance_m') AS water_resistance_m,
       max(e.value_num)  FILTER (WHERE e.attribute = 'power_reserve_h')    AS power_reserve_h,
       max(e.value_text) FILTER (WHERE e.attribute = 'movement')           AS movement,
       max(e.value_text) FILTER (WHERE e.attribute = 'caliber')            AS caliber,
       max(e.value_text) FILTER (WHERE e.attribute = 'case_material')      AS case_material,
       max(e.value_text) FILTER (WHERE e.attribute = 'bezel')              AS bezel,
       max(e.value_text) FILTER (WHERE e.attribute = 'crystal')            AS crystal,
       (SELECT string_agg(v.variant_ref, ', ' ORDER BY v.variant_ref)
          FROM variant v WHERE v.reference_id = r.id)                      AS variants,
       count(*) FILTER (WHERE e.status = 'conflict')                       AS n_conflicts,
       r.id AS reference_id
FROM reference r
JOIN brand b ON b.id = r.brand_id
LEFT JOIN reference_attribute_effective e ON e.reference_id = r.id
GROUP BY b.name, r.family, r.ref, r.title, r.gender, r.is_mens, r.discontinued, r.id;

CREATE VIEW mens_spec AS
SELECT * FROM reference_spec WHERE is_mens;
