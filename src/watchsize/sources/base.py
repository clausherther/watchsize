"""What every brand source provides. Sources only parse; they never touch the network or DB."""
from __future__ import annotations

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


class Source:
    slug: str = ""
    name: str = ""

    def start_urls(self) -> list[str]:
        """Sitemaps / catalog pages where discovery begins."""
        raise NotImplementedError

    def parse_listing(self, url: str, body: str) -> Listing:
        raise NotImplementedError

    def link_for(self, url: str) -> ProductLink | None:
        """Recognise a product URL and derive its refs; None if not a product page."""
        raise NotImplementedError

    def parse_product(self, url: str, html: str) -> Product | None:
        raise NotImplementedError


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
