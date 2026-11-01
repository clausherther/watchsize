"""tudorwatch.com

Discovery: /sitemap_en.xml lists some product pages and every collection page
(/en/watches/<family>). The sitemap is incomplete, so collection pages and product pages
are also scanned for product links:
  /en/watches/<family>/m<case ref>-<4 digits>   or   /en/watch-family/<theme>/m<...>
Product page: "Watch Specifications" sections, each <h3> heading followed by <p> lines:
  Case: "41mm stainless steel case ...", "Lugs: 22mm lug width", "Case thickness: 14.4mm"
Tudor publishes no lug-to-lug and no gender; the men's filter uses case size.
Images: Cloudinary, media.tudorwatch.com/image/upload/<transforms incl. w_N>/v1/catalogue/<id>/<kind>/tudor-m<variant>,
plus for some models a gallery under tudorwatch/watches/model-page/m<variant>/gallery/.
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import (Image, Listing, Product, ProductLink, Source, cloudinary_by_kind, fill_strap,
                   ordered_images, put_num, put_text)

BASE = "https://www.tudorwatch.com"
_PRODUCT = re.compile(r"^https://www\.tudorwatch\.com/en/(watches|watch-family)/([a-z0-9-]+)/m([0-9a-z]+)-(\d{4})/?$", re.I)
_COLLECTION = re.compile(r"^https://www\.tudorwatch\.com/en/watches/[a-z0-9-]+/?$")
_IMAGE_ROLES = {
    "upright-cb-with-drop-shadow": "front",            # every page; the main product shot
    "upright-cb-centred-with-drop-shadow": "front",
    "upright-cb-for-theme": "front",
    "upright-ob": "front",                             # upright with the whole bracelet open
    "bracelet-c": "detail",
}
_HREF = re.compile(r'href="((?:https://www\.tudorwatch\.com)?/en/(?:watches|watch-family)/[a-z0-9-]+/m[0-9a-z]+-\d{4})"', re.I)


class Tudor(Source):
    slug = "tudor"
    name = "Tudor"
    candidate = re.compile(r"tudorwatch\.com/en/(watches|watch-family)/[a-z0-9-]+/m[0-9a-z]", re.I)

    def start_urls(self):
        return [BASE + "/sitemap_en.xml"]

    def link_for(self, url):
        if url.startswith("/"):
            url = BASE + url
        m = _PRODUCT.match(url)
        if not m:
            return None
        case, n = m.group(3).upper(), m.group(4)
        family = m.group(2).lower() if m.group(1) == "watches" else None
        return ProductLink(url=url.rstrip("/"), variant_ref=f"{case}-{n}", case_ref=case, family=family)

    def _links(self, body):
        out, seen = [], set()
        for href in _HREF.findall(body):
            link = self.link_for(href)
            if link and link.variant_ref not in seen:
                seen.add(link.variant_ref)
                out.append(link)
        return out

    def parse_listing(self, url, body):
        out = Listing()
        if "<urlset" in body or "<sitemapindex" in body:
            for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
                if link := self.link_for(loc):
                    out.products.append(link)
                elif _COLLECTION.match(loc):
                    out.pages.append(loc.rstrip("/"))
        else:
            out.products = self._links(body)
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        sections: dict[str, list[str]] = {}
        for li in soup.find_all("li"):
            h3 = li.find("h3")
            if not h3:
                continue
            head = V.clean(h3.get_text(" "))
            lines = []
            for p in li.find_all("p"):
                for br in p.find_all("br"):
                    br.replace_with("\n")
                lines.extend(V.clean(x) for x in p.get_text().split("\n"))
            lines = [l for l in lines if l]
            if head and lines and head not in sections:
                sections[head] = lines
        text = "\n".join(l for ls in sections.values() for l in ls)
        if not sections or not re.search(r"\d\s*mm", text):
            return None

        specs: dict = {}
        case_lines = sections.get("Case", [])
        first_case = case_lines[0] if case_lines else ""
        m = re.search(r"(\d{2}(?:[.,]\d)?)\s*mm\b", first_case)
        put_num(specs, "case_diameter_mm", V.diameter(m.group(0)) if m else None, first_case)
        m = re.search(r"(\d{1,2}(?:[.,]\d)?)\s*mm\s+lug width", text, re.I)
        put_num(specs, "lug_width_mm", V.lug_width(m.group(0)) if m else None, m.group(0) if m else None)
        m = re.search(r"Case thickness:\s*(\d{1,2}(?:[.,]\d+)?)\s*mm", text, re.I)
        put_num(specs, "thickness_mm", V.thickness(m.group(1) + " mm") if m else None, m.group(0) if m else None)
        wp = next(iter(sections.get("Waterproofness", [])), None)
        put_num(specs, "water_resistance_m", V.water_resistance_m(wp), wp)
        m = re.search(r"power reserve[^.\n]*?\d+\s*hours", text, re.I)
        put_num(specs, "power_reserve_h", V.power_reserve_h(m.group(0)) if m else None, m.group(0) if m else None)
        mv = next(iter(sections.get("Movement", [])), None)
        m = re.search(r"Calibre\s+([A-Z]{1,3}\s?\d{3,5}[A-Z]?)", text)
        put_text(specs, "caliber", m.group(1).replace(" ", "") if m else None, mv)
        if len(sections.get("Movement", [])) > 1:
            put_text(specs, "movement", sections["Movement"][1], sections["Movement"][1])
        put_text(specs, "case_material", re.sub(r"^\d{2}(?:[.,]\d)?\s*mm\s*", "", first_case) or None, first_case)
        bz = next(iter(sections.get("Bezel", [])), None)
        put_text(specs, "bezel", bz, bz)
        cr = next(iter(sections.get("Crystal", [])), None)
        put_text(specs, "crystal", cr, cr)

        mv_text = " ".join(sections.get("Movement", []))
        dial_lines = sections.get("Dial", [])
        put_text(specs, "functions", norm.functions(" ".join([mv_text, *dial_lines])), mv_text or None)
        put_text(specs, "certification", norm.certification(mv_text), mv_text or None)
        wc = " ".join(sections.get("Winding Crown", [])) or None
        put_text(specs, "crown", norm.crown(wc), wc)

        vspecs: dict = {}
        strap = " ".join(sections.get("Bracelet", []) or sections.get("Strap", [])) or None
        fill_strap(vspecs, strap, strap, dial=dial_lines[0] if dial_lines else None)

        # Prices sit in the page data as  "allPrices":{"US":{"rawPrice":4900,...}} ... "objectID":"m79000-0001"
        # for this watch and the related ones shown on the page.
        prices: dict[str, tuple] = {}
        for m in re.finditer(r'allPrices\\":\{\\"US\\":\{\\"rawPrice\\":(\d+(?:\.\d+)?)'
                             r'(?:(?!allPrices).){0,2500}?objectID\\":\\"m([0-9a-z]+-\d{4})', html, re.S | re.I):
            prices.setdefault(m.group(2).upper(), (float(m.group(1)), "USD"))
        price = prices.pop(link.variant_ref, None)

        title = None
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(d, dict) and d.get("@type") == "Product":
                title = V.clean(d.get("name"))
                break
        if not title and soup.title and soup.title.string:
            title = V.clean(soup.title.string.split("|")[0])
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=None, specs=specs,
                       related=[l for l in self._links(html) if l.variant_ref != link.variant_ref],
                       variant_specs=vspecs, price=price, sibling_prices=prices)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        html = html.replace("\\/", "/")
        ref = re.escape(link.variant_ref.lower())
        # (the site menu shows other watches' catalogue images; skip anything under /menu/)
        by_kind = cloudinary_by_kind(html, r"https://media\.tudorwatch\.com/image/upload/(?:(?!/menu/)[^\s\"'<>])*?"
                                           r"/catalogue/[a-z0-9]+/([a-z0-9-]+)/tudor-m" + ref + r"(?![\w-])")
        gallery = cloudinary_by_kind(html, r"https?://media\.tudorwatch\.com/image/upload/[^\s\"'<>]*?"
                                           r"/model-page/m" + ref + r"/gallery/([a-z0-9_-]+?)(?:\.jpe?g)?(?![\w.-])")
        known = [k for k in _IMAGE_ROLES if k in by_kind]
        images = [Image(by_kind[k], _IMAGE_ROLES.get(k, "other"), k)
                  for k in known + [k for k in by_kind if k not in _IMAGE_ROLES]]
        images += [Image(u, "lifestyle", k) for k, u in gallery.items()]
        return ordered_images(images)
