"""
F6 test: Verify the output_viewer has the Fact Check tab.
Run from project root: python tests/test_fix_f6_fact_check_tab.py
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


print("=== F6 Test: Fact Check Tab in Output Viewer ===\n")

from dashboard_components import output_viewer

# 1. _render_fact_check_tab function exists
check("_render_fact_check_tab function exists",
      hasattr(output_viewer, "_render_fact_check_tab"))

# 2. _render_article_card now has 4 tabs
src = inspect.getsource(output_viewer._render_article_card)
check("_render_article_card unpacks t1, t2, t3, t4", "t1, t2, t3, t4" in src)
check("Fact Check tab label present", "Fact Check" in src)
check("_render_fact_check_tab called from card", "_render_fact_check_tab" in src)

# 3. _render_fact_check_tab internals
ft_src = inspect.getsource(output_viewer._render_fact_check_tab)
check("uses resolve_verification", "resolve_verification" in ft_src)
check("uses get_verifications_for_article", "get_verifications_for_article" in ft_src)
check("shows progress bar", "st.progress" in ft_src)
check("shows sourced metric", "sourced_n" in ft_src)
check("shows unsourced metric", "unsourced_n" in ft_src)
check("shows conflicting metric", "conflicting_n" in ft_src)
check("STATUS_ICON dict present", "STATUS_ICON" in ft_src)
check("shows verbatim_quote", "verbatim_quote" in ft_src)
check("get_fact_by_id called for verbatim", "get_fact_by_id" in ft_src)
check("Mark as verified button present", "Mark as verified" in ft_src)
check("filter selectbox present", "filter_status" in ft_src)
check("conflicting claims auto-expanded", "conflicting" in ft_src and "expanded=" in ft_src)
check("queue summary at bottom", "pending_q" in ft_src and "resolved_q" in ft_src)

# 4. Source-level check on file
ov_src = open("dashboard_components/output_viewer.py", encoding="utf-8").read()
check("output_viewer.py has 4-tab assignment", "t1, t2, t3, t4 = st.tabs" in ov_src)
check("output_viewer.py has Fact Check label string", '"🔍 Fact Check"' in ov_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F6 test failed")
    sys.exit(1)
else:
    print("\nPASS — F6 test passed")
