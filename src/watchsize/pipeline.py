"""Discovery and fetching for official brand sites. Network access only through Fetcher.get()."""
from __future__ import annotations

import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from . import sources
from .config import BrandConfig, Config
from .fetch import Blocked, DailyCapReached, Fetcher, Stopped, cache_read
from .sources import Image, Product, ProductLink


@dataclass
class Stats:
    counts: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def inc(self, key: str, n: int = 1) -> None:
        with self._lock:
            self.counts[key] = self.counts.get(key, 0) + n


def _dur(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m{sec % 60:02d}s"


class Progress:
    """Where each brand is, for the periodic progress line. Thread-safe.
    watchsize.ui.LiveProgress subclasses this to draw live per-brand progress bars."""

    live = False          # True when bars are drawn, so per-step log lines can be skipped

    def __init__(self):
        self._lock = threading.Lock()
        self._s: dict[str, dict] = {}

    def finish(self, slug: str, outcome: str, summary: str, processed: int = 0) -> None:
        self.set(slug, "done" if outcome == "done" else outcome.split(":")[0])

    def set(self, slug: str, phase: str, done: int = 0, total: int | None = None) -> None:
        with self._lock:
            st = self._s.setdefault(slug, {"started": time.monotonic()})
            st.update(phase=phase, done=done, total=total, phase_started=time.monotonic())

    def step(self, slug: str, n: int = 1) -> None:
        with self._lock:
            if slug in self._s:
                self._s[slug]["done"] += n

    def eta(self, slug: str) -> str:
        with self._lock:
            st = self._s.get(slug, {})
            done, total = st.get("done", 0), st.get("total")
            if not total or not done:
                return ""
            per = (time.monotonic() - st["phase_started"]) / done
            return f"~{_dur(per * (total - done))} left"

    def elapsed(self, slug: str) -> str:
        with self._lock:
            st = self._s.get(slug)
            return _dur(time.monotonic() - st["started"]) if st else "0m00s"

    def line(self) -> str:
        parts = []
        for slug in sorted(self._s):
            with self._lock:
                st = dict(self._s[slug])
            if st["phase"] == "fetching" and st.get("total"):
                parts.append(f"{slug} {st['done']}/{st['total']} {self.eta(slug)}".rstrip())
            elif st["phase"] == "discovery":
                parts.append(f"{slug} discovering (page {st['done']})")
            else:
                parts.append(f"{slug} {st['phase']}")
        return " · ".join(parts)


_NO_PROGRESS = Progress()


def brand_id(conn, slug: str) -> int:
    return conn.execute("SELECT id FROM brand WHERE slug = %s", (slug,)).fetchone()["id"]


# ====================================================================== storage

def upsert_link(conn, b_id: int, link: ProductLink, b: BrandConfig, related: bool = False) -> bool:
    """Record a product page found during discovery. Returns True if it is new.
    related=True: a link found on another product page rather than in the brand's listings. It only
    adds watches discovery doesn't know; it never changes a known one's address or "last listed"
    time (those belong to discovery and the discovery audit)."""
    if related:
        if conn.execute("SELECT 1 FROM variant WHERE brand_id = %s AND variant_ref = %s",
                        (b_id, link.variant_ref)).fetchone():
            return False
        ref_id = conn.execute(
            """INSERT INTO reference (brand_id, ref, family) VALUES (%s, %s, %s)
               ON CONFLICT (brand_id, ref) DO UPDATE SET family = COALESCE(reference.family, EXCLUDED.family)
               RETURNING id""",
            (b_id, link.case_ref, link.family),
        ).fetchone()["id"]
        return conn.execute(
            """INSERT INTO variant (brand_id, reference_id, variant_ref, url, family, status)
               VALUES (%s, %s, %s, %s, %s, 'new') ON CONFLICT (brand_id, variant_ref) DO NOTHING
               RETURNING id""",
            (b_id, ref_id, link.variant_ref, link.url, link.family),
        ).fetchone() is not None
    ref_id = conn.execute(
        """INSERT INTO reference (brand_id, ref, family) VALUES (%s, %s, %s)
           ON CONFLICT (brand_id, ref) DO UPDATE
             SET last_seen = now(), family = COALESCE(reference.family, EXCLUDED.family)
           RETURNING id""",
        (b_id, link.case_ref, link.family),
    ).fetchone()["id"]
    # every model is fetched, whatever its gender; is_mens is decided afterwards in resolve
    row = conn.execute(
        """INSERT INTO variant (brand_id, reference_id, variant_ref, url, family, status)
           VALUES (%s, %s, %s, %s, %s, 'new')
           ON CONFLICT (brand_id, variant_ref) DO UPDATE
             SET last_seen = now(), url = EXCLUDED.url
           RETURNING (xmax = 0) AS inserted""",
        (b_id, ref_id, link.variant_ref, link.url, link.family),
    ).fetchone()
    return row["inserted"]


def record_price(conn, variant_id: int, amount: float, currency: str, source: str,
                 fetch_id: int | None, seen_at) -> None:
    """Price history: extend the current row if the price is unchanged, else start a new one.

    Safe to replay (reparse): an observation already covered by a row with the same price is a
    no-op, and an observation older than the current row never becomes the current price.
    A price listed on a sibling's page never replaces a newer one from the variant's own page."""
    covered = conn.execute(
        """SELECT 1 FROM variant_price WHERE variant_id = %s AND price = %s AND currency = %s
             AND %s BETWEEN first_seen AND last_seen LIMIT 1""",
        (variant_id, amount, currency, seen_at),
    ).fetchone()
    if covered:
        return
    cur = conn.execute(
        """SELECT id, price, currency, source, last_seen FROM variant_price WHERE variant_id = %s
           ORDER BY last_seen DESC, id DESC LIMIT 1""",
        (variant_id,),
    ).fetchone()
    if cur and seen_at < cur["last_seen"]:
        return                                   # older than what we already know: history only grows forward
    if cur and float(cur["price"]) == float(amount) and cur["currency"] == currency:
        conn.execute(
            """UPDATE variant_price SET last_seen = %s,
                      source = CASE WHEN %s = 'page' THEN 'page' ELSE source END,
                      fetch_id = CASE WHEN %s = 'page' THEN %s ELSE fetch_id END
               WHERE id = %s""",
            (seen_at, source, source, fetch_id, cur["id"]),
        )
        return
    if cur and source == "sibling" and cur["source"] == "page" and seen_at == cur["last_seen"]:
        return                                   # same moment: the variant's own page wins
    conn.execute(
        """INSERT INTO variant_price (variant_id, price, currency, source, fetch_id, first_seen, last_seen)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (variant_id, amount, currency, source, fetch_id, seen_at, seen_at),
    )


def store_product(conn, b_id: int, variant_id: int, fetch_id: int, p: Product) -> int:
    """Save what a product page says. Returns the number of values stored."""
    ref_id = conn.execute("SELECT reference_id FROM variant WHERE id = %s", (variant_id,)).fetchone()["reference_id"]
    conn.execute(
        """UPDATE reference SET title = COALESCE(%s, title), gender = COALESCE(%s, gender),
                                family = COALESCE(family, %s), discontinued = COALESCE(%s, discontinued)
           WHERE id = %s""",
        (p.title, p.gender, p.family, p.discontinued, ref_id),
    )
    conn.execute("DELETE FROM observation WHERE fetch_id = %s", (fetch_id,))
    values = {**p.specs, **p.variant_specs}
    for attr, (vnum, vtext, raw) in values.items():
        conn.execute(
            """INSERT INTO observation (fetch_id, reference_id, variant_id, attribute, value_num, value_text, raw)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (fetch_id, ref_id, variant_id, attr, vnum, vtext, raw),
        )
    conn.execute("UPDATE variant SET status='fetched', last_fetch_id=%s WHERE id=%s", (fetch_id, variant_id))

    seen_at = conn.execute("SELECT fetched_at FROM page_fetch WHERE id = %s", (fetch_id,)).fetchone()["fetched_at"]
    if p.price:
        record_price(conn, variant_id, p.price[0], p.price[1], "page", fetch_id, seen_at)
    for vref, (amount, currency) in p.sibling_prices.items():
        sib = conn.execute("SELECT id FROM variant WHERE brand_id = %s AND variant_ref = %s", (b_id, vref)).fetchone()
        if sib:
            record_price(conn, sib["id"], amount, currency, "sibling", fetch_id, seen_at)
    return len(values)


def store_images(conn, variant_id: int, fetch_id: int, images: list[Image]) -> int:
    """Save the image links a product page shows (main front shot first). Links no longer on
    the page are dropped, unless their file was downloaded. Returns the number of links."""
    for pos, im in enumerate(images):
        conn.execute(
            """INSERT INTO variant_image (variant_id, url, role, position, label, fetch_id)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (variant_id, url) DO UPDATE
                 SET role = EXCLUDED.role, position = EXCLUDED.position, label = EXCLUDED.label,
                     fetch_id = EXCLUDED.fetch_id""",
            (variant_id, im.url, im.role, pos, im.label, fetch_id),
        )
    urls = [im.url for im in images]
    conn.execute("DELETE FROM variant_image WHERE variant_id = %s AND url <> ALL(%s) AND path IS NULL",
                 (variant_id, urls))
    conn.execute("UPDATE variant_image SET fetch_id = NULL WHERE variant_id = %s AND url <> ALL(%s)",
                 (variant_id, urls))        # downloaded, no longer on the page: kept with its file
    return len(images)


# ====================================================================== network steps

def discover(cfg: Config, conn, fx: Fetcher, b: BrandConfig, stats: Stats, log=print,
             max_pages: int = 300, progress: Progress = _NO_PROGRESS) -> None:
    """Walk the brand's sitemap / catalog pages and record every product page found."""
    src = sources.get(b.slug)
    b_id = brand_id(conn, b.slug)
    queue, seen = deque(src.start_urls()), set()
    new = 0
    links: set[str] = set()          # distinct product pages (catalog pages overlap)
    progress.set(b.slug, "discovery")
    if not progress.live:
        log(f"[{b.slug}] discovering product pages...")
    while queue and len(seen) < max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        page = fx.get(url, "sitemap" if url.endswith(".xml") else "listing")
        if page is None or page.outcome != "ok":
            continue
        listing = src.parse_listing(page.final_url or url, page.html)
        for link in listing.products:
            links.add(link.url)
            new += upsert_link(conn, b_id, link, b)
        for nxt in listing.pages:
            if nxt not in seen:
                queue.append(nxt)
        conn.commit()
        stats.inc(f"{b.slug}_listing_pages")
        progress.step(b.slug)
    log(f"[{b.slug}] discovery: {len(seen)} listing pages, {len(links)} product links, {new} new")
    stats.inc(f"{b.slug}_new_variants", new)
    stats.inc(f"{b.slug}_product_links", len(links))          # for the discovery audit


def variants_to_fetch(conn, b_id: int, per_ref: int, refresh_days: int = 0):
    """Pages to fetch: new variants (up to `per_ref` per reference counting those already fetched;
    0 = every variant), then, if refresh_days > 0, fetched pages older than that (price checks)."""
    return conn.execute(
        """
        WITH have AS (
            SELECT reference_id, count(*) AS n FROM variant
            WHERE brand_id = %(b)s AND status = 'fetched' GROUP BY reference_id),
        fresh AS (
            SELECT v.id, v.url, v.variant_ref, v.reference_id, 0 AS prio,
                   row_number() OVER (PARTITION BY v.reference_id ORDER BY v.variant_ref) AS rn,
                   coalesce(h.n, 0) AS have
            FROM variant v LEFT JOIN have h ON h.reference_id = v.reference_id
            WHERE v.brand_id = %(b)s AND v.status = 'new'),
        stale AS (
            SELECT v.id, v.url, v.variant_ref, v.reference_id, 1 AS prio, 1 AS rn, 0 AS have
            FROM variant v JOIN page_fetch f ON f.id = v.last_fetch_id
            WHERE v.brand_id = %(b)s AND v.status = 'fetched' AND %(days)s > 0
              AND f.fetched_at < now() - make_interval(days => %(days)s))
        SELECT id, url, variant_ref, reference_id FROM (
            SELECT * FROM fresh WHERE %(per)s <= 0 OR rn <= %(per)s - have
            UNION ALL SELECT * FROM stale) t
        ORDER BY prio, reference_id, variant_ref
        """,
        {"b": b_id, "per": per_ref, "days": refresh_days},
    ).fetchall()


def fetch_products(cfg: Config, conn, fx: Fetcher, b: BrandConfig, stats: Stats, log=print,
                   limit: int | None = None, progress: Progress = _NO_PROGRESS) -> None:
    """Fetch product pages; repeats while pages reveal new variants (Tudor links its siblings)."""
    src = sources.get(b.slug)
    b_id = brand_id(conn, b.slug)
    done = 0
    attempted: set[int] = set()          # a refreshed page stays 'fetched'; don't loop on it
    for _round in range(10):
        todo = variants_to_fetch(conn, b_id, b.variants_per_reference, b.refresh_after_days)
        todo = [v for v in todo if v["id"] not in attempted]
        if limit is not None:
            todo = todo[: max(0, limit - done)]
        if not todo:
            break
        log(f"[{b.slug}] {len(todo)} product pages to fetch")
        progress.set(b.slug, "fetching", 0, len(todo))
        for i, v in enumerate(todo, 1):
            attempted.add(v["id"])
            _fetch_one(conn, fx, src, b, b_id, v, stats, log)
            done += 1
            progress.step(b.slug)
            if not progress.live and i % 25 == 0 and i < len(todo):
                log(f"[{b.slug}] {i}/{len(todo)} fetched {progress.eta(b.slug)}".rstrip())
    if done == 0:
        log(f"[{b.slug}] nothing new to fetch")


def _settle_url(conn, src, v, final_url: str | None) -> str:
    """When the site redirected a variant to its real page (a link made from a related-product code
    lands there), keep that address and its collection. Returns the URL to parse the page with."""
    if not final_url or final_url == v["url"]:
        return v["url"]
    lk = src.link_for(final_url)
    if lk is None or lk.variant_ref != v["variant_ref"] or lk.url == v["url"]:
        return v["url"]
    conn.execute("UPDATE variant SET url = %s, family = coalesce(%s, family) WHERE id = %s", (lk.url, lk.family, v["id"]))
    if lk.family:
        conn.execute(
            """UPDATE reference SET family = %s WHERE id = %s
               AND NOT EXISTS (SELECT 1 FROM variant x WHERE x.reference_id = %s AND x.id <> %s AND x.status = 'fetched')""",
            (lk.family, v["reference_id"], v["reference_id"], v["id"]))
    return lk.url


def _fetch_one(conn, fx, src, b, b_id, v, stats, log) -> None:
    page = fx.get(v["url"], "product")
    if page is None:
        conn.execute("UPDATE variant SET status='skipped', skip_reason='robots.txt' WHERE id=%s", (v["id"],))
    elif page.outcome != "ok":
        conn.execute("UPDATE variant SET status='gone', last_fetch_id=%s WHERE id=%s", (page.fetch_id, v["id"]))
        stats.inc(f"{b.slug}_gone")
    else:
        url = _settle_url(conn, src, v, page.final_url)
        p = src.parse_product(url, page.html)
        if p is None:
            conn.execute("UPDATE variant SET status='error', last_fetch_id=%s WHERE id=%s", (page.fetch_id, v["id"]))
            log(f"[{b.slug}] could not parse {url}")
            stats.inc(f"{b.slug}_parse_errors")
        else:
            store_product(conn, b_id, v["id"], page.fetch_id, p)
            store_images(conn, v["id"], page.fetch_id, src.parse_images(url, page.html))
            stats.inc(f"{b.slug}_products")
            for link in p.related:
                stats.inc(f"{b.slug}_new_variants", upsert_link(conn, b_id, link, b, related=True))
    conn.commit()


def run_brands(cfg: Config, conn, fx: Fetcher, brands: list[BrandConfig], stats: Stats, log,
               do_discover: bool, do_fetch: bool, limit: int | None = None,
               progress: Progress = _NO_PROGRESS) -> list[str]:
    """Run each brand in turn. A block on one site stops that brand only. Returns blocked brands."""
    blocked = []
    for b in brands:
        fx.for_brand(b.slug)                     # the daily cap is per brand
        try:
            if do_discover:
                discover(cfg, conn, fx, b, stats, log, progress=progress)
            if do_fetch:
                fetch_products(cfg, conn, fx, b, stats, log, limit=limit, progress=progress)
        except Blocked as e:
            conn.rollback()
            blocked.append(b.slug)
            log(f"[{b.slug}] BLOCKED: {e}. Skipping {b.name} for this run; try again another day.")
    return blocked


def run_parallel(cfg: Config, brands: list[BrandConfig], run_id: int, stats: Stats, log,
                 do_discover: bool, do_fetch: bool, limit: int | None = None,
                 make_fetcher=None, connect=None, progress_every_s: float = 30,
                 progress: Progress | None = None) -> dict[str, str]:
    """One worker per brand, each with its own HTTP session, DB connection and pacing, so every
    site still sees one request at a time. The daily cap is per brand (counted in the DB).
    Returns {brand: outcome} where outcome is 'done', 'blocked', 'daily_cap', 'stopped' or 'error: ...'."""
    from . import db as _db
    from .fetch import make_fetcher as _mf

    make_fetcher = make_fetcher or _mf
    connect = connect or _db.connect
    outcomes: dict[str, str] = {}
    fetchers: list[Fetcher] = []
    progress = progress or Progress()
    if progress.live:
        progress_every_s = 0          # the bars replace the periodic summary line

    def worker(b: BrandConfig) -> None:
        blog = lambda m: log(m if m.startswith("[") else f"[{b.slug}] {m.strip()}")
        conn = connect(cfg)
        t0 = time.monotonic()
        progress.set(b.slug, "starting")
        try:
            with make_fetcher(cfg, conn, run_id, blog) as fx:
                fetchers.append(fx)
                blocked = run_brands(cfg, conn, fx, [b], stats, blog, do_discover, do_fetch, limit, progress)
            outcomes[b.slug] = "blocked" if blocked else "done"
        except DailyCapReached as e:
            outcomes[b.slug] = "daily_cap"
            blog(f"stopped: {e}")
        except Stopped:
            outcomes[b.slug] = "stopped"
        except RuntimeError as e:                      # network / HTTP failure: one line is enough
            outcomes[b.slug] = f"error: {e}"
            blog(f"stopped on error: {e}")
        except Exception as e:
            outcomes[b.slug] = f"error: {e}"
            blog(traceback.format_exc())
        finally:
            conn.close()
            stats.inc(f"{b.slug}_seconds", int(time.monotonic() - t0))      # for the end-of-run table
            c = stats.counts
            outcome = outcomes.get(b.slug, "stopped")
            summary = (f"{c.get(b.slug + '_products', 0)} read, {c.get(b.slug + '_new_variants', 0)} new, "
                       f"{c.get(b.slug + '_gone', 0)} gone, {c.get(b.slug + '_parse_errors', 0)} unparsed")
            elapsed = progress.elapsed(b.slug)
            processed = sum(c.get(f"{b.slug}_{k}", 0) for k in ("products", "gone", "parse_errors"))
            progress.finish(b.slug, outcome, f"{summary} in {elapsed}", processed)
            blog(f"finished ({outcome}) after {elapsed}: {summary}")

    pool = ThreadPoolExecutor(max_workers=max(1, len(brands)), thread_name_prefix="watchsize")
    futures = [pool.submit(worker, b) for b in brands]
    last_beat = time.monotonic()
    try:
        while not all(f.done() for f in futures):
            wait(futures, timeout=0.5)
            if progress_every_s and time.monotonic() - last_beat >= progress_every_s:
                last_beat = time.monotonic()
                if not all(f.done() for f in futures):
                    log(f"progress: {progress.line()}  ({sum(f.count for f in fetchers)} requests this run)")
    except KeyboardInterrupt:
        log("interrupted: finishing the current request on each site, then stopping...")
        for fx in fetchers:
            fx.stop.set()
        wait(futures)
        raise
    finally:
        pool.shutdown(wait=True)
    return outcomes


# ====================================================================== offline re-parse

def reparse(cfg: Config, conn, b: BrandConfig, stats: Stats) -> None:
    src = sources.get(b.slug)
    b_id = brand_id(conn, b.slug)
    rows = conn.execute(
        """SELECT v.id, v.url, f.id AS fetch_id, f.cache_path FROM variant v
           JOIN page_fetch f ON f.id = v.last_fetch_id
           WHERE v.brand_id = %s AND f.outcome = 'ok' AND f.cache_path IS NOT NULL""",
        (b_id,),
    ).fetchall()
    for r in rows:
        html = cache_read(cfg.cache_dir, r["cache_path"])
        p = src.parse_product(r["url"], html)
        if p is None:
            stats.inc(f"{b.slug}_parse_errors")
            continue
        store_product(conn, b_id, r["id"], r["fetch_id"], p)
        stats.inc(f"{b.slug}_images", store_images(conn, r["id"], r["fetch_id"], src.parse_images(r["url"], html)))
        stats.inc(f"{b.slug}_reparsed")
        for link in p.related:                  # watches the brand's listings leave out: queue them
            stats.inc(f"{b.slug}_new_variants", upsert_link(conn, b_id, link, b, related=True))
    conn.commit()
