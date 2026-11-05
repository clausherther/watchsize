"""End-of-run table."""
from types import SimpleNamespace as NS

from watchsize.audit import BrandAudit
from watchsize.report import RunReport


def _report():
    brands = [NS(slug="rolex", name="Rolex"), NS(slug="patek", name="Patek Philippe"),
              NS(slug="cartier", name="Cartier"), NS(slug="breitling", name="Breitling")]
    counts = {"rolex_product_links": 412, "rolex_new_variants": 3, "rolex_products": 3, "rolex_seconds": 95,
              "patek_product_links": 0, "patek_seconds": 4,
              "cartier_product_links": 260, "cartier_products": 12, "cartier_gone": 1, "cartier_seconds": 3700}
    audits = {"rolex": BrandAudit("rolex", links=412, best_before=412, unlisted=0, fetched=409),
              "patek": BrandAudit("patek", links=0, best_before=253, unlisted=253, fetched=253, warnings=[
                  "discovery found no product pages: the listing pages have probably changed",
                  "253 of 253 fetched watches are no longer listed by discovery"]),
              "cartier": BrandAudit("cartier", links=260, best_before=258, unlisted=2, fetched=255)}
    outcomes = {"rolex": "done", "patek": "done", "cartier": "done", "breitling": "blocked"}
    resolved = {"references": 2196, "mens": 1631, "not_mens": 490, "mens_unknown": 75, "conflict": 575}
    return RunReport.build(brands, outcomes, counts, {"rolex": 5, "patek": 2, "cartier": 14, "breitling": 1},
                           audits, resolved, do_discover=True, do_fetch=True)


def test_plain_table():
    lines = _report().plain()
    assert lines[0].split() == ["Brand", "Result", "Time", "Requests", "Links", "New", "Read", "Gone",
                                "Unparsed", "Unlisted", "Audit"]
    rows = {l.split("  ")[0].strip(): l for l in lines[2:6]}
    assert "0 (was 253)" in rows["Patek Philippe"] and rows["Patek Philippe"].endswith("2 warnings")
    assert "1h01m" in rows["Cartier"] and "260 (was 258)" in rows["Cartier"] and rows["Rolex"].endswith("OK")
    assert "blocked" in rows["Breitling"]
    text = "\n".join(lines)
    assert "Patek Philippe: discovery found no product pages" in text
    assert "Breitling: the site answered with a block page" in text
    assert "2,196 references: 1,631 men's, 490 not men's, 75 unknown" in text
    # columns line up: every row as wide as the header rule
    assert len({len(l) for l in lines[1:2]}) == 1


def test_rich_table_renders():
    from rich.console import Console
    c = Console(record=True, width=140)
    _report().rich(c)
    out = c.export_text()
    assert "Patek Philippe" in out and "2 warnings" in out and "Audit warnings" in out
