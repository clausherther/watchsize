"""Normalise free-text bracelet / clasp / movement wording into comparable categories.
The original wording is always kept alongside (observation.raw, *_details attributes)."""
from __future__ import annotations

import re


def _has(text: str, *words: str) -> bool:
    return any(re.search(w, text, re.I) for w in words)


def strap_type(text: str | None) -> str | None:
    """'bracelet' | 'rubber' | 'leather' | 'textile' | 'other'."""
    if not text:
        return None
    t = text.lower()
    if _has(t, r"rubber", r"oysterflex", r"elastomer", r"caoutchouc", r"\bfkm\b", r"silicone"):
        return "rubber"
    if _has(t, r"leather", r"alligator", r"crocodile", r"calfskin", r"calf\b", r"suede", r"ostrich", r"lizard"):
        return "leather"
    if _has(t, r"fabric", r"textile", r"nato", r"canvas", r"nylon", r"velcro", r"jacquard", r"woven", r"cordura"):
        return "textile"
    if _has(t, r"bracelet", r"\blinks?\b", r"mesh", r"oyster\b", r"jubilee", r"president", r"milanese",
           r"steel\b", r"titanium", r"gold\b", r"ceramic"):
        return "bracelet"
    return "other"


_MATERIALS = [
    (r"oystersteel|stainless steel|\bsteel\b", "steel"),
    (r"titanium|rlx titanium", "titanium"),
    (r"yellow gold|everose|rose gold|pink gold|red gold|white gold|sedna|moonshine|\bgold\b", "gold"),
    (r"platinum", "platinum"),
    (r"ceramic", "ceramic"),
    (r"bronze", "bronze"),
    (r"rubber|oysterflex|elastomer", "rubber"),
    (r"alligator", "alligator leather"),
    (r"crocodile", "crocodile leather"),
    (r"calfskin|calf\b|leather", "leather"),
    (r"fabric|textile|nato|canvas|nylon|jacquard", "fabric"),
]


def strap_material(text: str | None) -> str | None:
    """Main material(s) of the strap/bracelet, e.g. 'steel', 'steel + gold', 'alligator leather'."""
    if not text:
        return None
    found = []
    for pat, name in _MATERIALS:
        if re.search(pat, text, re.I) and name not in found:
            found.append(name)
    if "gold" in found and re.search(r"two-tone|rolesor|and (yellow|rose|white|pink|everose) gold|gold/steel|steel and", text, re.I):
        return "steel + gold"
    return found[0] if found else None


def clasp_type(text: str | None) -> str | None:
    """'folding clasp' | 'pin buckle' | 'other'."""
    if not text:
        return None
    t = text.lower()
    if _has(t, r"fold", r"deploy", r"oysterclasp", r"oysterlock", r"crownclasp", r"butterfly", r"clasp"):
        return "folding clasp"
    if _has(t, r"pin buckle", r"ardillon", r"tang buckle", r"\bbuckle\b"):
        return "pin buckle"
    return "other"


_ADJUST = [
    (r"glidelock", "Glidelock"),
    (r"easylink", "Easylink"),
    (r"t-?fit", "T-fit"),
    (r"comfort setting|comfort adjust", "comfort setting"),
    (r"diver(?:'s)? extension|diving extension|fliplock", "diver extension"),
    (r"micro-?adjust|rapid adjustment|quick adjust|fine adjust", "micro-adjust"),
    (r"extension link", "extension link"),
]


def clasp_adjustment(text: str | None) -> str | None:
    """On-the-wrist length adjustment systems named in the text, comma-separated (None if none)."""
    if not text:
        return None
    found = [name for pat, name in _ADJUST if re.search(pat, text, re.I)]
    if "Easylink" in found and "extension link" in found:
        found.remove("extension link")
    if "micro-adjust" in found and ("T-fit" in found or "Glidelock" in found):
        found.remove("micro-adjust")     # T-fit / Glidelock *are* the brand's micro-adjust system
    return ", ".join(dict.fromkeys(found)) or None


def interchangeable(text: str | None) -> str | None:
    if not text:
        return None
    if re.search(r"interchangeab|quick[- ]?release|quick[- ]?change|easily change|quickswitch|easy strap", text, re.I):
        return "yes"
    return None


_FUNCTIONS = [
    (r"perpetual calendar|quantième perpétuel", "perpetual calendar"),
    (r"annual calendar", "annual calendar"),
    (r"chronograph|flyback", "chronograph"),
    (r"\bgmt\b|dual time|second time zone|2nd time zone|world ?time", "GMT / world time"),
    (r"moon ?phases?|phases? (de|of the) (la )?lune|lunar phase", "moon phase"),
    (r"power[- ]reserve indicat", "power reserve indicator"),
    (r"tourbillon", "tourbillon"),
    (r"alarm|memovox", "alarm"),
    (r"minute repeater|repeater", "repeater"),
    (r"small seconds|petite seconde", "small seconds"),
    (r"\bday\b|day-date", "day"),
    (r"\bdate\b|calendar aperture|date a aiguille|pointer date", "date"),
]


def functions(text: str | None) -> str | None:
    """Complications found in the text, in a fixed order, comma-separated."""
    if not text:
        return None
    found = [name for pat, name in _FUNCTIONS if re.search(pat, text, re.I)]
    return ", ".join(dict.fromkeys(found)) or None


def certification(text: str | None) -> str | None:
    if not text:
        return None
    if re.search(r"superlative chronometer", text, re.I):
        return "Superlative Chronometer"
    if re.search(r"master chronometer|metas", text, re.I):
        return "Master Chronometer (METAS)"
    if re.search(r"\bcosc\b|certified chronometer|chronometer[- ]certified|chronometer", text, re.I):
        return "COSC chronometer"
    return None


def crown(text: str | None) -> str | None:
    if not text:
        return None
    if re.search(r"non[- ]screw|push[- ]pull", text, re.I):
        return "push-pull"
    if re.search(r"screw[- ]?(down|in|locked)|screwed|twinlock|triplock", text, re.I):
        return "screw-down"
    return None


def case_back(text: str | None) -> str | None:
    if not text:
        return None
    if re.search(r"sapphire|transparent|see-?through|display|open(ed)? case ?back|exhibition", text, re.I):
        return "display"
    if re.search(r"solid|closed|screw-?down case ?back|screwed|standard|steel", text, re.I):
        return "solid"
    return None
