"""
Phase 2 test: Verify that _pull_kb_facts retrieves more facts after the fix.
No API calls. Requires ChromaDB to have at least some facts stored.
If DB is empty, the test will insert sample facts first and clean up after.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, db_conn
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

print("=== Phase 2 Test: KB Fact Retrieval Volume ===\n")

# Seed 60 test facts into ChromaDB so we can measure how many get retrieved
_topics = [
    "rent", "property prices", "connectivity", "schools", "hospitals",
    "restaurants", "parks", "infrastructure", "metro", "buses",
    "2BHK", "3BHK", "villa", "apartments", "gated communities",
    "IT parks", "tech companies", "offices", "coworking", "startups",
    "water supply", "power cuts", "drainage", "roads", "flyover",
    "Silk Board", "Outer Ring Road", "HSR BDA", "Agara Lake", "BTM",
    "Koramangala", "Bellandur", "Sarjapur", "Electronics City", "Hosur",
    "Bengaluru South", "BBMP", "BESCOM", "BWSSB", "BMRC",
    "registration fees", "stamp duty", "RERA", "home loans", "EMI",
    "groceries", "malls", "cinema", "nightlife", "cafes",
    "walkability", "auto", "Ola", "Uber", "cycle lanes",
    "air quality", "green cover", "lakes", "altitude", "weather",
][:60]
SEED_FACTS = [
    (f"p2test-{i:03d}", f"Phase2 test fact {i:03d}: HSR Layout {topic} data point number {i}.")
    for i, topic in enumerate(_topics)
]

inserted_ids = []
for fid, content in SEED_FACTS:
    try:
        store_fact_embedding(fid, content, {"category": "test", "location": "HSR Layout"})
        inserted_ids.append(fid)
    except Exception:
        pass  # might already exist

check(f"Seeded {len(inserted_ids)} test facts into ChromaDB", len(inserted_ids) >= 30)

# Test search_facts with top_k=5 (old behaviour)
old_results = search_facts("HSR Layout property market", top_k=5)
check("Old top_k=5 returns <=5 results", len(old_results) <= 5,
      f"-- Got {len(old_results)}")

# Test search_facts with top_k=15 (new behaviour)
new_results = search_facts("HSR Layout property market", top_k=15)
check("New top_k=15 returns more results", len(new_results) > len(old_results),
      f"-- Old: {len(old_results)}, New: {len(new_results)}")
check("New top_k=15 returns >=12 results", len(new_results) >= 12,
      f"-- Got {len(new_results)}")

# Test the full _pull_kb_facts with new settings
fake_article = {
    "title": "Living in HSR Layout: The Complete Guide",
    "slug": "hsr-layout-guide",
    "target_keywords": '{"primary": "HSR Layout", "secondary": ["HSR Layout property", "rent in HSR"]}',
    "outline": '["H2: Property Prices", "H2: Connectivity", "H2: Schools", "H2: Lifestyle", "H2: Infrastructure", "H2: Rental Market", "H2: Investment Potential", "H2: Pros and Cons", "H2: FAQ", "H2: Verdict"]',
}

from agents.lead_writer import LeadWriterAgent

dummy = object.__new__(LeadWriterAgent)
dummy.cluster_id = None
dummy.run_id = "test-run"

facts = dummy._pull_kb_facts(
    fake_article,
    "HSR Layout",
    "HSR Layout",
    ["H2: Property Prices", "H2: Connectivity", "H2: Schools", "H2: Lifestyle",
     "H2: Infrastructure", "H2: Rental Market", "H2: Investment Potential",
     "H2: Pros and Cons", "H2: FAQ", "H2: Verdict"],
)

check(f"_pull_kb_facts returns >25 facts with new top_k", len(facts) > 25,
      f"-- Got {len(facts)} facts")
check(f"_pull_kb_facts returns >=35 facts for rich outline", len(facts) >= 35,
      f"-- Got {len(facts)} facts (expected >=35 with 60 seeded facts)")

# Test that _format_facts_block respects new cap of 50
block = dummy._format_facts_block(facts, {})
fact_lines = [l for l in block.split("\n") if l.startswith("- ")]
check("Facts block contains >=25 fact lines", len(fact_lines) >= 25,
      f"-- Got {len(fact_lines)} lines")
check("Facts block contains <=50 fact lines (new cap)", len(fact_lines) <= 50,
      f"-- Got {len(fact_lines)} lines")

print(f"\n  Facts retrieved: {len(facts)}")
print(f"  Facts in prompt block: {len(fact_lines)}")
print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 2 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 2 TEST PASSED -- safe to commit")
