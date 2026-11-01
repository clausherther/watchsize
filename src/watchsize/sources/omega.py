"""omegawatches.com

No product sitemap. Discovery: /en-us/watches links to collection catalog pages
(/en-us/watches/<collection>/<line>/catalog), each paginated with ?p=2, ?p=3, ... (24 per page).
Since mid-October 2026 the site is a Next.js app: product links are relative (href="/en-us/watch-omega-…"),
the catalog scrolls endlessly, and the page count is in the embedded query state,
  "page_info":{"current_page":1,"page_size":24,"total_pages":3}
The server renders at most pages 1-2 (?p=2 and up all return the first 48), so catalogs with more are
split with the catalog's own filters, which the server applies from the URL:
?filter_watch_casediameter=4614 (30 to < 35 mm), then &filter_movement_type=Q, then case material,
until each part fits in 48 (Constellation has 78 under 30 mm; Diver 300M is all 42 mm). The options and
their counts are in the page's "aggregations". Each part is fetched as page 1 and &p=2.
Product URL ends in the 14-digit reference: ...-21030422001001 = 210.30.42.20.01.001.
  digits 6-7 are the case size in mm (42); we group variants on the first 10 digits
  (210.30.42.20 = line, case/bracelet material, size, movement); dial (01) and variant (001) vary.
Product page: <dd class="technical-data-value" data-code="watch_thickness"> etc.
Omega publishes no gender; the men's filter uses case size.
Images: /media/catalog/product/o/m/<slug>-<14 digits>[-<kind>]-<6 hex>.png, sized with ?w=N.
No kind = the front shot; -portrait-N (caseback, wrist, ...), -head-watch, -watch-wrist.
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from .. import norm
from .. import values as V
from .base import IMAGE_WIDTH, Image, Listing, Product, ProductLink, Source, fill_strap, ordered_images, put_num, put_text

BASE = "https://www.omegawatches.com"
_PRODUCT = re.compile(r"^https://www\.omegawatches\.com/en-us/watch-omega-([a-z0-9-]+?)-(\d{14})/?$")
_RENDERED_PAGES = 2       # catalog pages the server renders (24 watches each)
_SPLIT_BY = ("filter_watch_casediameter", "filter_movement_type", "filter_watch_watchcase")
_CATALOG = re.compile(r'href="(https://www\.omegawatches\.com/en-us/watches/[a-z0-9-]+/[a-z0-9-]+/catalog)"')


def format_ref(d14: str) -> str:
    return f"{d14[0:3]}.{d14[3:5]}.{d14[5:7]}.{d14[7:9]}.{d14[9:11]}.{d14[11:14]}"


def _split(url: str, body: str) -> list[str]:
    """A too-big catalog page's parts: one URL per option of the first filter (not yet in the URL)
    that actually divides it."""
    total = int((re.findall(r'"total_count":(\d+)', body) or [0])[0])
    for code in _SPLIT_BY:
        if f"{code}=" in url:
            continue
        i = body.find('{"attribute_code":"%s"' % code)
        if i < 0:
            continue
        try:                    # top-level options only: Gold's children (Sedna, Moonshine, ...) are inside it
            agg, _ = json.JSONDecoder().raw_decode(body, i)
        except ValueError:
            continue
        opts = [(o.get("count") or 0, str(o.get("value"))) for o in agg.get("options") or []]
        opts = [(n, v) for n, v in dict.fromkeys(opts) if n > 0]
        if len(opts) > 1 or (opts and opts[0][0] < total):
            sep = "&" if "?" in url else "?"
            return [f"{url}{sep}{code}={quote(v)}" for _, v in opts]
    return []


class Omega(Source):
    slug = "omega"
    name = "Omega"
    candidate = re.compile(r"omegawatches\.com/en-us/watch-omega-")

    def start_urls(self):
        return [BASE + "/en-us/watches"]

    def link_for(self, url):
        m = _PRODUCT.match(url.split("?")[0])
        if not m:
            return None
        d = m.group(2)
        family = m.group(1).split("-")[0]           # 'seamaster', 'speedmaster', 'constellation', 'de'...
        if family == "de":
            family = "de-ville"
        ref = format_ref(d)
        return ProductLink(url=url.split("?")[0], variant_ref=ref, case_ref=ref[:12],
                           family=family, size_mm=float(d[5:7]))

    def parse_listing(self, url, body):
        out = Listing()
        seen = set()
        for href in re.findall(r'href="((?:https://www\.omegawatches\.com)?/en-us/watch-omega-[^"?#]+)"', body):
            if href.startswith("/"):
                href = BASE + href
            if (link := self.link_for(href)) and link.variant_ref not in seen:
                seen.add(link.variant_ref)
                out.products.append(link)
        if url.rstrip("/").endswith("/en-us/watches"):
            out.pages.extend(dict.fromkeys(_CATALOG.findall(body)))
        elif "/catalog" in url and out.products:
            m = re.search(r"[?&]p=(\d+)", url)
            page = int(m.group(1)) if m else 1
            pages = [int(n) for n in re.findall(r'"total_pages":(\d+)', body)]
            if pages:
                # Next.js catalog: the server renders pages 1-2 at most (?p=3 and up return the same 48
                # watches as ?p=2), so a bigger catalog is split into case-diameter buckets instead.
                if page == 1 and max(pages) > 1:
                    out.pages.append(url + ("&" if "?" in url else "?") + "p=2")
                if page == 1 and max(pages) > _RENDERED_PAGES:
                    out.pages.extend(_split(url, body))
            elif f"?p={page + 1}" in body or f"&amp;p={page + 1}" in body or f"&p={page + 1}" in body:
                out.pages.append(url.split("?")[0] + f"?p={page + 1}")     # the old site's pager links
        return out

    def parse_product(self, url, html):
        link = self.link_for(url)
        if not link:
            return None
        soup = BeautifulSoup(html, "lxml")
        data = {dd["data-code"]: V.clean(dd.get_text(" ")) for dd in soup.select("dd[data-code]")}
        if not data:
            return None
        g = data.get
        specs: dict = {}
        put_num(specs, "case_diameter_mm", V.diameter(g("watch_casediameter")), g("watch_casediameter"))
        put_num(specs, "thickness_mm", V.thickness(g("watch_thickness")), g("watch_thickness"))
        put_num(specs, "lug_to_lug_mm", V.lug_to_lug(g("watch_lug_to_lug")), g("watch_lug_to_lug"))
        put_num(specs, "lug_width_mm", V.lug_width(g("watch_between_lugs_size")), g("watch_between_lugs_size"))
        put_num(specs, "weight_g", V.weight_g(g("watch_case_weight")), g("watch_case_weight"))
        put_num(specs, "water_resistance_m", V.water_resistance_m(g("watch_waterresistance")), g("watch_waterresistance"))
        put_num(specs, "power_reserve_h", V.power_reserve_h(g("caliber_power_reserve")), g("caliber_power_reserve"))
        put_text(specs, "caliber", V.caliber(g("caliber_product_caliber_option_id")), g("caliber_product_caliber_option_id"))
        put_text(specs, "movement", g("caliber_movement_label"), g("caliber_movement_label"))
        put_text(specs, "case_material", g("watch_watchcase"), g("watch_watchcase"))
        put_text(specs, "crystal", g("watch_crystal"), g("watch_crystal"))

        title = price = None
        siblings: dict[str, tuple] = {}
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(d, dict) and d.get("@type") == "Product":
                title = title or V.clean(d.get("name"))
                offer = d.get("offers") or {}
                if isinstance(offer, dict) and offer.get("price") and offer.get("priceCurrency") == "USD":
                    price = (float(offer["price"]), "USD")
                # "addOn" lists sibling variants (other dials/straps) with their prices
                for o in d.get("addOn") or []:
                    if isinstance(o, dict) and o.get("sku") and o.get("price") and o.get("priceCurrency") == "USD":
                        siblings[o["sku"]] = (float(o["price"]), "USD")
        sku = g("sku")
        variant = sku if sku and re.fullmatch(r"\d{3}\.\d{2}\.\d{2}\.\d{2}\.\d{2}\.\d{3}", sku) else link.variant_ref
        siblings.pop(variant, None)

        # Omega's pages have no functions/certification fields; its product names carry them
        name_text = " ".join(x for x in (title, url) if x).replace("-", " ")
        put_text(specs, "functions", norm.functions(name_text), title)
        put_text(specs, "certification", norm.certification(name_text), title)
        vspecs: dict = {}
        fill_strap(vspecs, g("strap_materials"), g("strap_clasp_type"), dial=g("watch_dial"))
        return Product(variant_ref=variant, case_ref=variant[:12], title=title, family=link.family,
                       gender=None, specs=specs, variant_specs=vspecs, price=price, sibling_prices=siblings)

    def parse_images(self, url, html):
        link = self.link_for(url)
        if not link:
            return []
        d14 = link.variant_ref.replace(".", "")
        images = []
        # (/cache/<hash>/ copies are the same files resized; the plain path is the original)
        for m in re.finditer(r"https://www\.omegawatches\.com/media/catalog/product/(?:cache/[0-9a-f]+/)?"
                             r"([a-z0-9]/[a-z0-9]/[a-z0-9_-]+?-" + d14 + r"(?:-([a-z0-9_-]+?))?-[0-9a-f]{6}\.(?:png|jpe?g))",
                             html):
            kind = m.group(2)
            role = "front" if kind is None else "wrist" if kind == "watch-wrist" else "other"
            images.append(Image(f"{BASE}/media/catalog/product/{m.group(1)}?w={IMAGE_WIDTH}", role, kind or "main"))
        return ordered_images(images)
