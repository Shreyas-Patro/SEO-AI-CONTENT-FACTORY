"""
Backfill tenant_id='alldoors' in data/link_engine.db.
Run once: python link_engine/db/migrate_tenant.py
"""
import sqlite3
from pathlib import Path

DB = Path("link_engine.db")


def run():
    if not DB.exists():
        print(f"{DB} not found — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    for table in ["articles", "runs", "errors"]:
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
    print("Link engine migration complete.")


if __name__ == "__main__":
    run()
