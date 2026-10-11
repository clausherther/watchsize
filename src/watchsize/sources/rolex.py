"""rolex.com

Discovery: the US sitemap lists every product page,
  https://www.rolex.com/en-us/watches/<family>/m<case ref>-<4 digits>
Product page: specs are <li><h5>Label</h5><p>Value</p></li> pairs; page data carries
"gender":"Man" | "Intermediate" | "Women". Rolex publishes no thickness, lug-to-lug or lug width.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import values as V
from .base import Listing, Product, ProductLink, Source, put_num, put_text

BASE = "https://www.rolex.com"
_PRODUCT = re.compile(r"^https://www\.rolex\.com/en-us/watches/([a-z0-9-]+)/m([0-9a-z]+)-(\d{4})/?$", re.I)
_GENDER = {"man": "men", "men": "men", "women": "women", "woman": "women", "intermediate": "intermediate"}


class Rolex(Source):
    slug = "rolex"
    name = "Rolex"

    def start_urls(self):
        return [BASE + "/api/sm/en-us/sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        family, case, n = m.group(1).lower(), m.group(2).upper(), m.group(3)
        return ProductLink(url=url.rstrip("/"), variant_ref=f"{case}-{n}", case_ref=case, family=family)

    def parse_listing(self, url, body):
        out = Listing()
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
            if link := self.link_for(loc):
                out.products.append(link)
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        rows: dict[str, str] = {}
        for li in soup.find_all("li"):
            h5, p = li.find("h5", recursive=False), li.find("p", recursive=False)
            if h5 and p:
                label, value = V.clean(h5.get_text(" ")), V.clean(p.get_text(" "))
                if label and value and label not in rows:      # first wins: case "Material" before bracelet's
                    rows[label] = value
        if "Diameter" not in rows and "Model case" not in rows:
            return None

        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(rows.get("Diameter") or rows.get("Model case")),
                rows.get("Diameter") or rows.get("Model case"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(rows.get("Water resistance")), rows.get("Water resistance"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(rows.get("Power reserve")), rows.get("Power reserve"))
        put_text(specs, "caliber", V.caliber(rows.get("Calibre")), rows.get("Calibre"))
        put_text(specs, "movement", rows.get("Movement"), rows.get("Movement"))
        put_text(specs, "case_material", rows.get("Material"), rows.get("Material"))
        put_text(specs, "bezel", rows.get("Bezel"), rows.get("Bezel"))
        put_text(specs, "crystal", rows.get("Crystal"), rows.get("Crystal"))

        genders = {g.lower() for g in re.findall(r'"gender"\s*:\s*"([A-Za-z]+)"', html)}
        gender = _GENDER.get(genders.pop()) if len(genders) == 1 else None

        title = None
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(data, dict) and data.get("@type") == "Product":
                title = V.clean(str(data.get("name", "")).split(" - ")[0]) or None
                break
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=gender, specs=specs)
