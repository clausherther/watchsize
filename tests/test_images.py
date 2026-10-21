"""Image links per variant. Fixtures are the image markup of real product pages (og:image, <img>/<source>
tags, Cartier's slider, Tudor's gallery JSON), including other watches' images that must be ignored."""
from pathlib import Path

import pytest

from watchsize.sources import IMAGE_ROLES, SOURCES

FX = Path(__file__).parent / "fixtures"


def parse(slug, url, fixture):
    images = SOURCES[slug].parse_images(url, (FX / fixture).read_text())
    assert images and images[0].role == "front"
    assert all(im.role in IMAGE_ROLES for im in images)
    assert len({im.url for im in images}) == len(images)
    return images


def roles(images):
    return [(im.role, im.label) for im in images]


def test_rolex_images():
    images = parse("rolex", "https://www.rolex.com/en-us/watches/datejust/m126300-0001", "rolex_m126300-0001_images.html")
    assert images[0].url == ("https://media.rolex.com/image/upload/q_auto/f_auto/t_v7-majesty/c_limit,w_1200/v1/"
                             "a677b2c664f6/catalogue/2026/upright-c/m126300-0001")     # plain transform, not the cover crop
    assert roles(images) == [("front", "upright-c"), ("front", "upright-c-shadow"),
                             ("detail", "raw-dial-constant-size-with-shadow"), ("detail", "luminescence"),
                             ("lifestyle", "showcase")]
    assert all("m126300-0001" in im.url for im in images)


def test_tudor_images():
    images = parse("tudor", "https://www.tudorwatch.com/en/watch-family/daring-watches/m79360n-0024",
                   "tudor_m79360n-0024_images.html")
    assert images[0].url == ("https://media.tudorwatch.com/image/upload/q_auto/f_auto/t_tdr-cover-watch/c_limit,w_1200/v1/"
                             "catalogue/0yi5ee8b69yh3/upright-cb-with-drop-shadow/tudor-m79360n-0024")
    assert [r for r, _ in roles(images)] == ["front"] + ["lifestyle"] * 5
    assert all("/menu/" not in im.url and "w_1200" in im.url for im in images)
    # gallery shots only listed as unsized originals in the page JSON get a size added
    assert ("https://media.tudorwatch.com/image/upload/c_limit,w_1200/v1737036501/tudorwatch/watches/model-page/"
            "m79360n-0024/gallery/06-beauty-views-square.jpg") in [im.url for im in images]


def test_omega_images():
    images = parse("omega", "https://www.omegawatches.com/en-us/watch-omega-seamaster-diver-300m-co-axial-master-"
                            "chronometer-42-mm-21030422001001", "omega_21030422001001_images.html")
    assert images[0].url == ("https://www.omegawatches.com/media/catalog/product/o/m/omega-seamaster-diver-300m-"
                             "co-axial-master-chronometer-42-mm-21030422001001-23ffb2.png?w=1200")
    assert roles(images)[:3] == [("front", "main"), ("wrist", "watch-wrist"), ("other", "portrait-1")]
    assert all("21030422001001" in im.url and "/cache/" not in im.url for im in images)


def test_longines_images():
    images = parse("longines", "https://www.longines.com/en-us/p/watch-longines-elegant-collection-l4-910-4-99-6",
                   "longines_l4-910-4-99-6_images.html")
    assert images[0].url == ("https://api.ecom.longines.com/media/catalog/product/w/a/watch-collection-longines-"
                             "elegant-collection-l4-910-4-99-6-72296a-hero.png?w=1200")
    assert roles(images) == [("front", "hero")] + [("other", f"detailed-view-{n}") for n in range(1, 7)]
    assert not any("thumbnail" in im.url or "1024x1024" in im.url for im in images)   # not shown on the page


def test_jlc_images():
    images = parse("jlc", "https://www.jaeger-lecoultre.com/us-en/watches/master-control/master-control-calendar-"
                          "pink-gold-q4142520", "jlc_q4142520_images.html")
    assert roles(images) == [("front", "Front"), ("back", "Back"), ("side", "Side")]
    assert images[0].url == ("https://img.jaeger-lecoultre.com/product-grid-hero-xl-4/o-dpr-2/"
                             "90c40b319fe1a9deb5d365194613245066acecea.jpg")


def test_jlc_without_slider_uses_og_image():
    html = ('<meta property="og:image" content="https://img.jaeger-lecoultre.com/open-graph-boxed-image-1/o-dpr-2/'
            '2ffbec1551e96d76f063c990b2543cfb9ead01a1.jpg">')
    images = SOURCES["jlc"].parse_images("https://www.jaeger-lecoultre.com/us-en/watches/master-hybris-artistica/"
                                         "master-hybris-artistica-calibre-945-q5262480", html)
    assert roles(images) == [("front", "og:image")]


def test_cartier_images():
    images = parse("cartier", "https://www.cartier.com/en-gb/watches/collections/santos-de-cartier/"
                              "santos-de-cartier-watch-CRW2SA0033", "cartier_CRW2SA0033_images.html")
    assert len(images) == 9
    assert [r for r, _ in roles(images)] == ["front"] + ["other"] * 8
    assert all(im.url.startswith("https://www.cartier.com/dam/") and ".transform.carprodcardhd." in im.url for im in images)


def test_not_a_product_page():
    assert SOURCES["rolex"].parse_images("https://www.rolex.com/en-us/watches", "<html></html>") == []
    assert SOURCES["breitling"].parse_images("https://www.breitling.com/us-en/watches/x/AB0137211B1P1/", "") == []


@pytest.mark.parametrize("data,expected", [
    (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x03\x20\x00\x00\x04\x9c" + b"\x00" * 8, ("png", 800, 1180)),
    (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
     b"\xff\xc0\x00\x11\x08\x05\xa0\x05\xa0\x03" + b"\x00" * 12, ("jpeg", 1440, 1440)),
    (b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00\xaf\x04\x00\xaf\x04\x00", ("webp", 1200, 1200)),
    (b"<html>Access Denied</html>", (None, None, None)),
])
def test_image_size(data, expected):
    from watchsize.images import image_size
    assert image_size(data) == expected
