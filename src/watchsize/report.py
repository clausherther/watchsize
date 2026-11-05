"""End-of-run summary for `update` / `discover` / `fetch`: one table row per brand, then any audit
warnings and a one-line resolve summary. Plain text for log files and non-terminals; a rich table
(with colour) in a terminal. The detailed lines (stats, resolve counts, audit) go to the log file."""
from __future__ import annotations

from dataclasses import dataclass, field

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


@dataclass
class RunReport:
    rows: list[dict] = field(default_factory=list)          # one per brand, keys = COLUMNS
    warnings: list[str] = field(default_factory=list)       # "Patek Philippe: ..." lines
    errors: list[str] = field(default_factory=list)
    resolved: str = ""

    # ------------------------------------------------------------------ build
    @classmethod
    def build(cls, brands, outcomes: dict, counts: dict, requests: dict, audits: dict,
              resolved: dict | None, do_discover: bool, do_fetch: bool) -> "RunReport":
        rep = cls()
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
    def plain(self) -> list[str]:
        widths = {c: max(len(c), *(len(r[c]) for r in self.rows)) if self.rows else len(c) for c in COLUMNS}
        cell = lambda c, v: v.rjust(widths[c]) if c in RIGHT else v.ljust(widths[c])
        line = lambda vals: "  ".join(cell(c, v) for c, v in zip(COLUMNS, vals)).rstrip()
        out = [line(COLUMNS), line(["-" * widths[c] for c in COLUMNS])]
        out += [line([r[c] for c in COLUMNS]) for r in self.rows]
        return out + self._notes()

    def _notes(self) -> list[str]:
        out = []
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
        for line in self._notes():
            style = "red" if line.startswith("  ") and any(line.strip() == e for e in self.errors) else \
                    "yellow" if line.startswith("  ") else None
            console.print(line, style=style, markup=False, highlight=False, soft_wrap=True)
