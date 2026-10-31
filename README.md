# watchsize

Wristwatch specifications, read from the brands' **official websites**, at two levels:

* **Reference** (the case): diameter, thickness, lug-to-lug, lug width, weight, water
  resistance, power reserve, caliber, movement, frequency, jewels, functions, certification,
  crown, case back, materials. View **`mens_spec`**, one row per men's reference.
* **Variant** (one product page: a dial / bracelet combination): bracelet or strap type and
  material, clasp type and adjustment system (Glidelock, Easylink, T-fit, ...), quick-change
  straps, buckle width, dial, and the **US list price** with its history. View
  **`mens_variant_spec`**, one row per men's variant, with the reference's dimensions alongside.

* **Images**: every variant's image links (front, back, side, wrist, ...) read from the same pages,
  and `watchsize images` downloads each variant's main **front shot** (about 1200 px). The images
  are the brands' copyrighted material: for personal use only.

Every model is fetched, men's and women's. Each reference is then **labelled** men's or not
(`is_mens`); the `mens_*` views and exports filter on that label, and `reference_spec` /
`variant_spec` (or `--all`) have everything.

Stored in the `watchsize` schema of the `projects` Postgres database.

| Brand | Source | Dimensions published | Men's label |
|---|---|---|---|
| Rolex | rolex.com (sitemap) | diameter only (no thickness, lug-to-lug, lug width) | Rolex's own label: "Man" |
| Omega | omegawatches.com (catalog pages) | diameter, thickness, lug-to-lug, lug width, weight | diameter ≥ 36 mm |
| Tudor | tudorwatch.com (sitemap + collection pages) | diameter, thickness, lug width | diameter ≥ 36 mm |
| Longines | longines.com (sitemap) | diameter, thickness, lug-to-lug, lug width, weight | Longines' label if set, else ≥ 36 mm |
| Jaeger-LeCoultre | jaeger-lecoultre.com (US sitemap, includes discontinued) | diameter or width × length (Reverso: length = lug-to-lug), thickness | ≥ 36 mm, or length ≥ 33 mm for rectangular |
| Breitling | breitling.com (US sitemap) | diameter, thickness, lug width | ≥ 36 mm |
| Cartier | cartier.com (UK sitemap; no US one) | diameter or width × length, thickness | ≥ 36 mm, or length ≥ 33 mm for rectangular |
| Grand Seiko | grand-seiko.com (US sitemap) | diameter, thickness, lug-to-lug, lug width (band width), weight | ≥ 36 mm |
| IWC | iwc.com (US sitemap, includes past collections) | diameter, thickness (height), lug width (strap width) | ≥ 36 mm |
| Vacheron Constantin | vacheron-constantin.com (US sitemap) | diameter, thickness | ≥ 36 mm; Égérie is women's |
| Patek Philippe | patek.com (sitemap; pocket watches left out) | diameter or width × length, thickness | ≥ 36 mm, or length ≥ 33 mm; Twenty~4 is women's |

Rectangular cases (Reverso, Santos, Tank) have no diameter; they get `case_width_mm` and
`case_length_mm` instead, and count as men's by length (`mens_min_length_mm`, 33 by default).
JLC and IWC also list discontinued references (JLC's "out of collection", IWC's past collections);
they're kept, with `discontinued = true` in the views.

What each brand publishes beyond dimensions:

| Brand | US price | Bracelet / strap | Clasp | Other |
|---|---|---|---|---|
| Rolex | yes | type, material | type + Easylink / Glidelock | functions, certification, crown, case back, dial |
| Omega | yes, plus sibling variants' prices | material | type + comfort setting / diver extension (bracelets) | certification, functions, dial |
| Tudor | yes, plus the whole family's prices | type, material | type + T-fit | certification, functions, crown, dial |
| Longines | yes | type, material, quick-change | type | frequency, certification, functions, crown (some), case back (some), dial |
| Jaeger-LeCoultre | yes | material, quick-change | type, buckle width | frequency, jewels, functions, dial; **lug width** from the strap tab |
| Cartier | no (UK pages show £) | type, material (from the description) | type | case back, functions, dial |
| Breitling | yes | type, material | type, buckle width | frequency, jewels, functions, crown, case back, bezel, dial |
| Grand Seiko | no (the US site shows none) | (rarely) | type | jewels, crystal, case back, functions |
| IWC | yes (current models) | type, material | buckle width | frequency, jewels, crown, case back, dial colour |
| Vacheron Constantin | no (none on the US pages) | type, material, quick-change | type | frequency, jewels, functions, case back, certification, dial |
| Patek Philippe | yes (US suggested retail, before tax) | type, material | type | frequency, jewels, functions, crown, case back, Patek Philippe Seal, dial |

**Not included:** Blancpain (Akamai "Access Denied" to automated requests, even a normal
browser on its watch finder) and TAG Heuer (Akamai bot challenge on product pages).
Breitling was out for the same reason (a Cloudflare challenge) until Nov 2026, when its site
answered plain requests again.

## Setup (once)

Works with Python 3.9+. Uses the pyenv-virtualenv environment `watchsize`, which
`.python-version` activates automatically when you `cd` into the folder.

```sh
cd ~/dev/watchsize
pyenv version                        # should say: watchsize
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
watchsize init --reset               # drops the old Chrono24-era schema, creates the new one (asks first)
pytest -q                            # parser tests (end-to-end tests need WATCHSIZE_TEST_DB, see below)
```

## First run

```sh
watchsize probe                      # ~3 requests per brand: does each site answer and parse?
watchsize update                     # discover + fetch + resolve, all brands
watchsize status                     # coverage per brand and attribute
watchsize show 126300                # one reference (case ref or full code like 210.30.42.20.01.001)
watchsize export --out mens.csv      # the men's dataset as CSV
```

The brands run **in parallel, one worker per site**: each site still gets one request at
a time with the usual pause, so it's no harder on any site, but the run takes about as
long as the biggest brand instead of all of them added up (roughly 25–40 minutes for the first
full run). `--sequential` runs them one after another instead; `parallel_brands = false` in
`watchsize.toml` makes that the default. Ctrl-C stops all workers after their current request.

In a terminal, each brand gets a live progress bar (status, pages done/total, time left), with
log messages scrolling above the bars. `--plain` gives plain log lines instead, which is also
what you get automatically when output isn't a terminal (e.g. the launchd job): a one-line
summary every `progress_every_s` seconds (30 by default).

With `variants_per_reference = 0` (every variant, the setting in `[brand_defaults]`) a full
fetch is a few hundred to about 1,500 product pages per brand; `daily_page_cap` limits each brand's
requests per day separately, and if one brand reaches it, `watchsize update` the next day continues
where it stopped. Pages already fetched aren't
fetched again. To try one brand first: `watchsize update --brand omega --limit 20`.

## Upgrading an existing database

`watchsize init` applies any new migrations in `sql/` (it never drops data; only `--reset`
does). After a parser change, `watchsize reparse` re-reads the cached pages, no network, and
fills in whatever the new parsers extract: e.g. after the variant upgrade it adds bracelet,
clasp, dial and prices for every page already fetched.

## After each update

1. **Check how it went:** `watchsize status`. Per brand: references found, how many are men's,
   pages fetched / pending / skipped / problems; coverage per attribute; how recent runs ended.
   If a run hit the daily cap (`pending` > 0, outcome `daily_cap`), run `watchsize update` again
   tomorrow; it continues where it stopped.
2. **Look into problems** (`problems` > 0). `gone` = the page no longer exists; normal, the next
   variant of that reference is used. `error` = a page didn't parse, usually because the site
   changed its layout; the log names the URL. Fix the brand's parser in `src/watchsize/sources/`,
   then `watchsize reparse` re-reads the cached pages without fetching anything.
3. **Spot-check references you know:** `watchsize show 126300`, `watchsize show 210.30.42.20.01.001`.
4. **Settle conflicts** (rare with one page per reference): `watchsize review --mode conflicts`.
5. **Fill in what brands don't publish**, mostly Rolex thickness / lug-to-lug / lug width and
   Tudor lug-to-lug: `watchsize review --attributes thickness_mm,lug_to_lug_mm,lug_width_mm`
   walks through the men's references missing them. Values you enter (with an optional source
   note) are manual values that later runs never overwrite. One-off: `watchsize set 124060
   thickness_mm 12.7 --note "..."`.
6. **Check the men's boundary:** references with no diameter can't be classified:
   ```sql
   SELECT brand, ref, title FROM watchsize.reference_spec WHERE is_mens IS NULL;
   ```
   To move the cutoff, change `mens_min_diameter_mm` in `watchsize.toml` and run `watchsize resolve`
   (no re-fetch).
7. **Use the data:** query `watchsize.mens_spec` (per reference) or `watchsize.mens_variant_spec`
   (per variant, with bracelet, clasp, dial and price), or `watchsize export --out mens.csv`
   / `watchsize export --variants --out variants.csv`.

Ongoing: with the weekly job enabled (see *Scheduled updates*), each Sunday picks up newly
released references in a few minutes. Then it's just an occasional `watchsize status`, and
`watchsize review` when new references arrive without the dimensions a brand doesn't publish.

### Where the numbers live

`page_fetch` (every request, with the cached HTML) → `observation` (each value as one page
printed it: parsed value plus the raw text) → `reference_attribute` (one resolved value per
reference and attribute, its status, and your manual override) → views
`reference_attribute_effective` (overrides applied), `reference_spec` (one row per reference)
and **`mens_spec`** (men's only). Any number can be traced back to the page and text it came from.

Variant-level values (bracelet, clasp, dial) aren't resolved: they're simply what the variant's
latest page says (`variant_attribute_latest`), with the brand's wording kept in `strap_details`
/ `clasp_details` next to the normalised categories. Prices go to `variant_price`, one row per
price period (`first_seen` → `last_seen`; a new row when the price changes), and
`variant_current_price` shows the latest. Omega and Tudor pages also list their sibling
variants' prices, so many variants get a price before their own page is fetched
(`source = 'sibling'`). `variant_spec` / **`mens_variant_spec`** put it all in one row per variant;
`reference_spec` carries `price_usd_min` / `price_usd_max` across a reference's variants.

```sql
SELECT brand, ref, variant_ref, strap_type, strap_material, clasp_type, clasp_adjustment, price
FROM watchsize.mens_variant_spec WHERE brand = 'Rolex' ORDER BY price;
-- price history of one variant
SELECT price, first_seen, last_seen, source FROM watchsize.variant_price p
JOIN watchsize.variant v ON v.id = p.variant_id WHERE v.variant_ref = '126300-0001' ORDER BY first_seen;
```

## How it works

* **Discovery** reads each brand's sitemap or catalog pages and records every product page
  (a *variant*: one dial/strap version) under its case-level **reference**:

  | Brand | Variant code | Reference (what dimensions belong to) |
  |---|---|---|
  | Rolex | 126300-0001 | 126300 |
  | Omega | 210.30.42.20.01.001 | 210.30.42.20 (line, material, size, movement; dial and variant dropped) |
  | Tudor | 79360N-0024 | 79360N |
  | Longines | L3.809.4.93.9 | L3.809.4 (dial and strap dropped) |
  | Jaeger-LeCoultre | Q4142520 | Q4142520 (each reference is its own) |
  | Breitling | AB0137211B1P1 | AB0137211 (dial and strap codes dropped) |
  | Cartier | W2SA0033 | W2SA0033 (each reference is its own) |
  | Grand Seiko | SBGA465G | SBGA465 (the G is the global version; each reference is its own) |
  | IWC | IW371620 | IW3716 (dial and strap digits dropped) |
  | Vacheron Constantin | 4520V/210A-B483 | 4520V/210A (strap/bracelet version dropped) |
  | Patek Philippe | 5167A-001, 4962/200R-010 | 5167A, 4962/200R (version number dropped) |

* **Fetching** takes every variant page (`variants_per_reference = 0`), or N per reference if
  you set a number (1 = dimensions only, the quickest). If a page is gone, the next variant is
  used. `refresh_after_days = N` re-fetches pages older than N days on each update so price
  changes are picked up (0 = never; 30 or 90 is plenty — prices change maybe once a year).
  Every model is fetched regardless of gender.
* **Resolving**: `official` = every fetched page for the reference agrees; `conflict` = pages
  disagree (most common value used, others kept); `none` = the brand doesn't publish it.
  Manual values (`watchsize set`) always win and survive re-resolving.
* **Men's label** (`is_mens`), in this order: the brand's own label when it gives one (Rolex,
  Longines); not men's if the reference is in one of the brand's `womens_families`
  (Lady-Datejust, Ladymatic, Clair de Rose, Rendez-Vous, Cartier jewellery watches); otherwise
  case diameter ≥ `mens_min_diameter_mm` (36 mm by default, where Rolex itself draws the line),
  or for rectangular cases case length ≥ `mens_min_length_mm` (33 mm). Change any of these per
  brand in `watchsize.toml` and run `watchsize resolve` — no re-fetch needed, since every model
  is already in the database.

## Images

Image links come free with the product pages: fetch and `reparse` read them from the page (no
extra requests) into `variant_image`, one row per image with a `role` (`front`, `back`, `side`,
`wrist`, `lifestyle`, `detail`, `other`), its `position` on the page (the main front shot is 0) and
the brand's own `label`. Links ask for about 1200 px wherever the image server takes a size.

| Brand | Front shot | Also |
|---|---|---|
| Rolex | `upright-c` (800×1180 PNG) | upright with shadow; dial, bezel, lume close-ups; the presentation box |
| Omega | the main product PNG (1200×1200) | wrist preview; portrait shots (caseback, on the wrist, ...) |
| Tudor | `upright-cb-with-drop-shadow` (900×1200 PNG) | full bracelet, bracelet close-up; model-page gallery for some |
| Longines | the `-hero` PNG (1200×1200, ~2.5 MB) | the detailed-view gallery |
| Jaeger-LeCoultre | the slider's "Front" image (1700×1700 PNG) | back, side |
| Cartier | the slider's first image (1440×1440 JPEG) | the rest of the slider (angle not labelled: `other`) |

`watchsize images` downloads the main front shot of each variant that has no file yet, to
`data/images/<brand>/<variant>.<ext>`, recording path, size, width/height and SHA-256 on the row.
Same manners as page fetching (our own user agent, a 403/429/503 or a page instead of an image
stops that brand for the run), with its own `[images]` settings: a 3–5 s delay per image server
and a daily cap of 1,000 downloads per brand, separate from the page budget. The brands' image servers are
different hosts, so they're visited in turn; a full run of ~3,000 front shots takes a few days at
that cap. A failed download is tried again the next day. `--mens` for men's only, `--limit N` per brand.

```sql
SELECT s.brand, s.variant_ref, f.url, f.path
FROM watchsize.mens_variant_spec s JOIN watchsize.variant_front_image f USING (variant_id);
-- every image of one variant, as on its latest page
SELECT role, label, url FROM watchsize.variant_image_current i
JOIN watchsize.variant v ON v.id = i.variant_id WHERE v.variant_ref = '126300-0001' ORDER BY position;
```
`watchsize export --variants` includes `front_image_url` and `front_image_path`; `watchsize status`
counts links and files per brand. Links that drop off a page are deleted; a downloaded one is kept
with its file.

## Watch types

Each reference gets its types (`dive`, `chronograph`, `gmt`, `pilot`, `dress`; a dive chronograph
has two) when `watchsize resolve` runs, like the men's label. In this order:

1. **Collections named in `watchsize.toml`**: `type_families` per brand, e.g. Rolex
   `dive = ["submariner", "sea-dweller", "deepsea"]`, matched against the collection name and page
   URLs (`"/black-bay/"` is Tudor's Black Bay but not the Black Bay Chrono). The most reliable rule.
2. **What the pages say**: a chronograph or GMT / world-time function; for dive, 300 m+ water
   resistance, or a water-resistance rating that names the watch a diver ("300m / 1000ft diver's").
3. **The name**: "diver", "GMT", "world time", "pilot", "aviator" in the title or collection.
4. **Dress**: a thin case (≤ 9.5 mm) with ≤ 50 m water resistance and none of the above.
5. **`not_type_families`** keeps a type off collections the rules would give it (Breitling's Avenger
   has 300 m but is an aviation line; Patek's Aquanaut is thin but a sports watch).

Manual decisions win and survive re-resolving:

```sh
watchsize type 126610LN                 # its types, and why
watchsize type SBGA229 dive --note "200 m diver"
watchsize type 5227G no-dress           # keep a rule's type off
watchsize type SBGA229 --reset          # back to the rules alone
```

`reference_spec` / `variant_spec` (and the `mens_*` views, exports and the compare page's data)
have a `types` column; `reference_type` holds each type with its source (rule / manual) and reason;
`watchsize status` counts men's references per brand and type. Not caught by the rules: Grand
Seiko's 200 m divers (their pages say just "20 bar"); tag them by hand.

## Comparing sizes

`watchsize compare` opens local pages (http://127.0.0.1:8765, this machine only).

**The gallery** (`/`) shows every calibrated watch, each drawn to one shared scale (or "same size"):

* **Search** in brand, model, reference, dial, strap and type; every word must match, and commas
  separate alternatives ("submariner, seamaster, pelagos").
* **Brands** (several at once), **types** (dive, chronograph, GMT, pilot, dress; see *Watch types*)
  and a **case-size** range; each button shows how many watches it would give.
* **Picking two**: "+ Compare" on a card picks A, then B; the line above the results says what to do
  next, and your first pick stays while you search for the second. Once A is picked, "show … within
  1 mm from every brand" lists the same type at A's size from all brands, closest first. The tray
  at the bottom holds the pair.
* **Compare** opens the comparison over the gallery. "← Back to results", Esc or the browser's Back
  button return to the gallery as you left it; "Change" on A or B picks a replacement from the
  gallery and goes straight back to the comparison.
* Everything is in the URL (search, filters, pair, open comparison), so any view can be bookmarked.

The gallery uses 480 px thumbnails (`data/thumbs/`) that `watchsize calibrate` makes from the front
shots. **The comparison** (`/compare`, shown in the gallery or on its own) draws the two watches at
true scale:

* **Split**: the left half of A joined to the right half of B along the symmetry axis. Where a
  photo's centre is slightly off, ▲ / ▼ on the right edge (or the ↑ ↓ keys; Shift for 0.5 mm) nudge
  B up or down in 0.1 mm steps. The nudge is remembered for that watch, in the browser.
* **Side by side**: case centres on one line, over a 5 mm grid, with the diameters marked.
* **Outline**: one watch as the photo, the other as a traced outline over it.

On its own, `/compare` keeps the pair in the URL (`/compare#v=split&a=124060-0001&b=79000N-0001`).
At the top, a case-size range and brand buttons narrow the watches the pickers offer;
a screen-scale slider with a 50 mm bar sets the drawing to life size (hold a ruler to it); Light /
Dark / System at the bottom. Those settings are remembered in the browser.

That needs each photo's scale, which `watchsize calibrate` measures (`watchsize images` also runs it
on new downloads). The watch is the opaque part of the image; the strap at both ends gives the
symmetry axis, and the case half-width is axis to case edge on the side without the crown, after
filtering out narrow bumps like pushers. The case centre is where the silhouette best matches its
own mirror images (top/bottom over case and lugs; left/right over the bands above and below the
crown and pushers), which keeps flared lugs from pulling it off the dial's centre. Measured width ÷ published diameter (or width, for
rectangular cases) = px per mm. Rolex, JLC, Longines and Tudor turn out to shoot every watch at one
scale (Rolex 9.44 px/mm, all 1,468 within ±5%), which confirms the measuring; Omega and Cartier fit
each watch to the frame. A measurement is **doubtful** when the strap is as wide as the case
(double-wrap straps), the shot isn't mirror-symmetric (Cartier's Reflection bangles; IWC's older
models, whose galleries sometimes start with an angled or lifestyle shot), or a one-scale
brand's photo is more than 8% off its watches of similar size. The page marks those. Watches without
a published case size can't be calibrated (mostly Cartier jewellery and some JLC). After correcting
a diameter, `watchsize calibrate --redo`.

## Everyday commands

| command | what it does |
|---|---|
| `watchsize update` | discover new watches, fetch them, resolve. What the scheduled job runs |
| `watchsize status` | references, pages fetched/pending/skipped, coverage per attribute, recent runs |
| `watchsize show 126300` | everything for one reference |
| `watchsize review` | walk through men's references with missing values and type them in (e.g. Rolex thickness); `--attributes thickness_mm,lug_width_mm` to focus |
| `watchsize review --mode conflicts` | settle values where variant pages disagree |
| `watchsize set 126300 lug_width_mm 20 --note "measured"` | manual value; always wins |
| `watchsize unset 126300 lug_width_mm` | remove a manual value |
| `watchsize reparse` | re-run parsers over cached pages (no network), after a parser fix |
| `watchsize export --out mens.csv` | men's dataset (`--all` for everything) |
| `watchsize export --variants --out variants.csv` | one row per men's variant: bracelet, clasp, dial, price + dimensions, front image |
| `watchsize images` | download each variant's main front shot to `data/images/<brand>/` (`--mens`, `--limit N`) |
| `watchsize calibrate` | measure each new front shot's scale (`--redo` for all of them) |
| `watchsize type 126610LN [dive] [no-dress]` | show a reference's types and why, or decide them by hand |
| `watchsize compare` | local gallery to search, filter and pick watches, compared at true scale |

## Being a polite visitor

* With `respect_robots = true` (the default) robots.txt is read for every site: disallowed URLs
  are skipped and any Crawl-delay is respected (Rolex asks for 2 s, below the `min_delay_s` anyway).
* Per site: one request at a time with a jittered delay between requests and a longer break
  every so often; a daily cap per brand (all in `[fetch]` in `watchsize.toml`).
* Requests identify as `watchsize/0.2 (personal research project)`; change `user_agent` if
  you want to add a contact address.
* If a site answers 403/429/503 or a bot-protection page, that brand stops for the run and the
  others continue. Nothing tries to get around a block.
* Every page is cached gzipped under `data/raw/`, so parser fixes never need a re-fetch.

## Scheduled updates (launchd)

`launchd/com.watchsize.update.plist` runs `watchsize update` every Sunday at 02:17
(the Mac must be awake), using the pyenv environment's `watchsize`
(`~/.pyenv/versions/watchsize/bin/watchsize`). Run any command once by hand first so `logs/` exists.

```sh
cp launchd/com.watchsize.update.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.watchsize.update.plist
```

## Adding a brand

Add a parser in `src/watchsize/sources/` (see `base.py`: start URLs, listing parser,
product-URL recogniser, product parser, image links), register it in `sources/__init__.py`, add a
`[[brand]]` block to `watchsize.toml`, run `watchsize init`, and add a fixture + test.

## Schema (watchsize)

`brand` → `reference` (case-level, with `gender`, `is_mens`) ← `variant` (one product page) ·
`page_fetch` (every request + cache path) · `observation` (values per page) ·
`reference_attribute` (resolved values, status, manual overrides) · `attribute` (what's tracked,
units, tolerances, `level` reference/variant) · `variant_price` (price history) · `variant_image`
(image links, role, position; downloaded file and scale calibration for front shots) ·
`reference_type` (types, source, reason) and `reference_type_manual` · `scrape_run` ·
views `reference_spec` / **`mens_spec`** (per reference), `variant_spec` / **`mens_variant_spec`**
(per variant), `variant_current_price`, `variant_attribute_latest`, `variant_image_current`,
`variant_front_image`.

## Tests

```sh
pytest -q                                                               # parsers and value parsing
createdb watchsize_test
WATCHSIZE_TEST_DB=postgresql://localhost:5432/watchsize_test pytest -q  # + end-to-end with a fake HTTP client
```
The end-to-end test drops and recreates the `watchsize` schema in that database, so it
refuses to run unless the database name contains "test".
