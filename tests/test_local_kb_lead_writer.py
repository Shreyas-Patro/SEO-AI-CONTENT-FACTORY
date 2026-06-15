"""Test: Lead writer switches to run-scoped mode when INGESTED_FACT_IDS in state."""
import sys, os, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: Lead Writer Run-Scoped Mode ===\n")

from agents.lead_writer import LeadWriterAgent

src = inspect.getsource(LeadWriterAgent._pull_kb_facts)

# 1. _pull_kb_facts checks for INGESTED_FACT_IDS in state
check("_pull_kb_facts checks StateKeys.INGESTED_FACT_IDS",
      "INGESTED_FACT_IDS" in src)

# 2. _pull_kb_facts routes to run-scoped helper when present
check("_pull_kb_facts calls _pull_run_scoped_facts when flag set",
      "_pull_run_scoped_facts" in src)

# 3. _pull_kb_facts falls back to global KB when flag absent
check("_pull_kb_facts calls _pull_global_kb_facts as fallback",
      "_pull_global_kb_facts" in src)

# 4. _pull_run_scoped_facts exists
check("_pull_run_scoped_facts method exists",
      hasattr(LeadWriterAgent, "_pull_run_scoped_facts"))

# 5. _pull_global_kb_facts exists (renamed original)
check("_pull_global_kb_facts method exists",
      hasattr(LeadWriterAgent, "_pull_global_kb_facts"))

# 6. _organize_facts_by_section exists
check("_organize_facts_by_section method exists",
      hasattr(LeadWriterAgent, "_organize_facts_by_section"))

# 7. _pull_run_scoped_facts uses get_facts_by_run (SQL, not ChromaDB)
run_src = inspect.getsource(LeadWriterAgent._pull_run_scoped_facts)
check("_pull_run_scoped_facts uses get_facts_by_run", "get_facts_by_run" in run_src)
check("_pull_run_scoped_facts does NOT call search_facts (ChromaDB)",
      "search_facts" not in run_src)

# 8. _organize_facts_by_section does keyword matching (no ChromaDB calls)
org_src = inspect.getsource(LeadWriterAgent._organize_facts_by_section)
check("_organize_facts_by_section does not call search_facts",
      "search_facts" not in org_src)

# 9. Functional: _organize_facts_by_section assigns facts to sections
agent = LeadWriterAgent.__new__(LeadWriterAgent)
facts_raw = [
    {"id": "f1", "content": "Price of 3BHK is Rs 1.2 crore", "category": "property",
     "location": "Sattva", "source_title": "doc.pdf"},
    {"id": "f2", "content": "Metro connectivity is excellent", "category": "infrastructure",
     "location": "Sattva", "source_title": "doc.pdf"},
    {"id": "f3", "content": "Developer has 80 projects in Bangalore", "category": "other",
     "location": "Sattva", "source_title": "doc.pdf"},
]
outline = ["H2: Price and Cost", "H2: Connectivity", "H2: Developer Background"]
result = agent._organize_facts_by_section(facts_raw, outline)
check("_organize_facts_by_section returns dict with 'general' key", "general" in result)
check("price fact assigned to price section",
      any(f["id"] == "f1" for f in result.get("Price and Cost", [])))
check("connectivity fact assigned to connectivity section",
      any(f["id"] == "f2" for f in result.get("Connectivity", [])))

# 10. _pull_kb_facts signature accepts state parameter
sig = inspect.signature(LeadWriterAgent._pull_kb_facts)
check("_pull_kb_facts accepts state parameter", "state" in sig.parameters)

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
