# watchsize

Reference-level wristwatch specifications (case diameter, lug-to-lug, thickness, water
resistance, power reserve, caliber, …) built by reading the spec tables of **US dealer
listings on Chrono24** and taking the value most dealers agree on. Data lives in the
`watchsize` schema of the `projects` Postgres database.

Pilot scope: Rolex Datejust family (see `watchsize.toml`).

## Setup (once)

Needs Python 3.11+.

```sh
cd ~/dev/watchsize
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
playwright install chromium    # one-time download of the headless browser
watchsize init                 # creates the watchsize schema, syncs brands/models from watchsize.toml
pytest -q                      # unit tests (integration tests need WATCHSIZE_TEST_DB, see below)
```

## First run

```sh
watchsize probe                # 3 requests: check Chrono24 answers this machine
watchsize discover             # find Datejust references (~60–120 requests)
watchsize status
watchsize sample --max-refs 10 # fetch listings for 10 references first and look at the results
watchsize show 126300
watchsize sample               # then the rest; stops at the daily cap and continues next run
```

## Everyday commands

| command | what it does |
|---|---|
| `watchsize update` | discover + sample + resolve. This is what the scheduled job runs |
| `watchsize status` | counts, coverage per attribute, recent runs and how they ended |
| `watchsize show 126300` | every attribute for one reference, with competing values |
| `watchsize review` | step through `disputed` values (`--status disputed,single`) |
| `watchsize set 126300 lug_width_mm 21 --note "rolex.com"` | manual value; always wins |
| `watchsize unset 126300 lug_width_mm` | remove a manual value |
| `watchsize reparse` | re-run parsers over cached HTML (no network), after parser changes |
| `watchsize export --out specs.csv` | the `reference_spec` view as CSV |

## How values are decided

* Each **dealer** gets one vote per reference and attribute, so a dealer with five
  copies of the same watch can't outvote everyone else.
* Numbers agree within a tolerance (diameter 0.3 mm, thickness 0.15 mm, …; see the
  `attribute` table).
* `confirmed` = at least 3 agreeing dealers and ≥70% agreement; `probable` = 2 and ≥60%;
  `single` = only one dealer; `disputed` = otherwise; `catalog_only` = no dealer data,
  so Chrono24's catalog value is used.
* Chrono24's own catalog value is stored as `catalog_value` / `catalog_match` but **does
  not vote**. Dealer forms appear to be pre-filled from it, so agreement with it
  isn't independent evidence.
* `override_*` (from `set` / `review`) always wins.

Known gaps: Chrono24 has no lug-width field (`lug_width_mm` stays empty unless you `set`
it); thickness is filled in on only about a third of listings; lug-to-lug only appears when
the dealer uses the "41 x 48 mm" diameter format.

## Being a polite, low-volume visitor

* One request every 8–18 s with jitter, plus a 1–3 min break every 40 requests.
* Hard cap of 400 requests per calendar day across all runs (`daily_page_cap`).
* Headless Chromium via Playwright (as in the chrono24-scraper prices app): one hidden
  browser per run, `page.goto()` per page, HTML from `page.content()`.
* **If Chrono24 serves a challenge page or a 403/429, the run stops immediately**
  (`stop_reason = 'challenge'`). Don't retry right away; leave it for several hours or
  until the next day. The scraper never tries to solve or bypass a challenge.
* Never requests dial-suffixed reference URLs such as `ref-126300-0001.htm`. Those return
  a Cloudflare challenge.
* Every page is cached gzipped under `data/raw/`, so parser fixes never need a re-fetch.

Note that Chrono24's terms of use restrict automated access. Keeping volume low
reduces the chance of being blocked but doesn't change that.

## Adding brands or models

Edit `watchsize.toml`: add model names (as shown on Chrono24 reference pages, e.g. the
"Model" row on `chrono24.com/rolex/ref-126300.htm`) to `models`, add seed pages and
search model ids, then run `watchsize init` to sync. A new brand also needs a
reference normalizer in `src/watchsize/refs.py`. Otherwise generic cleanup is used.

## Scheduled updates (launchd)

`launchd/com.watchsize.update.plist` runs `watchsize update` every Sunday at 02:17.
The Mac must be awake.

```sh
cp launchd/com.watchsize.update.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.watchsize.update.plist
# logs: ~/dev/watchsize/logs/
```

## Schema (watchsize)

`brand` → `model` → `reference` (case-level ref, e.g. 126300) ← `reference_alias`
(126300-0001 …) · `ref_candidate` (numbers seen, awaiting a catalog check) ·
`listing` → `dealer` · `page_fetch` (every request + cache path) · `observation` (raw
values per page) · `reference_attribute` (resolved values, status, overrides) ·
views `reference_attribute_effective` and **`reference_spec`** (one row per reference).

## Tests

```sh
pytest -q                                                             # parsers, normalizer, resolver
createdb watchsize_test
WATCHSIZE_TEST_DB=postgresql://localhost:5432/watchsize_test pytest -q  # + end-to-end with a fake HTTP client
```
The integration test drops and recreates the `watchsize` schema, so it refuses to run
unless the database name contains "test".
