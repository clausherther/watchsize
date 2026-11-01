"""longines.com

Discovery: /en-us/sitemap/products.xml lists every product page,
  https://www.longines.com/en-us/p/watch-longines-<name>-l3-809-4-93-9   (ref L3.809.4.93.9)
Newer collections drop the "longines-" (watch-hydroconquest-…, watch-conquest-…, watch-the-longines-master-
collection-…); the family is the first word of the name after those prefixes.
La Grande Classique references can end in a letter (L4.209.1.90.E). Pages without an L-reference
are straps (strap-…) or heritage archive pieces (watch-longines-conquest-deluxe-1964-9021-12548630): skipped.
We group variants on the first three parts (L3.809.4 = model, case); the last two are dial and strap.
Product page: the page embeds the product record as JSON (in the document tagged
ProductPageAdditionalDocument for the page's url_key), e.g.
  "case_dimension":"Ø 39.00 mm","case_lug_distance":"20 mm","case_thickness":"11.50 mm",
  "case_lug_to_lug":"47.20 mm","case_weight":"92.0 g","case_water_resistance":45,
  "mvt_fct_calibre_name":"L888.4","description_genre":null
Coded fields (water resistance, gender) are looked up in the attribute_options lists on the same page.
Power reserve only appears in the description text ("power reserve up to 72 hours").
Images: api.ecom.longines.com/media/catalog/product/x/y/<name>-l3-809-4-93-9-<kind>.png|jpg, sized with ?w=N:
<hex>-hero is the front shot, detailed-view-<W>x<H>-<n>-<hex> the gallery. The page's media_gallery also lists
images it doesn't show ("disabled":true: a 1024x1024 packshot, Google feed images, thumbnails); those are skipped.
"""
from __future__ import annotations

import html as htmllib
import re

from .. import norm
from .. import values as V
from .base import IMAGE_WIDTH, Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.longines.com"
_PRODUCT = re.compile(r"^https://www\.longines\.com/en-us/p/watch-([a-z0-9-]+?)-(l\d)-(\d{3})-(\d)-(\d{2})-([0-9a-z])/?$", re.I)
_NAME_PREFIXES = ("the-longines-", "longines-")
_FAMILY_ALIASES = {"master": "master-collection", "la": "la-grande-classique", "ultra": "ultra-chron"}
_MANUAL = re.compile(r'"digital_user_manual":\{(?:"\w+":(?:"(?:[^"\\]|\\.)*"|null|true|false|-?\d+),?)*\},?')
_GENDER = {"male": "men", "female": "women", "unisex": "unisex"}
_IMAGE_KINDS = [                                    # (kind after the reference, role, label)
    (r"[0-9a-f]{6}-hero", "front", "hero"),
    (r"detailed-view-\d+x\d+-(\d+)-[0-9a-f]{6}", "other", "detailed-view-{}"),
    (r"nightmode-image-[0-9a-f]{6}", "detail", "nightmode"),
]


def _family(name: str) -> str:
    for prefix in _NAME_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    first = name.split("-")[0]
    return _FAMILY_ALIASES.get(first, first)


def _field(rec: str, name: str) -> str | None:
    m = re.search(rf'"{name}":("((?:[^"\\]|\\.)*)"|-?\d+|null)', rec)
    if not m or m.group(1) == "null":
        return None
    return m.group(2) if m.group(2) is not None else m.group(1)


def _option_label(html: str, code: str, value: str | None, key: str = "label") -> str | None:
    """Look up a coded value (or comma-separated codes) in the page's attribute_options list."""
    if value is None:
        return None
    m = re.search(rf'"attribute_code":"{code}"[\s\S]{{0,600}}?"attribute_options":\[([\s\S]*?)\]', html)
    if not m:
        return None
    opts = {o.group(2): (o.group(1), o.group(3))
            for o in re.finditer(r'\{"label":"([^"]*)","value":"([^"]*)","pim_code":"([^"]*)"\}', m.group(1))}
    out = [opts[v][0 if key == "label" else 1] for v in str(value).split(",") if v.strip() in opts]
    return ", ".join(out) or None


class Longines(Source):
    slug = "longines"
    name = "Longines"
    candidate = re.compile(r"longines\.com/en-us/p/watch-")
    not_watches = re.compile(r"-\d{4,}$")       # heritage archive pieces end in an item number, not an L-reference

    def start_urls(self):
        return [BASE + "/en-us/sitemap/products.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        name, a, b, c, d, e = m.groups()
        ref = f"{a.upper()}.{b}.{c}.{d}.{e.upper()}"
        family = _family(name)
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
        rec = html[i: nxt if nxt > 0 else len(html)]
        # Since Oct 2026 some records start with a ~50 KB calibre-manual JSON string; drop it so the
        # spec fields after it are within reach.
        rec = _MANUAL.sub("", rec, count=1)[:20000]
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
        # The movement's own description ("...beating at 25'200 vibrations per hour, with a power reserve up
        # to 72 hours"). The page also lists every such description as a filter option, so searching the
        # whole page picks up other movements' figures (quartz watches got 25'200 vph).
        mvt = _option_label(html, "mvt_fct_calibre", f("mvt_fct_calibre")) or ""
        m = re.search(r"power reserve[^.<\"]{0,30}?(\d{2,3})\s*hours", mvt, re.I)
        put_num(specs, "power_reserve_h", V.power_reserve_h(m.group(0)) if m else None, m.group(0) if m else None)

        text = htmllib.unescape(html)
        # the chronograph is its own field ("Chronograph mechanism: central 60 seconds hand, ..."), not in functions
        fn = "; ".join(filter(None, [_option_label(html, "mvt_fct_functions", f("mvt_fct_functions")),
                                     _option_label(html, "mvt_fct_chrono_fct", f("mvt_fct_chrono_fct"))])) or None
        put_text(specs, "functions", norm.functions(fn), fn)
        cb = _option_label(html, "case_case_back", f("case_case_back"))
        put_text(specs, "case_back", norm.case_back(cb), cb)
        mv = _option_label(html, "mvt_fct_type", f("mvt_fct_type"))
        put_text(specs, "movement", mv, mv)
        m = re.search(r"\d{2}[\'’,. ]?\d{3}\s*vibrations per hour", mvt, re.I)
        put_num(specs, "frequency_vph", V.frequency_vph(m.group(0)) if m else None, m.group(0) if m else None)
        m = re.search(r"[^.<\">]{0,40}\bcrown\b[^.<\"]{0,20}", text, re.I)    # description: "Screw-in crown, ..."
        put_text(specs, "crown", norm.crown(m.group(0)) if m else None, m.group(0).strip() if m else None)
        # Certification comes from the product's own flag; the words "chronometer"/"COSC" also appear on
        # every page in option lists ("Chronometer certified by the COSC" is a filter label), so text
        # alone proves nothing. The description sentence is kept as the raw evidence when there is one.
        cert = f("general_ultra_chronometer")
        if cert not in (None, "", "null", "0", 0, False):
            m = re.search(r"[^.<\">]{0,80}(chronometer[- ]certified|certified (as )?(a )?chronomet|chronometer certification)"
                          r"[^.<\"]{0,40}", text, re.I)
            put_text(specs, "certification", "COSC chronometer",
                     m.group(0).strip() if m else f"general_ultra_chronometer: {cert}")

        vspecs: dict = {}
        label = _option_label(html, "bracelet_label", f("bracelet_label"))
        bmat = _option_label(html, "bracelet_material", f("bracelet_material"))
        buckle = _option_label(html, "bracelet_buckle", f("bracelet_buckle"))
        inter = _option_label(html, "bracelet_interchangeability", f("bracelet_interchangeability"), key="pim")
        strap = ", ".join(x for x in (label, bmat) if x) or None
        fill_strap(vspecs, strap, buckle, interchangeable_text="interchangeable" if inter == "yes" else "",
                   dial=_option_label(html, "dial_color", f("dial_color")))

        price = None
        m = re.search(r'"@type":"Offer","priceCurrency":"USD","price":(\d+(?:\.\d+)?)', html) \
            or re.search(r'"@type":"Offer"[^{}]{0,120}?"price":(\d+(?:\.\d+)?)[^{}]{0,60}?"priceCurrency":"USD"', html)
        if m:
            price = (float(m.group(1)), "USD")

        gender = _GENDER.get(_option_label(html, "description_genre", f("description_genre"), key="pim") or "")
        title = None
        m = re.search(r'"name":"([^"]+)","tag"[^{}]{0,400}?"product_sku":"' + re.escape(link.variant_ref) + '"', html)
        if m:
            title = V.clean(f"{m.group(1).title()} {link.variant_ref}")
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=gender, specs=specs, variant_specs=vspecs, price=price)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        dashed = link.variant_ref.lower().replace(".", "-")
        found = []
        for m in re.finditer(r"https://api\.ecom\.longines\.com/media/catalog/product/[a-z0-9]/[a-z0-9]/"
                             r"[a-z0-9_-]*?-" + dashed + r"-([a-z0-9_-]+?)\.(?:png|jpe?g)", html):
            found.append((m.group(0), m.group(1)))
        images = []
        for pattern, role, label in _IMAGE_KINDS:          # in this order: the hero shot first
            for u, kind in found:
                k = re.fullmatch(pattern, kind)
                if k:
                    images.append(Image(f"{u}?w={IMAGE_WIDTH}", role, label.format(*k.groups())))
        return ordered_images(images)
