-- Scale calibration of downloaded front shots (`watchsize calibrate`), for drawing watches at
-- true size side by side (`watchsize compare`).
--
-- The case is measured in the photo: the strap's centre line is the watch's symmetry axis, and the
-- case half-width is taken on the side away from the crown. The published case diameter (or width,
-- for rectangular cases) then gives px_per_mm. Positions are in the image's own pixels.
SET search_path = watchsize;

ALTER TABLE variant_image
    ADD COLUMN axis_x         real,            -- symmetry axis (x of the case centre)
    ADD COLUMN center_y       real,            -- y of the case centre
    ADD COLUMN case_width_px  real,            -- measured case width
    ADD COLUMN px_per_mm      real,            -- case_width_px / published diameter (or width)
    ADD COLUMN calibration    text CHECK (calibration IN ('ok', 'doubtful', 'failed')),
    ADD COLUMN calibration_note text,          -- why doubtful / failed
    ADD COLUMN calibrated_at  timestamptz;

-- (i.* was expanded when the view was made; re-create it so it carries the new columns)
CREATE OR REPLACE VIEW variant_image_current AS
SELECT i.*
FROM variant_image i JOIN variant v ON v.id = i.variant_id AND v.last_fetch_id = i.fetch_id;

CREATE OR REPLACE VIEW variant_front_image AS
SELECT DISTINCT ON (variant_id) variant_id, id AS image_id, url, path, width, height, downloaded_at,
       axis_x, center_y, case_width_px, px_per_mm, calibration, calibration_note
FROM variant_image_current WHERE role = 'front'
ORDER BY variant_id, position;
