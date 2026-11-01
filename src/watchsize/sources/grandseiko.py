"""grand-seiko.com

Discovery: the US sitemap (/vendor/sitemap?xml=us-enGrandSeikoSitemap1.xml) lists every product page,
  https://www.grand-seiko.com/us-en/collections/sbga465g     (code SBGA465G; reference SBGA465)
The trailing G marks the global version of a reference; each reference is its own case.
Product page: <table> rows of <th>Label:</th><td>value</td>:
  Case size: "Diameter 40.0mm Lug-to-lug 46.6mm Thickness 12.3mm", Band width: "20mm" (= lug width),
  Exterior (case material), Case back, Glass Material, Clasp type, Caliber no. ("9R65 Instructions"),
  Movement Type, Power reserve, Water resistance ("10 bar"), Weight, Other details ("30 jewels").
The US pages show no price and no gender. Images: the product PNG
  /us-en/-/media/Images/Product--Image/All/GrandSeiko/<date path>/<CODE>/<CODE>.png (front, 1102 px);
other photos of the watch are under .../collections/Products/... (lifestyle).
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.grand-seiko.com"
_PRODUCT = re.compile(r"^https://www\.grand-seiko\.com/us-en/collections/(s[a-z]{3}\d{3}[a-z]?)/?$", re.I)


class GrandSeiko(Source):
    slug = "grandseiko"
    name = "Grand Seiko"
    candidate = re.compile(r"grand-seiko\.com/us-en/collections/s[a-z]{3}\d", re.I)

    def start_urls(self):
        return [BASE + "/vendor/sitemap?xml=us-enGrandSeikoSitemap1.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        code = m.group(1).upper()
        case = re.sub(r"(\d)[A-Z]$", r"\1", code)                 # SBGA465G -> SBGA465
        return ProductLink(url=url.rstrip("/"), variant_ref=code, case_ref=case)

    def parse_listing(self, url, body):
        out = Listing()
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
            if link := self.link_for(loc.replace("&amp;", "&")):
                out.products.append(link)
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        rows: dict[str, str] = {}
        for tr in soup.find_all("tr"):
            th, td = tr.find("th"), tr.find("td")
            if th and td:
                k, v = V.clean(th.get_text(" ")), V.clean(td.get_text(" "))
                if k and v and k.rstrip(":") not in rows:
                    rows[k.rstrip(":")] = v
        size = rows.get("Case size")
        if not size:
            return None
        g = rows.get

        specs: dict = {}
        for attr, label, fn in (("case_diameter_mm", "Diameter", V.diameter), ("lug_to_lug_mm", "Lug-to-lug", V.lug_to_lug),
                                ("thickness_mm", "Thickness", V.thickness)):
            m = re.search(label + r"\s*([\d.,]+\s*mm)", size, re.I)
            put_num(specs, attr, fn(m.group(1)) if m else None, m.group(0) if m else None)
        m = re.search(r"(?:Width|Case width)\s*([\d.,]+\s*mm)", size, re.I)       # rectangular cases, if any
        if m and "case_diameter_mm" not in specs:
            put_num(specs, "case_width_mm", V.diameter(m.group(1)), m.group(0))
        put_num(specs, "lug_width_mm", V.lug_width(g("Band width")), g("Band width"))
        put_num(specs, "weight_g", V.weight_g(g("Weight")), g("Weight"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(g("Water resistance")), g("Water resistance"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(g("Power reserve")), g("Power reserve"))
        cal = g("Caliber no.")
        m = re.match(r"\s*([0-9][A-Z0-9]{2,4})\b", cal or "")
        put_text(specs, "caliber", m.group(1) if m else None, cal)
        put_text(specs, "movement", g("Movement Type"), g("Movement Type"))
        put_text(specs, "case_material", g("Exterior"), g("Exterior"))
        put_text(specs, "crystal", g("Glass Material"), g("Glass Material"))
        put_text(specs, "case_back", norm.case_back(g("Case back")), g("Case back"))
        other = g("Other details / Features") or ""
        m = re.search(r"(\d+)\s*jewels", other, re.I)
        put_num(specs, "jewels", V.count(m.group(1), 1, 120) if m else None, m.group(0) if m else None)
        fn_text = " ".join(x for x in (other, g("Movement Type")) if x) or None
        put_text(specs, "functions", norm.functions(fn_text), fn_text)

        vspecs: dict = {}
        band = g("Band material") or g("Band") or g("Strap material")
        fill_strap(vspecs, band, g("Clasp type"))
        title = f"Grand Seiko {link.case_ref}"
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title, family=link.family,
                       gender=None, specs=specs, variant_specs=vspecs)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        code = re.escape(link.variant_ref)
        images = []
        for m in re.finditer(r"(?:https://www\.grand-seiko\.com)?(/us-en/-/media/Images/Product--Image/[^\"'\s?]*/" + code
                             + r"/" + code + r"\.png)", html, re.I):
            images.append(Image(BASE + m.group(1), "front", "product"))
        case = re.escape(link.case_ref)
        for m in re.finditer(r"(?:https://www\.grand-seiko\.com)?(/us-en/-/media/Images/GlobalEn/GrandSeiko/Home/collections/Products/"
                             r"[^\"'\s?]*" + case + r"[^\"'\s?/]*\.jpg)", html, re.I):
            images.append(Image(BASE + m.group(1), "lifestyle", m.group(1).rsplit("/", 1)[-1]))
        return ordered_images(images)
