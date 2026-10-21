from .base import IMAGE_ROLES, Image, Listing, Product, ProductLink, Source
from .breitling import Breitling
from .cartier import Cartier
from .jlc import JaegerLeCoultre
from .longines import Longines
from .omega import Omega
from .rolex import Rolex
from .tudor import Tudor

SOURCES: dict[str, Source] = {s.slug: s for s in (
    Rolex(), Omega(), Tudor(), Longines(), JaegerLeCoultre(), Breitling(), Cartier())}


def get(slug: str) -> Source:
    try:
        return SOURCES[slug]
    except KeyError:
        raise SystemExit(f"no parser for brand {slug!r}; available: {', '.join(SOURCES)}")
