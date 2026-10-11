"""Reference-number normalization, per brand.

Chrono24's own catalog decides which codes belong to one case-level reference
(its ref page lists "Alternative reference numbers"); these functions only clean up
how dealers type them so lookups against the alias table hit.
"""
from __future__ import annotations

import re

_YEAR = re.compile(r"^(19|20)\d\d$")


def clean(raw: str | None) -> str | None:
    """Generic cleanup: upper-case, drop 'Ref.' prefixes and inner spaces."""
    if not raw:
        return None
    s = raw.strip().upper()
    s = re.sub(r"^(REF(ERENCE)?\.?\s*(NO\.?|NR\.?|#)?\s*)", "", s)
    s = re.sub(r"\s*([-/.])\s*", r"\1", s)   # '126300 - 0001' -> '126300-0001'
    s = re.sub(r"\s+", "", s)                # '126334 LN' -> '126334LN'
    s = s.strip(".,;:")
    return s or None


# ---------------------------------------------------------------- Rolex
_ROLEX_FULL = re.compile(r"^M?(\d{4,6}[A-Z]{0,6})(?:-(\d{4}))?$")
_ROLEX_IN_TEXT = re.compile(r"(?<![\w.])M?(\d{4,6}[A-Z]{0,6})(?:-\d{4})?(?![\w.])")


def rolex_normalize(raw: str | None) -> str | None:
    """'M126300-0001' -> '126300-0001'; '126334 LN' -> '126334LN'; junk -> None."""
    s = clean(raw)
    if not s:
        return None
    m = _ROLEX_FULL.match(s)
    if not m:
        return None
    base, suffix = m.group(1), m.group(2)
    if _YEAR.match(base):
        return None
    return f"{base}-{suffix}" if suffix else base


def rolex_base(raw: str | None) -> str | None:
    """Case-level part: '126300-0001' -> '126300'. Used for catalog URLs (never request suffixed refs)."""
    n = rolex_normalize(raw)
    return n.split("-")[0] if n else None


def rolex_candidates(text: str) -> set[str]:
    """Reference-looking tokens in free text such as a listing title."""
    out = set()
    for m in _ROLEX_IN_TEXT.finditer(text.upper()):
        base = m.group(1)
        if _YEAR.match(base):
            continue
        out.add(base)
    return out


# ---------------------------------------------------------------- dispatch
def normalize(brand: str, raw: str | None) -> str | None:
    if brand == "rolex":
        return rolex_normalize(raw)
    return clean(raw)


def base(brand: str, raw: str | None) -> str | None:
    if brand == "rolex":
        return rolex_base(raw)
    return clean(raw)


def candidates(brand: str, text: str) -> set[str]:
    if brand == "rolex":
        return rolex_candidates(text)
    return set()
