"""Variant-level details (bracelet/strap, clasp, dial, price) and the extra reference-level specs."""
from pathlib import Path

import pytest

from watchsize import norm
from watchsize.sources import SOURCES

FX = Path(__file__).parent / "fixtures"
read = lambda n: (FX / n).read_text()


def vals(d):
    return {k: (v[0] if v[0] is not None else v[1]) for k, v in d.items()}


# ------------------------------------------------------------------ normalisers

@pytest.mark.parametrize("fn,text,expected", [
    (norm.strap_type, "Oyster, three-piece solid links; Oystersteel", "bracelet"),
    (norm.strap_type, "Oysterflex; Flexible metal blades overmoulded with high-performance elastomer", "rubber"),
    (norm.strap_type, "Alligator large scales", "leather"),
    (norm.strap_type, "Black fabric strap", "textile"),
    (norm.strap_type, None, None),
    (norm.strap_material, "Oyster, three-piece solid links; Oystersteel", "steel"),
    (norm.strap_material, "Jubilee, five-piece links; Oystersteel and yellow gold", "steel + gold"),
    (norm.strap_material, "Alligator leather", "alligator leather"),
    (norm.strap_material, "Strap, Leather strap", "leather"),
    (norm.clasp_type, "Folding Oysterclasp with Easylink 5 mm comfort extension link", "folding clasp"),
    (norm.clasp_type, "Foldover clasp with comfort setting and diver extension", "folding clasp"),
    (norm.clasp_type, "steel ardillon buckle", "pin buckle"),
    (norm.clasp_type, "With buckle", "pin buckle"),
    (norm.clasp_adjustment, "Folding Oysterclasp with Easylink 5 mm comfort extension link", "Easylink"),
    (norm.clasp_adjustment, "Folding Oysterlock safety clasp with Rolex Glidelock extension system", "Glidelock"),
    (norm.clasp_adjustment, "with TUDOR “T-fit” rapid adjustment clasp", "T-fit"),
    (norm.clasp_adjustment, "Foldover clasp with comfort setting and diver extension", "comfort setting, diver extension"),
    (norm.clasp_adjustment, "Pin buckle", None),
    (norm.interchangeable, "Crafted with quick-release technology for seamless strap interchangeability", "yes"),
    (norm.interchangeable, "Both straps are fitted with the QuickSwitch system", "yes"),
    (norm.interchangeable, "Alligator leather", None),
    (norm.functions, "Date, Day, Hour - Minute, Seconds, Moon phase, Month", "moon phase, day, date"),
    (norm.functions, "Chronograph, small seconds, date", "chronograph, small seconds, date"),
    (norm.functions, "Hours, minutes, seconds", None),
    (norm.certification, "Superlative Chronometer (official chronometer certification + Rolex certification)",
     "Superlative Chronometer"),
    (norm.certification, "Master Chronometer certified by METAS", "Master Chronometer (METAS)"),
    (norm.certification, "chronometer-certified by the COSC", "COSC chronometer"),
    (norm.crown, "Screw-down, Twinlock double waterproofness system", "screw-down"),
    (norm.crown, "Screw-in crown, water-resistant to", "screw-down"),
    (norm.crown, "Push-pull crown", "push-pull"),
    (norm.case_back, "Sapphire crystal case back", "display"),
    (norm.case_back, "Screw-down case back", "solid"),
])
def test_norm(fn, text, expected):
    assert fn(text) == expected


# ------------------------------------------------------------------ per brand

def test_rolex_variant_and_price():
    p = SOURCES["rolex"].parse_product("https://www.rolex.com/en-us/watches/datejust/m126300-0001",
                                       read("rolex_m126300-0001.html"))
    v = vals(p.variant_specs)
    assert v["strap_type"] == "bracelet" and v["strap_material"] == "steel"
    assert v["clasp_type"] == "folding clasp" and v["clasp_adjustment"] == "Easylink"
    assert v["dial"] == "Bright blue"
    assert p.price == (8950.0, "USD") and p.sibling_prices == {}
    assert p.title == "Rolex Datejust 41 watch: Oystersteel"          # first Product block still names it


def test_omega_variant_price_and_siblings():
    url = ("https://www.omegawatches.com/en-us/watch-omega-seamaster-diver-300m-co-axial-master-chronometer-"
           "42-mm-21030422001001")
    p = SOURCES["omega"].parse_product(url, read("omega_21030422001001.html"))
    v = vals(p.variant_specs)
    assert v["strap_type"] == "bracelet" and v["strap_material"] == "steel" and v["dial"] == "Black"
    assert v["clasp_type"] == "folding clasp" and v["clasp_adjustment"] == "comfort setting, diver extension"
    assert p.price == (6700.0, "USD")
    assert p.sibling_prices["210.30.42.20.01.023"] == (8600.0, "USD") and len(p.sibling_prices) == 5
    assert vals(p.specs)["certification"] == "Master Chronometer (METAS)"


def test_tudor_prices_for_self_and_siblings():
    p = SOURCES["tudor"].parse_product("https://www.tudorwatch.com/en/watch-family/daring-watches/m79360n-0024",
                                       read("tudor_m79360n-0024.html"))
    assert p.price == (6625.0, "USD")
    assert p.sibling_prices == {"79360N-0001": (6400.0, "USD")}      # objectID 1,000+ chars after the price
    v = vals(p.variant_specs)
    assert v["strap_type"] == "bracelet" and v["clasp_adjustment"] == "T-fit"   # not also "micro-adjust"


def test_longines_price_crown_certification():
    p = SOURCES["longines"].parse_product("https://www.longines.com/en-us/p/watch-longines-spirit-pilot-l3-809-4-93-9",
                                          read("longines_l3-809-4-93-9.html"))
    assert p.price == (2700.0, "USD")
    assert vals(p.specs)["crown"] == "screw-down"
    assert vals(p.specs)["certification"] == "COSC chronometer"     # from the product's own flag
    lady = SOURCES["longines"].parse_product("https://www.longines.com/en-us/p/watch-longines-dolcevita-l5-255-4-71-6",
                                             read("longines_l5-255-4-71-6.html"))
    assert "certification" not in lady.specs     # no flag: a "COSC" filter label elsewhere on the page doesn't count


def test_jlc_straps_tab_buckle_and_lug_width():
    p = SOURCES["jlc"].parse_product(
        "https://www.jaeger-lecoultre.com/us-en/watches/master-control/master-control-calendar-pink-gold-q4142520",
        read("jlc_q4142520.html"))
    v = vals(p.variant_specs)
    assert v["strap_type"] == "leather" and v["strap_material"] == "alligator leather"
    assert v["clasp_type"] == "pin buckle" and v["buckle_width_mm"] == 18
    assert v["strap_interchangeable"] == "yes"
    assert vals(p.specs)["lug_width_mm"] == 20                       # from "Lug width: 20mm" in the strap tab
    assert p.price == (37400.0, "USD")


def test_breitling_strap_without_clasp_text():
    p = SOURCES["breitling"].parse_product(
        "https://www.breitling.com/us-en/watches/navitimer/navitimer-b01-chronograph-46-my22/AB0137211B1P1/",
        read("breitling_AB0137211B1P1.html"))
    v = vals(p.variant_specs)
    assert v["strap_type"] == "leather" and v["buckle_width_mm"] == 20
    assert "clasp_type" not in v                 # strap wording alone says nothing about the clasp
