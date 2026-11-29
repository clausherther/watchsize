"""End-of-run summary for `update` / `discover` / `fetch`: one table row per brand, then the models
discovery found for the first time, any audit warnings and a one-line resolve summary. Plain text for log files and non-terminals; a rich table
(with colour) in a terminal. The detailed lines (stats, resolve counts, audit) go to the log file."""
from __future__ import annotations

from dataclasses import dataclass, field

SCREEN_LIMIT = 40       # bullets per list on screen; the log file always gets the full list

COLUMNS = ["Brand", "Result", "Time", "Requests", "Links", "New", "Read", "Gone", "Unparsed", "Unlisted", "Audit"]
RIGHT = {"Time", "Requests", "Links", "New", "Read", "Gone", "Unparsed", "Unlisted"}


def _n(v) -> str:
    return "–" if v is None else f"{v:,}"


def _dur(sec: int | None) -> str:
    if sec is None:
        return "–"
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m{sec % 60:02d}s"


def _result(outcome: str | None) -> str:
    if not outcome:
        return "not run"
    if outcome.startswith("error"):
        return "error"
    return {"daily_cap": "daily cap", "done": "done"}.get(outcome, outcome)


def new_models(conn, since, slugs: list[str] | None = None, mens_only: bool = False) -> list[dict]:
    """Watches discovery saw for the first time since `since` (a run's start, or a date), one entry
    per model (case reference): brand, ref, title, size, lowest US price, the new variant codes, and
    whether the model itself is new or an existing model got new variants (another dial, bracelet
    or metal). Used at the end of `update` and by `watchsize new`."""
    return conn.execute(
        """SELECT b.name AS brand, r.ref, r.title, r.family, r.is_mens,
                  r.first_seen >= run.started_at AS new_model,
                  rs.case_diameter_mm::float AS d, rs.case_width_mm::float AS w, rs.case_length_mm::float AS l,
                  rs.price_usd_min::float AS price,
                  array_agg(v.variant_ref ORDER BY v.variant_ref) AS variants,
                  (SELECT count(*) FROM variant x WHERE x.reference_id = r.id) AS n_variants
           FROM (SELECT %(since)s::timestamptz AS started_at) run
           JOIN variant v ON v.first_seen >= run.started_at
                         AND v.status NOT IN ('gone', 'error')      -- retired pages aren't new watches
           JOIN reference r ON r.id = v.reference_id
           JOIN brand b ON b.id = r.brand_id
           LEFT JOIN reference_spec rs ON rs.reference_id = r.id
           WHERE (%(slugs)s::text[] IS NULL OR b.slug = ANY(%(slugs)s))
             AND (NOT %(mens)s OR r.is_mens)
           GROUP BY b.name, r.id, r.ref, r.title, r.family, r.is_mens, run.started_at,
                    rs.case_diameter_mm, rs.case_width_mm, rs.case_length_mm, rs.price_usd_min
           ORDER BY b.name, r.ref""",
        {"since": since, "slugs": slugs, "mens": mens_only},
    ).fetchall()


def _model_line(m: dict, show_variants: bool) -> str:
    title = m["title"] or f"{(m['family'] or '').replace('-', ' ').title()} (not fetched yet)".strip()
    name = title if title.lower().startswith(m["brand"].lower()) else f"{m['brand']} {title}"
    bits = [name, m["ref"]]
    if m["d"]:
        bits.append(f"{m['d']:g} mm")
    elif m["w"] and m["l"]:
        bits.append(f"{m['w']:g} × {m['l']:g} mm")
    if m["price"]:
        bits.append(f"from ${m['price']:,.0f}")
    if m["is_mens"] is False:
        bits.append("not men's")
    v = m["variants"]
    if show_variants:                         # an existing model: which variants are new
        bits.append(f"+{len(v)} variant{'s' * (len(v) > 1)}: " + ", ".join(v[:4]) + (" …" if len(v) > 4 else ""))
    elif len(v) > 1:
        bits.append(f"{len(v)} variants")
    return "• " + " · ".join(bits)


@dataclass
class RunReport:
    rows: list[dict] = field(default_factory=list)          # one per brand, keys = COLUMNS
    warnings: list[str] = field(default_factory=list)       # "Patek Philippe: ..." lines
    errors: list[str] = field(default_factory=list)
    resolved: str = ""
    added: list[str] = field(default_factory=list)          # bullets: models new in this run
    extended: list[str] = field(default_factory=list)       # bullets: existing models with new variants

    # ------------------------------------------------------------------ build
    @classmethod
    def build(cls, brands, outcomes: dict, counts: dict, requests: dict, audits: dict,
              resolved: dict | None, do_discover: bool, do_fetch: bool,
              models: list[dict] | None = None) -> "RunReport":
        rep = cls()
        for m in models or []:
            if m["new_model"]:
                rep.added.append(_model_line(m, show_variants=False))
            else:
                rep.extended.append(_model_line(m, show_variants=True))
        for b in brands:
            s, a, out = b.slug, audits.get(b.slug), outcomes.get(b.slug)
            c = lambda k: counts.get(f"{s}_{k}", 0)
            row = {
                "Brand": b.name,
                "Result": _result(out),
                "Time": _dur(counts.get(f"{s}_seconds")),
                "Requests": _n(requests.get(s, 0)),
                "Links": _n(counts.get(f"{s}_product_links")) if do_discover else "–",
                "New": _n(c("new_variants")),
                "Read": _n(c("products")) if do_fetch else "–",
                "Gone": _n(c("gone")) if do_fetch else "–",
                "Unparsed": _n(c("parse_errors")) if do_fetch else "–",
                "Unlisted": _n(a.unlisted) if a else "–",
                "Audit": ("OK" if not a.warnings else f"{len(a.warnings)} warning{'s' * (len(a.warnings) > 1)}")
                         if a else "–",
            }
            if a and a.best_before and a.links is not None and a.links != a.best_before:
                row["Links"] += f" (was {a.best_before:,})"
            rep.rows.append(row)
            if a:
                rep.warnings += [f"{b.name}: {w}" for w in a.warnings]
            if out and out.startswith("error"):
                rep.errors.append(f"{b.name}: {out[len('error: '):] or out}")
            elif out == "blocked":
                rep.errors.append(f"{b.name}: the site answered with a block page; skipped for this run")
        if resolved:
            r = resolved
            rep.resolved = (f"{r.get('references', 0):,} references: {r.get('mens', 0):,} men's, "
                            f"{r.get('not_mens', 0):,} not men's, {r.get('mens_unknown', 0):,} unknown · "
                            f"{r.get('conflict', 0):,} values in conflict")
        return rep

    # ------------------------------------------------------------------ render
    def plain(self, limit: int | None = None) -> list[str]:
        widths = {c: max(len(c), *(len(r[c]) for r in self.rows)) if self.rows else len(c) for c in COLUMNS}
        cell = lambda c, v: v.rjust(widths[c]) if c in RIGHT else v.ljust(widths[c])
        line = lambda vals: "  ".join(cell(c, v) for c, v in zip(COLUMNS, vals)).rstrip()
        out = [line(COLUMNS), line(["-" * widths[c] for c in COLUMNS])]
        out += [line([r[c] for c in COLUMNS]) for r in self.rows]
        return out + self._notes(limit)

    @staticmethod
    def _bullets(title: str, items: list[str], limit: int | None) -> list[str]:
        if not items:
            return []
        shown = items if limit is None or len(items) <= limit else items[:limit]
        more = len(items) - len(shown)
        return ["", f"{title} ({len(items):,}):"] + [f"  {x}" for x in shown] + \
               ([f"  … and {more:,} more (all of them are in the log file)"] if more else [])

    def _notes(self, limit: int | None = None) -> list[str]:
        out = self._bullets("New models", self.added, limit)
        out += self._bullets("New variants of existing models", self.extended, limit)
        if self.errors:
            out += ["", "Problems:"] + [f"  {e}" for e in self.errors]
        if self.warnings:
            out += ["", "Audit warnings (`watchsize audit --brand X --all` lists the links):"]
            out += [f"  {w}" for w in self.warnings]
        if self.resolved:
            out += ["", self.resolved]
        return out

    def rich(self, console) -> None:
        from rich import box
        from rich.table import Table

        t = Table(box=box.SIMPLE_HEAD, header_style="bold", pad_edge=False)
        for c in COLUMNS:
            t.add_column(c, justify="right" if c in RIGHT else "left", no_wrap=True)
        colour = {"done": "green", "daily cap": "yellow", "stopped": "yellow", "interrupted": "yellow"}
        for r in self.rows:
            vals = [r[c] for c in COLUMNS]
            vals[1] = f"[{colour.get(r['Result'], 'red')}]{r['Result']}[/]"
            a = r["Audit"]
            vals[-1] = "[green]OK[/]" if a == "OK" else a if a == "–" else f"[yellow]{a}[/]"
            t.add_row(*vals)
        console.print(t)
        for line in self._notes(SCREEN_LIMIT):
            item = line.strip()
            style = "red" if any(item == e for e in self.errors) else \
                    "green" if item.startswith("•") or item.startswith("… and") else \
                    "yellow" if line.startswith("  ") else "bold" if line.endswith(":") else None
            console.print(line, style=style, markup=False, highlight=False, soft_wrap=True)
