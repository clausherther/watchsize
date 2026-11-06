"""`watchsize compare`: local pages for browsing watches and comparing two at true scale, from the
calibrated front shots.

Serves on 127.0.0.1 only: the images are the brands' copyrighted material, for personal use.
  /                 the gallery: search and filter, pick two, compare them in place (web/home.html)
  /compare          the comparison on its own: split, side by side, outline (web/compare.html);
                    the gallery shows it embedded (#...&embed=1)
  /api/watches      every variant with a calibrated front shot, as JSON
  /images/<path>    files from images_dir
  /thumbs/<path>    the gallery's small copies, from thumbs_dir
"""
from __future__ import annotations

import json
import mimetypes
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import db
from .calibrate import thumb_path
from .config import Config

WEB = Path(__file__).parent / "web"
PAGES = {"/": "home.html", "/index.html": "home.html", "/compare": "compare.html"}


def watches(conn, cfg: Config | None = None) -> list[dict]:
    """One entry per variant with a measured front shot. ppm uses the case size as it is now, so a
    manual diameter (`watchsize set`) is taken into account without recalibrating."""
    rows = conn.execute(
        """SELECT s.variant_ref, s.brand, s.ref, coalesce(s.title, s.ref) AS title, s.family, s.is_mens,
                  s.case_diameter_mm::float AS d, s.case_width_mm::float AS w, s.case_length_mm::float AS l,
                  s.lug_to_lug_mm::float AS ltl, s.thickness_mm::float AS t, s.lug_width_mm::float AS lw,
                  s.dial, s.strap_type, s.price::float AS price, s.price_currency, s.url, s.types,
                  f.path, f.width, f.height, f.axis_x, f.center_y, f.case_width_px, f.calibration, f.calibration_note
           FROM variant_spec s JOIN variant_front_image f ON f.variant_id = s.variant_id
           WHERE f.path IS NOT NULL AND f.case_width_px IS NOT NULL
             AND coalesce(s.case_diameter_mm, s.case_width_mm) IS NOT NULL
           ORDER BY s.brand, s.variant_ref"""
    ).fetchall()
    return [{
        "v": r["variant_ref"], "brand": r["brand"], "ref": r["ref"], "title": r["title"], "family": r["family"],
        "mens": r["is_mens"], "d": r["d"], "w": r["w"], "l": r["l"], "ltl": r["ltl"], "t": r["t"], "lw": r["lw"],
        "dial": r["dial"], "strap": r["strap_type"], "price": r["price"], "cur": r["price_currency"],
        "url": r["url"], "types": r["types"] or [],
        "img": "/images/" + r["path"], "iw": r["width"], "ih": r["height"],
        "ax": round(r["axis_x"], 1), "cy": round(r["center_y"], 1),
        "ppm": round(r["case_width_px"] / (r["d"] or r["w"]), 4),
        "ok": r["calibration"] == "ok", "note": r["calibration_note"],
        "thumb": _thumb_url(cfg, r["path"]),
    } for r in rows]


def _thumb_url(cfg: Config | None, image_path: str) -> str | None:
    """The thumbnail's URL, with its modification time, so a remade thumbnail isn't served from the
    browser's cache (images are cached for a day)."""
    if cfg is None:
        return None
    f = thumb_path(cfg, image_path)
    try:
        return f"/thumbs/{Path(image_path).with_suffix('.webp')}?v={int(f.stat().st_mtime)}"
    except FileNotFoundError:
        return None


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, cfg: Config, **kw):
        self.cfg = cfg
        super().__init__(*args, **kw)

    def log_message(self, fmt, *args):            # quiet
        pass

    def _send(self, status: int, body: bytes, ctype: str, cache: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path in PAGES:
            return self._send(200, (WEB / PAGES[path]).read_bytes(), "text/html; charset=utf-8")
        if path == "/api/watches":
            conn = db.connect(self.cfg)
            try:
                body = json.dumps(watches(conn, self.cfg), separators=(",", ":")).encode()
            finally:
                conn.close()
            return self._send(200, body, "application/json")
        for prefix, root in (("/images/", self.cfg.images_dir), ("/thumbs/", self.cfg.thumbs_dir)):
            if path.startswith(prefix):
                root = root.resolve()
                f = (root / path[len(prefix):]).resolve()
                if root in f.parents and f.is_file():
                    ctype = mimetypes.guess_type(f.name)[0] or ("image/webp" if f.suffix == ".webp" else "application/octet-stream")
                    return self._send(200, f.read_bytes(), ctype, cache=True)
        self._send(404, b"not found", "text/plain")


def serve(cfg: Config, port: int = 8765, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, cfg=cfg))
    url = f"http://127.0.0.1:{port}/"
    print(f"watch size compare on {url}  (Ctrl-C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
