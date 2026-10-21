-- Image links per variant, read from the product pages already cached (no extra requests),
-- and, for front shots, the downloaded file (`watchsize images`).
--
-- One row per image URL a variant's page shows. fetch_id is the page fetch that last listed
-- it, so the current set is the rows whose fetch_id is the variant's last_fetch_id. Links that
-- drop off the page are deleted, unless the file was downloaded: that row stays, with its file,
-- and fetch_id NULL.
-- The images are the brands' copyrighted material: for personal use only.
SET search_path = watchsize;

CREATE TABLE variant_image (
    id             bigserial PRIMARY KEY,
    variant_id     int NOT NULL REFERENCES variant(id) ON DELETE CASCADE,
    url            text NOT NULL,
    role           text NOT NULL CHECK (role IN ('front', 'back', 'side', 'wrist', 'lifestyle', 'detail', 'other')),
    position       int NOT NULL,              -- order on the page; the main front shot is 0
    label          text,                      -- the brand's own name for the shot
    fetch_id       bigint REFERENCES page_fetch(id),
    first_seen     timestamptz NOT NULL DEFAULT now(),
    -- download (front shots only)
    attempted_at   timestamptz,               -- last download attempt (counts toward the image daily cap)
    error          text,                      -- why the last attempt failed
    path           text,                      -- relative to the images dir, e.g. rolex/126300-0001.png
    content_type   text,
    width          int,
    height         int,
    bytes          int,
    sha256         text,
    downloaded_at  timestamptz,
    UNIQUE (variant_id, url)
);
CREATE INDEX variant_image_attempted_idx ON variant_image (attempted_at);

-- The images on each variant's latest page.
CREATE VIEW variant_image_current AS
SELECT i.*
FROM variant_image i JOIN variant v ON v.id = i.variant_id AND v.last_fetch_id = i.fetch_id;

-- One row per variant: its main front shot (link, and file once downloaded).
CREATE VIEW variant_front_image AS
SELECT DISTINCT ON (variant_id) variant_id, id AS image_id, url, path, width, height, downloaded_at
FROM variant_image_current WHERE role = 'front'
ORDER BY variant_id, position;
