"""Turning spec strings ('41 mm', '30 bar (300 metres / 1000 feet)', 'Approximately 70 hours')
into numbers in our units. Each returns None when the text doesn't hold a plausible value."""
from __future__ import annotations

import re

_NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?")


def _num(s: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        return float(s.replace(",", ""))
    return float(s.replace(",", "."))


def numbers(text: str) -> list[float]:
    return [_num(m) for m in _NUM.findall(text or "")]


def clean(text: str | None) -> str | None:
    if text is None:
        return None
    t = re.sub(r"\s+", " ", text.replace(" ", " ").replace("‑", "-")).strip()
    return t or None


def mm(text: str | None, lo: float, hi: float) -> float | None:
    """First number in text, in mm (inches converted), if lo <= value <= hi."""
    if not text:
        return None
    nums = numbers(text)
    if not nums:
        return None
    v = nums[0]
    if re.search(r"\b(in|inch|inches)\b|\"", text) and "mm" not in text:
        v *= 25.4
    return round(v, 2) if lo <= v <= hi else None


def diameter(text: str | None) -> float | None:
    return mm(text, 15, 60)


def rect(text: str | None) -> tuple[float | None, float | None]:
    """'45.6 x 27.4 mm' / '27 mm x 34.5 mm' -> (width, length): the smaller is the width."""
    if not text:
        return None, None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:mm)?\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*mm", text, re.I)
    if not m:
        return None, None
    a, b = _num(m.group(1)), _num(m.group(2))
    w, l = min(a, b), max(a, b)
    if not (12 <= w <= 60 and 15 <= l <= 75):
        return None, None
    return round(w, 2), round(l, 2)


def thickness(text: str | None) -> float | None:
    return mm(text, 2, 30)


def lug_to_lug(text: str | None) -> float | None:
    return mm(text, 25, 75)


def lug_width(text: str | None) -> float | None:
    return mm(text, 8, 30)


def weight_g(text: str | None) -> float | None:
    if not text:
        return None
    nums = numbers(text)
    return nums[0] if nums and 5 <= nums[0] <= 1000 else None


def water_resistance_m(text: str | None) -> float | None:
    """'30 bar (300 metres / 1000 feet)' -> 300; 'Waterproof to 100 metres' -> 100; '10 ATM' -> 100."""
    if not text:
        return None
    t = text.lower()
    if "not water" in t:
        return None
    m = re.search(r"(\d[\d,.]*)\s*(m|metres|meters)\b", t)
    if m:
        v = _num(m.group(1))
    else:
        nums = numbers(t)
        if not nums:
            return None
        v = nums[0]
        if re.search(r"\b(bar|atm)\b", t):
            v *= 10
        elif re.search(r"\b(ft|feet)\b", t):
            v = round(v * 0.3048 / 10) * 10
    return v if 10 <= v <= 12000 else None


def frequency_vph(text: str | None) -> float | None:
    """'28800' / '28,800 v.p.h' / "25'200 vibrations per hour" / '4 Hz' / '28800 Vph (4 Hz)'
    / '28,800 semi-oscillations/hour (4 Hz)' -> vibrations per hour."""
    if not text:
        return None
    t = re.sub(r"(\d)['’](\d{3})", r"\1\2", text)
    nums = numbers(t)
    if not nums:
        return None
    v = nums[0]
    if v < 100 and re.search(r"hz", t, re.I):         # '4 Hz' alone; '28800 Vph (4 Hz)' is already vph
        v *= 7200
    return v if 3600 <= v <= 72000 else None


def count(text: str | None, lo: int = 1, hi: int = 1000) -> float | None:
    """'47 jewels' -> 47."""
    nums = numbers(text or "")
    return nums[0] if nums and lo <= nums[0] <= hi and nums[0] == int(nums[0]) else None


def power_reserve_h(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(hours?|hrs?|h)\b", text, re.I)
    if m:
        v = _num(m.group(1))
    else:
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*days?\b", text, re.I)
        if not m:
            return None
        v = _num(m.group(1)) * 24
    return v if 10 <= v <= 2000 else None


_BRAND_WORDS = r"(?i)\b(cal(iber|ibre)?\.?|manufacture|rolex|omega|tudor|longines|blancpain|co-axial)\b"


def caliber(text: str | None) -> str | None:
    """'3235, Manufacture Rolex' -> '3235'; 'Omega 8800' -> '8800'; 'Manufacture Calibre MT5813' -> 'MT5813'."""
    if not text:
        return None
    t = re.sub(_BRAND_WORDS, " ", text).upper()
    m = re.search(r"\b([A-Z]{0,3}\d{2,5}(?:[./-]?[A-Z0-9]{1,4})?)\b", t)
    return m.group(1) if m else None
