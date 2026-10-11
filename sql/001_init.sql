-- watchsize: reference-level wristwatch specifications, sourced from Chrono24 US dealer listings.
--
-- Design: every value seen on a page is kept as a raw `observation`; the per-reference
-- "truth" in `reference_attribute` is recomputed by the resolver and can be overridden by hand.

CREATE SCHEMA IF NOT EXISTS watchsize;
SET search_path = watchsize;

CREATE TABLE schema_migration (
    version     text PRIMARY KEY,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE brand (
    id                   serial PRIMARY KEY,
    slug                 text NOT NULL UNIQUE,          -- our key, e.g. 'rolex'
    name                 text NOT NULL,
    c24_slug             text NOT NULL,                 -- path segment on chrono24, e.g. 'rolex'
    c24_manufacturer_id  int                            -- manufacturerIds= search param
);

-- Model as Chrono24's catalog names it ("Datejust", "Datejust II").
CREATE TABLE model (
    id        serial PRIMARY KEY,
    brand_id  int NOT NULL REFERENCES brand(id),
    name      text NOT NULL,
    in_scope  boolean NOT NULL DEFAULT true,
    UNIQUE (brand_id, name)
);

-- Case-level reference (e.g. Rolex 126300). Dial/bracelet variants live in reference_alias.
CREATE TABLE reference (
    id                  serial PRIMARY KEY,
    brand_id            int NOT NULL REFERENCES brand(id),
    model_id            int REFERENCES model(id),
    ref                 text NOT NULL,
    catalog_title       text,                           -- e.g. 'Rolex Datejust 41 126300'
    first_seen          timestamptz NOT NULL DEFAULT now(),
    catalog_checked_at  timestamptz,
    sampled_at          timestamptz,                    -- last time we searched listings for it
    sample_exhausted    boolean NOT NULL DEFAULT false, -- search had no unfetched listings left
    notes               text,
    UNIQUE (brand_id, ref)
);

CREATE TABLE reference_alias (
    brand_id      int NOT NULL REFERENCES brand(id),
    alias         text NOT NULL,                        -- normalized form, e.g. '126300-0001', '16234G'
    reference_id  int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    source        text NOT NULL,                        -- 'catalog' | 'listing' | 'manual'
    PRIMARY KEY (brand_id, alias)
);

-- Reference-number candidates seen in titles/links, waiting to be checked against the catalog.
CREATE TABLE ref_candidate (
    brand_id      int NOT NULL REFERENCES brand(id),
    candidate     text NOT NULL,
    status        text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'valid', 'invalid', 'out_of_scope')),
    seen_count    int NOT NULL DEFAULT 1,
    first_seen    timestamptz NOT NULL DEFAULT now(),
    checked_at    timestamptz,
    detail        text,                                 -- e.g. the model name when out of scope
    PRIMARY KEY (brand_id, candidate)
);

CREATE TABLE dealer (
    id          serial PRIMARY KEY,
    c24_slug    text NOT NULL UNIQUE,
    first_seen  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scrape_run (
    id           serial PRIMARY KEY,
    command      text NOT NULL,
    args         jsonb,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    stop_reason  text,                                  -- 'done' | 'challenge' | 'daily_cap' | 'error: ...'
    stats        jsonb
);

-- One row per HTTP request. Raw HTML is kept gzipped on disk (cache_path) so we can re-parse.
CREATE TABLE page_fetch (
    id            bigserial PRIMARY KEY,
    run_id        int REFERENCES scrape_run(id),
    kind          text NOT NULL CHECK (kind IN ('search', 'listing', 'catalog', 'model')),
    url           text NOT NULL,
    final_url     text,
    fetched_at    timestamptz NOT NULL DEFAULT now(),
    http_status   int,
    outcome       text NOT NULL CHECK (outcome IN ('ok', 'not_found', 'challenge', 'error')),
    bytes         int,
    sha256        text,
    cache_path    text,
    parsed_at     timestamptz
);
CREATE INDEX page_fetch_kind_idx ON page_fetch (kind, fetched_at);
CREATE INDEX page_fetch_url_idx ON page_fetch (url);

CREATE TABLE listing (
    id               bigint PRIMARY KEY,                -- Chrono24 listing id
    url              text NOT NULL,
    brand_id         int REFERENCES brand(id),
    dealer_id        int REFERENCES dealer(id),
    reference_id     int REFERENCES reference(id),
    ref_raw          text,                              -- 'Reference number' exactly as shown
    location         text,
    first_seen       timestamptz NOT NULL DEFAULT now(),
    last_fetch_id    bigint REFERENCES page_fetch(id),
    status           text NOT NULL DEFAULT 'new'
                     CHECK (status IN ('new', 'fetched', 'gone', 'skipped', 'error'))
);
CREATE INDEX listing_reference_idx ON listing (reference_id);

-- Attribute registry: what we track and how values are compared.
CREATE TABLE attribute (
    name       text PRIMARY KEY,
    kind       text NOT NULL CHECK (kind IN ('num', 'text')),
    unit       text,
    tolerance  numeric,             -- numeric values within this distance count as agreeing
    label      text NOT NULL,
    sort       int NOT NULL
);

INSERT INTO attribute (name, kind, unit, tolerance, label, sort) VALUES
    ('case_diameter_mm',   'num',  'mm',  0.3, 'Case diameter',    10),
    ('lug_to_lug_mm',      'num',  'mm',  0.5, 'Lug-to-lug',       20),
    ('thickness_mm',       'num',  'mm',  0.15, 'Thickness',        30),
    ('lug_width_mm',       'num',  'mm',  0.3, 'Lug width',        40),
    ('water_resistance_m', 'num',  'm',   1,   'Water resistance', 50),
    ('power_reserve_h',    'num',  'h',   2,   'Power reserve',    60),
    ('movement',           'text', NULL,  NULL,'Movement',         70),
    ('caliber',            'text', NULL,  NULL,'Caliber',          80),
    ('base_caliber',       'text', NULL,  NULL,'Base caliber',     90),
    ('jewels',             'num',  NULL,  0,   'Jewels',          100),
    ('frequency_vph',      'num',  'vph', 0,   'Frequency',       110),
    ('case_material',      'text', NULL,  NULL,'Case material',   120),
    ('bezel_material',     'text', NULL,  NULL,'Bezel material',  130),
    ('crystal',            'text', NULL,  NULL,'Crystal',         140);

-- Raw values as observed. source: 'listing' (a dealer's spec table) or 'catalog' (Chrono24's ref page).
CREATE TABLE observation (
    id            bigserial PRIMARY KEY,
    fetch_id      bigint NOT NULL REFERENCES page_fetch(id) ON DELETE CASCADE,
    reference_id  int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    listing_id    bigint REFERENCES listing(id),
    dealer_id     int REFERENCES dealer(id),
    source        text NOT NULL CHECK (source IN ('listing', 'catalog')),
    attribute     text NOT NULL REFERENCES attribute(name),
    value_num     numeric,
    value_text    text,
    raw           text,
    UNIQUE (fetch_id, attribute)
);
CREATE INDEX observation_ref_attr_idx ON observation (reference_id, attribute);

-- Resolved value per reference/attribute. override_* always wins.
CREATE TABLE reference_attribute (
    reference_id   int NOT NULL REFERENCES reference(id) ON DELETE CASCADE,
    attribute      text NOT NULL REFERENCES attribute(name),
    value_num      numeric,
    value_text     text,
    status         text NOT NULL
                   CHECK (status IN ('confirmed', 'probable', 'single', 'disputed', 'catalog_only', 'none')),
    n_dealers      int NOT NULL DEFAULT 0,      -- distinct dealers who gave a value
    n_agree        int NOT NULL DEFAULT 0,      -- dealers agreeing with the winning value
    agreement      numeric,                     -- n_agree / n_dealers
    catalog_value  text,                        -- Chrono24 catalog's value, for comparison
    catalog_match  boolean,
    candidates     jsonb,                       -- [{value, dealers}] for review
    override_num   numeric,
    override_text  text,
    override_note  text,
    override_at    timestamptz,
    resolved_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (reference_id, attribute)
);

-- Effective value (override first) in long form...
CREATE VIEW reference_attribute_effective AS
SELECT ra.reference_id,
       ra.attribute,
       COALESCE(ra.override_num, CASE WHEN ra.override_text IS NULL THEN ra.value_num END)   AS value_num,
       COALESCE(ra.override_text, CASE WHEN ra.override_num IS NULL THEN ra.value_text END)  AS value_text,
       CASE WHEN ra.override_num IS NOT NULL OR ra.override_text IS NOT NULL
            THEN 'override' ELSE ra.status END                                               AS status,
       ra.n_dealers, ra.n_agree
FROM reference_attribute ra;

-- ...and wide: one row per reference.
CREATE VIEW reference_spec AS
SELECT b.name AS brand,
       m.name AS model,
       r.ref,
       r.catalog_title,
       max(e.value_num)  FILTER (WHERE e.attribute = 'case_diameter_mm')   AS case_diameter_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'lug_to_lug_mm')      AS lug_to_lug_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'thickness_mm')       AS thickness_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'lug_width_mm')       AS lug_width_mm,
       max(e.value_num)  FILTER (WHERE e.attribute = 'water_resistance_m') AS water_resistance_m,
       max(e.value_num)  FILTER (WHERE e.attribute = 'power_reserve_h')    AS power_reserve_h,
       max(e.value_text) FILTER (WHERE e.attribute = 'movement')           AS movement,
       max(e.value_text) FILTER (WHERE e.attribute = 'caliber')            AS caliber,
       max(e.value_text) FILTER (WHERE e.attribute = 'base_caliber')       AS base_caliber,
       max(e.value_num)  FILTER (WHERE e.attribute = 'jewels')             AS jewels,
       max(e.value_num)  FILTER (WHERE e.attribute = 'frequency_vph')      AS frequency_vph,
       max(e.value_text) FILTER (WHERE e.attribute = 'case_material')      AS case_material,
       max(e.value_text) FILTER (WHERE e.attribute = 'bezel_material')     AS bezel_material,
       max(e.value_text) FILTER (WHERE e.attribute = 'crystal')            AS crystal,
       count(*) FILTER (WHERE e.status IN ('confirmed', 'override'))       AS n_confirmed,
       count(*) FILTER (WHERE e.status = 'disputed')                       AS n_disputed,
       r.id AS reference_id
FROM reference r
JOIN brand b ON b.id = r.brand_id
LEFT JOIN model m ON m.id = r.model_id
LEFT JOIN reference_attribute_effective e ON e.reference_id = r.id
GROUP BY b.name, m.name, r.ref, r.catalog_title, r.id;
