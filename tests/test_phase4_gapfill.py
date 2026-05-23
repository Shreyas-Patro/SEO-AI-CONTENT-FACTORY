"""
Phase 4 test: Gap detection fires less often (better synonyms) and
gap-fill label is clearly marked as estimate.
No API calls.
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
        print(f"  [PASS] {label}")
        passed += 1
    else:
        print(f"  [FAIL] {label} {detail}")
        failed += 1

print("=== Phase 4 Test: Gap Detection and Gap-Fill Label ===\n")

from agents.lead_writer import LeadWriterAgent, GAP_FILL_SYSTEM_TEMPLATE
dummy = object.__new__(LeadWriterAgent)

# Test 1: Section with synonym-covered facts is NOT flagged as a gap
facts_with_prices = [
    {"text": "The average flat price in HSR Layout is Rs 8,500 per sq ft.", "metadata": {}},
    {"text": "HSR Layout rental rates for 2BHK are around Rs 28,000 per month.", "metadata": {}},
    {"text": "Property appreciation in HSR Layout has been 12% annually.", "metadata": {}},
]

outline_with_cost = ["H2: Property Cost in HSR Layout", "H2: Connectivity to IT Hubs"]
gaps = dummy._identify_fact_gaps(outline_with_cost, facts_with_prices)

check("'Cost' heading NOT flagged as gap when price/rate facts exist",
      "Property Cost in HSR Layout" not in gaps,
      f"-- gaps found: {gaps}")

# Test 2: Section with truly zero related facts IS a gap
outline_with_unknown = ["H2: Scuba Diving Opportunities"]
gaps2 = dummy._identify_fact_gaps(outline_with_unknown, facts_with_prices)
check("Irrelevant heading IS flagged as gap",
      "Scuba Diving Opportunities" in gaps2,
      f"-- gaps found: {gaps2}")

# Test 3: Empty KB causes no gaps (returns empty, no crash)
gaps3 = dummy._identify_fact_gaps(["H2: Property Prices"], [])
check("Empty KB returns empty gaps list (no crash)", gaps3 == [],
      f"-- returned: {gaps3}")

# Test 4: Connectivity heading with transport/metro facts is NOT a gap
facts_with_transport = [
    {"text": "The metro station at HSR Layout is 2 km away.", "metadata": {}},
    {"text": "Bus routes 500C and 401 connect HSR to MG Road.", "metadata": {}},
]
gaps4 = dummy._identify_fact_gaps(["H2: Connectivity and Transport"], facts_with_transport)
check("'Connectivity' heading NOT flagged when metro/bus facts exist",
      "Connectivity and Transport" not in gaps4,
      f"-- gaps found: {gaps4}")

# Test 5: GAP_FILL_SYSTEM_TEMPLATE no longer positively instructs citing report names
# (Names may still appear in a NEVER-cite prohibition — that's correct)
check("Gap-fill template does not instruct LLM to cite 'Knight Frank'",
      "Always include a source attribution" not in GAP_FILL_SYSTEM_TEMPLATE,
      f"-- old 'Always include' line still present")
check("Gap-fill template explicitly forbids named report citations",
      "NEVER cite" in GAP_FILL_SYSTEM_TEMPLATE,
      f"-- NEVER cite instruction not found")

# Test 6: GAP_FILL_SYSTEM_TEMPLATE requires estimate sourcing
check("Gap-fill template requires estimate sourcing",
      "local market estimates" in GAP_FILL_SYSTEM_TEMPLATE or
      "approximate" in GAP_FILL_SYSTEM_TEMPLATE,
      f"-- source guidance not found")

# Test 7: _format_facts_block labels gap-fill facts as ESTIMATE
gap_facts_sample = {
    "Property Costs": [
        {"fact": "Average 2BHK flat price is Rs 80 lakh.", "source": "local market estimates 2026"}
    ]
}
block = dummy._format_facts_block([], gap_facts_sample)
check("Gap-fill facts labelled as ESTIMATE in block",
      "ESTIMATE" in block,
      f"-- label not found in block")
check("Gap-fill section header warns writer about approximations",
      "approximate" in block.lower() or "estimate" in block.lower(),
      f"-- warning not found in block")

# Test 8: Verified KB facts still labelled as Source (not ESTIMATE)
kb_facts_sample = [
    {"text": "HSR Layout has excellent metro connectivity.", "metadata": {"source": "research_doc.md"}}
]
kb_block = dummy._format_facts_block(kb_facts_sample, {})
check("KB facts still use [Source:] label (not ESTIMATE)",
      "[Source:" in kb_block and "ESTIMATE" not in kb_block,
      f"-- block: {kb_block[:120]}")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 4 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 4 TEST PASSED -- safe to commit")
