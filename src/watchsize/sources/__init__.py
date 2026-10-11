from .base import Listing, Product, ProductLink, Source
from .longines import Longines
from .omega import Omega
from .rolex import Rolex
from .tudor import Tudor

SOURCES: dict[str, Source] = {s.slug: s for s in (Rolex(), Omega(), Tudor(), Longines())}


def get(slug: str) -> Source:
    try:
        return SOURCES[slug]
    except KeyError:
        raise SystemExit(f"no parser for brand {slug!r}; available: {', '.join(SOURCES)}")
