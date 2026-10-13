-- Variant-level details (bracelet/strap, clasp, dial, price) and more reference-level specs.
--
-- Dimensions belong to the case-level reference; bracelet, clasp, dial and price belong to the
-- variant (126300-0001 on Oyster vs 126300-0004 on Jubilee). Variant values come straight from
-- the latest fetch of that variant's page (no resolving needed); prices keep a history.
SET search_path = watchsize;

ALTER TABLE attribute ADD COLUMN level text NOT NULL DEFAULT 'reference'
    CHECK (level IN ('reference', 'variant'));

INSERT INTO attribute (name, kind, unit, tolerance, label, sort, level) VALUES
    -- reference level
    ('frequency_vph',        'num',  'vph', 0,    'Frequency',           75,  'reference'),
    ('jewels',               'num',  NULL,  0,    'Jewels',              76,  'reference'),
    ('functions',            'text', NULL,  NULL, 'Functions',           85,  'reference'),
    ('certification',        'text', NULL,  NULL, 'Certification',       86,  'reference'),
    ('crown',                'text', NULL,  NULL, 'Crown',              135,  'reference'),
    ('case_back',            'text', NULL,  NULL, 'Case back',          136,  'reference'),
    -- variant level
    ('dial',                 'text', NULL,  NULL, 'Dial',               200,  'variant'),
    ('strap_type',           'text', NULL,  NULL, 'Strap type',         210,  'variant'),
    ('strap_material',       'text', NULL,  NULL, 'Strap material',     211,  'variant'),
    ('strap_details',        'text', NULL,  NULL, 'Strap details',      212,  'variant'),
    ('clasp_type',           'text', NULL,  NULL, 'Clasp type',         220,  'variant'),
    ('clasp_adjustment',     'text', NULL,  NULL, 'Clasp adjustment',   221,  'variant'),
    ('clasp_details',        'text', NULL,  NULL, 'Clasp details',      222,  'variant'),
    ('strap_interchangeable','text', NULL,  NULL, 'Quick-change strap', 223,  'variant'),
    ('buckle_width_mm',      'num',  'mm',  0.01, 'Buckle width',       224,  'variant')
ON CONFLICT (name) DO UPDATE SET level = EXCLUDED.level;

-- Price history: a new row when a variant's price changes, otherwise last_seen moves forward.
CREATE TABLE variant_price (
    id          bigserial PRIMARY KEY,
    variant_id  int NOT NULL REFERENCES variant(id) ON DELETE CASCADE,
    price       numeric NOT NULL,
    currency    text NOT NULL,
    source      text NOT NULL CHECK (source IN ('page', 'sibling')),  -- own page, or listed on a sibling's page
    fetch_id    bigint REFERENCES page_fetch(id),
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX variant_price_variant_idx ON variant_price (variant_id, last_seen DESC);

CREATE VIEW variant_current_price AS
SELECT DISTINCT ON (variant_id) variant_id, price, currency, source, first_seen AS price_since, last_seen AS price_seen
FROM variant_price ORDER BY variant_id, last_seen DESC, id DESC;

-- Latest value of each variant-level attribute, from the variant's latest fetched page.
CREATE VIEW variant_attribute_latest AS
SELECT o.variant_id, o.attribute, o.value_num, o.value_text, o.raw
FROM observation o
JOIN variant v ON v.id = o.variant_id AND v.last_fetch_id = o.fetch_id
JOIN attribute a ON a.name = o.attribute AND a.level = 'variant';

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
       max(e.value_num)  FILTER (WHERE e.attribute = 'frequency_vph')      AS frequency_vph,
       max(e.value_num)  FILTER (WHERE e.attribute = 'jewels')             AS jewels,
       max(e.value_text) FILTER (WHERE e.attribute = 'functions')          AS functions,
       max(e.value_text) FILTER (WHERE e.attribute = 'certification')      AS certification,
       max(e.value_text) FILTER (WHERE e.attribute = 'case_material')      AS case_material,
       max(e.value_text) FILTER (WHERE e.attribute = 'bezel')              AS bezel,
       max(e.value_text) FILTER (WHERE e.attribute = 'crystal')            AS crystal,
       max(e.value_text) FILTER (WHERE e.attribute = 'crown')              AS crown,
       max(e.value_text) FILTER (WHERE e.attribute = 'case_back')          AS case_back,
       (SELECT min(p.price) FROM variant v JOIN variant_current_price p ON p.variant_id = v.id
         WHERE v.reference_id = r.id AND p.currency = 'USD')               AS price_usd_min,
       (SELECT max(p.price) FROM variant v JOIN variant_current_price p ON p.variant_id = v.id
         WHERE v.reference_id = r.id AND p.currency = 'USD')               AS price_usd_max,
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

-- One row per variant (product page): its own details plus the reference's dimensions.
CREATE VIEW variant_spec AS
SELECT rs.brand,
       rs.family,
       rs.ref,
       v.variant_ref,
       rs.title,
       rs.is_mens,
       rs.discontinued,
       v.status,
       max(a.value_text) FILTER (WHERE a.attribute = 'dial')                  AS dial,
       max(a.value_text) FILTER (WHERE a.attribute = 'strap_type')            AS strap_type,
       max(a.value_text) FILTER (WHERE a.attribute = 'strap_material')        AS strap_material,
       max(a.value_text) FILTER (WHERE a.attribute = 'clasp_type')            AS clasp_type,
       max(a.value_text) FILTER (WHERE a.attribute = 'clasp_adjustment')      AS clasp_adjustment,
       max(a.value_text) FILTER (WHERE a.attribute = 'strap_interchangeable') AS strap_interchangeable,
       max(a.value_num)  FILTER (WHERE a.attribute = 'buckle_width_mm')       AS buckle_width_mm,
       max(a.value_text) FILTER (WHERE a.attribute = 'strap_details')         AS strap_details,
       max(a.value_text) FILTER (WHERE a.attribute = 'clasp_details')         AS clasp_details,
       p.price    AS price,
       p.currency AS price_currency,
       p.price_since,
       rs.case_diameter_mm, rs.case_width_mm, rs.case_length_mm, rs.lug_to_lug_mm, rs.thickness_mm,
       rs.lug_width_mm, rs.weight_g, rs.water_resistance_m, rs.power_reserve_h, rs.caliber, rs.functions,
       rs.case_material,
       v.url,
       v.id AS variant_id,
       rs.reference_id
FROM variant v
JOIN reference_spec rs ON rs.reference_id = v.reference_id
LEFT JOIN variant_attribute_latest a ON a.variant_id = v.id
LEFT JOIN variant_current_price p ON p.variant_id = v.id
GROUP BY rs.brand, rs.family, rs.ref, v.variant_ref, rs.title, rs.is_mens, rs.discontinued, v.status,
         p.price, p.currency, p.price_since,
         rs.case_diameter_mm, rs.case_width_mm, rs.case_length_mm, rs.lug_to_lug_mm, rs.thickness_mm,
         rs.lug_width_mm, rs.weight_g, rs.water_resistance_m, rs.power_reserve_h, rs.caliber, rs.functions,
         rs.case_material, v.url, v.id, rs.reference_id;

CREATE VIEW mens_variant_spec AS
SELECT * FROM variant_spec WHERE is_mens;
