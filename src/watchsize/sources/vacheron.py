"""vacheron-constantin.com

Discovery: /us/en.sitemap.xml lists every product page,
  https://www.vacheron-constantin.com/us/en/collections/<family>/4520v-210a-b483.html
4520V/210A-B483: 4520V/210A is the case-level reference (model and case material), B483 the
strap/bracelet version.
Product page: .vac-specification__content items of <span>Label</span><span>value</span>. The watch's
own Diameter / Thickness come first; the movement's Diameter / Thickness follow under the same labels
after its Reference (the caliber), so the first of each label is the case's. Also Water-resistance,
Case back, Dial description, Material of the bracelet, Closing system, Interchangeability of the
bracelet, Energy, Functions, Power reserve, Frequency, Number of jewels, Certification.
The h1 ends with size and case material: "Overseas Self-winding 4520V/210A-B483 41 mm Steel".
No US price on the page, no gender. Images: /dam/rcq/vac/.../<id>.png.transform.<rendition>.png;
og:image is the front (the gallery's first), rendition vacdetailhd is 1440 px wide.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.vacheron-constantin.com"
_PRODUCT = re.compile(r"^https://www\.vacheron-constantin\.com/us/en/collections/([a-z0-9-]+)/"
                      r"([0-9a-z]{4,6})-([0-9a-z]{3,4})-([0-9a-z]{3,5})\.html$", re.I)
_DAM = re.compile(r"(/dam/rcq/vac/[^\s\"'?,]+?\.(?:png|jpe?g))\.transform\.[a-z0-9]+\.(png|jpe?g)", re.I)


class Vacheron(Source):
    slug = "vacheron"
    name = "Vacheron Constantin"
    candidate = re.compile(r"vacheron-constantin\.com/us/en/collections/[a-z0-9-]+/[0-9a-z]{4,6}-[^/]+\.html$", re.I)

    def start_urls(self):
        return [BASE + "/us/en.sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m or not re.search(r"\d", m.group(2)):
            return None
        case = f"{m.group(2)}/{m.group(3)}".upper()
        return ProductLink(url=url, variant_ref=f"{case}-{m.group(4).upper()}", case_ref=case, family=m.group(1).lower())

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
        refs: list[str] = []
        for item in soup.select(".vac-specification__content"):
            spans = item.find_all("span", recursive=False)
            if len(spans) < 2:
                continue
            k, v = V.clean(spans[0].get_text(" ")), V.clean(spans[1].get_text(" "))
            if not (k and v):
                continue
            if k == "Reference":
                refs.append(v)
            elif k not in rows:                       # first one: the watch's, not the movement's
                rows[k] = v
        if "Diameter" not in rows and "Dimensions" not in rows:
            return None
        g = rows.get

        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(g("Diameter")), g("Diameter"))
        if g("Dimensions"):
            w, l = V.rect(g("Dimensions"))
            put_num(specs, "case_width_mm", w, g("Dimensions"))
            put_num(specs, "case_length_mm", l, g("Dimensions"))
        put_num(specs, "thickness_mm", V.thickness(g("Thickness")), g("Thickness"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(g("Water-resistance")), g("Water-resistance"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(g("Power reserve")), g("Power reserve"))
        put_num(specs, "frequency_vph", V.frequency_vph(g("Frequency")), g("Frequency"))
        put_num(specs, "jewels", V.count(g("Number of jewels"), 1, 120), g("Number of jewels"))
        if len(refs) > 1:                             # the second Reference is the movement's
            put_text(specs, "caliber", refs[1], refs[1])
        put_text(specs, "movement", g("Energy"), g("Energy"))
        put_text(specs, "functions", norm.functions(g("Functions")), g("Functions"))
        put_text(specs, "case_back", norm.case_back(g("Case back")), g("Case back"))
        cert = g("Certification")
        put_text(specs, "certification", norm.certification(cert) or cert, cert)
        h1 = soup.find("h1")
        title = V.clean(h1.get_text(" ")) if h1 else None
        if title:                                     # "Overseas Self-winding 4520V/210A-B483 41 mm Steel"
            title = V.clean(title.replace(link.variant_ref, " "))
        m = re.search(r"\d+(?:[.,]\d+)?\s*mm\s+(.+)$", title or "")
        put_text(specs, "case_material", m.group(1) if m else None, title)

        vspecs: dict = {}
        fill_strap(vspecs, g("Material of the bracelet"), g("Closing system"),
                   interchangeable_text="interchangeable" if (g("Interchangeability of the bracelet") or "").lower() == "yes" else "",
                   dial=g("Dial description"))
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref,
                       title=f"Vacheron Constantin {title}" if title else None, family=link.family,
                       gender=None, specs=specs, variant_specs=vspecs)

    def parse_images(self, url, html):
        if not self.link_for(url):
            return []
        soup = BeautifulSoup(html, "lxml")
        paths = []
        og = soup.find("meta", property="og:image")
        gallery = soup.select_one(".imagegallery")
        for text in ([og.get("content", "")] if og else []) + ([str(gallery)] if gallery else []):
            for m in _DAM.finditer(text):
                paths.append(f"{BASE}{m.group(1)}.transform.vacdetailhd.{m.group(2)}")
        paths = list(dict.fromkeys(paths))
        return ordered_images([Image(u, "front" if i == 0 else "other", f"slide-{i + 1}") for i, u in enumerate(paths)])
