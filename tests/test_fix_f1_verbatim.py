"""
F1 test: Verify that ingested facts store verbatim_quote and chunk_index.
Run from project root: python tests/test_fix_f1_verbatim.py
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, db_conn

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

print("=== F1 Test: verbatim_quote storage ===\n")

# 1. Schema check
with db_conn() as conn:
    cols = [row[1] for row in conn.execute("PRAGMA table_info(facts)").fetchall()]
check("verbatim_quote column exists in facts table", "verbatim_quote" in cols)
check("chunk_index column exists in facts table", "chunk_index" in cols)

# 2. insert_fact stores verbatim_quote and chunk_index
test_verbatim = "The average 2BHK rent in HSR Layout was Rs 28,000 per month as of Q3 2025."
test_statement = "HSR Layout 2BHK average rent is Rs 28,000 per month (Q3 2025)."

fid = insert_fact(
    content=test_statement,
    source_url="https://test.com",
    source_title="test_doc.md",
    category="property",
    location="HSR Layout",
    confidence=0.9,
    verbatim_quote=test_verbatim,
    chunk_index=3,
)
check("insert_fact returns a fact_id", fid is not None and fid.startswith("fact-"))

fact = get_fact_by_id(fid)
check("verbatim_quote stored correctly",
      fact.get("verbatim_quote") == test_verbatim,
      f"got: {fact.get('verbatim_quote')!r}")
check("chunk_index stored correctly",
      fact.get("chunk_index") == 3,
      f"got: {fact.get('chunk_index')!r}")
check("content is statement (not verbatim)",
      fact.get("content") == test_statement)

# 3. Old calls without verbatim_quote still work (backwards compat)
fid2 = insert_fact(
    content="Test backwards compat fact — no verbatim.",
    source_url="",
    source_title="test_doc2.md",
)
fact2 = get_fact_by_id(fid2)
check("Old insert_fact call (no verbatim) still works", fid2 is not None)
check("verbatim_quote defaults to empty string", fact2.get("verbatim_quote") == "")
check("chunk_index defaults to 0", fact2.get("chunk_index") == 0)

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE id IN (?, ?)", (fid, fid2))
    conn.commit()

# 4. Prompt file check
prompt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "prompts", "fact_extractor.md")
check("fact_extractor.md exists", os.path.exists(prompt_path))
if os.path.exists(prompt_path):
    content = open(prompt_path, encoding="utf-8").read()
    check("Prompt has verbatim_quote field", "verbatim_quote" in content)
    check("Prompt says Do NOT paraphrase (not old paraphrase-to-sentence)",
          "do not paraphrase" in content.lower() and "paraphrased to ~1 sentence" not in content.lower())
    check("Prompt has ALWAYS extract section", "ALWAYS extract" in content)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F1 test failed")
    sys.exit(1)
else:
    print("\nPASS — F1 test passed")
