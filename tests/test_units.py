from pathlib import Path

import pytest

from watchsize import refs
from watchsize.fetch import looks_like_challenge
from watchsize.parse import (parse_case_diameter, parse_catalog, parse_frequency, parse_listing,
                             parse_power_reserve, parse_search, parse_water_resistance, parse_caliber)
from watchsize.resolve import classify, pick

FX = Path(__file__).parent / "fixtures"


def read(name):
    return (FX / name).read_text()


@pytest.mark.parametrize("raw,norm,base", [
    ("126300", "126300", "126300"),
    ("M126300-0001", "126300-0001", "126300"),
    ("126300 - 0001", "126300-0001", "126300"),
    ("Ref. 16234", "16234", "16234"),
    ("126334 LN", "126334LN", "126334LN"),
    ("86349safubl", "86349SAFUBL", "86349SAFUBL"),
    ("1601", "1601", "1601"),
    ("2018", None, None),
    ("Datejust", None, None),
    ("", None, None),
])
def test_rolex_refs(raw, norm, base):
    assert refs.rolex_normalize(raw) == norm
    assert refs.rolex_base(raw) == base


def test_rolex_candidates_from_titles():
    assert refs.rolex_candidates("Rolex Datejust 1988 Ref. 16234 / 36mm / Excellent Example") == {"16234"}
    assert refs.rolex_candidates("Datejust 31mm 178240 Black Index 1.6ct Diamond Bezel") == {"178240"}
    assert refs.rolex_candidates("Rolex Datejust 2026 Wimbledon Dial") == set()
    assert refs.rolex_candidates("M126334-0001 full set") == {"126334"}


@pytest.mark.parametrize("text,expected", [
    ("41 mm", (41, None)), ("41 x 48 mm", (41, 48)), ("41.0 x 48.0 mm", (41, 48)),
    ("36,5 mm", (36.5, None)), ("1.61 in", (40.89, None)), ("41 x 41 mm", (41, None)), ("410 mm", (None, None)),
])
def test_case_diameter(text, expected):
    assert parse_case_diameter(text) == expected


def test_other_values():
    assert parse_water_resistance("10 ATM") == 100
    assert parse_water_resistance("100 m") == 100
    assert parse_water_resistance("330 ft") == 100
    assert parse_water_resistance("Not water-resistant") is None
    assert parse_power_reserve("70 h") == 70
    assert parse_power_reserve("3 days") == 72
    assert parse_frequency("28800 A/h") == 28800
    assert parse_frequency("28,800 A/h") == 28800
    assert parse_frequency("4 Hz") == 28800
    assert parse_caliber("Rolex 3135") == "3135"
    assert parse_caliber("3135, Manufacture Rolex") == "3135"
    assert parse_caliber("Cal. 3235") == "3235"


def test_parse_listing():
    p = parse_listing(read("listing_48940030.html"), "https://www.chrono24.com/rolex/x--id48940030.htm")
    assert p.is_listing and p.in_us
    assert p.listing_id == 48940030
    assert p.ref_raw == "126300"
    assert p.collection_id == 45
    assert p.dealer_slug == "bondtimepieces"
    s = {k: (v[0] if v[0] is not None else v[1]) for k, v in p.specs.items()}
    assert s == {
        "case_diameter_mm": 41, "thickness_mm": 12.0, "water_resistance_m": 100,
        "power_reserve_h": 70, "jewels": 31, "frequency_vph": 28800,
        "caliber": "3235", "base_caliber": "3135", "movement": "Automatic",
        "case_material": "Steel", "crystal": "Sapphire crystal",
    }


def test_parse_listing_l2l():
    p = parse_listing(read("listing_47657721.html"))
    assert p.listing_id == 47657721
    assert p.specs["case_diameter_mm"][0] == 41
    assert p.specs["lug_to_lug_mm"][0] == 48
    assert "thickness_mm" not in p.specs


def test_parse_catalog():
    c = parse_catalog(read("catalog_126300.html"), "rolex")
    assert c.is_reference and c.ref == "126300" and c.model == "Datejust"
    assert c.title == "Rolex Datejust 41 126300"
    assert "126300-0001" in c.aliases and len(c.aliases) == 10
    assert c.ref_links == {"126331", "126333", "126334"}
    # multi-valued aggregates (case material, dial) are ignored; single values kept
    assert "case_material" not in c.specs
    assert c.specs["case_diameter_mm"][0] == 41 and c.specs["lug_to_lug_mm"][0] == 48
    assert c.specs["caliber"][1] == "3235"


def test_parse_search():
    s = parse_search(read("search_snippet.html"), "rolex")
    assert s.total == 21481
    ids = [h.listing_id for h in s.hits]
    assert ids[:2] == [47681549, 48499199] and 48714170 in ids
    hit = next(h for h in s.hits if h.listing_id == 48714170)
    assert any("16234" in t for t in hit.texts)
    assert s.ref_links == {"126300"}


def test_challenge_detection():
    assert looks_like_challenge(403, read("challenge.html"))
    assert looks_like_challenge(200, read("challenge.html"))
    # Normal pages contain Cloudflare's background script path; must not trip the detector.
    assert not looks_like_challenge(200, read("catalog_126300.html") + " " * 200000)
    assert looks_like_challenge(429, "")


def test_pick_and_classify():
    v, n, c = pick([12.0, 12.0, 11.7, 12.0], "num", 0.15)
    assert v == 12.0 and n == 3          # 11.7 is outside the thickness tolerance
    assert {"value": 11.7, "dealers": 1} in c
    v, n, _ = pick([41, 41, 40, 41, 36], "num", 0.3)
    assert v == 41 and n == 3
    assert classify(5, 3) == "probable"  # 60%: not enough for confirmed
    assert classify(5, 2) == "disputed"
    assert classify(4, 3) == "confirmed"
    assert classify(3, 2) == "probable"
    assert classify(1, 1) == "single"
    v, n, _ = pick(["Steel", "steel", "Gold/Steel"], "text", 0)
    assert v == "Steel" and n == 2
