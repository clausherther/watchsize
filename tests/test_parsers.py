from pathlib import Path

import pytest

from watchsize import values as V
from watchsize.fetch import looks_blocked
from watchsize.resolve import pick
from watchsize.sources import SOURCES

FX = Path(__file__).parent / "fixtures"
read = lambda n: (FX / n).read_text()


def specs(p):
    return {k: (v[0] if v[0] is not None else v[1]) for k, v in p.specs.items()}


# ------------------------------------------------------------------ value parsing

@pytest.mark.parametrize("fn,text,expected", [
    (V.diameter, "41 mm", 41), (V.diameter, "Ø 39.00 mm", 39), (V.diameter, "Oyster, 41 mm, Oystersteel", 41),
    (V.diameter, "1.61 in", 40.89), (V.diameter, "410 mm", None),
    (V.thickness, "13.56 mm", 13.56), (V.lug_to_lug, "49.90 mm", 49.9), (V.lug_width, "20 mm", 20),
    (V.water_resistance_m, "30 bar (300 metres / 1000 feet)", 300),
    (V.water_resistance_m, "Waterproof to 100 metres / 330 feet", 100),
    (V.water_resistance_m, "Waterproof to 200m (660 ft)", 200),
    (V.water_resistance_m, "Water-resistant to 10 bar", 100),
    (V.water_resistance_m, "10 ATM", 100),
    (V.power_reserve_h, "Approximately 70 hours", 70), (V.power_reserve_h, "55 hours", 55),
    (V.power_reserve_h, "power reserve up to 72 hours", 72), (V.power_reserve_h, "3 days", 72),
    (V.frequency_vph, "28800 Vph (4 Hz)", 28800), (V.frequency_vph, "28,800 semi-oscillations/hour (4 Hz)", 28800),
    (V.frequency_vph, "28800 V.P.H. (4 Hz)", 28800), (V.frequency_vph, "4 Hz", 28800),
    (V.caliber, "3235, Manufacture Rolex", "3235"), (V.caliber, "Omega 8800", "8800"),
    (V.caliber, "Manufacture Calibre MT5813 (COSC)", "MT5813"), (V.weight_g, "194 g", 194),
])
def test_values(fn, text, expected):
    assert fn(text) == expected


def test_block_detection():
    assert looks_blocked(403, "")
    assert looks_blocked(200, "<html><title>Access Denied</title> https://errors.edgesuite.net/18.x</html>")
    assert not looks_blocked(200, read("rolex_m126300-0001.html"))


def test_pick():
    assert pick([13.56, 13.56, 13.60], "num", 0.01) == (13.56, 2, [{"value": 13.56, "pages": 2}, {"value": 13.6, "pages": 1}])
    v, n, _ = pick(["Steel", "steel", "Gold"], "text", 0)
    assert (v, n) == ("Steel", 2)


# ------------------------------------------------------------------ Rolex

def test_rolex_sitemap():
    links = SOURCES["rolex"].parse_listing("x", read("rolex_sitemap.xml")).products
    assert [l.variant_ref for l in links] == ["126300-0001", "126300-0002", "278240-0001", "279135RBR-0001", "124060-0001"]
    assert links[0].case_ref == "126300" and links[0].family == "datejust"
    assert links[3].family == "lady-datejust"


def test_rolex_product():
    url = "https://www.rolex.com/en-us/watches/datejust/m126300-0001"
    p = SOURCES["rolex"].parse_product(url, read("rolex_m126300-0001.html"))
    assert p.variant_ref == "126300-0001" and p.case_ref == "126300"
    assert p.gender == "men" and p.title == "Rolex Datejust 41 watch: Oystersteel"
    assert specs(p) == {
        "case_diameter_mm": 41, "water_resistance_m": 100, "power_reserve_h": 70, "caliber": "3235",
        "movement": "Perpetual, mechanical, self-winding", "case_material": "Oystersteel",
        "bezel": "Smooth", "crystal": "Scratch-resistant sapphire, Cyclops lens over the date",
        "functions": "date", "crown": "screw-down", "case_back": "solid",
    }
    p31 = SOURCES["rolex"].parse_product(url.replace("126300", "278240"), read("rolex_m278240-0001.html"))
    assert p31.gender == "intermediate" and specs(p31)["case_diameter_mm"] == 31


# ------------------------------------------------------------------ Omega

def test_omega_listing():
    src = SOURCES["omega"]
    root = src.parse_listing("https://www.omegawatches.com/en-us/watches", read("omega_watches.html"))
    assert root.pages == ["https://www.omegawatches.com/en-us/watches/seamaster/diver-300-m/catalog",
                          "https://www.omegawatches.com/en-us/watches/de-ville/ladymatic/catalog"]
    cat_url = "https://www.omegawatches.com/en-us/watches/seamaster/diver-300-m/catalog"
    p1 = src.parse_listing(cat_url, read("omega_catalog_p1.html"))
    assert [l.variant_ref for l in p1.products] == ["210.30.42.20.01.001", "210.30.42.20.03.001", "220.10.34.20.09.001"]
    assert p1.products[0].case_ref == "210.30.42.20" and p1.products[2].size_mm == 34
    assert p1.pages == [cat_url + "?p=2"]
    p2 = src.parse_listing(cat_url + "?p=2", read("omega_catalog_p2.html"))
    assert len(p2.products) == 1 and p2.pages == []          # no link to p=3


def test_omega_product():
    url = "https://www.omegawatches.com/en-us/watch-omega-seamaster-diver-300m-co-axial-master-chronometer-42-mm-21030422001001"
    p = SOURCES["omega"].parse_product(url, read("omega_21030422001001.html"))
    assert p.variant_ref == "210.30.42.20.01.001" and p.case_ref == "210.30.42.20" and p.family == "seamaster"
    s = specs(p)
    assert s["case_diameter_mm"] == 42 and s["thickness_mm"] == 13.56 and s["lug_to_lug_mm"] == 49.9
    assert s["lug_width_mm"] == 20 and s["weight_g"] == 194 and s["water_resistance_m"] == 300
    assert s["power_reserve_h"] == 55 and s["caliber"] == "8800" and s["movement"] == "Self winding"
    assert s["case_material"] == "Steel"


# ------------------------------------------------------------------ Tudor

def test_tudor_listing():
    src = SOURCES["tudor"]
    sm = src.parse_listing("https://www.tudorwatch.com/sitemap_en.xml", read("tudor_sitemap.xml"))
    assert [l.variant_ref for l in sm.products] == ["79360N-0024", "35200-0001"]
    assert sm.pages == ["https://www.tudorwatch.com/en/watches/black-bay-58"]
    col = src.parse_listing("https://www.tudorwatch.com/en/watches/black-bay-58", read("tudor_collection.html"))
    assert [l.variant_ref for l in col.products] == ["7939G1A0NRU-0003", "79030N-0001"]
    assert col.products[0].family == "black-bay-58"


def test_tudor_product():
    url = "https://www.tudorwatch.com/en/watch-family/daring-watches/m79360n-0024"
    p = SOURCES["tudor"].parse_product(url, read("tudor_m79360n-0024.html"))
    s = specs(p)
    assert p.case_ref == "79360N" and p.gender is None
    assert s["case_diameter_mm"] == 41 and s["lug_width_mm"] == 22 and s["thickness_mm"] == 14.4
    assert s["water_resistance_m"] == 200 and s["power_reserve_h"] == 70 and s["caliber"] == "MT5813"
    assert s["movement"] == "Self-winding mechanical chronograph movement with bidirectional rotor system"
    assert s["case_material"].startswith("stainless steel case")
    assert s["crystal"] == "Domed sapphire crystal"
    assert {l.variant_ref for l in p.related} == {"9140G1A0U-0001", "7939G1A0NRU-0003"}


# ------------------------------------------------------------------ Longines

def test_longines_sitemap():
    links = SOURCES["longines"].parse_listing("x", read("longines_sitemap.xml")).products
    assert [l.variant_ref for l in links] == ["L3.809.4.93.9", "L3.809.4.93.6", "L5.255.4.71.6"]
    assert {l.case_ref for l in links} == {"L3.809.4", "L5.255.4"}


def test_longines_product():
    src = SOURCES["longines"]
    p = src.parse_product("https://www.longines.com/en-us/p/watch-longines-spirit-pilot-l3-809-4-93-9",
                          read("longines_l3-809-4-93-9.html"))
    assert p.variant_ref == "L3.809.4.93.9" and p.title == "Longines Spirit Pilot L3.809.4.93.9"
    assert p.gender is None
    assert specs(p) == {
        "case_diameter_mm": 39, "thickness_mm": 11.5, "lug_to_lug_mm": 47.2, "lug_width_mm": 20,
        "weight_g": 92, "water_resistance_m": 100, "caliber": "L888.4", "case_material": "Stainless steel",
        "power_reserve_h": 72, "frequency_vph": 25200, "crown": "screw-down",
        "certification": "COSC chronometer",
    }
    lady = src.parse_product("https://www.longines.com/en-us/p/watch-longines-dolcevita-l5-255-4-71-6",
                             read("longines_l5-255-4-71-6.html"))
    assert lady.gender == "women" and specs(lady)["case_diameter_mm"] == 23.3
    assert "thickness_mm" not in lady.specs and specs(lady)["water_resistance_m"] == 30


# ------------------------------------------------------------------ rectangular sizes, Akamai

@pytest.mark.parametrize("text,expected", [
    ("45.6 x 27.4 mm, L : Lug to lug", (27.4, 45.6)), ("27 mm x 34.5 mm", (27, 34.5)),
    ("34.5 mm x 27.0 mm", (27, 34.5)), ("41 mm", (None, None)), ("", (None, None)),
])
def test_rect(text, expected):
    assert V.rect(text) == expected


def test_akamai_challenge_detected_even_with_200():
    assert looks_blocked(200, read("akamai_challenge.html"))


# ------------------------------------------------------------------ Jaeger-LeCoultre

def test_jlc_sitemap():
    links = SOURCES["jlc"].parse_listing("x", read("jlc_sitemap.xml")).products
    assert [(l.variant_ref, l.family) for l in links] == [("Q4142520", "master-control"), ("Q397846J", "reverso")]


def test_jlc_round():
    url = "https://www.jaeger-lecoultre.com/us-en/watches/master-control/master-control-calendar-pink-gold-q4142520"
    p = SOURCES["jlc"].parse_product(url, read("jlc_q4142520.html"))
    assert p.title == "Master Control Calendar" and p.discontinued is False
    assert specs(p) == {
        "case_diameter_mm": 40, "thickness_mm": 10.95, "case_material": "Pink gold 750/1000 (18 carats)",
        "water_resistance_m": 50, "caliber": "866", "movement": "Automatic winding", "power_reserve_h": 70,
        "frequency_vph": 28800, "jewels": 34, "functions": "moon phase, day, date", "lug_width_mm": 20,
    }                                   # movement thickness (6.15 mm) must not be taken as case thickness


def test_jlc_reverso():
    url = ("https://www.jaeger-lecoultre.com/us-en/watches/reverso/reverso-tribute/"
           "reverso-tribute-monoface-small-seconds-burgundy-red-stainless-steel-q397846j")
    p = SOURCES["jlc"].parse_product(url, read("jlc_q397846j.html"))
    s = specs(p)
    assert p.variant_ref == "Q397846J" and p.discontinued is True
    assert "case_diameter_mm" not in s
    assert s["case_width_mm"] == 27.4 and s["case_length_mm"] == 45.6 and s["lug_to_lug_mm"] == 45.6
    assert s["thickness_mm"] == 8.5 and s["water_resistance_m"] == 30 and s["power_reserve_h"] == 42
    assert s["caliber"] == "822" and s["movement"] == "Manual winding"


# ------------------------------------------------------------------ Breitling

def test_breitling_sitemap():
    links = SOURCES["breitling"].parse_listing("x", read("breitling_sitemap.xml")).products
    assert [(l.variant_ref, l.case_ref, l.family) for l in links] == [
        ("AB0137211B1P1", "AB0137211", "navitimer"), ("AB0137211C1A1", "AB0137211", "navitimer"),
        ("A77310101A1A1", "A77310101", "chronomat")]


def test_breitling_product():
    url = "https://www.breitling.com/us-en/watches/navitimer/navitimer-b01-chronograph-46-my22/AB0137211B1P1/"
    p = SOURCES["breitling"].parse_product(url, read("breitling_AB0137211B1P1.html"))
    assert p.title == "Navitimer B01 Chronograph 46" and p.case_ref == "AB0137211"
    assert specs(p) == {
        "case_diameter_mm": 46, "thickness_mm": 13.95, "lug_width_mm": 24, "water_resistance_m": 30,
        "case_material": "Stainless steel", "bezel": "Bidirectional, slide rule",
        "crystal": "Cambered sapphire, glareproofed both sides", "power_reserve_h": 70,
        "caliber": "Breitling 01", "movement": "Self-winding mechanical",
        "case_back": "display", "frequency_vph": 28800, "jewels": 47,
    }                                   # the 99 mm decoy outside the Dimensions section is ignored


# ------------------------------------------------------------------ Cartier

def test_cartier_sitemap():
    links = SOURCES["cartier"].parse_listing("x", read("cartier_sitemap.xml")).products
    assert [(l.variant_ref, l.family) for l in links] == [("W2SA0033", "santos-de-cartier"), ("WGBB0049", "ballon-de-cartier")]


def test_cartier_rectangular_and_round():
    src = SOURCES["cartier"]
    santos = src.parse_product("https://www.cartier.com/en-gb/watches/collections/santos-de-cartier/"
                               "santos-de-cartier-watch-CRW2SA0033", read("cartier_CRW2SA0033.html"))
    s = specs(santos)
    assert santos.title == "Santos de Cartier watch, small model W2SA0033"
    assert s["case_width_mm"] == 27 and s["case_length_mm"] == 34.5 and s["thickness_mm"] == 7.08
    assert s["water_resistance_m"] == 30 and s["movement"] == "Quartz movement" and "case_diameter_mm" not in s
    ballon = src.parse_product("https://www.cartier.com/en-gb/watches/collections/ballon-de-cartier/"
                               "ballon-bleu-de-cartier-watch-CRWGBB0049", read("cartier_CRWGBB0049.html"))
    b = specs(ballon)
    assert ballon.title == "Ballon Bleu de Cartier watch, 42 mm WGBB0049"
    assert b["case_diameter_mm"] == 42.1 and b["thickness_mm"] == 13 and b["power_reserve_h"] == 40
    assert b["case_material"] == "Rose gold" and "case_length_mm" not in b
