"""Polite page fetching with a headless Chromium (Playwright), the same approach as the
chrono24-scraper prices app: launch a hidden browser, page.goto() each URL, read
page.content(). No window is shown.

Safety rails (none are optional):
  * jittered delay between every request, plus a longer break every N requests
  * a hard daily request cap across all runs (counted in page_fetch)
  * any challenge / 403 / 429 / 503 raises Blocked and the run stops immediately.
    We never try to solve, spoof or get around a challenge.
"""
from __future__ import annotations

import gzip
import hashlib
import random
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg

from .config import Config

BASE = "https://www.chrono24.com"

# Note: normal Chrono24 pages also contain '/cdn-cgi/challenge-platform/...' (Cloudflare's
# background script) near the end, so that string must NOT be used as a marker.
_CHALLENGE_MARKERS = (
    "_cf_chl_opt",
    "Enable JavaScript and cookies to continue",
    "cf-turnstile",
    "Just a moment...",
)


class Blocked(Exception):
    """The site served a challenge or refused us. Stop the run; try again later."""


class DailyCapReached(Exception):
    pass


@dataclass
class Page:
    fetch_id: int
    url: str
    final_url: str
    status: int
    outcome: str        # 'ok' | 'not_found'
    html: str


def looks_like_challenge(status: int, html: str) -> bool:
    if status in (403, 429, 503):
        return True
    head = html[:20000]
    if any(m in head for m in _CHALLENGE_MARKERS):
        return True
    # Real pages are 100KB+; a tiny page mentioning a captcha is an interstitial.
    return len(html) < 15000 and "captcha" in head.lower()


def cache_write(cache_dir: Path, kind: str, url: str, html: str) -> tuple[str, str]:
    digest = hashlib.sha256(html.encode()).hexdigest()
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    day = time.strftime("%Y%m%d")
    path = cache_dir / kind / day / f"{key}.html.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(html)
    return str(path.relative_to(cache_dir)), digest


def cache_read(cache_dir: Path, rel: str) -> str:
    with gzip.open(cache_dir / rel, "rt", encoding="utf-8") as f:
        return f.read()


class Fetcher:
    """Pacing, budget, caching and challenge handling. Subclasses supply _open/_close/_request."""

    def __init__(self, cfg: Config, conn: psycopg.Connection, run_id: int, log=print):
        self.cfg = cfg
        self.conn = conn
        self.run_id = run_id
        self.log = log
        f = cfg.fetch
        self.min_delay = float(f.get("min_delay_s", 8))
        self.max_delay = float(f.get("max_delay_s", 18))
        self.long_every = int(f.get("long_pause_every", 40))
        self.long_pause = tuple(f.get("long_pause_s", [60, 180]))
        self.daily_cap = int(f.get("daily_page_cap", 400))
        self.count = 0
        self._last = 0.0

    # -------------------------------------------------------------- backend hooks
    def _open(self) -> None:
        pass

    def _close(self) -> None:
        pass

    def _request(self, url: str) -> tuple[int, str, str]:
        """Return (status, final_url, html). Raise on network failure."""
        raise NotImplementedError

    # -------------------------------------------------------------- lifecycle
    def __enter__(self) -> "Fetcher":
        self._open()
        try:
            self.get("/", "model")   # land on the home page first, like a visitor would
        except Exception:
            self._close()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self._close()

    # -------------------------------------------------------------- budget/pacing
    def fetched_today(self) -> int:
        return self.conn.execute(
            "SELECT count(*) AS n FROM page_fetch WHERE fetched_at >= date_trunc('day', now())"
        ).fetchone()["n"]

    def remaining_today(self) -> int:
        return max(0, self.daily_cap - self.fetched_today())

    def _check_budget(self) -> None:
        if self.fetched_today() >= self.daily_cap:
            raise DailyCapReached(f"daily cap of {self.daily_cap} requests reached")

    def _pace(self) -> None:
        if not self._last:          # first request of the run
            return
        wait = random.uniform(self.min_delay, self.max_delay)
        if self.count and self.count % self.long_every == 0:
            wait = random.uniform(*self.long_pause)
            self.log(f"  ...taking a {wait:.0f}s break")
        elapsed = time.monotonic() - self._last
        if elapsed < wait:
            time.sleep(wait - elapsed)

    # -------------------------------------------------------------- fetching
    def _record(self, kind, url, final_url, status, outcome, html) -> int:
        cache_path = digest = None
        size = None
        if html is not None:
            cache_path, digest = cache_write(self.cfg.cache_dir, kind, url, html)
            size = len(html)
        fid = self.conn.execute(
            """INSERT INTO page_fetch (run_id, kind, url, final_url, http_status, outcome, bytes, sha256, cache_path)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (self.run_id, kind, url, final_url, status, outcome, size, digest, cache_path),
        ).fetchone()["id"]
        self.conn.commit()
        return fid

    def get(self, path_or_url: str, kind: str) -> Page:
        url = path_or_url if path_or_url.startswith("http") else BASE + path_or_url
        self._check_budget()
        self._pace()
        try:
            status, final_url, html = self._request(url)
        except Exception as e:
            self._last = time.monotonic()
            self._record(kind, url, None, None, "error", None)
            raise RuntimeError(f"fetch failed for {url}: {e}") from e
        self._last = time.monotonic()
        self.count += 1

        if looks_like_challenge(status, html):
            self._record(kind, url, final_url, status, "challenge", html)
            raise Blocked(f"HTTP {status} / challenge page at {url}")

        outcome = "ok"
        if status in (404, 410):
            outcome = "not_found"
        elif status >= 400:
            self._record(kind, url, final_url, status, "error", html)
            raise RuntimeError(f"HTTP {status} at {url}")
        fid = self._record(kind, url, final_url, status, outcome, html)
        return Page(fid, url, final_url, status, outcome, html)


# ====================================================================== backends

class BrowserFetcher(Fetcher):
    """Chromium via Playwright (headless by default); one browser and one tab for the whole run."""

    def _open(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        kwargs = {"headless": bool(self.cfg.fetch.get("headless", True))}
        if exe := self.cfg.fetch.get("executable_path"):   # optional: use a specific Chromium binary
            kwargs["executable_path"] = exe
        self._browser = self._pw.chromium.launch(**kwargs)
        ctx = {"viewport": {"width": 1440, "height": 900}, "locale": "en-US"}
        if ua := self.cfg.fetch.get("user_agent"):
            ctx["user_agent"] = ua
        self._context = self._browser.new_context(**ctx)
        self._page = self._context.new_page()

    def _close(self) -> None:
        try:
            if getattr(self, "_browser", None):
                self._browser.close()
        finally:
            if getattr(self, "_pw", None):
                self._pw.stop()

    def _request(self, url: str) -> tuple[int, str, str]:
        first = not self._last
        # First page of a run: let it load completely and stay a few seconds, like a visitor
        # landing on the site, so the site's own scripts finish before we move on.
        resp = self._page.goto(url, wait_until="load" if first else "domcontentloaded", timeout=45000)
        if first:
            self._page.wait_for_timeout(random.uniform(4000, 8000))
        status = resp.status if resp else 0
        return status, self._page.url, self._page.content()


def make_fetcher(cfg: Config, conn, run_id: int, log=print) -> Fetcher:
    return BrowserFetcher(cfg, conn, run_id, log)
