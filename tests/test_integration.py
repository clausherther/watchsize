"""End-to-end: discovery -> fetch -> resolve against a real Postgres, with a fake HTTP client
serving the fixture pages. Runs only when WATCHSIZE_TEST_DB names a database containing 'test'
(it drops and recreates the watchsize schema there)."""
import os
from pathlib import Path

import psycopg
import pytest

from watchsize import db, pipeline, review
from watchsize.config import BrandConfig, Config
from watchsize.fetch import DailyCapReached, Fetcher
from watchsize.resolve import resolve

FX = Path(__file__).parent / "fixtures"
TEST_DB = os.environ.get("WATCHSIZE_TEST_DB")
pytestmark = pytest.mark.skipif(not TEST_DB or "test" not in TEST_DB.rsplit("/", 1)[-1].split("?")[0],
                                reason="set WATCHSIZE_TEST_DB to a *test* database to run")

R, O, T, L = ("https://www.rolex.com", "https://www.omegawatches.com",
              "https://www.tudorwatch.com", "https://www.longines.com")
OMEGA_DIVER = O + "/en-us/watch-omega-seamaster-diver-300m-co-axial-master-chronometer-42-mm-"

ROUTES = {
    R + "/robots.txt": "User-agent: *\nCrawl-delay: 2\nDisallow: /content/rolex/\n",
    R + "/api/sm/en-us/sitemap.xml": "rolex_sitemap.xml",
    R + "/en-us/watches/datejust/m126300-0001": "rolex_m126300-0001.html",
    R + "/en-us/watches/datejust/m278240-0001": "rolex_m278240-0001.html",
    O + "/robots.txt": "User-agent: *\nDisallow: /en-us/watches/de-ville/ladymatic/\n",
    O + "/en-us/watches": "omega_watches.html",
    O + "/en-us/watches/seamaster/diver-300-m/catalog": "omega_catalog_p1.html",
    O + "/en-us/watches/seamaster/diver-300-m/catalog?p=2": "omega_catalog_p2.html",
    OMEGA_DIVER + "21030422001001": "omega_21030422001001.html",
    T + "/sitemap_en.xml": "tudor_sitemap.xml",
    T + "/en/watches/black-bay-58": "tudor_collection.html",
    T + "/en/watch-family/daring-watches/m79360n-0024": "tudor_m79360n-0024.html",
    T + "/en/watches/tudor-northflag/m9140g1a0u-0001": "tudor_m9140g1a0u-0001.html",
    L + "/en-us/sitemap/products.xml": "longines_sitemap.xml",
    L + "/en-us/p/watch-longines-spirit-pilot-l3-809-4-93-9": "longines_l3-809-4-93-9.html",
    L + "/en-us/p/watch-longines-dolcevita-l5-255-4-71-6": "longines_l5-255-4-71-6.html",
}


class FakeFetcher(Fetcher):
    """Real Fetcher logic (robots, budget, cache, block detection) over canned pages."""
    blocked_hosts = ()

    def _open(self):
        self.requests = []
        self.min_delay = self.max_delay = 0

    def _pace(self, min_delay):
        self.paced_with = getattr(self, "paced_with", []) + [min_delay]

    def _request(self, url):
        self.requests.append(url)
        if any(h in url for h in self.blocked_hosts):
            return 403, url, "<html><title>Access Denied</title>errors.edgesuite.net</html>"
        body = ROUTES.get(url)
        if body is None:
            return 404, url, "<html>not found</html>"
        if body.endswith((".html", ".xml")):
            body = (FX / body).read_text()
        return 200, url, body


def brands():
    return [
        BrandConfig(slug="rolex", name="Rolex", skip_families=["lady-datejust"]),
        BrandConfig(slug="omega", name="Omega", skip_families=["ladymatic", "tresor"]),
        BrandConfig(slug="tudor", name="Tudor", skip_families=["clair-de-rose"]),
        BrandConfig(slug="longines", name="Longines"),
    ]


@pytest.fixture()
def env(tmp_path):
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS watchsize CASCADE")
    cfg = Config(root=tmp_path, db_url=TEST_DB, cache_dir=tmp_path / "raw", log_dir=tmp_path / "logs",
                 fetch={"daily_page_cap": 200, "long_pause_every": 1000}, brands=brands())
    conn = db.connect(cfg)
    db.migrate(conn)
    db.sync_config(conn, cfg)
    yield cfg, conn
    conn.close()


def run(cfg, conn, fetcher_cls=FakeFetcher, **kw):
    run_id = db.start_run(conn, "test", {})
    stats = pipeline.Stats()
    with fetcher_cls(cfg, conn, run_id, log=lambda m: None) as fx:
        blocked = pipeline.run_brands(cfg, conn, fx, cfg.brands, stats, lambda m: None,
                                      do_discover=True, do_fetch=True, **kw)
    resolve(conn, {b.slug: b.mens_min_diameter_mm for b in cfg.brands})
    return fx, stats, blocked


def variants(conn):
    return {r["variant_ref"]: (r["status"], r["skip_reason"]) for r in
            conn.execute("SELECT variant_ref, status, skip_reason FROM variant")}


def test_end_to_end(env):
    cfg, conn = env
    fx, stats, blocked = run(cfg, conn)
    assert blocked == []
    v = variants(conn)

    # Rolex: one page per case reference, women's family never fetched, missing page -> gone
    assert v["126300-0001"][0] == "fetched" and v["126300-0002"][0] == "new"
    assert v["279135RBR-0001"] == ("skipped", "family lady-datejust")
    assert v["124060-0001"][0] == "gone"
    # Omega: robots.txt-disallowed catalog never requested; 34 mm skipped before fetching
    assert not any("ladymatic" in u for u in fx.requests)
    assert v["220.10.34.20.09.001"] == ("skipped", "34 mm < 36 mm")
    assert v["210.30.42.20.01.001"][0] == "fetched" and v["210.30.42.20.03.001"][0] == "new"
    assert v["210.32.42.20.01.001"][0] == "gone"          # from catalog page 2, page missing
    # Tudor: sibling found via a product page got fetched in the same run
    assert v["9140G1A0U-0001"][0] == "fetched"
    assert v["35200-0001"] == ("skipped", "family clair-de-rose")
    # Longines: one per case group; first variant's page missing -> falls back to the next one
    assert v["L3.809.4.93.6"][0] == "gone" and v["L3.809.4.93.9"][0] == "fetched"
    # Rolex robots Crawl-delay honoured
    assert 2.0 in fx.paced_with

    spec = {(r["brand"], r["ref"]): r for r in conn.execute("SELECT * FROM reference_spec")}
    dj = spec[("Rolex", "126300")]
    assert dj["is_mens"] is True and float(dj["case_diameter_mm"]) == 41 and dj["thickness_mm"] is None
    assert float(dj["power_reserve_h"]) == 70 and dj["caliber"] == "3235"
    assert spec[("Rolex", "278240")]["is_mens"] is False          # Rolex says Intermediate
    om = spec[("Omega", "210.30.42.20")]
    assert om["is_mens"] is True and float(om["lug_to_lug_mm"]) == 49.9 and float(om["lug_width_mm"]) == 20
    assert om["title"].startswith("Diver 300M")
    assert spec[("Tudor", "79360N")]["is_mens"] is True and float(spec[("Tudor", "79360N")]["thickness_mm"]) == 14.4
    lo = spec[("Longines", "L3.809.4")]
    assert lo["is_mens"] is True and float(lo["lug_width_mm"]) == 20 and float(lo["water_resistance_m"]) == 100
    assert spec[("Longines", "L5.255.4")]["is_mens"] is False     # Longines says Woman
    mens = {(r["brand"], r["ref"]) for r in conn.execute("SELECT brand, ref FROM mens_spec")}
    assert mens == {("Rolex", "126300"), ("Omega", "210.30.42.20"), ("Tudor", "79360N"),
                    ("Tudor", "9140G1A0U"), ("Longines", "L3.809.4")}
    # never fetched because the men's pre-filter skipped them -> not men's (rather than unknown)
    assert spec[("Rolex", "279135RBR")]["is_mens"] is False
    assert spec[("Omega", "220.10.34.20")]["is_mens"] is False
    assert spec[("Tudor", "35200")]["is_mens"] is False
    # pages that simply went missing stay unknown
    assert spec[("Rolex", "124060")]["is_mens"] is None

    # manual values win and survive re-resolving; lookups work by variant code too
    rid = review.ref_id(conn, pipeline.brand_id(conn, "rolex"), "m126300-0001")
    review.set_override(conn, rid, "thickness_mm", "11.7", "measured")
    resolve(conn)
    assert float(conn.execute("SELECT thickness_mm FROM mens_spec WHERE ref='126300'").fetchone()["thickness_mm"]) == 11.7
    assert "manual (measured)" in review.show(conn, rid)

    # a second run fetches nothing new
    fx2, _, _ = run(cfg, conn)
    assert not any("/m126300-0001" in u or "21030422001001" in u for u in fx2.requests)

    # re-parsing cached pages reproduces the same observations
    before = conn.execute("SELECT count(*) AS n FROM observation").fetchone()["n"]
    for b in cfg.brands:
        pipeline.reparse(cfg, conn, b, pipeline.Stats())
    assert conn.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == before


def test_conflict_between_variant_pages(env):
    cfg, conn = env
    for b in cfg.brands:
        b.variants_per_reference = 2 if b.slug == "omega" else 1
    ROUTES[OMEGA_DIVER + "21030422003001"] = "omega_21030422003001.html"
    try:
        run(cfg, conn)
    finally:
        del ROUTES[OMEGA_DIVER + "21030422003001"]
    ra = conn.execute(
        """SELECT ra.* FROM reference_attribute ra JOIN reference r ON r.id = ra.reference_id
           WHERE r.ref = '210.30.42.20' AND ra.attribute = 'thickness_mm'""").fetchone()
    assert ra["status"] == "conflict" and ra["n_pages"] == 2 and ra["n_agree"] == 1
    assert {c["value"] for c in ra["candidates"]} == {13.56, 13.6}
    other = conn.execute(
        """SELECT ra.status FROM reference_attribute ra JOIN reference r ON r.id = ra.reference_id
           WHERE r.ref = '210.30.42.20' AND ra.attribute = 'lug_width_mm'""").fetchone()
    assert other["status"] == "official"


def test_blocked_brand_is_skipped_others_continue(env):
    cfg, conn = env

    class Blocking(FakeFetcher):
        blocked_hosts = ("tudorwatch.com",)

    fx, stats, blocked = run(cfg, conn, fetcher_cls=Blocking)
    assert blocked == ["tudor"]
    assert conn.execute("SELECT count(*) AS n FROM page_fetch WHERE outcome='blocked'").fetchone()["n"] == 1
    assert variants(conn)["L3.809.4.93.9"][0] == "fetched"       # brands after Tudor still ran


def test_daily_cap(env):
    cfg, conn = env
    cfg.fetch["daily_page_cap"] = 3
    run_id = db.start_run(conn, "test", {})
    with FakeFetcher(cfg, conn, run_id, log=lambda m: None) as fx:
        fx.get(R + "/api/sm/en-us/sitemap.xml", "sitemap")         # robots + sitemap = 2
        fx.get(R + "/en-us/watches/datejust/m126300-0001", "product")
        with pytest.raises(DailyCapReached):
            fx.get(R + "/en-us/watches/datejust/m278240-0001", "product")


def test_parallel_one_worker_per_site(env):
    """All brands at once: same results as sequential, never two requests to one site at a time."""
    import threading
    import time as _time
    cfg, conn = env
    active, peak, lock = {}, {}, threading.Lock()

    class Slow(FakeFetcher):
        def _request(self, url):
            host = url.split("/")[2]
            with lock:
                active[host] = active.get(host, 0) + 1
                peak[host] = max(peak.get(host, 0), active[host])
                peak["_all"] = max(peak.get("_all", 0), sum(active.values()))
            _time.sleep(0.02)
            try:
                return super()._request(url)
            finally:
                with lock:
                    active[host] -= 1

    run_id = db.start_run(conn, "test", {})
    stats = pipeline.Stats()
    outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, stats, lambda m: None,
                                     do_discover=True, do_fetch=True, make_fetcher=Slow)
    resolve(conn, {b.slug: b.mens_min_diameter_mm for b in cfg.brands})
    assert outcomes == {"rolex": "done", "omega": "done", "tudor": "done", "longines": "done"}
    assert all(n == 1 for h, n in peak.items() if h != "_all")     # one request at a time per site
    assert peak["_all"] > 1                                         # ...but sites in parallel
    mens = {(r["brand"], r["ref"]) for r in conn.execute("SELECT brand, ref FROM mens_spec")}
    assert mens == {("Rolex", "126300"), ("Omega", "210.30.42.20"), ("Tudor", "79360N"),
                    ("Tudor", "9140G1A0U"), ("Longines", "L3.809.4")}
    assert stats.counts["omega_products"] == 1 and stats.counts["tudor_products"] == 2


def test_parallel_block_and_cap_are_per_brand(env):
    cfg, conn = env

    class Blocking(FakeFetcher):
        blocked_hosts = ("omegawatches.com",)

    run_id = db.start_run(conn, "test", {})
    outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, pipeline.Stats(), lambda m: None,
                                     do_discover=True, do_fetch=True, make_fetcher=Blocking)
    assert outcomes["omega"] == "blocked"
    assert {outcomes[b] for b in ("rolex", "tudor", "longines")} == {"done"}

    cfg.fetch["daily_page_cap"] = conn.execute("SELECT count(*) AS n FROM page_fetch").fetchone()["n"]
    for b in cfg.brands:
        b.variants_per_reference = 2                                # create more work
    run_id = db.start_run(conn, "test", {})
    outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, pipeline.Stats(), lambda m: None,
                                     do_discover=False, do_fetch=True, make_fetcher=FakeFetcher)
    assert "daily_cap" in outcomes.values()
