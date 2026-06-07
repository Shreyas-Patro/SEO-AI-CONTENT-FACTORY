# Phase 9 — Cleanup: Dead Code, Prompt Wire-Up, and Used-In-Articles Tracking
**Audit Findings:** F3, F4, F10, F20  
**Severity:** Low/Medium  
**Files Changed:** `ingestion/pipeline.py`, `db/sqlite_ops.py`, `agents/lead_writer.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 20 minutes  
**Prerequisite:** All previous phases complete  

---

## Problems Fixed

### F3 — `prompts/fact_extractor.md` is dead code
The ingestion pipeline uses a hardcoded inline prompt but the external file is maintained separately. They have diverged. Any edits to the file have zero effect.

**Fix approach:** Wire `ingestion/pipeline.py` to load `prompts/fact_extractor.md` at runtime, and update the inline fallback constant to match the file's current schema. The file becomes the authoritative source.

### F4 — Plausibility check only covers first 20 facts
`sample = all_facts[:20]` — facts 21–N are stored without quality checks.

**Fix:** Increase to 50 (cost-controlled check covers more facts without breaking the bank).

### F10 — Silent ChromaDB failure mode in lead_writer
When ChromaDB fails, the writer silently gets zero facts and falls back entirely to gap-fill hallucination. There is no log warning in the final output that KB was unavailable.

**Fix:** Add a visible warning in the article prompt when KB retrieval fails.

### F20 — `used_in_articles` column never updated
The `facts.used_in_articles TEXT DEFAULT '[]'` column is schema-defined but no code ever updates it. Analytics like "most-cited facts" are impossible.

**Fix:** After the lead writer completes, extract which fact IDs were in `kb_facts` and update their `used_in_articles` column.

---

## The Fixes

### Fix 1 — Wire `prompts/fact_extractor.md` into ingestion pipeline

**File:** `ingestion/pipeline.py`

**Problem:** The file uses schema with `statement` key. The file uses `fact` key. We need to unify.

**Decision:** Keep the inline `FACT_EXTRACTION_SYSTEM` as the authoritative prompt, but load the file as an optional override. If `prompts/fact_extractor.md` exists, use it; otherwise fall back to inline.

Replace the hardcoded `FACT_EXTRACTION_SYSTEM` usage in `ingest_document()`:

**BEFORE (line ~171):**
```python
result = call_llm_json(
    f"Extract facts from this chunk:\n\n{chunk}",
    system=FACT_EXTRACTION_SYSTEM,
    model_role="bulk",
    max_tokens=2000,
)
```

**AFTER:**
```python
# Load prompt from file if available; fall back to inline constant
_fact_system = FACT_EXTRACTION_SYSTEM
try:
    _fact_system = open("prompts/fact_extractor.md", encoding="utf-8").read()
except FileNotFoundError:
    pass

result = call_llm_json(
    f"Extract facts from this chunk:\n\n{chunk}",
    system=_fact_system,
    model_role="bulk",
    max_tokens=2000,
)
```

> **Then update `prompts/fact_extractor.md`** to use the `statement` key schema (matching the inline prompt). OR update the inline parser to handle both `fact` and `statement` keys. The safest approach: update the file to match the inline schema and unify in one commit.

**Update `prompts/fact_extractor.md` to align schema with inline pipeline:**

The file currently outputs:
```json
[{"fact": "...", "citation": "...", "location": "...", "has_number": true, "confidence": 0.9}]
```

The pipeline parser reads:
```python
facts = parsed.get("facts", [])
statement = fact.get("statement", "").strip()
```

These are incompatible. The simplest fix: update `prompts/fact_extractor.md` to use `statement` and wrap in `{"facts": [...]}`. The updated `prompts/fact_extractor.md` should output:

```json
{
  "facts": [
    {
      "statement": "The factual claim here.",
      "entities": {"locations": ["HSR Layout"], "amounts": [], "orgs": []},
      "category": "property",
      "confidence": 0.85,
      "citation_hint": "Source mention if any",
      "numeric_values": [{"value": 28000, "unit": "INR/month"}]
    }
  ]
}
```

Change the response format section of `prompts/fact_extractor.md` to match this schema. Keep the instruction paragraphs at the top.

---

### Fix 2 — Increase plausibility check sample from 20 to 50

**File:** `ingestion/pipeline.py`, line 243

**BEFORE:**
```python
sample = all_facts[:20]
```

**AFTER:**
```python
sample = all_facts[:50]
```

Cost impact: Each plausibility check is one LLM call (`model_role="bulk"` = Haiku). 50 calls at ~$0.0003 each = $0.015 per ingestion run. Acceptable.

---

### Fix 3 — Visible warning when ChromaDB fails in lead_writer

**File:** `agents/lead_writer.py`, `_pull_kb_facts` method

**BEFORE:**
```python
except Exception as e:
    print(f"  Warning: ChromaDB search failed: {e}")
return facts
```

**AFTER:**
```python
except Exception as e:
    print(f"  ⚠️  ChromaDB search failed: {e}")
    print(f"  ⚠️  Article will be written WITHOUT knowledge base facts.")
    print(f"  ⚠️  Check: is ChromaDB initialised? Run init_collections() first.")
    self._kb_failed = True   # flag used by _format_facts_block
return facts
```

Also update `_format_facts_block` to surface the warning in the prompt:

**File:** `agents/lead_writer.py`, `_format_facts_block` method

**BEFORE:**
```python
if not out:
    return "NOTE: Limited research facts. Use approximations and label them 'as of [date]'."
```

**AFTER:**
```python
if not out:
    kb_failed = getattr(self, "_kb_failed", False)
    if kb_failed:
        return ("⚠️ WARNING: Knowledge base unavailable. "
                "ALL facts in this article must be estimated. "
                "Label every statistic as 'approximately' or 'estimated as of {current_year()}'. "
                "Do NOT cite specific reports you cannot verify.")
    return "NOTE: Limited research facts. Use approximations and label them 'as of [date]'."
```

---

### Fix 4 — Track `used_in_articles` when writer completes

**File:** `agents/lead_writer.py`, `_execute` method

After `update_article(...)` is called (after writing), add:

```python
# Track which KB facts were used in this article
try:
    if kb_facts:
        fact_ids = [f.get("id") for f in kb_facts if f.get("id")]
        if fact_ids:
            _mark_facts_used_in_article(fact_ids, article_id)
except Exception:
    pass   # non-critical, don't block the write
```

And add this helper function somewhere in `lead_writer.py` (as a module-level function, not a method):

```python
def _mark_facts_used_in_article(fact_ids: list, article_id: str) -> None:
    """Update used_in_articles for each fact ID — append article_id if not already present."""
    from db.sqlite_ops import get_fact_by_id, update_fact
    import json
    for fid in fact_ids:
        try:
            fact = get_fact_by_id(fid)
            if not fact:
                continue
            used = json.loads(fact.get("used_in_articles", "[]") or "[]")
            if article_id not in used:
                used.append(article_id)
                update_fact(fid, used_in_articles=json.dumps(used))
        except Exception:
            pass
```

> **Note:** `kb_facts` from ChromaDB returns fact IDs in the `id` field. Check that `search_facts` returns `{"id": fact_id, "text": ..., "metadata": ...}` — it does, per `chroma_ops.py` line 81. This is safe.

---

## Test to Run

Create `tests/test_phase9_cleanup.py`:

```python
"""
Phase 9 test: Cleanup — verify prompt wire-up, plausibility sample, and used_in_articles.
No API calls.
"""
import sys, os, json, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, db_conn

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

print("=== Phase 9 Test: Cleanup Verification ===\n")

# Test 1: prompts/fact_extractor.md exists and uses 'statement' key
check("prompts/fact_extractor.md file exists",
      os.path.exists("prompts/fact_extractor.md"))

if os.path.exists("prompts/fact_extractor.md"):
    content = open("prompts/fact_extractor.md", encoding="utf-8").read()
    check("fact_extractor.md uses 'statement' key (aligned with pipeline)",
          '"statement"' in content,
          f"— still uses 'fact' key? {'\"fact\"' in content}")
    check("fact_extractor.md outputs 'facts' wrapper object",
          '"facts"' in content,
          f"— 'facts' wrapper not found")

# Test 2: ingestion/pipeline.py loads the file
import ingestion.pipeline as ing_mod
source = inspect.getsource(ing_mod)
check("ingestion/pipeline.py attempts to load prompts/fact_extractor.md",
      "fact_extractor.md" in source,
      f"— file not referenced in pipeline source")

# Test 3: plausibility sample is 50 not 20
check("Plausibility sample is 50 (not 20)",
      "all_facts[:50]" in source,
      f"— still has [:20]? {'all_facts[:20]' in source}")

# Test 4: _mark_facts_used_in_article exists in lead_writer
import agents.lead_writer as lw_mod
lw_source = inspect.getsource(lw_mod)
check("_mark_facts_used_in_article function exists in lead_writer",
      "_mark_facts_used_in_article" in lw_source)

# Test 5: used_in_articles is actually updated by the function
TEST_FACT_CONTENT = "Phase9 test: HSR Layout stamp duty is 5% as of 2026."
TEST_ARTICLE_ID = "art-phase9test01"

with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_FACT_CONTENT,))
    conn.commit()

fact_id = insert_fact(
    content=TEST_FACT_CONTENT,
    source_url="https://test.com",
    source_title="Phase9 Test",
    category="legal",
    location="Bangalore",
    confidence=0.9,
)

# Call the tracking function directly
from agents.lead_writer import _mark_facts_used_in_article
_mark_facts_used_in_article([fact_id], TEST_ARTICLE_ID)

fact = get_fact_by_id(fact_id)
used = json.loads(fact.get("used_in_articles", "[]") or "[]")
check("used_in_articles updated after writing",
      TEST_ARTICLE_ID in used,
      f"— used={used}")

# Call again — should not double-add
_mark_facts_used_in_article([fact_id], TEST_ARTICLE_ID)
fact2 = get_fact_by_id(fact_id)
used2 = json.loads(fact2.get("used_in_articles", "[]") or "[]")
check("Article ID not duplicated in used_in_articles",
      used2.count(TEST_ARTICLE_ID) == 1,
      f"— count={used2.count(TEST_ARTICLE_ID)}")

# Test 6: lead_writer warning message when KB fails
from agents.lead_writer import LeadWriterAgent
dummy = object.__new__(LeadWriterAgent)
dummy._kb_failed = True
block = dummy._format_facts_block([], {})
check("KB failure warning appears in facts block when _kb_failed=True",
      "WARNING" in block or "unavailable" in block,
      f"— block: {block[:100]}")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_FACT_CONTENT,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 9 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 9 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase9_cleanup.py
```

---

## How to Verify in Real Usage

After Phase 9, ingest a document and write an article. Then:

```python
from db.sqlite_ops import get_facts
facts = get_facts(location="HSR Layout")
for f in facts[:5]:
    print(f["content"][:60], "→ used_in:", f["used_in_articles"])
```

**Before Phase 9:** `used_in_articles` is always `[]`  
**After Phase 9:** Facts used in an article show `["art-abc123"]`

---

## Git Commit

```powershell
git add ingestion/pipeline.py prompts/fact_extractor.md agents/lead_writer.py tests/test_phase9_cleanup.py
git commit -m "fix(cleanup): wire up fact_extractor.md, expand plausibility, track usage

- ingestion/pipeline.py now loads prompts/fact_extractor.md at runtime
  (falls back to inline constant if file missing)
- prompts/fact_extractor.md updated to use 'statement' key schema,
  aligning with what the pipeline parser expects
- Plausibility sample raised from all_facts[:20] → all_facts[:50]
- _mark_facts_used_in_article() added to lead_writer to update
  facts.used_in_articles after each article is written
- ChromaDB failure now logs a visible warning and marks the article
  prompt so the writer knows all facts are estimated

Closes audit findings F3, F4, F10, and used_in_articles gap."
```

---

## Final State After All 9 Phases

| System | Before | After |
|---|---|---|
| Fact dedup | Broken (always False) | Fixed (content match) |
| Facts per article write | ≤25 | ≤50, location-filtered |
| Outline sections queried | First 8 | First 15 |
| Gap-fill sources | Fabricated report names | Clearly labelled estimates |
| Link engine phrases | 5-10 from first 800 words | 12-20 from full article |
| Link engine representation | Title + intro | Title + all headings + intro + conclusion |
| Links per article pair | 1 max | 2 max (configurable) |
| Max outbound links | 6 | 10 |
| Link injections → SQLite | Never | After every cluster_pass |
| `used_in_articles` | Always `[]` | Updated after writing |
| fact_extractor.md | Dead code | Wired and aligned |
| KB failure visibility | Silent | Visible warning |
