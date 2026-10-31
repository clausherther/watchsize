"""`watchsize compare`: a local page that draws two watches at true scale (split, side by side,
outline overlay), from the calibrated front shots.

Serves on 127.0.0.1 only: the images are the brands' copyrighted material, for personal use.
  /                 the page (web/compare.html)
  /api/watches      every variant with a calibrated front shot, as JSON
  /images/<path>    files from images_dir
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
from .config import Config

PAGE = Path(__file__).parent / "web" / "compare.html"


def watches(conn) -> list[dict]:
    """One entry per variant with a measured front shot. ppm uses the case size as it is now, so a
    manual diameter (`watchsize set`) is taken into account without recalibrating."""
    rows = conn.execute(
        """SELECT s.variant_ref, s.brand, s.ref, coalesce(s.title, s.ref) AS title, s.family, s.is_mens,
                  s.case_diameter_mm::float AS d, s.case_width_mm::float AS w, s.case_length_mm::float AS l,
                  s.lug_to_lug_mm::float AS ltl, s.thickness_mm::float AS t, s.lug_width_mm::float AS lw,
                  s.dial, s.strap_type, s.price::float AS price, s.types,
                  f.path, f.width, f.height, f.axis_x, f.center_y, f.case_width_px, f.calibration, f.calibration_note
           FROM variant_spec s JOIN variant_front_image f ON f.variant_id = s.variant_id
           WHERE f.path IS NOT NULL AND f.case_width_px IS NOT NULL
             AND coalesce(s.case_diameter_mm, s.case_width_mm) IS NOT NULL
           ORDER BY s.brand, s.variant_ref"""
    ).fetchall()
    return [{
        "v": r["variant_ref"], "brand": r["brand"], "ref": r["ref"], "title": r["title"], "family": r["family"],
        "mens": r["is_mens"], "d": r["d"], "w": r["w"], "l": r["l"], "ltl": r["ltl"], "t": r["t"], "lw": r["lw"],
        "dial": r["dial"], "strap": r["strap_type"], "price": r["price"], "types": r["types"] or [],
        "img": "/images/" + r["path"], "iw": r["width"], "ih": r["height"],
        "ax": round(r["axis_x"], 1), "cy": round(r["center_y"], 1),
        "ppm": round(r["case_width_px"] / (r["d"] or r["w"]), 4),
        "ok": r["calibration"] == "ok", "note": r["calibration_note"],
    } for r in rows]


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
        if path in ("/", "/index.html"):
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/watches":
            conn = db.connect(self.cfg)
            try:
                body = json.dumps(watches(conn), separators=(",", ":")).encode()
            finally:
                conn.close()
            return self._send(200, body, "application/json")
        if path.startswith("/images/"):
            root = self.cfg.images_dir.resolve()
            f = (root / path[len("/images/"):]).resolve()
            if root in f.parents and f.is_file():
                return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream", cache=True)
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
