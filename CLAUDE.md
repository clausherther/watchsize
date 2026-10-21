# watchsize: notes for Claude

Standalone project: a database of wristwatch specs read from the brands' official websites.
It is **not** related to Caliper; don't pull in context from other projects. README.md
covers usage, the schema, and the reasons behind each brand's setup. Read it first.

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
  challenge, 403/429/503), that brand stops. Blancpain and TAG Heuer (Akamai) and Breitling
  (Cloudflare, `enabled = false`) are out for that reason. Chrono24 was dropped for the same reason.
- User agent stays `watchsize/0.2 (personal research project)`.
- `watchsize.toml` `[fetch]` settings (delays, pauses, daily cap, respect_robots) are Claus's
  choices. Don't change them unless he asks.
- Only deterministic data: specs and official **US** list prices. No market or dealer prices.
- Every model is fetched (men's and women's). Men's is only a label (`is_mens`, set in resolve.py):
  brand gender label → `womens_families` → diameter ≥ 36 mm / rectangular length ≥ 33 mm.
- Lug width and other unpublished values: nullable, filled manually (`watchsize set` / `review`).

## Conventions
- Schema changes go in a new numbered `sql/NNN_*.sql` file. Never edit applied migrations.
  `watchsize init` applies new ones.
- Every fetched page is cached gzipped in `data/raw/`. After a parser change, run `watchsize reparse`
  (no network) rather than re-fetching.
- Fixtures in `tests/fixtures/` are trimmed real pages. When a parser starts reading a new
  field, add the real HTML/JSON snippet from a cached page and a test.
- Reference = case-level (dimensions, movement); variant = one product page (bracelet, clasp,
  dial, price). Variant attributes have `attribute.level = 'variant'` and aren't resolved.

## Next up: watch images (planned, not started)
Agreed plan: (1) store image links per variant in a new `variant_image` table (variant_id, url,
role: front/back/side/wrist/lifestyle, position), parsed from cached pages via `reparse`, so no
new requests; (2) then a separate `watchsize images` command that downloads **front shots only**
(about 1200 px) to `data/images/<brand>/` with its own pacing and daily cap, storing path,
width/height and checksum. Images are the brands' copyrighted material: personal use only.

What a scan of the cached pages showed (Oct 2026):
- Rolex: ld+json `image` / og:image =
  `media.rolex.com/.../t_v7-cover-majesty-landscape/c_limit,w_N/.../upright-c/m<ref>` (front);
  also `upright-c-shadow`. Cloudinary: width set by `w_N`.
- Omega: `/media/catalog/product/.../<slug>-<sku>-<hash>.png` (main = front), plus
  `-portrait-1..5-` and `-watch-wrist-`. og:image is the front.
- Tudor: ld+json / og:image `media.tudorwatch.com/.../upright-cb-with-drop-shadow/tudor-m<ref>`
  (Cloudinary). Full PNG at `/image/upload/v1/catalogue/.../tudor-m<ref>.png`.
- Longines: ld+json ImageObject `...-hero.png` (front); gallery `l<ref>-google-gallery-*.jpg`.
  Ignore `swatch-image` and caliber images.
- JLC: `<img alt="Front product image of the watch Q...">`, "Back product image ...", etc. on
  `img.jaeger-lecoultre.com/product-slider-*/<hash>.jpg`. og:image is the boxed front.
- Cartier: og:image / ld+json `/dam/rcq/...jpeg.transform.carprodcard.jpeg` (front card).
  Gallery not checked yet.
