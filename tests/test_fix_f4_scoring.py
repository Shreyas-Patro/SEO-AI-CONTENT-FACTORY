"""
F4 test: Verify sourced_pct display replaces fact_check_score raw number.
Run from project root: python tests/test_fix_f4_scoring.py
"""
import sys, os, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


print("=== F4 Test: sourced_pct display in output_viewer + article_review ===\n")

ov_src = open("dashboard_components/output_viewer.py", encoding="utf-8").read()
ar_src = open("dashboard_components/article_review.py", encoding="utf-8").read()

# 1. output_viewer: uses fact_check_score with fallback to fact_score
check("output_viewer uses fact_check_score (with fallback)",
      "fact_check_score" in ov_src and "fact_score" in ov_src)

# 2. output_viewer: metric label changed to Facts sourced
check("output_viewer metric label is 'Facts sourced'",
      '"Facts sourced"' in ov_src)

# 3. output_viewer: shows percentage and counts
check("output_viewer shows sourced_pct as percentage (.0%)",
      ":.0%" in ov_src)
check("output_viewer shows sourced_claims_count and total_claims_checked",
      "sourced_claims_count" in ov_src and "total_claims_checked" in ov_src)

# 4. output_viewer: _build_markdown emits sourced_pct frontmatter field
check("_build_markdown emits sourced_pct field",
      "sourced_pct" in ov_src)
check("_build_markdown emits claims_checked field",
      "claims_checked" in ov_src)
check("_build_markdown emits unsourced_claims field",
      "unsourced_claims" in ov_src)

# 5. article_review: _pill thresholds updated (0.80 / 0.60)
check("article_review _pill threshold good >= 0.80",
      "0.80" in ar_src)
check("article_review _pill threshold warn >= 0.60",
      "0.60" in ar_src)
check("article_review _pill no longer uses 0.85 threshold",
      "0.85" not in ar_src)
check("article_review _pill no longer uses 0.7 threshold",
      "v >= 0.7" not in ar_src)

# 6. article_review: Overview tab shows sourced counts
check("article_review Overview uses fact_check_score",
      "fact_check_score" in ar_src)
check("article_review Overview metric label is 'Facts sourced'",
      '"Facts sourced"' in ar_src)

# 7. article_review: sourcing banner present
check("article_review has sourcing error banner (conflicting)",
      "conflicting_claims_count" in ar_src and "st.error" in ar_src)
check("article_review has sourcing warning banner (unsourced)",
      "unsourced_claims_count" in ar_src and "st.warning" in ar_src)
check("article_review has sourcing success banner",
      "sourced from research docs" in ar_src and "st.success" in ar_src)

# 8. article_review expander pill uses fact_check_score
check("article_review expander pill uses fact_check_score with fallback",
      "fact_check_score" in ar_src and "fact_score" in ar_src)

# 9. _build_markdown functional test
import importlib
ov_mod = importlib.import_module("dashboard_components.output_viewer")

sample = {
    "title": "Test Article",
    "slug": "test-article",
    "article_type": "spoke",
    "fact_check_score": 0.8,
    "total_claims_checked": 10,
    "unsourced_claims_count": 2,
    "sourced_claims_count": 8,
    "content_md": "Body text.",
}
md = ov_mod._build_markdown(sample)
check("_build_markdown includes sourced_pct: 0.8",   "sourced_pct: 0.8" in md)
check("_build_markdown includes claims_checked: 10", "claims_checked: 10" in md)
check("_build_markdown includes unsourced_claims: 2", "unsourced_claims: 2" in md)

# 10. _build_markdown omits sourcing fields when no verifier run
sample_empty = {"title": "Empty", "slug": "empty", "content_md": ""}
md_empty = ov_mod._build_markdown(sample_empty)
check("_build_markdown omits sourced_pct when None", "sourced_pct" not in md_empty)
check("_build_markdown omits claims_checked when 0/None", "claims_checked" not in md_empty)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F4 test failed")
    sys.exit(1)
else:
    print("\nPASS — F4 test passed")
