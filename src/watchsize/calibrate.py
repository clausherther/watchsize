"""`watchsize calibrate`: how many pixels are a millimetre in each downloaded front shot.

Brands frame their photos differently (Rolex, JLC, Longines and Tudor shoot at one scale; Omega
and Cartier fit each watch to the frame), so the case is measured in every photo:

  * the watch is the opaque part of the image (alpha >= 128, which leaves out soft drop shadows;
    for opaque JPEGs, and photos with their own backdrop inside a transparent frame, whatever
    differs from the backdrop colour at the edges);
  * the strap or bracelet at both ends gives the symmetry axis;
  * the case half-width is axis to case edge, taken from each side's edge profile after a median
    filter over a run of rows (pushers and crown guards are narrow bumps; the round case isn't),
    on the narrower side (the crown sticks out on one side, usually the right, sometimes the left);
  * px_per_mm = measured case width / published diameter (or width, for rectangular cases).

Measurements are 'doubtful' when the strap is about as wide as the case (double-wrap straps: the
edge found may be the strap's), when the photo is far from mirror-symmetric about the axis
(bangles, or a watch shot at an angle: IWC's older models sometimes lead with one), or, for a brand that shoots at one scale, when the
photo's scale is more than 8% off that of the brand's watches of about the same size (Tudor, for
one, frames its small watches about 10% larger).
"""
from __future__ import annotations

import statistics
from pathlib import Path

import numpy as np
from PIL import Image

from .config import Config

FIXED_SCALE_SPREAD = 0.03         # a brand whose middle half of scales is within ±3% shoots at one scale
FIXED_SCALE_TOLERANCE = 0.08      # ...and a photo more than 8% off that scale is doubtful
VERTICAL_REACH = 1.1              # top/bottom symmetry over this many case radii from the centre
SIMILAR_SIZE_MM = 4               # "that scale": the median of the brand's watches within ±4 mm (at least 5)
STRAP_RATIO_DOUBTFUL = 0.95       # strap at least this wide relative to the case: doubtful
SYMMETRY_DOUBTFUL = 0.8           # less mirror-symmetric than this: not a head-on watch. Front views
                                  # of every brand score >= 0.83; IWC's angled shots and bangles 0.2-0.65
SYMMETRY_DOUBTFUL_OPAQUE = 0.5    # opaque JPEGs on gradient backdrops (Cartier) have rougher outlines


def watch_mask(im: Image.Image) -> np.ndarray:
    """True where the watch is."""
    return _mask(im)[0]


def _mask(im: Image.Image) -> tuple[np.ndarray, bool]:
    """(mask, opaque): opaque is True for a fully opaque image whose (gradient) backdrop had to be
    removed, which gives a rougher outline."""
    a = np.asarray(im.convert("RGBA")).astype(np.int16)
    solid = a[..., 3] >= 128
    if (a[..., 3] < 255).mean() <= 0.05:                        # opaque image (Cartier JPEGs)
        return _off_backdrop(a), True
    if solid.mean() < 0.5:                                      # transparent background
        return solid, False
    # a photo with its own backdrop inside a transparent frame (IWC's older models): the backdrop
    # is the opaque rectangle's, removed as for an opaque image
    rows, cols = np.where(solid.any(axis=1))[0], np.where(solid.any(axis=0))[0]
    out = np.zeros(solid.shape, dtype=bool)
    out[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1] = _off_backdrop(a[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1])
    return out, False


def _backdrop_diff(a: np.ndarray) -> np.ndarray:
    """How far each pixel is from the backdrop. Backdrops are often gradients, so the backdrop is
    modelled per row from the left edge's colour to the right edge's."""
    e = max(1, a.shape[1] // 180)
    left = a[:, :e, :3].mean(axis=1)[:, None, :]
    right = a[:, -e:, :3].mean(axis=1)[:, None, :]
    t = np.linspace(0, 1, a.shape[1])[None, :, None]
    bg = left + (right - left) * t
    return np.abs(a[..., :3] - bg).max(axis=2)


def _off_backdrop(a: np.ndarray) -> np.ndarray:
    """Pixels that differ from the backdrop."""
    return _backdrop_diff(a) > 28


def cut_out(im: Image.Image) -> Image.Image:
    """The photo with its backdrop made transparent (soft-edged), for photos that have one: opaque
    JPEGs and studio photos inside a transparent frame. Cut-outs come back as they are."""
    a = np.asarray(im.convert("RGBA")).astype(np.int16)
    alpha, solid = a[..., 3], a[..., 3] >= 128
    if (alpha < 255).mean() <= 0.05:
        diff = _backdrop_diff(a)
    elif solid.mean() >= 0.5:
        rows, cols = np.where(solid.any(axis=1))[0], np.where(solid.any(axis=0))[0]
        diff = np.zeros(alpha.shape)
        diff[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1] = _backdrop_diff(a[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1])
    else:
        return im
    out = a.copy()
    out[..., 3] = np.minimum(alpha, np.clip((diff - 6) * 9, 0, 255))        # as the compare page does
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def measure_case(mask: np.ndarray) -> dict | None:
    """Axis, case centre and case width in pixels, from an upright front shot's mask."""
    rows = np.where(mask.any(axis=1))[0]
    if len(rows) < 20:
        return None
    top, bot = rows[0], rows[-1]
    h, img_w = bot - top, mask.shape[1]
    xl = mask[rows].argmax(axis=1)
    xr = img_w - 1 - mask[rows, ::-1].argmax(axis=1)
    ends = (rows < top + 0.15 * h) | (rows > bot - 0.15 * h)
    middle = ~ends
    if not ends.any() or not middle.any():
        return None
    axis = float(np.median((xl[ends] + xr[ends]) / 2))
    mid_rows = rows[middle]
    left_half, right_half = axis - xl[middle], xr[middle] - axis
    # first guess (widest point), then filter out bumps shorter than about a quarter of the case
    guess = min(left_half.max(), right_half.max())
    win = max(3, int(guess / 2) | 1)
    # the raw edge where it's close to the filtered one: bumps stay out, the case keeps its true edge
    left_f = np.minimum(left_half, _median_filter(left_half, win) * 1.015)
    right_f = np.minimum(right_half, _median_filter(right_half, win) * 1.015)
    side = left_f if left_f.max() <= right_f.max() else right_f     # the side without the crown
    half = float(side.max())
    if half <= 0:
        return None
    band = mid_rows[side >= half - 0.004 * img_w]
    cy = float(np.median(band))
    # Refine: the case and lugs are mirror-symmetric left/right about the axis and top/bottom about
    # the centre (lugs at 12 and 6, crown on the centre line). The widest-rows guess drifts on
    # straight-sided or flared cases, and the strap may sit slightly off the case's axis.
    axis, cy = _symmetry_centre(mask, axis, cy, half)
    left_half = axis - xl[middle]
    right_half = xr[middle] - axis
    left_f = np.minimum(left_half, _median_filter(left_half, win) * 1.015)
    right_f = np.minimum(right_half, _median_filter(right_half, win) * 1.015)
    half = float(min(left_f.max(), right_f.max()))
    if half <= 0:
        return None
    strap = float(np.median(xr[ends] - xl[ends] + 1))
    return {"axis_x": axis, "center_y": cy, "case_width_px": 2 * half,
            "strap_ratio": strap / (2 * half), "symmetry": _symmetry(mask, axis)}


def _symmetry_centre(mask: np.ndarray, axis: float, cy: float, half: float) -> tuple[float, float]:
    """The (x, y) about which the case region's silhouette best matches its own mirror images:
    first top/bottom (the crown and pushers sit on the centre line or in mirrored pairs), then
    left/right. Searched within a case radius of the first guess, coarse then fine."""
    step = max(1, int(half / 150))                      # work on about 300 px across the case
    m = mask[::step, ::step]
    ax, cyy, h = axis / step, cy / step, half / step

    def search(guess, score):
        coarse = max(np.arange(guess - h, guess + h + 1, 2), key=score)
        return max(np.arange(coarse - 2, coarse + 2.5, 0.5), key=score)

    def iou(a, b):
        return (a & b).sum() / max(1, (a | b).sum())

    # top/bottom: rows within VERTICAL_REACH radii (case and lugs), columns over the case
    c0, c1 = max(0, int(ax - 1.3 * h)), min(m.shape[1], int(ax + 1.3 * h) + 1)
    def vertical(c):
        d = np.arange(1, int(VERTICAL_REACH * h))
        up, down = np.rint(c - d).astype(int), np.rint(c + d).astype(int)
        ok = (up >= 0) & (down < m.shape[0])
        return iou(m[up[ok], c0:c1], m[down[ok], c0:c1]) if ok.sum() > 0.5 * len(d) else -1.0
    cyy = search(cyy, vertical)

    # left/right: the bands above and below the crown zone (bezel top and bottom, lugs). Crowns,
    # pushers and helium valves sit between 10 and 2 / 4 and 8 o'clock, within 0.65 radii of the
    # centre line, and would pull the axis toward them.
    rows = np.r_[np.arange(int(cyy - 1.1 * h), int(cyy - 0.65 * h)), np.arange(int(cyy + 0.65 * h), int(cyy + 1.1 * h))]
    band = m[rows[(rows >= 0) & (rows < m.shape[0])]]
    def horizontal(c):
        d = np.arange(1, int(1.3 * h))
        lft, rgt = np.rint(c - d).astype(int), np.rint(c + d).astype(int)
        ok = (lft >= 0) & (rgt < m.shape[1])
        return iou(band[:, lft[ok]], band[:, rgt[ok]]) if ok.sum() > 0.5 * len(d) else -1.0
    ax = search(ax, horizontal)
    return float(ax * step + (step - 1) / 2), float(cyy * step + (step - 1) / 2)


def _symmetry(mask: np.ndarray, axis: float) -> float:
    """Share of the watch that its mirror image (about the axis) covers too. A watch photographed
    head-on is close to 1 (the crown is a small part); a bangle shot at an angle is far from it."""
    ys, xs = np.nonzero(mask)
    mx = np.rint(2 * axis - xs).astype(int)
    inside = (mx >= 0) & (mx < mask.shape[1])
    return float(mask[ys[inside], mx[inside]].sum() / len(xs)) if len(xs) else 0.0


def _median_filter(a: np.ndarray, win: int) -> np.ndarray:
    pad = win // 2
    padded = np.pad(a.astype(float), pad, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, win), axis=1)


def measure_file(path: Path) -> dict | None:
    with Image.open(path) as im:
        mask, opaque = _mask(im)
    m = measure_case(mask)
    if m:
        m["opaque"] = opaque
    return m


def to_calibrate(conn, brand_slugs: list[str], redo: bool = False):
    return conn.execute(
        """SELECT f.image_id, f.path, s.brand, b.slug, s.variant_ref,
                  coalesce(s.case_diameter_mm, s.case_width_mm)::float AS case_mm
           FROM variant_front_image f
           JOIN variant_spec s ON s.variant_id = f.variant_id
           JOIN brand b ON b.name = s.brand
           WHERE f.path IS NOT NULL AND b.slug = ANY(%s) AND (%s OR f.calibration IS NULL)
           ORDER BY b.slug, s.variant_ref""",
        (brand_slugs, redo),
    ).fetchall()


def _save(conn, image_id: int, status: str, note: str | None, m: dict | None = None, mm: float | None = None) -> None:
    m = m or {}
    conn.execute(
        """UPDATE variant_image SET axis_x = %s, center_y = %s, case_width_px = %s, px_per_mm = %s,
                  calibration = %s, calibration_note = %s, calibrated_at = now()
           WHERE id = %s""",
        (m.get("axis_x"), m.get("center_y"), m.get("case_width_px"),
         m["case_width_px"] / mm if m and mm else None, status, note, image_id),
    )


def calibrate(cfg: Config, conn, brand_slugs: list[str], redo: bool = False, log=print) -> dict[str, dict[str, int]]:
    """Measure the front shots not calibrated yet (all of them with redo), then check each brand's
    scales against each other. Returns counts per brand."""
    counts: dict[str, dict[str, int]] = {}
    rows = to_calibrate(conn, brand_slugs, redo)
    for i, r in enumerate(rows, 1):
        c = counts.setdefault(r["slug"], {})
        path = cfg.images_dir / r["path"]
        if not r["case_mm"]:
            status, note, m = "failed", "no published case diameter or width", None
        elif not path.exists():
            status, note, m = "failed", f"file missing: {r['path']}", None
        else:
            try:
                m = measure_file(path)
            except Exception as e:                       # unreadable file
                m, note = None, f"{type(e).__name__}: {e}"[:200]
            else:
                note = None if m else "no watch found in the image"
            if m is None:
                status = "failed"
            elif m["strap_ratio"] >= STRAP_RATIO_DOUBTFUL:
                status, note = "doubtful", f"strap as wide as the case ({m['strap_ratio']:.2f}); edge may be the strap's"
            elif m["symmetry"] < (SYMMETRY_DOUBTFUL_OPAQUE if m.get("opaque") else SYMMETRY_DOUBTFUL):
                status, note = "doubtful", f"not a head-on, symmetric shot (symmetry {m['symmetry']:.2f})"
            else:
                status = "ok"
        _save(conn, r["image_id"], status, note, m, r["case_mm"])
        c[status] = c.get(status, 0) + 1
        if i % 200 == 0:
            conn.commit()
            log(f"  {i}/{len(rows)} measured")
    conn.commit()
    for slug in brand_slugs:
        _check_brand_scale(conn, slug, log)
    made = make_thumbs(cfg, conn, brand_slugs)
    if made:
        log(f"  {made} thumbnails made")
    return counts


THUMB_WIDTH = 480          # px; the gallery draws a watch at most ~240 px wide (480 on a 2x screen)


def thumb_path(cfg: Config, image_path: str) -> Path:
    """data/images/rolex/124060-0001.png -> data/thumbs/rolex/124060-0001.webp"""
    return cfg.thumbs_dir / Path(image_path).with_suffix(".webp")


def make_thumbs(cfg: Config, conn, brand_slugs: list[str]) -> int:
    """A small WebP of each calibrated front shot that has none yet (or an older one), same
    proportions as the original, so the page can place it with the original's measurements.
    Backdrops are cut out (cut_out), so every thumbnail is a transparent cut-out."""
    rows = conn.execute(
        """SELECT f.path FROM variant_front_image f JOIN variant v ON v.id = f.variant_id
           JOIN brand b ON b.id = v.brand_id
           WHERE f.path IS NOT NULL AND f.case_width_px IS NOT NULL AND b.slug = ANY(%s)""",
        (brand_slugs,),
    ).fetchall()
    made = 0
    for r in rows:
        src, dst = cfg.images_dir / r["path"], thumb_path(cfg, r["path"])
        if not src.exists() or (dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime):
            continue
        try:
            with Image.open(src) as im:
                im = cut_out(im)                         # backdrops go, so cards show the watch alone
                im.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 4))
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_suffix(".part.webp")
                im.save(tmp, "WEBP", quality=82, method=4)
                tmp.replace(dst)
                made += 1
        except Exception:                                # unreadable file: the gallery falls back to the original
            continue
    return made


def _check_brand_scale(conn, slug: str, log=print) -> None:
    """A brand that shoots everything at one scale: flag photos whose scale is far off it.
    (Clears that flag again where a photo is back in line, e.g. after a corrected diameter.)
    Scales are compared per 1000 px of image width, as a brand may serve the same shot at two
    resolutions (Patek: 1920 and 3840 px wide)."""
    rows = conn.execute(
        """SELECT f.image_id, f.px_per_mm * 1000.0 / f.width AS scale, f.calibration, f.calibration_note,
                  coalesce(s.case_diameter_mm, s.case_width_mm)::float AS case_mm
           FROM variant_front_image f JOIN variant_spec s ON s.variant_id = f.variant_id
           JOIN brand b ON b.name = s.brand
           WHERE b.slug = %s AND f.px_per_mm IS NOT NULL AND f.width > 0""",
        (slug,),
    ).fetchall()
    scales = sorted(r["scale"] for r in rows)
    if len(scales) < 20:
        return
    med = statistics.median(scales)
    q1, q3 = scales[len(scales) // 4], scales[3 * len(scales) // 4]
    fixed = q1 >= med * (1 - FIXED_SCALE_SPREAD) and q3 <= med * (1 + FIXED_SCALE_SPREAD)
    flagged = 0
    for r in rows:
        if r["calibration_note"] and not r["calibration_note"].startswith("scale "):
            continue                                     # doubtful for another reason
        near = [x["scale"] for x in rows if abs(x["case_mm"] - r["case_mm"]) <= SIMILAR_SIZE_MM]
        usual = statistics.median(near) if len(near) >= 5 else med
        dev = r["scale"] / usual - 1
        if fixed and abs(dev) > FIXED_SCALE_TOLERANCE:
            status, note = "doubtful", f"scale {dev:+.0%} off what's usual for {slug} at this size"
            flagged += 1
        else:
            status, note = "ok", None
        if (status, note) != (r["calibration"], r["calibration_note"]):
            conn.execute("UPDATE variant_image SET calibration = %s, calibration_note = %s WHERE id = %s",
                         (status, note, r["image_id"]))
    conn.commit()
    log(f"[{slug}] {'one scale' if fixed else 'scale varies per photo'}: median {med:.2f} px/mm per 1000 px of image width"
        + (f", {flagged} far off it" if fixed else ""))
