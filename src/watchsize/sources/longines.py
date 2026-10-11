"""longines.com

Discovery: /en-us/sitemap/products.xml lists every product page,
  https://www.longines.com/en-us/p/watch-longines-<name>-l3-809-4-93-9   (ref L3.809.4.93.9)
We group variants on the first three parts (L3.809.4 = model, case); the last two are dial and strap.
Product page: the page embeds the product record as JSON (in the document tagged
ProductPageAdditionalDocument for the page's url_key), e.g.
  "case_dimension":"Ø 39.00 mm","case_lug_distance":"20 mm","case_thickness":"11.50 mm",
  "case_lug_to_lug":"47.20 mm","case_weight":"92.0 g","case_water_resistance":45,
  "mvt_fct_calibre_name":"L888.4","description_genre":null
Coded fields (water resistance, gender) are looked up in the attribute_options lists on the same page.
Power reserve only appears in the description text ("power reserve up to 72 hours").
"""
from __future__ import annotations

import html as htmllib
import re

from .. import values as V
from .base import Listing, Product, ProductLink, Source, put_num, put_text

BASE = "https://www.longines.com"
_PRODUCT = re.compile(r"^https://www\.longines\.com/en-us/p/watch-longines-([a-z0-9-]+?)-(l\d)-(\d{3})-(\d)-(\d{2})-(\d)/?$", re.I)
_GENDER = {"male": "men", "female": "women", "unisex": "unisex"}


def _field(rec: str, name: str) -> str | None:
    m = re.search(rf'"{name}":("((?:[^"\\]|\\.)*)"|-?\d+|null)', rec)
    if not m or m.group(1) == "null":
        return None
    return m.group(2) if m.group(2) is not None else m.group(1)


def _option_label(html: str, code: str, value: str | None, key: str = "label") -> str | None:
    if value is None:
        return None
    m = re.search(rf'"attribute_code":"{code}"[\s\S]{{0,600}}?"attribute_options":\[([\s\S]*?)\]', html)
    if not m:
        return None
    for opt in re.finditer(r'\{"label":"([^"]*)","value":"([^"]*)","pim_code":"([^"]*)"\}', m.group(1)):
        if opt.group(2) == str(value):
            return opt.group(1) if key == "label" else opt.group(3)
    return None


class Longines(Source):
    slug = "longines"
    name = "Longines"

    def start_urls(self):
        return [BASE + "/en-us/sitemap/products.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        name, a, b, c, d, e = m.groups()
        ref = f"{a.upper()}.{b}.{c}.{d}.{e}"
        family = name.split("-")[0] if name else None
        return ProductLink(url=url.rstrip("/"), variant_ref=ref, case_ref=ref[:8], family=family)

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
        url_key = url.rstrip("/").rsplit("/", 1)[-1]
        # The page embeds several JSON documents per product. The full technical record is in
        # the one tagged ProductPageAdditionalDocument for this url_key.
        marker = 'ProductPageAdditionalDocument\\",\\"en-us\\",\\"' + url_key + '\\"'
        i = html.find(marker)
        if i < 0:
            return None
        nxt = html.find("ProductPage", i + len(marker))
        rec = html[i: nxt if nxt > 0 else i + 20000]
        if '"case_dimension"' not in rec:
            return None
        f = lambda n: _field(rec, n)
        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(f("case_dimension")), f("case_dimension"))
        put_num(specs, "thickness_mm", V.thickness(f("case_thickness")), f("case_thickness"))
        put_num(specs, "lug_to_lug_mm", V.lug_to_lug(f("case_lug_to_lug")), f("case_lug_to_lug"))
        put_num(specs, "lug_width_mm", V.lug_width(f("case_lug_distance")), f("case_lug_distance"))
        put_num(specs, "weight_g", V.weight_g(f("case_weight")), f("case_weight"))
        wr = _option_label(html, "case_water_resistance", f("case_water_resistance"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(wr), wr)
        cal = f("mvt_fct_calibre_name")
        put_text(specs, "caliber", cal, cal)
        mat = _option_label(html, "case_material", f("case_material"))
        put_text(specs, "case_material", mat, mat)
        m = re.search(r"power reserve[^.<\"]{0,30}?(\d{2,3})\s*hours", htmllib.unescape(html), re.I)
        put_num(specs, "power_reserve_h", V.power_reserve_h(m.group(0)) if m else None, m.group(0) if m else None)

        gender = _GENDER.get(_option_label(html, "description_genre", f("description_genre"), key="pim") or "")
        title = None
        m = re.search(r'"name":"([^"]+)","tag"[^{}]{0,400}?"product_sku":"' + re.escape(link.variant_ref) + '"', html)
        if m:
            title = V.clean(f"{m.group(1).title()} {link.variant_ref}")
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=gender, specs=specs)
