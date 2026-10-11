"""End-to-end pipeline test against a real Postgres, with a fake browser serving fixture pages.

Runs only when WATCHSIZE_TEST_DB points at a database whose name contains 'test'
(it drops and recreates the watchsize schema there).
"""
import os
import re
from pathlib import Path

import psycopg
import pytest

from watchsize import db, pipeline
from watchsize.config import BrandConfig, Config
from watchsize.fetch import Blocked, Fetcher
from watchsize.resolve import resolve
from watchsize import review

FX = Path(__file__).parent / "fixtures"
TEST_DB = os.environ.get("WATCHSIZE_TEST_DB")
pytestmark = pytest.mark.skipif(not TEST_DB or "test" not in TEST_DB.rsplit("/", 1)[-1],
                                reason="set WATCHSIZE_TEST_DB to a *test* database to run")

LISTING = (FX / "listing_48940030.html").read_text()
CATALOG = (FX / "catalog_126300.html").read_text()


def listing(lid, dealer, diameter="41 mm", thickness="12.0 mm", location="United States of America, Miami"):
    h = LISTING.replace("48940030", str(lid)).replace("bondtimepieces", dealer)
    h = h.replace("41 mm", diameter).replace("12.0 mm", thickness)
    return h.replace("United States of America, New York, New York", location)


def search_page(ids):
    links = "".join(f'<a href="/rolex/x--id{i}.htm" class="wt-listing-item-link"><p>Rolex Datejust</p></a>' for i in ids)
    return f"<html><body><p>{len(ids)} listings</p>{links}</body></html>"


ROUTES = {
    # discovery
    r"/search/index\.htm\?.*models=45": (FX / "search_snippet.html").read_text(),
    r"/rolex/ref-126300\.htm": CATALOG,
    r"/rolex/ref-16234\.htm": CATALOG.replace("126300", "16234").replace("Datejust 41", "Datejust 36")
                                     .replace("41.0 x 48.0 mm", "36 mm")
                                     .replace("16234-0017, 16234-0013", "ref. 16234, 16234G, 16234J"),
    r"/rolex/ref-178240\.htm": CATALOG.replace("126300", "178240").replace("<td> Datejust </td>", "<td> Lady-Datejust </td>"),
    # sampling
    r"/search/index\.htm\?.*query=126300": search_page([1001, 1002, 1003, 1004, 1005, 1006, 1007]),
    r"--id1001\.htm": listing(1001, "dealer-a"),
    r"--id1002\.htm": listing(1002, "dealer-b", diameter="41 x 48 mm"),
    r"--id1003\.htm": listing(1003, "dealer-c", thickness="11.7 mm"),
    r"--id1004\.htm": listing(1004, "dealer-a"),                              # same dealer again
    r"--id1005\.htm": "<html><body>This listing is no longer available</body></html>",  # gone
    r"--id1006\.htm": listing(1006, "dealer-e", location="Germany, Berlin"),  # not US
    r"--id1007\.htm": listing(1007, "dealer-f", diameter="41 x 48 mm"),
    r"/search/index\.htm\?.*query=16234": search_page([2001]),
    r"--id2001\.htm": listing(2001, "dealer-a", diameter="36 mm", thickness="").replace(">\n         126300\n", ">\n         16234G\n"),
    r"challenge": (FX / "challenge.html").read_text(),
}


class FakePage:
    def __init__(self):
        self.requests = []

    def evaluate(self, js, url):
        self.requests.append(url)
        for pat, html in ROUTES.items():
            if re.search(pat, url):
                status = 403 if pat == "challenge" else 200
                return {"status": status, "url": url, "text": html}
        # Chrono24 redirects unknown reference pages to the brand index
        return {"status": 200, "url": "https://www.chrono24.com/rolex/index.htm", "text": "<html>index</html>"}


class FakeFetcher(Fetcher):
    def __enter__(self):
        self._page = FakePage()
        self.min_delay = self.max_delay = 0
        return self

    def __exit__(self, *a):
        pass


@pytest.fixture()
def env(tmp_path):
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS watchsize CASCADE")
    brand = BrandConfig(slug="rolex", name="Rolex", c24_slug="rolex", c24_manufacturer_id=221,
                        models=["Datejust"], seed_pages=[], search_model_ids=[45])
    cfg = Config(root=tmp_path, db_url=TEST_DB, cache_dir=tmp_path / "raw",
                 browser_profile=tmp_path / "profile", log_dir=tmp_path / "logs",
                 fetch={"daily_page_cap": 100, "long_pause_every": 1000},
                 sampling={"target_dealers": 4, "max_listing_fetches_per_ref": 10},
                 discovery={"search_pages_per_model": 1, "max_candidate_checks": 20}, brands=[brand])
    conn = db.connect(cfg)
    db.migrate(conn)
    db.sync_config(conn, cfg)
    yield cfg, conn, brand
    conn.close()


def test_full_pipeline(env):
    cfg, conn, brand = env
    run = db.start_run(conn, "test", {})
    stats = pipeline.Stats()
    with FakeFetcher(cfg, conn, run, log=lambda m: None) as fx:
        pipeline.discover(cfg, conn, fx, brand, stats, pages=1, max_checks=20, seeds=False)
        refs_ = {r["ref"]: r for r in conn.execute("SELECT * FROM reference")}
        assert set(refs_) == {"126300", "16234"}
        assert refs_["126300"]["catalog_title"] == "Rolex Datejust 41 126300"
        cand = {r["candidate"]: r["status"] for r in conn.execute("SELECT * FROM ref_candidate")}
        assert cand["178240"] == "out_of_scope" and cand["6917"] == "invalid" and cand["126331"] == "invalid"
        aliases = {r["alias"] for r in conn.execute("SELECT alias FROM reference_alias")}
        assert "126300-0001" in aliases

        pipeline.sample(cfg, conn, fx, brand, stats)
        # Never asked for suffixed refs (those trip Cloudflare)
        assert not any(re.search(r"ref-\d+-\d{4}", u) for u in fx._page.requests)

    st = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM listing")}
    assert st[1005] == "gone" and st[1006] == "skipped" and st[1001] == "fetched"
    # stopped once 4 distinct US dealers reported (a, b, c, f) -- all 7 were needed to get there
    dealers = conn.execute(
        "SELECT count(DISTINCT dealer_id) AS n FROM observation o JOIN reference r ON r.id=o.reference_id "
        "WHERE r.ref='126300' AND source='listing'").fetchone()["n"]
    assert dealers == 4
    # 16234G listing mapped to 16234 via catalog alias
    assert conn.execute("SELECT r.ref FROM listing l JOIN reference r ON r.id=l.reference_id WHERE l.id=2001"
                        ).fetchone()["ref"] == "16234"

    resolve(conn)
    rid = review.ref_id(conn, db.brand_id(conn, "rolex"), "126300")
    ra = {r["attribute"]: r for r in conn.execute("SELECT * FROM reference_attribute WHERE reference_id=%s", (rid,))}
    assert ra["case_diameter_mm"]["status"] == "confirmed" and float(ra["case_diameter_mm"]["value_num"]) == 41
    assert ra["thickness_mm"]["status"] == "confirmed" and float(ra["thickness_mm"]["value_num"]) == 12.0
    assert ra["thickness_mm"]["n_dealers"] == 4 and ra["thickness_mm"]["n_agree"] == 3
    assert ra["lug_to_lug_mm"]["status"] == "probable" and float(ra["lug_to_lug_mm"]["value_num"]) == 48
    assert ra["lug_to_lug_mm"]["catalog_match"] is True
    assert ra["power_reserve_h"]["status"] == "confirmed" and float(ra["power_reserve_h"]["value_num"]) == 70
    assert ra["lug_width_mm"]["status"] == "none"

    # manual value wins, shows in the wide view, and survives a re-resolve
    review.set_override(conn, rid, "lug_width_mm", "21", "rolex.com")
    resolve(conn)
    spec = conn.execute("SELECT * FROM reference_spec WHERE ref='126300'").fetchone()
    assert float(spec["lug_width_mm"]) == 21 and float(spec["thickness_mm"]) == 12.0
    assert float(spec["water_resistance_m"]) == 100 and spec["caliber"] == "3235"
    shown = review.show(conn, rid)
    assert "override (rolex.com)" in shown and "11.7×1" in shown

    # offline re-parse reproduces the same observations
    before = conn.execute("SELECT count(*) AS n FROM observation").fetchone()["n"]
    s2 = pipeline.Stats()
    pipeline.reparse_catalog(cfg, conn, brand, s2)
    pipeline.reparse_listings(cfg, conn, brand, s2)
    assert conn.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == before


def test_challenge_stops_run(env):
    cfg, conn, brand = env
    run = db.start_run(conn, "test", {})
    with FakeFetcher(cfg, conn, run, log=lambda m: None) as fx:
        fx.get("/rolex/ref-126300.htm", "catalog")
        with pytest.raises(Blocked):
            fx.get("/challenge", "catalog")
    outcomes = [r["outcome"] for r in conn.execute("SELECT outcome FROM page_fetch ORDER BY id")]
    assert outcomes == ["ok", "challenge"]


def test_daily_cap(env):
    cfg, conn, brand = env
    cfg.fetch["daily_page_cap"] = 2
    run = db.start_run(conn, "test", {})
    from watchsize.fetch import DailyCapReached
    with FakeFetcher(cfg, conn, run, log=lambda m: None) as fx:
        fx.get("/rolex/ref-126300.htm", "catalog")
        fx.get("/rolex/ref-126300.htm", "catalog")
        with pytest.raises(DailyCapReached):
            fx.get("/rolex/ref-126300.htm", "catalog")
