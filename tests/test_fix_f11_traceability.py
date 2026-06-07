"""
F11 test: Verify the fact_citations table and CRUD functions exist.
Run from project root: python tests/test_fix_f11_traceability.py
"""
import sys, os, inspect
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

# 1. fact_citations table exists
with db_conn() as conn:
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()]
check("fact_citations table exists", "fact_citations" in tables)

# 2. fact_citations schema has expected columns
with db_conn() as conn:
    cols = [r[1] for r in conn.execute(
        "PRAGMA table_info(fact_citations)"
    ).fetchall()]
for col in ["id", "article_id", "claim_text", "fact_id",
            "source_title", "verbatim_quote", "status", "created_at"]:
    check(f"fact_citations.{col} column exists", col in cols)

# 3. CRUD functions importable
try:
    from db.sqlite_ops import (
        insert_fact_citation,
        get_fact_citations_for_article,
        get_articles_citing_fact,
    )
    check("insert_fact_citation importable", True)
    check("get_fact_citations_for_article importable", True)
    check("get_articles_citing_fact importable", True)
except ImportError as e:
    check("fact_citations CRUD functions importable", False, str(e))

# 4. Round-trip: insert → fetch by article → fetch by fact → cleanup
# Use a real article_id from DB to satisfy FK; fact_id=None avoids facts FK
with db_conn() as conn:
    row = conn.execute("SELECT id FROM articles LIMIT 1").fetchone()
    test_article_id = row[0] if row else None

if test_article_id:
    cit_id = insert_fact_citation(
        article_id=test_article_id,
        claim_text="Property prices in HSR Layout rose 18% in FY2025.",
        fact_id=None,  # no FK on facts for this test row
        source_title="hsr_layout_research.md",
        verbatim_quote="HSR Layout saw an 18% appreciation in FY2024-25.",
    )
    check("insert_fact_citation returns cit-prefixed ID",
          cit_id is not None and cit_id.startswith("cit-"))

    citations = get_fact_citations_for_article(test_article_id)
    our_cit = [c for c in citations if c.get("id") == cit_id]
    check("get_fact_citations_for_article finds inserted record", len(our_cit) == 1)
    check("Citation has correct verbatim_quote",
          our_cit[0].get("verbatim_quote", "").startswith("HSR Layout saw"))
    check("Citation has correct source_title",
          our_cit[0].get("source_title") == "hsr_layout_research.md")
    check("Citation has correct claim_text",
          "18%" in (our_cit[0].get("claim_text") or ""))
    check("Citation status is 'auto'", our_cit[0].get("status") == "auto")

    # Empty result for unknown fact
    check("get_articles_citing_fact returns [] for unknown fact",
          get_articles_citing_fact("nonexistent-fact-xyz") == [])

    # Cleanup
    with db_conn() as conn:
        conn.execute("DELETE FROM fact_citations WHERE id = ?", (cit_id,))
        conn.commit()
else:
    print("  (No articles in DB — skipping round-trip tests)")

# 5. fact_verifier wires fact_citations
fv_src = open("agents/fact_verifier.py", encoding="utf-8").read()
check("fact_verifier imports insert_fact_citation", "insert_fact_citation" in fv_src)
check("fact_verifier inserts citations for sourced claims",
      'sourced' in fv_src and 'insert_fact_citation' in fv_src)
check("fact_verifier lookups kb_fact verbatim_quote", "verbatim_quote" in fv_src)
check("fact_verifier has Step 5b label", "Step 5b" in fv_src)

# 6. output_viewer shows Full citation chain
ov_src = open("dashboard_components/output_viewer.py", encoding="utf-8").read()
check("output_viewer has 'Full citation chain' expander", "Full citation chain" in ov_src)
check("output_viewer shows KB paraphrase (content field)", '"content"' in ov_src or "'content'" in ov_src)
check("output_viewer shows verbatim quote", "verbatim_quote" in ov_src)
check("output_viewer shows Fact ID", "Fact ID" in ov_src)

# 7. ingestion_view has Citation Report section
iv_src = open("dashboard_components/ingestion_view.py", encoding="utf-8").read()
check("ingestion_view has Citation Report heading", "Citation Report" in iv_src)
check("ingestion_view queries fact_citations table", "fact_citations" in iv_src)
check("ingestion_view uses dataframe to show results", "dataframe" in iv_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F11 test failed")
    sys.exit(1)
else:
    print("\nPASS — F11 test passed")
