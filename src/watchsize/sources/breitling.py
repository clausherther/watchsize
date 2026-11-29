"""breitling.com

Discovery: /us-en/sitemap.xml lists the watch pages,
  https://www.breitling.com/us-en/watches/<collection>/<model>/<reference>/
but not all of them: in Nov 2026 it had 2 of the 9 Navitimer B02 41 variants (AB0230211B1X1, the
brown-strap one, was missing). Every product page names its "Related Products" by code only, so those
codes become links too: the same collection and model path with the other code. Breitling answers any
/us-en/watches/<x>/<y>/<code>/ with a 308 to the watch's real page, and the pipeline then keeps the
real address (and collection) it landed on.
Reference AB0137211B1P1: the last four characters are dial (B1) and strap/bracelet (P1), so
the case-level reference is AB0137211 (material, model, version).

Product page "Technical data": sections of
  <div data-test-id="Section"><p data-test-id="SectionTitle">Dimensions</p>
    <div data-test-id="NameValueWrapper-0"><p data-test-id="Name-0">Diameter</p>
      <div data-test-id="ValueBox-0"><p data-test-id="Value-0">46 mm</p></div></div> ...
Dimensions: Diameter, Thickness, Lug width (in-between lug). No lug-to-lug, no gender.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.breitling.com"
# Shop images: www-breitling.eu.saleor.cloud/media/thumbnails/products/<ref>-<kind>_<hash>_thumbnail_<1024|2048>.webp
_IMAGE_ROLES = {"soldier": "front", "back": "back", "three-quarter": "side", "lumes": "detail", "rolled-up": "other"}
_PRODUCT = re.compile(r"^https://www\.breitling\.com/us-en/watches/([a-z0-9-]+)/([a-z0-9-]+)/([A-Z0-9]{9,16})/?$")


class Breitling(Source):
    slug = "breitling"
    name = "Breitling"
    candidate = re.compile(r"breitling\.com/us-en/watches/[a-z0-9-]+/[a-z0-9-]+/[A-Z0-9]{8,}$")

    def start_urls(self):
        return [BASE + "/us-en/sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url.split("?")[0].split("#")[0])      # redirects add ?lang=...&sku=...
        if not m:
            return None
        ref = m.group(3)
        url = f"{BASE}/us-en/watches/{m.group(1)}/{m.group(2)}/{ref}/"
        return ProductLink(url=url, variant_ref=ref, case_ref=ref[:-4], family=m.group(1))

    def related(self, link: ProductLink, html: str) -> list[ProductLink]:
        """The page's "Related Products" codes (page data, else the rendered list), as links."""
        codes: list[str] = []
        m = re.search(r'"relatedProducts":\{.*?"values":\[(.*?)\]', html, re.S)
        if m:
            codes = re.findall(r'"name":"([A-Z0-9]{9,16})"', m.group(1))
        if not codes:
            m = re.search(r"<h2>\s*Related Products\s*</h2>\s*<ul>(.*?)</ul>", html, re.S | re.I)
            codes = re.findall(r"<li>\s*([A-Z0-9]{9,16})\s*</li>", m.group(1)) if m else []
        base = link.url.rsplit("/", 2)[0]                     # .../watches/<collection>/<model>
        out = []
        for code in dict.fromkeys(codes):
            if code != link.variant_ref and (rel := self.link_for(f"{base}/{code}/")):
                out.append(rel)
        return out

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
        rows: dict[str, dict[str, str]] = {}
        for sec in soup.find_all(attrs={"data-test-id": "Section"}):
            t = sec.find(attrs={"data-test-id": "SectionTitle"})
            title = V.clean(t.get_text(" ")) if t else ""
            d = rows.setdefault(title, {})
            for w in sec.find_all(attrs={"data-test-id": re.compile(r"^NameValueWrapper-")}):
                n = w.find(attrs={"data-test-id": re.compile(r"^Name-")})
                v = w.find(attrs={"data-test-id": re.compile(r"^Value-")})
                if n and v:
                    key, val = V.clean(n.get_text(" ")), V.clean(v.get_text(" "))
                    if key and val and key not in d:
                        d[key] = val
        dims, case, mv = rows.get("Dimensions", {}), rows.get("Case", {}), rows.get("Movement", {})
        if not dims and not case:
            return None

        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(dims.get("Diameter")), dims.get("Diameter"))
        put_num(specs, "thickness_mm", V.thickness(dims.get("Thickness")), dims.get("Thickness"))
        lw = next((v for k, v in dims.items() if k.lower().startswith("lug width")), None)
        put_num(specs, "lug_width_mm", V.lug_width(lw), lw)
        if "Height" in dims or "Width" in dims:            # non-round cases
            put_num(specs, "case_length_mm", V.lug_to_lug(dims.get("Height")), dims.get("Height"))
            put_num(specs, "case_width_mm", V.diameter(dims.get("Width")), dims.get("Width"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(case.get("Water resistance")), case.get("Water resistance"))
        put_text(specs, "case_material", case.get("Case material"), case.get("Case material"))
        put_text(specs, "bezel", case.get("Bezel"), case.get("Bezel"))
        put_text(specs, "crystal", case.get("Crystal"), case.get("Crystal"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(mv.get("Power reserve")), mv.get("Power reserve"))
        cal = mv.get("Caliber")
        put_text(specs, "caliber", V.clean(re.sub(r"\(.*?\)", "", cal)) if cal else None, cal)
        put_text(specs, "movement", mv.get("Movement"), mv.get("Movement"))

        put_text(specs, "functions", norm.functions(" ".join(f"{k} {v}" for k, v in mv.items()
                                                             if k in ("Chronograph", "Calendar", "Functions"))), None)
        put_num(specs, "frequency_vph", V.frequency_vph(mv.get("Vibration")), mv.get("Vibration"))
        put_num(specs, "jewels", V.count(mv.get("Jewel"), 1, 120), mv.get("Jewel"))
        put_text(specs, "crown", norm.crown(case.get("Crown")), case.get("Crown"))
        put_text(specs, "case_back", norm.case_back(case.get("Caseback")), case.get("Caseback"))

        st = rows.get("Strap", {}) or rows.get("Bracelet", {})
        strap = ", ".join(x for x in (st.get("Strap material") or st.get("Bracelet material"), st.get("Strap type")) if x) or None
        clasp = ", ".join(x for x in (st.get("Buckle type") or st.get("Clasp type"), st.get("Buckle material")) if x) or None
        vspecs: dict = {}
        fill_strap(vspecs, strap, clasp, buckle_width=V.lug_width(st.get("Buckle size")),
                   dial=rows.get("Dial", {}).get("Dial color"))

        title = None
        if soup.title and soup.title.string:
            title = V.clean(soup.title.string.split("|")[0].replace(f" - {link.variant_ref}", ""))
        price = None
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(d, dict) and d.get("@type") == "Product":
                offers = d.get("offers") or []
                for o in offers if isinstance(offers, list) else [offers]:
                    if isinstance(o, dict) and o.get("price") and o.get("priceCurrency") == "USD":
                        price = (float(o["price"]), "USD")
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=None, specs=specs, variant_specs=vspecs, price=price,
                       related=self.related(link, html))

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        html = html.replace("\\u002F", "/").replace("\\/", "/")
        found: dict[str, str] = {}
        for m in re.finditer(r"https://www-breitling\.eu\.saleor\.cloud/media/thumbnails/products/"
                             + re.escape(link.variant_ref.lower()) + r"-([a-z-]+)_[0-9a-f]{8}_thumbnail_1024\.webp", html, re.I):
            found.setdefault(m.group(1).lower(), m.group(0))
        order = [k for k in _IMAGE_ROLES if k in found] + [k for k in found if k not in _IMAGE_ROLES]
        return ordered_images([Image(found[k], _IMAGE_ROLES.get(k, "other"), k) for k in order])
