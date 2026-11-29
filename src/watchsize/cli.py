"""Command line: `watchsize <command>`. Run `watchsize -h` for the list."""
from __future__ import annotations

import argparse
import csv
import itertools
import sys
import threading
import time
import traceback

from . import audit, calibrate, db, images, pipeline, report, review, sources, ui
from .config import load_config
from .fetch import Blocked, make_fetcher
from .resolve import resolve


class Logger:
    def __init__(self, cfg, name: str):
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = cfg.log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.log"
        self.f = open(self.path, "a")
        self._lock = threading.Lock()          # brands log from parallel workers
        self.screen = None                     # LiveProgress while bars are shown

    def __call__(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._lock:
            if self.screen is not None:
                self.screen.print(line)        # above the progress bars
            else:
                print(line, flush=True)
            self.f.write(line + "\n")
            self.f.flush()

    def file(self, msg: str) -> None:
        """Log file only (detail that would clutter the screen)."""
        with self._lock:
            self.f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
            self.f.flush()

    def report(self, rep, live: bool) -> None:
        """The end-of-run table: rich in a terminal, plain text otherwise; always plain in the file."""
        lines = rep.plain()
        with self._lock:
            if live:
                from rich.console import Console
                print()
                rep.rich(Console())
            else:
                print("\n".join([""] + rep.plain(report.SCREEN_LIMIT)), flush=True)
            self.f.write("\n".join([""] + lines + [""]) + "\n")
            self.f.flush()


def _brands(cfg, args):
    return [cfg.brand(args.brand)] if getattr(args, "brand", None) else cfg.enabled_brands()


def _cutoffs(cfg):
    """Per-brand rules for resolve: men's cut-offs, women's collections, type collections."""
    return {b.slug: (b.mens_min_diameter_mm, b.mens_min_length_mm, b.womens_families,
                     b.type_families, b.not_type_families) for b in cfg.brands}


def _network_run(cfg, conn, name: str, args, do_discover: bool, do_fetch: bool) -> int:
    """Run the brands (in parallel unless --sequential) and always record how the run ended."""
    log = Logger(cfg, name)
    run_id = db.start_run(conn, name, vars(args))
    stats = pipeline.Stats()
    brands = _brands(cfg, args)
    limit = getattr(args, "limit", None)
    parallel = not getattr(args, "sequential", False) and cfg.fetch.get("parallel_brands", True)
    reason, code = "done", 0
    outcomes: dict = {}
    every = float(cfg.fetch.get("progress_every_s", 30))
    try:
        cap = int(cfg.fetch.get("daily_page_cap", 600))
        used = {r["slug"]: r["n"] for r in conn.execute(
            """SELECT b.slug, count(f.id) AS n FROM brand b
               LEFT JOIN page_fetch f ON f.brand_id = b.id AND f.fetched_at >= date_trunc('day', now())
               GROUP BY b.slug""")}
        log(f"run {run_id}: {', '.join(b.slug for b in brands)} "
            f"({'in parallel, one worker per site' if parallel else 'one after another'}); "
            f"daily cap {cap} requests per brand, left today: "
            + ", ".join(f"{b.slug} {max(0, cap - used.get(b.slug, 0))}" for b in brands))
        live = ui.use_live(getattr(args, "plain", False))
        progress = ui.LiveProgress(brands) if live else None
        try:
            if progress:
                progress.__enter__()
                log.screen = progress
            if parallel:
                outcomes = pipeline.run_parallel(cfg, brands, run_id, stats, log, do_discover, do_fetch, limit,
                                                 progress_every_s=every, progress=progress)
            else:
                outcomes = {}
                for b in brands:
                    outcomes.update(pipeline.run_parallel(cfg, [b], run_id, stats, log, do_discover, do_fetch,
                                                          limit, progress_every_s=every, progress=progress))
        finally:
            if progress:
                log.screen = None
                progress.__exit__(None, None, None)
        bad = {k: v for k, v in outcomes.items() if v != "done"}
        if bad:
            reason = "; ".join(f"{k}: {v}" for k, v in bad.items())
            if any(v.startswith("error") for v in bad.values()):
                code = 1
            if any(v == "daily_cap" for v in bad.values()):
                log("daily request cap reached. Run again tomorrow to continue where it left off.")
    except KeyboardInterrupt:
        reason, code = "interrupted", 130
        log("interrupted")
    except Exception as e:
        reason, code = f"error: {e}", 1
        log(traceback.format_exc())
    finally:
        db.finish_run(conn, run_id, reason, stats.counts)
    log("resolving...")
    resolved = resolve(conn, _cutoffs(cfg))
    log.file(f"resolved: {resolved}")
    audits = {}
    if do_discover and reason != "interrupted":
        done = [b.slug for b in brands if outcomes.get(b.slug) == "done"]
        audits = {a.slug: a for a in audit.run_audit(cfg, conn, done, log.file)}
    log.file(f"stats: {stats.counts}")
    requests = {r["slug"]: r["n"] for r in conn.execute(
        """SELECT b.slug, count(*) AS n FROM page_fetch f JOIN brand b ON b.id = f.brand_id
           WHERE f.run_id = %s GROUP BY b.slug""", (run_id,))}
    if reason == "interrupted":
        outcomes = {b.slug: outcomes.get(b.slug) or "interrupted" for b in brands}
    started = conn.execute("SELECT started_at FROM scrape_run WHERE id = %s", (run_id,)).fetchone()["started_at"]
    models = report.new_models(conn, started, [b.slug for b in brands]) if do_discover else []
    rep = report.RunReport.build(brands, outcomes, stats.counts, requests, audits, resolved,
                                 do_discover, do_fetch, models)
    log.report(rep, ui.use_live(getattr(args, "plain", False)))
    log(f"run ended: {reason} · log: {log.path}")
    return code


# ---------------------------------------------------------------- commands

def cmd_init(cfg, conn, args):
    if args.reset:
        exists = conn.execute("SELECT to_regnamespace('watchsize') IS NOT NULL AS e").fetchone()["e"]
        if exists:
            ans = input("This DROPS the watchsize schema and everything in it. Type 'yes' to continue: ")
            if ans.strip().lower() != "yes":
                print("cancelled")
                return 1
            conn.execute("DROP SCHEMA watchsize CASCADE")
            conn.commit()
            conn.execute("SET search_path = watchsize, public")
    applied = db.migrate(conn)
    db.sync_config(conn, cfg)
    print(f"migrations applied: {applied or 'none (up to date)'}; brands synced: "
          f"{', '.join(b.slug for b in cfg.brands)}")


def cmd_probe(cfg, conn, args):
    """Per brand: robots.txt, the discovery start page, and one product page."""
    run_id = db.start_run(conn, "probe", vars(args))
    results = {}
    with make_fetcher(cfg, conn, run_id, print) as fx:
        fx.min_delay, fx.max_delay = 2, 4
        for b in _brands(cfg, args):
            src = sources.get(b.slug)
            fx.for_brand(b.slug)
            try:
                start = src.start_urls()[0]
                page = fx.get(start, "sitemap" if start.endswith(".xml") else "listing")
                if page is None:
                    results[b.slug] = "start page disallowed by robots.txt"
                    continue
                listing = src.parse_listing(page.final_url or start, page.html)
                links = listing.products
                if not links and listing.pages:
                    page2 = fx.get(listing.pages[0], "listing")
                    links = src.parse_listing(listing.pages[0], page2.html).products if page2 else []
                if not links:
                    results[b.slug] = f"start page OK (HTTP {page.status}) but no product links found"
                    continue
                pp = fx.get(links[0].url, "product")
                prod = src.parse_product(links[0].url, pp.html) if pp and pp.outcome == "ok" else None
                if prod is None:
                    results[b.slug] = f"{len(links)} product links; product page did not parse ({links[0].url})"
                else:
                    vals = ", ".join(f"{k}={v[0] if v[0] is not None else v[1]}" for k, v in list(prod.specs.items())[:6])
                    results[b.slug] = f"OK  {len(links)} product links; {prod.variant_ref}: {vals}"
            except Blocked as e:
                results[b.slug] = f"BLOCKED: {e}"
            except Exception as e:
                results[b.slug] = f"ERROR: {e}"
    db.finish_run(conn, run_id, "done", results)
    print()
    for k, v in results.items():
        print(f"  {k:<9} {v}")
    return 0 if all(v.startswith("OK") for v in results.values()) else 2


def cmd_discover(cfg, conn, args):
    return _network_run(cfg, conn, "discover", args, do_discover=True, do_fetch=False)


def cmd_fetch(cfg, conn, args):
    return _network_run(cfg, conn, "fetch", args, do_discover=False, do_fetch=True)


def cmd_audit(cfg, conn, args):
    """Discovery audit from the cache and the run history (no network)."""
    audits = audit.run_audit(cfg, conn, [b.slug for b in _brands(cfg, args)])
    if args.all:
        for a in audits:
            for u in a.unmatched:
                print(f"  [{a.slug}] {u}")
    return 1 if any(a.warnings for a in audits) else 0


def cmd_update(cfg, conn, args):
    """Everything a scheduled run needs: discover new watches, fetch them, resolve."""
    return _network_run(cfg, conn, "update", args, do_discover=True, do_fetch=True)


def cmd_new(cfg, conn, args):
    """Models discovery found for the first time: by default in the latest update (or discover)."""
    import datetime as dt
    slugs = [args.brand] if args.brand else None
    if args.days is not None:
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
        what = f"in the last {args.days:g} day{'s' * (args.days != 1)}"
    elif args.since:
        since = dt.datetime.fromisoformat(args.since).astimezone()
        what = f"since {since:%a %b %-d, %Y}"
    else:
        run = conn.execute(
            """SELECT id, command, started_at FROM scrape_run WHERE command IN ('update', 'discover')
               ORDER BY started_at DESC LIMIT 1""").fetchone()
        if not run:
            print("No update has run yet.")
            return 0
        since = run["started_at"]
        what = f"in the latest {run['command']} (run {run['id']}, {since.astimezone():%a %b %-d %H:%M})"
    rep = report.RunReport.build([], {}, {}, {}, {}, None, True, False,
                                 report.new_models(conn, since, slugs, args.mens))
    scope = (f"{cfg.brand(args.brand).name} " if args.brand else "") + ("men's " if args.mens else "")
    if not rep.added and not rep.extended:
        print(f"No new {scope}models {what}." + ("" if args.days or args.since else
              " `watchsize new --days 30` looks further back."))
        return 0
    print(f"New {scope}watches {what}:")
    for line in rep._notes():
        print(line)
    print("\n`watchsize show <ref>` has everything about one model.")
    return 0


def cmd_reparse(cfg, conn, args):
    stats = pipeline.Stats()
    for b in _brands(cfg, args):
        pipeline.reparse(cfg, conn, b, stats)
    print(stats.counts)
    print("resolved:", resolve(conn, _cutoffs(cfg)))


def cmd_images(cfg, conn, args):
    """Download the main front shot of each variant that doesn't have its file yet."""
    log = Logger(cfg, "images")
    run_id = db.start_run(conn, "images", vars(args))
    slugs = [b.slug for b in _brands(cfg, args)]
    reason, code, counts = "done", 0, {}
    try:
        rows = images.to_download(conn, slugs, args.mens)
        with images.ImageDownloader(cfg, conn, log) as dl:
            counts = dl.run(rows, args.limit)
        stopped = [s for s, c in counts.items() if c.get("stopped")]
        if stopped:
            reason = "stopped: " + ", ".join(stopped)
    except KeyboardInterrupt:
        reason, code = "interrupted", 130
        log("interrupted")
    except Exception as e:
        reason, code = f"error: {e}", 1
        log(traceback.format_exc())
    finally:
        db.finish_run(conn, run_id, reason, counts)
    for slug, c in counts.items():
        log(f"[{slug}] " + ", ".join(f"{k} {v}" for k, v in c.items() if k not in ("stopped", "capped")))
    if any(c.get("ok") for c in counts.values()):
        log("calibrating the new front shots...")
        for slug, c in calibrate.calibrate(cfg, conn, slugs, log=log).items():
            log(f"[{slug}] calibrated: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    log(f"files in {cfg.images_dir}; run ended: {reason}")
    log(f"log: {log.path}")
    return code


def cmd_calibrate(cfg, conn, args):
    """Measure the case in each downloaded front shot: its scale in px per mm."""
    counts = calibrate.calibrate(cfg, conn, [b.slug for b in _brands(cfg, args)], redo=args.redo)
    for slug, c in counts.items():
        print(f"[{slug}] " + ", ".join(f"{k} {v}" for k, v in c.items()))
    if not counts:
        print("nothing to calibrate (--redo measures everything again)")


def cmd_compare(cfg, conn, args):
    """Local page comparing two watches at true scale."""
    from . import compare
    conn.close()                         # the server opens its own connection per request
    compare.serve(cfg, args.port, open_browser=not args.no_browser)


def cmd_resolve(cfg, conn, args):
    print("resolved:", resolve(conn, _cutoffs(cfg)))


def cmd_status(cfg, conn, args):
    rows = conn.execute(
        """SELECT b.name,
                  count(DISTINCT r.id)                                   AS refs,
                  count(DISTINCT r.id) FILTER (WHERE r.is_mens)          AS mens,
                  count(v.id)                                            AS variants,
                  count(v.id) FILTER (WHERE v.status = 'fetched')        AS fetched,
                  count(v.id) FILTER (WHERE v.status = 'new')            AS pending,
                  count(v.id) FILTER (WHERE v.status = 'skipped')        AS skipped,
                  count(v.id) FILTER (WHERE v.status IN ('error','gone')) AS problems
           FROM brand b LEFT JOIN reference r ON r.brand_id = b.id
           LEFT JOIN variant v ON v.reference_id = r.id
           GROUP BY b.name ORDER BY b.name"""
    ).fetchall()
    print(f"{'brand':<18}{'refs':>6}{'mens':>6}{'pages':>7}{'fetched':>9}{'pending':>9}{'skipped':>9}{'problems':>10}")
    for r in rows:
        print(f"{r['name']:<18}{r['refs']:>6}{r['mens']:>6}{r['variants']:>7}{r['fetched']:>9}"
              f"{r['pending']:>9}{r['skipped']:>9}{r['problems']:>10}")
    print("\nmen's references with a value, by attribute:")
    cov = conn.execute(
        """SELECT b.name AS brand, a.label, a.sort,
                  count(*) FILTER (WHERE e.status IN ('official','override','conflict')) AS have,
                  count(*) AS total
           FROM reference r JOIN brand b ON b.id = r.brand_id CROSS JOIN attribute a
           LEFT JOIN reference_attribute_effective e ON e.reference_id = r.id AND e.attribute = a.name
           WHERE r.is_mens AND a.level = 'reference' GROUP BY b.name, a.label, a.sort ORDER BY a.sort, b.name"""
    ).fetchall()
    for label, grp in itertools.groupby(cov, key=lambda r: r["label"]):
        print(f"  {label:<17}", "  ".join(f"{r['brand']} {r['have']}/{r['total']}" for r in grp))
    print("\nmen's variant pages fetched, with a value:")
    vcov = conn.execute(
        """SELECT brand, count(*) AS total, count(price) AS price, count(strap_type) AS strap,
                  count(clasp_type) AS clasp, count(dial) AS dial
           FROM mens_variant_spec WHERE status = 'fetched' GROUP BY brand ORDER BY brand"""
    ).fetchall()
    for r in vcov:
        print(f"  {r['brand']:<17} {r['total']:>4} pages   price {r['price']}  strap {r['strap']}"
              f"  clasp {r['clasp']}  dial {r['dial']}")
    priced = conn.execute(
        "SELECT count(*) AS n FROM mens_variant_spec WHERE price IS NOT NULL AND status <> 'fetched'").fetchone()["n"]
    if priced:
        print(f"  (+ {priced} variants priced from a sibling's page without being fetched)")
    print("\nmen's references by type (rules + manual; `watchsize type REF` shows why):")
    from .types import TYPES
    trows = conn.execute(
        """SELECT b.name, count(DISTINCT r.id) AS refs,
                  count(DISTINCT r.id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM reference_type x WHERE x.reference_id = r.id)) AS none,
                  """ + ", ".join(f"count(DISTINCT t.reference_id) FILTER (WHERE t.type = '{t}') AS {t}" for t in TYPES) + """
           FROM reference r JOIN brand b ON b.id = r.brand_id LEFT JOIN reference_type t ON t.reference_id = r.id
           WHERE r.is_mens GROUP BY b.name ORDER BY b.name"""
    ).fetchall()
    print(f"  {'':<20}" + "".join(f"{t:>12}" for t in TYPES) + f"{'no type':>9}")
    for r in trows:
        print(f"  {r['name']:<20}" + "".join(f"{r[t]:>12}" for t in TYPES) + f"{r['none']:>9}")
    print("\nimages (variants with a front shot link / downloaded / failed):")
    for r in conn.execute(
        """SELECT b.name, count(f.variant_id) AS linked, count(f.path) AS files,
                  count(*) FILTER (WHERE f.path IS NULL AND i.error IS NOT NULL) AS failed,
                  count(DISTINCT v.id) AS variants
           FROM brand b JOIN variant v ON v.brand_id = b.id AND v.status = 'fetched'
           LEFT JOIN variant_front_image f ON f.variant_id = v.id
           LEFT JOIN variant_image i ON i.id = f.image_id
           GROUP BY b.name ORDER BY b.name"""
    ):
        print(f"  {r['name']:<17} {r['linked']:>4}/{r['variants']:<4} {r['files']:>5} {r['failed']:>5}")
    today = conn.execute(
        """SELECT b.slug, count(*) AS n FROM page_fetch f JOIN brand b ON b.id = f.brand_id
           WHERE f.fetched_at >= date_trunc('day', now()) GROUP BY b.slug ORDER BY b.slug"""
    ).fetchall()
    cap = int(cfg.fetch.get("daily_page_cap", 600))
    print(f"\nrequests today (cap {cap} per brand): "
          + (", ".join(f"{r['slug']} {r['n']}" for r in today) or "none"))
    print("recent runs:")
    for r in conn.execute("SELECT * FROM scrape_run ORDER BY id DESC LIMIT 5"):
        print(f"  #{r['id']} {r['command']:<9} {r['started_at']:%Y-%m-%d %H:%M}  {r['stop_reason'] or 'running?'}")


def _rid(cfg, conn, args):
    brands = [cfg.brand(args.brand)] if args.brand else cfg.brands
    for b in brands:
        rid = review.ref_id(conn, pipeline.brand_id(conn, b.slug), args.ref)
        if rid is not None:
            return rid
    raise SystemExit(f"unknown reference {args.ref}" + ("" if args.brand else " (try --brand)"))


def cmd_show(cfg, conn, args):
    print(review.show(conn, _rid(cfg, conn, args)))


def cmd_set(cfg, conn, args):
    rid = _rid(cfg, conn, args)
    review.set_override(conn, rid, args.attribute, args.value, args.note)
    if args.attribute in ("case_diameter_mm", "case_length_mm"):
        resolve(conn, _cutoffs(cfg), [rid])
    print(review.show(conn, rid))


def cmd_unset(cfg, conn, args):
    rid = _rid(cfg, conn, args)
    review.set_override(conn, rid, args.attribute, None, None)
    print(review.show(conn, rid))


def cmd_type(cfg, conn, args):
    """Show a reference's types, or decide them by hand: dive (add), no-dress (keep off), --reset."""
    rid = _rid(cfg, conn, args)
    if args.changes or args.reset:
        review.set_types(conn, rid, args.changes, args.note, args.reset)
        resolve(conn, _cutoffs(cfg), [rid])
    print(f"types of {args.ref}:")
    print(review.show_types(conn, rid))


def cmd_review(cfg, conn, args):
    ids = [pipeline.brand_id(conn, b.slug) for b in _brands(cfg, args)]
    attrs = args.attributes.split(",") if args.attributes else None
    review.interactive(conn, ids, args.mode, attrs)


def cmd_export(cfg, conn, args):
    if args.variants:
        view = "variant_spec" if args.all else "mens_variant_spec"
        rows = conn.execute(
            f"""SELECT s.*, f.url AS front_image_url, f.path AS front_image_path
                FROM {view} s LEFT JOIN variant_front_image f ON f.variant_id = s.variant_id
                ORDER BY brand, family, ref, variant_ref"""
        ).fetchall()
    else:
        view = "reference_spec" if args.all else "mens_spec"
        rows = conn.execute(f"SELECT * FROM {view} ORDER BY brand, family, ref").fetchall()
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
    p = argparse.ArgumentParser(prog="watchsize", description="Watch specs from official brand websites.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        sp.add_argument("--brand", help="one brand slug (rolex, omega, tudor, longines); default: all")
        return sp

    sp = add("init", cmd_init, "create/upgrade the watchsize schema and sync brands from watchsize.toml")
    sp.add_argument("--reset", action="store_true", help="drop the watchsize schema first (asks to confirm)")
    add("probe", cmd_probe, "a few requests per brand to check each site answers and parses")
    sp = add("audit", cmd_audit, "check the latest discovery for signs a site changed (offline)")
    sp.add_argument("--all", action="store_true", help="list every unmatched link, not just examples")
    sp = add("discover", cmd_discover, "list every product page from sitemaps / catalog pages")
    sp.add_argument("--sequential", action="store_true", help="one brand after another instead of in parallel")
    sp.add_argument("--plain", action="store_true", help="plain log lines instead of live progress bars")
    sp = add("fetch", cmd_fetch, "fetch product pages not yet fetched (one per reference by default)")
    sp.add_argument("--limit", type=int, help="max product pages per brand this run")
    sp.add_argument("--sequential", action="store_true", help="one brand after another instead of in parallel")
    sp.add_argument("--plain", action="store_true", help="plain log lines instead of live progress bars")
    sp = add("update", cmd_update, "discover + fetch + resolve (for the scheduled job)")
    sp.add_argument("--limit", type=int, help="max product pages per brand this run")
    sp.add_argument("--sequential", action="store_true", help="one brand after another instead of in parallel")
    sp.add_argument("--plain", action="store_true", help="plain log lines instead of live progress bars")
    sp = add("new", cmd_new, "models found for the first time: by default in the latest update")
    sp.add_argument("--days", type=float, help="everything first seen in the last N days instead")
    sp.add_argument("--since", help="everything first seen since this date (YYYY-MM-DD) instead")
    sp.add_argument("--mens", action="store_true", help="men's models only")
    add("reparse", cmd_reparse, "re-run parsers over cached pages (no network), then resolve")
    sp = add("images", cmd_images, "download each variant's main front shot (links come from fetched pages)")
    sp.add_argument("--limit", type=int, help="max images per brand this run")
    sp.add_argument("--mens", action="store_true", help="men's references only")
    sp = add("calibrate", cmd_calibrate, "measure each downloaded front shot's scale (px per mm)")
    sp.add_argument("--redo", action="store_true", help="measure every front shot again (e.g. after a diameter fix)")
    sp = add("compare", cmd_compare, "local page comparing two watches at true scale (http://127.0.0.1:8765)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    add("resolve", cmd_resolve, "recompute values and the men's flag from stored observations")
    add("status", cmd_status, "counts per brand, coverage per attribute, recent runs")
    sp = add("show", cmd_show, "everything about one reference (case ref or full variant code)")
    sp.add_argument("ref")
    sp = add("set", cmd_set, "manually set a value (wins over scraped data)")
    sp.add_argument("ref")
    sp.add_argument("attribute")
    sp.add_argument("value")
    sp.add_argument("--note", help="where the value came from")
    sp = add("unset", cmd_unset, "remove a manual value")
    sp.add_argument("ref")
    sp.add_argument("attribute")
    sp = add("type", cmd_type, "show or set a reference's types: `type 126610LN`, `type 126610LN dive no-dress`")
    sp.add_argument("ref")
    sp.add_argument("changes", nargs="*", help="dive / chronograph / gmt / pilot / dress to add; no-<type> to keep one off")
    sp.add_argument("--note", help="why (shown with the type)")
    sp.add_argument("--reset", action="store_true", help="drop the manual decisions; rules only")
    sp = add("review", cmd_review, "fill in missing values or settle conflicts interactively")
    sp.add_argument("--mode", choices=["missing", "conflicts"], default="missing")
    sp.add_argument("--attributes", help="comma-separated, e.g. thickness_mm,lug_width_mm")
    sp = add("export", cmd_export, "CSV of men's references (--all for everything)")
    sp.add_argument("--out", help="file path (default: stdout)")
    sp.add_argument("--all", action="store_true", help="include non-men's references")
    sp.add_argument("--variants", action="store_true",
                    help="one row per variant (bracelet, clasp, dial, price) instead of per reference")

    args = p.parse_args(argv)
    cfg = load_config()
    conn = db.connect(cfg)
    try:
        return args.fn(cfg, conn, args) or 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
