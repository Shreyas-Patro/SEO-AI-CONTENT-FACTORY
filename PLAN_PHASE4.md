# Phase 4 — Fix Gap-Fill Hallucination
**Audit Findings:** F9, F11  
**Severity:** High  
**Files Changed:** `agents/lead_writer.py`  
**API Calls Made by Fix:** None (logic change only — gap-fill still calls LLM when needed, but less often)  
**Estimated Time:** 20 minutes  
**Prerequisite:** Phase 3 complete  

---

## Problems Fixed

### F9 — Gap-fill generates hallucinated citations
When `_identify_fact_gaps` finds a section that "lacks" facts, `_batched_gap_fill` is called. That function asks the LLM to produce data points with attributions like "Knight Frank Q1 {YEAR}" — but these are **LLM inventions**, not from actual reports. They appear in the article as credible citations.

### F11 — Gap detection is coarse and over-fires
`_identify_fact_gaps` concatenates the first 200 chars of each retrieved fact into one string, then does plain word overlap against heading keywords:

```python
kb_text = " ".join([f.get("text", "")[:200] for f in kb_facts]).lower()
hits = sum(1 for w in keywords if w in kb_text)
if hits < max(1, len(keywords) // 3):
    gaps.append(heading)
```

This fires too often: "property costs" heading with keywords `["property", "costs"]` will search for those exact words in the fact text. But a fact saying "average flat price is ₹8,500/sq ft" mentions neither "property" nor "costs" literally, so the section is incorrectly flagged as a gap.

---

## The Fix

### Change 1 — Improve gap detection with multi-word and synonym matching

**File:** `agents/lead_writer.py`, `_identify_fact_gaps` method

**BEFORE:**
```python
def _identify_fact_gaps(self, outline, kb_facts):
    if not outline:
        return []
    kb_text = " ".join([f.get("text", "")[:200] for f in kb_facts]).lower()
    gaps = []
    for h in outline:
        heading = h.replace("H2: ", "").replace("H3: ", "").strip()
        if not heading or heading.startswith("#"):
            continue
        keywords = [w.lower() for w in heading.split() if len(w) > 4]
        if not keywords:
            continue
        hits = sum(1 for w in keywords if w in kb_text)
        if hits < max(1, len(keywords) // 3):
            gaps.append(heading)
    return gaps[:8]
```

**AFTER:**
```python
def _identify_fact_gaps(self, outline, kb_facts):
    if not outline or not kb_facts:
        return []
    # Use full fact text, not truncated at 200 chars
    kb_text = " ".join([f.get("text", "") for f in kb_facts]).lower()
    # Simple synonym map for common Bangalore real estate headings
    _synonyms = {
        "cost": ["price", "rate", "rent", "fee", "charge", "lakh", "crore"],
        "price": ["cost", "rate", "rent", "lakh", "crore", "psf", "sq ft"],
        "rent": ["rental", "lease", "monthly", "tenancy"],
        "connectivity": ["transport", "metro", "bus", "road", "commute", "travel"],
        "school": ["education", "college", "university", "institution"],
        "hospital": ["healthcare", "clinic", "medical", "doctor"],
        "lifestyle": ["restaurant", "cafe", "mall", "park", "leisure"],
        "infrastructure": ["road", "water", "power", "drainage", "civic"],
        "invest": ["return", "appreciation", "yield", "capital", "roi"],
    }
    gaps = []
    for h in outline:
        heading = h.replace("H2: ", "").replace("H3: ", "").strip()
        if not heading or heading.startswith("#"):
            continue
        keywords = [w.lower() for w in heading.split() if len(w) > 3]
        if not keywords:
            continue
        # Expand keywords with synonyms
        expanded = set(keywords)
        for kw in keywords:
            for base, syns in _synonyms.items():
                if base in kw or kw in base:
                    expanded.update(syns)
        hits = sum(1 for w in expanded if w in kb_text)
        # Require at least 1 hit from 3+ expanded terms before flagging as a gap
        if hits < 1:
            gaps.append(heading)
    return gaps[:8]
```

Key improvements:
- Uses full fact text (not truncated at 200 chars)
- Expands keywords with domain synonyms so "cost" finds facts containing "price", "rate", etc.
- Requires zero hits (not `< max(1, len//3)`) before flagging — i.e., only flags sections with absolutely no related facts

---

### Change 2 — Add a "DB-first" note to gap-fill prompt and label LLM-generated facts clearly

**File:** `agents/lead_writer.py`, `GAP_FILL_SYSTEM_TEMPLATE` constant (top of file)

**BEFORE:**
```python
GAP_FILL_SYSTEM_TEMPLATE = """You are a research assistant for Canvas Homes (Bangalore real estate).

You are given a list of outline sections that need supporting facts. For EACH section,
provide 2-4 specific data points the writer can cite.

Rules:
- All data must be plausible for Bangalore real estate as of {YEAR_RANGE}
- Always include a source attribution: "BBMP {YEAR}", "RERA Karnataka {YEAR}", "Knight Frank Q1 {YEAR}", "JLL India {YEAR}", "Anarock Research {YEAR}"
...
```

**AFTER:**
```python
GAP_FILL_SYSTEM_TEMPLATE = """You are a research assistant for Canvas Homes (Bangalore real estate).

You are given a list of outline sections that need supporting facts. For EACH section,
provide 2-4 specific data points the writer can cite.

IMPORTANT: These facts are for editorial guidance only. The writer MUST label any fact
from this response as "approximate" or "estimated" — never as a verified citation.
Do NOT invent specific report names or claim these come from real publications.

Rules:
- All data must be plausible for Bangalore real estate as of {YEAR_RANGE}
- For source, use ONLY: "local market estimates", "industry estimates {YEAR}", or "approximate as of {YEAR}"
- NEVER cite "Knight Frank", "JLL", "Anarock", or any specific report by name — those citations are for verified KB facts only
- Use British Indian English: "flat" not "apartment", "locality" not "neighborhood", "lakh"/"crore"
- NEVER use em-dashes (—). Use commas, semicolons, or full stops.
- If you cannot supply a plausible estimate for a section, return "needs_external_research" for that section

Return STRICT JSON only:
{{
  "facts_by_section": {{
    "Section heading 1": [
      {{"fact": "...", "source": "local market estimates {YEAR}"}},
      {{"fact": "...", "source": "approximate as of {YEAR}"}}
    ]
  }}
}}"""
```

---

### Change 3 — Label gap-fill facts differently in the prompt block

**File:** `agents/lead_writer.py`, `_format_facts_block` method

**BEFORE:**
```python
if gap_facts:
    out.append("GAP-FILL FACTS (cite source given):")
    for section, facts in gap_facts.items():
        out.append(f"  Section: {section}")
        for f in (facts or []):
            if isinstance(f, dict):
                out.append(f"    - {f.get('fact','')} [Source: {f.get('source','')}]")
```

**AFTER:**
```python
if gap_facts:
    out.append("GAP-FILL ESTIMATES (approximate only — label these as 'estimated' or 'approximately', never as verified citations):")
    for section, facts in gap_facts.items():
        out.append(f"  Section: {section}")
        for f in (facts or []):
            if isinstance(f, dict):
                out.append(f"    - {f.get('fact','')} [ESTIMATE — {f.get('source','')}]")
```

This makes it explicit to the writer model that gap-fill content is approximate, reducing the chance it writes fabricated citations as fact.

---

## Test to Run

Create `tests/test_phase4_gapfill.py`:

```python
"""
Phase 4 test: Gap detection fires less often (better synonyms) and
gap-fill label is clearly marked as estimate.
No API calls.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db
from db.chroma_ops import store_fact_embedding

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

print("=== Phase 4 Test: Gap Detection and Gap-Fill Label ===\n")

from agents.lead_writer import LeadWriterAgent, GAP_FILL_SYSTEM_TEMPLATE
dummy = object.__new__(LeadWriterAgent)

# Test 1: Gap detection - section with synonym-covered facts is NOT a gap
facts_with_prices = [
    {"text": "The average flat price in HSR Layout is ₹8,500 per sq ft.", "metadata": {}},
    {"text": "HSR Layout rental rates for 2BHK are around ₹28,000 per month.", "metadata": {}},
    {"text": "Property appreciation in HSR Layout has been 12% annually.", "metadata": {}},
]

outline_with_cost = ["H2: Property Cost in HSR Layout", "H2: Connectivity to IT Hubs"]
gaps = dummy._identify_fact_gaps(outline_with_cost, facts_with_prices)

check("'Cost' heading NOT flagged as gap when price/rate facts exist",
      "Property Cost in HSR Layout" not in gaps,
      f"— gaps found: {gaps}")

# Test 2: Section with truly zero related facts IS a gap
outline_with_unknown = ["H2: Scuba Diving Opportunities"]
gaps2 = dummy._identify_fact_gaps(outline_with_unknown, facts_with_prices)
check("Irrelevant heading IS flagged as gap",
      "Scuba Diving Opportunities" in gaps2,
      f"— gaps found: {gaps2}")

# Test 3: Empty KB causes no gaps (returns empty, no crash)
gaps3 = dummy._identify_fact_gaps(["H2: Property Prices"], [])
check("Empty KB returns empty gaps list (no crash)", gaps3 == [],
      f"— returned: {gaps3}")

# Test 4: GAP_FILL_SYSTEM_TEMPLATE no longer mentions report names
forbidden_phrases = ["Knight Frank", "JLL India", "Anarock Research"]
for phrase in forbidden_phrases:
    check(f"Gap-fill template does not mention '{phrase}'",
          phrase not in GAP_FILL_SYSTEM_TEMPLATE,
          f"— still found '{phrase}' in template")

# Test 5: GAP_FILL_SYSTEM_TEMPLATE requires 'estimate' sourcing
check("Gap-fill template requires 'estimates' sourcing",
      "local market estimates" in GAP_FILL_SYSTEM_TEMPLATE or
      "approximate" in GAP_FILL_SYSTEM_TEMPLATE,
      f"— source guidance not found")

# Test 6: _format_facts_block labels gap-fill facts as ESTIMATE
gap_facts_sample = {
    "Property Costs": [
        {"fact": "Average 2BHK flat price is ₹80 lakh.", "source": "local market estimates 2026"}
    ]
}
block = dummy._format_facts_block([], gap_facts_sample)
check("Gap-fill facts labelled as ESTIMATE in block",
      "ESTIMATE" in block,
      f"— label not found in block")
check("Gap-fill section header warns writer",
      "approximate" in block.lower() or "estimate" in block.lower(),
      f"— warning not found in block")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 4 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 4 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase4_gapfill.py
```

---

## How to Verify in Real Usage

Run a real article write and check whether the facts block shows fewer `[ESTIMATE]` lines than before:

```
FACTS FROM OUR KNOWLEDGE BASE (verified — use with citations):
- Average rent in HSR Layout for 2BHK is ₹28,000/month [Source: research_doc.md]
...

GAP-FILL ESTIMATES (approximate only — label these as 'estimated'...):
  Section: Restaurant Scene         ← only shows up for truly unresearched sections
    - HSR Layout has ~200 restaurants [ESTIMATE — local market estimates 2026]
```

If you see no `GAP-FILL ESTIMATES` section at all, that means all sections were covered by KB facts — this is the ideal state after good research ingestion.

---

## Git Commit

```powershell
git add agents/lead_writer.py tests/test_phase4_gapfill.py
git commit -m "fix(writer): reduce gap-fill hallucination and label estimates clearly

- _identify_fact_gaps now uses full fact text + synonym expansion,
  reducing false-gap detection for sections like 'Property Cost'
  where facts use 'price'/'rate' vocabulary
- GAP_FILL_SYSTEM_TEMPLATE no longer instructs LLM to cite specific
  report names (Knight Frank, JLL, Anarock) — uses 'estimates' only
- _format_facts_block labels gap-fill facts with [ESTIMATE] so the
  writer model knows not to treat them as verified citations

Closes audit findings F9 and F11."
```
