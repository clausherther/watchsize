from __future__ import annotations

import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import Config

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"


def connect(cfg: Config) -> psycopg.Connection:
    conn = psycopg.connect(cfg.db_url, row_factory=dict_row, autocommit=False)
    conn.execute("SET search_path = watchsize, public")
    return conn


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply sql/NNN_*.sql files not yet recorded in watchsize.schema_migration."""
    exists = conn.execute(
        "SELECT to_regclass('watchsize.schema_migration') IS NOT NULL AS e"
    ).fetchone()["e"]
    applied = set()
    if exists:
        applied = {r["version"] for r in conn.execute("SELECT version FROM watchsize.schema_migration")}
    done = []
    for f in sorted(SQL_DIR.glob("*.sql")):
        version = f.stem
        if version in applied:
            continue
        conn.execute(f.read_text())
        conn.execute("SET search_path = watchsize, public")
        conn.execute("INSERT INTO schema_migration (version) VALUES (%s)", (version,))
        done.append(version)
    conn.commit()
    return done


def sync_config(conn: psycopg.Connection, cfg: Config) -> None:
    """Upsert brands and in-scope models from watchsize.toml."""
    for b in cfg.brands:
        brand_id = conn.execute(
            """INSERT INTO brand (slug, name, c24_slug, c24_manufacturer_id)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name, c24_slug = EXCLUDED.c24_slug,
                   c24_manufacturer_id = EXCLUDED.c24_manufacturer_id
               RETURNING id""",
            (b.slug, b.name, b.c24_slug, b.c24_manufacturer_id),
        ).fetchone()["id"]
        conn.execute("UPDATE model SET in_scope = false WHERE brand_id = %s", (brand_id,))
        for m in b.models:
            conn.execute(
                """INSERT INTO model (brand_id, name, in_scope) VALUES (%s, %s, true)
                   ON CONFLICT (brand_id, name) DO UPDATE SET in_scope = true""",
                (brand_id, m),
            )
    conn.commit()


def brand_id(conn: psycopg.Connection, slug: str) -> int:
    return conn.execute("SELECT id FROM brand WHERE slug = %s", (slug,)).fetchone()["id"]


def start_run(conn: psycopg.Connection, command: str, args: dict) -> int:
    rid = conn.execute(
        "INSERT INTO scrape_run (command, args) VALUES (%s, %s) RETURNING id",
        (command, json.dumps(args, default=str)),
    ).fetchone()["id"]
    conn.commit()
    return rid


def finish_run(conn: psycopg.Connection, run_id: int, stop_reason: str, stats: dict) -> None:
    conn.rollback()  # discard any half-finished work from an exception
    conn.execute(
        "UPDATE scrape_run SET finished_at = now(), stop_reason = %s, stats = %s WHERE id = %s",
        (stop_reason, json.dumps(stats, default=str), run_id),
    )
    conn.commit()
