# watchsize

Reference-level wristwatch specifications, read from the brands' **official websites**:
case diameter, thickness, lug-to-lug, lug width, weight, water resistance, power reserve,
caliber, movement, materials. Stored in the `watchsize` schema of the `projects` Postgres
database. The view **`mens_spec`** is the men's-watch dataset.

| Brand | Source | Dimensions published | Men's filter |
|---|---|---|---|
| Rolex | rolex.com (sitemap) | diameter only (no thickness, lug-to-lug, lug width) | Rolex's own label: "Man" |
| Omega | omegawatches.com (catalog pages) | diameter, thickness, lug-to-lug, lug width, weight | diameter ≥ 36 mm |
| Tudor | tudorwatch.com (sitemap + collection pages) | diameter, thickness, lug width | diameter ≥ 36 mm |
| Longines | longines.com (sitemap) | diameter, thickness, lug-to-lug, lug width, weight | Longines' label if set, else ≥ 36 mm |
| Jaeger-LeCoultre | jaeger-lecoultre.com (US sitemap, includes discontinued) | diameter or width × length (Reverso: length = lug-to-lug), thickness | ≥ 36 mm, or length ≥ 33 mm for rectangular |
| Breitling | breitling.com (US sitemap) | diameter, thickness, lug width | ≥ 36 mm |
| Cartier | cartier.com (UK sitemap; no US one) | diameter or width × length, thickness | ≥ 36 mm, or length ≥ 33 mm for rectangular |

Rectangular cases (Reverso, Santos, Tank) have no diameter; they get `case_width_mm` and
`case_length_mm` instead, and count as men's by length (`mens_min_length_mm`, 33 by default).
JLC also lists discontinued ("out of collection") references; they're kept, with
`discontinued = true` in the views.

**Not included:** Blancpain (Akamai "Access Denied" to automated requests, even a normal
browser on its watch finder) and TAG Heuer (Akamai bot challenge on product pages).
**Cartier** refused plain HTTP clients when tested from Anthropic's network; `watchsize probe`
shows whether it works from yours. If it's blocked, set `enabled = false` in its `[[brand]]` block.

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

The four brands run **in parallel, one worker per site**: each site still gets one request at
a time with the usual 4–8 s pause, so it's no harder on any site, but the run takes about as
long as the biggest brand instead of all four added up (roughly 25–40 minutes for the first
full run). `--sequential` runs them one after another instead; `parallel_brands = false` in
`watchsize.toml` makes that the default. Ctrl-C stops all workers after their current request.

In a terminal, each brand gets a live progress bar (status, pages done/total, time left), with
log messages scrolling above the bars. `--plain` gives plain log lines instead, which is also
what you get automatically when output isn't a terminal (e.g. the launchd job): a one-line
summary every `progress_every_s` seconds (30 by default).

The first full `update` is roughly 600–900 requests. With the default 600/day cap (shared by
all workers) it finishes on the second day; run `watchsize update` again and it continues where
it left off. To try one brand first: `watchsize update --brand omega --limit 20`.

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
7. **Use the data:** query `watchsize.mens_spec`, or `watchsize export --out mens.csv`.

Ongoing: with the weekly job enabled (see *Scheduled updates*), each Sunday picks up newly
released references in a few minutes. Then it's just an occasional `watchsize status`, and
`watchsize review` when new references arrive without the dimensions a brand doesn't publish.

### Where the numbers live

`page_fetch` (every request, with the cached HTML) → `observation` (each value as one page
printed it: parsed value plus the raw text) → `reference_attribute` (one resolved value per
reference and attribute, its status, and your manual override) → views
`reference_attribute_effective` (overrides applied), `reference_spec` (one row per reference)
and **`mens_spec`** (men's only). Any number can be traced back to the page and text it came from.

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

* **Fetching** takes one product page per reference (`variants_per_reference` in the config
  if you want more as a cross-check). If that page is gone, the next variant is used.
  Women's-only collections and, for Omega, case sizes under the cutoff (readable from the
  reference) are skipped *before* fetching to save requests.
* **Resolving**: `official` = every fetched page for the reference agrees; `conflict` = pages
  disagree (most common value used, others kept); `none` = the brand doesn't publish it.
  Manual values (`watchsize set`) always win and survive re-resolving.
* **Men's**: the brand's own label when it gives one; otherwise case diameter ≥
  `mens_min_diameter_mm` (36 mm by default, where Rolex itself draws the line), or for
  rectangular cases case length ≥ `mens_min_length_mm` (33 mm). Change either per brand in
  `watchsize.toml` and run `watchsize resolve`.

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

## Being a polite visitor

* robots.txt is read for every site and honoured: disallowed URLs are skipped and any
  Crawl-delay is respected (Rolex asks for 2 s).
* Per site: one request at a time, 4–8 s jittered delay between requests, a 30–90 s break
  every 50. At most 600 requests per day across all brands (`[fetch]` in `watchsize.toml`).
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
product-URL recogniser, product parser), register it in `sources/__init__.py`, add a
`[[brand]]` block to `watchsize.toml`, run `watchsize init`, and add a fixture + test.

## Schema (watchsize)

`brand` → `reference` (case-level, with `gender`, `is_mens`) ← `variant` (one product page) ·
`page_fetch` (every request + cache path) · `observation` (values per page) ·
`reference_attribute` (resolved values, status, manual overrides) · `attribute` (what's tracked,
units, tolerances) · `scrape_run` · views `reference_spec` (all) and **`mens_spec`**.

## Tests

```sh
pytest -q                                                               # parsers and value parsing
createdb watchsize_test
WATCHSIZE_TEST_DB=postgresql://localhost:5432/watchsize_test pytest -q  # + end-to-end with a fake HTTP client
```
The end-to-end test drops and recreates the `watchsize` schema in that database, so it
refuses to run unless the database name contains "test".
