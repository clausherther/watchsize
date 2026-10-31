"""`watchsize images`: download each variant's main front shot (about 1200 px) to data/images/<brand>/.

The links come from the product pages already fetched (variant_image, filled by fetch and reparse).
Only the main front shot per variant is downloaded. The images are the brands' copyrighted
material: for personal use only.

Same rules as page fetching: plain HTTPS with our own user agent, one request at a time per image
server with a jittered delay, a daily cap (counted in variant_image.attempted_at, separate from the
page budget), robots.txt if respect_robots is on, and a 403/429/503 or a page instead of an image
stops that brand for the run. The brands' image servers are different hosts, so they're visited in
turn: each still sees one request every few seconds.
"""
from __future__ import annotations

import hashlib
import random
import re
import struct
import time
from collections import deque
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from .config import Config

_EXT = {"png": ".png", "jpeg": ".jpg", "webp": ".webp", "gif": ".gif"}
_MAX_ERRORS_IN_A_ROW = 5          # per brand: something is wrong with the site; stop it for this run


def image_size(b: bytes) -> tuple[str | None, int | None, int | None]:
    """(format, width, height) from the file header, for PNG, JPEG, WebP and GIF. (None, None, None)
    if it isn't one of those (e.g. an HTML error page)."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return ("png", *struct.unpack(">II", b[16:24]))
    if b[:6] in (b"GIF87a", b"GIF89a") and len(b) >= 10:
        return ("gif", *struct.unpack("<HH", b[6:10]))
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        chunk = b[12:16]
        if chunk == b"VP8X":
            return "webp", 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", b[26:30])
            return "webp", w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L":
            v = int.from_bytes(b[21:25], "little")
            return "webp", (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 <= len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            marker = b[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])          # start of frame: the image size
                return "jpeg", w, h
            if marker in (0xD8, 0x01, 0xFF) or 0xD0 <= marker <= 0xD7:
                i += 2 if marker != 0xFF else 1
                continue
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return None, None, None


def to_download(conn, brand_slugs: list[str], mens_only: bool = False):
    """Main front shots without a file yet. One that failed is tried again the next day."""
    return conn.execute(
        """SELECT f.image_id, f.url, v.variant_ref, b.slug
           FROM variant_front_image f
           JOIN variant v ON v.id = f.variant_id
           JOIN reference r ON r.id = v.reference_id
           JOIN brand b ON b.id = v.brand_id
           JOIN variant_image i ON i.id = f.image_id
           WHERE f.path IS NULL AND b.slug = ANY(%s) AND (NOT %s OR r.is_mens)
             AND (i.attempted_at IS NULL OR i.attempted_at < date_trunc('day', now()))
           ORDER BY b.slug, r.is_mens DESC NULLS LAST, v.variant_ref""",
        (brand_slugs, mens_only),
    ).fetchall()


class ImageDownloader:
    def __init__(self, cfg: Config, conn, log=print):
        self.cfg, self.conn, self.log = cfg, conn, log
        im = cfg.images
        self.min_delay = float(im.get("min_delay_s", 3))
        self.max_delay = float(im.get("max_delay_s", 5))
        self.daily_cap = int(im.get("daily_cap", 1000))
        self.user_agent = cfg.fetch.get("user_agent", "watchsize/0.2 (personal research project)")
        self.respect_robots = bool(cfg.fetch.get("respect_robots", True))
        self._next: dict[str, float] = {}                    # host -> earliest time for its next request
        self._robots: dict[str, RobotFileParser | None] = {}

    def __enter__(self) -> "ImageDownloader":
        import httpx

        # The same headers as page fetching. (An image-only Accept header made Omega's and
        # Longines' image servers hang; */* gets PNG/JPEG everywhere.)
        self.client = httpx.Client(
            headers={
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            http2=True,
            follow_redirects=True,
            timeout=httpx.Timeout(60.0, connect=15.0),
        )
        return self

    def __exit__(self, *exc) -> None:
        self.client.close()

    # -------------------------------------------------------------- budget, pacing, robots
    def attempts_today(self, slug: str) -> int:
        """Download attempts today for one brand (the daily cap is per brand)."""
        return self.conn.execute(
            """SELECT count(*) AS n FROM variant_image i JOIN variant v ON v.id = i.variant_id
               JOIN brand b ON b.id = v.brand_id
               WHERE b.slug = %s AND i.attempted_at >= date_trunc('day', now())""",
            (slug,),
        ).fetchone()["n"]

    def _wait_for(self, host: str) -> None:
        delay = self._next.get(host, 0) - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _done_with(self, host: str) -> None:
        self._next[host] = time.monotonic() + random.uniform(self.min_delay, max(self.max_delay, self.min_delay))

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self._robots:
            self._wait_for(p.netloc)
            try:
                r = self.client.get(origin + "/robots.txt")
                rp = None
                if r.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
            except Exception:
                rp = None
            finally:
                self._done_with(p.netloc)
            self._robots[origin] = rp
        rp = self._robots[origin]
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # -------------------------------------------------------------- one image
    def download(self, row) -> str:
        """Fetch one image and record the outcome. Returns 'ok', 'skipped', 'missing', 'error' or 'blocked'."""
        url, image_id = row["url"], row["image_id"]
        if not self.allowed(url):
            self._record(image_id, error="robots.txt disallows it")
            return "skipped"
        host = urlsplit(url).netloc
        self._wait_for(host)
        try:
            r = self.client.get(url)
        except Exception as e:
            self._record(image_id, error=f"{type(e).__name__}: {e}"[:300])
            return "error"
        finally:
            self._done_with(host)
        fmt, width, height = image_size(r.content)
        if r.status_code in (403, 429, 503) or (r.status_code == 200 and fmt is None):
            self._record(image_id, error=f"blocked: HTTP {r.status_code}, {r.headers.get('content-type')}")
            return "blocked"
        if r.status_code in (404, 410):
            self._record(image_id, error=f"HTTP {r.status_code}")
            return "missing"
        if r.status_code != 200:
            self._record(image_id, error=f"HTTP {r.status_code}")
            return "error"

        safe = re.sub(r"[^A-Za-z0-9._-]", "_", row["variant_ref"])
        rel = f"{row['slug']}/{safe}{_EXT[fmt]}"
        path = self.cfg.images_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(r.content)
        tmp.replace(path)
        self._record(image_id, path=rel, content_type=r.headers.get("content-type"), width=width, height=height,
                     size=len(r.content), sha256=hashlib.sha256(r.content).hexdigest())
        return "ok"

    def _record(self, image_id: int, error: str | None = None, path: str | None = None, content_type=None,
                width=None, height=None, size=None, sha256=None) -> None:
        self.conn.execute(
            """UPDATE variant_image SET attempted_at = now(), error = %s, path = COALESCE(%s, path),
                      content_type = COALESCE(%s, content_type), width = COALESCE(%s, width),
                      height = COALESCE(%s, height), bytes = COALESCE(%s, bytes), sha256 = COALESCE(%s, sha256),
                      downloaded_at = CASE WHEN %s::text IS NOT NULL THEN now() ELSE downloaded_at END
               WHERE id = %s""",
            (error, path, content_type, width, height, size, sha256, path, image_id),
        )
        self.conn.commit()

    # -------------------------------------------------------------- a run
    def run(self, rows, limit: int | None = None) -> dict[str, dict[str, int]]:
        """Download in turn across brands (each brand's server paced on its own) until every brand
        is done, has reached its daily cap, or has stopped. Returns counts per brand."""
        queues: dict[str, deque] = {}
        for r in rows:
            q = queues.setdefault(r["slug"], deque())
            if limit is None or len(q) < limit:
                q.append(r)
        counts = {slug: {"total": len(q)} for slug, q in queues.items()}
        errors_in_a_row = dict.fromkeys(queues, 0)
        left = {slug: self.daily_cap - self.attempts_today(slug) for slug in queues}
        self.log(f"{sum(len(q) for q in queues.values())} front shots to download "
                 f"({', '.join(f'{s} {len(q)}' for s, q in queues.items()) or 'none'}); "
                 f"daily cap {self.daily_cap} per brand, left today: "
                 + (", ".join(f"{s} {max(0, n)}" for s, n in left.items()) or "-"))
        n = 0
        while queues:
            for slug in list(queues):
                if left[slug] <= 0:
                    self.log(f"[{slug}] daily cap of {self.daily_cap} downloads reached; run again tomorrow to continue.")
                    counts[slug]["capped"] = 1
                    del queues[slug]
                    continue
                q = queues[slug]
                row = q.popleft()
                outcome = self.download(row)
                left[slug] -= 1
                n += 1
                c = counts[slug]
                c[outcome] = c.get(outcome, 0) + 1
                if outcome in ("ok", "missing", "skipped"):
                    errors_in_a_row[slug] = 0
                else:
                    errors_in_a_row[slug] += 1
                    self.log(f"[{slug}] {row['variant_ref']}: {outcome} ({row['url']})")
                if outcome == "blocked" or errors_in_a_row[slug] >= _MAX_ERRORS_IN_A_ROW:
                    self.log(f"[{slug}] stopping {slug} for this run ({outcome}); try again another day.")
                    c["stopped"] = 1
                    del queues[slug]
                elif not q:
                    del queues[slug]
                if n % 50 == 0:
                    self.log("progress: " + " · ".join(f"{s} {c.get('ok', 0)}/{c['total']}" for s, c in counts.items()))
        return counts
