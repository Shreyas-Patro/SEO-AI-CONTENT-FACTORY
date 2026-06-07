# Fix F7 — Disable / Quarantine Gap-Fill Hallucination in Lead Writer
**Priority:** P2  
**Audit Finding:** Issue B2, B3  
**Files Changed:** `agents/lead_writer.py`, `config_loader.py` (optional — for flag)  
**API Calls Made by Fix:** Fewer (removes one LLM call per gap-section)  
**Estimated Time:** 30 minutes  
**Depends On:** Nothing — fully independent

---

## Problem

`_batched_gap_fill()` in `agents/lead_writer.py:386` is called when outline sections have no matching KB facts. It calls the LLM to generate "plausible estimates" — numbers invented from training data, not from any research document. These estimates get injected into the writer's facts block alongside real KB facts.

The writer is told to label them `[ESTIMATE]`, but:
1. The writer does not reliably maintain the label through a 2500-word article
2. The fact verifier (after F2) will flag every estimate as "unsourced" — which means they generate noise in the verification queue
3. The correct behavior when KB has no data for a section is to write "limited data available" — not to invent numbers

---

## Changes

### Step 1 — Add a `GAP_FILL_ENABLED` flag to `agents/lead_writer.py`

**File:** `agents/lead_writer.py`  
**Location:** Top of the file, after the imports, before `GAP_FILL_SYSTEM_TEMPLATE`.

Add:
```python
# Set to True ONLY if you explicitly want the writer to use LLM-generated estimates
# for outline sections with no KB coverage. Default: False.
# When False, sections with no KB facts get a "limited data" note instead.
GAP_FILL_ENABLED = False
```

---

### Step 2 — Gate the gap-fill call in `_execute()`

**File:** `agents/lead_writer.py`  
**Location:** Lines 149–155, the gap-fill block inside `_execute()`.

**BEFORE:**
```python
        # ── Identify gaps + batched fill ──
        sections_needing_facts = self._identify_fact_gaps(outline, kb_facts)
        gap_facts = {}
        if sections_needing_facts:
            gap_facts = self._batched_gap_fill(
                article["title"], primary_kw, sections_needing_facts, topic
            )
```

**AFTER:**
```python
        # ── Identify gaps ──
        sections_needing_facts = self._identify_fact_gaps(outline, kb_facts)
        gap_facts = {}
        if sections_needing_facts and GAP_FILL_ENABLED:
            gap_facts = self._batched_gap_fill(
                article["title"], primary_kw, sections_needing_facts, topic
            )
        elif sections_needing_facts:
            print(f"  Note: {len(sections_needing_facts)} sections have no KB coverage. "
                  f"Writer will note 'limited data' for: {sections_needing_facts[:3]}")
```

---

### Step 3 — Update `_format_facts_block()` to handle the gap case gracefully

When `GAP_FILL_ENABLED = False` and `sections_needing_facts` is non-empty, we want to tell the writer *which sections lack data* so it can write "limited data available" rather than inventing something.

**File:** `agents/lead_writer.py`  
**Location:** `_format_facts_block()` method (around line 410).

**Add a parameter:**

Change the method signature from:
```python
    def _format_facts_block(self, kb_facts, gap_facts):
```
to:
```python
    def _format_facts_block(self, kb_facts, gap_facts, sections_without_data=None):
```

And update the call site in `_execute()`:
```python
        facts_block = self._format_facts_block(kb_facts, gap_facts, 
                                                sections_needing_facts if not GAP_FILL_ENABLED else [])
```

At the bottom of `_format_facts_block()`, add before `return "\n".join(out)`:
```python
        if sections_without_data:
            out.append("SECTIONS WITH LIMITED KB COVERAGE:")
            out.append("For the following sections, no research data was found in the knowledge base.")
            out.append("Write these sections using publicly available general knowledge and clearly")
            out.append("label any statistics as 'according to local market data' or 'estimated'.")
            out.append("Do NOT invent specific numbers or report names.")
            for s in sections_without_data:
                out.append(f"  - {s}")
            out.append("")
```

---

### Step 4 — Update the writer's CRITICAL RULES in `_execute()` to reinforce no-invent

In the `prompt` string in `_execute()` (around line 199), add to the CRITICAL RULES:

**BEFORE:**
```
9. Cite every statistic inline: [Source: Name, {current_year()}](URL).
```

**AFTER:**
```
9. Cite every statistic inline: [Source: Name, {current_year()}](URL).
   For KB facts, use their exact [Source: ...] tag.
   For general estimates, use: [Source: local market estimate, {current_year()}]
10. For sections labeled "LIMITED KB COVERAGE": write what you know from general knowledge,
    but NEVER invent specific report names, exact figures, or exact percentages.
    Use phrases like "typically", "approximately", "according to local estimates".
```

---

### Step 5 — Keep `_batched_gap_fill()` in the code but mark it clearly

Do NOT delete the function. Keep it so it can be re-enabled by setting `GAP_FILL_ENABLED = True`. Add a docstring explaining when to use it:

```python
    def _batched_gap_fill(self, title, primary_kw, sections, topic):
        """
        ONE LLM call to fill ALL gap sections with generated estimates.
        
        WARNING: These estimates come from the LLM's training data, NOT from any
        research document. After F2 (verifier redesign), every estimate generated here
        will be flagged as "unsourced" by the fact verifier.
        
        Only enable this (GAP_FILL_ENABLED = True) if:
        - You have very thin KB coverage and prefer approximate data to blank sections
        - You understand all gap-fill estimates will appear in the verification queue
        - A human will review and approve every estimate before publishing
        """
        ...rest of existing code...
```

---

## Test to Run

Create `tests/test_fix_f7_no_gapfill.py`:

```python
"""
F7 test: Verify gap-fill is disabled by default and the flag works.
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

from agents.lead_writer import LeadWriterAgent, GAP_FILL_ENABLED

# 1. Flag exists and is False by default
check("GAP_FILL_ENABLED flag exists", "GAP_FILL_ENABLED" in dir(sys.modules["agents.lead_writer"]))
check("GAP_FILL_ENABLED is False by default", GAP_FILL_ENABLED == False,
      f"got: {GAP_FILL_ENABLED}")

# 2. _execute() gates on the flag
src = inspect.getsource(LeadWriterAgent._execute)
check("_execute checks GAP_FILL_ENABLED before calling gap_fill", 
      "GAP_FILL_ENABLED" in src)

# 3. _format_facts_block accepts sections_without_data
sig = inspect.signature(LeadWriterAgent._format_facts_block)
check("_format_facts_block accepts sections_without_data param",
      "sections_without_data" in sig.parameters)

# 4. _batched_gap_fill still exists (not deleted)
check("_batched_gap_fill function still exists (kept for re-enable)",
      hasattr(LeadWriterAgent, "_batched_gap_fill"))

# 5. _format_facts_block includes limited-coverage language when gap-fill is off
src_fmt = inspect.getsource(LeadWriterAgent._format_facts_block)
check("_format_facts_block has LIMITED KB COVERAGE message", 
      "LIMITED KB COVERAGE" in src_fmt or "limited" in src_fmt.lower())

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F7 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F7 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f7_no_gapfill.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Gap-fill by default | Always runs for uncovered sections | Disabled (GAP_FILL_ENABLED = False) |
| Sections with no KB data | Get LLM-generated estimates | Writer told to use "limited data" language |
| LLM calls per article | 1 (writer) + 1 (gap-fill) | 1 (writer only) |
| GAP_FILL_SYSTEM_TEMPLATE | Used automatically | Still in code, only used if flag = True |
| _batched_gap_fill() | Always called | Kept in code, gated by flag |
| Verification queue noise | Gap-fill items added | No new unsourced items from gap-fill |
| Writer quality | May have specific-sounding estimates | Uses "approximately"/"estimated" language |
