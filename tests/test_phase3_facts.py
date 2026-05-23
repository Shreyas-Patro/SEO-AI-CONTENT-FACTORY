"""
Phase 3 test: Verify outline coverage expanded to 15 and location filter works.
No API calls. Seeds test facts with known locations.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db
from db.chroma_ops import store_fact_embedding, search_facts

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

print("=== Phase 3 Test: Outline Coverage + Location Filtering ===\n")

# Seed location-tagged facts
HSR_FACTS = [
    (f"p3hsr-{i:02d}", f"Phase3 test HSR fact {i}: HSR Layout specific data point {i}.")
    for i in range(20)
]
KOR_FACTS = [
    (f"p3kor-{i:02d}", f"Phase3 test Koramangala fact {i}: Koramangala specific data point {i}.")
    for i in range(20)
]

for fid, content in HSR_FACTS:
    store_fact_embedding(fid, content, {"category": "test", "location": "HSR Layout"})
for fid, content in KOR_FACTS:
    store_fact_embedding(fid, content, {"category": "test", "location": "Koramangala"})

print("  Seeded 20 HSR Layout facts and 20 Koramangala facts\n")

# Test 1: Location filter returns location-specific facts
hsr_results = search_facts("HSR Layout property", top_k=15,
                            where_filter={"location": "HSR Layout"})
check("Location filter returns HSR-tagged facts", len(hsr_results) >= 5,
      f"-- Got {len(hsr_results)}")

# Test 2: Location filter excludes other locations
if hsr_results:
    non_hsr = [f for f in hsr_results
               if f.get("metadata", {}).get("location", "") == "Koramangala"]
    check("Location filter excludes Koramangala facts", len(non_hsr) == 0,
          f"-- Got {len(non_hsr)} Koramangala facts in HSR query")

# Test 3 & 4: Compare 8-heading vs 15-heading outline retrieval
from agents.lead_writer import LeadWriterAgent
dummy = object.__new__(LeadWriterAgent)
dummy.cluster_id = None
dummy.run_id = "test-run"

long_outline = [f"H2: Section {i}" for i in range(1, 16)]  # 15 headings

eight_heading_outline = long_outline[:8]
facts_8 = dummy._pull_kb_facts(
    {"title": "HSR Layout Guide", "slug": "hsr-layout", "target_keywords": "{}",
     "outline": str(eight_heading_outline)},
    "HSR Layout",
    "HSR Layout",
    eight_heading_outline,
)

fifteen_heading_outline = long_outline[:15]
facts_15 = dummy._pull_kb_facts(
    {"title": "HSR Layout Guide", "slug": "hsr-layout", "target_keywords": "{}",
     "outline": str(fifteen_heading_outline)},
    "HSR Layout",
    "HSR Layout",
    fifteen_heading_outline,
)

check("15-heading query returns >= 8-heading query results",
      len(facts_15) >= len(facts_8),
      f"-- 8 headings: {len(facts_8)}, 15 headings: {len(facts_15)}")

check("15-heading outline retrieves at least 1 fact", len(facts_15) > 0,
      f"-- Got {len(facts_15)}")

# Test 5: Two-pass retrieval — with location filter, result has location-specific facts
hsr_specific = [
    f for f in facts_15
    if f.get("metadata", {}).get("location", "") == "HSR Layout"
]
check("Two-pass retrieval includes location-specific facts",
      len(hsr_specific) > 0,
      f"-- Got {len(hsr_specific)} HSR-tagged facts in result")

# Test 6: Inspect source — outline[:15] must appear in lead_writer source
import inspect
import agents.lead_writer as lw_mod
lw_source = inspect.getsource(lw_mod)
check("lead_writer uses outline[:15] (not outline[:8])",
      "outline[:15]" in lw_source and "outline[:8]" not in lw_source,
      f"-- [:15] present: {'outline[:15]' in lw_source}, [:8] present: {'outline[:8]' in lw_source}")

print(f"\n  Facts with 8 headings: {len(facts_8)}")
print(f"  Facts with 15 headings: {len(facts_15)}")
print(f"  HSR-specific facts in result: {len(hsr_specific)}")
print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 3 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 3 TEST PASSED -- safe to commit")
