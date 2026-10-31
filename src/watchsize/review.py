"""Inspecting and correcting values from the terminal."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


def _fmt(v, unit=None) -> str:
    if v is None:
        return "—"
    if isinstance(v, (Decimal, float)):
        v = float(v)
        v = int(v) if v == int(v) else round(v, 2)
    return f"{v} {unit}" if unit else str(v)


def ref_id(conn, brand_id: int, ref: str) -> int | None:
    """Find a reference by its case-level ref or any variant code (case-insensitive, M prefix optional)."""
    r = ref.strip().upper()
    if len(r) > 1 and r[0] == "M" and r[1].isdigit():
        r = r[1:]
    row = conn.execute(
        """SELECT id FROM reference WHERE brand_id=%(b)s AND upper(ref)=%(r)s
           UNION ALL
           SELECT reference_id FROM variant WHERE brand_id=%(b)s AND upper(variant_ref)=%(r)s
           LIMIT 1""",
        {"b": brand_id, "r": r},
    ).fetchone()
    return row["id"] if row else None


def show(conn, rid: int) -> str:
    r = conn.execute(
        """SELECT r.*, b.name AS brand,
                  (SELECT string_agg(variant_ref || ' (' || status || ')', ', ' ORDER BY variant_ref)
                     FROM variant v WHERE v.reference_id = r.id) AS variants,
                  (SELECT url FROM variant v WHERE v.reference_id = r.id AND status='fetched' LIMIT 1) AS url
           FROM reference r JOIN brand b ON b.id = r.brand_id WHERE r.id=%s""",
        (rid,),
    ).fetchone()
    mens = {True: "men's", False: "not men's", None: "men's: unknown"}[r["is_mens"]]
    types = conn.execute("SELECT string_agg(type, ', ' ORDER BY type) AS t FROM reference_type WHERE reference_id = %s",
                         (rid,)).fetchone()["t"]
    lines = [
        f"{r['brand']} {r['ref']}  {r['title'] or ''}",
        f"  family: {r['family'] or '—'}   gender on site: {r['gender'] or '—'}   → {mens}",
        f"  types: {types or '—'}   (why: watchsize type {r['ref']})",
        f"  variants: {r['variants'] or '—'}",
        f"  {r['url'] or ''}",
        "",
    ]
    rows = conn.execute(
        """SELECT a.label, a.unit, a.kind, ra.* FROM attribute a
           LEFT JOIN reference_attribute ra ON ra.attribute=a.name AND ra.reference_id=%s
           WHERE a.level = 'reference'
           ORDER BY a.sort""",
        (rid,),
    ).fetchall()
    for x in rows:
        if x["override_num"] is not None or x["override_text"] is not None:
            val = _fmt(x["override_num"] if x["kind"] == "num" else x["override_text"], x["unit"])
            status = f"manual ({x['override_note'] or 'no note'})"
        else:
            val = _fmt(x["value_num"] if x["kind"] == "num" else x["value_text"], x["unit"])
            status = x["status"] or "—"
        extra = ""
        if x["candidates"]:
            extra = "  [" + ", ".join(f"{_fmt(c['value'])}×{c['pages']}" for c in x["candidates"]) + "]"
        lines.append(f"  {x['label']:<17} {val[:40]:<42} {status}{extra}")
    vs = conn.execute(
        """SELECT * FROM variant_spec WHERE reference_id = %s AND status = 'fetched' OR
                  (reference_id = %s AND price IS NOT NULL) ORDER BY variant_ref""",
        (rid, rid),
    ).fetchall()
    if vs:
        lines += ["", "  variants:"]
        for v in vs:
            price = f"{v['price_currency']} {v['price']:,.0f}" if v["price"] is not None else "no price"
            strap = " / ".join(x for x in (v["strap_material"] or v["strap_type"], v["clasp_type"],
                                           v["clasp_adjustment"]) if x) or "—"
            lines.append(f"  {v['variant_ref']:<22} {price:<12} {(v['dial'] or '—')[:24]:<25} {strap}")
    return "\n".join(lines)


def set_override(conn, rid: int, attribute: str, value: str | None, note: str | None) -> None:
    a = conn.execute("SELECT kind FROM attribute WHERE name=%s AND level = 'reference'", (attribute,)).fetchone()
    if not a:
        names = [r["name"] for r in conn.execute("SELECT name FROM attribute WHERE level = 'reference' ORDER BY sort")]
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
    conn.execute(
        """INSERT INTO reference_attribute (reference_id, attribute, status) VALUES (%s, %s, 'none')
           ON CONFLICT (reference_id, attribute) DO NOTHING""",
        (rid, attribute),
    )
    conn.execute(
        """UPDATE reference_attribute
           SET override_num=%s, override_text=%s, override_note=%s,
               override_at = CASE WHEN %s THEN now() ELSE NULL END
           WHERE reference_id=%s AND attribute=%s""",
        (num, text, note if value is not None else None, value is not None, rid, attribute),
    )
    conn.commit()


def set_types(conn, rid: int, changes: list[str], note: str | None, reset: bool = False) -> None:
    """Manual type decisions: "dive" adds a type, "no-dress" keeps a rule's type off; reset clears them."""
    from .types import TYPES
    if reset:
        conn.execute("DELETE FROM reference_type_manual WHERE reference_id = %s", (rid,))
    for c in changes:
        t, has = (c[3:], False) if c.startswith("no-") else (c, True)
        if t not in TYPES:
            raise SystemExit(f"unknown type {t!r}; one of: {', '.join(TYPES)} (or no-<type> to keep one off)")
        conn.execute(
            """INSERT INTO reference_type_manual (reference_id, type, has, note) VALUES (%s, %s, %s, %s)
               ON CONFLICT (reference_id, type) DO UPDATE SET has = EXCLUDED.has, note = EXCLUDED.note, set_at = now()""",
            (rid, t, has, note),
        )
    conn.commit()


def show_types(conn, rid: int) -> str:
    rows = conn.execute("SELECT type, source, reason FROM reference_type WHERE reference_id = %s ORDER BY type", (rid,)).fetchall()
    off = conn.execute("SELECT type, note FROM reference_type_manual WHERE reference_id = %s AND NOT has", (rid,)).fetchall()
    lines = [f"  {r['type']:<12} {r['source']:<7} {r['reason'] or ''}" for r in rows] or ["  (no type)"]
    lines += [f"  {r['type']:<12} kept off by hand{': ' + r['note'] if r['note'] else ''}" for r in off]
    return "\n".join(lines)


def interactive(conn, brand_ids: list[int], mode: str, attributes: list[str] | None) -> None:
    """mode 'conflicts': pages disagree. mode 'missing': men's references with no value yet."""
    if mode == "conflicts":
        sql = """SELECT r.id, r.ref, r.title, b.name AS brand, a.name AS attribute, a.label, a.unit, ra.candidates
                 FROM reference_attribute ra JOIN reference r ON r.id = ra.reference_id
                 JOIN brand b ON b.id = r.brand_id JOIN attribute a ON a.name = ra.attribute
                 WHERE ra.status = 'conflict' AND ra.override_num IS NULL AND ra.override_text IS NULL"""
    else:
        sql = """SELECT r.id, r.ref, r.title, b.name AS brand, a.name AS attribute, a.label, a.unit, NULL AS candidates
                 FROM reference r JOIN brand b ON b.id = r.brand_id CROSS JOIN attribute a
                 LEFT JOIN reference_attribute ra ON ra.reference_id = r.id AND ra.attribute = a.name
                 WHERE r.is_mens AND a.level = 'reference' AND coalesce(ra.status, 'none') = 'none'
                   AND ra.override_num IS NULL AND ra.override_text IS NULL"""
    sql += " AND r.brand_id = ANY(%(b)s)"
    params = {"b": brand_ids}
    if attributes:
        sql += " AND a.name = ANY(%(a)s)"
        params["a"] = attributes
    sql += " ORDER BY b.name, r.ref, a.sort"
    items = conn.execute(sql, params).fetchall()
    if not items:
        print("Nothing to review.")
        return
    print(f"{len(items)} values. Type a value to save it, a number to pick a candidate, "
          "Enter to skip, q to quit.\n")
    for it in items:
        print(f"{it['brand']} {it['ref']}  {it['title'] or ''}\n  {it['label']}"
              + (f" ({it['unit']})" if it["unit"] else ""))
        cands = it["candidates"] or []
        for i, c in enumerate(cands, 1):
            print(f"   {i}) {_fmt(c['value'])}   on {c['pages']} page(s)")
        ans = input("   > ").strip()
        if ans.lower() == "q":
            break
        if not ans:
            continue
        if cands and ans.isdigit() and 1 <= int(ans) <= len(cands):
            value, note = str(cands[int(ans) - 1]["value"]), "picked in review"
        else:
            value = ans
            note = input("   source/note (optional) > ").strip() or "entered in review"
        set_override(conn, it["id"], it["attribute"], value, note)
        print("   saved\n")
