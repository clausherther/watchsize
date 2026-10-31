"""End-to-end for JLC, Breitling and Cartier, plus upgrading an existing 001 database to 002.
Same WATCHSIZE_TEST_DB rules as test_integration.py."""
import psycopg
import pytest

from test_integration import FX, TEST_DB, FakeFetcher, ROUTES, pytestmark  # noqa: F401
from watchsize import db, pipeline
from watchsize.config import BrandConfig, Config
from watchsize.resolve import resolve

J, B, C = "https://www.jaeger-lecoultre.com", "https://www.breitling.com", "https://www.cartier.com"
NEW_ROUTES = {
    J + "/robots.txt": "User-agent: *\nDisallow: */*.html\nDisallow: */search\n",
    J + "/us-en/sitemap.xml": "jlc_sitemap.xml",
    J + "/us-en/watches/master-control/master-control-calendar-pink-gold-q4142520": "jlc_q4142520.html",
    J + "/us-en/watches/reverso/reverso-tribute/reverso-tribute-monoface-small-seconds-burgundy-red-stainless-steel-q397846j": "jlc_q397846j.html",
    B + "/us-en/sitemap.xml": "breitling_sitemap.xml",
    B + "/us-en/watches/navitimer/navitimer-b01-chronograph-46-my22/AB0137211B1P1/": "breitling_AB0137211B1P1.html",
    B + "/us-en/watches/chronomat/chronomat-32/A77310101A1A1/": "breitling_A77310101A1A1.html",
    C + "/en-gb.sitemap.xml": "cartier_sitemap.xml",
    C + "/en-gb/watches/collections/santos-de-cartier/santos-de-cartier-watch-CRW2SA0033": "cartier_CRW2SA0033.html",
    C + "/en-gb/watches/collections/ballon-de-cartier/ballon-bleu-de-cartier-watch-CRWGBB0049": "cartier_CRWGBB0049.html",
}


def brands():
    return [BrandConfig(slug="jlc", name="Jaeger-LeCoultre", womens_families=["rendez-vous"]),
            BrandConfig(slug="breitling", name="Breitling"),
            BrandConfig(slug="cartier", name="Cartier")]


@pytest.fixture()
def env(tmp_path):
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS watchsize CASCADE")
    cfg = Config(root=tmp_path, db_url=TEST_DB, cache_dir=tmp_path / "raw", log_dir=tmp_path / "logs",
                 fetch={"daily_page_cap": 200, "long_pause_every": 1000}, brands=brands())
    conn = db.connect(cfg)
    db.migrate(conn)
    db.sync_config(conn, cfg)
    ROUTES.update(NEW_ROUTES)
    yield cfg, conn
    for k in NEW_ROUTES:
        ROUTES.pop(k, None)
    conn.close()


def test_new_brands_end_to_end(env):
    cfg, conn = env
    run_id = db.start_run(conn, "test", {})
    outcomes = pipeline.run_parallel(cfg, cfg.brands, run_id, pipeline.Stats(), lambda m: None,
                                     do_discover=True, do_fetch=True, make_fetcher=FakeFetcher)
    assert outcomes == {"jlc": "done", "breitling": "done", "cartier": "done"}
    resolve(conn, {b.slug: (b.mens_min_diameter_mm, b.mens_min_length_mm, b.womens_families) for b in cfg.brands})
    spec = {(r["brand"], r["ref"]): r for r in conn.execute("SELECT * FROM reference_spec")}

    rev = spec[("Jaeger-LeCoultre", "Q397846J")]
    assert rev["is_mens"] is True and rev["discontinued"] is True               # length 45.6 >= 33
    assert float(rev["case_length_mm"]) == 45.6 and float(rev["lug_to_lug_mm"]) == 45.6
    mc = spec[("Jaeger-LeCoultre", "Q4142520")]
    assert mc["is_mens"] is True and mc["discontinued"] is False and float(mc["thickness_mm"]) == 10.95

    nav = spec[("Breitling", "AB0137211")]
    assert nav["is_mens"] is True and float(nav["lug_width_mm"]) == 24
    assert nav["variants"] == "AB0137211B1P1, AB0137211C1A1"                     # one fetched, one spare
    assert spec[("Breitling", "A77310101")]["is_mens"] is False                  # 32 mm

    assert spec[("Cartier", "W2SA0033")]["is_mens"] is True                       # length 34.5 >= 33
    assert spec[("Cartier", "WGBB0049")]["is_mens"] is True                       # 42.1 mm
    mens = {(r["brand"], r["ref"]) for r in conn.execute("SELECT brand, ref FROM mens_spec")}
    assert ("Breitling", "A77310101") not in mens and len(mens) == 5


def test_upgrade_from_001_keeps_data(tmp_path):
    """A database created with 001 (your current one) upgrades in place with `watchsize init`."""
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS watchsize CASCADE")
        c.execute((db.SQL_DIR / "001_init.sql").read_text())
        c.execute("INSERT INTO watchsize.schema_migration (version) VALUES ('001_init')")
        c.execute("INSERT INTO watchsize.brand (slug, name) VALUES ('rolex', 'Rolex')")
        c.execute("INSERT INTO watchsize.reference (brand_id, ref) VALUES (1, '126300')")
    cfg = Config(root=tmp_path, db_url=TEST_DB, cache_dir=tmp_path / "raw", log_dir=tmp_path / "logs",
                 fetch={}, brands=[BrandConfig(slug="rolex", name="Rolex")])
    conn = db.connect(cfg)
    assert db.migrate(conn) == ["002_rectangular_discontinued", "003_variants_prices", "004_fetch_all_models",
                                "005_variant_images", "006_image_calibration", "007_page_fetch_brand",
                                "008_watch_types"]
    assert db.migrate(conn) == []
    assert conn.execute("SELECT ref, discontinued FROM reference").fetchall() == [{"ref": "126300", "discontinued": None}]
    assert conn.execute("SELECT count(*) AS n FROM attribute WHERE name LIKE 'case_%%_mm'").fetchone()["n"] == 3
    conn.execute("SELECT case_width_mm, case_length_mm, discontinued FROM mens_spec")
    conn.close()


def test_config_old_skip_families_name_still_works(tmp_path):
    from watchsize.config import load_config
    p = tmp_path / "watchsize.toml"
    p.write_text('[database]\nurl = "x"\n[brand_defaults]\nvariants_per_reference = 0\n'
                 '[[brand]]\nslug = "rolex"\nname = "Rolex"\nskip_families = ["lady-datejust"]\n'
                 '[[brand]]\nslug = "jlc"\nname = "JLC"\nwomens_families = ["rendez-vous"]\nvariants_per_reference = 1\n')
    rolex, jlc = load_config(p).brands
    assert rolex.womens_families == ["lady-datejust"] and rolex.variants_per_reference == 0
    assert jlc.womens_families == ["rendez-vous"] and jlc.variants_per_reference == 1
