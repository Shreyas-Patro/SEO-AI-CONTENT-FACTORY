"""
Migration 002 — add seo_compliance_score, engagement_score, blocked_reasons
columns to the articles table in data/alldoors.db and data/link_engine_vault.db
(tenant DBs use the same base schema; run against each tenant's DB path from
config.yaml if more than 'alldoors' exists).
Run once: python migrations/002_add_quality_gate_columns.py
"""
import sqlite3
from pathlib import Path

DB = Path("data/alldoors.db")

NEW_COLUMNS = [
    ("seo_compliance_score", "REAL DEFAULT NULL"),
    ("engagement_score", "REAL DEFAULT NULL"),
    ("blocked_reasons", "TEXT DEFAULT NULL"),
]


def run():
    if not DB.exists():
        print(f"Database not found at {DB} — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(articles)").fetchall()]
    for col_name, col_def in NEW_COLUMNS:
        if col_name in cols:
            print(f"  articles.{col_name}: already present, skipping")
            continue
        conn.execute(f"ALTER TABLE articles ADD COLUMN {col_name} {col_def}")
        print(f"  articles.{col_name}: added")
    conn.commit()
    conn.close()
    print("Migration 002 complete.")


if __name__ == "__main__":
    run()
