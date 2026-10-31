-- Watch types (dive, chronograph, GMT, pilot, dress) per reference, worked out by `watchsize resolve`
-- from rules (per-brand type_families in watchsize.toml, functions, water resistance, size, names)
-- plus manual decisions (`watchsize type`), which always win and survive re-resolving.
SET search_path = watchsize;

-- the effective types: rebuilt by resolve from the rules and reference_type_manual
CREATE TABLE reference_type (
    reference_id  int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    type          text NOT NULL CHECK (type IN ('dive', 'chronograph', 'gmt', 'pilot', 'dress')),
    source        text NOT NULL CHECK (source IN ('rule', 'manual')),
    reason        text,                       -- which rule, or the manual note
    PRIMARY KEY (reference_id, type)
);

-- manual decisions: has = true adds a type, has = false keeps a rule's type off
CREATE TABLE reference_type_manual (
    reference_id  int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    type          text NOT NULL CHECK (type IN ('dive', 'chronograph', 'gmt', 'pilot', 'dress')),
    has           boolean NOT NULL,
    note          text,
    set_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (reference_id, type)
);

-- the views get a `types` column (text[]), appended so the existing columns keep their places
CREATE OR REPLACE VIEW reference_spec AS
SELECT b.name AS brand,
    r.family,
    r.ref,
    r.title,
    r.gender,
    r.is_mens,
    r.discontinued,
    max(e.value_num) FILTER (WHERE e.attribute = 'case_diameter_mm'::text) AS case_diameter_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'case_width_mm'::text) AS case_width_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'case_length_mm'::text) AS case_length_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'lug_to_lug_mm'::text) AS lug_to_lug_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'thickness_mm'::text) AS thickness_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'lug_width_mm'::text) AS lug_width_mm,
    max(e.value_num) FILTER (WHERE e.attribute = 'weight_g'::text) AS weight_g,
    max(e.value_num) FILTER (WHERE e.attribute = 'water_resistance_m'::text) AS water_resistance_m,
    max(e.value_num) FILTER (WHERE e.attribute = 'power_reserve_h'::text) AS power_reserve_h,
    max(e.value_text) FILTER (WHERE e.attribute = 'movement'::text) AS movement,
    max(e.value_text) FILTER (WHERE e.attribute = 'caliber'::text) AS caliber,
    max(e.value_num) FILTER (WHERE e.attribute = 'frequency_vph'::text) AS frequency_vph,
    max(e.value_num) FILTER (WHERE e.attribute = 'jewels'::text) AS jewels,
    max(e.value_text) FILTER (WHERE e.attribute = 'functions'::text) AS functions,
    max(e.value_text) FILTER (WHERE e.attribute = 'certification'::text) AS certification,
    max(e.value_text) FILTER (WHERE e.attribute = 'case_material'::text) AS case_material,
    max(e.value_text) FILTER (WHERE e.attribute = 'bezel'::text) AS bezel,
    max(e.value_text) FILTER (WHERE e.attribute = 'crystal'::text) AS crystal,
    max(e.value_text) FILTER (WHERE e.attribute = 'crown'::text) AS crown,
    max(e.value_text) FILTER (WHERE e.attribute = 'case_back'::text) AS case_back,
    ( SELECT min(p.price) AS min
           FROM variant v
             JOIN variant_current_price p ON p.variant_id = v.id
          WHERE v.reference_id = r.id AND p.currency = 'USD'::text) AS price_usd_min,
    ( SELECT max(p.price) AS max
           FROM variant v
             JOIN variant_current_price p ON p.variant_id = v.id
          WHERE v.reference_id = r.id AND p.currency = 'USD'::text) AS price_usd_max,
    ( SELECT string_agg(v.variant_ref, ', '::text ORDER BY v.variant_ref) AS string_agg
           FROM variant v
          WHERE v.reference_id = r.id) AS variants,
    count(*) FILTER (WHERE e.status = 'conflict'::text) AS n_conflicts,
    r.id AS reference_id,
    ( SELECT array_agg(t.type ORDER BY t.type) FROM reference_type t WHERE t.reference_id = r.id) AS types
   FROM reference r
     JOIN brand b ON b.id = r.brand_id
     LEFT JOIN reference_attribute_effective e ON e.reference_id = r.id
  GROUP BY b.name, r.family, r.ref, r.title, r.gender, r.is_mens, r.discontinued, r.id;

CREATE OR REPLACE VIEW mens_spec AS
SELECT * FROM reference_spec WHERE is_mens;

CREATE OR REPLACE VIEW variant_spec AS
SELECT rs.brand,
    rs.family,
    rs.ref,
    v.variant_ref,
    rs.title,
    rs.is_mens,
    rs.discontinued,
    v.status,
    max(a.value_text) FILTER (WHERE a.attribute = 'dial'::text) AS dial,
    max(a.value_text) FILTER (WHERE a.attribute = 'strap_type'::text) AS strap_type,
    max(a.value_text) FILTER (WHERE a.attribute = 'strap_material'::text) AS strap_material,
    max(a.value_text) FILTER (WHERE a.attribute = 'clasp_type'::text) AS clasp_type,
    max(a.value_text) FILTER (WHERE a.attribute = 'clasp_adjustment'::text) AS clasp_adjustment,
    max(a.value_text) FILTER (WHERE a.attribute = 'strap_interchangeable'::text) AS strap_interchangeable,
    max(a.value_num) FILTER (WHERE a.attribute = 'buckle_width_mm'::text) AS buckle_width_mm,
    max(a.value_text) FILTER (WHERE a.attribute = 'strap_details'::text) AS strap_details,
    max(a.value_text) FILTER (WHERE a.attribute = 'clasp_details'::text) AS clasp_details,
    p.price,
    p.currency AS price_currency,
    p.price_since,
    rs.case_diameter_mm,
    rs.case_width_mm,
    rs.case_length_mm,
    rs.lug_to_lug_mm,
    rs.thickness_mm,
    rs.lug_width_mm,
    rs.weight_g,
    rs.water_resistance_m,
    rs.power_reserve_h,
    rs.caliber,
    rs.functions,
    rs.case_material,
    v.url,
    v.id AS variant_id,
    rs.reference_id,
    ( SELECT array_agg(t.type ORDER BY t.type) FROM reference_type t WHERE t.reference_id = rs.reference_id) AS types
   FROM variant v
     JOIN reference_spec rs ON rs.reference_id = v.reference_id
     LEFT JOIN variant_attribute_latest a ON a.variant_id = v.id
     LEFT JOIN variant_current_price p ON p.variant_id = v.id
  GROUP BY rs.brand, rs.family, rs.ref, v.variant_ref, rs.title, rs.is_mens, rs.discontinued, v.status, p.price, p.currency, p.price_since, rs.case_diameter_mm, rs.case_width_mm, rs.case_length_mm, rs.lug_to_lug_mm, rs.thickness_mm, rs.lug_width_mm, rs.weight_g, rs.water_resistance_m, rs.power_reserve_h, rs.caliber, rs.functions, rs.case_material, v.url, v.id, rs.reference_id;

CREATE OR REPLACE VIEW mens_variant_spec AS
SELECT * FROM variant_spec WHERE is_mens;
