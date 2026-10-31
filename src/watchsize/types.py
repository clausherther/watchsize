"""Watch types: what kind of watch a reference is (dive, chronograph, GMT, pilot, dress).

Worked out per reference by `watchsize resolve`, in this order; a reference can have several types:
  1. collections the config names for a type (`type_families` per brand in watchsize.toml,
     e.g. Rolex submariner -> dive); the most reliable signal, as brands organise their own
     catalogues by type
  2. what the pages say: a chronograph or GMT / world-time function; for dive, 300 m+ water
     resistance or a water-resistance rating that names the watch a diver ("Diver's 200m")
  3. the name: "diver" / "GMT" / "world time" / "pilot" / "aviator" in the title or collection
  4. dress: a thin case (<= 9.5 mm) with little water resistance (<= 50 m), and none of the above
  5. collections the config excludes from a type (`not_type_families`, e.g. Breitling's Avenger
     has 300 m but isn't a dive watch)
Manual decisions (`watchsize type`) always win and survive re-resolving.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

TYPES = ("dive", "chronograph", "gmt", "pilot", "dress")
LABELS = {"dive": "Dive", "chronograph": "Chronograph", "gmt": "GMT / world time", "pilot": "Pilot", "dress": "Dress"}

DIVE_MIN_WATER_M = 300
DRESS_MAX_THICKNESS_MM = 9.5
DRESS_MAX_WATER_M = 50
_DIVE_NAME = re.compile(r"\bdiver'?s?\b|\bdive\b|plongeur", re.I)
_GMT_NAME = re.compile(r"\bGMT\b|world ?time|worldtimer|dual time|\bUTC\b", re.I)
_PILOT_NAME = re.compile(r"\bpilot'?s?\b|\baviator\b|\baviation\b|flieger", re.I)


@dataclass
class Facts:
    """What resolve knows about one reference."""
    hay: str = ""                         # lower-case family / collection names and page URLs
    title: str = ""
    functions: str | None = None          # resolved, e.g. "chronograph, date"
    water_resistance_m: float | None = None
    thickness_mm: float | None = None
    water_resistance_raw: list[str] = field(default_factory=list)   # as the pages printed it


def rule_types(f: Facts, type_families: dict[str, list[str]] | None = None,
               not_type_families: dict[str, list[str]] | None = None) -> dict[str, str]:
    """{type: reason} for one reference, from the rules (manual decisions are applied by resolve)."""
    out: dict[str, str] = {}
    hay = f.hay.lower()
    for t, fams in (type_families or {}).items():
        hit = next((x for x in fams if x.lower() in hay), None)
        if hit and t in TYPES:
            out.setdefault(t, f"collection: {hit}")
    fn = (f.functions or "").lower()
    if "chronograph" in fn:
        out.setdefault("chronograph", "function: chronograph")
    if "gmt" in fn or "world time" in fn:
        out.setdefault("gmt", "function: GMT / world time")
    if f.water_resistance_m is not None and f.water_resistance_m >= DIVE_MIN_WATER_M:
        out.setdefault("dive", f"water resistance {f.water_resistance_m:g} m")
    rated = next((r for r in f.water_resistance_raw if _DIVE_NAME.search(r or "")), None)
    if rated:
        out.setdefault("dive", f"water resistance rated: {rated}")
    if _DIVE_NAME.search(f.title or ""):
        out.setdefault("dive", "named a diver")
    if _GMT_NAME.search(f.title or ""):
        out.setdefault("gmt", "named a GMT / world-time watch")
    if _PILOT_NAME.search(f"{f.title or ''} {hay}"):
        out.setdefault("pilot", "named a pilot's watch")
    if (not out and f.thickness_mm is not None and f.thickness_mm <= DRESS_MAX_THICKNESS_MM
            and (f.water_resistance_m is None or f.water_resistance_m <= DRESS_MAX_WATER_M)):
        out["dress"] = f"thin ({f.thickness_mm:g} mm), water resistance {f.water_resistance_m or 'not given'}"
    for t, fams in (not_type_families or {}).items():
        if t in out and any(x.lower() in hay for x in fams):
            del out[t]
    return out
