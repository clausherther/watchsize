"""Turn observations into one value per reference and attribute, and decide what counts as men's.

  * Only the latest fetch of each variant page counts.
  * official  every variant page that states the value agrees (within tolerance)
    conflict  variant pages disagree; the most common value is used, others kept in `candidates`
    none      no page states it (e.g. Rolex thickness) -- fill in with `watchsize set`
  * Overrides (watchsize set) always win; they live in override_* and survive re-resolving.
  * is_mens: the brand's own gender label if it publishes one ('men' -> yes; 'women' or
    'intermediate' -> no); otherwise case diameter >= the brand's mens_min_diameter_mm.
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


def resolve(conn, mens_cutoff: dict[str, float] | None = None, reference_ids: list[int] | None = None) -> dict:
    mens_cutoff = mens_cutoff or {}
    attrs = {r["name"]: r for r in conn.execute("SELECT * FROM attribute")}
    where, params = "", {}
    if reference_ids:
        where, params = "WHERE r.id = ANY(%(ids)s)", {"ids": reference_ids}
    refs = conn.execute(
        f"SELECT r.id, r.gender, b.slug FROM reference r JOIN brand b ON b.id = r.brand_id {where}", params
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
        diameter = None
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

        # an override of the diameter counts for the men's decision too
        ov = conn.execute(
            "SELECT override_num FROM reference_attribute WHERE reference_id=%s AND attribute='case_diameter_mm'",
            (rid,),
        ).fetchone()
        if ov and ov["override_num"] is not None:
            diameter = float(ov["override_num"])
        g = r["gender"]
        if g == "men":
            is_mens = True
        elif g in ("women", "intermediate"):
            is_mens = False
        elif diameter is not None:
            is_mens = float(diameter) >= mens_cutoff.get(r["slug"], 36.0)
        else:
            is_mens = None
        conn.execute("UPDATE reference SET is_mens = %s WHERE id = %s", (is_mens, rid))
        summary["mens" if is_mens else "not_mens" if is_mens is False else "mens_unknown"] += 1
    conn.commit()
    return {"references": len(ids), **summary}
