"""Discovery audit: notice when a brand's site changes in a way that makes discovery miss watches.

Runs at the end of every `update` (and on its own as `watchsize audit`, offline). Per brand it checks
the latest discovery against the cached listing pages and earlier runs:
  - links: product links found, against the most found by the last few runs. Zero, or a big drop,
    means the listing pages changed (Omega's move to relative links in Oct 2026 gave zero for weeks).
  - unmatched: links on those listing pages that look like watch pages (Source.candidate) but that
    link_for rejects. These are new URL shapes (Longines' watch-hydroconquest-..., JLC's Q905T470).
  - unlisted: fetched watches that the latest discovery no longer lists. A few are discontinued
    models; a large share means discovery is broken.
  - unparsed: product pages fetched in that run that parse_product couldn't read. A large share means
    the product pages changed (Longines' calibre-manual JSON in Oct 2026: 549 of 549). Unparsed pages
    are marked 'error' and not fetched again, so this only counts new failures.
Nothing is fetched; the listing pages come from the cache.
"""
from __future__ import annotations

import gzip
from dataclasses import dataclass, field
from pathlib import Path

from . import sources
from .config import Config

DROP = 0.8              # warn when a discovery finds fewer than this share of the recent best
UNLISTED_SHARE = 0.1    # warn when more than this share of fetched watches is no longer listed
UNPARSED_SHARE = 0.1    # warn when more than this share of the run's product pages didn't parse...
UNPARSED_MIN = 3        # ...and at least this many (a showcase page or two without specs is normal)
HISTORY_RUNS = 5        # earlier runs with discovery to compare against
EXAMPLES = 3


@dataclass
class BrandAudit:
    slug: str
    links: int | None = None            # product links in the latest discovery (None: not recorded)
    best_before: int | None = None      # most links in the earlier runs
    listing_pages: int = 0
    unmatched: list[str] = field(default_factory=list)
    unlisted: int = 0
    fetched: int = 0
    parsed: int = 0                     # product pages parsed / not parsed in that run
    unparsed: int = 0
    warnings: list[str] = field(default_factory=list)

    def line(self) -> str:
        parts = [f"{self.links if self.links is not None else '?'} links"
                 + (f" (best of last runs {self.best_before})" if self.best_before else ""),
                 f"{len(self.unmatched)} unmatched", f"{self.unlisted}/{self.fetched} no longer listed"]
        if self.parsed or self.unparsed:
            parts.append(f"{self.unparsed}/{self.parsed + self.unparsed} pages unparsed")
        return f"[{self.slug}] audit: " + ", ".join(parts) + (" -- OK" if not self.warnings else "")


def _latest_discovery(conn, brand_id: int):
    """The latest run that fetched listing pages for this brand: (run_id, started_at)."""
    return conn.execute(
        """SELECT r.id, r.started_at FROM scrape_run r
           WHERE EXISTS (SELECT 1 FROM page_fetch f WHERE f.run_id = r.id AND f.brand_id = %s
                           AND f.kind IN ('sitemap', 'listing') AND f.outcome = 'ok')
           ORDER BY r.started_at DESC LIMIT 1""", (brand_id,)).fetchone()


def audit_brand(cfg: Config, conn, slug: str) -> BrandAudit:
    src = sources.get(slug)
    a = BrandAudit(slug)
    b_id = conn.execute("SELECT id FROM brand WHERE slug = %s", (slug,)).fetchone()["id"]
    run = _latest_discovery(conn, b_id)
    if run is None:
        a.warnings.append("no discovery has run yet")
        return a

    # links found, this run against earlier ones (recorded in scrape_run.stats by discover)
    key = f"{slug}_product_links"
    hist = [r["n"] for r in conn.execute(
        """SELECT (stats->>%s)::int AS n FROM scrape_run
           WHERE stats ? %s AND started_at <= %s ORDER BY started_at DESC LIMIT %s""",
        (key, key, run["started_at"], HISTORY_RUNS + 1))]
    if hist and conn.execute("SELECT stats ? %s AS ok FROM scrape_run WHERE id = %s",
                             (key, run["id"])).fetchone()["ok"]:
        a.links, earlier = hist[0], hist[1:]
        a.best_before = max(earlier, default=None)
        if a.links == 0:
            a.warnings.append("discovery found no product pages: the listing pages have probably changed")
        elif a.best_before and a.links < DROP * a.best_before:
            a.warnings.append(f"discovery found {a.links} product pages, down from {a.best_before}")

    # watch-like links on the latest listing pages that discovery skips
    raw = Path(cfg.cache_dir)
    pages = conn.execute(
        """SELECT DISTINCT ON (url) url, final_url, cache_path FROM page_fetch
           WHERE run_id = %s AND brand_id = %s AND kind IN ('sitemap', 'listing') AND outcome = 'ok'
             AND cache_path IS NOT NULL
           ORDER BY url, fetched_at DESC""", (run["id"], b_id)).fetchall()
    found: set[str] = set()
    for p in pages:
        try:
            body = gzip.open(raw / p["cache_path"], "rt", encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        a.listing_pages += 1
        found |= src.unmatched(p["final_url"] or p["url"], body)
    a.unmatched = sorted(found)
    if a.unmatched:
        a.warnings.append(f"{len(a.unmatched)} links look like watch pages but don't match the product URL "
                          f"pattern, e.g. " + ", ".join(a.unmatched[:EXAMPLES]))

    # fetched watches that the latest discovery didn't list (last_seen is bumped on every listing)
    row = conn.execute(
        """SELECT count(*) FILTER (WHERE last_seen < %s) AS unlisted, count(*) AS fetched
           FROM variant WHERE brand_id = %s AND status = 'fetched'""", (run["started_at"], b_id)).fetchone()
    a.unlisted, a.fetched = row["unlisted"], row["fetched"]
    if a.fetched and a.unlisted > UNLISTED_SHARE * a.fetched:
        a.warnings.append(f"{a.unlisted} of {a.fetched} fetched watches are no longer listed by discovery")

    # product pages of that run that didn't parse (counted by fetch in scrape_run.stats)
    st = conn.execute("SELECT stats FROM scrape_run WHERE id = %s", (run["id"],)).fetchone()["stats"] or {}
    a.parsed, a.unparsed = int(st.get(f"{slug}_products", 0)), int(st.get(f"{slug}_parse_errors", 0))
    if a.unparsed >= UNPARSED_MIN and a.unparsed > UNPARSED_SHARE * (a.parsed + a.unparsed):
        a.warnings.append(f"{a.unparsed} of {a.parsed + a.unparsed} product pages fetched could not be parsed: "
                          f"the product pages have probably changed (`could not parse` lines in the log)")
    return a


def run_audit(cfg: Config, conn, slugs: list[str], log=print) -> list[BrandAudit]:
    """Audit each brand, log one line each plus its warnings. Returns the audits."""
    out = []
    for slug in slugs:
        a = audit_brand(cfg, conn, slug)
        log(a.line())
        for w in a.warnings:
            log(f"[{slug}] WARNING: {w}")
        out.append(a)
    return out
