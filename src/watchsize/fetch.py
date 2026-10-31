"""Polite page fetching over plain HTTPS (httpx).

Safety rails (none are optional):
  * robots.txt is read per site and honoured (disallowed URLs are skipped, Crawl-delay respected)
  * jittered delay between every request, plus a longer break every N requests
  * a hard daily request cap per brand, across all runs (counted in page_fetch)
  * a 403/429/503 or a bot-protection page raises Blocked; the caller stops that brand.
    We never try to get around a block.
"""
from __future__ import annotations

import gzip
import hashlib
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import psycopg

from .config import Config

_BLOCK_MARKERS = (
    "_cf_chl_opt",                                   # Cloudflare challenge
    "Enable JavaScript and cookies to continue",
    "cf-turnstile",
    "errors.edgesuite.net",                          # Akamai "Access Denied"
    "<title>Access Denied</title>",
    "sec-if-cpt-container",                          # Akamai bot-manager challenge (served as HTTP 200)
    "scf-akamai-protected-by",
)


class Blocked(Exception):
    """The site refused us. Stop working on this site; try again another day."""


class DailyCapReached(Exception):
    pass


class Stopped(Exception):
    """The run was interrupted (Ctrl-C) while this fetcher was working."""


@dataclass
class Page:
    fetch_id: int | None
    url: str
    final_url: str
    status: int
    outcome: str        # 'ok' | 'not_found'
    html: str


def looks_blocked(status: int, html: str) -> bool:
    if status in (403, 429, 503):
        return True
    head = html[:30000]
    return any(m in head for m in _BLOCK_MARKERS)


def cache_write(cache_dir: Path, kind: str, url: str, html: str) -> str:
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    day = time.strftime("%Y%m%d")
    path = cache_dir / kind / day / f"{key}.html.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(html)
    return str(path.relative_to(cache_dir))


def cache_read(cache_dir: Path, rel: str) -> str:
    with gzip.open(cache_dir / rel, "rt", encoding="utf-8") as f:
        return f.read()


class Fetcher:
    """Pacing, budget, robots, caching and block handling. Subclasses supply _open/_close/_request."""

    def __init__(self, cfg: Config, conn: psycopg.Connection, run_id: int, log=print):
        self.cfg = cfg
        self.conn = conn
        self.run_id = run_id
        self.log = log
        f = cfg.fetch
        self.user_agent = f.get("user_agent", "watchsize/0.2 (personal research project)")
        self.min_delay = float(f.get("min_delay_s", 4))
        self.max_delay = float(f.get("max_delay_s", 8))
        self.long_every = int(f.get("long_pause_every", 50))
        self.long_pause = tuple(f.get("long_pause_s", [30, 90]))
        self.daily_cap = int(f.get("daily_page_cap", 600))      # per brand
        self.brand_id: int | None = None       # whose budget requests count against (for_brand)
        self.respect_robots = bool(f.get("respect_robots", True))
        self.count = 0
        self._last = 0.0
        self._robots: dict[str, RobotFileParser | None] = {}
        self.stop = threading.Event()          # set from outside to end this fetcher's work early

    # -------------------------------------------------------------- backend hooks
    def _open(self) -> None:
        pass

    def _close(self) -> None:
        pass

    def _request(self, url: str) -> tuple[int, str, str]:
        """Return (status, final_url, body). Raise on network failure."""
        raise NotImplementedError

    def __enter__(self) -> "Fetcher":
        self._open()
        return self

    def __exit__(self, *exc) -> None:
        self._close()

    # -------------------------------------------------------------- budget/pacing
    def for_brand(self, slug: str) -> "Fetcher":
        """Count the following requests against this brand's daily cap (and record them as its)."""
        self.brand_id = self.conn.execute("SELECT id FROM brand WHERE slug = %s", (slug,)).fetchone()["id"]
        return self

    def fetched_today(self) -> int:
        """Requests today for this fetcher's brand (all brands if none was set)."""
        return self.conn.execute(
            """SELECT count(*) AS n FROM page_fetch WHERE fetched_at >= date_trunc('day', now())
                 AND (%(b)s::int IS NULL OR brand_id = %(b)s)""",
            {"b": self.brand_id},
        ).fetchone()["n"]

    def remaining_today(self) -> int:
        return max(0, self.daily_cap - self.fetched_today())

    def _check_budget(self) -> None:
        if self.fetched_today() >= self.daily_cap:
            raise DailyCapReached(f"daily cap of {self.daily_cap} requests for this brand reached")

    def _pace(self, min_delay: float) -> None:
        if not self._last:
            return
        lo = max(self.min_delay, min_delay)
        wait = random.uniform(lo, max(self.max_delay, lo))
        if self.count and self.count % self.long_every == 0:
            wait = random.uniform(*self.long_pause)
            self.log(f"  ...taking a {wait:.0f}s break")
        elapsed = time.monotonic() - self._last
        if elapsed < wait and self.stop.wait(wait - elapsed):
            raise Stopped()

    # -------------------------------------------------------------- robots.txt
    @staticmethod
    def _origin(url: str) -> str:
        p = urlsplit(url)
        return f"{p.scheme}://{p.netloc}"

    def _robots_for(self, url: str) -> RobotFileParser | None:
        origin = self._origin(url)
        if origin not in self._robots:
            page = self._get(origin + "/robots.txt", "robots", check_robots=False, allow_missing=True)
            rp = None
            if page and page.outcome == "ok":
                rp = RobotFileParser()
                rp.parse(page.html.splitlines())
            self._robots[origin] = rp          # None = no robots.txt, everything allowed
        return self._robots[origin]

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        rp = self._robots_for(url)
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    def _crawl_delay(self, url: str) -> float:
        rp = self._robots.get(self._origin(url))
        d = rp.crawl_delay(self.user_agent) if rp else None
        return float(d) if d else 0.0

    # -------------------------------------------------------------- fetching
    def _record(self, kind, url, final_url, status, outcome, html) -> int:
        cache_path = cache_write(self.cfg.cache_dir, kind, url, html) if html else None
        fid = self.conn.execute(
            """INSERT INTO page_fetch (run_id, brand_id, kind, url, final_url, http_status, outcome, bytes, cache_path)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (self.run_id, self.brand_id, kind, url, final_url, status, outcome,
             len(html) if html is not None else None, cache_path),
        ).fetchone()["id"]
        self.conn.commit()
        return fid

    def get(self, url: str, kind: str) -> Page | None:
        """Fetch a page. Returns None if robots.txt disallows it."""
        return self._get(url, kind, check_robots=True)

    def _get(self, url: str, kind: str, check_robots: bool, allow_missing: bool = False) -> Page | None:
        if self.stop.is_set():
            raise Stopped()
        if check_robots and not self.allowed(url):
            self.log(f"  robots.txt disallows {url}; skipped")
            return None
        self._check_budget()
        self._pace(self._crawl_delay(url))
        try:
            status, final_url, html = self._request(url)
        except Exception as e:
            self._last = time.monotonic()
            self._record(kind, url, None, None, "error", None)
            raise RuntimeError(f"fetch failed for {url}: {e}") from e
        self._last = time.monotonic()
        self.count += 1

        if allow_missing and status in (404, 410):
            fid = self._record(kind, url, final_url, status, "not_found", None)
            return Page(fid, url, final_url, status, "not_found", "")
        if looks_blocked(status, html):
            self._record(kind, url, final_url, status, "blocked", html)
            raise Blocked(f"HTTP {status} / block page at {url}")
        outcome = "ok"
        if status in (404, 410):
            outcome = "not_found"
        elif status >= 400:
            self._record(kind, url, final_url, status, "error", html)
            raise RuntimeError(f"HTTP {status} at {url}")
        fid = self._record(kind, url, final_url, status, outcome, html)
        return Page(fid, url, final_url, status, outcome, html)


class HttpFetcher(Fetcher):
    """Plain HTTPS via httpx: one keep-alive session per run."""

    def _open(self) -> None:
        import httpx

        self._client = httpx.Client(
            headers={
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            http2=True,
            follow_redirects=True,
            timeout=httpx.Timeout(60.0, connect=15.0),
        )

    def _close(self) -> None:
        if getattr(self, "_client", None):
            self._client.close()

    def _request(self, url: str) -> tuple[int, str, str]:
        r = self._client.get(url)
        return r.status_code, str(r.url), r.text


def make_fetcher(cfg: Config, conn, run_id: int, log=print) -> Fetcher:
    return HttpFetcher(cfg, conn, run_id, log)
