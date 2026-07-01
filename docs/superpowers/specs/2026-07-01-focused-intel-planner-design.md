# Focused Intel Planner — Design Spec
**Date:** 2026-07-01  
**Scope:** Focused single-article mode only (cluster pipeline unaffected)

## Problem

When a user enters an editorial title like "BBMP Property Tax – Complete Guide 2026" and a brief into the focused article form, the current `run_focused_l1` passes the full title as `topic` into trend_scout and competitor_spy. Both agents generate SERP queries by templating the topic into hardcoded patterns, producing nonsense queries like "BBMP Property Tax – Complete Guide 2026 Bangalore" and "BBMP Property Tax – Complete Guide 2026 registration process".

The brief — which describes exactly what sections need SERP coverage — is never consulted during L1 intelligence gathering.

## Solution: FocusedIntelPlanner

A new pre-graph step in `run_focused_l1` that makes one LLM call to:
1. Strip editorial decoration from the title → extract the real searchable `core_topic`
2. Map each brief section to its search intent and candidate queries
3. Produce a curated query portfolio of 8–12 queries, classified by type

The result is injected into LangGraph `init_state` as `core_topic` (replaces topic) and `override_queries`. Trend_scout and competitor_spy each have a single guard: if `override_queries` is set, use them and skip template generation. Normal cluster runs never set `override_queries` — their code paths are identical to today.

## Architecture

```
run_focused_l1(run_id):
  ① load _pipeline/input → {title, brief}
  ② plan = plan_focused_intel(title, brief)        ← NEW (1 LLM call)
  ③ save_artifact(run_id, "focused_intel_plan", "output", plan)
  ④ graph = build_layer1_graph()                   ← unchanged
  ⑤ init_state["topic"]           = plan["core_topic"]
  ⑥ init_state["override_queries"] = plan["curated_queries"]
  ⑦ init_state["focused_title"]   = title          ← preserved for L2
  ⑧ init_state["focused_brief"]   = brief
  ⑨ stream graph as before
```

## Files Changed

| File | Change |
|---|---|
| `agents/focused_intel_planner.py` | **New** — `plan_focused_intel(title, brief)` |
| `graph/state.py` | Add `override_queries: Optional[List[Dict]]` |
| `graph/nodes.py` | Forward `override_queries` in `node_trend_scout` + `node_competitor_spy` |
| `agents/trend_scout.py` | Add `override_queries=None` param; guard at step 2 |
| `agents/competitor_spy.py` | Guard at top of `_build_queries` |
| `orchestrator.py` | Call planner, inject into `init_state` in `run_focused_l1` |

## FocusedIntelPlanner Output Schema

```json
{
  "core_topic": "BBMP property tax",
  "geo_context": "Bangalore",
  "topic_type": "property_tax",
  "section_intent_map": [
    {
      "section": "UAV Calculation",
      "intent": "how_to",
      "queries": ["BBMP UAV calculation formula", "unit area value BBMP calculator"]
    }
  ],
  "curated_queries": [
    {"query": "BBMP property tax",                   "group": "core",    "priority": 1},
    {"query": "property tax Bangalore",              "group": "core",    "priority": 1},
    {"query": "BBMP property tax 2026",              "group": "core",    "priority": 2},
    {"query": "how to pay BBMP property tax online", "group": "how_to",  "priority": 1},
    {"query": "BBMP UAV calculation",                "group": "how_to",  "priority": 2},
    {"query": "BBMP property tax due date 2026",     "group": "faq_paa", "priority": 2},
    {"query": "BBMP PID number lost how to find",    "group": "how_to",  "priority": 2},
    {"query": "BBMP property tax arrears payment",   "group": "faq_paa", "priority": 3},
    {"query": "BBMP property tax rebate percentage", "group": "faq_paa", "priority": 3},
    {"query": "property tax income tax deduction",   "group": "faq_paa", "priority": 3}
  ]
}
```

**Query budget rules enforced by prompt:**
- Exactly 2 head queries (broadest intent, landscape)
- 1 freshness query (`[core_topic] [year]`)
- 2–3 PAA-harvest queries (question format, surfaces People Also Ask)
- 3–5 section queries (one per high-ambiguity section; skip "Intro", "Conclusion", "FAQ" — covered by head queries)
- Max 12 total, no duplicates
- Queries must be verbatim what people type — not editorial paraphrases

## Cluster Safety

Every new guard uses `if override_queries:` (falsy on `None`). Cluster `run_layer1` never calls `plan_focused_intel` and never sets `override_queries` in `init_state`. `graph_state.get("override_queries")` returns `None` → existing code paths run unchanged. `run_trend_scout` and `_build_queries` both default `override_queries=None`.

## Non-Goals

- Does not affect the normal cluster pipeline
- Does not change keyword_mapper, seo_intelligence_engine, or any L2 agents
- Does not modify how the editorial title appears in the final article (still passed as `focused_title`)
