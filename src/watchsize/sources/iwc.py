"""iwc.com

Discovery: /us-en/sitemap.xml lists current and discontinued watches,
  https://www.iwc.com/us-en/watches/<family>/iw371620-portugieser-chronograph          (current)
  https://www.iwc.com/us-en/past-collections/<family>/iw324008-pilots-watch-automatic-36  (discontinued)
IW371620: IW3716 is the case-level reference, the last two digits the dial/strap version.
Product page: .phxsg-specs-table__row rows of label (…row-left) / value (…row-right): Diameter, Height
(case thickness), Water Resistance ("3 Bar"), Case (material), Back case, Crown, Strap, Strap width
(= lug width), Buckle width, Dial Color, Caliber, Movement type, Power Reserve, Frequency ("28800 Vph"),
Jewels. ld+json Product: name, USD offer, images (img.iwc.com/<preset>/<hash>.jpg, the first is the
front). No gender.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.iwc.com"
_PRODUCT = re.compile(r"^https://www\.iwc\.com/us-en/(watches|past-collections)/([a-z0-9-]+)/iw([0-9a-z]{6})-[a-z0-9-]+/?$", re.I)
_IMG = "https://img.iwc.com/product-slideshow-2xl-1/o-dpr-2/{}.jpg"      # about 1850 × 2140
_HASH = re.compile(r"img\.iwc\.com/[a-z0-9-]+/(?:o-dpr-2/)?([0-9a-f]{40})\.jpg")


class IWC(Source):
    slug = "iwc"
    name = "IWC"
    candidate = re.compile(r"iwc\.com/us-en/(watches|past-collections)/[a-z0-9-]+/iw[0-9a-z]", re.I)

    def start_urls(self):
        return [BASE + "/us-en/sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        ref = "IW" + m.group(3).upper()
        return ProductLink(url=url.rstrip("/"), variant_ref=ref, case_ref=ref[:6], family=m.group(2).lower())

    def parse_listing(self, url, body):
        out = Listing()
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
            if link := self.link_for(loc):
                out.products.append(link)
        return out

    @staticmethod
    def _product_ld(soup) -> dict:
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(d, dict) and d.get("@type") == "Product":
                return d
        return {}

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        rows: dict[str, str] = {}
        for row in soup.select(".phxsg-specs-table__row"):
            lab, val = row.select_one("[class*=row-left]"), row.select_one("[class*=row-right]")
            if lab and val:
                k, v = V.clean(lab.get_text(" ")), V.clean(val.get_text(" "))
                if k and v and k not in rows:                  # the summary and the full table repeat a few
                    rows[k] = v
        if "Reference" not in rows:                        # no spec table: not a watch page
            return None                                    # (some old models have no Diameter/Height rows)
        g = rows.get

        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(g("Diameter")), g("Diameter"))
        put_num(specs, "thickness_mm", V.thickness(g("Height")), g("Height"))
        put_num(specs, "lug_width_mm", V.lug_width(g("Strap width")), g("Strap width"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(g("Water Resistance")), g("Water Resistance"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(g("Power Reserve")), g("Power Reserve"))
        put_num(specs, "frequency_vph", V.frequency_vph(g("Frequency")), g("Frequency"))
        put_num(specs, "jewels", V.count(g("Jewels"), 1, 120), g("Jewels"))
        put_text(specs, "caliber", V.caliber(g("Caliber")), g("Caliber"))
        mt = g("Movement type") or g("Movement")
        put_text(specs, "movement", mt, mt)
        put_text(specs, "case_material", g("Case"), g("Case"))
        put_text(specs, "case_back", norm.case_back(g("Back case")), g("Back case"))
        put_text(specs, "crown", norm.crown(g("Crown")), g("Crown"))

        ld = self._product_ld(soup)
        name = V.clean(ld.get("name")) or None
        if not name and soup.title and soup.title.string:
            name = V.clean(soup.title.string.split(" - ")[0])
        fn_text = " ".join(x for x in (name, g("Functions")) if x) or None
        put_text(specs, "functions", norm.functions(fn_text), fn_text)
        put_text(specs, "certification", norm.certification(name), name)

        vspecs: dict = {}
        fill_strap(vspecs, g("Strap") or g("Bracelet"), g("Buckle") or g("Clasp"),
                   buckle_width=V.lug_width(g("Buckle width")), dial=g("Dial Color"))
        price = None
        offer = ld.get("offers") or {}
        if isinstance(offer, dict) and offer.get("price") and offer.get("priceCurrency") == "USD":
            price = (float(offer["price"]), "USD")
        title = f"IWC {name}" if name else f"IWC {link.case_ref}"
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title, family=link.family,
                       gender=None, specs=specs, variant_specs=vspecs, price=price,
                       discontinued="/past-collections/" in url)

    def parse_images(self, url, html):
        if not self.link_for(url):
            return []
        soup = BeautifulSoup(html, "lxml")
        hashes = []
        ld = self._product_ld(soup)
        imgs = ld.get("image") or []
        for u in imgs if isinstance(imgs, list) else [imgs]:
            m = _HASH.search(str(u))
            if m:
                hashes.append(m.group(1))
        if not hashes:                                         # past collections have no Product ld+json
            og = soup.find("meta", property="og:image")
            m = _HASH.search(og.get("content", "")) if og else None
            if m:
                hashes.append(m.group(1))
            for m in re.finditer(r"img\.iwc\.com/product-slideshow-[a-z0-9-]+?/(?:o-dpr-2/)?([0-9a-f]{40})\.jpg", html):
                hashes.append(m.group(1))
        hashes = list(dict.fromkeys(hashes))
        return ordered_images([Image(_IMG.format(h), "front" if i == 0 else "other", "slide-%d" % (i + 1))
                               for i, h in enumerate(hashes)])
