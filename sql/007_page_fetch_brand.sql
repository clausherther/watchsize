-- The daily page cap is per brand: record which brand each request was for.
-- Earlier rows are matched by host to the brand whose product pages live there.
SET search_path = watchsize;

ALTER TABLE page_fetch ADD COLUMN brand_id int REFERENCES brand(id);

UPDATE page_fetch f SET brand_id = h.brand_id
FROM (SELECT DISTINCT brand_id, substring(url FROM '^https?://[^/]+') AS host FROM variant) h
WHERE substring(f.url FROM '^https?://[^/]+') = h.host;

CREATE INDEX page_fetch_brand_day_idx ON page_fetch (brand_id, fetched_at);
