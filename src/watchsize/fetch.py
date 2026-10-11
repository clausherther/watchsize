"""Polite page fetching through a real, visible Chrome window.

How it works: Playwright opens Chrome with a persistent profile, loads the Chrono24
home page once like a normal visitor, and then requests further pages with the page's
own fetch() -- same cookies, same browser, no image/script rendering per page.

Safety rails (none of these are optional):
  * jittered delay between every request, plus a longer break every N requests
  * a hard daily request cap across all runs (counted in page_fetch)
  * any challenge / 403 / 429 / 503 raises Blocked and the run stops immediately.
    We never try to solve or get around a challenge.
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

_FETCH_JS = """
async (url) => {
  const r = await fetch(url, {credentials: 'include', redirect: 'follow'});
  return {status: r.status, url: r.url, text: await r.text()};
}
"""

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
        self._pw = self._ctx = self._page = None

    # -------------------------------------------------------------- lifecycle
    def __enter__(self) -> "Fetcher":
        from playwright.sync_api import sync_playwright

        self.cfg.browser_profile.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        kwargs = dict(
            user_data_dir=str(self.cfg.browser_profile),
            headless=bool(self.cfg.fetch.get("headless", False)),
            viewport={"width": 1280, "height": 900},
            locale="en-US",
            timezone_id="America/Los_Angeles",
        )
        if channel := self.cfg.fetch.get("browser_channel", "chrome"):
            kwargs["channel"] = channel
        self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._warm_up()
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    def _warm_up(self) -> None:
        self._check_budget()
        self._page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
        self._page.wait_for_timeout(random.uniform(3000, 6000))
        html = self._page.content()
        self._record("model", BASE + "/", self._page.url, 200, "ok", None)
        if looks_like_challenge(200, html):
            raise Blocked("challenge on the home page; try again later (or another day)")
        self._last = time.monotonic()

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
            res = self._page.evaluate(_FETCH_JS, url)
        except Exception as e:  # network error inside the page
            self._last = time.monotonic()
            self._record(kind, url, None, None, "error", None)
            raise RuntimeError(f"fetch failed for {url}: {e}") from e
        self._last = time.monotonic()
        self.count += 1
        status, final_url, html = res["status"], res["url"], res["text"]

        if looks_like_challenge(status, html):
            self._record(kind, url, final_url, status, "challenge", html)
            raise Blocked(f"HTTP {status} / challenge page at {url}")

        outcome = "ok"
        if status == 404 or status == 410:
            outcome = "not_found"
        elif status >= 400:
            self._record(kind, url, final_url, status, "error", html)
            raise RuntimeError(f"HTTP {status} at {url}")
        fid = self._record(kind, url, final_url, status, outcome, html)
        return Page(fid, url, final_url, status, outcome, html)
