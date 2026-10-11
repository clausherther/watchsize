"""Discovery, sampling and (re)parsing. Network access only through Fetcher.get()."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlencode

import psycopg

from . import refs
from .config import BrandConfig, Config
from .fetch import Fetcher, cache_read
from .parse import CatalogPage, ListingPage, parse_catalog, parse_listing, parse_search


@dataclass
class Stats:
    counts: dict = field(default_factory=dict)

    def inc(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n


# ====================================================================== lookups

def brand_row(conn, slug: str) -> dict:
    return conn.execute("SELECT * FROM brand WHERE slug = %s", (slug,)).fetchone()


def find_reference(conn, brand: BrandConfig, brand_id: int, raw: str | None) -> int | None:
    """Map a raw reference string to a known case-level reference via ref or alias."""
    n = refs.normalize(brand.slug, raw)
    if not n:
        return None
    for key in dict.fromkeys([n, refs.base(brand.slug, n)]):
        if not key:
            continue
        row = conn.execute(
            """SELECT id FROM reference WHERE brand_id = %(b)s AND ref = %(k)s
               UNION ALL
               SELECT reference_id FROM reference_alias WHERE brand_id = %(b)s AND alias = %(k)s
               LIMIT 1""",
            {"b": brand_id, "k": key},
        ).fetchone()
        if row:
            return row["id"]
    return None


def add_candidate(conn, brand_id: int, cand: str | None) -> None:
    if not cand:
        return
    conn.execute(
        """INSERT INTO ref_candidate (brand_id, candidate) VALUES (%s, %s)
           ON CONFLICT (brand_id, candidate) DO UPDATE SET seen_count = ref_candidate.seen_count + 1""",
        (brand_id, cand),
    )


def _model_in_scope(conn, brand_id: int, model_name: str | None) -> int | None:
    if not model_name:
        return None
    row = conn.execute(
        "SELECT id FROM model WHERE brand_id = %s AND lower(name) = lower(%s) AND in_scope",
        (brand_id, model_name.strip()),
    ).fetchone()
    return row["id"] if row else None


def _upsert_observations(conn, fetch_id, reference_id, listing_id, dealer_id, source, specs) -> int:
    conn.execute("DELETE FROM observation WHERE fetch_id = %s", (fetch_id,))
    for attr, (vnum, vtext, raw) in specs.items():
        conn.execute(
            """INSERT INTO observation (fetch_id, reference_id, listing_id, dealer_id, source,
                                        attribute, value_num, value_text, raw)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (fetch_id, reference_id, listing_id, dealer_id, source, attr, vnum, vtext, raw),
        )
    return len(specs)


# ====================================================================== page handlers (no network)

def handle_catalog(conn, brand: BrandConfig, brand_id: int, fetch_id: int, cand: str,
                   cat: CatalogPage, stats: Stats) -> int | None:
    """Create/update a reference from a Chrono24 catalog page. Returns reference id if in scope."""
    for link in cat.ref_links:
        add_candidate(conn, brand_id, refs.base(brand.slug, link))

    if not cat.is_reference:
        conn.execute(
            "UPDATE ref_candidate SET status='invalid', checked_at=now() WHERE brand_id=%s AND candidate=%s",
            (brand_id, cand),
        )
        stats.inc("candidates_invalid")
        return None

    canonical = refs.base(brand.slug, cat.ref) or cand
    model_id = _model_in_scope(conn, brand_id, cat.model)
    if model_id is None:
        conn.execute(
            """UPDATE ref_candidate SET status='out_of_scope', checked_at=now(), detail=%s
               WHERE brand_id=%s AND candidate IN (%s, %s)""",
            (cat.model, brand_id, cand, canonical),
        )
        stats.inc("candidates_out_of_scope")
        return None

    ref_id = conn.execute(
        """INSERT INTO reference (brand_id, model_id, ref, catalog_title, catalog_checked_at)
           VALUES (%s, %s, %s, %s, now())
           ON CONFLICT (brand_id, ref) DO UPDATE
             SET model_id = EXCLUDED.model_id, catalog_title = EXCLUDED.catalog_title,
                 catalog_checked_at = now()
           RETURNING id, (xmax = 0) AS inserted""",
        (brand_id, model_id, canonical, cat.title),
    ).fetchone()
    if ref_id["inserted"]:
        stats.inc("references_new")
    rid = ref_id["id"]
    for alias in [cand, *cat.aliases]:
        a = refs.normalize(brand.slug, alias)
        if a and a != canonical:
            conn.execute(
                """INSERT INTO reference_alias (brand_id, alias, reference_id, source)
                   VALUES (%s, %s, %s, 'catalog')
                   ON CONFLICT (brand_id, alias) DO UPDATE SET reference_id = EXCLUDED.reference_id""",
                (brand_id, a, rid),
            )
    _upsert_observations(conn, fetch_id, rid, None, None, "catalog", cat.specs)
    conn.execute(
        """UPDATE ref_candidate SET status='valid', checked_at=now()
           WHERE brand_id=%s AND candidate IN (%s, %s)""",
        (brand_id, cand, canonical),
    )
    conn.execute("UPDATE page_fetch SET parsed_at = now() WHERE id = %s", (fetch_id,))
    stats.inc("candidates_valid")
    return rid


def handle_listing(conn, brand: BrandConfig, brand_id: int, fetch_id: int, listing_id: int,
                   page: ListingPage, stats: Stats) -> None:
    if not page.is_listing:
        conn.execute("UPDATE listing SET status='gone', last_fetch_id=%s WHERE id=%s", (fetch_id, listing_id))
        stats.inc("listings_gone")
        return
    if not page.in_us:
        conn.execute(
            "UPDATE listing SET status='skipped', location=%s, last_fetch_id=%s WHERE id=%s",
            (page.location, fetch_id, listing_id),
        )
        stats.inc("listings_not_us")
        return

    dealer_id = None
    if page.dealer_slug:
        dealer_id = conn.execute(
            """INSERT INTO dealer (c24_slug) VALUES (%s)
               ON CONFLICT (c24_slug) DO UPDATE SET c24_slug = EXCLUDED.c24_slug RETURNING id""",
            (page.dealer_slug,),
        ).fetchone()["id"]

    ref_id = find_reference(conn, brand, brand_id, page.ref_raw)
    if ref_id is None:
        add_candidate(conn, brand_id, refs.base(brand.slug, page.ref_raw))
        stats.inc("listings_unknown_ref")
    conn.execute(
        """UPDATE listing SET status='fetched', dealer_id=%s, reference_id=%s, ref_raw=%s,
                              location=%s, last_fetch_id=%s
           WHERE id=%s""",
        (dealer_id, ref_id, page.ref_raw, page.location, fetch_id, listing_id),
    )
    if ref_id is not None:
        n = _upsert_observations(conn, fetch_id, ref_id, listing_id, dealer_id, "listing", page.specs)
        stats.inc("observations", n)
        conn.execute("UPDATE page_fetch SET parsed_at = now() WHERE id = %s", (fetch_id,))
    stats.inc("listings_fetched")


def _ensure_listing(conn, listing_id: int, url: str, brand_id: int) -> None:
    conn.execute(
        "INSERT INTO listing (id, url, brand_id) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
        (listing_id, url, brand_id),
    )


# ====================================================================== network steps

def _search_url(brand: BrandConfig, **params) -> str:
    q = {
        "manufacturerIds": brand.c24_manufacturer_id,
        "countryIds": "US",
        "sellerType": "Dealer",
        "currencyId": "USD",
        "dosearch": "true",
        **params,
    }
    return "/search/index.htm?" + urlencode(q)


def discover(cfg: Config, conn, fx: Fetcher, brand: BrandConfig, stats: Stats, log=print,
             pages: int | None = None, max_checks: int | None = None, seeds: bool = True) -> None:
    """Find reference numbers: seed model pages, newest search results, then check candidates."""
    b_id = brand_row(conn, brand.slug)["id"]
    pages = cfg.discovery.get("search_pages_per_model", 3) if pages is None else pages
    max_checks = cfg.discovery.get("max_candidate_checks", 60) if max_checks is None else max_checks

    if seeds:
        for path in brand.seed_pages:
            recent = conn.execute(
                "SELECT 1 FROM page_fetch WHERE url LIKE %s AND fetched_at > now() - interval '7 days' AND outcome='ok'",
                ("%" + path,),
            ).fetchone()
            if recent:
                continue
            log(f"seed page {path}")
            pg = fx.get(path, "model")
            sp = parse_search(pg.html, brand.c24_slug)
            for link in sp.ref_links:
                add_candidate(conn, b_id, refs.base(brand.slug, link))
            conn.commit()
            stats.inc("seed_pages")

    for model_id in brand.search_model_ids:
        for p in range(1, pages + 1):
            url = _search_url(brand, models=model_id, pageSize=120, sortorder=5, showpage=p)
            log(f"search model={model_id} page {p}")
            pg = fx.get(url, "search")
            sp = parse_search(pg.html, brand.c24_slug)
            for hit in sp.hits:
                for t in hit.texts:
                    for c in refs.candidates(brand.slug, t):
                        add_candidate(conn, b_id, c)
            for link in sp.ref_links:
                add_candidate(conn, b_id, refs.base(brand.slug, link))
            conn.commit()
            stats.inc("search_pages")
            if not sp.hits:
                break

    check_candidates(cfg, conn, fx, brand, stats, log, limit=max_checks)


def check_candidates(cfg: Config, conn, fx: Fetcher, brand: BrandConfig, stats: Stats, log=print,
                     limit: int = 60) -> None:
    b_id = brand_row(conn, brand.slug)["id"]
    # Already-known refs/aliases don't need a catalog lookup.
    conn.execute(
        """UPDATE ref_candidate c SET status='valid', checked_at=now()
           WHERE c.brand_id=%(b)s AND c.status='pending' AND (
             EXISTS (SELECT 1 FROM reference r WHERE r.brand_id=%(b)s AND r.ref=c.candidate) OR
             EXISTS (SELECT 1 FROM reference_alias a WHERE a.brand_id=%(b)s AND a.alias=c.candidate))""",
        {"b": b_id},
    )
    conn.commit()
    checked = 0
    while checked < limit:
        # Re-query each time: catalog pages link to sibling refs, which join the queue.
        row = conn.execute(
            """SELECT candidate FROM ref_candidate WHERE brand_id=%s AND status='pending'
               ORDER BY seen_count DESC, first_seen LIMIT 1""",
            (b_id,),
        ).fetchone()
        if not row:
            break
        checked += 1
        cand = row["candidate"]
        known = find_reference(conn, brand, b_id, cand)
        if known is not None:
            conn.execute(
                "UPDATE ref_candidate SET status='valid', checked_at=now() WHERE brand_id=%s AND candidate=%s",
                (b_id, cand),
            )
            conn.commit()
            checked -= 1  # no request made
            continue
        log(f"catalog check {cand}")
        pg = fx.get(f"/{brand.c24_slug}/ref-{cand.lower()}.htm", "catalog")
        if pg.outcome != "ok" or "/ref-" not in (pg.final_url or ""):
            # Chrono24 redirects unknown refs to the brand index page.
            conn.execute(
                "UPDATE ref_candidate SET status='invalid', checked_at=now() WHERE brand_id=%s AND candidate=%s",
                (b_id, cand),
            )
            stats.inc("candidates_invalid")
        else:
            cat = parse_catalog(pg.html, brand.c24_slug)
            handle_catalog(conn, brand, b_id, pg.fetch_id, cand, cat, stats)
        conn.commit()
    # Listings whose ref was unknown at fetch time may match now.
    reparse_listings(cfg, conn, brand, stats, only_unmatched=True)


def references_to_sample(conn, brand_id: int, target: int, resample_days: int, only: list[str] | None):
    sql = """
        SELECT r.id, r.ref, coalesce(d.n, 0) AS dealers, r.sampled_at, r.sample_exhausted
        FROM reference r
        JOIN model m ON m.id = r.model_id AND m.in_scope
        LEFT JOIN (SELECT reference_id, count(DISTINCT dealer_id) AS n
                   FROM observation WHERE source='listing' GROUP BY reference_id) d ON d.reference_id = r.id
        WHERE r.brand_id = %(b)s
          AND coalesce(d.n, 0) < %(t)s
          AND (NOT r.sample_exhausted OR r.sampled_at < now() - make_interval(days => %(days)s))
    """
    params = {"b": brand_id, "t": target, "days": resample_days}
    if only:
        sql += " AND r.ref = ANY(%(only)s)"
        params["only"] = only
    sql += " ORDER BY coalesce(d.n, 0), r.sampled_at NULLS FIRST, r.id"
    return conn.execute(sql, params).fetchall()


def sample(cfg: Config, conn, fx: Fetcher, brand: BrandConfig, stats: Stats, log=print,
           only: list[str] | None = None, max_refs: int | None = None) -> None:
    """For each under-sampled reference, search US dealer listings and fetch a few of them."""
    b_id = brand_row(conn, brand.slug)["id"]
    target = int(cfg.sampling.get("target_dealers", 5))
    per_ref = int(cfg.sampling.get("max_listing_fetches_per_ref", 10))
    days = int(cfg.sampling.get("resample_after_days", 30))

    todo = references_to_sample(conn, b_id, target, days, only)
    if max_refs:
        todo = todo[:max_refs]
    log(f"{len(todo)} references to sample")
    for r in todo:
        if fx.remaining_today() < 2:
            log("daily budget nearly used up; stopping sampling")
            break
        log(f"[{r['ref']}] {r['dealers']} dealers so far")
        pg = fx.get(_search_url(brand, query=r["ref"], pageSize=60), "search")
        sp = parse_search(pg.html, brand.c24_slug)
        stats.inc("search_pages")
        ids = [h.listing_id for h in sp.hits]
        seen = {
            x["id"] for x in conn.execute(
                "SELECT id FROM listing WHERE id = ANY(%s) AND status <> 'new'", (ids,)
            )
        }
        fresh = [h for h in sp.hits if h.listing_id not in seen]
        fetched = 0
        for hit in fresh:
            if fetched >= per_ref:
                break
            have = conn.execute(
                "SELECT count(DISTINCT dealer_id) AS n FROM observation WHERE reference_id=%s AND source='listing'",
                (r["id"],),
            ).fetchone()["n"]
            if have >= target:
                break
            _ensure_listing(conn, hit.listing_id, hit.url, b_id)
            lp = fx.get(hit.url, "listing")
            page = parse_listing(lp.html, lp.final_url or hit.url) if lp.outcome == "ok" else \
                ListingPage(hit.listing_id, False, None, None, None, None)
            handle_listing(conn, brand, b_id, lp.fetch_id, hit.listing_id, page, stats)
            conn.commit()
            fetched += 1
        exhausted = fetched >= len(fresh)
        conn.execute(
            "UPDATE reference SET sampled_at = now(), sample_exhausted = %s WHERE id = %s",
            (exhausted, r["id"]),
        )
        conn.commit()
        stats.inc("references_sampled")


# ====================================================================== offline re-parse

def reparse_listings(cfg: Config, conn, brand: BrandConfig, stats: Stats, only_unmatched: bool = False) -> None:
    b_id = brand_row(conn, brand.slug)["id"]
    sql = """SELECT l.id, f.id AS fetch_id, f.cache_path, f.final_url, f.url
             FROM listing l JOIN page_fetch f ON f.id = l.last_fetch_id
             WHERE l.brand_id = %s AND f.outcome = 'ok' AND f.cache_path IS NOT NULL"""
    if only_unmatched:
        sql += " AND l.status = 'fetched' AND l.reference_id IS NULL"
    for row in conn.execute(sql, (b_id,)).fetchall():
        html = cache_read(cfg.cache_dir, row["cache_path"])
        page = parse_listing(html, row["final_url"] or row["url"])
        handle_listing(conn, brand, b_id, row["fetch_id"], row["id"], page, stats)
        stats.inc("reparsed_listings")
    conn.commit()


def reparse_catalog(cfg: Config, conn, brand: BrandConfig, stats: Stats) -> None:
    b_id = brand_row(conn, brand.slug)["id"]
    rows = conn.execute(
        """SELECT DISTINCT ON (url) id, url, final_url, cache_path FROM page_fetch
           WHERE kind = 'catalog' AND outcome = 'ok' AND cache_path IS NOT NULL AND final_url LIKE %s
           ORDER BY url, fetched_at DESC""",
        (f"%/{brand.c24_slug}/ref-%",),
    ).fetchall()
    for row in rows:
        cand = row["url"].rsplit("/ref-", 1)[1].removesuffix(".htm").upper()
        cat = parse_catalog(cache_read(cfg.cache_dir, row["cache_path"]), brand.c24_slug)
        handle_catalog(conn, brand, b_id, row["id"], cand, cat, stats)
        stats.inc("reparsed_catalog")
    conn.commit()
