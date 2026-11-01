"""rolex.com

Discovery: the US sitemap lists every product page,
  https://www.rolex.com/en-us/watches/<family>/m<case ref>-<4 digits>
Product page: specs are <li><h5>Label</h5><p>Value</p></li> pairs; page data carries
"gender":"Man" | "Intermediate" | "Women". Rolex publishes no thickness, lug-to-lug or lug width.
Images: Cloudinary, media.rolex.com/image/upload/<transforms incl. w_N>/v1/<id>/catalogue/<year>/<kind>/m<variant>.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import (Image, Listing, Product, ProductLink, Source, cloudinary_by_kind, fill_strap,
                   ordered_images, put_num, put_text)

BASE = "https://www.rolex.com"
_PRODUCT = re.compile(r"^https://www\.rolex\.com/en-us/watches/([a-z0-9-]+)/m([0-9a-z]+)-(\d{4})/?$", re.I)
_GENDER = {"man": "men", "men": "men", "women": "women", "woman": "women", "intermediate": "intermediate"}
# media.rolex.com/.../catalogue/<year>/<kind>/m<variant>: every page has these kinds of its own watch
_IMAGE_ROLES = {
    "upright-c": "front",                              # upright on white, the main product shot
    "upright-c-shadow": "front",                       # the same with a shadow
    "raw-dial-constant-size-with-shadow": "detail",    # dial
    "bezel-constant-size-with-shadow": "detail",
    "luminescence": "detail",
    "showcase": "lifestyle",                           # in the green presentation box
}


class Rolex(Source):
    slug = "rolex"
    name = "Rolex"
    candidate = re.compile(r"rolex\.com/en-us/watches/[a-z0-9-]+/m\d", re.I)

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
        # the same rows grouped by section (Model case / Movement / Bracelet / Dial / Certification)
        sections: dict[str, dict[str, str]] = {}
        for h3 in soup.find_all("h3"):
            li = h3.find_parent("li")
            if li is None:
                continue
            d = sections.setdefault(V.clean(h3.get_text(" ")) or "", {})
            for sub in li.find_all("li"):
                h5, p = sub.find("h5", recursive=False), sub.find("p", recursive=False)
                if h5 and p:
                    k, v = V.clean(h5.get_text(" ")), V.clean(p.get_text(" "))
                    if k and v and k not in d:
                        d[k] = v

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

        mv = sections.get("Movement", {})
        put_text(specs, "functions", norm.functions(mv.get("Functions")), mv.get("Functions"))
        cert = sections.get("Certification", {}).get("Certification")
        put_text(specs, "certification", norm.certification(cert), cert)
        put_text(specs, "crown", norm.crown(rows.get("Winding crown")), rows.get("Winding crown"))
        arch = rows.get("Oyster architecture") or rows.get("Case back")
        put_text(specs, "case_back", norm.case_back(arch), arch)

        vspecs: dict = {}
        br = sections.get("Bracelet", {})
        strap = "; ".join(x for x in (br.get("Bracelet") or br.get("Strap"), br.get("Material")) if x) or None
        fill_strap(vspecs, strap, br.get("Clasp"), dial=sections.get("Dial", {}).get("Dial"))

        genders = {g.lower() for g in re.findall(r'"gender"\s*:\s*"([A-Za-z]+)"', html)}
        gender = _GENDER.get(genders.pop()) if len(genders) == 1 else None

        title = price = None
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(data, dict) and data.get("@type") == "Product":
                title = title or V.clean(str(data.get("name", "")).split(" - ")[0]) or None
                offer = data.get("offers") or {}
                if isinstance(offer, dict) and offer.get("price") and offer.get("priceCurrency") == "USD":
                    price = (float(offer["price"]), "USD")
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=gender, specs=specs, variant_specs=vspecs, price=price)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        pattern = (r"https://media\.rolex\.com/image/upload/[^\s\"'<>]*?/catalogue/\d{4}/([a-z0-9-]+)/m"
                   + re.escape(link.variant_ref.lower()) + r"(?![\w-])")
        by_kind = cloudinary_by_kind(html, pattern)
        known = [k for k in _IMAGE_ROLES if k in by_kind]
        return ordered_images([Image(by_kind[k], _IMAGE_ROLES.get(k, "other"), k)
                               for k in known + [k for k in by_kind if k not in _IMAGE_ROLES]])
