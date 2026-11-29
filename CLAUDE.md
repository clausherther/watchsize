# watchsize: notes for Claude

Standalone project: a database of wristwatch specs read from the brands' official websites.
It is self-contained; don't pull in context from other projects. README.md (short) and
docs/details.md (usage, the schema, and the reasons behind each brand's setup). Read both first.

## Environment
- Python: the pyenv-virtualenv env `watchsize` (activated by `.python-version`). There is no `.venv`.
  Install with `python -m pip install -e '.[dev]'`. The code must keep working on Python 3.9+.
- DB: `postgresql://localhost:5432/projects`, schema `watchsize`, no user/password.
- Tests: `pytest -q`. End-to-end tests also need
  `WATCHSIZE_TEST_DB=postgresql://localhost:5432/watchsize_test` (createdb it first). That
  database gets its schema dropped, so never point it at `projects`.
- Commits: `git -c user.name="Claus" -c user.email="claus@calogica.com" commit ...`

## Rules agreed with Claus
- **No bot-protection evasion of any kind**: no browser automation, no TLS or browser fingerprint
  spoofing, no CAPTCHA solving, no fake browser user agent. If a site blocks (Cloudflare/Akamai
  challenge, 403/429/503), that brand stops. Blancpain and TAG Heuer (Akamai) are out for that
  reason; Breitling was too until Nov 2026 (Cloudflare), then answered plain requests again.
  Chrono24 was dropped for the same reason.
- User agent stays `watchsize/0.2 (personal research project)`.
- `watchsize.toml` `[fetch]` settings (delays, pauses, daily cap, respect_robots) are Claus's
  choices. Don't change them unless he asks.
- Only deterministic data: specs and official **US** list prices. No market or dealer prices.
- Every model is fetched (men's and women's). Men's is only a label (`is_mens`, set in resolve.py):
  brand gender label → `womens_families` → diameter ≥ 36 mm / rectangular length ≥ 33 mm.
- Lug width and other unpublished values: nullable, filled manually (`watchsize set` / `review`).
- Brands (Nov 2026): Rolex, Omega, Tudor, Longines, JLC, Cartier, Breitling, Grand Seiko, IWC,
  Vacheron Constantin, Patek Philippe. Breitling's robots.txt reserves AI training (Content-Signal);
  this personal spec database isn't that.

## Conventions
- Schema changes go in a new numbered `sql/NNN_*.sql` file. Never edit applied migrations.
  `watchsize init` applies new ones.
- Every fetched page is cached gzipped in `data/raw/`. After a parser change, run `watchsize reparse`
  (no network) rather than re-fetching.
- Fixtures in `tests/fixtures/` are trimmed real pages. When a parser starts reading a new
  field, add the real HTML/JSON snippet from a cached page and a test.
- Reference = case-level (dimensions, movement); variant = one product page (bracelet, clasp,
  dial, price). Variant attributes have `attribute.level = 'variant'` and aren't resolved.

## Images (done Oct 2026)
- `variant_image` (sql/005): one row per image link on a variant's page, role/position/label, filled by
  fetch and reparse via `Source.parse_images()`. Only the main front shot (position 0) is downloaded,
  by `watchsize images` (src/watchsize/images.py), with its own `[images]` pacing and daily cap.
- What each brand serves and how the front is chosen is in each source's module docstring; roles were
  checked against real images. Longines' page JSON marks images it doesn't show `"disabled":true`;
  those are skipped. Tudor's front has an award badge baked in for some models (that's their image).
- Image servers stall on an image-only `Accept` header (Omega, Longines); the downloader sends the
  same headers as page fetching.
- Images are the brands' copyrighted material: personal use only. Don't add sharing or publishing.
- Image fixtures (`tests/fixtures/*_images.html`) are the image markup cut from real cached pages,
  including other watches' images as distractors.

## Size comparison (Oct 2026)
- `watchsize calibrate` (src/watchsize/calibrate.py, sql/006) measures the case in each front shot:
  axis_x, center_y, case_width_px, px_per_mm, calibration ok/doubtful/failed + note. Pillow and numpy
  are dependencies for this. `watchsize compare` (compare.py) serves on 127.0.0.1 only: the gallery
  web/home.html at `/`, the comparison web/compare.html at `/compare` (embedded in the gallery with
  `#...&embed=1`; they talk by postMessage and share settings in localStorage key "watchsize-compare").
  px/mm comes from the current published size, so `watchsize set` fixes apply. calibrate also makes
  480 px WebP thumbnails in data/thumbs/ for the gallery (same proportions, so the originals'
  measurements place them).
- Rolex, JLC, Longines and Tudor shoot at one scale per brand; that's the sanity check, not the
  calibration (Tudor frames its small watches ~10% larger, so compare with similar sizes).
- Doubt rules were set from looking at the measured outliers: double-wrap straps (strap ≈ case
  width), asymmetric shots (bangles, symmetry < 0.5), >8% off the brand's similar-size scale.
- Case centre = mirror-symmetry search (calibrate._symmetry_centre), not the widest rows: those drift
  on flared/straight-sided cases (Omega 300M was 1.4 mm off). Checked against the dark-bezel midpoint
  on ~2,000 photos: median 0.1–0.25 mm. The left/right search skips the crown zone (±0.65 radii),
  or Daytona pushers pull the axis.
- IWC's older models: opaque studio photos inside a transparent frame, sometimes an angled or
  lifestyle shot first. The framed backdrop is removed like an opaque one; non-head-on shots are
  caught by symmetry < 0.8 (0.5 only for fully opaque JPEGs, whose outlines are rougher).
- Patek serves the same shot at 1920 and 3840 px: the brand-scale check compares px/mm per 1000 px
  of image width. Patek's table and dome clocks (5 digits + M) aren't watches and are skipped.
- Opaque backdrops (Cartier JPEGs) are gradients: modelled per row, left edge colour to right edge
  colour, in both calibrate.py and the page. Keep the two in step.

## Watch types (Nov 2026)
- `reference_type` (sql/008) is rebuilt by resolve from rules in src/watchsize/types.py plus
  per-brand `type_families` / `not_type_families` in watchsize.toml; `reference_type_manual`
  (`watchsize type REF dive no-dress`) always wins. The views have a `types` text[] column.
- Fixed list: dive, chronograph, gmt, pilot, dress. "Dive" includes dive-styled watches (Black Bay,
  Seamaster 300), not only ISO 6425 divers. Prefer adding a brand's collection to `type_families`
  over widening the general rules; check `watchsize status` (types by brand) after a change.
