"""
SQLite operations — central database for AllDoors AI Engine.

KEY FIX in this version (round 3):
- Bug: 'database is locked' errors cascading through all subsequent inserts
- Root cause: when an INSERT raised (e.g. UNIQUE constraint), the connection
  was never closed because there was no try/finally. On Windows, the leaked
  handle blocked all subsequent writes for ~10 seconds (busy_timeout).
- Fix: every CRUD function now wraps DB ops in try/finally to guarantee close().
- Also added: create_article_with_unique_slug() that auto-suffixes duplicates
  ("my-slug" -> "my-slug-2" -> "my-slug-3") instead of crashing.
"""

import sqlite3
import json
import uuid
import os
import hashlib
from contextlib import contextmanager
from datetime import datetime
from config_loader import get_path

DB_PATH = get_path("database")


def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db_conn():
    """
    Context-manager wrapper that GUARANTEES the connection is closed,
    even if an exception is raised. This is the fix for the cascading
    'database is locked' errors. Use this for ALL new code:
        with db_conn() as conn:
            conn.execute(...)
            conn.commit()
    """
    conn = get_conn()
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass


def init_db():
    """Create all tables. Safe to run multiple times."""
    with db_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,
            url TEXT,
            title TEXT,
            author TEXT,
            date_published TEXT,
            date_accessed TEXT,
            source_type TEXT,
            reliability_score REAL DEFAULT 0.8,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors'
        );

        CREATE TABLE IF NOT EXISTS facts (
            id TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            source_id TEXT,
            source_url TEXT,
            source_title TEXT,
            source_date TEXT,
            ingestion_date TEXT,
            category TEXT,
            location TEXT,
            confidence REAL DEFAULT 1.0,
            verified INTEGER DEFAULT 0,
            used_in_articles TEXT DEFAULT '[]',
            embedding_id TEXT,
            verbatim_quote TEXT DEFAULT '',
            chunk_index INTEGER DEFAULT 0,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors',
            FOREIGN KEY (source_id) REFERENCES sources(id)
        );

        CREATE TABLE IF NOT EXISTS clusters (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            seed_topic TEXT,
            status TEXT DEFAULT 'planning',
            hub_article_ids TEXT DEFAULT '[]',
            spoke_article_ids TEXT DEFAULT '[]',
            faq_article_ids TEXT DEFAULT '[]',
            keyword_map TEXT DEFAULT '{}',
            market_intel TEXT DEFAULT '{}',
            cluster_plan TEXT DEFAULT '{}',
            created_at TEXT,
            updated_at TEXT,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors'
        );

        CREATE TABLE IF NOT EXISTS articles (
            id TEXT PRIMARY KEY,
            title TEXT,
            slug TEXT,
            cluster_id TEXT,
            article_type TEXT,
            status TEXT DEFAULT 'planned',
            current_stage TEXT DEFAULT 'planned',
            content_md TEXT DEFAULT '',
            content_md_with_citations TEXT DEFAULT '',
            meta_title TEXT,
            meta_description TEXT,
            schema_json TEXT DEFAULT '{}',
            word_count INTEGER DEFAULT 0,
            readability_score REAL,
            brand_tone_score REAL,
            fact_check_score REAL,
            internal_link_count INTEGER DEFAULT 0,
            target_keywords TEXT DEFAULT '[]',
            outline TEXT DEFAULT '[]',
            faq_json TEXT DEFAULT '[]',
            flagged_claims TEXT DEFAULT '[]',
            brand_flags TEXT DEFAULT '[]',
            sourced_claims_count INTEGER DEFAULT 0,
            unsourced_claims_count INTEGER DEFAULT 0,
            conflicting_claims_count INTEGER DEFAULT 0,
            seo_compliance_score REAL DEFAULT NULL,
            engagement_score REAL DEFAULT NULL,
            blocked_reasons TEXT DEFAULT NULL,
            total_claims_checked INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT,
            history TEXT DEFAULT '[]',
            tenant_id TEXT NOT NULL DEFAULT 'alldoors',
            FOREIGN KEY (cluster_id) REFERENCES clusters(id)
        );

        CREATE TABLE IF NOT EXISTS agent_runs (
            id TEXT PRIMARY KEY,
            agent_name TEXT NOT NULL,
            cluster_id TEXT,
            article_id TEXT,
            status TEXT DEFAULT 'running',
            input_summary TEXT,
            output_summary TEXT,
            started_at TEXT,
            completed_at TEXT,
            tokens_in INTEGER DEFAULT 0,
            tokens_out INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            error_log TEXT,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors',
            FOREIGN KEY (cluster_id) REFERENCES clusters(id),
            FOREIGN KEY (article_id) REFERENCES articles(id)
        );

        CREATE TABLE IF NOT EXISTS verification_queue (
            id TEXT PRIMARY KEY,
            fact_id TEXT,
            article_id TEXT,
            claim_text TEXT,
            issue_type TEXT,
            suggested_correction TEXT,
            status TEXT DEFAULT 'pending',
            resolved_by TEXT,
            created_at TEXT,
            resolved_at TEXT,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors'
        );

        CREATE TABLE IF NOT EXISTS api_cache (
            cache_key TEXT PRIMARY KEY,
            response_json TEXT,
            created_at TEXT,
            expires_at TEXT
        );

        CREATE TABLE IF NOT EXISTS fact_citations (
            id TEXT PRIMARY KEY,
            article_id TEXT NOT NULL,
            claim_text TEXT,
            fact_id TEXT,
            source_title TEXT,
            verbatim_quote TEXT,
            status TEXT DEFAULT 'auto',
            created_at TEXT,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors',
            FOREIGN KEY (article_id) REFERENCES articles(id),
            FOREIGN KEY (fact_id) REFERENCES facts(id)
        );

        CREATE INDEX IF NOT EXISTS idx_fact_citations_article ON fact_citations(article_id);
        CREATE INDEX IF NOT EXISTS idx_fact_citations_fact ON fact_citations(fact_id);

        CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
        CREATE INDEX IF NOT EXISTS idx_facts_location ON facts(location);
        CREATE INDEX IF NOT EXISTS idx_articles_cluster ON articles(cluster_id);
        CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_cluster ON agent_runs(cluster_id);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status);
        CREATE INDEX IF NOT EXISTS idx_facts_content_lower ON facts(LOWER(content));
        CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_tenant_slug ON articles(tenant_id, slug);
        CREATE INDEX IF NOT EXISTS idx_clusters_tenant ON clusters(tenant_id);
        CREATE INDEX IF NOT EXISTS idx_topic_queue_tenant ON topic_queue(tenant_id);

        CREATE TABLE IF NOT EXISTS topic_queue (
            id TEXT PRIMARY KEY,
            topic TEXT NOT NULL,
            submitted_by TEXT,
            submitted_at TEXT,
            status TEXT DEFAULT 'queued',
            run_id TEXT,
            started_at TEXT,
            completed_at TEXT,
            cost_usd REAL DEFAULT 0,
            tenant_id TEXT NOT NULL DEFAULT 'alldoors'
        );

CREATE INDEX IF NOT EXISTS idx_topic_queue_status ON topic_queue(status);
        """)
        # F1 migration — add verbatim_quote and chunk_index to existing facts tables
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN verbatim_quote TEXT DEFAULT ''")
        except Exception:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN chunk_index INTEGER DEFAULT 0")
        except Exception:
            pass  # column already exists
        # F3 migration — add claim tracking columns to articles table
        for col_def in [
            "ALTER TABLE articles ADD COLUMN flagged_claims TEXT DEFAULT '[]'",
            "ALTER TABLE articles ADD COLUMN brand_flags TEXT DEFAULT '[]'",
            "ALTER TABLE articles ADD COLUMN sourced_claims_count INTEGER DEFAULT 0",
            "ALTER TABLE articles ADD COLUMN unsourced_claims_count INTEGER DEFAULT 0",
            "ALTER TABLE articles ADD COLUMN conflicting_claims_count INTEGER DEFAULT 0",
            "ALTER TABLE articles ADD COLUMN total_claims_checked INTEGER DEFAULT 0",
        ]:
            try:
                conn.execute(col_def)
            except Exception:
                pass  # column already exists
        # F11 migration — add fact_citations table for traceability
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS fact_citations (
                    id TEXT PRIMARY KEY,
                    article_id TEXT NOT NULL,
                    claim_text TEXT,
                    fact_id TEXT,
                    source_title TEXT,
                    verbatim_quote TEXT,
                    status TEXT DEFAULT 'auto',
                    created_at TEXT
                )
            """)
        except Exception:
            pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_fact_citations_article "
                "ON fact_citations(article_id)"
            )
        except Exception:
            pass
        # Review Companion migration — web_verifications + article_versions
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS web_verifications (
                    id            TEXT PRIMARY KEY,
                    article_id    TEXT NOT NULL,
                    claim_key     TEXT NOT NULL,
                    claim_text    TEXT,
                    status        TEXT,
                    source_url    TEXT,
                    source_title  TEXT,
                    matched_quote TEXT,
                    checked_at    TEXT,
                    tenant_id     TEXT NOT NULL DEFAULT 'alldoors',
                    UNIQUE(article_id, claim_key)
                )
            """)
        except Exception:
            pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_web_verifications_article "
                "ON web_verifications(article_id)"
            )
        except Exception:
            pass
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS article_versions (
                    id            TEXT PRIMARY KEY,
                    article_id    TEXT NOT NULL,
                    version_label TEXT,
                    content_md   TEXT NOT NULL,
                    created_at    TEXT,
                    created_by    TEXT,
                    tenant_id     TEXT NOT NULL DEFAULT 'alldoors'
                )
            """)
        except Exception:
            pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_article_versions_article "
                "ON article_versions(article_id)"
            )
        except Exception:
            pass
        # Multi-tenant migration — add tenant_id to existing tables
        _TENANTED_TABLES = [
            "sources", "facts", "clusters", "articles",
            "agent_runs", "verification_queue", "fact_citations", "topic_queue",
        ]
        for _tbl in _TENANTED_TABLES:
            try:
                conn.execute(
                    f"ALTER TABLE {_tbl} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'alldoors'"
                )
            except Exception:
                pass  # column already exists
        # Local KB migration — add run_id to facts for run-scoped retrieval
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN run_id TEXT DEFAULT NULL")
        except Exception:
            pass  # column already exists
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_run ON facts(run_id)")
        except Exception:
            pass
        conn.commit()
    print(f"Database initialized at {DB_PATH}")


# ─── HELPERS ───────────────────────────────────────────────────────────────

def _now():
    return datetime.utcnow().isoformat()

def _uuid():
    return str(uuid.uuid4())[:12]


# ─── FACTS CRUD ───────────────────────────────────────────────────────────

def insert_fact(content, source_url="", source_title="", source_date="",
                category="general", location="", confidence=1.0, source_id=None,
                verbatim_quote="", chunk_index=0, tenant_id="alldoors", run_id=None):
    fact_id = f"fact-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO facts (id, content, source_id, source_url, source_title, source_date,
                              ingestion_date, category, location, confidence,
                              verbatim_quote, chunk_index, tenant_id, run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (fact_id, content, source_id, source_url, source_title, source_date,
              _now(), category, location, confidence, verbatim_quote, chunk_index,
              tenant_id, run_id))
        conn.commit()
    return fact_id


def get_facts(category=None, location=None, verified_only=False, limit=100, tenant_id="alldoors"):
    query = "SELECT * FROM facts WHERE tenant_id = ?"
    params = [tenant_id]
    if category:
        query += " AND category = ?"
        params.append(category)
    if location:
        query += " AND location LIKE ?"
        params.append(f"%{location}%")
    if verified_only:
        query += " AND verified >= 1"
    query += f" ORDER BY ingestion_date DESC LIMIT {limit}"
    with db_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def get_fact_by_id(fact_id):
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM facts WHERE id = ?", (fact_id,)).fetchone()
    return dict(row) if row else None


def update_fact(fact_id, **kwargs):
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [fact_id]
    with db_conn() as conn:
        conn.execute(f"UPDATE facts SET {sets} WHERE id = ?", vals)
        conn.commit()


def get_facts_by_run(run_id: str, tenant_id: str = "alldoors") -> list:
    """Retrieve all facts tagged to a specific pipeline run."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM facts WHERE run_id = ? AND tenant_id = ?",
            (run_id, tenant_id)
        ).fetchall()
    return [dict(r) for r in rows]


# ─── SOURCES CRUD ─────────────────────────────────────────────────────────

def insert_source(url, title, author="", date_published="", source_type="research_doc"):
    source_id = f"src-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO sources (id, url, title, author, date_published, date_accessed, source_type)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (source_id, url, title, author, date_published, _now(), source_type))
        conn.commit()
    return source_id


# ─── CLUSTERS CRUD ────────────────────────────────────────────────────────

def create_cluster(name, seed_topic, tenant_id="alldoors"):
    cluster_id = f"cl-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO clusters (id, name, seed_topic, status, created_at, updated_at, tenant_id)
            VALUES (?, ?, ?, 'planning', ?, ?, ?)
        """, (cluster_id, name, seed_topic, _now(), _now(), tenant_id))
        conn.commit()
    return cluster_id


def get_cluster(cluster_id):
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM clusters WHERE id = ?", (cluster_id,)).fetchone()
    return dict(row) if row else None


def update_cluster(cluster_id, **kwargs):
    kwargs["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [cluster_id]
    with db_conn() as conn:
        conn.execute(f"UPDATE clusters SET {sets} WHERE id = ?", vals)
        conn.commit()


def list_clusters(status=None, tenant_id="alldoors"):
    with db_conn() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM clusters WHERE tenant_id = ? AND status = ? ORDER BY created_at DESC",
                (tenant_id, status)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM clusters WHERE tenant_id = ? ORDER BY created_at DESC",
                (tenant_id,)
            ).fetchall()
    return [dict(r) for r in rows]


# ─── ARTICLES CRUD ────────────────────────────────────────────────────────

def _slug_exists(slug):
    """Check if a slug is already in the articles table."""
    with db_conn() as conn:
        row = conn.execute("SELECT 1 FROM articles WHERE slug = ?", (slug,)).fetchone()
    return row is not None


def _make_unique_slug(slug):
    """
    Given a desired slug, return one that's guaranteed not to exist in the DB.
    Appends -2, -3, -4 etc. if collisions occur.
    """
    if not slug:
        slug = f"untitled-{_uuid()[:6]}"

    if not _slug_exists(slug):
        return slug

    i = 2
    while i < 100:
        candidate = f"{slug}-{i}"
        if not _slug_exists(candidate):
            return candidate
        i += 1

    # Fallback: append a UUID
    return f"{slug}-{_uuid()[:6]}"


def create_article(title, slug, cluster_id, article_type, target_keywords=None, outline=None,
                   tenant_id="alldoors"):
    """
    Create an article. Auto-suffixes slug on collision rather than raising.
    This prevents the 'UNIQUE constraint failed' cascade we saw on the MG Road run.
    """
    article_id = f"art-{_uuid()}"
    safe_slug = _make_unique_slug(slug or "")

    with db_conn() as conn:
        conn.execute("""
            INSERT INTO articles (id, title, slug, cluster_id, article_type, status,
                                 target_keywords, outline, created_at, updated_at, tenant_id)
            VALUES (?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?)
        """, (article_id, title, safe_slug, cluster_id, article_type,
              json.dumps(target_keywords or []), json.dumps(outline or []),
              _now(), _now(), tenant_id))
        conn.commit()
    return article_id


def get_article(article_id):
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
    return dict(row) if row else None


def get_article_by_slug(slug):
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM articles WHERE slug = ?", (slug,)).fetchone()
    return dict(row) if row else None


def update_article(article_id, **kwargs):
    kwargs["updated_at"] = _now()
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [article_id]
    with db_conn() as conn:
        conn.execute(f"UPDATE articles SET {sets} WHERE id = ?", vals)
        conn.commit()


def update_article_fact_claims(article_id: str, claims: list, sourced_pct: float):
    """
    Write per-claim verification results to the articles table.
    Called by fact_verifier after per-claim KB matching.
    """
    sourced = sum(1 for c in claims if c.get("status") == "sourced")
    unsourced = sum(1 for c in claims if c.get("status") == "unsourced")
    conflicting = sum(1 for c in claims if c.get("status") == "conflicting")
    total = len(claims)
    update_article(
        article_id,
        flagged_claims=json.dumps(claims),
        fact_check_score=round(sourced_pct, 4),
        sourced_claims_count=sourced,
        unsourced_claims_count=unsourced,
        conflicting_claims_count=conflicting,
        total_claims_checked=total,
    )


def add_article_history(article_id, stage, changes_summary, content_snapshot):
    article = get_article(article_id)
    if not article:
        return
    history = json.loads(article.get("history", "[]"))
    history.append({
        "stage": stage,
        "timestamp": _now(),
        "changes_summary": changes_summary,
        "content_length": len(content_snapshot),
        "content_snapshot": content_snapshot
    })
    update_article(article_id, history=json.dumps(history))


def get_articles_by_cluster(cluster_id, status=None):
    query = "SELECT * FROM articles WHERE cluster_id = ?"
    params = [cluster_id]
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY article_type, created_at"
    with db_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


# ─── AGENT RUNS CRUD ──────────────────────────────────────────────────────

def start_agent_run(agent_name, cluster_id=None, article_id=None, input_summary="",
                    tenant_id="alldoors"):
    run_id = f"run-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO agent_runs (id, agent_name, cluster_id, article_id, status,
                                   input_summary, started_at, tenant_id)
            VALUES (?, ?, ?, ?, 'running', ?, ?, ?)
        """, (run_id, agent_name, cluster_id, article_id, input_summary, _now(), tenant_id))
        conn.commit()
    return run_id


def complete_agent_run(run_id, output_summary="", tokens_in=0, tokens_out=0, cost_usd=0.0):
    with db_conn() as conn:
        conn.execute("""
            UPDATE agent_runs SET status='completed', output_summary=?, completed_at=?,
            tokens_in=?, tokens_out=?, cost_usd=? WHERE id=?
        """, (output_summary, _now(), tokens_in, tokens_out, cost_usd, run_id))
        conn.commit()


def fail_agent_run(run_id, error_log=""):
    with db_conn() as conn:
        conn.execute("""
            UPDATE agent_runs SET status='failed', error_log=?, completed_at=? WHERE id=?
        """, (error_log, _now(), run_id))
        conn.commit()


def get_agent_runs(cluster_id=None, agent_name=None, limit=50, tenant_id="alldoors"):
    query = "SELECT * FROM agent_runs WHERE tenant_id = ?"
    params = [tenant_id]
    if cluster_id:
        query += " AND cluster_id = ?"
        params.append(cluster_id)
    if agent_name:
        query += " AND agent_name = ?"
        params.append(agent_name)
    query += f" ORDER BY started_at DESC LIMIT {limit}"
    with db_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


# ─── VERIFICATION QUEUE ───────────────────────────────────────────────────

def add_to_verification_queue(fact_id=None, article_id=None, claim_text="",
                               issue_type="unverifiable", suggested_correction=""):
    item_id = f"vq-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO verification_queue (id, fact_id, article_id, claim_text,
                                           issue_type, suggested_correction, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
        """, (item_id, fact_id, article_id, claim_text, issue_type, suggested_correction, _now()))
        conn.commit()
    return item_id


def get_pending_verifications(limit=50, tenant_id="alldoors"):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM verification_queue WHERE tenant_id = ? AND status='pending' "
            "ORDER BY created_at DESC LIMIT ?",
            (tenant_id, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_verification(item_id, resolved_by="human"):
    with db_conn() as conn:
        conn.execute("""
            UPDATE verification_queue SET status='resolved', resolved_by=?, resolved_at=? WHERE id=?
        """, (resolved_by, _now(), item_id))
        conn.commit()


def get_verifications_for_article(article_id: str, limit: int = 100) -> list:
    """Get all verification queue items for a specific article."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM verification_queue WHERE article_id = ? ORDER BY created_at DESC LIMIT ?",
            (article_id, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_verification_bulk(item_ids: list, resolved_by: str = "human"):
    """Resolve multiple verification queue items at once."""
    if not item_ids:
        return
    placeholders = ",".join("?" for _ in item_ids)
    with db_conn() as conn:
        conn.execute(
            f"UPDATE verification_queue SET status='resolved', resolved_by=?, resolved_at=? "
            f"WHERE id IN ({placeholders})",
            [resolved_by, _now()] + list(item_ids)
        )
        conn.commit()


def get_verification_queue_summary(tenant_id="alldoors") -> dict:
    """Quick counts for dashboard badges."""
    with db_conn() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) FROM verification_queue WHERE tenant_id = ? AND status='pending'",
            (tenant_id,)
        ).fetchone()[0]
        resolved = conn.execute(
            "SELECT COUNT(*) FROM verification_queue WHERE tenant_id = ? AND status='resolved'",
            (tenant_id,)
        ).fetchone()[0]
    return {"pending": pending, "resolved": resolved}


# ─── FACT CITATIONS ───────────────────────────────────────────────────────

def insert_fact_citation(article_id: str, claim_text: str, fact_id: str = None,
                          source_title: str = "", verbatim_quote: str = "") -> str:
    """Record which KB fact backs a specific claim in an article."""
    cit_id = f"cit-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO fact_citations (id, article_id, claim_text, fact_id,
                                        source_title, verbatim_quote, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'auto', ?)
        """, (cit_id, article_id, claim_text, fact_id, source_title, verbatim_quote, _now()))
        conn.commit()
    return cit_id


def get_fact_citations_for_article(article_id: str) -> list:
    """Get all fact citations for an article."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM fact_citations WHERE article_id = ? ORDER BY created_at",
            (article_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_articles_citing_fact(fact_id: str) -> list:
    """Find all articles that cite a specific KB fact."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT article_id FROM fact_citations WHERE fact_id = ?",
            (fact_id,)
        ).fetchall()
    return [r[0] for r in rows]


# ─── REVIEW COMPANION: WEB VERIFICATIONS ──────────────────────────────────

def compute_claim_key(article_id: str, claim_text: str) -> str:
    """Stable, one-way join key for a claim within an article."""
    raw = f"{article_id}:{claim_text}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def upsert_web_verification(article_id: str, claim_text: str, status: str,
                             source_url: str = "", source_title: str = "",
                             matched_quote: str = "", tenant_id: str = "alldoors") -> None:
    """Store the latest live-web verdict for a claim, overwriting any prior one."""
    claim_key = compute_claim_key(article_id, claim_text)
    with db_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM web_verifications WHERE article_id = ? AND claim_key = ?",
            (article_id, claim_key),
        ).fetchone()
        if existing:
            conn.execute("""
                UPDATE web_verifications
                SET claim_text=?, status=?, source_url=?, source_title=?, matched_quote=?, checked_at=?
                WHERE id=?
            """, (claim_text, status, source_url, source_title, matched_quote, _now(), existing[0]))
        else:
            conn.execute("""
                INSERT INTO web_verifications
                    (id, article_id, claim_key, claim_text, status,
                     source_url, source_title, matched_quote, checked_at, tenant_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (f"wv-{_uuid()}", article_id, claim_key, claim_text, status,
                  source_url, source_title, matched_quote, _now(), tenant_id))
        conn.commit()


def get_web_verifications_for_article(article_id: str) -> dict:
    """Return {claim_text: verification_row_dict} for the article's latest web checks."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM web_verifications WHERE article_id = ?", (article_id,)
        ).fetchall()
    return {r["claim_text"]: dict(r) for r in rows}


def mark_claim_verified(article_id: str, claim_text: str, resolved_by: str = "human_viewer") -> None:
    """
    Record a human 'this claim is fine as-is' decision. Reuses verification_queue
    (rather than a new table) so it's durable across future Review Companion
    runs — see the color rule in the Review Companion design spec.
    """
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM verification_queue WHERE article_id = ? AND claim_text = ?",
            (article_id, claim_text),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE verification_queue SET status='resolved', resolved_by=?, resolved_at=? WHERE id=?",
                (resolved_by, _now(), row[0]),
            )
        else:
            conn.execute("""
                INSERT INTO verification_queue
                    (id, article_id, claim_text, issue_type, status, resolved_by, resolved_at, created_at)
                VALUES (?, ?, ?, 'operator_confirmed', 'resolved', ?, ?, ?)
            """, (f"vq-{_uuid()}", article_id, claim_text, resolved_by, _now(), _now()))
        conn.commit()


def is_claim_verified(article_id: str, claim_text: str) -> bool:
    """True if a human has already confirmed this exact claim via mark_claim_verified()."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM verification_queue WHERE article_id = ? AND claim_text = ? AND status = 'resolved'",
            (article_id, claim_text),
        ).fetchone()
    return row is not None


# ─── REVIEW COMPANION: ARTICLE VERSIONS ───────────────────────────────────

MAX_ARTICLE_VERSIONS = 4


def list_article_versions(article_id: str) -> list:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, article_id, version_label, created_at, created_by "
            "FROM article_versions WHERE article_id = ? ORDER BY created_at ASC",
            (article_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_article_version(article_id: str, content_md: str, version_label: str = "",
                          created_by: str = "", tenant_id: str = "alldoors") -> dict:
    """
    Save a new checkpoint. Returns {"ok": True, "id": ...} on success, or
    {"ok": False, "versions": [...]} if already at MAX_ARTICLE_VERSIONS —
    caller must delete one before retrying.
    """
    existing = list_article_versions(article_id)
    if len(existing) >= MAX_ARTICLE_VERSIONS:
        return {"ok": False, "versions": existing}
    version_id = f"ver-{_uuid()}"
    label = version_label or f"v{len(existing) + 1}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO article_versions
                (id, article_id, version_label, content_md, created_at, created_by, tenant_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (version_id, article_id, label, content_md, _now(), created_by, tenant_id))
        conn.commit()
    return {"ok": True, "id": version_id}


def get_article_version(version_id: str):
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM article_versions WHERE id = ?", (version_id,)
        ).fetchone()
    return dict(row) if row else None


def delete_article_version(version_id: str) -> None:
    with db_conn() as conn:
        conn.execute("DELETE FROM article_versions WHERE id = ?", (version_id,))
        conn.commit()


# ─── API CACHE ────────────────────────────────────────────────────────────

def cache_get(key):
    with db_conn() as conn:
        row = conn.execute(
            "SELECT response_json FROM api_cache WHERE cache_key=? AND expires_at > ?",
            (key, _now())
        ).fetchone()
    if row:
        return json.loads(row["response_json"])
    return None


def cache_set(key, data, ttl_days=7):
    from datetime import timedelta
    expires = (datetime.utcnow() + timedelta(days=ttl_days)).isoformat()
    with db_conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO api_cache (cache_key, response_json, created_at, expires_at)
            VALUES (?, ?, ?, ?)
        """, (key, json.dumps(data), _now(), expires))
        conn.commit()


def cache_clear_for_topic(topic):
    """Helpful for debugging — clear all cache entries containing a topic string."""
    with db_conn() as conn:
        conn.execute("DELETE FROM api_cache WHERE cache_key LIKE ?", (f"%{topic}%",))
        conn.commit()


# ─── STATS ────────────────────────────────────────────────────────────────
# ─── TOPIC QUEUE ─────────────────────────────────────────────────────────

def enqueue_topic(topic: str, submitted_by: str, tenant_id: str = "alldoors") -> str:
    qid = f"qt-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO topic_queue (id, topic, submitted_by, submitted_at, status, tenant_id)
            VALUES (?, ?, ?, ?, 'queued', ?)
        """, (qid, topic, submitted_by, _now(), tenant_id))
        conn.commit()
    return qid


def list_topic_queue(tenant_id: str = "alldoors", limit: int = 50):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM topic_queue WHERE tenant_id = ? ORDER BY submitted_at DESC LIMIT ?",
            (tenant_id, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def update_topic_queue(qid, **kwargs):
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [qid]
    with db_conn() as conn:
        conn.execute(f"UPDATE topic_queue SET {sets} WHERE id = ?", vals)
        conn.commit()
def get_stats(tenant_id: str = "alldoors"):
    with db_conn() as conn:
        stats = {
            "total_facts": conn.execute("SELECT COUNT(*) FROM facts WHERE tenant_id = ?", (tenant_id,)).fetchone()[0],
            "verified_facts": conn.execute("SELECT COUNT(*) FROM facts WHERE tenant_id = ? AND verified >= 1", (tenant_id,)).fetchone()[0],
            "total_articles": conn.execute("SELECT COUNT(*) FROM articles WHERE tenant_id = ?", (tenant_id,)).fetchone()[0],
            "published_articles": conn.execute("SELECT COUNT(*) FROM articles WHERE tenant_id = ? AND status='published'", (tenant_id,)).fetchone()[0],
            "total_clusters": conn.execute("SELECT COUNT(*) FROM clusters WHERE tenant_id = ?", (tenant_id,)).fetchone()[0],
            "pending_verifications": conn.execute("SELECT COUNT(*) FROM verification_queue WHERE tenant_id = ? AND status='pending'", (tenant_id,)).fetchone()[0],
            "total_agent_runs": conn.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant_id = ?", (tenant_id,)).fetchone()[0],
            "total_cost_usd": conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM agent_runs WHERE tenant_id = ?", (tenant_id,)).fetchone()[0],
        }
    return stats


if __name__ == "__main__":
    init_db()
    stats = get_stats()
    print("Database stats:", json.dumps(stats, indent=2))