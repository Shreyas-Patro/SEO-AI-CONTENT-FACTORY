"""
F7 test: Verify gap-fill is disabled by default and the flag works.
Run from project root: python tests/test_fix_f7_no_gapfill.py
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


print("=== F7 Test: Gap-Fill Disabled ===\n")

import agents.lead_writer as lw_mod
from agents.lead_writer import LeadWriterAgent, GAP_FILL_ENABLED

# 1. Flag exists and is False by default
check("GAP_FILL_ENABLED flag exists in module", hasattr(lw_mod, "GAP_FILL_ENABLED"))
check("GAP_FILL_ENABLED is False by default", GAP_FILL_ENABLED is False, f"got: {GAP_FILL_ENABLED}")

# 2. _execute() gates on the flag
src = inspect.getsource(LeadWriterAgent._execute)
check("_execute checks GAP_FILL_ENABLED before calling gap_fill", "GAP_FILL_ENABLED" in src)
check("_execute has elif branch for no gap-fill", "elif sections_needing_facts" in src)
check("_execute logs 'limited data' message when gap-fill disabled",
      "limited data" in src or "limited" in src.lower())

# 3. _format_facts_block accepts sections_without_data
sig = inspect.signature(LeadWriterAgent._format_facts_block)
check("_format_facts_block accepts sections_without_data param",
      "sections_without_data" in sig.parameters)

# 4. _batched_gap_fill still exists (not deleted)
check("_batched_gap_fill still exists (kept for re-enable)",
      hasattr(LeadWriterAgent, "_batched_gap_fill"))

# 5. _batched_gap_fill has warning docstring
gf_doc = LeadWriterAgent._batched_gap_fill.__doc__ or ""
check("_batched_gap_fill docstring mentions WARNING", "WARNING" in gf_doc)
check("_batched_gap_fill docstring mentions unsourced", "unsourced" in gf_doc)

# 6. _format_facts_block includes LIMITED KB COVERAGE section
fmt_src = inspect.getsource(LeadWriterAgent._format_facts_block)
check("_format_facts_block emits LIMITED KB COVERAGE header", "LIMITED KB COVERAGE" in fmt_src)
check("_format_facts_block tells writer not to invent numbers", "invent" in fmt_src)
check("_format_facts_block iterates sections_without_data", "sections_without_data" in fmt_src)

# 7. Call site passes sections_needing_facts to _format_facts_block
check("_execute passes sections_without_data to _format_facts_block",
      "sections_needing_facts if not GAP_FILL_ENABLED" in src)

# 8. Critical rules updated — rule about LIMITED KB COVERAGE added
check("Prompt CRITICAL RULES mentions LIMITED KB COVERAGE",
      "LIMITED KB COVERAGE" in src)
check("Prompt CRITICAL RULES says not to invent specific report names",
      "invent specific report names" in src or "NEVER invent" in src)

# 9. _format_facts_block functional test — sections_without_data appears in output
agent = LeadWriterAgent.__new__(LeadWriterAgent)
result = agent._format_facts_block(
    kb_facts=[{"text": "Average rent is Rs 28,000", "metadata": {"source": "Prop survey"}}],
    gap_facts={},
    sections_without_data=["Investment returns", "Developer history"],
)
check("_format_facts_block output contains KB fact", "Rs 28,000" in result)
check("_format_facts_block output contains LIMITED KB COVERAGE", "LIMITED KB COVERAGE" in result)
check("_format_facts_block output lists gap section", "Investment returns" in result)

# 10. When sections_without_data=None, no LIMITED section emitted
result_none = agent._format_facts_block(
    kb_facts=[{"text": "Fact A", "metadata": {}}],
    gap_facts={},
    sections_without_data=None,
)
check("_format_facts_block omits LIMITED section when sections_without_data=None",
      "LIMITED KB COVERAGE" not in result_none)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F7 test failed")
    sys.exit(1)
else:
    print("\nPASS — F7 test passed")
