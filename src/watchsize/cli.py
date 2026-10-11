"""Command line: `watchsize <command>`. Run `watchsize -h` for the list."""
from __future__ import annotations

import argparse
import csv
import itertools
import sys
import time
import traceback

from . import db, pipeline, review
from .config import load_config
from .fetch import Blocked, DailyCapReached, make_fetcher
from .resolve import resolve


class Logger:
    def __init__(self, cfg, name: str):
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = cfg.log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.log"
        self.f = open(self.path, "a")

    def __call__(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()


def _brands(cfg, args):
    return [cfg.brand(args.brand)] if getattr(args, "brand", None) else cfg.brands


def _network_run(cfg, conn, name: str, args, body) -> int:
    """Open the browser, run body(fetcher, stats, log), and always record how the run ended."""
    log = Logger(cfg, name)
    run_id = db.start_run(conn, name, vars(args))
    stats = pipeline.Stats()
    reason, code = "done", 0
    try:
        with make_fetcher(cfg, conn, run_id, log) as fx:
            log(f"run {run_id}: {fx.remaining_today()} requests left in today's budget")
            body(fx, stats, log)
    except Blocked as e:
        reason, code = "challenge", 2
        log(f"STOPPED: {e}. Leave it alone for a few hours (or until tomorrow) before running again.")
    except DailyCapReached as e:
        reason = "daily_cap"
        log(f"stopped: {e}")
    except KeyboardInterrupt:
        reason, code = "interrupted", 130
        log("interrupted")
    except Exception as e:
        reason, code = f"error: {e}", 1
        log(traceback.format_exc())
    finally:
        db.finish_run(conn, run_id, reason, stats.counts)
    if reason in ("done", "daily_cap", "interrupted"):
        log("resolving...")
        log(f"resolved: {resolve(conn)}")
    log(f"stats: {stats.counts}")
    log(f"log: {log.path}")
    return code


# ---------------------------------------------------------------- commands

def cmd_probe(cfg, conn, args):
    """Three requests to see whether Chrono24 answers this machine with the configured backend."""
    run_id = db.start_run(conn, "probe", vars(args))
    backend = cfg.fetch.get("backend", "http")
    print(f"backend: {backend}")
    reason = "done"
    try:
        with make_fetcher(cfg, conn, run_id, print) as fx:
            print("  home page            OK")
            fx.min_delay, fx.max_delay = 3, 6
            pg = fx.get("/rolex/ref-126300.htm", "catalog")
            ok = "Reference number" in pg.html
            print(f"  reference page       HTTP {pg.status}, spec table {'found' if ok else 'MISSING'}")
            pg = fx.get(pipeline._search_url(cfg.brands[0], query="126300", pageSize=60), "search")
            n = len(pipeline.parse_search(pg.html, cfg.brands[0].c24_slug).hits)
            print(f"  search page          HTTP {pg.status}, {n} listings found")
        print("Looks good: the scraper can run with this backend.")
    except Blocked as e:
        reason = "challenge"
        print(f"  BLOCKED: {e}")
        print("Chrono24 refused this client. Set  backend = \"browser\"  in watchsize.toml "
              "(and pip install -e '.[browser]'), or wait and retry later.")
    except Exception as e:
        reason = f"error: {e}"
        print(f"  ERROR: {e}")
    finally:
        db.finish_run(conn, run_id, reason, {})
    return 0 if reason == "done" else 2


def cmd_init(cfg, conn, args):
    applied = db.migrate(conn)
    db.sync_config(conn, cfg)
    print(f"migrations applied: {applied or 'none (up to date)'}; brands/models synced from watchsize.toml")


def cmd_discover(cfg, conn, args):
    def body(fx, stats, log):
        for b in _brands(cfg, args):
            pipeline.discover(cfg, conn, fx, b, stats, log, pages=args.pages, max_checks=args.checks,
                              seeds=not args.no_seeds)
    return _network_run(cfg, conn, "discover", args, body)


def cmd_sample(cfg, conn, args):
    only = [r.strip().upper() for r in args.refs.split(",")] if args.refs else None

    def body(fx, stats, log):
        for b in _brands(cfg, args):
            pipeline.sample(cfg, conn, fx, b, stats, log, only=only, max_refs=args.max_refs)
    return _network_run(cfg, conn, "sample", args, body)


def cmd_update(cfg, conn, args):
    """Everything a scheduled run needs: discover new refs, then sample what's under-covered."""
    def body(fx, stats, log):
        for b in _brands(cfg, args):
            pipeline.discover(cfg, conn, fx, b, stats, log)
            pipeline.sample(cfg, conn, fx, b, stats, log)
    return _network_run(cfg, conn, "update", args, body)


def cmd_reparse(cfg, conn, args):
    stats = pipeline.Stats()
    for b in _brands(cfg, args):
        pipeline.reparse_catalog(cfg, conn, b, stats)
        pipeline.reparse_listings(cfg, conn, b, stats)
    print(stats.counts)
    print("resolved:", resolve(conn))


def cmd_resolve(cfg, conn, args):
    print("resolved:", resolve(conn))


def cmd_status(cfg, conn, args):
    q = lambda sql, *p: conn.execute(sql, p).fetchone()
    print("references:", q("SELECT count(*) AS n FROM reference")["n"],
          "| aliases:", q("SELECT count(*) AS n FROM reference_alias")["n"],
          "| pending candidates:", q("SELECT count(*) AS n FROM ref_candidate WHERE status='pending'")["n"])
    print("listings fetched:", q("SELECT count(*) AS n FROM listing WHERE status='fetched'")["n"],
          "| dealers:", q("SELECT count(*) AS n FROM dealer")["n"],
          "| requests today:", q("SELECT count(*) AS n FROM page_fetch WHERE fetched_at >= date_trunc('day', now())")["n"])
    print("\nstatus by attribute:")
    rows = conn.execute(
        """SELECT a.label, ra.status, count(*) AS n FROM reference_attribute ra
           JOIN attribute a ON a.name = ra.attribute GROUP BY a.sort, a.label, ra.status ORDER BY a.sort, ra.status"""
    ).fetchall()
    for label, grp in itertools.groupby(rows, key=lambda r: r["label"]):
        print(f"  {label:<17}", "  ".join(f"{r['status']}={r['n']}" for r in grp))
    last = conn.execute("SELECT * FROM scrape_run ORDER BY id DESC LIMIT 5").fetchall()
    print("\nrecent runs:")
    for r in last:
        print(f"  #{r['id']} {r['command']:<9} {r['started_at']:%Y-%m-%d %H:%M}  {r['stop_reason'] or 'running?'}  {r['stats'] or ''}")


def _rid(cfg, conn, args):
    b = cfg.brand(args.brand or cfg.brands[0].slug)
    rid = review.ref_id(conn, db.brand_id(conn, b.slug), args.ref)
    if rid is None:
        raise SystemExit(f"unknown reference {args.ref}")
    return rid


def cmd_show(cfg, conn, args):
    print(review.show(conn, _rid(cfg, conn, args)))


def cmd_set(cfg, conn, args):
    rid = _rid(cfg, conn, args)
    review.set_override(conn, rid, args.attribute, args.value, args.note)
    print(review.show(conn, rid))


def cmd_unset(cfg, conn, args):
    rid = _rid(cfg, conn, args)
    review.set_override(conn, rid, args.attribute, None, None)
    print(review.show(conn, rid))


def cmd_review(cfg, conn, args):
    b = cfg.brand(args.brand or cfg.brands[0].slug)
    statuses = args.status.split(",")
    attrs = args.attributes.split(",") if args.attributes else None
    review.interactive(conn, db.brand_id(conn, b.slug), statuses, attrs)


def cmd_export(cfg, conn, args):
    rows = conn.execute("SELECT * FROM reference_spec ORDER BY brand, model, ref").fetchall()
    out = open(args.out, "w", newline="") if args.out else sys.stdout
    if rows:
        w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    if args.out:
        out.close()
        print(f"wrote {len(rows)} rows to {args.out}")


# ---------------------------------------------------------------- entry point

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="watchsize", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        sp.add_argument("--brand", help="brand slug from watchsize.toml (default: all / first)")
        return sp

    add("probe", cmd_probe, "3 requests to check Chrono24 answers this machine (run this first)")
    add("init", cmd_init, "create/upgrade the watchsize schema and sync brands/models from config")
    sp = add("discover", cmd_discover, "find reference numbers (seed pages, newest search results, catalog checks)")
    sp.add_argument("--pages", type=int, help="newest search pages per model (default from config)")
    sp.add_argument("--checks", type=int, help="max catalog lookups of unknown refs (default from config)")
    sp.add_argument("--no-seeds", action="store_true", help="skip the model seed pages")
    sp = add("sample", cmd_sample, "fetch US dealer listings for under-covered references")
    sp.add_argument("--refs", help="comma-separated refs to sample (default: all that need it)")
    sp.add_argument("--max-refs", type=int, help="stop after this many references")
    add("update", cmd_update, "discover + sample + resolve (for the scheduled job)")
    add("reparse", cmd_reparse, "re-run parsers over cached HTML (no network), then resolve")
    add("resolve", cmd_resolve, "recompute resolved values from observations")
    add("status", cmd_status, "counts, coverage by attribute, recent runs")
    sp = add("show", cmd_show, "all attributes for one reference")
    sp.add_argument("ref")
    sp = add("set", cmd_set, "manually set a value (wins over scraped data)")
    sp.add_argument("ref")
    sp.add_argument("attribute")
    sp.add_argument("value")
    sp.add_argument("--note", help="where the value came from")
    sp = add("unset", cmd_unset, "remove a manual value")
    sp.add_argument("ref")
    sp.add_argument("attribute")
    sp = add("review", cmd_review, "walk through disputed values interactively")
    sp.add_argument("--status", default="disputed", help="comma-separated, e.g. disputed,single")
    sp.add_argument("--attributes", help="comma-separated attribute names to limit to")
    sp = add("export", cmd_export, "write the reference_spec view as CSV")
    sp.add_argument("--out", help="file path (default: stdout)")

    args = p.parse_args(argv)
    cfg = load_config()
    conn = db.connect(cfg)
    try:
        return args.fn(cfg, conn, args) or 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
