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
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal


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
    """mens_cutoff: {brand slug: diameter_mm | (diameter_mm, length_mm[, womens_families])}."""
    cut = {}
    for slug, v in (mens_cutoff or {}).items():
        v = tuple(v) if isinstance(v, (tuple, list)) else (v,)
        cut[slug] = (float(v[0]), float(v[1]) if len(v) > 1 else 33.0, [f.lower() for f in (v[2] if len(v) > 2 else [])])
    attrs = {r["name"]: r for r in conn.execute("SELECT * FROM attribute WHERE level = 'reference'")}
    where, params = "", {}
    if reference_ids:
        where, params = "WHERE r.id = ANY(%(ids)s)", {"ids": reference_ids}
    refs = conn.execute(
        f"""SELECT r.id, r.gender, b.slug,
                   lower(concat_ws(' ', r.family, (SELECT string_agg(concat_ws(' ', v.family, v.url), ' ')
                                                    FROM variant v WHERE v.reference_id = r.id))) AS hay
            FROM reference r JOIN brand b ON b.id = r.brand_id {where}""", params
    ).fetchall()
    ids = [r["id"] for r in refs]

    obs = conn.execute(
        """SELECT o.reference_id, o.attribute, o.value_num, o.value_text
           FROM observation o JOIN variant v ON v.id = o.variant_id AND v.last_fetch_id = o.fetch_id
           WHERE o.reference_id = ANY(%s)""",
        (ids,),
    ).fetchall()
    by_key: dict[tuple, list] = defaultdict(list)
    for o in obs:
        v = o["value_num"] if o["value_num"] is not None else o["value_text"]
        if v is not None:
            by_key[(o["reference_id"], o["attribute"])].append(v)

    summary = Counter()
    for r in refs:
        rid = r["id"]
        diameter = length = None
        for name, a in attrs.items():
            vals = by_key.get((rid, name), [])
            kind, tol = a["kind"], float(a["tolerance"] or 0)
            value, n_agree, cands, status = None, 0, None, "none"
            if vals:
                value, n_agree, cands = pick(vals, kind, tol)
                status = "official" if n_agree == len(vals) else "conflict"
                if status == "official":
                    cands = None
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

        # overrides of the size count for the men's decision too
        for ov in conn.execute(
            """SELECT attribute, override_num FROM reference_attribute
               WHERE reference_id=%s AND attribute IN ('case_diameter_mm','case_length_mm')
                 AND override_num IS NOT NULL""",
            (rid,),
        ):
            if ov["attribute"] == "case_diameter_mm":
                diameter = float(ov["override_num"])
            else:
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
    conn.commit()
    return {"references": len(ids), **summary}
