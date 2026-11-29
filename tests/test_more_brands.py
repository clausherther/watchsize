"""Grand Seiko, IWC, Vacheron Constantin and Patek Philippe. Fixtures are trimmed real product pages."""
from pathlib import Path

from watchsize.sources import SOURCES

FX = Path(__file__).parent / "fixtures"


def vals(d):
    return {k: (v[0] if v[0] is not None else v[1]) for k, v in d.items()}


def parse(slug, url, fixture):
    html = (FX / fixture).read_text()
    return SOURCES[slug].parse_product(url, html), SOURCES[slug].parse_images(url, html)


def test_links():
    gs, iwc, vc, pp = (SOURCES[s] for s in ("grandseiko", "iwc", "vacheron", "patek"))
    l = gs.link_for("https://www.grand-seiko.com/us-en/collections/sbga465g")
    assert (l.variant_ref, l.case_ref) == ("SBGA465G", "SBGA465")
    assert gs.link_for("https://www.grand-seiko.com/us-en/collections/masterpiece") is None
    l = iwc.link_for("https://www.iwc.com/us-en/past-collections/pilot-watches/iw324008-pilots-watch-automatic-36")
    assert (l.variant_ref, l.case_ref, l.family) == ("IW324008", "IW3240", "pilot-watches")
    assert iwc.link_for("https://www.iwc.com/us-en/watches/portugieser") is None
    l = vc.link_for("https://www.vacheron-constantin.com/us/en/collections/overseas/4520v-210a-b483.html")
    assert (l.variant_ref, l.case_ref, l.family) == ("4520V/210A-B483", "4520V/210A", "overseas")
    assert vc.link_for("https://www.vacheron-constantin.com/us/en/collections/egerie.html") is None
    for url, ref, case in (("https://www.patek.com/collection/aquanaut/5167a-001", "5167A-001", "5167A"),
                           ("https://www.patek.com/en/collection/complications/4947-1a-001", "4947/1A-001", "4947/1A"),
                           ("https://www.patek.com/collection/twenty4/4910-1200a-001", "4910/1200A-001", "4910/1200A"),
                           ("https://www.patek.com/collection/rare-handcrafts/5089g-063", "5089G-063", "5089G")):
        l = pp.link_for(url)
        assert (l.variant_ref, l.case_ref) == (ref, case), url
    assert pp.link_for("https://www.patek.com/collection/pocket-watches/980j-011") is None
    assert pp.link_for("https://www.patek.com/collection/grand-complications/27000m-001") is None     # a desk clock
    assert pp.link_for("https://www.patek.com/zh/collection/aquanaut/5167a-001") is None


def test_grand_seiko():
    p, images = parse("grandseiko", "https://www.grand-seiko.com/us-en/collections/sbga465g", "grandseiko_sbga465g.html")
    assert (p.variant_ref, p.case_ref, p.title) == ("SBGA465G", "SBGA465", "Grand Seiko SBGA465")
    assert vals(p.specs) == {
        "case_diameter_mm": 40.0, "lug_to_lug_mm": 46.6, "thickness_mm": 12.3, "lug_width_mm": 20.0, "weight_g": 157.0,
        "water_resistance_m": 100.0, "power_reserve_h": 72.0, "caliber": "9R65",
        "movement": "Spring Drive Self-winding with Manual-winding", "case_material": "Stainless steel",
        "crystal": "Dual-curved sapphire crystal", "jewels": 30.0, "functions": "power reserve indicator"}
    assert vals(p.variant_specs)["clasp_type"] == "folding clasp"
    assert p.price is None                                   # the US site shows no prices
    assert images[0].url.endswith("/Product--Image/All/GrandSeiko/2022/02/19/21/52/SBGA465G/SBGA465G.png")
    assert [i.role for i in images[1:]] == ["lifestyle"] * (len(images) - 1)


def test_iwc_current():
    p, images = parse("iwc", "https://www.iwc.com/us-en/watches/portugieser/iw371620-portugieser-chronograph",
                      "iwc_iw371620.html")
    assert (p.case_ref, p.family, p.discontinued, p.price) == ("IW3716", "portugieser", False, (9200.0, "USD"))
    assert p.title == "IWC Portugieser Chronograph"                   # no variant code: titles describe the reference
    s = vals(p.specs)
    assert (s["case_diameter_mm"], s["thickness_mm"], s["lug_width_mm"], s["water_resistance_m"]) == (41, 13, 20, 30)
    assert (s["caliber"], s["power_reserve_h"], s["frequency_vph"], s["jewels"]) == ("69355", 46, 28800, 27)
    assert s["case_back"] == "display" and s["functions"] == "chronograph"
    assert vals(p.variant_specs)["buckle_width_mm"] == 18
    assert images[0].role == "front" and images[0].url == (
        "https://img.iwc.com/product-slideshow-2xl-1/o-dpr-2/5c8264005da5782538c72facccb1c1b0e5f2b086.jpg")


def test_iwc_past_collection():
    p, images = parse("iwc", "https://www.iwc.com/us-en/past-collections/pilot-watches/iw324008-pilots-watch-automatic-36",
                      "iwc_iw324008.html")
    assert p.discontinued is True and p.price is None
    s = vals(p.specs)
    assert (s["case_diameter_mm"], s["thickness_mm"], s["crown"], s["case_back"]) == (36, 10.4, "screw-down", "solid")
    v = vals(p.variant_specs)
    assert (v["strap_type"], v["strap_material"], v["buckle_width_mm"]) == ("leather", "alligator leather", 16)
    assert images and images[0].role == "front"


def test_vacheron():
    p, images = parse("vacheron", "https://www.vacheron-constantin.com/us/en/collections/overseas/4520v-210a-b483.html",
                      "vacheron_4520v-210a-b483.html")
    assert (p.variant_ref, p.case_ref) == ("4520V/210A-B483", "4520V/210A")
    assert p.title == "Vacheron Constantin Overseas Self-winding 41 mm Steel"
    s = vals(p.specs)
    # the case's 41 mm / 10.69 mm, not the movement's 30.6 / 4.7 listed later under the same labels
    assert (s["case_diameter_mm"], s["thickness_mm"], s["water_resistance_m"]) == (41, 10.69, 150)
    assert (s["caliber"], s["power_reserve_h"], s["jewels"], s["case_material"]) == ("5100", 60, 37, "Steel")
    v = vals(p.variant_specs)
    assert (v["strap_type"], v["strap_material"], v["clasp_type"], v["strap_interchangeable"]) == (
        "bracelet", "steel", "folding clasp", "yes")
    assert images[0].role == "front" and images[0].url.endswith(".png.transform.vacdetailhd.png")
    assert "QCLmAO1NSES2Hl9U0ycu5g" in images[0].url                 # og:image, the gallery's first


def test_patek_round():
    p, images = parse("patek", "https://www.patek.com/collection/aquanaut/5167a-001", "patek_5167a-001.html")
    assert (p.case_ref, p.price) == ("5167A", (27257.0, "USD"))
    assert p.title == "Patek Philippe Aquanaut Date Black Strap Stainless Steel"
    s = vals(p.specs)
    assert (s["case_diameter_mm"], s["thickness_mm"], s["water_resistance_m"]) == (40.8, 8.1, 30)
    assert (s["caliber"], s["power_reserve_h"], s["frequency_vph"], s["jewels"]) == ("26-330 S C", 45, 28800, 30)
    assert s["case_material"] == "Steel" and s["crown"] == "screw-down"
    v = vals(p.variant_specs)
    assert v["strap_details"] == "Composite material, black" and v["clasp_type"] == "folding clasp"
    assert "strap_material" not in v                                 # the steel clasp isn't the strap
    roles = {i.label: i.role for i in images}
    assert images[0].label == "sdt" and images[0].url.endswith("/202472-51887")
    assert roles["dos"] == "back" and roles["pro_3h"] == "side"


def test_patek_rectangular():
    p, images = parse("patek", "https://www.patek.com/collection/gondolo/7041r-001", "patek_7041r-001.html")
    s = vals(p.specs)
    assert "case_diameter_mm" not in s
    assert (s["case_width_mm"], s["case_length_mm"], s["thickness_mm"]) == (30, 33.8, 7.6)
    assert (s["caliber"], s["movement"], s["power_reserve_h"]) == ("215 PS", "Manual winding", 44)
    v = vals(p.variant_specs)
    assert (v["strap_material"], v["clasp_type"]) == ("alligator leather", "pin buckle")
    assert images[0].role == "front" and images[0].url.endswith("-51887")


def test_breitling_price_and_images():
    p, images = parse("breitling", "https://www.breitling.com/us-en/watches/navitimer/navitimer-b01-chronograph-41-my22/AB0139211B1P1/",
                      "breitling_AB0139211B1P1.html")
    assert (p.case_ref, p.price) == ("AB0139211", (10300.0, "USD"))
    assert vals(p.specs)["case_diameter_mm"] == 41
    assert [(i.role, i.label) for i in images] == [("front", "soldier"), ("back", "back"), ("side", "three-quarter"),
                                                   ("detail", "lumes"), ("other", "rolled-up")]
    assert images[0].url.endswith("-soldier_9e0cb4a2_thumbnail_1024.webp")


def test_patek_sitemap_index_and_language_sitemap():
    """Since Nov 2026 /sitemap.xml is an index of per-language sitemaps (layout from the live index)."""
    pp = SOURCES["patek"]
    index = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://www.patek.com/sitemap_en-us.xml</loc><lastmod>2026-11-05T13:45:03.642Z</lastmod></sitemap>
<sitemap><loc>https://www.patek.com/sitemap_fr-fr.xml</loc></sitemap>
<sitemap><loc>https://www.patek.com/sitemap_images_en-us.xml</loc></sitemap>
<sitemap><loc>https://www.patek.com/sitemap_images_fr-fr.xml</loc></sitemap>
</sitemapindex>"""
    out = pp.parse_listing("https://www.patek.com/sitemap.xml", index)
    assert out.pages == ["https://www.patek.com/sitemap_en-us.xml"] and out.products == []

    # the English sitemap: product URLs with or without an English prefix all land on one canonical link
    en = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.patek.com/en-us/collection/aquanaut/5167a-001</loc></url>
<url><loc>https://www.patek.com/en/collection/nautilus/5811-1g-001</loc></url>
<url><loc>https://www.patek.com/collection/gondolo/7041r-001</loc></url>
<url><loc>https://www.patek.com/en-us/collection/nautilus</loc></url>
<url><loc>https://www.patek.com/en-us/collection/pocket-watches/980j-011</loc></url>
<url><loc>https://www.patek.com/fr-fr/collection/aquanaut/5167a-001</loc></url>
</urlset>"""
    links = pp.parse_listing("https://www.patek.com/sitemap_en-us.xml", en).products
    assert [(l.variant_ref, l.url) for l in links] == [
        ("5167A-001", "https://www.patek.com/collection/aquanaut/5167a-001"),
        ("5811/1G-001", "https://www.patek.com/collection/nautilus/5811-1g-001"),
        ("7041R-001", "https://www.patek.com/collection/gondolo/7041r-001"),
    ]


def test_breitling_related_products_become_links():
    """Breitling's sitemap leaves some watches out (Nov 2026: AB0230211B1X1, a new Navitimer B02 41);
    product pages name their related products by code, in the page data and as a list."""
    br = SOURCES["breitling"]
    page = (FX / "breitling_AB0137211B1P1.html").read_text()
    data = ('"relatedProducts":{"attribute":{"slug":"com-related-products","unit":null},"values":['
            '{"name":"AB0230211B1X1","slug":"ab0230211b1x1"},{"name":"AB0137211B1P1","slug":"ab0137211b1p1"},'
            '{"name":"LB0240211C1P1","slug":"lb0240211c1p1"}]}')
    url = "https://www.breitling.com/us-en/watches/navitimer/b01-chronograph-46/AB0137211B1P1/"
    p = br.parse_product(url, page.replace("</body>", f"<script>{data}</script></body>"))
    assert [(l.variant_ref, l.case_ref, l.url) for l in p.related] == [
        ("AB0230211B1X1", "AB0230211", "https://www.breitling.com/us-en/watches/navitimer/b01-chronograph-46/AB0230211B1X1/"),
        ("LB0240211C1P1", "LB0240211", "https://www.breitling.com/us-en/watches/navitimer/b01-chronograph-46/LB0240211C1P1/")]
    # no page data: the rendered list
    html = page.replace("</body>", "<h2>Related Products</h2><ul><li>AB0230211B1X1</li><li>AB0230211B1A1</li></ul></body>")
    assert [l.variant_ref for l in br.parse_product(url, html).related] == ["AB0230211B1X1", "AB0230211B1A1"]
    # Breitling redirects such a link to the real page, with a query string: it maps back to a clean link
    l = br.link_for("https://www.breitling.com/us-en/watches/navitimer/navitimer-b02-chronograph-41/AB0230211B1X1/"
                    "?lang=us-en&collection=navitimer&model=x&sku=AB0230211B1X1")
    assert l.url == "https://www.breitling.com/us-en/watches/navitimer/navitimer-b02-chronograph-41/AB0230211B1X1/"
