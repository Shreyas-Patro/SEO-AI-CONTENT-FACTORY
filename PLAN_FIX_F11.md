# Fix F11 — Per-Sentence Fact ID Tracking for Full Traceability
**Priority:** P3  
**Audit Finding:** Issue F (Zero Traceability)  
**Files Changed:** `agents/lead_writer.py`, `agents/fact_verifier.py`, `db/sqlite_ops.py`  
**API Calls Made by Fix:** None — post-processing only  
**Estimated Time:** 2 hours  
**Depends On:** F1 (verbatim_quote stored), F2 (verifier can look up fact_ids)

---

## Problem

Even after F1-F10, you cannot answer: "For this specific claim in the article, which exact sentence in which research document is it based on?"

Currently, `_mark_facts_used_in_article()` in `lead_writer.py:24` appends the article_id to a list on each fact that was *retrieved* — but not to the specific facts that were *used* in specific sentences.

The `[Source: filename]` markers in `content_md_with_citations` reference a filename, not a fact_id. After F2, the verifier knows which claim has a matching fact_id, but that mapping is not stored back against the specific sentence in the article.

Full traceability means: article sentence → fact_id → verbatim_quote from research doc.

---

## Changes

### Step 1 — Add a `fact_citations` table to `db/sqlite_ops.py`

A new table to store the per-sentence citation mapping for each article.

**File:** `db/sqlite_ops.py`  
**Location:** Inside `init_db()`, add after the `verification_queue` table DDL.

```python
        CREATE TABLE IF NOT EXISTS fact_citations (
            id TEXT PRIMARY KEY,
            article_id TEXT NOT NULL,
            claim_text TEXT,
            fact_id TEXT,
            source_title TEXT,
            verbatim_quote TEXT,
            status TEXT DEFAULT 'auto',
            created_at TEXT,
            FOREIGN KEY (article_id) REFERENCES articles(id),
            FOREIGN KEY (fact_id) REFERENCES facts(id)
        );

        CREATE INDEX IF NOT EXISTS idx_fact_citations_article ON fact_citations(article_id);
        CREATE INDEX IF NOT EXISTS idx_fact_citations_fact ON fact_citations(fact_id);
```

Add migration:
```python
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
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fact_citations_article ON fact_citations(article_id)")
        except Exception:
            pass
```

---

### Step 2 — Add CRUD functions for `fact_citations` in `db/sqlite_ops.py`

Add after the verification queue functions:

```python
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
```

---

### Step 3 — Wire the verifier to populate `fact_citations` after per-claim verification

This is the key step. After F2's verification loop, the verifier knows:
- `claim_text`: the claim
- `status`: sourced / unsourced / conflicting  
- `kb_fact_id`: the matching fact's ID (if sourced or conflicting)
- `kb_fact_text`: the matching fact's text

For every `sourced` claim, we can now write a `fact_citations` entry linking the article claim to the KB fact (and through the fact, to the verbatim_quote and source document).

**File:** `agents/fact_verifier.py`  
**Location:** Step 4 (Aggregate and persist), in `_execute()` after the `update_article_fact_claims()` call.

Add after the `update_article_fact_claims()` call:

```python
        # ── Step 5b: Populate fact_citations for sourced claims ──
        try:
            from db.sqlite_ops import insert_fact_citation, get_fact_by_id
            for res in all_results:
                if res.get("status") == "sourced" and res.get("kb_fact_id"):
                    # Look up the verbatim_quote from the KB fact
                    verbatim = ""
                    source_title = ""
                    try:
                        kb_fact = get_fact_by_id(res["kb_fact_id"])
                        if kb_fact:
                            verbatim = kb_fact.get("verbatim_quote", "")
                            source_title = kb_fact.get("source_title", "")
                    except Exception:
                        pass
                    insert_fact_citation(
                        article_id=article_id,
                        claim_text=res.get("claim_text", ""),
                        fact_id=res.get("kb_fact_id"),
                        source_title=source_title,
                        verbatim_quote=verbatim,
                    )
        except Exception as e:
            print(f"  Warning: fact_citations insert failed: {e}")
            # Non-critical, don't block the pipeline
```

---

### Step 4 — Show fact citations in the output viewer's Fact Check tab

**File:** `dashboard_components/output_viewer.py`  
**Location:** `_render_fact_check_tab()` (added in F6), inside the per-claim `with st.expander()` block.

Update the sourced claim display to show the full citation chain:

**BEFORE (F6 version):**
```python
            # Show KB verbatim quote if available
            kb_fact_id = claim.get("kb_fact_id")
            if kb_fact_id:
                try:
                    from db.sqlite_ops import get_fact_by_id
                    fact = get_fact_by_id(kb_fact_id)
                    if fact and fact.get("verbatim_quote"):
                        with st.expander("📄 View verbatim source quote", expanded=False):
                            st.markdown(f"*\"{fact['verbatim_quote']}\"*")
                            st.caption(f"Source: {fact.get('source_title', '?')} | "
                                       f"Chunk {fact.get('chunk_index', '?')}")
                except Exception:
                    pass
```

**AFTER (F11 enhancement):**
```python
            # Show full citation chain
            kb_fact_id = claim.get("kb_fact_id")
            if kb_fact_id:
                try:
                    from db.sqlite_ops import get_fact_by_id
                    fact = get_fact_by_id(kb_fact_id)
                    if fact:
                        with st.expander("📄 Full citation chain", expanded=False):
                            st.markdown("**Fact in KB (paraphrase):**")
                            st.markdown(f"> {fact.get('content', '')}")
                            
                            if fact.get("verbatim_quote"):
                                st.markdown("**Verbatim quote from research doc:**")
                                st.markdown(f"*\"{fact['verbatim_quote']}\"*")
                            
                            st.caption(
                                f"Source document: **{fact.get('source_title', '?')}** | "
                                f"Chunk {fact.get('chunk_index', '?')} | "
                                f"Fact ID: `{kb_fact_id}`"
                            )
                except Exception:
                    pass
```

---

### Step 5 — Add a "Citation Report" view to the ingestion page

This is a read-only view showing which articles cite which research documents. Add to `dashboard_components/ingestion_view.py` at the bottom of `render_ingestion_view()`:

```python
    # ─── Citation Report ─────────────────────────────────────────────────
    st.markdown("---")
    st.markdown("#### 🔗 Citation Report")
    st.caption("Shows which articles cite facts from each ingested research document.")
    
    try:
        from db.sqlite_ops import db_conn as _db_conn
        with _db_conn() as conn:
            # Check if fact_citations table exists
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]
            
            if "fact_citations" not in tables:
                st.info("Fact citation tracking not yet active. Run the redesigned fact verifier first.")
            else:
                rows = conn.execute("""
                    SELECT fc.source_title, COUNT(DISTINCT fc.article_id) as article_count,
                           COUNT(*) as citation_count
                    FROM fact_citations fc
                    GROUP BY fc.source_title
                    ORDER BY citation_count DESC
                    LIMIT 20
                """).fetchall()
                
                if rows:
                    import pandas as pd
                    df = pd.DataFrame(rows, columns=["Source Document", "Articles", "Citations"])
                    st.dataframe(df, use_container_width=True, hide_index=True)
                else:
                    st.info("No fact citations recorded yet.")
    except Exception as e:
        st.caption(f"Citation report unavailable: {e}")
```

---

## Test to Run

Create `tests/test_fix_f11_traceability.py`:

```python
"""
F11 test: Verify the fact_citations table and CRUD functions exist.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, db_conn

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS {label}")
        passed += 1
    else:
        print(f"  FAIL {label} {detail}")
        failed += 1

print("=== F11 Test: Full Traceability Chain ===\n")

# 1. Table exists
with db_conn() as conn:
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()]
check("fact_citations table exists", "fact_citations" in tables)

# 2. CRUD functions exist
try:
    from db.sqlite_ops import (
        insert_fact_citation,
        get_fact_citations_for_article,
        get_articles_citing_fact,
    )
    check("insert_fact_citation exists", True)
    check("get_fact_citations_for_article exists", True)
    check("get_articles_citing_fact exists", True)
except ImportError as e:
    check("fact_citations CRUD functions exist", False, str(e))

# 3. Insert and retrieve a citation
test_article_id = "test-art-f11"
test_fact_id = "test-fact-f11"

cit_id = insert_fact_citation(
    article_id=test_article_id,
    claim_text="Property prices in HSR Layout rose 18% in FY2025.",
    fact_id=test_fact_id,
    source_title="hsr_layout_research.md",
    verbatim_quote="HSR Layout saw an 18% appreciation in property values during FY2024-25.",
)
check("insert_fact_citation returns ID", cit_id is not None and cit_id.startswith("cit-"))

citations = get_fact_citations_for_article(test_article_id)
check("get_fact_citations_for_article returns the inserted citation",
      len(citations) == 1)
check("Citation has correct verbatim_quote",
      citations[0].get("verbatim_quote", "").startswith("HSR Layout saw"))
check("Citation has correct source_title",
      citations[0].get("source_title") == "hsr_layout_research.md")

articles = get_articles_citing_fact(test_fact_id)
check("get_articles_citing_fact returns the article",
      test_article_id in articles)

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM fact_citations WHERE article_id = ?", (test_article_id,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F11 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F11 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f11_traceability.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Article → fact traceability | None | Full chain via fact_citations table |
| fact_citations table | Missing | New table with article_id, fact_id, verbatim_quote |
| Verifier output | Stores flagged_claims only | Also inserts fact_citations for sourced claims |
| Output viewer citation view | Shows KB fact text only | Shows full chain: claim → KB fact → verbatim quote → source doc |
| Citation report | Missing | New panel in ingestion view showing source → article mapping |
| get_articles_citing_fact() | Missing | Can now find which articles use a specific research fact |
