"""Turn raw observations into one value per reference and attribute.

Rules:
  * Only dealer listings vote; each dealer gets one vote per reference/attribute
    (its most common value), so one dealer with ten copies of a listing can't win alone.
  * Numeric values agree when within the attribute's tolerance; text compares case-insensitively.
  * status: confirmed  >= 3 agreeing dealers and >= 70% agreement
            probable   >= 2 agreeing dealers and >= 60% agreement
            single     only one dealer reported it
            disputed   otherwise
            catalog_only  no dealer data, Chrono24 catalog value used
            none       nothing known
  * Chrono24's catalog value is recorded alongside for comparison but does not vote,
    since dealer forms appear to be pre-filled from it.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal


def _norm_text(v: str) -> str:
    return " ".join(v.lower().split())


def pick(values: list, kind: str, tol: float) -> tuple[object, int, list[dict]]:
    """values: one per dealer. Returns (winner, n_agree, candidates)."""
    if kind == "num":
        vals = [float(v) for v in values]
        best, best_support = None, -1
        for v in sorted(set(vals)):
            support = sum(1 for x in vals if abs(x - v) <= tol + 1e-9)
            if support > best_support:
                best, best_support = v, support
        agreeing = [x for x in vals if abs(x - best) <= tol + 1e-9]
        # Report the most common exact value among the agreeing cluster (ties -> median-ish).
        cnt = Counter(agreeing)
        top = max(cnt.values())
        tied = sorted(v for v, c in cnt.items() if c == top)
        winner = tied[len(tied) // 2]
        cands = [{"value": v, "dealers": c} for v, c in Counter(vals).most_common()]
        return winner, len(agreeing), cands
    norm = [_norm_text(v) for v in values]
    cnt = Counter(norm)
    win_norm, n = cnt.most_common(1)[0]
    # Keep the most common original spelling of the winner.
    winner = Counter(v for v in values if _norm_text(v) == win_norm).most_common(1)[0][0]
    cands = [{"value": next(v for v in values if _norm_text(v) == k), "dealers": c} for k, c in cnt.most_common()]
    return winner, n, cands


def classify(n_dealers: int, n_agree: int) -> str:
    if n_dealers == 0:
        return "none"
    share = n_agree / n_dealers
    if n_agree >= 3 and share >= 0.7:
        return "confirmed"
    if n_agree >= 2 and share >= 0.6:
        return "probable"
    if n_dealers == 1:
        return "single"
    return "disputed"


def resolve(conn, reference_ids: list[int] | None = None) -> dict:
    attrs = {r["name"]: r for r in conn.execute("SELECT * FROM attribute")}
    where, params = "", {}
    if reference_ids:
        where, params = "WHERE r.id = ANY(%(ids)s)", {"ids": reference_ids}
    ref_ids = [r["id"] for r in conn.execute(f"SELECT r.id FROM reference r {where}", params)]

    obs = conn.execute(
        """SELECT reference_id, attribute, source, dealer_id, value_num, value_text
           FROM observation WHERE reference_id = ANY(%s)""",
        (ref_ids,),
    ).fetchall()
    per_dealer: dict[tuple, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    catalog: dict[tuple, object] = {}
    for o in obs:
        v = o["value_num"] if o["value_num"] is not None else o["value_text"]
        if v is None:
            continue
        key = (o["reference_id"], o["attribute"])
        if o["source"] == "catalog":
            catalog[key] = v
        elif o["dealer_id"] is not None:
            per_dealer[key][o["dealer_id"]].append(v)

    summary = Counter()
    for rid in ref_ids:
        for name, a in attrs.items():
            key = (rid, name)
            kind, tol = a["kind"], float(a["tolerance"] or 0)
            dealer_votes = []
            for vals in per_dealer.get(key, {}).values():
                if kind == "text":
                    c = Counter(_norm_text(v) for v in vals).most_common(1)[0][0]
                    dealer_votes.append(next(v for v in vals if _norm_text(v) == c))
                else:
                    dealer_votes.append(Counter(float(v) for v in vals).most_common(1)[0][0])
            cat = catalog.get(key)
            value, n_agree, cands = None, 0, []
            if dealer_votes:
                value, n_agree, cands = pick(dealer_votes, kind, tol)
                status = classify(len(dealer_votes), n_agree)
            elif cat is not None:
                value, status = (float(cat) if kind == "num" else cat), "catalog_only"
            else:
                status = "none"

            cat_match = None
            if cat is not None and value is not None and dealer_votes:
                cat_match = (abs(float(cat) - float(value)) <= tol + 1e-9) if kind == "num" \
                    else _norm_text(str(cat)) == _norm_text(str(value))

            conn.execute(
                """INSERT INTO reference_attribute
                     (reference_id, attribute, value_num, value_text, status, n_dealers, n_agree, agreement,
                      catalog_value, catalog_match, candidates, resolved_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (reference_id, attribute) DO UPDATE SET
                     value_num=EXCLUDED.value_num, value_text=EXCLUDED.value_text, status=EXCLUDED.status,
                     n_dealers=EXCLUDED.n_dealers, n_agree=EXCLUDED.n_agree, agreement=EXCLUDED.agreement,
                     catalog_value=EXCLUDED.catalog_value, catalog_match=EXCLUDED.catalog_match,
                     candidates=EXCLUDED.candidates, resolved_at=now()""",
                (
                    rid, name,
                    Decimal(str(value)) if kind == "num" and value is not None else None,
                    value if kind == "text" else None,
                    status, len(dealer_votes), n_agree,
                    round(n_agree / len(dealer_votes), 3) if dealer_votes else None,
                    None if cat is None else str(cat), cat_match,
                    json.dumps(cands, default=str) if cands else None,
                ),
            )
            summary[status] += 1
    conn.commit()
    return {"references": len(ref_ids), **summary}
