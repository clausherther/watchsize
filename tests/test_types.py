"""Watch-type rules (watchsize/types.py)."""
from watchsize.types import Facts, rule_types

ROLEX = {"dive": ["submariner", "sea-dweller"], "gmt": ["gmt-master"]}


def test_collections_from_config():
    f = Facts(hay="submariner https://www.rolex.com/en-us/watches/submariner/m124060-0001", water_resistance_m=300)
    assert rule_types(f, ROLEX) == {"dive": "collection: submariner"}       # the collection rule is named first


def test_functions():
    assert set(rule_types(Facts(functions="chronograph, date"))) == {"chronograph"}
    assert set(rule_types(Facts(functions="GMT / world time, date"))) == {"gmt"}
    assert set(rule_types(Facts(functions="chronograph, GMT / world time"))) == {"chronograph", "gmt"}


def test_dive_from_water_resistance():
    assert "dive" in rule_types(Facts(water_resistance_m=300))
    assert "dive" not in rule_types(Facts(water_resistance_m=200))            # 200 m alone: sports watches too
    assert "dive" in rule_types(Facts(water_resistance_m=200, water_resistance_raw=["200m diver's"]))
    assert "dive" in rule_types(Facts(title="Diver 300M Seamaster"))


def test_gmt_by_name():
    assert set(rule_types(Facts(title="Navitimer B04 Chronograph GMT 46", functions="chronograph"))) == {"chronograph", "gmt"}
    assert "gmt" in rule_types(Facts(title="Overseas World Time"))


def test_pilot_by_name():
    assert set(rule_types(Facts(title="Pilot's Watch Automatic 36"))) == {"pilot"}
    assert set(rule_types(Facts(hay="pilot-watches"))) == {"pilot"}


def test_dress():
    assert set(rule_types(Facts(thickness_mm=7.6, water_resistance_m=30))) == {"dress"}
    assert rule_types(Facts(thickness_mm=7.6, water_resistance_m=100)) == {}      # thin, but a sports case
    assert "dress" not in rule_types(Facts(thickness_mm=8, functions="chronograph"))
    assert rule_types(Facts(thickness_mm=12, water_resistance_m=30)) == {}


def test_excluded_collections():
    f = Facts(hay="avenger", water_resistance_m=300)
    assert rule_types(f, {"pilot": ["avenger"]}, {"dive": ["avenger"]}) == {"pilot": "collection: avenger"}
