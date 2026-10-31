"""Measuring the case in a front shot: drawn test watches with known sizes."""
import pytest
from PIL import Image, ImageDraw

from watchsize.calibrate import STRAP_RATIO_DOUBTFUL, SYMMETRY_DOUBTFUL, measure_case, watch_mask


def watch(strap=40, radius=80, crown="right", opaque=False, shadow=True):
    """A 400×600 upright watch: strap top to bottom, round case at (200, 300), crown on one side."""
    bg = (241, 240, 236, 255) if opaque else (0, 0, 0, 0)
    im = Image.new("RGBA", (400, 600), bg)
    d = ImageDraw.Draw(im)
    if shadow and not opaque:                    # soft drop shadow (low alpha) must not count as watch
        d.ellipse([200 - radius + 25, 300 - radius + 25, 200 + radius + 25, 300 + radius + 25], fill=(0, 0, 0, 60))
    d.rectangle([200 - strap // 2, 0, 200 + strap // 2 - 1, 599], fill=(90, 90, 90, 255))
    d.ellipse([200 - radius, 300 - radius, 200 + radius - 1, 300 + radius - 1], fill=(150, 150, 155, 255))
    cx = 200 + radius if crown == "right" else 200 - radius - 15
    d.rectangle([cx, 290, cx + 14, 310], fill=(120, 120, 120, 255))
    return im.convert("RGB") if opaque else im


@pytest.mark.parametrize("kw", [{}, {"crown": "left"}, {"opaque": True}, {"radius": 120, "strap": 60}])
def test_measure_case(kw):
    m = measure_case(watch_mask(watch(**kw)))
    r = kw.get("radius", 80)
    assert m["axis_x"] == pytest.approx(199.5, abs=1)
    assert m["center_y"] == pytest.approx(299.5, abs=2)
    assert m["case_width_px"] == pytest.approx(2 * r, abs=2)          # crown and shadow left out
    assert m["strap_ratio"] < STRAP_RATIO_DOUBTFUL
    assert m["symmetry"] > 0.9


def test_strap_as_wide_as_case_is_flagged():
    m = measure_case(watch_mask(watch(strap=170, radius=80)))         # double-wrap strap
    assert m["strap_ratio"] >= STRAP_RATIO_DOUBTFUL


def test_empty_image():
    assert measure_case(watch_mask(Image.new("RGBA", (100, 100)))) is None


def test_pushers_on_both_sides_are_left_out():
    im = watch(radius=100)
    d = ImageDraw.Draw(im)
    for y in (240, 350):                                   # pushers at about 10 and 8 o'clock, left side
        d.rectangle([200 - 100 - 6, y, 200 - 80, y + 14], fill=(120, 120, 120, 255))
    for y in (240, 350):                                   # and at 2 and 4 o'clock, right side
        d.rectangle([200 + 80, y, 200 + 100 + 6, y + 14], fill=(120, 120, 120, 255))
    assert measure_case(watch_mask(im))["case_width_px"] == pytest.approx(200, abs=3)


def test_lopsided_shot_is_not_symmetric():
    im = Image.new("RGBA", (400, 600))
    d = ImageDraw.Draw(im)                                 # a bangle seen at an angle: a ring off to one side
    d.rectangle([180, 0, 219, 80], fill=(200, 170, 60, 255))
    d.rectangle([180, 520, 219, 599], fill=(200, 170, 60, 255))
    d.ellipse([150, 150, 390, 450], outline=(200, 170, 60, 255), width=40)
    assert measure_case(watch_mask(im))["symmetry"] < SYMMETRY_DOUBTFUL


def test_centre_with_lugs_as_wide_as_the_case():
    """Flared lugs nearly as wide as the case, a little wider at the top than at the bottom (as a
    slight camera angle does): the widest rows are then the top lugs, not the case's equator."""
    im = watch(radius=80, shadow=False)
    d = ImageDraw.Draw(im)
    d.rectangle([121, 200, 278, 240], fill=(150, 150, 155, 255))          # top lugs, 158 px across
    d.rectangle([123, 360, 276, 400], fill=(150, 150, 155, 255))          # bottom lugs, 154 px
    m = measure_case(watch_mask(im))
    assert m["center_y"] == pytest.approx(299.5, abs=3)
    assert m["case_width_px"] == pytest.approx(160, abs=3)


def test_photo_with_backdrop_in_a_transparent_frame():
    """IWC's older models: an opaque studio photo (light grey backdrop) inside a transparent frame."""
    photo = watch(radius=90, opaque=True)                  # opaque, backdrop (241, 240, 236)
    im = Image.new("RGBA", (440, 640))                     # transparent frame around it
    im.paste(photo.convert("RGBA"), (20, 20))
    m = measure_case(watch_mask(im))
    assert m["case_width_px"] == pytest.approx(180, abs=3)
    assert m["axis_x"] == pytest.approx(219.5, abs=1.5) and m["strap_ratio"] < STRAP_RATIO_DOUBTFUL


def test_cut_out_removes_backdrops():
    from watchsize.calibrate import cut_out
    import numpy as np
    opaque = watch(radius=80, opaque=True)                          # JPEG-like, light backdrop
    a = np.asarray(cut_out(opaque))
    assert a[5, 5, 3] == 0 and a[300, 200, 3] == 255                 # backdrop transparent, case kept
    framed = Image.new("RGBA", (440, 640)); framed.paste(opaque.convert("RGBA"), (20, 20))
    a = np.asarray(cut_out(framed))
    assert a[30, 30, 3] == 0 and a[320, 220, 3] == 255               # the frame's backdrop goes too
    cutout = watch(radius=80)
    assert cut_out(cutout) is cutout                                 # already a cut-out: unchanged
