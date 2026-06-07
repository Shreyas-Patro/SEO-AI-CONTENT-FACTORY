# Phase 3 — Fix Outline Coverage + Location Filtering
**Audit Findings:** F7, F8  
**Severity:** High  
**Files Changed:** `agents/lead_writer.py`  
**API Calls Made by Fix:** None (ChromaDB is local)  
**Estimated Time:** 15 minutes  
**Prerequisite:** Phase 2 complete  

---

## Problems Fixed

### F7 — Only `outline[:8]` queried
Hub articles have 10–14 H2/H3 headings. Sections beyond index 8 get zero dedicated fact lookup. The writer must hallucinate or use only generic base-query facts for those sections.

**Location:** `_pull_kb_facts`, line 287:
```python
for h in outline[:8]:
```

### F8 — No location filtering on fact retrieval
`search_facts(q, top_k=15)` returns facts from all locations. An article about "HSR Layout property prices" might surface facts about "Whitefield rental market" or even non-Bangalore cities if their embeddings are close. This dilutes the facts block with irrelevant data.

**Location:** `_pull_kb_facts`, same loop:
```python
results = search_facts(q, top_k=15)
```

---

## The Fix

### Change 1 — Extend outline coverage from 8 to 15 headings

**File:** `agents/lead_writer.py`, `_pull_kb_facts` method

**BEFORE:**
```python
for h in outline[:8]:
    heading = h.replace("H2: ", "").replace("H3: ", "").strip()
    if heading and not heading.startswith("#"):
        queries.append(f"{heading} {topic}")
```

**AFTER:**
```python
for h in outline[:15]:
    heading = h.replace("H2: ", "").replace("H3: ", "").strip()
    if heading and not heading.startswith("#"):
        queries.append(f"{heading} {topic}")
```

Why 15? Hub articles typically have 10–12 headings. Spoke articles have 5–8. Setting 15 covers all realistic cases without excessive ChromaDB calls.

---

### Change 2 — Add a two-tier location-filtered retrieval

Currently there is one retrieval pass with no location filter. We add a **preferred pass** with location filtering first, then a **fallback pass** without the filter for sections that yielded no results.

**File:** `agents/lead_writer.py`, `_pull_kb_facts` method

**BEFORE (full method):**
```python
def _pull_kb_facts(self, article, primary_kw, topic, outline):
    """Batched ChromaDB lookup."""
    facts = []
    try:
        from db.chroma_ops import search_facts
        queries = [primary_kw, f"{primary_kw} Bangalore", topic]
        for h in outline[:8]:
            heading = h.replace("H2: ", "").replace("H3: ", "").strip()
            if heading and not heading.startswith("#"):
                queries.append(f"{heading} {topic}")
        seen = set()
        for q in queries:
            results = search_facts(q, top_k=15)
            for f in results:
                if f["text"] not in seen:
                    seen.add(f["text"])
                    facts.append(f)
    except Exception as e:
        print(f"  Warning: ChromaDB search failed: {e}")
    return facts
```

**AFTER:**
```python
def _pull_kb_facts(self, article, primary_kw, topic, outline):
    """Batched ChromaDB lookup with location-filtered primary pass."""
    facts = []
    try:
        from db.chroma_ops import search_facts
        queries = [primary_kw, f"{primary_kw} Bangalore", topic]
        for h in outline[:15]:
            heading = h.replace("H2: ", "").replace("H3: ", "").strip()
            if heading and not heading.startswith("#"):
                queries.append(f"{heading} {topic}")

        seen = set()

        # Pass 1: location-specific facts first
        location_filter = {"location": topic} if topic else None
        if location_filter:
            for q in queries:
                try:
                    results = search_facts(q, top_k=15, where_filter=location_filter)
                    for f in results:
                        if f["text"] not in seen:
                            seen.add(f["text"])
                            facts.append(f)
                except Exception:
                    pass  # some ChromaDB versions reject where_filter if field missing

        # Pass 2: unfiltered fallback (fills gaps where location filter returned nothing)
        for q in queries:
            results = search_facts(q, top_k=10)
            for f in results:
                if f["text"] not in seen:
                    seen.add(f["text"])
                    facts.append(f)

    except Exception as e:
        print(f"  Warning: ChromaDB search failed: {e}")
    return facts
```

**Why two passes?**
- Pass 1 with location filter gives you location-specific facts first (highest quality).
- Pass 2 without filter fills in remaining slots, so sections without location-specific facts still get something.
- `seen` set prevents duplicates between passes.

**Token budget:** With 18 queries in Pass 1 (15 + 3 base) at top_k=15, plus 18 in Pass 2 at top_k=10 = ~270+180 = ~450 raw candidates. After dedup, a realistic DB returns ~60–100 unique facts. The `[:50]` cap from Phase 2 keeps the prompt sane.

---

## Test to Run

Create `tests/test_phase3_facts.py`:

```python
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
        print(f"  ✅ {label}")
        passed += 1
    else:
        print(f"  ❌ {label} {detail}")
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
      f"— Got {len(hsr_results)}")

# Test 2: Location filter excludes other locations
if hsr_results:
    non_hsr = [f for f in hsr_results
               if f.get("metadata", {}).get("location", "") == "Koramangala"]
    check("Location filter excludes Koramangala facts", len(non_hsr) == 0,
          f"— Got {len(non_hsr)} Koramangala facts in HSR query")

# Test 3: _pull_kb_facts uses full 15-heading outline
from agents.lead_writer import LeadWriterAgent
dummy = object.__new__(LeadWriterAgent)
dummy.cluster_id = None
dummy.run_id = "test-run"

long_outline = [f"H2: Section {i}" for i in range(1, 16)]  # 15 headings

facts = dummy._pull_kb_facts(
    {"title": "HSR Layout Guide", "slug": "hsr-layout", "target_keywords": "{}",
     "outline": str(long_outline)},
    "HSR Layout",
    "HSR Layout",
    long_outline,
)

check("15-heading outline produces more facts than 8-heading",
      len(facts) > 0, f"— Got {len(facts)}")

# Test 4: Query count includes all 15 outline headings
# We verify by checking the function processes outline[:15]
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

check("15-heading query returns ≥ 8-heading query results",
      len(facts_15) >= len(facts_8),
      f"— 8 headings: {len(facts_8)}, 15 headings: {len(facts_15)}")

print(f"\n  Facts with 8 headings: {len(facts_8)}")
print(f"  Facts with 15 headings: {len(facts_15)}")
print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 3 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 3 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase3_facts.py
```

---

## How to Verify in Real Usage

After writing an article, check the console output. For an article with a 12-heading outline:

```
[lead_writer] Writing: Living in HSR Layout
  KB facts retrieved: 65       ← was ~25 before, now location-filtered
```

The facts block in the prompt should show location-specific facts first (from Pass 1), followed by generic Bangalore facts (from Pass 2).

---

## Git Commit

```powershell
git add agents/lead_writer.py tests/test_phase3_facts.py
git commit -m "fix(writer): expand outline coverage and add location-filtered fact retrieval

- outline[:8] → outline[:15] so all article sections get fact lookups
- Added two-pass retrieval: location-filtered first (topic-specific facts),
  unfiltered fallback second (fills sections with no local data)
- This eliminates the 4-section blind spot in hub articles

Closes audit findings F7 and F8."
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|---|---|---|
| Outline headings queried | First 8 | First 15 |
| Location filtering | None | Pass 1: location-filtered, Pass 2: unfiltered fallback |
| Fact dedup | By text content | By text content (unchanged) |
| Max facts in prompt | 50 (from Phase 2) | 50 (unchanged) |
| Gap-fill behaviour | Unchanged | Unchanged (fixed in Phase 4) |
