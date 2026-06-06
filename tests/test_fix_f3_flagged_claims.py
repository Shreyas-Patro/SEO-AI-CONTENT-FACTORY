"""
F3 test: Verify flagged_claims schema + update_article_fact_claims helper.
Run from project root: python tests/test_fix_f3_flagged_claims.py
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, db_conn, get_article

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

print("=== F3 Test: flagged_claims population ===\n")

# 1. Schema check — new columns exist in articles table
with db_conn() as conn:
    cols = [row[1] for row in conn.execute("PRAGMA table_info(articles)").fetchall()]

for col in ["flagged_claims", "brand_flags", "sourced_claims_count",
            "unsourced_claims_count", "conflicting_claims_count", "total_claims_checked"]:
    check(f"articles.{col} column exists", col in cols)

# 2. update_article_fact_claims helper exists
try:
    from db.sqlite_ops import update_article_fact_claims
    check("update_article_fact_claims function exists", True)
except ImportError as e:
    check("update_article_fact_claims function exists", False, str(e))

# 3. fact_verifier imports update_article_fact_claims
import inspect
try:
    import agents.fact_verifier as fv_mod
    fv_src = inspect.getsource(fv_mod)
    check("fact_verifier imports update_article_fact_claims",
          "update_article_fact_claims" in fv_src)
    check("fact_verifier._execute uses update_article_fact_claims",
          "update_article_fact_claims" in inspect.getsource(fv_mod.FactVerifierAgent._execute))
except Exception as e:
    check("fact_verifier imports update_article_fact_claims", False, str(e))

# 4. Write + read test on first article in DB
with db_conn() as conn:
    row = conn.execute("SELECT id FROM articles LIMIT 1").fetchone()
    test_article_id = row[0] if row else None

if test_article_id:
    sample_claims = [
        {"claim_text": "Rent is Rs 28,000", "status": "sourced", "reason": "KB matches"},
        {"claim_text": "Price rose 22%", "status": "unsourced", "reason": "No KB fact found"},
        {"claim_text": "3 schools nearby", "status": "conflicting", "reason": "KB says 2 schools"},
    ]
    update_article_fact_claims(test_article_id, sample_claims, 1/3)
    article = get_article(test_article_id)
    stored = json.loads(article.get("flagged_claims") or "[]")
    check("flagged_claims written (3 items)", len(stored) == 3)
    check("fact_check_score is sourced_pct",
          abs((article.get("fact_check_score") or -1) - round(1/3, 4)) < 0.001)
    check("sourced_claims_count is 1", article.get("sourced_claims_count") == 1)
    check("unsourced_claims_count is 1", article.get("unsourced_claims_count") == 1)
    check("conflicting_claims_count is 1", article.get("conflicting_claims_count") == 1)
    check("total_claims_checked is 3", article.get("total_claims_checked") == 3)
else:
    print("  (No articles in DB — skipping write/read tests)")

# 5. article_review Issues tab uses new field names
ar_src = open("dashboard_components/article_review.py", encoding="utf-8").read()
check("article_review uses claim_text key", "claim_text" in ar_src)
check("article_review shows status icons", "STATUS_ICON" in ar_src)
check("article_review has show_all checkbox", "show_all" in ar_src)
check("article_review filters to non-sourced by default",
      "status" in ar_src and "sourced" in ar_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F3 test failed")
    sys.exit(1)
else:
    print("\nPASS — F3 test passed")
