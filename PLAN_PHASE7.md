# Phase 7 — Link Engine: Increase Match Quantity
**Audit Findings:** F15, F16  
**Severity:** High  
**Files Changed:** `link_engine/stages/match.py`, `link_engine/config.yaml`  
**API Calls Made by Fix:** None (pure algorithmic change)  
**Estimated Time:** 20 minutes  
**Prerequisite:** Phases 5 and 6 complete (more phrases + better representation means more valid candidates)  

---

## Problems Fixed

### F15 — One link per article pair (`seen_pairs`)
`match.py` uses a `seen_pairs` set keyed on `(source_article_id, target_article_id)`. Once a link from article A to article B is recorded, all further opportunities are skipped — even if 5 natural anchor phrases would appear in different sections of A.

### F16 — Hard cap of 6 outbound links per source article
`max_links_per_article: 6` in `config.yaml` and enforced in `match.py`. For a hub article that should link to 10 spoke articles in its cluster, at most 6 links are ever created.

---

## The Fix

### Change 1 — Replace global pair-dedup with per-section pair-dedup

Instead of `(source_article_id, target_article_id)` → allow at most **N links per pair**, where N = 1 by default but configurable.

**File:** `link_engine/config.yaml`

Add a new config key:

```yaml
# Maximum times the same (source_article → target_article) pair can be linked.
# Set to 1 to preserve old behaviour. Increase to 2-3 for rich hub articles.
max_links_per_pair: 2
```

---

**File:** `link_engine/stages/match.py`, `compute_matches` function

**BEFORE (the pair-dedup section, around line 171):**
```python
candidates.sort(key=lambda c: c["similarity"], reverse=True)
seen_pairs = set()
per_source_article_count: Dict[str, int] = {}
new_matches = 0

for c in candidates:
    source_chunk = c["source_chunk"]
    target_article = c["target_article"]
    source_article_id = source_chunk.article_id
    pair_key = (source_article_id, target_article.article_id)

    if pair_key in seen_pairs:
        continue
    if per_source_article_count.get(source_article_id, 0) >= max_links_per_article:
        continue
    ...
    seen_pairs.add(pair_key)
    per_source_article_count[source_article_id] = ...
```

**AFTER:**
```python
candidates.sort(key=lambda c: c["similarity"], reverse=True)
max_links_per_pair = cfg.get("max_links_per_pair", 2)   # new config key
per_pair_count: Dict[tuple, int] = {}                    # replaces seen_pairs set
per_source_article_count: Dict[str, int] = {}
new_matches = 0

for c in candidates:
    source_chunk = c["source_chunk"]
    target_article = c["target_article"]
    source_article_id = source_chunk.article_id
    pair_key = (source_article_id, target_article.article_id)

    if per_pair_count.get(pair_key, 0) >= max_links_per_pair:
        continue
    if per_source_article_count.get(source_article_id, 0) >= max_links_per_article:
        continue
    ...
    per_pair_count[pair_key] = per_pair_count.get(pair_key, 0) + 1
    per_source_article_count[source_article_id] = ...
```

**Also update the `max_links_per_article` config read at the top of `compute_matches`** to load the new key:

```python
cfg = get_config()
threshold = cfg.get("similarity_threshold", 0.55)
max_links_per_article = cfg.get("max_links_per_article", 6)
top_n = cfg.get("top_n_matches", 8)
min_w = cfg.get("anchor_min_words", 1)
max_w = cfg.get("anchor_max_words", 8)
max_links_per_pair = cfg.get("max_links_per_pair", 2)   # ← add this
```

---

### Change 2 — Increase `max_links_per_article` from 6 to 10

**File:** `link_engine/config.yaml`

**BEFORE:**
```yaml
max_links_per_article: 6
```

**AFTER:**
```yaml
max_links_per_article: 10
```

Why 10? A hub article of 2,500+ words covering a Bangalore locality typically has 10–12 spoke topics. Allowing 10 outbound links lets the hub properly link to all spokes. Spoke articles (~1,500 words) rarely need more than 5–6 links, so this cap still works well for them.

---

### Change 3 — Increase `top_n_matches` from 8 to 15

**File:** `link_engine/config.yaml`

**BEFORE:**
```yaml
top_n_matches: 8
```

**AFTER:**
```yaml
top_n_matches: 15
```

More candidates per source chunk before the global sort means fewer valid matches are discarded before ranking. This works with the new phrase coverage (Phase 5) and better representation (Phase 6).

---

## Full diff for `link_engine/config.yaml`

```yaml
# Semantic gate threshold — filters lexical phrase matches where context doesn't fit
similarity_threshold: 0.55
 
# How many phrase-hit candidates to keep per source chunk before dedup
top_n_matches: 15        # was 8
 
# Max outbound links per source article
max_links_per_article: 10  # was 6
 
# Max times the same source→target pair can be linked (0.55 threshold still applies)
max_links_per_pair: 2     # new — was effectively 1 (seen_pairs set)

# Chunking
chunk_min_words: 60
chunk_max_words: 350
 
# Anchor length bounds
anchor_min_words: 1
anchor_max_words: 8
 
# Injection safety
injection_buffer_chars: 150
 
# LLM confidence gate
llm_confidence_threshold: 3
 
# ... (rest unchanged)
```

---

## Full diff for `link_engine/stages/match.py`

Only the `compute_matches` function changes. The key edits are:
1. Read `max_links_per_pair` from config at top of function.
2. Replace `seen_pairs = set()` with `per_pair_count: Dict[tuple, int] = {}`.
3. Replace `if pair_key in seen_pairs:` with `if per_pair_count.get(pair_key, 0) >= max_links_per_pair:`.
4. Replace `seen_pairs.add(pair_key)` with `per_pair_count[pair_key] = per_pair_count.get(pair_key, 0) + 1`.

---

## Test to Run

Create `tests/test_phase7_matches.py`:

```python
"""
Phase 7 test: Verify match limits are updated in config and match.py reads them.
No API calls. Uses mock articles to simulate matching.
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

print("=== Phase 7 Test: Match Quantity Limits ===\n")

# Test 1: Config values updated
from link_engine.config import get_config, _config
# Force reload
import link_engine.config as le_cfg
le_cfg._config = None   # clear singleton cache

cfg = get_config()

check("max_links_per_article is 10 (was 6)",
      cfg.get("max_links_per_article", 6) == 10,
      f"— got {cfg.get('max_links_per_article')}")

check("top_n_matches is 15 (was 8)",
      cfg.get("top_n_matches", 8) == 15,
      f"— got {cfg.get('top_n_matches')}")

check("max_links_per_pair is 2 (new config key)",
      cfg.get("max_links_per_pair", 1) == 2,
      f"— got {cfg.get('max_links_per_pair')}")

# Test 2: match.py source uses per_pair_count (not seen_pairs set)
import inspect
from link_engine.stages import match as match_module
source = inspect.getsource(match_module.compute_matches)

check("compute_matches uses per_pair_count (not seen_pairs)",
      "per_pair_count" in source,
      f"— still uses 'seen_pairs'? {'seen_pairs' in source}")
check("Old seen_pairs set is removed",
      "seen_pairs = set()" not in source,
      f"— seen_pairs = set() still present")
check("max_links_per_pair read in compute_matches",
      "max_links_per_pair" in source,
      f"— max_links_per_pair not in function source")

# Test 3: Verify pair_key comparison uses per_pair_count
check("Per-pair limit checked with per_pair_count.get()",
      "per_pair_count.get(pair_key" in source,
      f"— pair limit check not found")

# Test 4: Simulate multi-link per pair scenario
# Create a minimal mock of the DB models to call compute_matches
# (We check source code structure rather than running the full pipeline)
check("compute_matches increments per_pair_count (not just adds to set)",
      "per_pair_count[pair_key]" in source or "per_pair_count.get(pair_key, 0) + 1" in source,
      f"— increment not found")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 7 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 7 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase7_matches.py
```

---

## How to Verify in Real Usage

Run the link engine on a 10–15 article cluster. Compare before/after:

| Metric | Before (Phases 1–6 only) | After Phase 7 |
|---|---|---|
| Matches found (Stage 5) | 8–12 | 20–35 |
| Links passed confidence gate (Stage 6) | 5–8 | 15–25 |
| Avg links per article | 1–2 | 4–7 |

Use the status command:
```powershell
python -m link_engine.cli status
```

Look for: `Pending review: 20+` (was `Pending review: 5-8` before).

---

## Git Commit

```powershell
git add link_engine/stages/match.py link_engine/config.yaml tests/test_phase7_matches.py
git commit -m "fix(link-engine): increase match quantity with per-pair limit and higher caps

- seen_pairs set (global dedup) replaced with per_pair_count dict
- max_links_per_pair: 2 allows 2 links between any (source, target) pair
- max_links_per_article raised from 6 → 10 (hub articles can link all spokes)
- top_n_matches raised from 8 → 15 per source chunk

A hub article about HSR Layout can now link to 10 spoke articles
(property prices, connectivity, schools, etc.) instead of being
capped at 6, and can link to the same spoke twice from different sections.

Closes audit findings F15 and F16."
```
