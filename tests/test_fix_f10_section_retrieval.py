"""
F10 test: Verify per-section KB retrieval tags facts with section names.
Run from project root: python tests/test_fix_f10_section_retrieval.py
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


print("=== F10 Test: Per-Section KB Retrieval ===\n")

from agents.lead_writer import LeadWriterAgent

# 1. _pull_kb_facts stores _kb_facts_by_section on self
src = inspect.getsource(LeadWriterAgent._pull_kb_facts)
check("_pull_kb_facts stores _kb_facts_by_section", "_kb_facts_by_section" in src)
check("_pull_kb_facts tags facts with '_section' key",
      "'_section'" in src or '"_section"' in src)
check("_pull_kb_facts has _fetch_dedupe helper", "_fetch_dedupe" in src)
check("_pull_kb_facts runs general queries first", '"general"' in src)
check("_pull_kb_facts loops per-section over outline", "outline[:20]" in src or "outline[:" in src)
check("_pull_kb_facts prints section count", "sections" in src)

# 2. _format_facts_block signature unchanged
sig = inspect.signature(LeadWriterAgent._format_facts_block)
check("_format_facts_block keeps sections_without_data param",
      "sections_without_data" in sig.parameters)

# 3. _format_facts_block uses section grouping
fmt_src = inspect.getsource(LeadWriterAgent._format_facts_block)
check("_format_facts_block reads _kb_facts_by_section via getattr",
      "_kb_facts_by_section" in fmt_src)
check("_format_facts_block labels GENERAL facts",
      "GENERAL (use anywhere)" in fmt_src)
check("_format_facts_block labels section-specific facts",
      "FOR SECTION:" in fmt_src)
check("_format_facts_block has flat fallback when no section data",
      "Flat fallback" in fmt_src or "else:" in fmt_src)
check("_format_facts_block gap_facts block gated on GAP_FILL_ENABLED",
      "GAP_FILL_ENABLED" in fmt_src)

# 4. _format_facts_block functional — section-grouped output
agent = LeadWriterAgent.__new__(LeadWriterAgent)
agent._kb_failed = False
agent._kb_facts_by_section = {
    "general": [
        {"text": "Average rent in HSR Layout is Rs 28,000", "metadata": {"source": "Survey 2025"}},
    ],
    "Connectivity and Transport": [
        {"text": "HSR Layout is 5km from Silk Board metro", "metadata": {"source": "BMTC data"}},
    ],
}
kb_facts = [f for flist in agent._kb_facts_by_section.values() for f in flist]
result = agent._format_facts_block(kb_facts, gap_facts={}, sections_without_data=None)

check("Section-grouped output has GENERAL label", "GENERAL (use anywhere)" in result)
check("Section-grouped output has FOR SECTION label", "FOR SECTION: Connectivity" in result)
check("Section-grouped output has fact text", "Rs 28,000" in result)
check("Section-grouped output has metro fact", "metro" in result)

# 5. Flat fallback when _kb_facts_by_section not set
agent2 = LeadWriterAgent.__new__(LeadWriterAgent)
agent2._kb_failed = False
# Do NOT set _kb_facts_by_section
flat_facts = [{"text": "Flat fact A", "metadata": {}}]
flat_result = agent2._format_facts_block(flat_facts, gap_facts={}, sections_without_data=None)
check("Flat fallback used when no section data", "Flat fact A" in flat_result)
check("Flat fallback does not emit FOR SECTION label", "FOR SECTION:" not in flat_result)

# 6. sections_without_data still emitted correctly
result_gaps = agent._format_facts_block(
    kb_facts, {}, sections_without_data=["Developer History", "Legal Zoning"]
)
check("LIMITED KB COVERAGE section present", "LIMITED KB COVERAGE" in result_gaps)
check("Gap section name listed", "Developer History" in result_gaps)

# 7. ChromaDB availability smoke test
try:
    from db.chroma_ops import search_facts, init_collections
    init_collections()
    results = search_facts("HSR Layout rent prices", top_k=3)
    check("ChromaDB search returns list", isinstance(results, list))
    if results:
        check("Results have 'id' field", "id" in results[0])
        check("Results have 'text' field", "text" in results[0])
except Exception as e:
    print(f"  (ChromaDB search skipped — not populated: {e})")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F10 test failed")
    sys.exit(1)
else:
    print("\nPASS — F10 test passed")
