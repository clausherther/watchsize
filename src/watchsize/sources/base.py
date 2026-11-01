"""What every brand source provides. Sources only parse; they never touch the network or DB."""
from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass, field

Spec = tuple  # (value_num | None, value_text | None, raw text)


@dataclass
class ProductLink:
    url: str
    variant_ref: str                 # full official code of this product page
    case_ref: str                    # case-level reference it belongs to
    family: str | None = None
    size_mm: float | None = None     # case size if it can be read from the URL/reference (Omega)


@dataclass
class Listing:
    """What a non-product page (sitemap, collection page) points to."""
    products: list[ProductLink] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)       # more listing pages to visit


@dataclass
class Product:
    variant_ref: str
    case_ref: str
    title: str | None
    family: str | None
    gender: str | None                                   # 'men' | 'women' | 'intermediate' | 'unisex' | None
    specs: dict[str, Spec] = field(default_factory=dict)
    related: list[ProductLink] = field(default_factory=list)   # other products linked from the page
    discontinued: bool | None = None                           # brand says no longer in the collection
    variant_specs: dict[str, Spec] = field(default_factory=dict)   # bracelet, clasp, dial: this variant only
    price: tuple | None = None                                  # (amount, 'USD') list price of this variant
    sibling_prices: dict[str, tuple] = field(default_factory=dict)  # variant_ref -> (amount, currency)


# What an image shows. 'front' is the plain upright product shot (the one `watchsize images`
# downloads); 'detail' is a close-up (dial, bezel, lume); 'other' is a product shot whose angle
# the page doesn't tell us.
IMAGE_ROLES = ("front", "back", "side", "wrist", "lifestyle", "detail", "other")
IMAGE_WIDTH = 1200       # where the brand's image server takes a size, links ask for about this


@dataclass
class Image:
    url: str                         # absolute, at about IMAGE_WIDTH where the server allows it
    role: str                        # one of IMAGE_ROLES
    label: str | None = None         # the brand's own name for the shot (path segment, alt text)


def ordered_images(images: list[Image]) -> list[Image]:
    """Drop repeated URLs and put the fronts first (the first one is the main front shot);
    otherwise keep the page's order."""
    seen, out = set(), []
    for im in images:
        if im.url not in seen:
            seen.add(im.url)
            out.append(im)
    return sorted(out, key=lambda im: im.role != "front")


def cloudinary_by_kind(html: str, pattern: str) -> dict[str, str]:
    """Rolex and Tudor serve images from Cloudinary: .../image/upload/<transforms>/v1/.../<kind>/<file>.
    `pattern` matches one URL with the kind as group 1. Returns {kind: url at IMAGE_WIDTH}, in page
    order, preferring a sized plain transform over the page's landscape/portrait 'cover' crops
    and over the unsized original (which gets the sites' own c_limit,w_N transform added)."""
    found: dict[str, list[str]] = {}
    for m in re.finditer(pattern, html):
        found.setdefault(m.group(1), []).append(m.group(0))
    out = {}
    for kind, urls in found.items():
        best = min(urls, key=lambda u: (not re.search(r"\bw_\d+", u), "cover" in u,
                                        "landscape" in u or "portrait" in u))
        if re.search(r"\bw_\d+", best):
            best = re.sub(r"\bw_\d+", f"w_{IMAGE_WIDTH}", best)
        else:
            best = best.replace("/image/upload/", f"/image/upload/c_limit,w_{IMAGE_WIDTH}/", 1)
        out[kind] = best.replace("http://", "https://", 1)
    return out


_LINKS = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>|href=\"([^\"#?]+)\"")


class Source:
    slug: str = ""
    name: str = ""
    # For the discovery audit: a loose pattern for URLs that look like a watch page, and the ones
    # among them known not to be (archive pieces, collectibles). A URL that matches `candidate`,
    # isn't skipped and isn't accepted by link_for means the site changed its URLs.
    candidate: re.Pattern | None = None
    not_watches: re.Pattern | None = None

    def start_urls(self) -> list[str]:
        """Sitemaps / catalog pages where discovery begins."""
        raise NotImplementedError

    def parse_listing(self, url: str, body: str) -> Listing:
        raise NotImplementedError

    def link_for(self, url: str) -> ProductLink | None:
        """Recognise a product URL and derive its refs; None if not a product page."""
        raise NotImplementedError

    def unmatched(self, url: str, body: str) -> set[str]:
        """Links on a listing page that look like watch pages but that discovery would skip."""
        if self.candidate is None:
            return set()
        base = re.match(r"https?://[^/]+", url)
        out = set()
        for loc, href in _LINKS.findall(body):
            u = htmllib.unescape(loc or href)
            if u.startswith("/") and base:
                u = base.group(0) + u
            if (self.candidate.search(u) and not (self.not_watches and self.not_watches.search(u))
                    and self.link_for(u) is None):
                out.add(u.rstrip("/"))
        return out

    def parse_product(self, url: str, html: str) -> Product | None:
        raise NotImplementedError

    def parse_images(self, url: str, html: str) -> list[Image]:
        """Image links of this product page's own watch, main front shot first."""
        return []


def fill_strap(vspecs: dict, strap_text: str | None, clasp_text: str | None = None,
               buckle_width: float | None = None, interchangeable_text: str | None = None,
               dial: str | None = None) -> None:
    """Fill the variant-level bracelet/clasp/dial fields from the brand's wording."""
    from .. import norm

    both = " ".join(dict.fromkeys(t for t in (strap_text, clasp_text) if t))
    put_text(vspecs, "strap_type", norm.strap_type(strap_text), strap_text)
    put_text(vspecs, "strap_material", norm.strap_material(strap_text), strap_text)
    put_text(vspecs, "strap_details", strap_text, strap_text)
    ctype = norm.clasp_type(clasp_text or both)
    if ctype == "other" and not clasp_text:
        ctype = None                    # strap text that doesn't mention a clasp says nothing about it
    put_text(vspecs, "clasp_type", ctype, clasp_text or both)
    put_text(vspecs, "clasp_adjustment", norm.clasp_adjustment(both), both)
    put_text(vspecs, "clasp_details", clasp_text, clasp_text)
    inter = interchangeable_text if interchangeable_text is not None else both
    put_text(vspecs, "strap_interchangeable", norm.interchangeable(inter), inter)
    put_num(vspecs, "buckle_width_mm", buckle_width, f"{buckle_width} mm" if buckle_width else None)
    put_text(vspecs, "dial", dial, dial)


def put_num(specs: dict, attr: str, value, raw) -> None:
    if value is not None:
        specs[attr] = (value, None, raw)


def put_text(specs: dict, attr: str, value, raw) -> None:
    if value:
        specs[attr] = (None, value, raw)
