"""Inspecting and correcting resolved values from the terminal."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from .resolve import resolve


def _fmt(v, unit=None) -> str:
    if v is None:
        return "—"
    if isinstance(v, (Decimal, float)):
        v = float(v)
        v = int(v) if v == int(v) else round(v, 2)
    return f"{v} {unit}" if unit else str(v)


def ref_id(conn, brand_id: int, ref: str) -> int | None:
    row = conn.execute(
        """SELECT id FROM reference WHERE brand_id=%(b)s AND ref=%(r)s
           UNION ALL SELECT reference_id FROM reference_alias WHERE brand_id=%(b)s AND alias=%(r)s LIMIT 1""",
        {"b": brand_id, "r": ref.upper()},
    ).fetchone()
    return row["id"] if row else None


def show(conn, rid: int) -> str:
    r = conn.execute(
        """SELECT r.ref, r.catalog_title, m.name AS model,
                  (SELECT count(DISTINCT dealer_id) FROM observation o
                   WHERE o.reference_id=r.id AND o.source='listing') AS dealers,
                  (SELECT count(*) FROM listing l WHERE l.reference_id=r.id) AS listings
           FROM reference r LEFT JOIN model m ON m.id=r.model_id WHERE r.id=%s""",
        (rid,),
    ).fetchone()
    lines = [f"{r['catalog_title'] or r['ref']}  (model {r['model']}, {r['listings']} listings, {r['dealers']} dealers)", ""]
    rows = conn.execute(
        """SELECT a.label, a.unit, a.kind, ra.* FROM attribute a
           LEFT JOIN reference_attribute ra ON ra.attribute=a.name AND ra.reference_id=%s
           ORDER BY a.sort""",
        (rid,),
    ).fetchall()
    for x in rows:
        if x["override_num"] is not None or x["override_text"] is not None:
            val = _fmt(x["override_num"] if x["kind"] == "num" else x["override_text"], x["unit"])
            status = f"override ({x['override_note'] or 'no note'})"
        else:
            val = _fmt(x["value_num"] if x["kind"] == "num" else x["value_text"], x["unit"])
            status = x["status"] or "unresolved"
            if x["n_dealers"]:
                status += f" {x['n_agree']}/{x['n_dealers']}"
        extra = ""
        if x["candidates"] and len(x["candidates"]) > 1:
            extra = "  [" + ", ".join(f"{_fmt(c['value'])}×{c['dealers']}" for c in x["candidates"]) + "]"
        if x["catalog_value"] is not None and x["catalog_match"] is False:
            extra += f"  catalog says {x['catalog_value']}"
        lines.append(f"  {x['label']:<17} {val:<22} {status}{extra}")
    return "\n".join(lines)


def set_override(conn, rid: int, attribute: str, value: str | None, note: str | None) -> None:
    a = conn.execute("SELECT kind FROM attribute WHERE name=%s", (attribute,)).fetchone()
    if not a:
        names = [r["name"] for r in conn.execute("SELECT name FROM attribute ORDER BY sort")]
        raise SystemExit(f"unknown attribute {attribute!r}; one of: {', '.join(names)}")
    num = text = None
    if value is not None:
        if a["kind"] == "num":
            try:
                num = Decimal(value)
            except InvalidOperation:
                raise SystemExit(f"{attribute} needs a number, got {value!r}")
        else:
            text = value
    # make sure a row exists
    resolve(conn, [rid])
    conn.execute(
        """UPDATE reference_attribute SET override_num=%s, override_text=%s, override_note=%s,
                  override_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() END
           WHERE reference_id=%s AND attribute=%s""",
        (num, text, note if value is not None else None, value, rid, attribute),
    )
    conn.commit()


def queue(conn, brand_id: int, statuses=("disputed",), attributes: list[str] | None = None):
    sql = """SELECT r.id, r.ref, ra.attribute, ra.status, ra.candidates
             FROM reference_attribute ra JOIN reference r ON r.id = ra.reference_id
             WHERE r.brand_id=%(b)s AND ra.status = ANY(%(s)s)
               AND ra.override_num IS NULL AND ra.override_text IS NULL"""
    params = {"b": brand_id, "s": list(statuses)}
    if attributes:
        sql += " AND ra.attribute = ANY(%(a)s)"
        params["a"] = attributes
    sql += " ORDER BY r.ref, ra.attribute"
    return conn.execute(sql, params).fetchall()


def interactive(conn, brand_id: int, statuses, attributes) -> None:
    items = queue(conn, brand_id, statuses, attributes)
    if not items:
        print("Nothing to review.")
        return
    print(f"{len(items)} values to review. For each: number = pick that candidate, "
          "type a value to override, Enter = skip, q = quit.\n")
    for it in items:
        cands = it["candidates"] or []
        print(f"{it['ref']}  {it['attribute']}  ({it['status']})")
        for i, c in enumerate(cands, 1):
            print(f"   {i}) {_fmt(c['value'])}   from {c['dealers']} dealer(s)")
        listings = conn.execute(
            """SELECT DISTINCT ON (d.c24_slug) l.url, d.c24_slug,
                      coalesce(o.value_num::text, o.value_text) AS v
               FROM observation o JOIN listing l ON l.id=o.listing_id LEFT JOIN dealer d ON d.id=o.dealer_id
               WHERE o.reference_id=%s AND o.attribute=%s AND o.source='listing'
               ORDER BY d.c24_slug, l.id DESC LIMIT 8""",
            (it["id"], it["attribute"]),
        ).fetchall()
        for l in listings:
            print(f"      {l['v']:<8} {l['c24_slug']:<24} {l['url']}")
        ans = input("   > ").strip()
        if ans.lower() == "q":
            break
        if not ans:
            continue
        if ans.isdigit() and 1 <= int(ans) <= len(cands):
            value, note = str(cands[int(ans) - 1]["value"]), "picked in review"
        else:
            value, note = ans, "entered in review"
        set_override(conn, it["id"], it["attribute"], value, note)
        print("   saved\n")
