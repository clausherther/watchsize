from .base import IMAGE_ROLES, Image, Listing, Product, ProductLink, Source
from .breitling import Breitling
from .cartier import Cartier
from .grandseiko import GrandSeiko
from .iwc import IWC
from .jlc import JaegerLeCoultre
from .longines import Longines
from .omega import Omega
from .patek import Patek
from .rolex import Rolex
from .tudor import Tudor
from .vacheron import Vacheron

SOURCES: dict[str, Source] = {s.slug: s for s in (
    Rolex(), Omega(), Tudor(), Longines(), JaegerLeCoultre(), Breitling(), Cartier(),
    GrandSeiko(), IWC(), Vacheron(), Patek())}


def get(slug: str) -> Source:
    try:
        return SOURCES[slug]
    except KeyError:
        raise SystemExit(f"no parser for brand {slug!r}; available: {', '.join(SOURCES)}")
