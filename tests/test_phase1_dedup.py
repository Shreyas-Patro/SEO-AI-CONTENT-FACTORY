"""
Phase 1 test: Verify that _fact_already_exists correctly detects duplicates.
No API calls made.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, db_conn, get_fact_by_id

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

print("=== Phase 1 Test: Fact Deduplication ===\n")

from ingestion.pipeline import _fact_already_exists

TEST_CONTENT = "Phase1 test: Average rent in Koramangala is Rs 32,000 per month for a 2BHK flat."

# Clean up any leftover from previous runs
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_CONTENT,))
    conn.commit()

# 1. Dedup returns False when fact does NOT exist
check("Returns False when fact not in DB", not _fact_already_exists(TEST_CONTENT))

# 2. Insert the fact
fact_id = insert_fact(
    content=TEST_CONTENT,
    source_url="https://test.com",
    source_title="Phase1 Test",
    category="rental",
    location="Koramangala",
    confidence=0.9,
)
check("Fact inserted successfully", fact_id is not None and fact_id.startswith("fact-"))

# 3. Dedup returns True when fact DOES exist
check("Returns True when exact fact exists", _fact_already_exists(TEST_CONTENT))

# 4. Case-insensitive dedup
check("Case-insensitive dedup works (UPPER)", _fact_already_exists(TEST_CONTENT.upper()))
check("Case-insensitive dedup works (title case)", _fact_already_exists(TEST_CONTENT.title()))

# 5. Whitespace-trimmed dedup
check("Leading/trailing whitespace ignored", _fact_already_exists("  " + TEST_CONTENT + "  "))

# 6. Different content is NOT flagged as duplicate
OTHER = "Phase1 test: HSR Layout property prices rose by 12% in the last year."
check("Different fact not flagged as duplicate", not _fact_already_exists(OTHER))

# 7. Simulate second ingestion of same content — should NOT insert again
second_insert_blocked = _fact_already_exists(TEST_CONTENT)
check("Second ingestion of same fact is blocked", second_insert_blocked)

# 8. Verify expression index exists (SQLite pragma)
with db_conn() as conn:
    rows = conn.execute("PRAGMA index_list(facts)").fetchall()
    index_names = [r[1] for r in rows]
check("idx_facts_content_lower index exists on facts table",
      "idx_facts_content_lower" in index_names,
      f"— indexes found: {index_names}")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_CONTENT,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 1 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 1 TEST PASSED -- safe to commit")
