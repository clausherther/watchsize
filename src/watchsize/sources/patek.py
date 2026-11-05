"""patek.com

Discovery: /sitemap.xml is a sitemap index (since Nov 2026) pointing to one sitemap per language
  (sitemap_en-us.xml, sitemap_fr-fr.xml, ...) plus image sitemaps; only the English one is followed.
  Before that it was a single sitemap of every page, English at the root, other languages under /zh,
  /fr, /ja; both layouts are handled. Product URLs, with or without an English prefix (/en, /en-us):
  https://www.patek.com/collection/<family>/5167a-001          (ref 5167A-001; case-level 5167A)
  https://www.patek.com/collection/<family>/4962-200r-010      (ref 4962/200R-010; case-level 4962/200R)
Pocket watches and movements (their own sections) and table clocks (27000M-001) are left out.
Product page: accordion sections, each a heading and a sentence or two of prose:
  Case: "Steel. Diameter (10-4 o'clock): 40.8 mm. Thickness: 8.1 mm. Water-resistant to 30m. ..."
        or for shaped cases "Dimensions: 30 x 33.8 mm."
  Strap / Bracelet: "Composite material, black. Steel patented fold-over clasp."
  Movement: "26-330 S C Self-winding Date ... Power reserve: min. 35 hours – max. 45 hours. ...
             Frequency: 28,800 semi-oscillations/hour (4 Hz)."   (its own Diameter: is the movement's)
  Dial: prose.
US price: the page data's {"price":{"amount":27257,"currency":"USD","isoCode":"US"}}, shown as the US
suggested retail price, taxes excluded. No gender.
Images: Cloudinary, patek-res.cloudinary.com/dfsmedia/<id>/<asset>-<rendition>, named in their alt text:
PP_<REF>_SDT (front), _DOS (back), _PRO_3H (side), _DET_* (details). Rendition 51887 of the front is
the full watch, 1920 px wide.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.patek.com"
_PRODUCT = re.compile(r"^https://www\.patek\.com/(?:en(?:-[a-z]{2})?/)?collection/([a-z0-9-]+)/(\d{4,5}[a-z]{0,2}(?:-\d{1,4}[a-z]{0,3})?-\d{3})/?$", re.I)
_NOT_WRISTWATCHES = ("pocket-watches", "movements")
_IMG = re.compile(r"(https://patek-res\.cloudinary\.com/dfsmedia/[0-9a-f]+)/(\d+)-(\d+)")
# alt-text kind -> role, by prefix: "SDT", "SDT_BRAC1" (first strap option), "SDT_ORIGINAL_2", "DOS_BRAC1"...
_ROLES = (("SDT", "front"), ("DOS", "back"), ("PRO_3H", "side"), ("DET_", "detail"))


class Patek(Source):
    slug = "patek"
    name = "Patek Philippe"
    candidate = re.compile(r"patek\.com/(en(-[a-z]{2})?/)?collection/[a-z0-9-]+/\d{4}", re.I)
    not_watches = re.compile(r"/collection/(pocket-watches|movements)/|/\d{5}m-", re.I)        # 27000M etc.: clocks

    def start_urls(self):
        return [BASE + "/sitemap.xml"]

    def link_for(self, url):
        m = _PRODUCT.match(url)
        if not m or m.group(1).lower() in _NOT_WRISTWATCHES:
            return None
        code = m.group(2).upper()
        if re.match(r"\d{5}M-", code):                      # table clocks (27000M), not watches
            return None
        # 4962-200R-010 -> 4962/200R-010, 7200-50G-001 -> 7200/50G-001 (Patek writes a slash there)
        ref = re.sub(r"^(\d{4})-(\d{1,4}[A-Z]{0,3}-\d{3})$", r"\1/\2", code)
        url = BASE + "/collection/" + m.group(1).lower() + "/" + m.group(2).lower()
        return ProductLink(url=url, variant_ref=ref, case_ref=ref.rsplit("-", 1)[0], family=m.group(1).lower())

    def parse_listing(self, url, body):
        out = Listing()
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
        if "<sitemapindex" in body[:2000]:
            # one sitemap per language plus image sitemaps: follow the English page sitemap(s)
            out.pages = [x for x in locs if re.search(r"/sitemap[_-]en(?:[-_][a-z]{2,4})?\.xml$", x, re.I)]
            return out
        for loc in locs:
            if link := self.link_for(loc):
                out.products.append(link)
        return out

    @staticmethod
    def _sections(soup) -> dict[str, str]:
        out: dict[str, str] = {}
        for acc in soup.select("[class*=accordion_content-container]"):
            head = acc.find_previous(["h2", "h3", "h4", "button"])
            k = V.clean(head.get_text(" ")) if head else None
            if k and k not in out:
                out[k] = V.clean(acc.get_text(" ")) or ""
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        sec = self._sections(soup)
        case = sec.get("Case")
        if not case:
            return None

        specs: dict = {}
        m = re.search(r"Diameter[^:]*:\s*([\d.,]+\s*mm)", case, re.I)
        put_num(specs, "case_diameter_mm", V.diameter(m.group(1)) if m else None, m.group(0) if m else None)
        m = re.search(r"Dimensions[^:]*:\s*([\d.,]+\s*x\s*[\d.,]+\s*mm)", case, re.I)
        if m and "case_diameter_mm" not in specs:
            w, l = V.rect(m.group(1))
            put_num(specs, "case_width_mm", w, m.group(0))
            put_num(specs, "case_length_mm", l, m.group(0))
        m = re.search(r"Thickness[^:]*:\s*([\d.,]+\s*mm)", case, re.I)
        put_num(specs, "thickness_mm", V.thickness(m.group(1)) if m else None, m.group(0) if m else None)
        m = re.search(r"Water[- ]resistant[^.]*", case, re.I)
        put_num(specs, "water_resistance_m", V.water_resistance_m(m.group(0)) if m else None, m.group(0) if m else None)
        material = case.split(".")[0].strip()
        if material and not re.search(r"\d", material):
            put_text(specs, "case_material", material, material)
        m = re.search(r"[^.]*crown[^.]*", case, re.I)
        put_text(specs, "crown", norm.crown(m.group(0)) if m else None, m.group(0).strip() if m else None)
        m = re.search(r"[^.]*case ?back[^.]*", case, re.I)
        put_text(specs, "case_back", norm.case_back(m.group(0)) if m else None, m.group(0).strip() if m else None)

        mv = sec.get("Movement") or ""
        # the caliber name comes first: "26-330 S C", "AL 30-660 S C FUS", "R TO 27 QR SID LU CL"
        m = re.match(r"\s*([0-9A-Z][0-9A-Z/ .-]*?)\s+(?=Self-winding|Manual|Automatic|Quartz|Hand-wound)", mv)
        put_text(specs, "caliber", m.group(1).strip() if m else None, mv[:80] or None)
        m = re.search(r"Self-winding|Manual winding|Quartz", mv, re.I)
        put_text(specs, "movement", m.group(0) if m else None, m.group(0) if m else None)
        # "Power reserve: min. 35 hours – max. 45 hours": the full reserve, as other brands quote it
        m = re.search(r"Power reserve:\s*(.{0,30}?\d+\s*hours(?:\s*[–-]\s*max\.\s*\d+\s*hours)?)", mv, re.I)
        hours = [float(h) for h in re.findall(r"(\d+)\s*hours", m.group(1))] if m else []
        put_num(specs, "power_reserve_h", V.power_reserve_h(f"{max(hours):g} hours") if hours else None, m.group(0) if m else None)
        m = re.search(r"Frequency:\s*([^.]*?\))", mv, re.I) or re.search(r"Frequency:\s*([^.]*)", mv, re.I)
        put_num(specs, "frequency_vph", V.frequency_vph(m.group(1)) if m else None, m.group(0) if m else None)
        m = re.search(r"Number of jewels:\s*(\d+)", mv, re.I)
        put_num(specs, "jewels", V.count(m.group(1), 1, 120) if m else None, m.group(0) if m else None)
        fn = mv.split(" Diameter:")[0] if mv else None
        put_text(specs, "functions", norm.functions(fn), fn)
        put_text(specs, "certification", "Patek Philippe Seal" if "Patek Philippe Seal" in mv else None, "Patek Philippe Seal")

        vspecs: dict = {}
        # "Composite material, black. Steel patented fold-over clasp.": the clasp's sentence is kept
        # apart, or its metal would be read as the strap's material
        strap_text = sec.get("Strap") or sec.get("Bracelet")
        strap = clasp = None
        if strap_text:
            parts = [x.strip() for x in re.split(r"(?<=[a-z\)])\.\s+", strap_text.rstrip(".")) if x.strip()]
            clasp = next((x for x in parts if re.search(r"clasp|buckle", x, re.I)), None)
            strap = ". ".join(x for x in parts if x != clasp) or None
            if sec.get("Bracelet") and not sec.get("Strap"):
                strap = "bracelet: " + (strap or "")
        fill_strap(vspecs, strap, clasp, dial=sec.get("Dial"))

        price = None
        m = re.search(r'"price":\{"amount":(\d+(?:\.\d+)?),"currency":"USD","isoCode":"US"\}', html)
        if m:
            price = (float(m.group(1)), "USD")
        t = soup.title.string if soup.title and soup.title.string else ""
        title = V.clean(re.sub(r"\s*ref\.\s*\S+\s*$", "", t.split("|")[0])) or None     # "... ref. 5167A-001"
        return Product(variant_ref=link.variant_ref, case_ref=link.case_ref,
                       title=f"Patek Philippe {title}" if title else None, family=link.family,
                       gender=None, specs=specs, variant_specs=vspecs, price=price)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        soup = BeautifulSoup(html, "lxml")
        key = "PP_" + link.variant_ref.replace("/", "_").replace("-", "_") + "_"
        found: dict[str, list[tuple[str, str, str]]] = {}            # kind -> [(base, asset, rendition)]
        for im in soup.find_all("img"):
            alt = (im.get("alt") or "").upper().replace("-", "_")     # also "PP_5810G-001_SDT"
            m = _IMG.search(im.get("src") or im.get("srcset") or "")
            if m and alt.startswith(key):
                found.setdefault(alt[len(key):], []).append(m.groups())
        images = []
        for kind, seen in found.items():
            base, asset, rendition = seen[0]
            role = next((r for prefix, r in _ROLES if kind.startswith(prefix)), "other")
            if role == "front" and any(r == "51887" and a == asset for _, a, r in seen):
                rendition = "51887"                                 # the full watch, strap ends included
            images.append(Image(f"{base}/{asset}-{rendition}", role, kind.lower()))
        # the plain front first ("SDT", else the first strap option's "SDT_BRAC1"), as on the page
        return ordered_images(sorted(images, key=lambda im: (im.role != "front", im.label != "sdt")))
