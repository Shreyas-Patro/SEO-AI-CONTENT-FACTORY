"""
Migration 001 — backfill tenant_id='alldoors' on all tenanted tables in data/alldoors.db.
Run once: python migrations/001_add_tenant_id.py
"""
import sqlite3
from pathlib import Path

DB = Path("data/alldoors.db")

TABLES = [
    "sources",
    "facts",
    "clusters",
    "articles",
    "agent_runs",
    "verification_queue",
    "fact_citations",
    "topic_queue",
]


def run():
    if not DB.exists():
        print(f"Database not found at {DB} — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    for table in TABLES:
        try:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        except Exception:
            print(f"  {table}: table not found, skipping")
            continue
        if "tenant_id" in cols:
            print(f"  {table}: tenant_id already present, skipping")
            continue
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'alldoors'"
        )
        print(f"  {table}: added tenant_id, backfilled 'alldoors'")
    conn.commit()
    conn.close()
    print("Migration 001 complete.")


if __name__ == "__main__":
    run()
