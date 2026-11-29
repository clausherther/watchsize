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
    T + "/en/watches/clair-de-rose/m35200-0001": "tudor_m35200-0001.html",
    L + "/en-us/sitemap/products.xml": "longines_sitemap_e2e.xml",       # the three-watch sitemap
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
        BrandConfig(slug="rolex", name="Rolex", womens_families=["lady-datejust"]),
        BrandConfig(slug="omega", name="Omega", womens_families=["ladymatic", "tresor"]),
        BrandConfig(slug="tudor", name="Tudor", womens_families=["clair-de-rose"]),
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
    resolve(conn, {b.slug: (b.mens_min_diameter_mm, b.mens_min_length_mm, b.womens_families) for b in cfg.brands})
    return fx, stats, blocked


def variants(conn):
    return {r["variant_ref"]: (r["status"], r["skip_reason"]) for r in
            conn.execute("SELECT variant_ref, status, skip_reason FROM variant")}


def test_end_to_end(env):
    cfg, conn = env
    fx, stats, blocked = run(cfg, conn)
    assert blocked == []
    v = variants(conn)

    # Rolex: one page per case reference, missing page -> gone. Women's models are fetched too
    # (this one's page just isn't in the fake site)
    assert v["126300-0001"][0] == "fetched" and v["126300-0002"][0] == "new"
    assert v["279135RBR-0001"][0] == "gone"
    assert not any(st == "skipped" for st, _ in v.values())
    assert v["124060-0001"][0] == "gone"
    # Omega: robots.txt-disallowed catalog never requested; 34 mm models requested like the rest
    assert not any("ladymatic" in u for u in fx.requests)
    assert any("22010342009001" in u for u in fx.requests)
    assert v["210.30.42.20.01.001"][0] == "fetched" and v["210.30.42.20.03.001"][0] == "new"
    assert v["210.32.42.20.01.001"][0] == "gone"          # from catalog page 2, page missing
    # Tudor: sibling found via a product page got fetched in the same run
    assert v["9140G1A0U-0001"][0] == "fetched"
    assert v["35200-0001"][0] == "fetched"                       # women's family: fetched, labelled below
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
    # womens_families: not men's whatever the size, with or without a page; the data is there too
    assert spec[("Rolex", "279135RBR")]["is_mens"] is False
    assert spec[("Tudor", "35200")]["is_mens"] is False and spec[("Tudor", "35200")]["case_diameter_mm"] is not None
    assert ("Tudor", "35200") not in mens
    # pages that went missing and no family rule: unknown
    assert spec[("Omega", "220.10.34.20")]["is_mens"] is None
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
    """The cap counts each brand's requests separately: Rolex at its cap doesn't stop Omega."""
    cfg, conn = env
    cfg.fetch["daily_page_cap"] = 3
    run_id = db.start_run(conn, "test", {})
    with FakeFetcher(cfg, conn, run_id, log=lambda m: None) as fx:
        fx.for_brand("rolex")
        fx.get(R + "/api/sm/en-us/sitemap.xml", "sitemap")         # robots + sitemap = 2
        fx.get(R + "/en-us/watches/datejust/m126300-0001", "product")
        with pytest.raises(DailyCapReached):
            fx.get(R + "/en-us/watches/datejust/m278240-0001", "product")
        fx.for_brand("omega")
        assert fx.get(O + "/en-us/watches", "listing").outcome == "ok"
    per_brand = {r["slug"]: r["n"] for r in conn.execute(
        "SELECT b.slug, count(*) AS n FROM page_fetch f JOIN brand b ON b.id = f.brand_id GROUP BY b.slug")}
    assert per_brand == {"rolex": 3, "omega": 2}                    # robots.txt counts too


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
    resolve(conn, {b.slug: (b.mens_min_diameter_mm, b.mens_min_length_mm, b.womens_families) for b in cfg.brands})
    assert outcomes == {"rolex": "done", "omega": "done", "tudor": "done", "longines": "done"}
    assert all(n == 1 for h, n in peak.items() if h != "_all")     # one request at a time per site
    assert peak["_all"] > 1                                         # ...but sites in parallel
    mens = {(r["brand"], r["ref"]) for r in conn.execute("SELECT brand, ref FROM mens_spec")}
    assert mens == {("Rolex", "126300"), ("Omega", "210.30.42.20"), ("Tudor", "79360N"),
                    ("Tudor", "9140G1A0U"), ("Longines", "L3.809.4")}
    assert stats.counts["omega_products"] == 1 and stats.counts["tudor_products"] == 3   # incl. the women's Clair de Rose


def test_parallel_block_and_cap_are_per_brand(env):
    cfg, conn = env

    class Blocking(FakeFetcher):
        blocked_hosts = ("omegawatches.com",)

    run_id = db.start_run(conn, "test", {})
    outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, pipeline.Stats(), lambda m: None,
                                     do_discover=True, do_fetch=True, make_fetcher=Blocking)
    assert outcomes["omega"] == "blocked"
    assert {outcomes[b] for b in ("rolex", "tudor", "longines")} == {"done"}

    # cap = what Rolex has used so far: Rolex stops, a brand that used less carries on
    used = {r["slug"]: r["n"] for r in conn.execute(
        "SELECT b.slug, count(*) AS n FROM page_fetch f JOIN brand b ON b.id = f.brand_id GROUP BY b.slug")}
    assert set(used) == {"rolex", "omega", "tudor", "longines"}       # every request is attributed
    cfg.fetch["daily_page_cap"] = used["rolex"]
    for b in cfg.brands:
        b.variants_per_reference = 2                                # create more work
    ROUTES[OMEGA_DIVER + "21030422003001"] = "omega_21030422003001.html"
    try:
        run_id = db.start_run(conn, "test", {})
        outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, pipeline.Stats(), lambda m: None,
                                         do_discover=False, do_fetch=True, make_fetcher=FakeFetcher)
    finally:
        del ROUTES[OMEGA_DIVER + "21030422003001"]
    assert outcomes["rolex"] == "daily_cap"
    assert used["longines"] < used["rolex"] and outcomes["longines"] == "done"


def test_variants_prices_and_history(env):
    cfg, conn = env
    for b in cfg.brands:
        b.variants_per_reference = 0 if b.slug == "omega" else 1      # 0 = every variant page
    ROUTES[OMEGA_DIVER + "21030422003001"] = "omega_21030422003001.html"
    try:
        fx, _, _ = run(cfg, conn)
    finally:
        del ROUTES[OMEGA_DIVER + "21030422003001"]
    v = variants(conn)
    assert v["210.30.42.20.01.001"][0] == "fetched" and v["210.30.42.20.03.001"][0] == "fetched"

    row = {r["variant_ref"]: r for r in conn.execute("SELECT * FROM variant_spec")}
    dj = row["126300-0001"]
    assert float(dj["price"]) == 8950 and dj["price_currency"] == "USD"
    assert dj["strap_type"] == "bracelet" and dj["clasp_adjustment"] == "Easylink" and dj["dial"] == "Bright blue"
    assert float(dj["case_diameter_mm"]) == 41                         # reference dimensions carried along
    om = row["210.30.42.20.01.001"]
    assert om["clasp_type"] == "folding clasp" and float(om["price"]) == 6700
    # Tudor: the sibling's price comes from the fetched page's data, without fetching the sibling
    tu = row["79360N-0001"] if "79360N-0001" in row else None
    if tu is not None:
        assert float(tu["price"]) == 6400
    # variant-level values never leak into the case-level reference table
    assert not conn.execute("SELECT 1 FROM reference_attribute WHERE attribute IN ('strap_type','dial')").fetchone()
    ref = conn.execute("SELECT * FROM reference_spec WHERE ref = '126300'").fetchone()
    assert float(ref["price_usd_min"]) == 8950 and ref["functions"] == "date"

    # price history: unchanged price extends the row, a change starts a new one, replay is a no-op
    vid = conn.execute("SELECT id FROM variant WHERE variant_ref = '126300-0001'").fetchone()["id"]
    t0 = conn.execute("SELECT last_seen FROM variant_price WHERE variant_id = %s", (vid,)).fetchone()["last_seen"]
    import datetime as dt
    day = dt.timedelta(days=1)
    pipeline.record_price(conn, vid, 8950, "USD", "page", None, t0 + day)
    pipeline.record_price(conn, vid, 9200, "USD", "page", None, t0 + 2 * day)
    pipeline.record_price(conn, vid, 8950, "USD", "page", None, t0 + day)        # replay of an old fetch
    pipeline.record_price(conn, vid, 9100, "USD", "sibling", None, t0)           # older sibling listing
    hist = conn.execute("SELECT price, first_seen, last_seen FROM variant_price WHERE variant_id = %s ORDER BY id",
                        (vid,)).fetchall()
    assert [float(h["price"]) for h in hist] == [8950, 9200]
    assert hist[0]["last_seen"] == t0 + day
    cur = conn.execute("SELECT price FROM variant_current_price WHERE variant_id = %s", (vid,)).fetchone()
    assert float(cur["price"]) == 9200

    # reparse keeps prices and variant values stable
    n_prices = conn.execute("SELECT count(*) AS n FROM variant_price").fetchone()["n"]
    for b in cfg.brands:
        pipeline.reparse(cfg, conn, b, pipeline.Stats())
    assert conn.execute("SELECT count(*) AS n FROM variant_price").fetchone()["n"] == n_prices

    # show / status / export know about variants
    rid = review.ref_id(conn, pipeline.brand_id(conn, "rolex"), "126300")
    out = review.show(conn, rid)
    assert "variants:" in out and "126300-0001" in out and "USD 9,200" in out and "Easylink" in out
    assert "Strap type" not in out                     # variant attributes aren't listed as reference values
    import argparse, contextlib, io
    from watchsize import cli
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_status(cfg, conn, argparse.Namespace())
        cli.cmd_export(cfg, conn, argparse.Namespace(all=False, variants=True, out=None))
    text = buf.getvalue()
    assert "men's variant pages fetched" in text and "126300-0001" in text and "strap_type" in text
    with pytest.raises(SystemExit):
        review.set_override(conn, rid, "strap_type", "rubber", None)


def test_image_links_and_downloads(env, tmp_path):
    import struct
    from types import SimpleNamespace

    from watchsize import images
    from watchsize.sources import SOURCES, Image

    cfg, conn = env
    run(cfg, conn)
    vid = {r["variant_ref"]: r for r in conn.execute("SELECT id, variant_ref, last_fetch_id FROM variant")}

    # links from a product page: the main front shot is position 0 and the variant's front image
    dj = vid["126300-0001"]
    url = R + "/en-us/watches/datejust/m126300-0001"
    found = SOURCES["rolex"].parse_images(url, (FX / "rolex_m126300-0001_images.html").read_text())
    assert pipeline.store_images(conn, dj["id"], dj["last_fetch_id"], found) == 5
    front = conn.execute("SELECT * FROM variant_front_image WHERE variant_id = %s", (dj["id"],)).fetchone()
    assert front["url"] == found[0].url and "/upright-c/m126300-0001" in front["url"] and front["path"] is None

    # stored again with fewer links (reparse after a page change): gone links are dropped,
    # unless downloaded, in which case the row and file stay but leave the current set
    conn.execute("UPDATE variant_image SET path = 'rolex/x.png' WHERE url = %s", (found[1].url,))
    pipeline.store_images(conn, dj["id"], dj["last_fetch_id"], found[:1])
    rows = {r["url"]: r for r in conn.execute("SELECT * FROM variant_image WHERE variant_id = %s", (dj["id"],))}
    assert set(rows) == {found[0].url, found[1].url} and rows[found[1].url]["fetch_id"] is None
    assert [r["url"] for r in conn.execute("SELECT url FROM variant_image_current WHERE variant_id = %s",
                                           (dj["id"],))] == [found[0].url]
    conn.execute("DELETE FROM variant_image")

    # downloads: one image per brand server, in turn; a page instead of an image = blocked
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 800, 1180) + b"\x08\x06\x00\x00\x00"
    served = {"https://img.rolex.test/f.png": (200, png, "image/png"),
              "https://img.omega.test/f.png": (200, b"<html>Access Denied</html>", "text/html"),
              "https://img.tudor.test/f.png": (404, b"", "text/html")}
    for ref, u in (("126300-0001", "https://img.rolex.test/f.png"), ("210.30.42.20.01.001", "https://img.omega.test/f.png"),
                   ("79360N-0024", "https://img.tudor.test/f.png")):
        v = vid[ref]
        pipeline.store_images(conn, v["id"], v["last_fetch_id"], [Image(u, "front", "main"), Image(u + "?b", "back")])
    conn.commit()

    class FakeClient:
        def __init__(self):
            self.requests = []

        def get(self, u):
            self.requests.append(u)
            status, body, ctype = served[u]
            return SimpleNamespace(status_code=status, content=body, headers={"content-type": ctype})

        def close(self):
            pass

    class FakeDownloader(images.ImageDownloader):
        def __enter__(self):
            self.client = FakeClient()
            return self

    cfg.images_dir = tmp_path / "images"
    cfg.images = {"min_delay_s": 0, "max_delay_s": 0, "daily_cap": 10}
    cfg.fetch["respect_robots"] = False
    todo = images.to_download(conn, ["rolex", "omega", "tudor"])
    assert sorted(r["url"] for r in todo) == sorted(served)              # front shots only
    with FakeDownloader(cfg, conn, log=lambda m: None) as dl:
        counts = dl.run(todo)
    assert counts["rolex"]["ok"] == 1 and counts["omega"]["blocked"] == 1 and counts["tudor"]["missing"] == 1
    assert counts["omega"]["stopped"] == 1
    got = conn.execute("SELECT * FROM variant_image WHERE url = 'https://img.rolex.test/f.png'").fetchone()
    assert got["path"] == "rolex/126300-0001.png" and (got["width"], got["height"]) == (800, 1180)
    assert (cfg.images_dir / got["path"]).read_bytes() == png and got["sha256"] and got["downloaded_at"]
    bad = conn.execute("SELECT error FROM variant_image WHERE url = 'https://img.omega.test/f.png'").fetchone()
    assert bad["error"].startswith("blocked")
    # failures wait until tomorrow; the daily cap counts attempts
    assert images.to_download(conn, ["rolex", "omega", "tudor"]) == []
    conn.execute("UPDATE variant_image SET attempted_at = now() - interval '2 days' WHERE path IS NULL")
    # the cap is per brand: omega has used up today's, tudor still has one left
    conn.execute("""UPDATE variant_image SET attempted_at = now() WHERE url = 'https://img.omega.test/f.png'""")
    conn.execute("""UPDATE variant_image SET attempted_at = now() - interval '2 days' WHERE url = 'https://img.omega.test/f.png?b'""")
    conn.execute("UPDATE variant_image SET role = 'front', position = 0, path = NULL WHERE url = 'https://img.omega.test/f.png?b'")
    conn.execute("UPDATE variant_image SET position = 1 WHERE url = 'https://img.omega.test/f.png'")
    served["https://img.omega.test/f.png?b"] = (200, png, "image/png")
    conn.commit()
    cfg.images["daily_cap"] = 1
    with FakeDownloader(cfg, conn, log=lambda m: None) as dl:
        rows = images.to_download(conn, ["rolex", "omega", "tudor"])
        assert sorted(r["slug"] for r in rows) == ["omega", "tudor"]
        counts = dl.run(rows)
    assert counts["omega"] == {"total": 1, "capped": 1}                  # omega's one attempt today was its cap
    assert counts["tudor"].get("missing") == 1                           # tudor's own budget still had room


def test_calibrate_and_compare_page(env, tmp_path):
    import json
    import threading
    import urllib.error
    import urllib.request
    from functools import partial
    from http.server import ThreadingHTTPServer

    from PIL import Image as PILImage
    from test_calibrate import watch
    from watchsize import calibrate, compare
    from watchsize.sources import Image

    cfg, conn = env
    run(cfg, conn)
    cfg.images_dir, cfg.thumbs_dir = tmp_path / "images", tmp_path / "thumbs"
    (cfg.images_dir / "rolex").mkdir(parents=True)
    watch(radius=82).save(cfg.images_dir / "rolex" / "126300-0001.png")          # 164 px case
    v = conn.execute("SELECT id, last_fetch_id FROM variant WHERE variant_ref = '126300-0001'").fetchone()
    pipeline.store_images(conn, v["id"], v["last_fetch_id"], [Image("https://img.rolex.test/f.png", "front")])
    conn.execute("""UPDATE variant_image SET path = 'rolex/126300-0001.png', width = 400, height = 600
                    WHERE url = 'https://img.rolex.test/f.png'""")
    conn.commit()

    counts = calibrate.calibrate(cfg, conn, ["rolex", "omega"], log=lambda m: None)
    assert counts == {"rolex": {"ok": 1}}
    f = conn.execute("SELECT * FROM variant_front_image WHERE variant_id = %s", (v["id"],)).fetchone()
    assert f["calibration"] == "ok" and abs(f["px_per_mm"] - 164 / 41) < 0.06
    thumb = cfg.thumbs_dir / "rolex" / "126300-0001.webp"                              # calibrate made a thumbnail
    with PILImage.open(thumb) as im:
        assert im.format == "WEBP" and im.size == (400, 600)          # already under THUMB_WIDTH: never enlarged
    assert calibrate.calibrate(cfg, conn, ["rolex"], log=lambda m: None) == {}           # nothing new
    assert calibrate.calibrate(cfg, conn, ["rolex"], redo=True, log=lambda m: None) == {"rolex": {"ok": 1}}

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(compare.Handler, cfg=cfg))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        data = json.loads(urllib.request.urlopen(base + "/api/watches").read())
        assert [w["v"] for w in data] == ["126300-0001"]
        w = data[0]
        assert w["d"] == 41 and w["ok"] and abs(w["ppm"] - 4.0) < 0.06 and w["img"] == "/images/rolex/126300-0001.png"
        assert w["thumb"].startswith("/thumbs/rolex/126300-0001.webp?v=") and w["types"] == []
        # price and the brand's page, for the comparison chips
        assert w["price"] == 8950 and w["cur"] == "USD" and w["url"] == "https://www.rolex.com/en-us/watches/datejust/m126300-0001"
        assert urllib.request.urlopen(base + w["img"]).read()[:4] == b"\x89PNG"
        r = urllib.request.urlopen(base + w["thumb"])
        assert r.headers["Content-Type"] == "image/webp" and r.read()[8:12] == b"WEBP"
        assert b"<title>Watch Sizes</title>" in urllib.request.urlopen(base + "/").read()          # the gallery
        assert b"Watch size compare" in urllib.request.urlopen(base + "/compare").read()
        for bad in ("/images/../watchsize.toml", "/images/%2e%2e/%2e%2e/etc/passwd", "/thumbs/../watchsize.toml", "/nope"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + bad)
    finally:
        server.shutdown()
        server.server_close()


def test_watch_types(env):
    from watchsize import compare
    cfg, conn = env
    run(cfg, conn)
    rules = {b.slug: (b.mens_min_diameter_mm, b.mens_min_length_mm, b.womens_families,
                      {"dive": ["submariner"]} if b.slug == "rolex" else {}, {}) for b in cfg.brands}
    resolve(conn, rules)
    types = {r["ref"]: r["types"] for r in conn.execute("SELECT ref, types FROM reference_spec")}
    assert types["210.30.42.20"] == ["dive"]                       # Omega Diver 300M: 300 m
    assert types["126300"] is None                                 # Datejust: none of the rules

    # by hand: Datejust "dress", Diver 300M not "dive"; both survive re-resolving
    rid = lambda ref: conn.execute("SELECT id FROM reference WHERE ref = %s", (ref,)).fetchone()["id"]
    review.set_types(conn, rid("126300"), ["dress"], "my call")
    review.set_types(conn, rid("210.30.42.20"), ["no-dive"], None)
    resolve(conn, rules)
    resolve(conn, rules)
    types = {r["ref"]: r["types"] for r in conn.execute("SELECT ref, types FROM reference_spec")}
    assert types["126300"] == ["dress"] and types["210.30.42.20"] is None
    why = conn.execute("SELECT source, reason FROM reference_type WHERE reference_id = %s", (rid("126300"),)).fetchone()
    assert (why["source"], why["reason"]) == ("manual", "my call")
    assert "kept off by hand" in review.show_types(conn, rid("210.30.42.20"))
    v = conn.execute("SELECT types FROM variant_spec WHERE variant_ref = '126300-0001'").fetchone()
    assert v["types"] == ["dress"]                                 # variant views carry the reference's types

    review.set_types(conn, rid("210.30.42.20"), [], None, reset=True)
    resolve(conn, rules)
    assert conn.execute("SELECT types FROM reference_spec WHERE ref = '210.30.42.20'").fetchone()["types"] == ["dive"]
    with pytest.raises(SystemExit):
        review.set_types(conn, rid("126300"), ["field"], None)


def test_new_models_list_and_new_command(env, capsys):
    """The end-of-update lists and `watchsize new`: new models vs new variants of known models."""
    import argparse
    import datetime as dt

    from watchsize import cli, report
    from watchsize.sources import ProductLink

    cfg, conn = env
    run(cfg, conn)
    # pretend everything so far was found ten days ago
    for t in ("reference", "variant"):
        conn.execute(f"UPDATE {t} SET first_seen = first_seen - interval '10 days'")
    since = conn.execute("SELECT now() AS t").fetchone()["t"]
    conn.commit()
    rolex = pipeline.brand_id(conn, "rolex")
    b = next(x for x in cfg.brands if x.slug == "rolex")
    # a new model, and a new dial for the known 126300
    pipeline.upsert_link(conn, rolex, ProductLink("https://www.rolex.com/en-us/watches/gmt-master-ii/m126720vtnr-0001",
                                                  "126720VTNR-0001", "126720VTNR", "gmt-master-ii"), b)
    pipeline.upsert_link(conn, rolex, ProductLink("https://www.rolex.com/en-us/watches/datejust/m126300-0099",
                                                  "126300-0099", "126300", "datejust"), b)
    conn.commit()

    models = report.new_models(conn, since)
    assert [(m["ref"], m["new_model"], m["variants"]) for m in models] == [
        ("126300", False, ["126300-0099"]), ("126720VTNR", True, ["126720VTNR-0001"])]
    assert report.new_models(conn, since, ["omega"]) == []
    assert report.new_models(conn, since - dt.timedelta(days=11), ["rolex"])        # further back: everything

    rep = report.RunReport.build([], {}, {}, {}, {}, None, True, False, models)
    text = "\n".join(rep.plain())
    assert "New models (1):\n  • Rolex Gmt Master Ii (not fetched yet) · 126720VTNR" in text
    assert "New variants of existing models (1):" in text
    assert "• Rolex Datejust 41 watch: Oystersteel · 126300 · 41 mm" in text and "+1 variant: 126300-0099" in text
    many = report.RunReport(added=[f"• w{i}" for i in range(45)])
    assert "  … and 5 more (all of them are in the log file)" in many.plain(report.SCREEN_LIMIT)
    assert "  • w44" in many.plain()                                              # the log file gets them all

    # `watchsize new`: the latest update by default, or --days / --since; --brand; --mens
    conn.execute("INSERT INTO scrape_run (command, started_at) VALUES ('update', %s)", (since,))
    conn.commit()
    ns = lambda **kw: argparse.Namespace(**{"brand": None, "days": None, "since": None, "mens": False, **kw})
    cli.cmd_new(cfg, conn, ns())
    out = capsys.readouterr().out
    assert out.startswith("New watches in the latest update (run ") and "126720VTNR" in out and "126300-0099" in out
    cli.cmd_new(cfg, conn, ns(brand="omega"))
    assert capsys.readouterr().out.startswith("No new Omega models in the latest update")
    cli.cmd_new(cfg, conn, ns(days=30, mens=True))
    out = capsys.readouterr().out
    assert "New men's watches in the last 30 days" in out and "126300" in out
    assert "126720VTNR" not in out                    # not fetched yet, so not known to be men's
    cli.cmd_new(cfg, conn, ns(since=(dt.date.today() - dt.timedelta(days=30)).isoformat()))
    assert "New watches since " in capsys.readouterr().out


def test_related_links_and_redirected_pages(env):
    """Links found on product pages only add watches; a redirect's real address replaces the made-up one."""
    from types import SimpleNamespace as NS

    from watchsize.sources import ProductLink

    cfg, conn = env
    run(cfg, conn)
    b = next(x for x in cfg.brands if x.slug == "rolex")
    rid = pipeline.brand_id(conn, "rolex")
    known = conn.execute("SELECT url, last_seen FROM variant WHERE variant_ref = '126300-0001'").fetchone()
    # a related link for a known watch changes nothing (not its address, not when it was last listed)
    fake = ProductLink("https://www.rolex.com/en-us/watches/x/m126300-0001", "126300-0001", "126300", "x")
    assert pipeline.upsert_link(conn, rid, fake, b, related=True) is False
    assert conn.execute("SELECT url, last_seen FROM variant WHERE variant_ref = '126300-0001'").fetchone() == known
    # an unknown one is queued, under a guessed collection
    guess = ProductLink("https://www.rolex.com/en-us/watches/datejust/m126720vtnr-0001", "126720VTNR-0001", "126720VTNR", "datejust")
    assert pipeline.upsert_link(conn, rid, guess, b, related=True) is True
    v = conn.execute("SELECT * FROM variant WHERE variant_ref = '126720VTNR-0001'").fetchone()
    assert v["status"] == "new"
    # fetching it lands on the real page: its address and collection are kept
    real = "https://www.rolex.com/en-us/watches/gmt-master-ii/m126720vtnr-0001"
    src = NS(link_for=lambda u: ProductLink(real, "126720VTNR-0001", "126720VTNR", "gmt-master-ii") if u.startswith(real) else None)
    assert pipeline._settle_url(conn, src, v, real + "?from=related") == real
    v2 = conn.execute("SELECT v.url, v.family, r.family AS ref_family FROM variant v JOIN reference r ON r.id = v.reference_id "
                      "WHERE v.variant_ref = '126720VTNR-0001'").fetchone()
    assert (v2["url"], v2["family"], v2["ref_family"]) == (real, "gmt-master-ii", "gmt-master-ii")
    # no redirect, or a redirect to some other watch: nothing changes
    assert pipeline._settle_url(conn, src, {**v, "url": real}, real) == real
    assert pipeline._settle_url(conn, NS(link_for=lambda u: None), v, "https://www.rolex.com/en-us/") == v["url"]
