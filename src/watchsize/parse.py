"""HTML parsers for Chrono24 pages: listing detail, catalog (ref-XXXX) page, search results, model pages.

All return plain dataclasses; nothing here touches the network or the database.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

# ------------------------------------------------------------------ value parsing

_NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?")


def _num(s: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    return float(s)


def numbers(text: str) -> list[float]:
    return [_num(m) for m in _NUM.findall(text)]


def _round(x: float, nd: int = 2) -> float:
    return round(x + 0.0, nd)


def _is_inches(text: str) -> bool:
    return bool(re.search(r'(\bin\b|inch|")', text, re.I)) and "mm" not in text.lower()


def parse_case_diameter(text: str) -> tuple[float | None, float | None]:
    """'41 mm' -> (41, None); '41.0 x 48.0 mm' -> (41, 48). Second number is lug-to-lug for round cases."""
    nums = numbers(text)
    if not nums:
        return None, None
    if _is_inches(text):
        nums = [n * 25.4 for n in nums]
    d = nums[0]
    if not 15 <= d <= 60:
        return None, None
    l2l = None
    if len(nums) >= 2 and d < nums[1] <= d + 25:
        l2l = nums[1]
    return _round(d), (_round(l2l) if l2l else None)


def parse_mm(text: str, lo: float, hi: float) -> float | None:
    nums = numbers(text)
    if not nums:
        return None
    v = nums[0] * (25.4 if _is_inches(text) else 1)
    return _round(v) if lo <= v <= hi else None


def parse_water_resistance(text: str) -> float | None:
    t = text.lower()
    if "not water" in t or "no water" in t:
        return None
    nums = numbers(t)
    if not nums:
        return None
    v = nums[0]
    if "atm" in t or "bar" in t:
        v *= 10
    elif "ft" in t or "feet" in t:
        v = round(v * 0.3048 / 10) * 10
    return v if 10 <= v <= 12000 else None


def parse_power_reserve(text: str) -> float | None:
    nums = numbers(text)
    if not nums:
        return None
    v = nums[0] * (24 if re.search(r"\bday", text, re.I) else 1)
    return v if 10 <= v <= 2000 else None


def parse_frequency(text: str) -> float | None:
    nums = numbers(text)
    if not nums:
        return None
    v = nums[0]
    if re.search(r"hz", text, re.I):
        v *= 7200
    return v if 3600 <= v <= 72000 else None


def parse_int(text: str, lo: int, hi: int) -> float | None:
    nums = numbers(text)
    if not nums:
        return None
    v = nums[0]
    return v if lo <= v <= hi and v == int(v) else None


def parse_caliber(text: str) -> str | None:
    """'Rolex 3135' / '3135, Manufacture Rolex' / 'Cal. 3235' -> '3135' / '3235'."""
    t = re.sub(r"(?i)\b(cal(iber|ibre)?\.?|manufacture|rolex)\b", " ", text)
    m = re.search(r"\b([A-Z]{0,4}\s?\d{2,5}(?:[./-]?[A-Z0-9]{1,4})?)\b", t.upper())
    return m.group(1).replace(" ", "") if m else None


def clean_text(text: str) -> str | None:
    t = re.sub(r"\s+", " ", text).strip()
    return t or None


# Spec-table label -> list of (attribute, parser) where parser returns num or text.
def _specs_from_rows(rows: dict[str, str]) -> dict[str, tuple[float | None, str | None, str]]:
    out: dict[str, tuple[float | None, str | None, str]] = {}

    def put_num(attr, v, raw):
        if v is not None:
            out[attr] = (v, None, raw)

    def put_text(attr, v, raw):
        if v:
            out[attr] = (None, v, raw)

    if raw := rows.get("Case diameter"):
        d, l2l = parse_case_diameter(raw)
        put_num("case_diameter_mm", d, raw)
        put_num("lug_to_lug_mm", l2l, raw)
    if raw := rows.get("Thickness"):
        put_num("thickness_mm", parse_mm(raw, 3, 25), raw)
    if raw := rows.get("Lug width"):          # not offered by Chrono24 today; parsed if it ever appears
        put_num("lug_width_mm", parse_mm(raw, 8, 30), raw)
    if raw := rows.get("Water resistance"):
        put_num("water_resistance_m", parse_water_resistance(raw), raw)
    if raw := rows.get("Power reserve"):
        put_num("power_reserve_h", parse_power_reserve(raw), raw)
    if raw := rows.get("Number of jewels"):
        put_num("jewels", parse_int(raw, 1, 120), raw)
    if raw := rows.get("Frequency"):
        put_num("frequency_vph", parse_frequency(raw), raw)
    if raw := rows.get("Caliber/movement"):
        put_text("caliber", parse_caliber(raw), raw)
    if raw := rows.get("Base caliber"):
        put_text("base_caliber", parse_caliber(raw), raw)
    if raw := rows.get("Movement"):
        put_text("movement", clean_text(raw), raw)
    if raw := rows.get("Case material"):
        put_text("case_material", clean_text(raw), raw)
    if raw := rows.get("Bezel material"):
        put_text("bezel_material", clean_text(raw), raw)
    if raw := rows.get("Crystal"):
        put_text("crystal", clean_text(raw), raw)
    return out


# ------------------------------------------------------------------ page helpers

def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _spec_rows(soup: BeautifulSoup) -> dict[str, tuple[str, object]]:
    """All <tr><th scope=row>Label</th><td>Value</td></tr> rows; first occurrence of each label wins."""
    rows: dict[str, tuple[str, object]] = {}
    for tr in soup.select("table tr"):
        th = tr.find("th", attrs={"scope": "row"})
        td = tr.find("td")
        if not th or not td:
            continue
        label = clean_text(th.get_text(" "))
        # Condition/Scope cells contain tooltips; take only the leading text node block.
        value = clean_text(td.get_text(" "))
        if label and value and label not in rows:
            rows[label] = (value, td)
    return rows


# ------------------------------------------------------------------ listing page

@dataclass
class ListingPage:
    listing_id: int | None
    is_listing: bool
    ref_raw: str | None
    collection_id: int | None
    location: str | None
    dealer_slug: str | None
    specs: dict[str, tuple[float | None, str | None, str]] = field(default_factory=dict)

    @property
    def in_us(self) -> bool:
        return bool(self.location and self.location.startswith("United States"))


_DEALER = re.compile(r"/dealer/([a-z0-9][a-z0-9_-]*)/", re.I)


def parse_listing(html: str, url: str = "") -> ListingPage:
    soup = _soup(html)
    rows = _spec_rows(soup)
    m = re.search(r"--id(\d+)\.htm", url) or None
    canon = soup.find("link", rel="canonical")
    if canon and (cm := re.search(r"--id(\d+)\.htm", canon.get("href", ""))):
        m = cm
    listing_id = int(m.group(1)) if m else None

    collection_id = None
    if "Collection" in rows:
        a = rows["Collection"][1].find("a")
        if a and (mm := re.search(r"--mod(\d+)\.htm", a.get("href", ""))):
            collection_id = int(mm.group(1))

    dealers = Counter(s.lower() for s in _DEALER.findall(html))
    dealer_slug = dealers.most_common(1)[0][0] if dealers else None

    return ListingPage(
        listing_id=listing_id,
        is_listing="Listing code" in rows,
        ref_raw=rows.get("Reference number", (None,))[0],
        collection_id=collection_id,
        location=rows.get("Location", (None,))[0],
        dealer_slug=dealer_slug,
        specs=_specs_from_rows({k: v[0] for k, v in rows.items()}),
    )


# ------------------------------------------------------------------ catalog (reference) page

@dataclass
class CatalogPage:
    is_reference: bool
    ref: str | None
    model: str | None
    title: str | None
    aliases: list[str]
    ref_links: set[str]
    specs: dict[str, tuple[float | None, str | None, str]] = field(default_factory=dict)


def parse_catalog(html: str, brand_c24_slug: str) -> CatalogPage:
    soup = _soup(html)
    rows = _spec_rows(soup)
    title = None
    if soup.title and soup.title.string:
        title = clean_text(soup.title.string.split("|")[0])
    aliases = []
    if alt := rows.get("Alternative reference numbers"):
        aliases = [clean_text(a) for a in alt[0].split(",") if clean_text(a)]
    # Aggregated values like 'Gold/Steel, Steel, White gold' mix several listings; keep single-valued ones only.
    single = {k: v[0] for k, v in rows.items() if "," not in v[0] or k == "Frequency"}
    specs = _specs_from_rows(single)
    links = {
        m.group(1).upper()
        for m in re.finditer(rf'href="(?:https://www\.chrono24\.com)?/{re.escape(brand_c24_slug)}/ref-([a-z0-9]+)\.htm"', html, re.I)
    }
    ref = rows.get("Reference number", (None,))[0]
    return CatalogPage(
        is_reference=ref is not None and "Model" in rows and "Listing code" not in rows,
        ref=ref,
        model=rows.get("Model", (None,))[0],
        title=title,
        aliases=aliases,
        ref_links=links,
        specs=specs,
    )


# ------------------------------------------------------------------ search results / model pages

@dataclass
class SearchHit:
    listing_id: int
    url: str
    texts: list[str]          # title / subtitle strings that may contain a reference number


@dataclass
class SearchPage:
    total: int | None
    hits: list[SearchHit]
    ref_links: set[str]


def _iter_ld(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _iter_ld(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_ld(v)


def parse_search(html: str, brand_c24_slug: str) -> SearchPage:
    soup = _soup(html)
    total = None
    if m := re.search(r"([\d,]+)\s*listings", html):
        total = int(m.group(1).replace(",", ""))

    texts: dict[int, list[str]] = {}
    order: list[int] = []
    urls: dict[int, str] = {}

    def add(lid: int, url: str, text: str | None):
        if lid not in texts:
            texts[lid] = []
            order.append(lid)
            urls[lid] = url
        if text and text not in texts[lid]:
            texts[lid].append(text)

    for a in soup.select('a[href*="--id"]'):
        href = a.get("href", "")
        m = re.search(r"--id(\d+)\.htm", href)
        if not m or f"/{brand_c24_slug}/" not in href:
            continue
        lid = int(m.group(1))
        url = href if href.startswith("http") else "https://www.chrono24.com" + href
        ps = [clean_text(p.get_text(" ")) for p in a.find_all("p")[:2]]
        add(lid, url, " ".join(p for p in ps if p) or None)

    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_ld(data):
            if node.get("@type") == "Offer" and "url" in node:
                m = re.search(r"--id(\d+)\.htm", node["url"])
                if m and f"/{brand_c24_slug}/" in node["url"]:
                    add(int(m.group(1)), node["url"], clean_text(node.get("name", "")))

    ref_links = {
        m.group(1).upper()
        for m in re.finditer(rf'/{re.escape(brand_c24_slug)}/ref-([a-z0-9]+)\.htm', html, re.I)
    }
    return SearchPage(
        total=total,
        hits=[SearchHit(lid, urls[lid], texts[lid]) for lid in order],
        ref_links=ref_links,
    )
