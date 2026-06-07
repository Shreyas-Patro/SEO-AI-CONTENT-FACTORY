# Fix F9 — Soften Extractor Filter: Capture All Researcher Facts
**Priority:** P2  
**Audit Finding:** Issue A4  
**Files Changed:** `prompts/fact_extractor.md` (already updated in F1 — this fix adds more nuance), `ingestion/pipeline.py` (minimum statement length)  
**API Calls Made by Fix:** None  
**Estimated Time:** 15 minutes  
**Depends On:** F1 (already updates the prompt — F9 is a refinement on top of F1)

---

## Problem

The current fact extractor drops facts that "have no specifics" (e.g., non-numeric). If a researcher writes "The area has excellent schools nearby including Inventure Academy and Stonehill International", this is likely filtered out because it contains no price/percentage.

Additionally, `ingestion/pipeline.py:188` has a hard minimum length of 20 characters:
```python
if not statement or len(statement) < 20:
    continue
```

F1 already changed the prompt to say "Extract ALL claims. Only drop pure filler." But F9 ensures:
1. The prompt's Drop list is truly minimal (not just softened)
2. The code's minimum length is reduced to 10 (to allow short but valid facts)
3. The LLM is explicitly told that non-numeric facts (school names, hospital names, connectivity descriptions) are valuable

---

## Changes

### Step 1 — Final version of `prompts/fact_extractor.md` Drop clause

F1 already updated the Drop clause. Verify the final version says:

```markdown
Only drop: pure filler ("this is a great area"), obvious marketing adjectives with no content, or sentences that repeat an already-extracted fact verbatim.
```

If F1 has been applied, this is already correct. If not, apply F1 first.

**What MUST NOT be dropped (add examples to the prompt):**

Add this guidance block after the Drop clause in `prompts/fact_extractor.md`:

```markdown
ALWAYS extract (even without numeric values):
- Named schools, hospitals, malls, metro stations, tech parks nearby
- Travel times (e.g. "20 minutes to MG Road")
- Connectivity descriptions (e.g. "served by the Purple Line metro")
- Developer names and project names with locations
- Legal/regulatory facts (e.g. "area falls under BDA jurisdiction")
- Comparison statements (e.g. "more affordable than Koramangala")
```

---

### Step 2 — Reduce minimum statement length in `ingestion/pipeline.py`

F1 already changes this from 20 to 10. Verify this is applied.

**File:** `ingestion/pipeline.py`  
**Location:** The fact loop filter:

```python
if not statement or len(statement) < 10:
    continue
```

Confirm the threshold is 10, not 20.

---

### Step 3 — Add a "non-numeric category" catch in the extraction system

The current `FACT_EXTRACTION_SYSTEM` in `ingestion/pipeline.py` only defines these categories:
```
property | legal | finance | lifestyle | infrastructure | demographic | other
```

Add examples of what goes in each to guide the LLM:

**File:** `prompts/fact_extractor.md`  
Add a category guide below the category field description:

```markdown
  Category guide:
  - property: prices, floor areas, BHK sizes, appreciation rates, project names
  - legal: RERA registration, BDA/BBMP jurisdiction, zoning, FSI limits
  - finance: loan rates, stamp duty, registration charges
  - lifestyle: schools, hospitals, malls, restaurants, parks (name + context)
  - infrastructure: roads, metro lines, flyovers, utilities, travel times
  - demographic: population data, average age, tenant/owner ratios
  - other: anything that doesn't fit above but was written by the researcher
```

---

### Step 4 — Update the inline `FACT_EXTRACTION_SYSTEM` in `ingestion/pipeline.py` to match

The inline fallback constant at line 40 should also have the updated category guide. Add the same category examples to the inline constant so they match.

---

## Test to Run

Create `tests/test_fix_f9_extractor_filter.py`:

```python
"""
F9 test: Verify the extractor does not drop non-numeric facts.
"""
import sys, os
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

print("=== F9 Test: Softened Extractor Filter ===\n")

# 1. Prompt exists and has ALWAYS extract clause
prompt_path = "prompts/fact_extractor.md"
check("fact_extractor.md exists", os.path.exists(prompt_path))
if os.path.exists(prompt_path):
    content = open(prompt_path).read()
    check("Prompt says 'ALWAYS extract'", "ALWAYS extract" in content)
    check("Prompt mentions schools/hospitals as examples", 
          "school" in content.lower() or "hospital" in content.lower())
    check("Prompt does NOT say 'paraphrase'", "paraphrase" not in content.lower(),
          "still says paraphrase — F1 not applied")
    check("Prompt has Drop list (minimal)", "Only drop" in content or "drop" in content.lower())
    
    # Verify the Drop list is minimal (not the old aggressive one)
    bad_phrases = ["Marketing language", "vague claims", "Facts with no specifics"]
    for phrase in bad_phrases:
        check(f"Old aggressive drop phrase removed: '{phrase}'", 
              phrase not in content, f"Still found: '{phrase}'")

# 2. Minimum length in pipeline is 10, not 20
pipeline_src = open("ingestion/pipeline.py").read()
check("pipeline uses len(statement) < 10 (not 20)",
      "< 10" in pipeline_src,
      "still using old len < 20 threshold")
check("pipeline does NOT use len(statement) < 20 anymore",
      "< 20" not in pipeline_src,
      "old threshold still present")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F9 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F9 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f9_extractor_filter.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Drop rule | "Drop if no specifics (e.g. 'the area is nice')" | "Only drop pure filler or verbatim repeats" |
| Non-numeric facts | Often dropped (no price/percentage) | Always extracted (schools, roads, metro, etc.) |
| Minimum statement length | 20 characters | 10 characters |
| Category guide | Not in prompt | Added with examples per category |
| Extraction yield per chunk | Lower (filtered) | Higher (comprehensive) |
| KB coverage | Missing qualitative facts | Includes all researcher-written content |
