# Three Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix three issues in the blog content pipeline: (1) injected links use `https://alldoors.in/blogs` as base URL, (2) fact gap-fill and KB searches append "Bangalore" when the topic is a location, (3) articles are capped at 2500 words for hubs and 2000 for all other types.

**Architecture:**
- Fix 1 touches `config.yaml` (add `base_url`) and `link_engine/stages/inject.py` (prepend base URL to relative target URLs at injection time).
- Fix 2 touches `agents/lead_writer.py` — `_pull_kb_facts` adds a `"{topic} Bangalore"` query and `_batched_gap_fill` appends ", Bangalore" to the topic context when Bangalore is not already present.
- Fix 3 touches `agents/lead_writer.py` (cap word targets, update prompt, fix auto-extend), `prompts/content_architect.md` (update word count ranges), `prompts/lead_writer.md` (add no-repetition + max word instruction), and `prompts/rewriter.md` (allow shortening).

**Tech Stack:** Python, SQLAlchemy, YAML config, Markdown prompts.

---

## Task 1: Fix injected link base URL

**Files:**
- Modify: `config.yaml` — add `base_url` under `link_engine`
- Modify: `link_engine/stages/inject.py:136` — prepend base URL to relative target URLs

### Context

Currently, articles are ingested with URLs from their frontmatter `url` field, which defaults to `/{slug}` (e.g., `/whitefield-guide`). When a link is injected, `link_target = target_url` becomes a relative URL like `/whitefield-guide`. The fix prepends `https://alldoors.in/blogs` to any relative URL at injection time.

- [ ] **Step 1: Add base_url to config.yaml**

In `config.yaml`, under the `link_engine:` block (currently ends at `anchor_max_words: 8`), add one line:

```yaml
link_engine:
  similarity_threshold: 0.55
  max_links_per_article: 10
  top_n_matches: 15
  max_links_per_pair: 2
  llm_confidence_threshold: 3
  embedding_model: "all-mpnet-base-v2"
  output_dir: "outputs/link_engine"
  injection_buffer_chars: 150
  anchor_min_words: 1
  anchor_max_words: 8
  base_url: "https://alldoors.in/blogs"   # <-- ADD THIS LINE
```

- [ ] **Step 2: Use base_url in inject.py**

In `link_engine/stages/inject.py`, find the block around line 136:

```python
# The link points to the target article. If you want section anchoring,
# uncomment the slug logic below.
link_target = target_url
```

Replace it with:

```python
# Prepend the site base URL to relative paths so injected links are absolute.
base_url = cfg.get("base_url", "").rstrip("/")
if base_url and target_url.startswith("/"):
    link_target = base_url + target_url
else:
    link_target = target_url
```

- [ ] **Step 3: Verify manually**

Open `link_engine/stages/inject.py` and confirm the new block is there. Confirm `config.yaml` has the new `base_url` key.

- [ ] **Step 4: Commit**

```bash
git add config.yaml link_engine/stages/inject.py
git commit -m "fix(link-engine): prepend https://alldoors.in/blogs to injected links"
```

---

## Task 2: Append "Bangalore" to location gap-fill and KB searches

**Files:**
- Modify: `agents/lead_writer.py` — two methods: `_pull_kb_facts` and `_batched_gap_fill`

### Context

When the topic is a Bangalore locality (e.g., "Whitefield"), the ChromaDB queries use only `"Whitefield"` as a search term, missing location-specific context. The LLM gap-fill prompt also passes just `"Whitefield"` as the topic. Adding ", Bangalore" ensures searches are location-scoped.

- [ ] **Step 1: Add `_ensure_bangalore` helper in lead_writer.py**

In `agents/lead_writer.py`, after the `_strip_em_dashes` function definition (around line 68), add this helper:

```python
def _ensure_bangalore(text: str) -> str:
    """Append ', Bangalore' to a location string if not already present."""
    if not text:
        return text
    if "bangalore" in text.lower():
        return text
    return f"{text}, Bangalore"
```

- [ ] **Step 2: Use it in `_pull_kb_facts`**

In `_pull_kb_facts` (around line 316), find:

```python
queries = [primary_kw, f"{primary_kw} Bangalore", topic]
```

Change to:

```python
queries = [primary_kw, f"{primary_kw} Bangalore", topic, _ensure_bangalore(topic)]
```

(The deduplication logic via `seen` set already handles duplicates if topic already contains Bangalore.)

- [ ] **Step 3: Use it in `_batched_gap_fill`**

In `_batched_gap_fill` (around line 386), find:

```python
        prompt = f"""Article title: {title}
Primary keyword: {primary_kw}
Topic context: {topic}
Current year: {current_year()}
```

Change to:

```python
        prompt = f"""Article title: {title}
Primary keyword: {primary_kw}
Topic context: {_ensure_bangalore(topic)}
Current year: {current_year()}
```

- [ ] **Step 4: Verify by reading the file**

Open `agents/lead_writer.py` and confirm all three changes are present (helper function, `_pull_kb_facts` query list, `_batched_gap_fill` prompt).

- [ ] **Step 5: Commit**

```bash
git add agents/lead_writer.py
git commit -m "fix(lead-writer): append Bangalore to gap-fill and KB search queries for location topics"
```

---

## Task 3: Enforce article word count caps and no-repetition

**Files:**
- Modify: `agents/lead_writer.py` — cap word targets, update prompt, fix auto-extend
- Modify: `prompts/content_architect.md` — update word count guidance
- Modify: `prompts/lead_writer.md` — add max word count + no-repetition rule
- Modify: `prompts/rewriter.md` — allow trimming if article is too long

### Context

The content architect can plan word targets as high as 4000+ words. The writer takes those targets as minimum, then auto-extends if below 85%. This causes hub articles at 3500–4500+ words with repeated information. We cap hubs at 2500 and all others at 2000, communicate both min and max to the LLM, and stop auto-extending past the max.

### Step 3a: Update content_architect.md word count ranges

- [ ] **Step 3a-1: Edit content_architect.md**

In `prompts/content_architect.md`, find:

```
1. Every cluster MUST have atleast 1-2 hub articles (2000-3000 words, comprehensive pillar content) which should refernce atleast 5 or 6 other articles from th cluster.
2. Every cluster MUST have 6-10 spoke articles (1500-2000 words, focused sub-topics)
3. Every cluster SHOULD have 2-4 sub-spoke articles (800-1500 words, long-tail targets)
```

Replace with:

```
1. Every cluster MUST have atleast 1-2 hub articles (1800-2500 words MAX, comprehensive pillar content) which should reference atleast 5 or 6 other articles from the cluster.
2. Every cluster MUST have 6-10 spoke articles (1400-2000 words MAX, focused sub-topics)
3. Every cluster SHOULD have 2-4 sub-spoke articles (800-1400 words MAX, long-tail targets)
```

- [ ] **Step 3a-2: Verify the edit in content_architect.md**

Read `prompts/content_architect.md` and confirm the new ranges are present.

### Step 3b: Update lead_writer.md system prompt

- [ ] **Step 3b-1: Add max word count and no-repetition rules to lead_writer.md**

In `prompts/lead_writer.md`, find the `## STRUCTURAL REQUIREMENTS` section. After item 6 ("End with an actionable..."), add:

```markdown
7. **WORD COUNT LIMIT:** Never exceed the maximum word count given in your article spec. Stop adding content once you reach the maximum. Do not pad with summaries, recaps, or restated points.
8. **NO REPETITION:** Every section must introduce new information. Do not restate, rephrase, or summarise content that already appeared earlier in the article. If you catch yourself repeating a point, cut it.
```

- [ ] **Step 3b-2: Verify the edit in lead_writer.md**

Open `prompts/lead_writer.md` and confirm items 7 and 8 are present.

### Step 3c: Update rewriter.md to allow trimming

- [ ] **Step 3c-1: Edit rewriter.md**

In `prompts/rewriter.md`, find:

```
- Do NOT shorten the article — keep word count ≥ original
```

Replace with:

```
- If the article is over its word count limit, trim it to fit — remove repeated or padded sections
- Otherwise keep word count ≥ original
```

- [ ] **Step 3c-2: Verify the edit**

Read `prompts/rewriter.md` and confirm the change is present.

### Step 3d: Cap word_target and fix auto-extend in lead_writer.py

- [ ] **Step 3d-1: Add word count cap constants**

In `agents/lead_writer.py`, after the `GAP_FILL_SYSTEM_TEMPLATE` string (around line 65, before `_strip_em_dashes`), add:

```python
# Hard caps: hub articles ≤ 2500 words, all others ≤ 2000 words
_MAX_WORDS_HUB = 2500
_MAX_WORDS_OTHER = 2000
_MIN_WORDS = 800
```

- [ ] **Step 3d-2: Add a `_get_word_limits` helper**

Right after the cap constants, add:

```python
def _get_word_limits(article_type: str):
    """Return (min_words, max_words) based on article type."""
    article_type = (article_type or "spoke").lower()
    max_words = _MAX_WORDS_HUB if article_type == "hub" else _MAX_WORDS_OTHER
    return _MIN_WORDS, max_words
```

- [ ] **Step 3d-3: Replace word_target computation in `_execute`**

In `_execute` (around line 130), find:

```python
        word_target = article_spec.get("word_count_target", 2500) if article_spec else 2500
```

Replace with:

```python
        article_type = article.get("article_type", "spoke") or "spoke"
        _, max_words = _get_word_limits(article_type)
        planned_target = article_spec.get("word_count_target", max_words) if article_spec else max_words
        word_target = min(planned_target, max_words)
```

- [ ] **Step 3d-4: Update the prompt to show both min and max**

In `_execute`, find the prompt block around line 184:

```python
- MINIMUM Word Count: {word_target}
```

Replace with:

```python
- Word Count: {_MIN_WORDS}–{word_target} words. Do NOT exceed {word_target} words.
```

Also find:

```python
1. AT LEAST {word_target} words.
```

Replace with:

```python
1. Between {_MIN_WORDS} and {word_target} words. Stop when you reach {word_target}. Do NOT pad or repeat.
```

- [ ] **Step 3d-5: Fix the auto-extend guard**

Find the auto-extend block (around line 228):

```python
        # ── Auto-extend if too short ──
        if word_count < int(word_target * 0.85):
```

Replace with:

```python
        # ── Auto-extend only if too short AND below the hard max ──
        if word_count < int(word_target * 0.85) and word_count < word_target:
```

This prevents extending an article that's already at or over target.

- [ ] **Step 3d-6: Update `_validate_output` to check max word count**

Find `_validate_output` (around line 109):

```python
    def _validate_output(self, output):
        problems = super()._validate_output(output)
        word_count = output.get("word_count", 0)
        if word_count < 800:
            problems.append(f"word_count too low ({word_count})")
        return problems
```

Replace with:

```python
    def _validate_output(self, output):
        problems = super()._validate_output(output)
        word_count = output.get("word_count", 0)
        if word_count < _MIN_WORDS:
            problems.append(f"word_count too low ({word_count})")
        return problems
```

(We do not hard-fail on over-length — the LLM prompt already instructs it. Validation of max is informational via print.)

- [ ] **Step 3d-7: Add a post-write log line for word count vs cap**

After the `print(f" Done: {clean_word_count}...")` line (around line 290), add:

```python
        if clean_word_count > word_target:
            print(f"  Warning: {clean_word_count} words exceeds cap of {word_target} — check article for padding/repetition")
```

- [ ] **Step 3d-8: Verify all changes in lead_writer.py**

Read `agents/lead_writer.py` lines 65–135 and 184–295 and confirm all edits are in place.

- [ ] **Step 3d-9: Commit all three Fix 3 files**

```bash
git add agents/lead_writer.py prompts/content_architect.md prompts/lead_writer.md prompts/rewriter.md
git commit -m "fix(writer): cap hub articles at 2500 words, others at 2000; add no-repetition rules"
```

---

## Self-Review Checklist

- [x] **Fix 1 spec coverage:** `config.yaml` gets `base_url`, `inject.py` uses it — covered in Task 1.
- [x] **Fix 2 spec coverage:** `_pull_kb_facts` adds `"{topic} Bangalore"` query, `_batched_gap_fill` appends Bangalore to topic — covered in Task 2.
- [x] **Fix 3 spec coverage:** `content_architect.md` updated, `lead_writer.md` updated, `rewriter.md` updated, `lead_writer.py` caps targets and updates prompts — covered in Task 3.
- [x] **No placeholders:** All code blocks are complete and exact.
- [x] **Type consistency:** `_get_word_limits` returns `(int, int)`; `_MIN_WORDS`, `_MAX_WORDS_HUB`, `_MAX_WORDS_OTHER` are module-level constants used consistently.
