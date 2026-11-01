"""cartier.com

There is no US sitemap; specs are the same worldwide, so discovery uses the UK English one:
  /en-gb.sitemap.xml -> https://www.cartier.com/en-gb/watches/collections/<collection>/<slug>-CR<ref>
Each Cartier reference (W2SA0033, WGBB0049) is its own case-level reference.

Product page: the dimensions are in the description sentence, in one of two forms:
  "Case dimensions: 27 mm x 34.5 mm. Case thickness: 7.08 mm."          (rectangular)
  "Case dimensions: diameter: 42.1 mm, thickness: 13 mm."               (round)
plus spec tabs (#spec-tab-N) of <p>LABEL</p><p>value</p>: DIMENSIONS, MATERIAL,
WATER RESISTANCE, WINDING, POWER RESERVE ("40HOUR"), FUNCTION, WATCH BACK TYPE.
Strap, clasp and dial only appear in the description prose. No lug width, no gender, and no
US price (the UK pages show £; US pages exist only for some references).

Note: in testing, cartier.com refused plain (non-browser) HTTP clients. If that happens from
your machine too, `watchsize probe` will show it and the brand is skipped like any blocked site.

Images: /dam/rcq/car/.../<id>.jpeg.transform.<rendition>.jpeg|png; the product slider
(.car-pdp__productImg-track) lists them in order, the first (= og:image) being the front.
The page says nothing about the angle of the others. Rendition carprodcardhd is 1440 px.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.cartier.com"
_PRODUCT = re.compile(r"^https://www\.cartier\.com/en-gb/watches/collections/([a-z0-9-]+)/[a-z0-9-]+-CR([A-Z0-9]{8})/?$")


class Cartier(Source):
    slug = "cartier"
    name = "Cartier"
    candidate = re.compile(r"cartier\.com/en-gb/watches/.*-CR[A-Z0-9]+$")

    def start_urls(self):
        return [BASE + "/en-gb.sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        ref = m.group(2)
        return ProductLink(url=url.rstrip("/"), variant_ref=ref, case_ref=ref, family=m.group(1))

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
        desc = None
        for p in soup.find_all("p"):
            t = V.clean(p.get_text(" "))
            if t and re.search(r"Case (dimensions|thickness)", t, re.I):
                desc = t
                break
        tabs: dict[str, str] = {}
        for tab in soup.select('[id^="spec-tab-"]'):
            for d in tab.find_all("div"):
                ps = d.find_all("p", recursive=False)
                if len(ps) == 2:
                    k, v = V.clean(ps[0].get_text(" ")), V.clean(ps[1].get_text(" "))
                    if k and v and k.upper() not in tabs:
                        tabs[k.upper()] = v
        if not desc and not tabs:
            return None

        specs: dict = {}
        d = desc or ""
        m = re.search(r"Case dimensions:\s*([^.]*(?:\.\d+[^.]*)*)\.", d, re.I)
        dims = m.group(1) if m else ""
        md = re.search(r"diameter:?\s*([\d.,]+\s*mm)", dims, re.I)
        if md:
            put_num(specs, "case_diameter_mm", V.diameter(md.group(1)), m.group(0))
        else:
            w, l = V.rect(dims or tabs.get("DIMENSIONS"))
            put_num(specs, "case_width_mm", w, dims or tabs.get("DIMENSIONS"))
            put_num(specs, "case_length_mm", l, dims or tabs.get("DIMENSIONS"))
        mt = re.search(r"thickness:?\s*([\d.,]+\s*mm)", d, re.I)
        put_num(specs, "thickness_mm", V.thickness(mt.group(1)) if mt else None, mt.group(0) if mt else None)
        wr = tabs.get("WATER RESISTANCE")
        if not wr:
            mw = re.search(r"Water-resistant[^.]*?(\d+\s*bar)", d, re.I)
            wr = mw.group(1) if mw else None
        put_num(specs, "water_resistance_m", V.water_resistance_m(wr), wr)
        put_num(specs, "power_reserve_h", V.power_reserve_h(tabs.get("POWER RESERVE")), tabs.get("POWER RESERVE"))
        put_text(specs, "movement", tabs.get("WINDING"), tabs.get("WINDING"))
        put_text(specs, "case_material", tabs.get("MATERIAL"), tabs.get("MATERIAL"))
        fn = tabs.get("FUNCTION") or tabs.get("FUNCTIONS")
        put_text(specs, "functions", norm.functions(fn), fn)
        wb = tabs.get("WATCH BACK TYPE")
        put_text(specs, "case_back", norm.case_back(wb), wb)

        # Strap, clasp and dial are only described in prose: pick the clauses that mention them.
        clauses = [c.strip() for c in re.split(r"[.,;]\s+", d) if c.strip()]
        strap = ", ".join(c for c in clauses if re.search(r"\b(bracelet|strap|straps)\b", c, re.I)
                          and not re.search(r"\bbuckle\b|clasp", c, re.I)) or None
        clasp = ", ".join(c for c in clauses if re.search(r"\bbuckle\b|clasp", c, re.I)) or None
        dial = next((c for c in clauses if re.search(r"\bdial\b", c, re.I)), None)
        vspecs: dict = {}
        fill_strap(vspecs, strap, clasp, interchangeable_text=d, dial=dial)

        mc = re.search(r"calibre\s+([0-9]{3,4}\s?[A-Z]{0,3})", d, re.I)
        put_text(specs, "caliber", mc.group(1).strip() if mc else None, mc.group(0) if mc else None)

        title = None
        h1 = soup.find("h1")
        if h1:
            size = re.match(r"[^,]+,\s*((?:small|medium|large|extra-large|mini)\s+model|\d{2}(?:\.\d)?\s*mm)", d, re.I)
            title = V.clean(h1.get_text(" ") + (f", {size.group(1)}" if size else "") + f" {link.variant_ref}")
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=None, specs=specs, variant_specs=vspecs)

    def parse_images(self, url, html):
        if not self.link_for(url):
            return []
        soup = BeautifulSoup(html, "lxml")
        paths = []
        og = soup.find("meta", property="og:image")
        track = soup.select_one(".car-pdp__productImg-track")
        for el in ([og] if og else []) + (track.find_all(["img", "source"]) if track else []):
            v = el.get("content") or el.get("data-src") or el.get("srcset") or ""
            m = re.search(r"(/dam/[^\s\"'?]+?\.transform\.)carprodcard\.(jpeg|png)", v)
            if m:
                paths.append(f"{BASE}{m.group(1)}carprodcardhd.{m.group(2)}")
        paths = list(dict.fromkeys(paths))
        return ordered_images([Image(u, "front" if i == 0 else "other", f"slide-{i + 1}") for i, u in enumerate(paths)])
