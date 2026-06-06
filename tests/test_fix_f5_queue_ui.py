"""
F5 test: Verify new verification queue helper functions exist and UI updated.
Run from project root: python tests/test_fix_f5_queue_ui.py
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db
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


print("=== F5 Test: Verification Queue UI Helpers ===\n")

# 1. New DB functions exist and are importable
try:
    from db.sqlite_ops import (
        get_verifications_for_article,
        resolve_verification_bulk,
        get_verification_queue_summary,
    )
    check("get_verifications_for_article exists", True)
    check("resolve_verification_bulk exists", True)
    check("get_verification_queue_summary exists", True)
except ImportError as e:
    check("new queue functions importable", False, str(e))

# 2. Summary returns correct shape
summary = get_verification_queue_summary()
check("summary has 'pending' key", "pending" in summary)
check("summary has 'resolved' key", "resolved" in summary)
check("pending count is int", isinstance(summary["pending"], int))
check("resolved count is int", isinstance(summary["resolved"], int))

# 3. get_verifications_for_article returns empty list for unknown ID
result = get_verifications_for_article("nonexistent-article-id-xyz")
check("returns list for unknown ID", isinstance(result, list))
check("returns empty list for unknown ID", len(result) == 0)

# 4. resolve_verification_bulk: empty list doesn't crash
try:
    resolve_verification_bulk([])
    check("resolve_verification_bulk handles empty list", True)
except Exception as e:
    check("resolve_verification_bulk handles empty list", False, str(e))

# 5. Round-trip: insert → fetch → bulk-resolve
from db.sqlite_ops import add_to_verification_queue, get_article, db_conn
with db_conn() as conn:
    row = conn.execute("SELECT id FROM articles LIMIT 1").fetchone()
    test_article_id = row[0] if row else None

if test_article_id:
    vq_id = add_to_verification_queue(
        article_id=test_article_id,
        claim_text="Test claim for F5",
        issue_type="unsourced",
        suggested_correction="",
    )
    items = get_verifications_for_article(test_article_id)
    pending_items = [i for i in items if i.get("status") == "pending"
                     and i.get("claim_text") == "Test claim for F5"]
    check("get_verifications_for_article finds inserted item", len(pending_items) >= 1)

    resolve_verification_bulk([vq_id], resolved_by="test")
    items_after = get_verifications_for_article(test_article_id)
    still_pending = [i for i in items_after if i.get("id") == vq_id
                     and i.get("status") == "pending"]
    check("resolve_verification_bulk resolves items", len(still_pending) == 0)
else:
    print("  (No articles in DB — skipping round-trip tests)")

# 6. ingestion_view has interactive buttons
ingestion_src = open("dashboard_components/ingestion_view.py", encoding="utf-8").read()
check("ingestion_view has 'Mark verified' button", "Mark verified" in ingestion_src)
check("ingestion_view has 'Dismiss' button", "Dismiss" in ingestion_src)
check("ingestion_view has 'Resolve all pending' button", "Resolve all pending" in ingestion_src)
check("ingestion_view uses resolve_verification_bulk", "resolve_verification_bulk" in ingestion_src)
check("ingestion_view groups by article", "by_article" in ingestion_src)
check("ingestion_view shows pending/resolved badge", "pending" in ingestion_src and "resolved" in ingestion_src)

# 7. articles.py has Claims tab
articles_src = open("dashboard/views/articles.py", encoding="utf-8").read()
check("articles.py has Claims tab label", "Claims" in articles_src)
check("articles.py imports get_verifications_for_article", "get_verifications_for_article" in articles_src)
check("articles.py imports resolve_verification", "resolve_verification" in articles_src)
check("articles.py Delete tab shifted to index 5", "view_tabs[5]" in articles_src)
check("articles.py shows unsourced/conflicting claims", "unsourced" in articles_src and "conflicting" in articles_src)
check("articles.py shows sourced_pct metric", "sourced_pct" in articles_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F5 test failed")
    sys.exit(1)
else:
    print("\nPASS — F5 test passed")
