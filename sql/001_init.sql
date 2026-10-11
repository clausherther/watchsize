-- watchsize: reference-level wristwatch specifications from official manufacturer websites.
--
-- A brand's product pages are "variants" (dial/strap versions, e.g. Rolex 126300-0001).
-- Variants are grouped under a case-level "reference" (126300), which is what dimensions
-- belong to. Every value read from a page is kept as an `observation`; the per-reference
-- value in `reference_attribute` is recomputed by `watchsize resolve` and can be overridden.

CREATE SCHEMA IF NOT EXISTS watchsize;
SET search_path = watchsize;

CREATE TABLE schema_migration (
    version     text PRIMARY KEY,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE brand (
    id    serial PRIMARY KEY,
    slug  text NOT NULL UNIQUE,      -- 'rolex', 'omega', ...
    name  text NOT NULL
);

CREATE TABLE reference (
    id          serial PRIMARY KEY,
    brand_id    int NOT NULL REFERENCES brand(id),
    ref         text NOT NULL,                 -- case-level reference: '126300', '210.30.42.20', 'L3.809.4'
    family      text,                          -- collection as the brand names it in URLs: 'datejust', 'black-bay-58'
    title       text,                          -- product name from the brand page
    gender      text,                          -- as published by the brand ('men', 'women', 'intermediate', 'unisex') or NULL
    is_mens     boolean,                       -- computed by resolve: brand says men's, or (no gender) diameter >= cutoff
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now(),
    notes       text,
    UNIQUE (brand_id, ref)
);

CREATE TABLE scrape_run (
    id           serial PRIMARY KEY,
    command      text NOT NULL,
    args         jsonb,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    stop_reason  text,
    stats        jsonb
);

-- One row per HTTP request. Raw HTML is kept gzipped on disk so pages can be re-parsed.
CREATE TABLE page_fetch (
    id            bigserial PRIMARY KEY,
    run_id        int REFERENCES scrape_run(id),
    kind          text NOT NULL CHECK (kind IN ('robots', 'sitemap', 'listing', 'product')),
    url           text NOT NULL,
    final_url     text,
    fetched_at    timestamptz NOT NULL DEFAULT now(),
    http_status   int,
    outcome       text NOT NULL CHECK (outcome IN ('ok', 'not_found', 'blocked', 'error')),
    bytes         int,
    cache_path    text
);
CREATE INDEX page_fetch_day_idx ON page_fetch (fetched_at);

-- A product page on the brand site (one dial/strap version of a reference).
CREATE TABLE variant (
    id             serial PRIMARY KEY,
    brand_id       int NOT NULL REFERENCES brand(id),
    reference_id   int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    variant_ref    text NOT NULL,              -- full official code: '126300-0001', '210.30.42.20.01.001'
    url            text NOT NULL,
    family         text,
    status         text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'fetched', 'gone', 'error', 'skipped')),
    skip_reason    text,
    first_seen     timestamptz NOT NULL DEFAULT now(),
    last_seen      timestamptz NOT NULL DEFAULT now(),   -- last time discovery saw it listed
    last_fetch_id  bigint REFERENCES page_fetch(id),
    UNIQUE (brand_id, variant_ref)
);
CREATE INDEX variant_reference_idx ON variant (reference_id);

CREATE TABLE attribute (
    name       text PRIMARY KEY,
    kind       text NOT NULL CHECK (kind IN ('num', 'text')),
    unit       text,
    tolerance  numeric,             -- numeric values within this distance count as the same
    label      text NOT NULL,
    sort       int NOT NULL
);

INSERT INTO attribute (name, kind, unit, tolerance, label, sort) VALUES
    ('case_diameter_mm',   'num',  'mm',  0.01, 'Case diameter',    10),
    ('lug_to_lug_mm',      'num',  'mm',  0.01, 'Lug-to-lug',       20),
    ('thickness_mm',       'num',  'mm',  0.01, 'Thickness',        30),
    ('lug_width_mm',       'num',  'mm',  0.01, 'Lug width',        40),
    ('weight_g',           'num',  'g',   0.5,  'Weight',           45),
    ('water_resistance_m', 'num',  'm',   1,    'Water resistance', 50),
    ('power_reserve_h',    'num',  'h',   0,    'Power reserve',    60),
    ('movement',           'text', NULL,  NULL, 'Movement',         70),
    ('caliber',            'text', NULL,  NULL, 'Caliber',          80),
    ('case_material',      'text', NULL,  NULL, 'Case material',   120),
    ('bezel',              'text', NULL,  NULL, 'Bezel',           130),
    ('crystal',            'text', NULL,  NULL, 'Crystal',         140);

-- A value as read from one product page.
CREATE TABLE observation (
    id            bigserial PRIMARY KEY,
    fetch_id      bigint NOT NULL REFERENCES page_fetch(id) ON DELETE CASCADE,
    reference_id  int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    variant_id    int NOT NULL REFERENCES variant(id) ON DELETE CASCADE,
    attribute     text NOT NULL REFERENCES attribute(name),
    value_num     numeric,
    value_text    text,
    raw           text,
    UNIQUE (fetch_id, attribute)
);
CREATE INDEX observation_ref_attr_idx ON observation (reference_id, attribute);

-- Resolved value per reference and attribute. override_* always wins.
CREATE TABLE reference_attribute (
    reference_id   int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    attribute      text NOT NULL REFERENCES attribute(name),
    value_num      numeric,
    value_text     text,
    status         text NOT NULL CHECK (status IN ('official', 'conflict', 'none')),
    n_pages        int NOT NULL DEFAULT 0,     -- variant pages that gave a value
    n_agree        int NOT NULL DEFAULT 0,     -- of those, agreeing with value
    candidates     jsonb,                      -- [{value, pages}] when pages disagree
    override_num   numeric,
    override_text  text,
    override_note  text,
    override_at    timestamptz,
    resolved_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (reference_id, attribute)
);

CREATE VIEW reference_attribute_effective AS
SELECT ra.reference_id,
       ra.attribute,
       CASE WHEN ra.override_num IS NOT NULL OR ra.override_text IS NOT NULL
            THEN ra.override_num ELSE ra.value_num END   AS value_num,
       CASE WHEN ra.override_num IS NOT NULL OR ra.override_text IS NOT NULL
            THEN ra.override_text ELSE ra.value_text END AS value_text,
       CASE WHEN ra.override_num IS NOT NULL OR ra.override_text IS NOT NULL
            THEN 'override' ELSE ra.status END           AS status
FROM reference_attribute ra;

-- One row per reference, all brands, men's and otherwise.
CREATE VIEW reference_spec AS
SELECT b.name AS brand,
       r.family,
       r.ref,
       r.title,
       r.gender,
       r.is_mens,
       max(e.value_num)  FILTER (WHERE e.attribute = 'case_diameter_mm')   AS case_diameter_mm,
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
GROUP BY b.name, r.family, r.ref, r.title, r.gender, r.is_mens, r.id;

-- The dataset you asked for: men's watches only.
CREATE VIEW mens_spec AS
SELECT * FROM reference_spec WHERE is_mens;
