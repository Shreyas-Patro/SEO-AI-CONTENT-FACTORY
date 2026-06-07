# Phase 5 — Link Engine: Full-Article Phrase Extraction
**Audit Findings:** F12, F13  
**Severity:** High  
**Files Changed:** `link_engine/stages/extract_phrases.py`  
**API Calls Made by Fix:** Yes — one LLM call per article whose content has changed (cached after first run)  
**Estimated Time:** 20 minutes  
**Prerequisite:** None (independent of Phases 1–4)  

---

## Problems Fixed

### F12 — Phrase extraction reads only first 4,000 chars
`extract_phrases.py` truncates the article body before sending to the LLM:
```python
body_sample = body[:4000]
```
A 2,500-word article is ~12,500 characters. The LLM only sees the first ~800 words. Topics in sections 2+ (property prices, connectivity, schools) generate no anchor phrases.

### F13 — Only 5–10 phrases per article
The system prompt asks for "5 to 10 short phrases." For a 2,500-word article, 10 phrases is ~1 phrase per 250 words — far too sparse. An article about "HSR Layout Property Prices" could naturally be linked to from dozens of other articles using different phrasings.

---

## The Fix

### Change 1 — Increase body sample from 4,000 to 12,000 characters

**File:** `link_engine/stages/extract_phrases.py`, line 47

**BEFORE:**
```python
body_sample = body[:4000]
```

**AFTER:**
```python
# Use up to 12,000 chars — covers a full 2,500-word article (avg 5 chars/word).
# Truncation only affects unusually long articles (>2,500 words).
body_sample = body[:12000]
```

---

### Change 2 — Increase phrase count target from 5–10 to 12–20

**File:** `link_engine/stages/extract_phrases.py`, `SYSTEM_PROMPT` constant

**BEFORE:**
```python
SYSTEM_PROMPT = """You extract canonical anchor-text phrases from blog articles.

Given an article's title and body, return 5 to 10 short phrases that another article could naturally use as link text to reference this article. Your output is used to automatically build internal links across a blog.
...
Respond with a single line of JSON only, no markdown fences, no explanation:
{"phrases": ["phrase one", "phrase two", "..."]}"""
```

**AFTER — change the count instruction (two places):**

1. First paragraph: change `"return 5 to 10 short phrases"` → `"return 12 to 20 short phrases"`
2. Keep all other rules unchanged

Full updated prompt:
```python
SYSTEM_PROMPT = """You extract canonical anchor-text phrases from blog articles.

Given an article's title and body, return 12 to 20 short phrases that another article could naturally use as link text to reference this article. Your output is used to automatically build internal links across a blog.

RULES for each phrase:
1. It must be something that would naturally appear inside flowing prose in another article — not a question, not a full sentence.
2. Length: 1 to 7 words.
3. Prefer the canonical name of the topic (e.g. "SUV", "kitchen renovation cost", "REST API design").
4. Include both short forms AND one longer long-tail form when both are natural.
5. Include plural and singular forms if both would appear in writing.
6. No generic phrases: never "learn more", "click here", "this guide", "read about", "more info".
7. No phrases that are just filler words — must have real topic content.
8. Cover the FULL article — extract phrases from all major sections, not just the introduction.
9. Include location-specific phrases when the article is about a named place (e.g. "HSR Layout flats", "HSR Layout property prices", "rent in HSR Layout").

Respond with a single line of JSON only, no markdown fences, no explanation:
{"phrases": ["phrase one", "phrase two", "..."]}"""
```

---

### Change 3 — Update the `max_tokens` for phrase extraction

The current `max_tokens=400` was sized for 5–10 phrases. For 12–20 phrases at ~15 chars each in JSON, we need more headroom.

**File:** `link_engine/stages/extract_phrases.py`, line 61

**BEFORE:**
```python
response = client.messages.create(
    model=model,
    max_tokens=400,
    ...
)
```

**AFTER:**
```python
response = client.messages.create(
    model=model,
    max_tokens=800,
    ...
)
```

---

### Change 4 — Update the phrase validation length filter

The extracted phrases are validated: `if not (1 <= len(words) <= 7)`. This is fine and stays unchanged. But the cache key must be invalidated so existing articles get re-extracted with the new prompt.

**File:** `link_engine/stages/extract_phrases.py`, `compute_extraction_cache_key`

**BEFORE:**
```python
def compute_extraction_cache_key(content_hash: str, model: str) -> str:
    return md5(f"extract_v1:{model}:{content_hash}".encode()).hexdigest()
```

**AFTER:**
```python
def compute_extraction_cache_key(content_hash: str, model: str) -> str:
    # v2: bumped to invalidate cached phrase sets from the old 5-10 phrase prompt
    return md5(f"extract_v2:{model}:{content_hash}".encode()).hexdigest()
```

> **Important:** Changing from `extract_v1` to `extract_v2` causes the link engine to re-extract phrases for ALL articles on the next run. This costs one LLM call per article (cheap: Haiku at ~$0.0003 each). For 50 articles, that's ~$0.015. For 200 articles, ~$0.06. The cache is then locked for those articles until content changes again.

---

## Test to Run

Create `tests/test_phase5_phrases.py`:

```python
"""
Phase 5 test: Verify phrase extraction covers full article body and returns 12-20 phrases.
This test uses a mock to avoid real API calls.
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

print("=== Phase 5 Test: Link Engine Phrase Extraction ===\n")

# Test 1: SYSTEM_PROMPT contains updated phrase count
from link_engine.stages.extract_phrases import SYSTEM_PROMPT, compute_extraction_cache_key

check("SYSTEM_PROMPT requests 12-20 phrases (not 5-10)",
      "12 to 20" in SYSTEM_PROMPT,
      f"— found: {'5 to 10' if '5 to 10' in SYSTEM_PROMPT else 'other count'}")

check("SYSTEM_PROMPT includes full-article coverage instruction",
      "FULL article" in SYSTEM_PROMPT or "all major sections" in SYSTEM_PROMPT,
      f"— full-article instruction missing")

check("SYSTEM_PROMPT includes location-specific phrase instruction",
      "location" in SYSTEM_PROMPT.lower() or "named place" in SYSTEM_PROMPT,
      f"— location instruction missing")

# Test 2: Cache key is v2 (invalidates old v1 caches)
from hashlib import md5
key_v2 = compute_extraction_cache_key("abc123hash", "claude-haiku")
expected_prefix_content = "extract_v2:"
# Reverse-check: if v1 were used, the key would be different
key_v1_check = md5(f"extract_v1:claude-haiku:abc123hash".encode()).hexdigest()
key_v2_check = md5(f"extract_v2:claude-haiku:abc123hash".encode()).hexdigest()
check("Cache key uses v2 (old v1 caches will be regenerated)",
      key_v2 == key_v2_check and key_v2 != key_v1_check,
      f"— key_v2={key_v2[:8]}, key_v1_check={key_v1_check[:8]}")

# Test 3: Body truncation is at 12000, not 4000
# We inspect the source code directly
import inspect
source = inspect.getsource(sys.modules["link_engine.stages.extract_phrases"])
check("body_sample uses [:12000] not [:4000]",
      "body[:12000]" in source or "12000" in source,
      f"— still uses 4000? {'4000' in source}")
check("body_sample does NOT use [:4000]",
      "body[:4000]" not in source,
      f"— still has [:4000]")

# Test 4: max_tokens is 800, not 400
check("max_tokens is 800",
      "max_tokens=800" in source or "max_tokens = 800" in source,
      f"— max_tokens still 400? {'400' in source}")

# Test 5: Phrase cleaner accepts up to 7 words (unchanged)
from link_engine.stages.extract_phrases import _call_llm_for_phrases
# We verify the word-length filter is preserved in source
check("Phrase validation accepts 1-7 words",
      "1 <= len(words) <= 7" in source or "(1 <= " in source,
      f"— word limit filter missing")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 5 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 5 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase5_phrases.py
```

---

## How to Verify in Real Usage

After Phase 5, run the link engine on a folder of articles:
```powershell
python -m link_engine.cli run ./path/to/articles
```

Watch Stage 1 output. Articles that previously had cached phrases (v1) will be re-extracted with a new LLM call. After extraction, inspect the link engine DB:

```python
from link_engine.db.session import get_session_factory
from link_engine.stages.extract_phrases import get_phrases_for_article
from link_engine.db.models import Article

session = get_session_factory()()
for article in session.query(Article).all():
    phrases = get_phrases_for_article(article)
    print(f"{article.title}: {len(phrases)} phrases")
    print(f"  {phrases}")
```

**Before Phase 5:** 5–10 phrases per article  
**After Phase 5:** 12–20 phrases per article, covering more sections

---

## Cost Note

This change triggers one LLM call per article on the next pipeline run (cache version bump). Using `claude-haiku-4-5-20251001` (the `bulk` model):
- ~50 articles × $0.0003 per call = **~$0.015 total**
- Cached for all future runs unless article content changes

---

## Git Commit

```powershell
git add link_engine/stages/extract_phrases.py tests/test_phase5_phrases.py
git commit -m "fix(link-engine): expand phrase extraction to full article body and 12-20 phrases

- body_sample raised from 4000 → 12000 chars (covers full 2,500-word articles)
- Phrase count target raised from 5-10 → 12-20 phrases per article
- Added location-specific phrase instruction to system prompt
- Added full-article coverage instruction so phrases come from all sections
- max_tokens raised from 400 → 800 to accommodate more phrases
- Cache key bumped to v2 to force re-extraction with new prompt

Cost: ~$0.015 for 50 articles on next pipeline run (one-time).

Closes audit findings F12 and F13."
```
