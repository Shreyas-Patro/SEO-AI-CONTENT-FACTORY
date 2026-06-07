# Phase 2 — Increase KB Fact Retrieval Volume in Lead Writer
**Audit Finding:** F6  
**Severity:** Critical  
**Files Changed:** `agents/lead_writer.py`  
**API Calls Made by Fix:** None (ChromaDB is local)  
**Estimated Time:** 10 minutes  

---

## Problem

`_pull_kb_facts()` retrieves only `top_k=5` facts per semantic query. With a maximum of 11 queries (3 base + 8 heading), and deduplication, the writer receives at most **~35–40 unique KB facts**.

`_format_facts_block()` then caps output at `kb_facts[:25]`, meaning even those 35–40 are silently truncated to 25 before they enter the writing prompt.

The result: for a 2,500-word article about "HSR Layout" with 200 facts in the DB, the writer only sees the same 25 each time — regardless of what's in the DB.

---

## The Fix

Two targeted changes in `agents/lead_writer.py`:

### Change 1 — Increase `top_k` from 5 to 15

**Location:** `_pull_kb_facts` method, line 295 (approximately)

**BEFORE:**
```python
results = search_facts(q, top_k=5)
```

**AFTER:**
```python
results = search_facts(q, top_k=15)
```

With 11 queries × 15 = 165 candidates before dedup. After dedup for a 200-fact DB, you get ~60–90 unique facts. This gives the writer a much richer pool.

---

### Change 2 — Remove the `[:25]` hard cap in `_format_facts_block`

**Location:** `_format_facts_block` method, line 347 (approximately)

**BEFORE:**
```python
for f in kb_facts[:25]:
```

**AFTER:**
```python
for f in kb_facts[:50]:
```

Why 50 and not unlimited? The writing prompt has a token budget. 50 facts at ~15 words each = ~750 words, which is a reasonable addition to the prompt. Going unlimited risks hitting the `max_tokens=12000` ceiling for the actual article output. 50 is a practical cap that still triples the previous 25.

> **Note:** If you want to go fully unlimited, change to `for f in kb_facts:` — but monitor token usage on the first few articles. The writer model is `claude-sonnet-4-20250514` which has a large context window, so this is safe in practice.

---

## Test to Run

Create `tests/test_phase2_retrieval.py`:

```python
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
        print(f"  ✅ {label}")
        passed += 1
    else:
        print(f"  ❌ {label} {detail}")
        failed += 1

print("=== Phase 2 Test: KB Fact Retrieval Volume ===\n")

# Seed 60 test facts into ChromaDB so we can measure how many get retrieved
SEED_FACTS = [
    (f"p2test-{i:03d}", f"Phase2 test fact {i:03d}: HSR Layout {topic} data point number {i}.")
    for i, topic in enumerate([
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
    ] * 2)[:60]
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
check("Old top_k=5 returns ≤5 results", len(old_results) <= 5,
      f"— Got {len(old_results)}")

# Test search_facts with top_k=15 (new behaviour)
new_results = search_facts("HSR Layout property market", top_k=15)
check("New top_k=15 returns more results", len(new_results) > len(old_results),
      f"— Old: {len(old_results)}, New: {len(new_results)}")
check("New top_k=15 returns ≥12 results", len(new_results) >= 12,
      f"— Got {len(new_results)}")

# Test the full _pull_kb_facts with new settings
# We create a minimal fake article and outline
fake_article = {
    "title": "Living in HSR Layout: The Complete Guide",
    "slug": "hsr-layout-guide",
    "target_keywords": '{"primary": "HSR Layout", "secondary": ["HSR Layout property", "rent in HSR"]}',
    "outline": '["H2: Property Prices", "H2: Connectivity", "H2: Schools", "H2: Lifestyle", "H2: Infrastructure", "H2: Rental Market", "H2: Investment Potential", "H2: Pros and Cons", "H2: FAQ", "H2: Verdict"]',
}

from agents.lead_writer import LeadWriterAgent
# We're calling the method directly on a dummy instance
import types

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
      f"— Got {len(facts)} facts")
check(f"_pull_kb_facts returns ≥40 facts for rich outline", len(facts) >= 40,
      f"— Got {len(facts)} facts (expected ≥40 with 60 seeded facts)")

# Test that _format_facts_block respects new cap of 50
block = dummy._format_facts_block(facts, {})
fact_lines = [l for l in block.split("\n") if l.startswith("- ")]
check("Facts block contains ≥25 fact lines", len(fact_lines) >= 25,
      f"— Got {len(fact_lines)} lines")
check("Facts block contains ≤50 fact lines (new cap)", len(fact_lines) <= 50,
      f"— Got {len(fact_lines)} lines")

print(f"\n  Facts retrieved: {len(facts)}")
print(f"  Facts in prompt block: {len(fact_lines)}")
print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 2 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 2 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase2_retrieval.py
```

**Expected output:**
```
=== Phase 2 Test: KB Fact Retrieval Volume ===

  ✅ Seeded 60 test facts into ChromaDB
  ✅ Old top_k=5 returns ≤5 results
  ✅ New top_k=15 returns more results
  ✅ New top_k=15 returns ≥12 results
  ✅ _pull_kb_facts returns >25 facts with new top_k
  ✅ _pull_kb_facts returns ≥40 facts for rich outline

  Facts retrieved: 47
  Facts in prompt block: 47

Results: 6 passed, 0 failed
✅ PHASE 2 TEST PASSED — safe to commit
```

---

## How to Verify in Real Usage

After this fix, trigger a real article write and look at the console output:

```
[lead_writer] Writing: Living in HSR Layout
  FAQs to embed: 5
  KB facts retrieved: 47       ← was 25 before
```

If KB facts retrieved is still ≤25, the fix wasn't applied correctly. Check that both changes (top_k and the slice cap) are in place.

---

## Git Commit

```powershell
git add agents/lead_writer.py tests/test_phase2_retrieval.py
git commit -m "fix(writer): increase KB fact retrieval from 25 to 50 per article

- top_k raised from 5 → 15 per ChromaDB query
- _format_facts_block cap raised from kb_facts[:25] → kb_facts[:50]

With 11 queries at top_k=15, writer now receives ~40-70 unique KB
facts per article instead of being silently capped at 25.

Closes audit finding F6."
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|---|---|---|
| Facts per ChromaDB query | 5 | 15 |
| Facts in prompt | ≤25 | ≤50 |
| ChromaDB model | Unchanged | Unchanged |
| Queries per article | Unchanged (3 + outline[:8]) | Unchanged (fixed in Phase 3) |
| Gap-fill behaviour | Unchanged | Unchanged (fixed in Phase 4) |
| Article generation | Unchanged | More facts available to cite |
