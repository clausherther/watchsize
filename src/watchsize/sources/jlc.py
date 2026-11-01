"""jaeger-lecoultre.com

Discovery: /us-en/sitemap.xml lists every watch page, current and discontinued,
  https://www.jaeger-lecoultre.com/us-en/watches/<family>/[<line>/]<slug>-q<reference>
(robots.txt disallows */*.html; watch pages don't end in .html.)
  or .../<line>/q<reference> (no slug), or /watches/<slug>-q<reference> (no family folder). References can have letters inside: Q39334M5, Q905T470.
Each JLC reference (Q4142520, Q397846J) is its own case-level reference.
"Collectibles" (/watches/collectibles/...-qve85301, qv020101) are restored vintage pieces, not current
references; their codes start with a letter, which the pattern skips.

Product page:
  #product-accordion-tab-feature: <div data-tooltip-key=...><h3>Case</h3></div><div>lines</div>
      "Pink gold 750/1000 (18 carats)" / "Diameter: 40 mm" / "Thickness: 10.95mm"
      rectangular: "Dimensions (L x W): 45.6 x 27.4 mm, L : Lug to lug"
    then "Water resistance" -> "5 bar"
  #product-accordion-tab-movement: <h5>Jaeger-LeCoultre Caliber 866</h5>, then label/value
    pairs (MOVEMENT TYPE, Thickness = *movement* thickness, ignored, Power reserve ...)
  [data-cy=product-tags] contains "Out of collection" for discontinued references.
JLC publishes no lug width and no gender on the page.
Images: img.jaeger-lecoultre.com/<size preset>/[o-dpr-2/]<40 hex>.jpg; the page's slider has
<img alt="Front|Back|Side product image of the watch Q...">; og:image is the front (a few pages have no slider).
"""
from __future__ import annotations

import html as htmllib
import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.jaeger-lecoultre.com"
_PRODUCT = re.compile(
    r"^https://www\.jaeger-lecoultre\.com/us-en/watches/(?:([a-z0-9-]+)/(?:[a-z0-9-]+/)*)?([^/]*-)?q(\d[0-9a-z]{5,7})/?$",
    re.I,
)

_IMG = "https://img.jaeger-lecoultre.com/product-grid-hero-xl-4/o-dpr-2/{}.jpg"    # 1700 px square
_IMG_HASH = re.compile(r"img\.jaeger-lecoultre\.com/([a-z0-9-]+)/(?:o-dpr-2/)?([0-9a-f]{40})\.jpg")


def _lines(el) -> list[str]:
    for br in el.find_all("br"):
        br.replace_with("\n")
    return [l for l in (V.clean(x) for x in el.get_text().split("\n")) if l]


def _pairs(container) -> dict[str, str]:
    """<div data-tooltip-key><h3|h5>Label</h3></div><div>value</div> -> {label: value}."""
    out: dict[str, str] = {}
    if container is None:
        return out
    for lab in container.find_all("div", attrs={"data-tooltip-key": True}):
        h = lab.find(["h3", "h5"])
        val = lab.find_next_sibling("div")
        if h and val is not None:
            key = V.clean(h.get_text(" "))
            if key and key not in out:
                out[key] = "\n".join(_lines(val))
    return out


class JaegerLeCoultre(Source):
    slug = "jlc"
    name = "Jaeger-LeCoultre"
    candidate = re.compile(r"jaeger-lecoultre\.com/us-en/watches/.*q[0-9a-z]{5,8}$", re.I)
    not_watches = re.compile(r"/watches/collectibles/")                      # restored vintage pieces

    def start_urls(self):
        return [BASE + "/us-en/sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m:
            return None
        family, slug, code = m.groups()
        ref = "Q" + code.upper()
        family = family or (slug or "").split("-")[0] or None     # a few pages sit right under /watches/
        return ProductLink(url=url.rstrip("/"), variant_ref=ref, case_ref=ref, family=family and family.lower())

    def parse_listing(self, url, body):
        out = Listing()
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
            if link := self.link_for(htmllib.unescape(loc)):
                out.products.append(link)
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        feat = _pairs(soup.find(id="product-accordion-tab-feature"))
        mv_el = soup.find(id="product-accordion-tab-movement")
        mv = _pairs(mv_el)
        if not feat and not mv:
            return None

        specs: dict = {}
        case_lines = feat.get("Case", "").split("\n") if feat.get("Case") else []
        case_text = "\n".join(case_lines)
        m = re.search(r"Diameter:\s*([^\n]+)", case_text, re.I)
        put_num(specs, "case_diameter_mm", V.diameter(m.group(1)) if m else None, m.group(0) if m else None)
        m = re.search(r"Dimensions[^:]*:\s*([^\n]+)", case_text, re.I)
        if m:
            w, l = V.rect(m.group(1))
            put_num(specs, "case_width_mm", w, m.group(0))
            put_num(specs, "case_length_mm", l, m.group(0))
            if l is not None and re.search(r"lug to lug", m.group(1), re.I):
                put_num(specs, "lug_to_lug_mm", l, m.group(0))
        m = re.search(r"Thickness:\s*([\d.,]+\s*mm)", case_text, re.I)       # case thickness only
        put_num(specs, "thickness_mm", V.thickness(m.group(1)) if m else None, m.group(0) if m else None)
        if case_lines and not re.match(r"(Diameter|Dimensions|Thickness)", case_lines[0], re.I):
            put_text(specs, "case_material", case_lines[0], case_lines[0])
        wr = feat.get("Water resistance")
        put_num(specs, "water_resistance_m", V.water_resistance_m(wr), wr)

        cal_h = mv_el.find("h5", recursive=True) if mv_el else None
        cal = V.clean(cal_h.get_text(" ")) if cal_h else None
        put_text(specs, "caliber", V.caliber(cal), cal)
        mt = next((v for k, v in mv.items() if k.lower() == "movement type"), None)
        put_text(specs, "movement", mt, mt)
        pr = mv.get("Power reserve")
        put_num(specs, "power_reserve_h", V.power_reserve_h(pr), pr)
        fn = mv.get("Functions")
        put_text(specs, "functions", norm.functions(fn), fn)
        vph = mv.get("Vibrations per hour")
        put_num(specs, "frequency_vph", V.frequency_vph(vph), vph)
        jw = mv.get("Jewels")
        put_num(specs, "jewels", V.count(jw, 1, 120), jw)

        # Straps & buckles tab: "Strap"/"Bracelet" lines ("Type of material: ...", "Interchangeable: ...")
        # and "Buckle" lines ("Pin buckle", material, "Buckle width: 16mm").
        sb = _pairs(soup.find(id=re.compile(r"^product-accordion-tab-(straps-and-)?buckles")))
        strap_raw = sb.get("Strap") or sb.get("Bracelet")
        strap = None
        if strap_raw:
            mm_ = re.search(r"Type of material:\s*([^\n]+)", strap_raw)
            strap = (("bracelet: " if sb.get("Bracelet") and not sb.get("Strap") else "") + (mm_.group(1) if mm_ else strap_raw.split("\n")[0]))
        buckle = sb.get("Buckle") or sb.get("Clasp") or sb.get("Folding clasp")
        bw = re.search(r"(?:Buckle|Clasp) width:\s*([\d.,]+\s*mm)", buckle or "", re.I)
        inter = re.search(r"Interchangeable:\s*([^\n]+)", strap_raw or "")
        lw = re.search(r"Lug width:\s*([\d.,]+\s*mm)", strap_raw or "", re.I)
        if lw and "lug_width_mm" not in specs:
            put_num(specs, "lug_width_mm", V.lug_width(lw.group(1)), lw.group(0))
        vspecs: dict = {}
        fill_strap(vspecs, strap, buckle.replace("\n", ", ") if buckle else None,
                   buckle_width=V.lug_width(bw.group(1)) if bw else None,
                   interchangeable_text=inter.group(1) if inter else "",
                   dial=(feat.get("Dial") or "").replace("\n", ", ") or None)

        price = None
        pv, pc = soup.select_one('[data-price="value"]'), soup.select_one('[data-price="currency"]')
        if pv and pc and "US" in pc.get_text():
            amount = re.sub(r"[^\d.]", "", pv.get_text())
            if amount:
                price = (float(amount), "USD")

        title = None
        h1 = soup.find("h1")
        if h1:
            title = V.clean(" ".join(_lines(h1)))
        tags = [V.clean(li.get_text(" ")) for li in soup.select('[data-cy="product-tags"] li')]
        discontinued = any(t and "out of collection" in t.lower() for t in tags)
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref, title=title,
                       family=link.family, gender=None, specs=specs, discontinued=discontinued,
                       variant_specs=vspecs, price=price)

    def parse_images(self, url, html):
        if not self.link_for(url):
            return []
        soup = BeautifulSoup(html, "lxml")
        images = []
        for img in soup.find_all("img", alt=re.compile(r"^\w+ product image of the watch")):
            m = _IMG_HASH.search(img.get("data-src") or img.get("src") or "")
            if m and m.group(1).startswith(("product-slider", "product-grid")):   # not cards of other watches
                view = img["alt"].split()[0]
                role = view.lower() if view.lower() in ("front", "back", "side") else "other"
                images.append(Image(_IMG.format(m.group(2)), role, view))
        # og:image: usually the slider's front again; the only front on pages without a slider
        og = soup.find("meta", property="og:image")
        m = _IMG_HASH.search(og.get("content", "")) if og else None
        if m:
            images.append(Image(_IMG.format(m.group(2)), "front", "og:image"))
        return ordered_images(images)
