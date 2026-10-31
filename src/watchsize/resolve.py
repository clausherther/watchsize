"""Turn observations into one value per reference and attribute, and decide what counts as men's.

  * Only the latest fetch of each variant page counts.
  * official  every variant page that states the value agrees (within tolerance)
    conflict  variant pages disagree; the most common value is used, others kept in `candidates`
    none      no page states it (e.g. Rolex thickness) -- fill in with `watchsize set`
  * Overrides (watchsize set) always win; they live in override_* and survive re-resolving.
  * is_mens: the brand's own gender label if it publishes one ('men' -> yes; 'women' or
    'intermediate' -> no); otherwise not men's if the reference belongs to one of the brand's
    womens_families; otherwise case diameter >= the brand's mens_min_diameter_mm, or for
    rectangular cases (no diameter) case length >= mens_min_length_mm. Every model is fetched
    either way; this only labels them.
  * types (dive, chronograph, ...): rules in watchsize/types.py, then manual decisions
    (reference_type_manual, `watchsize type`), into reference_type.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal

from . import types as T


def _norm(v) -> str:
    return " ".join(str(v).lower().split())


def pick(values: list, kind: str, tol: float):
    """values: one per variant page. Returns (winner, n_agree, candidates)."""
    if kind == "num":
        vals = [float(v) for v in values]
        best, support = None, -1
        for v in sorted(set(vals)):
            s = sum(1 for x in vals if abs(x - v) <= tol + 1e-9)
            if s > support:
                best, support = v, s
        cnt = Counter(x for x in vals if abs(x - best) <= tol + 1e-9)
        top = max(cnt.values())
        winner = sorted(v for v, c in cnt.items() if c == top)[0]
        return winner, support, [{"value": v, "pages": c} for v, c in Counter(vals).most_common()]
    cnt = Counter(_norm(v) for v in values)
    win, n = cnt.most_common(1)[0]
    winner = next(v for v in values if _norm(v) == win)
    return winner, n, [{"value": next(v for v in values if _norm(v) == k), "pages": c} for k, c in cnt.most_common()]


def resolve(conn, mens_cutoff: dict | None = None, reference_ids: list[int] | None = None) -> dict:
    """mens_cutoff: {brand slug: diameter_mm | (diameter_mm, length_mm[, womens_families
    [, type_families, not_type_families]])}."""
    cut, type_rules = {}, {}
    for slug, v in (mens_cutoff or {}).items():
        v = tuple(v) if isinstance(v, (tuple, list)) else (v,)
        cut[slug] = (float(v[0]), float(v[1]) if len(v) > 1 else 33.0, [f.lower() for f in (v[2] if len(v) > 2 else [])])
        type_rules[slug] = (v[3] if len(v) > 3 else {}, v[4] if len(v) > 4 else {})
    attrs = {r["name"]: r for r in conn.execute("SELECT * FROM attribute WHERE level = 'reference'")}
    where, params = "", {}
    if reference_ids:
        where, params = "WHERE r.id = ANY(%(ids)s)", {"ids": reference_ids}
    refs = conn.execute(
        f"""SELECT r.id, r.gender, r.title, b.slug,
                   lower(concat_ws(' ', r.family, (SELECT string_agg(concat_ws(' ', v.family, v.url), ' ')
                                                    FROM variant v WHERE v.reference_id = r.id))) AS hay
            FROM reference r JOIN brand b ON b.id = r.brand_id {where}""", params
    ).fetchall()
    ids = [r["id"] for r in refs]

    obs = conn.execute(
        """SELECT o.reference_id, o.attribute, o.value_num, o.value_text, o.raw
           FROM observation o JOIN variant v ON v.id = o.variant_id AND v.last_fetch_id = o.fetch_id
           WHERE o.reference_id = ANY(%s)""",
        (ids,),
    ).fetchall()
    by_key: dict[tuple, list] = defaultdict(list)
    wr_raw: dict[int, list[str]] = defaultdict(list)
    for o in obs:
        if o["attribute"] == "water_resistance_m" and o["raw"]:
            wr_raw[o["reference_id"]].append(o["raw"])
        v = o["value_num"] if o["value_num"] is not None else o["value_text"]
        if v is not None:
            by_key[(o["reference_id"], o["attribute"])].append(v)

    manual: dict[int, dict[str, tuple]] = defaultdict(dict)
    for m in conn.execute("SELECT * FROM reference_type_manual WHERE reference_id = ANY(%s)", (ids,)):
        manual[m["reference_id"]][m["type"]] = (m["has"], m["note"])

    summary = Counter()
    for r in refs:
        rid = r["id"]
        diameter = length = None
        resolved: dict[str, object] = {}
        for name, a in attrs.items():
            vals = by_key.get((rid, name), [])
            kind, tol = a["kind"], float(a["tolerance"] or 0)
            value, n_agree, cands, status = None, 0, None, "none"
            if vals:
                value, n_agree, cands = pick(vals, kind, tol)
                status = "official" if n_agree == len(vals) else "conflict"
                if status == "official":
                    cands = None
            resolved[name] = value
            if name == "case_diameter_mm":
                diameter = value
            elif name == "case_length_mm":
                length = value
            conn.execute(
                """INSERT INTO reference_attribute
                     (reference_id, attribute, value_num, value_text, status, n_pages, n_agree, candidates, resolved_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (reference_id, attribute) DO UPDATE SET
                     value_num=EXCLUDED.value_num, value_text=EXCLUDED.value_text, status=EXCLUDED.status,
                     n_pages=EXCLUDED.n_pages, n_agree=EXCLUDED.n_agree, candidates=EXCLUDED.candidates,
                     resolved_at=now()""",
                (rid, name,
                 Decimal(str(value)) if kind == "num" and value is not None else None,
                 value if kind == "text" else None,
                 status, len(vals), n_agree, json.dumps(cands) if cands else None),
            )
            summary[status] += 1

        # overrides count for the men's decision and the types too
        for ov in conn.execute(
            """SELECT attribute, override_num, override_text FROM reference_attribute
               WHERE reference_id=%s AND (override_num IS NOT NULL OR override_text IS NOT NULL)""",
            (rid,),
        ):
            resolved[ov["attribute"]] = ov["override_num"] if ov["override_num"] is not None else ov["override_text"]
            if ov["attribute"] == "case_diameter_mm":
                diameter = float(ov["override_num"])
            elif ov["attribute"] == "case_length_mm":
                length = float(ov["override_num"])
        min_d, min_l, womens = cut.get(r["slug"], (36.0, 33.0, []))
        g = r["gender"]
        if g == "men":
            is_mens = True
        elif g in ("women", "intermediate"):
            is_mens = False
        elif any(f in (r["hay"] or "") for f in womens):
            is_mens = False
        elif diameter is not None:
            is_mens = float(diameter) >= min_d
        elif length is not None:
            is_mens = float(length) >= min_l
        else:
            is_mens = None
        conn.execute("UPDATE reference SET is_mens = %s WHERE id = %s", (is_mens, rid))
        summary["mens" if is_mens else "not_mens" if is_mens is False else "mens_unknown"] += 1

        num = lambda x: float(x) if x is not None else None
        facts = T.Facts(hay=r["hay"] or "", title=r["title"] or "", functions=resolved.get("functions"),
                        water_resistance_m=num(resolved.get("water_resistance_m")),
                        thickness_mm=num(resolved.get("thickness_mm")), water_resistance_raw=wr_raw.get(rid, []))
        found = {t: ("rule", why) for t, why in T.rule_types(facts, *type_rules.get(r["slug"], ({}, {}))).items()}
        for t, (has, note) in manual.get(rid, {}).items():
            if has:
                found[t] = ("manual", note)
            else:
                found.pop(t, None)
        conn.execute("DELETE FROM reference_type WHERE reference_id = %s", (rid,))
        for t, (source, why) in found.items():
            conn.execute("INSERT INTO reference_type (reference_id, type, source, reason) VALUES (%s, %s, %s, %s)",
                         (rid, t, source, why))
            summary["type_" + t] += 1
    conn.commit()
    return {"references": len(ids), **summary}
