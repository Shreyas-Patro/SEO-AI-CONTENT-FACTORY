"""
Phase 9 test: Cleanup -- verify prompt wire-up, plausibility sample, and used_in_articles.
No API calls.
"""
import sys, os, json, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, db_conn

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  [PASS] {label}")
        passed += 1
    else:
        print(f"  [FAIL] {label} {detail}")
        failed += 1

print("=== Phase 9 Test: Cleanup Verification ===\n")

# Test 1: prompts/fact_extractor.md exists and uses 'statement' key
check("prompts/fact_extractor.md file exists",
      os.path.exists("prompts/fact_extractor.md"))

if os.path.exists("prompts/fact_extractor.md"):
    content = open("prompts/fact_extractor.md", encoding="utf-8").read()
    has_old_fact_key = '"fact"' in content
    check("fact_extractor.md uses 'statement' key (aligned with pipeline)",
          '"statement"' in content,
          f"-- still uses 'fact' key? {has_old_fact_key}")
    check("fact_extractor.md outputs 'facts' wrapper object",
          '"facts"' in content,
          f"-- 'facts' wrapper not found")

# Test 2: ingestion/pipeline.py loads the file at runtime
import ingestion.pipeline as ing_mod
source = inspect.getsource(ing_mod)
check("ingestion/pipeline.py attempts to load prompts/fact_extractor.md",
      "fact_extractor.md" in source,
      f"-- file not referenced in pipeline source")

# Test 3: plausibility sample is 50 not 20
check("Plausibility sample is 50 (not 20)",
      "all_facts[:50]" in source,
      f"-- still has [:20]? {'all_facts[:20]' in source}")

# Test 4: _mark_facts_used_in_article exists in lead_writer
import agents.lead_writer as lw_mod
lw_source = inspect.getsource(lw_mod)
check("_mark_facts_used_in_article function exists in lead_writer",
      "_mark_facts_used_in_article" in lw_source)

# Test 5: used_in_articles is actually updated by the function
TEST_FACT_CONTENT = "Phase9 test: HSR Layout stamp duty is 5% as of 2026."
TEST_ARTICLE_ID = "art-phase9test01"

with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_FACT_CONTENT,))
    conn.commit()

fact_id = insert_fact(
    content=TEST_FACT_CONTENT,
    source_url="https://test.com",
    source_title="Phase9 Test",
    category="legal",
    location="Bangalore",
    confidence=0.9,
)

from agents.lead_writer import _mark_facts_used_in_article
_mark_facts_used_in_article([fact_id], TEST_ARTICLE_ID)

fact = get_fact_by_id(fact_id)
used = json.loads(fact.get("used_in_articles", "[]") or "[]")
check("used_in_articles updated after tracking call",
      TEST_ARTICLE_ID in used,
      f"-- used={used}")

# Test 6: calling again does NOT double-add the article_id
_mark_facts_used_in_article([fact_id], TEST_ARTICLE_ID)
fact2 = get_fact_by_id(fact_id)
used2 = json.loads(fact2.get("used_in_articles", "[]") or "[]")
check("Article ID not duplicated in used_in_articles on repeated call",
      used2.count(TEST_ARTICLE_ID) == 1,
      f"-- count={used2.count(TEST_ARTICLE_ID)}")

# Test 7: KB failure warning appears when _kb_failed=True
from agents.lead_writer import LeadWriterAgent
dummy = object.__new__(LeadWriterAgent)
dummy._kb_failed = True
block = dummy._format_facts_block([], {})
check("KB failure warning appears in facts block when _kb_failed=True",
      "WARNING" in block or "unavailable" in block,
      f"-- block: {block[:100]}")

# Test 8: Normal empty-KB path (no _kb_failed) returns the standard NOTE
dummy2 = object.__new__(LeadWriterAgent)
block2 = dummy2._format_facts_block([], {})
check("Standard NOTE returned when KB is empty but not failed",
      "NOTE" in block2 or "approximations" in block2.lower(),
      f"-- block: {block2[:100]}")

# Test 9: _kb_failed flag is set in _pull_kb_facts on exception
check("_pull_kb_facts sets self._kb_failed on ChromaDB exception",
      "_kb_failed = True" in lw_source,
      f"-- _kb_failed assignment not found in source")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_FACT_CONTENT,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 9 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 9 TEST PASSED -- safe to commit")
