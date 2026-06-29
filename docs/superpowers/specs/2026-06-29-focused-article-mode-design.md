# Focused Article Mode — Design Spec
**Date:** 2026-06-29  
**Branch:** local-kb-and-seo-intel  
**Status:** Approved for implementation

---

## Problem

The current pipeline takes a broad topic (e.g. "HSR Layout") and produces a cluster of 6-10 interlinked articles. There is no way for an operator to input a specific title + brief and produce a single, SEO-optimised article. This makes it impossible to handle editorial requests ("write this specific piece") or rapidly fill content gaps without spinning up a full cluster run.

---

## Solution

Add a **Focused Article Mode** — a parallel pipeline track that accepts a title + brief, runs full L1 SEO intelligence focused on that specific keyword, skips the cluster architect, generates an outline from the brief, then runs the same L3 quality loop to produce a single article.

The feature is controlled by a **feature flag** in `config.yaml`. When the flag is off, all new routes 404 and the sidebar form does not render. The existing cluster pipeline is completely untouched.

---

## Feature Flag

**`config.yaml`** (new block at end of file):
```yaml
features:
  focused_article_mode: false   # set to true to enable
```

**`config_loader.py`** (4 new lines):
```python
def is_feature_enabled(name: str) -> bool:
    return bool(cfg.get("features", {}).get(name, False))
```

Turning off: set to `false`, restart the server. All routes 404, the form disappears, existing cluster runs are unaffected.

---

## Architecture

### What is new vs reused

| Component | Status |
|---|---|
| `agents/outline_generator.py` | **New** |
| `graph/single_article_pipeline.py` | **New** |
| `graph/pipeline.py` | Untouched |
| `graph/state.py` | +2 optional fields |
| `orchestrator.py` | +3 new functions |
| `app.py` | +3 new routes |
| `templates/index.html` | +1 conditional sidebar block |
| All existing agents | Untouched |
| `run_layer3()` | Reused unchanged |
| `build_layer1_graph()` | Reused unchanged |
| `build_layer3_graph()` | Reused unchanged |

### Graph structure

```
Focused L1  =  build_layer1_graph() (reused, identical)
               trend_scout → competitor_spy → keyword_mapper → seo_intelligence_engine → END

                            [Human gate]

Focused L2  =  build_focused_l2_graph() (new)
               outline_generator → faq_architect → research_prompt → END

                    [Research doc ingestion + gap analysis — existing flow]

Focused L3  =  build_layer3_graph() (reused, identical)
               layer3_init → lead_writer → fact_verifier → brand_auditor
               → supervisor → [rewriter →] meta_tagger → advance_queue → END
```

---

## New Agent: `outline_generator`

**File:** `agents/outline_generator.py`  
**Model role:** `bulk` (Haiku, ~$0.005 per call)  
**Inherits:** `AgentBase`

### Role
Replaces `content_architect` in the focused path. Reads the operator's title + brief + L1 intel and produces a single article outline, then creates a "cluster of 1" in the DB so that `faq_architect`, `research_prompt_generator`, and `lead_writer` all work unchanged.

### State reads
- `StateKeys.KEYWORD_MAP` — from `keyword_mapper`
- `StateKeys.INTELLIGENCE_BRIEF` — from `seo_intelligence_engine`

### State writes
- `StateKeys.CLUSTER_PLAN` — minimal single-article version (same schema as `content_architect` output)

### Agent input
```json
{
  "title": "Why HSR Layout Property Prices Are Rising in 2026",
  "brief": "IT corridor demand, metro phase 2 impact, 3BHK surge, compare Koramangala",
  "topic": "Why HSR Layout Property Prices Are Rising in 2026"
}
```

### Agent output
```json
{
  "cluster_id": "cluster-abc123",
  "article_id": "art-xyz789",
  "outline": ["H2: ...", "H3: ...", "..."],
  "word_count_target": 2500,
  "article_type": "guide"
}
```

### DB writes
1. `create_cluster(name=title, topic=title, tenant_id=...)` → `cluster_id`
2. `create_article(cluster_id, title, slug, article_type, outline, target_keywords, word_count_target)` → `article_id`

### CLUSTER_PLAN written to state
```json
{
  "cluster_id": "...",
  "total_articles": 1,
  "articles": [{
    "db_id": "...",
    "title": "...",
    "slug": "...",
    "type": "guide",
    "word_count_target": 2500,
    "outline": [...]
  }]
}
```
This is structurally identical to what `content_architect` writes — downstream agents (`faq_architect`, `lead_writer`) require no changes.

### LLM prompt (outline_generator)
The system prompt instructs the model to generate a complete H2/H3 outline for the given title, using:
- The brief as the editorial direction (determines which angles/sections to include)
- The keyword map for LSI terms to cover
- The competitor intel for gaps to fill
- The PAA questions from `INTELLIGENCE_BRIEF` as mandatory H2 sections
- Word count target derived from keyword volume (from `seo_intelligence_engine`)

---

## New Graph: `build_focused_l2_graph()`

**File:** `graph/single_article_pipeline.py`

```python
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from graph.state import PipelineGraphState
from graph.nodes import node_faq_architect, node_research_prompt
from graph.single_article_nodes import node_outline_generator

def build_focused_l2_graph():
    g = StateGraph(PipelineGraphState)
    g.add_node("outline_generator", node_outline_generator)
    g.add_node("faq_architect", node_faq_architect)
    g.add_node("research_prompt", node_research_prompt)
    g.set_entry_point("outline_generator")
    g.add_edge("outline_generator", "faq_architect")
    g.add_edge("faq_architect", "research_prompt")
    g.add_edge("research_prompt", END)
    return g.compile(checkpointer=MemorySaver())
```

The node function `node_outline_generator` lives in a new `graph/single_article_nodes.py` to keep `graph/nodes.py` untouched.

---

## State Changes

**`graph/state.py`** — two new optional fields added to `PipelineGraphState`:
```python
focused_title: Optional[str]   # article title from the focused form
focused_brief: Optional[str]   # editorial brief from the focused form
```
Both are `Optional`, so all existing code that constructs or reads the state dict is unaffected.

---

## Orchestrator Additions

**`orchestrator.py`** — three new functions, nothing existing modified:

### `start_focused_article_run(title, brief, submitted_by, tenant_id)`
- Same structure as `start_pipeline_run()`
- Saves `{mode: "focused", title, brief, submitted_by, tenant_id}` to `_pipeline/input` artifact
- Sets `state.topic = title`

### `run_focused_l1(run_id)`
- Calls `build_layer1_graph()` (reused — L1 is identical to cluster mode)
- Injects `focused_title` into initial state as the `topic` field — all L1 agents use the full article title as their query keyword instead of a broad topic word
- `focused_brief` is stored in the `_pipeline/input` artifact; L1 agents do NOT read it (they are unchanged). The brief is consumed only by `outline_generator` in L2.
- Sets stage to `gate_pending` on completion

### `run_focused_l2(run_id)`
- Validates gate is approved
- Loads `title` + `brief` from `_pipeline/input` artifact
- Calls `build_focused_l2_graph()` with `focused_title` and `focused_brief` in state
- Sets stage to `awaiting_research_doc` on completion

### L3
`run_layer3(run_id)` is called directly — no wrapper. The single article is already in the DB; L3 processes it exactly like any cluster article.

---

## New App Routes

**`app.py`** — three new routes. All check `is_feature_enabled("focused_article_mode")` first and raise `HTTPException(404)` if flag is off:

| Route | Action |
|---|---|
| `POST /focused/new` | Calls `start_focused_article_run()`, redirects to `/?run_id=...` |
| `POST /runs/{run_id}/focused-l1` | Background job: `run_focused_l1()` |
| `POST /runs/{run_id}/focused-l2` | Background job: `run_focused_l2()` |

**Existing routes reused:**
- `POST /runs/{run_id}/approve` — gate approval (unchanged)
- `POST /runs/{run_id}/ingest-doc` — research doc ingestion (unchanged)
- `POST /runs/{run_id}/analyze-gaps` — gap analysis (unchanged)
- `POST /runs/{run_id}/run-l3` — L3 writing (unchanged)

---

## UI Changes

**`templates/index.html`** — one new block in the sidebar, conditionally rendered:

```html
{% if focused_article_mode_enabled %}
<hr class="sidebar-divider">
<div class="eyebrow mb-4">Single article</div>
<form method="post" action="/focused/new" class="stack-2">
  <input type="text" name="title" class="input"
         placeholder="Full article title" required>
  <textarea name="brief" class="input" rows="3"
            placeholder="Brief: angles, keywords, comparisons to cover"></textarea>
  <button type="submit" class="btn btn-secondary btn-block">
    ✍ Write single article
  </button>
</form>
{% endif %}
```

**Run dashboard** — when a run has `mode: "focused"` in its input artifact, the "Run L2" button points to `/runs/{run_id}/focused-l2` instead of `/runs/{run_id}/run-l2`. One conditional in `templates/index.html` or `templates/_journey.html` (whichever renders the stage action buttons).

The route context passes `focused_article_mode_enabled = is_feature_enabled("focused_article_mode")` for the sidebar form.

---

## Data Flow (end-to-end)

```
1. Operator fills in:
      title: "Why HSR Layout Property Prices Are Rising in 2026"
      brief: "IT corridor demand, metro phase 2, 3BHK surge, Koramangala compare"

2. POST /focused/new
   → start_focused_article_run()
   → pipeline_run created (topic = title)
   → {mode:"focused", title, brief} saved to _pipeline/input
   → redirect → /?run_id=...

3. Operator clicks "Run L1"  →  POST /runs/{id}/focused-l1
   → run_focused_l1() (background)
   → trend_scout:            SERP on title keyword (~8 calls)
   → competitor_spy:         SERP on title keyword (~10 calls + content fetches)
   → keyword_mapper:         LLM with title as topic → KEYWORD_MAP
   → seo_intelligence_engine: LLM → INTELLIGENCE_BRIEF (schema, PAA, competitor)
   → stage = gate_pending

4. Operator reviews intel → approves gate

5. Operator clicks "Run L2"  →  POST /runs/{id}/focused-l2
   → run_focused_l2() (background)
   → outline_generator: reads title + brief + KEYWORD_MAP + INTELLIGENCE_BRIEF
                        → H2/H3 outline via Haiku
                        → create_cluster() + create_article()
                        → writes CLUSTER_PLAN (1 article)
   → faq_architect:    generates FAQs for the article
   → research_prompt:  generates focused Perplexity prompt
   → stage = awaiting_research_doc

6. Operator pastes Perplexity answers → ingest doc → gap analysis
   (existing flow, unchanged)

7. Operator clicks "Run L3"  →  POST /runs/{id}/run-l3  (existing route)
   → run_layer3() (background)
   → layer3_init: loads 1 article from cluster → queue = [article_id]
   → lead_writer → fact_verifier → brand_auditor → supervisor
       → pass → meta_tagger → END
       → rewrite → rewriter → (loop, max 2 iterations)
   → stage = done
   → post-L3 hook: export → link engine ingest

8. Output: single published article in markdown, ingested into link engine
```

---

## Cost Estimate

| Phase | LLM cost | SERP cost |
|---|---|---|
| L1 intel (trend + competitor + keyword + seo) | ~$0.04 | ~$0.18–0.25 |
| L2 planning (outline + faq + research prompt) | ~$0.05 | $0 |
| Research ingestion | ~$0.03 | $0 |
| L3 write + QA loop | ~$0.13 | $0 |
| **Total per article** | **~$0.25** | **~$0.18–0.25** |
| **Grand total** | | **~$0.43–0.50** |

Higher per-article cost than cluster mode (~$0.20–0.25) because L1 SERP cost is not amortised across multiple articles.

---

## Error Handling

- Gate guard: `run_focused_l2()` raises if `gate_status != "approved"` (same pattern as `run_layer2()`)
- `outline_generator` inherits `AgentBase.MAX_VALIDATION_RETRIES = 2`
- Required output keys: `cluster_id`, `article_id` — validation fails and retries if missing
- L3 quality loop: supervisor circuit breaker + max iteration cap — unchanged
- Post-L3 hook failure is non-fatal — same as cluster mode
- Feature flag off: all new routes return 404, no impact on cluster runs

---

## Files Changed Summary

| File | Change type | Lines (est.) |
|---|---|---|
| `config.yaml` | +3 lines | 3 |
| `config_loader.py` | +4 lines | 4 |
| `graph/state.py` | +2 fields | 2 |
| `agents/outline_generator.py` | New file | ~120 |
| `graph/single_article_nodes.py` | New file | ~30 |
| `graph/single_article_pipeline.py` | New file | ~25 |
| `orchestrator.py` | +3 functions | ~80 |
| `app.py` | +3 routes | ~60 |
| `templates/index.html` | +1 conditional block | ~15 |
| **Total new/changed** | | **~340 lines** |
