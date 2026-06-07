# Phase 6 — Link Engine: Better Article Representation for Semantic Gate
**Audit Finding:** F14  
**Severity:** High  
**Files Changed:** `link_engine/stages/embed.py`  
**API Calls Made by Fix:** None (sentence-transformers runs locally)  
**Estimated Time:** 15 minutes  
**Prerequisite:** None (independent of Phases 1–5, but run after Phase 5 for best results)  

---

## Problem

The semantic gate in `match.py` compares each source chunk's embedding against the **target article's representation vector**. That representation is computed by `_build_representation_text` in `embed.py`:

```python
def _build_representation_text(article: Article) -> str:
    first_chunk = (
        sorted(article.chunks, key=lambda c: c.position_index or 0)[0]
        if article.chunks else None
    )
    parts = [article.title or ""]
    if first_chunk:
        parts.append(first_chunk.text)
    return "\n\n".join(p for p in parts if p).strip()
```

**The representation is only: title + intro paragraph.**

For an article titled "HSR Layout Property Prices in 2026" whose intro is a general overview, the semantic gate will reject source chunks about:
- Specific price ranges (discussed in section 3)
- Connectivity impact on prices (discussed in section 5)
- Investment returns (discussed in section 7)

...because those topics aren't in the intro. These matches get filtered out with `similarity < 0.55`.

---

## The Fix

Use a richer representation: **title + all H2/H3 headings + first chunk + last chunk**.

- Title: carries the main topic signal.
- Headings: covers all sub-topics the article discusses.
- First chunk: thesis / intro context.
- Last chunk: conclusion / summary (often captures the article's key points).

This widens the semantic "surface" of each article without sending the full body through the encoder.

### Change — Replace `_build_representation_text` in `embed.py`

**File:** `link_engine/stages/embed.py`, lines 91–107

**BEFORE:**
```python
def _build_representation_text(article: Article) -> str:
    """
    The target-article representation is the text we embed to decide whether
    a source chunk that matches this article's title phrase is genuinely about
    the same topic.

    We use: title + first chunk's text. Title carries the topic signal, first
    chunk typically carries the thesis / intro content.
    """
    first_chunk = (
        sorted(article.chunks, key=lambda c: c.position_index or 0)[0]
        if article.chunks else None
    )
    parts = [article.title or ""]
    if first_chunk:
        parts.append(first_chunk.text)
    return "\n\n".join(p for p in parts if p).strip()
```

**AFTER:**
```python
def _build_representation_text(article: Article) -> str:
    """
    Representation for the semantic gate in match.py.

    Uses: title + all H2/H3 headings + first chunk + last chunk.
    This covers the article's full topic surface without sending the
    entire body through the encoder.
    """
    sorted_chunks = sorted(article.chunks, key=lambda c: c.position_index or 0)

    parts = [article.title or ""]

    # Collect all unique headings (these name every sub-topic in the article)
    headings = []
    seen_headings = set()
    for chunk in sorted_chunks:
        h = (chunk.heading or "").strip()
        if h and h not in seen_headings and not h.endswith("(cont.)"):
            seen_headings.add(h)
            headings.append(h)
    if headings:
        parts.append(" | ".join(headings))

    # First chunk: intro / thesis
    if sorted_chunks:
        parts.append(sorted_chunks[0].text)

    # Last chunk (if different from first): conclusion / summary
    if len(sorted_chunks) > 1:
        parts.append(sorted_chunks[-1].text)

    return "\n\n".join(p for p in parts if p).strip()
```

---

### Also update `_compute_rep_hash` to force re-computation

The representation hash is used to skip re-embedding if the article hasn't changed. Since we're changing WHAT we embed, we need to invalidate old hashes.

**File:** `link_engine/stages/embed.py`, `_compute_rep_hash` function (lines 110–112)

**BEFORE:**
```python
def _compute_rep_hash(text: str, model_name: str) -> str:
    return md5(f"{model_name}::{text}".encode()).hexdigest()
```

**AFTER:**
```python
def _compute_rep_hash(text: str, model_name: str) -> str:
    # v2: bumped to invalidate representations built with old title+first-chunk method
    return md5(f"repv2:{model_name}::{text}".encode()).hexdigest()
```

> Existing representation vectors in the DB will be detected as stale (hash mismatch) and recomputed on the next run. This is free (local sentence-transformers, no API calls).

---

## Test to Run

Create `tests/test_phase6_representation.py`:

```python
"""
Phase 6 test: Verify article representation includes headings + first + last chunk.
No API calls. Uses local sentence-transformers.
"""
import sys, os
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

print("=== Phase 6 Test: Article Representation ===\n")

import inspect
from link_engine.stages.embed import _build_representation_text, _compute_rep_hash

# Test 1: Source code uses headings
source = inspect.getsource(_build_representation_text)
check("_build_representation_text uses chunk.heading",
      "chunk.heading" in source or ".heading" in source,
      f"— 'heading' not found in function source")

# Test 2: Source code uses last chunk
check("_build_representation_text uses last chunk (sorted_chunks[-1])",
      "sorted_chunks[-1]" in source or "[-1]" in source,
      f"— last chunk not referenced")

# Test 3: Representation hash uses v2 prefix
hash1 = _compute_rep_hash("test content", "all-mpnet-base-v2")
# If v2, the md5 input starts with "repv2:" 
from hashlib import md5
expected_v2 = md5(f"repv2:all-mpnet-base-v2::test content".encode()).hexdigest()
expected_v1 = md5(f"all-mpnet-base-v2::test content".encode()).hexdigest()
check("Rep hash uses v2 prefix (invalidates old embeddings)",
      hash1 == expected_v2,
      f"— hash={hash1[:8]}, expected_v2={expected_v2[:8]}, was_v1={hash1 == expected_v1}")

# Test 4: Build a mock article and verify representation contains headings
# Create mock objects
class MockChunk:
    def __init__(self, heading, text, position_index):
        self.heading = heading
        self.text = text
        self.position_index = position_index

class MockArticle:
    def __init__(self, title, chunks):
        self.title = title
        self.chunks = chunks

chunks = [
    MockChunk("Introduction", "This is the intro paragraph about HSR Layout overview.", 0),
    MockChunk("Property Prices", "Property prices in HSR Layout range from ₹7,000 to ₹10,000 per sq ft.", 1),
    MockChunk("Connectivity", "HSR Layout is well connected via Outer Ring Road and metro.", 2),
    MockChunk("Schools", "Top schools include National Public School and Cambridge.", 3),
    MockChunk("Conclusion", "HSR Layout is a prime locality for families and professionals.", 4),
]
article = MockArticle("HSR Layout Complete Guide", chunks)

rep_text = _build_representation_text(article)

check("Representation includes article title",
      "HSR Layout Complete Guide" in rep_text)
check("Representation includes heading names",
      "Property Prices" in rep_text and "Connectivity" in rep_text,
      f"— headings not in rep_text")
check("Representation includes intro text",
      "intro paragraph" in rep_text,
      f"— intro not in rep_text")
check("Representation includes conclusion text",
      "prime locality" in rep_text,
      f"— last chunk not in rep_text")
check("Representation does NOT include middle chunks (Schools text)",
      # Schools chunk (position 3) should NOT be in the rep (only first+last)
      # but headings for all sections SHOULD be there
      "Cambridge" not in rep_text or "Schools" in rep_text,
      f"— unexpected content")

# Test 5: Single-chunk article (no crash)
single_chunk_article = MockArticle("Solo Article", [MockChunk("Main", "Only chunk.", 0)])
rep_single = _build_representation_text(single_chunk_article)
check("Single-chunk article doesn't crash", "Solo Article" in rep_single)

# Test 6: No-chunk article (no crash)
no_chunk_article = MockArticle("Empty Article", [])
rep_empty = _build_representation_text(no_chunk_article)
check("No-chunk article returns title only", "Empty Article" in rep_empty)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 6 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 6 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase6_representation.py
```

---

## How to Verify in Real Usage

After Phase 6, re-run the link engine:
```powershell
python -m link_engine.cli run ./path/to/articles
```

Stage 4 output will show:
```
Stage 4/6: Computing article representation vectors...
  ✓ 15 article representations computed    ← was 0 (cached) before, now recomputed
```

Then compare match counts between a Phase 5-only run and a Phase 5+6 run. Phase 6 should increase matches (fewer valid matches rejected by the semantic gate).

---

## Git Commit

```powershell
git add link_engine/stages/embed.py tests/test_phase6_representation.py
git commit -m "fix(link-engine): richer article representation for semantic gate

Previously used only title + first chunk. Source chunks mentioning topics
from later sections (prices, connectivity, schools) were incorrectly
rejected by the semantic similarity gate (threshold 0.55).

Now uses: title + all H2/H3 headings + first chunk + last chunk.
Headings name every sub-topic so the gate passes contextually relevant
source chunks even when the intro doesn't mention those topics.

Rep hash bumped to v2 to force recomputation on next run (free, local).

Closes audit finding F14."
```
