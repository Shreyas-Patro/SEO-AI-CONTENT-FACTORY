# Focused Article Mode — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a feature-flagged "Write single article" mode that accepts a title + brief, runs full L1 SEO intel, generates an outline, pauses for Perplexity research, then runs the existing L3 quality loop to produce one SEO-optimised article.

**Architecture:** A new `outline_generator` Haiku agent replaces `content_architect` in a new focused-L2 graph. L1 and L3 are fully reused. All new routes 404 when `features.focused_article_mode: false` in `config.yaml`. Zero changes to any existing agent, graph, or route.

**Tech Stack:** Python 3.11, FastAPI, LangGraph, Anthropic Claude (Haiku for outline_generator), SQLite, Jinja2, pytest + monkeypatch

## Global Constraints

- Never modify `graph/pipeline.py`, any existing agent file, or any existing route handler.
- The feature flag `is_feature_enabled("focused_article_mode")` must be checked at the top of every new route — raise `HTTPException(404)` if false.
- New agent `outline_generator` must inherit `AgentBase` and use `model_role="bulk"` (Haiku).
- `create_cluster(name, seed_topic, tenant_id)` and `create_article(title, slug, cluster_id, article_type, target_keywords, outline, tenant_id)` are the correct DB call signatures (from `db/sqlite_ops.py`).
- All background jobs use `job_manager.submit(job_id_str, fn, *args)` — same pattern as existing layer routes.
- Tests use pytest + `monkeypatch` + FastAPI `TestClient`. See `tests/conftest.py` for the `app`, `client`, `admin_client`, and `user_client` fixtures.

---

### Task 1: Feature flag infrastructure

**Files:**
- Modify: `config.yaml` (end of file)
- Modify: `config_loader.py` (after `get_competitors`)
- Create: `tests/test_focused_feature_flag.py`

**Interfaces:**
- Produces: `is_feature_enabled(name: str) -> bool` in `config_loader.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_focused_feature_flag.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_feature_flag_default_off(monkeypatch):
    """Flag must be off by default so it doesn't affect existing cluster runs."""
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {})  # empty config = no features block
    assert config_loader.is_feature_enabled("focused_article_mode") is False

def test_feature_flag_on(monkeypatch):
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {
        "features": {"focused_article_mode": True}
    })
    assert config_loader.is_feature_enabled("focused_article_mode") is True

def test_feature_flag_unknown_key(monkeypatch):
    import config_loader
    monkeypatch.setattr(config_loader, "cfg", {
        "features": {"focused_article_mode": True}
    })
    assert config_loader.is_feature_enabled("nonexistent_flag") is False
```

- [ ] **Step 2: Run to confirm failure**

```
pytest tests/test_focused_feature_flag.py -v
```
Expected: `AttributeError: module 'config_loader' has no attribute 'is_feature_enabled'`

- [ ] **Step 3: Add `features:` block to `config.yaml`**

Add at the very end of `config.yaml`:
```yaml
# ─── FEATURE FLAGS ────────────────────────────────────────────────────────
features:
  focused_article_mode: false   # set to true to enable single-article mode
```

- [ ] **Step 4: Add `is_feature_enabled` to `config_loader.py`**

Add after the `get_competitors` function (around line 150):
```python
def is_feature_enabled(name: str) -> bool:
    """Return True if the named feature flag is set to true in config.yaml."""
    return bool(cfg.get("features", {}).get(name, False))
```

- [ ] **Step 5: Run tests — expect all 3 to pass**

```
pytest tests/test_focused_feature_flag.py -v
```
Expected: `3 passed`

- [ ] **Step 6: Commit**

```bash
git add config.yaml config_loader.py tests/test_focused_feature_flag.py
git commit -m "feat(focused): feature flag infrastructure — is_feature_enabled helper"
```

---

### Task 2: State schema — add focused fields

**Files:**
- Modify: `graph/state.py` (inside `PipelineGraphState`)
- Create: `tests/test_focused_state.py`

**Interfaces:**
- Produces: `PipelineGraphState.focused_title: Optional[str]`, `PipelineGraphState.focused_brief: Optional[str]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_focused_state.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_focused_fields_are_optional():
    """PipelineGraphState must accept focused_title and focused_brief without error."""
    from graph.state import PipelineGraphState
    # TypedDict with total=False: constructing with any subset of keys is valid
    state: PipelineGraphState = {
        "run_id": "test-run",
        "topic": "Test Topic",
        "focused_title": "Why Prices Are Rising in 2026",
        "focused_brief": "Focus on IT demand and metro impact",
    }
    assert state["focused_title"] == "Why Prices Are Rising in 2026"
    assert state["focused_brief"] == "Focus on IT demand and metro impact"

def test_existing_state_unchanged():
    """Existing state construction must still work with no focused fields."""
    from graph.state import PipelineGraphState
    state: PipelineGraphState = {
        "run_id": "run-123",
        "topic": "HSR Layout",
        "current_stage": "init",
    }
    assert state["topic"] == "HSR Layout"
    # focused_title absent — must not raise
    assert state.get("focused_title") is None
```

- [ ] **Step 2: Run to confirm failure**

```
pytest tests/test_focused_state.py -v
```
Expected: `TypeError` or `KeyError` because the fields don't exist yet.

- [ ] **Step 3: Add two optional fields to `PipelineGraphState` in `graph/state.py`**

Inside the `PipelineGraphState(TypedDict, total=False)` class, after the `errors` field at the end, add:

```python
    # Focused article mode — set when run was created via /focused/new
    focused_title: Optional[str]   # the full article title provided by the operator
    focused_brief: Optional[str]   # the editorial brief provided by the operator
```

- [ ] **Step 4: Run tests — expect both to pass**

```
pytest tests/test_focused_state.py -v
```
Expected: `2 passed`

- [ ] **Step 5: Confirm existing graph tests still pass**

```
pytest tests/test_graph.py -v
```
Expected: all existing tests pass (no regressions).

- [ ] **Step 6: Commit**

```bash
git add graph/state.py tests/test_focused_state.py
git commit -m "feat(focused): add focused_title and focused_brief to PipelineGraphState"
```

---

### Task 3: `outline_generator` agent

**Files:**
- Create: `agents/outline_generator.py`
- Create: `tests/test_outline_generator.py`

**Interfaces:**
- Consumes: `StateKeys.KEYWORD_MAP`, `StateKeys.INTELLIGENCE_BRIEF` from `PipelineState`; `title`, `brief`, `topic` from `agent_input`
- Produces: `{"cluster_id": str, "article_id": str, "outline": list[str], "word_count_target": int, "article_type": str}`; writes `StateKeys.CLUSTER_PLAN` to state

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_outline_generator.py
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

MOCK_KEYWORD_MAP = {
    "keyword_groups": [
        {"primary_keyword": "HSR Layout property prices 2026", "est_monthly_searches": 3000},
        {"primary_keyword": "HSR Layout real estate trends", "est_monthly_searches": 800},
    ]
}

MOCK_INTEL_BRIEF = {
    "content_brief_signals": [
        {
            "primary_keyword": "HSR Layout property prices 2026",
            "paa_questions": ["Is HSR Layout good for investment?", "What is average price in HSR Layout?"],
            "aeo_opportunity_score": 65,
        }
    ]
}

def test_slugify():
    from agents.outline_generator import _slugify
    assert _slugify("Why HSR Layout Prices Are Rising in 2026") == "why-hsr-layout-prices-are-rising-in-2026"
    assert _slugify("") == "article"
    assert _slugify("Hello World!") == "hello-world"

def test_build_prompt_contains_title():
    from agents.outline_generator import _build_prompt
    prompt = _build_prompt(
        "Why HSR Layout Prices Are Rising",
        "Focus on IT demand",
        MOCK_KEYWORD_MAP,
        MOCK_INTEL_BRIEF,
    )
    assert "Why HSR Layout Prices Are Rising" in prompt
    assert "Focus on IT demand" in prompt
    assert "HSR Layout property prices 2026" in prompt

def test_build_prompt_includes_paa():
    from agents.outline_generator import _build_prompt
    prompt = _build_prompt(
        "Title", "Brief", MOCK_KEYWORD_MAP, MOCK_INTEL_BRIEF
    )
    assert "Is HSR Layout good for investment?" in prompt

def test_word_count_target_high_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(15000) == 3000

def test_word_count_target_medium_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(3000) == 2500

def test_word_count_target_low_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(200) == 1800

def test_agent_validate_output_rejects_empty_outline():
    from agents.outline_generator import OutlineGeneratorAgent
    from unittest.mock import MagicMock
    agent = OutlineGeneratorAgent.__new__(OutlineGeneratorAgent)
    agent.run_id = "test"
    agent.cluster_id = None
    agent.article_id = None
    agent.tenant_id = "alldoors"
    problems = agent._validate_output({"cluster_id": "cl-1", "article_id": "art-1", "outline": []})
    assert any("outline" in p for p in problems)

def test_agent_validate_output_accepts_valid():
    from agents.outline_generator import OutlineGeneratorAgent
    agent = OutlineGeneratorAgent.__new__(OutlineGeneratorAgent)
    problems = agent._validate_output({
        "cluster_id": "cl-1",
        "article_id": "art-1",
        "outline": ["H2: Intro", "H2: Main", "H2: FAQ"],
        "word_count_target": 2000,
        "article_type": "guide",
    })
    assert problems == []
```

- [ ] **Step 2: Run to confirm failures**

```
pytest tests/test_outline_generator.py -v
```
Expected: `ModuleNotFoundError: No module named 'agents.outline_generator'`

- [ ] **Step 3: Create `agents/outline_generator.py`**

```python
"""
agents/outline_generator.py

Focused Article Mode: replaces content_architect for single-article runs.
Reads title + brief + L1 intel → generates H2/H3 outline → creates cluster-of-1 in DB.
Model: Haiku (bulk role). One LLM call.
"""
import json
import re

from agents.base import AgentBase
from db.pipeline_state import StateKeys, PipelineState
from db.sqlite_ops import create_cluster, create_article
from llm import call_llm_json


_OUTLINE_SYSTEM = """You are a senior content strategist for a real estate company.

Given an article title, editorial brief, keyword data, and competitor intelligence,
generate a complete H2/H3 outline for a single SEO-optimised article.

Return STRICT JSON only:
{
  "outline": ["H2: Section heading", "H3: Subsection", "H2: Another section", ...],
  "word_count_target": 2500,
  "article_type": "guide"
}

Rules:
- outline must contain 6-14 items total (H2 and H3 headings)
- Every item is prefixed with "H2: " or "H3: " exactly
- The first H2 must directly answer the primary question in the article title
- Include at least 2 PAA questions from the intel as dedicated H2 headings
- The final H2 must be "H2: Frequently Asked Questions"
- word_count_target: integer between 1500 and 3500
- article_type: one of "guide", "listicle", "faq", "comparison", "local"
- Use British Indian English in heading text (e.g. "flat" not "apartment", "locality" not "neighborhood")
- NO em-dashes in headings"""


def _slugify(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    return s[:80] or "article"


def _derive_word_count_target(max_volume: int) -> int:
    if max_volume > 10_000:
        return 3000
    if max_volume > 2_000:
        return 2500
    if max_volume > 500:
        return 2000
    return 1800


def _build_prompt(title: str, brief: str, keyword_map: dict, intel_brief: dict) -> str:
    groups = keyword_map.get("keyword_groups", []) or []
    primary_kw = groups[0].get("primary_keyword", title) if groups else title
    secondary_kws = [g.get("primary_keyword", "") for g in groups[1:5] if g.get("primary_keyword")]

    # Collect PAA questions from intel brief
    paa = []
    for sig in (intel_brief.get("content_brief_signals") or []):
        paa.extend(sig.get("paa_questions", []) or [])
    paa = list(dict.fromkeys(paa))[:8]  # deduplicate, cap at 8

    # Derive suggested word count from keyword volumes
    max_vol = max(
        (g.get("est_monthly_searches") or 0 for g in groups),
        default=0
    )
    suggested_wc = _derive_word_count_target(max_vol)

    return f"""Article title: {title}
Editorial brief: {brief or "(none provided)"}
Primary keyword: {primary_kw}
Secondary keywords: {json.dumps(secondary_kws)}
Suggested word count target: {suggested_wc}

PAA questions from SERP (include at least 2 as H2 headings):
{json.dumps(paa, indent=2)}

Generate the complete H2/H3 outline for this single article. Return JSON only."""


class OutlineGeneratorAgent(AgentBase):
    NAME = "outline_generator"
    READS_STATE = [StateKeys.KEYWORD_MAP, StateKeys.INTELLIGENCE_BRIEF]
    WRITES_STATE = [StateKeys.CLUSTER_PLAN]
    OUTPUT_REQUIRED = ["cluster_id", "article_id"]
    OUTPUT_NON_EMPTY = ["outline"]
    MAX_VALIDATION_RETRIES = 2

    def _validate_output(self, output):
        problems = super()._validate_output(output)
        outline = output.get("outline", [])
        if isinstance(outline, list) and len(outline) < 3:
            problems.append(
                f"outline has only {len(outline)} sections (need ≥3)"
            )
        return problems

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        title = agent_input.get("title") or state.topic or ""
        brief = agent_input.get("brief", "") or ""

        keyword_map = state.get(StateKeys.KEYWORD_MAP, {}) or {}
        intel_brief = state.get(StateKeys.INTELLIGENCE_BRIEF, {}) or {}

        print(f"[outline_generator] Title: {title}")
        print(f"  Brief: {brief[:100] or '(none)'}")

        prompt = _build_prompt(title, brief, keyword_map, intel_brief)
        result = call_llm_json(
            prompt,
            system=_OUTLINE_SYSTEM,
            model_role="bulk",
            max_tokens=2000,
            cache_namespace=f"outline:{title[:40]}",
        )
        self._track_llm(result)

        parsed = result.get("parsed", {}) or {}
        outline = parsed.get("outline") or []
        word_count_target = int(parsed.get("word_count_target") or 2000)
        article_type = parsed.get("article_type") or "guide"

        print(f"  Outline: {len(outline)} sections, target: {word_count_target} words")

        # Derive target_keywords from keyword_map for the article record
        groups = keyword_map.get("keyword_groups", []) or []
        primary_kw = groups[0].get("primary_keyword", title) if groups else title
        secondary = [g.get("primary_keyword", "") for g in groups[1:4] if g.get("primary_keyword")]
        target_keywords = {"primary": primary_kw, "secondary": secondary, "lsi": []}

        # Create cluster-of-1
        cluster_id = create_cluster(
            name=title,
            seed_topic=title,
            tenant_id=self.tenant_id,
        )

        # Create single article record
        article_id = create_article(
            title=title,
            slug=_slugify(title),
            cluster_id=cluster_id,
            article_type=article_type,
            target_keywords=target_keywords,
            outline=outline,
            tenant_id=self.tenant_id,
        )

        print(f"  Created cluster {cluster_id}, article {article_id}")

        # Write minimal CLUSTER_PLAN — same schema as content_architect output
        cluster_plan = {
            "cluster_id": cluster_id,
            "total_articles": 1,
            "articles": [{
                "db_id": article_id,
                "title": title,
                "slug": _slugify(title),
                "type": article_type,
                "word_count_target": word_count_target,
                "outline": outline,
                "internal_links": [],
            }],
        }
        state.set(StateKeys.CLUSTER_PLAN, cluster_plan)

        return {
            "cluster_id": cluster_id,
            "article_id": article_id,
            "outline": outline,
            "word_count_target": word_count_target,
            "article_type": article_type,
        }
```

- [ ] **Step 4: Run tests — all must pass**

```
pytest tests/test_outline_generator.py -v
```
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add agents/outline_generator.py tests/test_outline_generator.py
git commit -m "feat(focused): outline_generator agent — single-article cluster-of-1 creator"
```

---

### Task 4: Graph wiring

**Files:**
- Create: `graph/single_article_nodes.py`
- Create: `graph/single_article_pipeline.py`
- Create: `tests/test_focused_graph.py`

**Interfaces:**
- Consumes: `OutlineGeneratorAgent` from `agents.outline_generator`; `node_faq_architect`, `node_research_prompt` from `graph.nodes`
- Produces: `node_outline_generator(graph_state) -> dict`; `build_focused_l2_graph() -> CompiledGraph`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_focused_graph.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_build_focused_l2_graph_imports():
    """Graph must compile without error (no API calls made at build time)."""
    from graph.single_article_pipeline import build_focused_l2_graph
    graph = build_focused_l2_graph()
    assert graph is not None

def test_node_outline_generator_exists():
    from graph.single_article_nodes import node_outline_generator
    assert callable(node_outline_generator)

def test_focused_l2_graph_has_correct_nodes():
    from graph.single_article_pipeline import build_focused_l2_graph
    from langgraph.graph import StateGraph
    # Build and inspect the graph's node names
    graph = build_focused_l2_graph()
    # LangGraph compiled graphs expose get_graph() for inspection
    g = graph.get_graph()
    node_names = list(g.nodes.keys())
    assert "outline_generator" in node_names
    assert "faq_architect" in node_names
    assert "research_prompt" in node_names

def test_existing_pipeline_untouched():
    """build_layer1_graph and build_layer3_graph must still compile."""
    from graph.pipeline import build_layer1_graph, build_layer3_graph
    assert build_layer1_graph() is not None
    assert build_layer3_graph() is not None
```

- [ ] **Step 2: Run to confirm failure**

```
pytest tests/test_focused_graph.py -v
```
Expected: `ModuleNotFoundError: No module named 'graph.single_article_nodes'`

- [ ] **Step 3: Create `graph/single_article_nodes.py`**

```python
"""
graph/single_article_nodes.py

Node functions specific to the focused single-article pipeline.
Only node_outline_generator lives here — all other nodes are imported
directly from graph.nodes (faq_architect, research_prompt etc.) unchanged.
"""
from typing import Dict, Any

from db.artifacts import increment_run_counters, update_pipeline_run
from db.pipeline_state import PipelineState, StateKeys


def node_outline_generator(graph_state: Dict[str, Any]) -> Dict[str, Any]:
    from agents.outline_generator import OutlineGeneratorAgent

    run_id = graph_state["run_id"]
    tenant_id = graph_state.get("tenant_id", "alldoors")
    title = graph_state.get("focused_title") or graph_state.get("topic", "")
    brief = graph_state.get("focused_brief", "") or ""

    update_pipeline_run(run_id, current_stage="focused_l2_outline")

    agent = OutlineGeneratorAgent(run_id, tenant_id=tenant_id)
    result = agent.run({"title": title, "brief": brief, "topic": title})

    cluster_id = result.get("cluster_id")
    update_pipeline_run(run_id, cluster_id=cluster_id)

    state = PipelineState.load(run_id)
    state.set(StateKeys.CLUSTER_ID, cluster_id)

    increment_run_counters(run_id, cost=agent.cost_usd, llm_calls=agent.llm_calls)

    return {
        "cluster_id": cluster_id,
        "current_stage": "focused_l2_faq",
        "total_cost_usd": graph_state.get("total_cost_usd", 0) + agent.cost_usd,
        "total_llm_calls": graph_state.get("total_llm_calls", 0) + agent.llm_calls,
    }
```

- [ ] **Step 4: Create `graph/single_article_pipeline.py`**

```python
"""
graph/single_article_pipeline.py

Focused single-article L2 graph.
L1 reuses build_layer1_graph() from graph.pipeline unchanged.
L3 reuses build_layer3_graph() from graph.pipeline unchanged.
Only L2 is different: outline_generator replaces content_architect.
"""
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from graph.state import PipelineGraphState
from graph.nodes import node_faq_architect, node_research_prompt
from graph.single_article_nodes import node_outline_generator


def build_focused_l2_graph():
    """
    Focused L2: outline_generator → faq_architect → research_prompt.
    Creates a cluster-of-1 article then hands off to existing faq + research agents.
    """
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

- [ ] **Step 5: Run tests — all must pass**

```
pytest tests/test_focused_graph.py -v
```
Expected: `4 passed`

- [ ] **Step 6: Confirm existing pipeline tests still pass**

```
pytest tests/test_graph.py -v
```
Expected: all pass (graph/pipeline.py is untouched).

- [ ] **Step 7: Commit**

```bash
git add graph/single_article_nodes.py graph/single_article_pipeline.py tests/test_focused_graph.py
git commit -m "feat(focused): single-article graph — build_focused_l2_graph and node_outline_generator"
```

---

### Task 5: Orchestrator functions

**Files:**
- Modify: `orchestrator.py` (add 3 functions after existing `run_layer3`)
- Create: `tests/test_focused_orchestrator.py`

**Interfaces:**
- Consumes: `build_layer1_graph` from `graph.pipeline`; `build_focused_l2_graph` from `graph.single_article_pipeline`; existing `_build_initial_state`, `check_pause`, `load_artifact`, `get_pipeline_run`, `update_pipeline_run`, `save_artifact`, `create_pipeline_run` already in orchestrator.py
- Produces:
  - `start_focused_article_run(title: str, brief: str = "", submitted_by: str = "", tenant_id: str = "alldoors") -> str` (returns run_id)
  - `run_focused_l1(run_id: str) -> dict`
  - `run_focused_l2(run_id: str) -> dict`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_focused_orchestrator.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from unittest.mock import patch, MagicMock


def test_start_focused_article_run_creates_run(monkeypatch, tmp_path):
    """start_focused_article_run must create a run and save input artifact with mode=focused."""
    import orchestrator

    created_runs = []
    saved_artifacts = []

    monkeypatch.setattr(orchestrator, "create_pipeline_run",
                        lambda title, notes="", submitted_by="": "run-focused-001")
    monkeypatch.setattr(orchestrator, "save_artifact",
                        lambda *a: saved_artifacts.append(a))

    # Mock PipelineState
    mock_state = MagicMock()
    monkeypatch.setattr("orchestrator.PipelineState.load", lambda rid: mock_state)

    run_id = orchestrator.start_focused_article_run(
        title="Why HSR Layout Prices Are Rising",
        brief="Focus on IT demand",
        submitted_by="shreyasadmin",
        tenant_id="alldoors",
    )

    assert run_id == "run-focused-001"

    # Verify the input artifact was saved with mode=focused
    artifact_call = next(
        (a for a in saved_artifacts if len(a) >= 3 and a[2] == "input"), None
    )
    assert artifact_call is not None
    payload = artifact_call[3]
    assert payload["mode"] == "focused"
    assert payload["title"] == "Why HSR Layout Prices Are Rising"
    assert payload["brief"] == "Focus on IT demand"
    assert payload["tenant_id"] == "alldoors"


def test_run_focused_l2_raises_if_gate_not_approved(monkeypatch):
    """run_focused_l2 must raise RuntimeError if gate_status != approved."""
    import orchestrator

    monkeypatch.setattr(orchestrator, "get_pipeline_run",
                        lambda rid: {"gate_status": "pending", "topic": "test"})
    monkeypatch.setattr(orchestrator, "load_artifact", lambda *a: {})

    with pytest.raises(RuntimeError, match="Gate not approved"):
        orchestrator.run_focused_l2("run-001")


def test_start_focused_article_run_sets_topic(monkeypatch):
    """state.topic must equal the title."""
    import orchestrator
    mock_state = MagicMock()
    monkeypatch.setattr(orchestrator, "create_pipeline_run",
                        lambda t, notes="", submitted_by="": "run-002")
    monkeypatch.setattr(orchestrator, "save_artifact", lambda *a: None)
    monkeypatch.setattr("orchestrator.PipelineState.load", lambda rid: mock_state)

    orchestrator.start_focused_article_run("My Article Title")

    assert mock_state.topic == "My Article Title"
    mock_state.save.assert_called_once()
```

- [ ] **Step 2: Run to confirm failures**

```
pytest tests/test_focused_orchestrator.py -v
```
Expected: `AttributeError: module 'orchestrator' has no attribute 'start_focused_article_run'`

- [ ] **Step 3: Add three functions to `orchestrator.py`**

Add after the `_post_layer3_hook` function (before the `rerun_agent` section), inserting the following block. Note: `create_pipeline_run`, `save_artifact`, `load_artifact`, `get_pipeline_run`, `update_pipeline_run`, `_build_initial_state`, `check_pause`, and `PipelineState` are all already imported/defined at the top of `orchestrator.py`.

```python
# -- Focused single-article mode -----------------------------------------
def start_focused_article_run(title, brief="", submitted_by="", tenant_id="alldoors"):
    """
    Start a focused single-article run. Uses the full article title as the topic
    so L1 SERP calls are focused on the specific keyword.
    """
    try:
        run_id = create_pipeline_run(title, notes=brief, submitted_by=submitted_by)
    except TypeError:
        run_id = create_pipeline_run(title, notes=brief)

    save_artifact(run_id, "_pipeline", "input", {
        "topic": title,
        "title": title,
        "brief": brief,
        "mode": "focused",
        "submitted_by": submitted_by,
        "tenant_id": tenant_id,
    })

    state = PipelineState.load(run_id)
    state.topic = title
    state.save()
    return run_id


def run_focused_l1(run_id):
    """
    Focused L1: reuses build_layer1_graph() — the graph is identical.
    Injects focused_title and focused_brief into initial state so downstream
    nodes have access to them in L2.
    """
    from graph.pipeline import build_layer1_graph

    try:
        _input = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        _input = {}

    graph = build_layer1_graph()
    init_state = _build_initial_state(run_id)
    init_state["focused_title"] = _input.get("title", init_state["topic"])
    init_state["focused_brief"] = _input.get("brief", "")

    config = {"configurable": {"thread_id": f"{run_id}-fl1"}}
    print(f"\n{'='*60}\n[Pipeline {run_id}] Focused L1 (LangGraph)\n{'='*60}")

    final_state = None
    for event in graph.stream(init_state, config=config):
        for node_name, node_output in event.items():
            print(f"  [ok] {node_name}")
            final_state = node_output
            check_pause(run_id)

    update_pipeline_run(run_id, current_stage="gate_pending", gate_status="pending")
    return final_state


def run_focused_l2(run_id):
    """
    Focused L2: runs outline_generator → faq_architect → research_prompt.
    Gate must be approved before calling this.
    """
    from graph.single_article_pipeline import build_focused_l2_graph

    run = get_pipeline_run(run_id)
    if run.get("gate_status") != "approved":
        raise RuntimeError(f"Gate not approved. Status: {run.get('gate_status')}")

    try:
        _input = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        _input = {}

    graph = build_focused_l2_graph()
    init_state = _build_initial_state(run_id)
    init_state["focused_title"] = _input.get("title", run["topic"])
    init_state["focused_brief"] = _input.get("brief", "")

    config = {"configurable": {"thread_id": f"{run_id}-fl2"}}
    print(f"\n{'='*60}\n[Pipeline {run_id}] Focused L2 (LangGraph)\n{'='*60}")

    final_state = None
    for event in graph.stream(init_state, config=config):
        for node_name, node_output in event.items():
            print(f"  [ok] {node_name}")
            final_state = node_output
            check_pause(run_id)

    update_pipeline_run(run_id, current_stage="awaiting_research_doc")
    return final_state
```

- [ ] **Step 4: Run tests — all must pass**

```
pytest tests/test_focused_orchestrator.py -v
```
Expected: `3 passed`

- [ ] **Step 5: Commit**

```bash
git add orchestrator.py tests/test_focused_orchestrator.py
git commit -m "feat(focused): orchestrator — start_focused_article_run, run_focused_l1, run_focused_l2"
```

---

### Task 6: App routes

**Files:**
- Modify: `app.py` — add imports, 3 new routes, `outline_generator` to `_AGENTS_LIST`
- Create: `tests/test_focused_routes.py`

**Interfaces:**
- Consumes: `start_focused_article_run`, `run_focused_l1`, `run_focused_l2` from `orchestrator`; `is_feature_enabled` from `config_loader`; existing `job_manager`, `require_user`, `get_pipeline_run`
- Produces: routes `POST /focused/new`, `POST /runs/{run_id}/layer/focused-l1`, `POST /runs/{run_id}/layer/focused-l2`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_focused_routes.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest


# --- Flag OFF tests (default) ---

def test_focused_new_404_when_flag_off(client):
    """POST /focused/new must 404 when feature flag is off."""
    resp = client.post("/focused/new", data={"title": "Test Title", "brief": "Test brief"})
    assert resp.status_code == 404

def test_focused_l1_404_when_flag_off(client):
    resp = client.post("/runs/run-abc/layer/focused-l1")
    assert resp.status_code == 404

def test_focused_l2_404_when_flag_off(client):
    resp = client.post("/runs/run-abc/layer/focused-l2")
    assert resp.status_code == 404


# --- Flag ON tests ---

def test_focused_new_redirects_when_flag_on(monkeypatch, app, admin_client):
    """POST /focused/new must redirect to /?run_id=... when flag is on."""
    import config_loader
    import orchestrator

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(orchestrator, "start_focused_article_run",
                        lambda title, brief="", submitted_by="", tenant_id="alldoors": "run-focused-999")

    resp = admin_client.post("/focused/new", data={
        "title": "Why Prices Are Rising",
        "brief": "IT demand, metro impact",
    })
    assert resp.status_code == 303
    assert "run_id=run-focused-999" in resp.headers["location"]

def test_focused_new_requires_title(monkeypatch, admin_client):
    """POST /focused/new without title must return 422."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    resp = admin_client.post("/focused/new", data={"brief": "some brief"})
    assert resp.status_code == 422

def test_focused_l1_submits_job(monkeypatch, admin_client):
    """POST /runs/{run_id}/layer/focused-l1 must submit a background job."""
    import config_loader
    from jobs import job_manager

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)

    submitted_jobs = []
    monkeypatch.setattr(job_manager, "submit",
                        lambda jid, fn, *args: submitted_jobs.append((jid, fn.__name__)))

    resp = admin_client.post("/runs/run-abc123/layer/focused-l1")
    assert resp.status_code == 303
    assert any("fl1" in jid for jid, _ in submitted_jobs)
    assert any(fn == "run_focused_l1" for _, fn in submitted_jobs)

def test_focused_l2_submits_job(monkeypatch, admin_client):
    import config_loader
    from jobs import job_manager
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run",
                        lambda rid: {"gate_status": "approved", "topic": "test"})

    submitted_jobs = []
    monkeypatch.setattr(job_manager, "submit",
                        lambda jid, fn, *args: submitted_jobs.append((jid, fn.__name__)))

    resp = admin_client.post("/runs/run-abc123/layer/focused-l2")
    assert resp.status_code == 303
    assert any("fl2" in jid for jid, _ in submitted_jobs)

def test_focused_l2_rejects_unapproved_gate(monkeypatch, admin_client):
    import config_loader
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run",
                        lambda rid: {"gate_status": "pending", "topic": "test"})

    resp = admin_client.post("/runs/run-abc123/layer/focused-l2")
    assert resp.status_code == 400
```

- [ ] **Step 2: Run to confirm failures**

```
pytest tests/test_focused_routes.py -v
```
Expected: tests that POST to `/focused/new` fail with 404 or 405 (route doesn't exist yet).

- [ ] **Step 3: Add imports to `app.py`**

In the `from orchestrator import (...)` block (around line 187), add:
```python
    start_focused_article_run,
    run_focused_l1,
    run_focused_l2,
```

After the `from citation_stripper import strip_citations` import, add:
```python
from config_loader import is_feature_enabled
```

- [ ] **Step 4: Add `outline_generator` to `_AGENTS_LIST` in `app.py`**

Locate `_AGENTS_LIST` (around line 285 — the list of tuples like `("trend_scout", "🔍 Trend", 1)`). Add `outline_generator` to layer 2:

```python
    ("outline_generator",          "📐 Outline",          2),
```
Place it before `("faq_architect", ...)` in the list so it appears in layer 2 of the dashboard.

- [ ] **Step 5: Add three new routes to `app.py`**

Add after the `create_run` route (around line 829 — after `POST /runs/new`):

```python
# ─── Focused single-article mode ─────────────────────────────────────────

@app.post("/focused/new")
async def create_focused_run(
    request: Request,
    title: str = Form(...),
    brief: str = Form(""),
    user: dict = Depends(require_user),
):
    if not is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    run_id = start_focused_article_run(
        title,
        brief=brief,
        submitted_by=user["username"],
        tenant_id=request.state.tenant_id,
    )
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/focused-l1")
async def run_focused_layer1(run_id: str, user: dict = Depends(require_user)):
    if not is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    job_manager.submit(f"{run_id}:fl1", run_focused_l1, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/focused-l2")
async def run_focused_layer2(run_id: str, user: dict = Depends(require_user)):
    if not is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    run = get_pipeline_run(run_id)
    if not run or run.get("gate_status") != "approved":
        raise HTTPException(400, "Gate not approved — approve L1 intel before running L2")
    job_manager.submit(f"{run_id}:fl2", run_focused_l2, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)
```

- [ ] **Step 6: Run all route tests — all must pass**

```
pytest tests/test_focused_routes.py -v
```
Expected: `9 passed`

- [ ] **Step 7: Run full test suite to check no regressions**

```
pytest tests/test_auth.py tests/test_focused_routes.py tests/test_focused_orchestrator.py tests/test_focused_graph.py tests/test_focused_state.py tests/test_focused_feature_flag.py -v
```
Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add app.py tests/test_focused_routes.py
git commit -m "feat(focused): app routes — /focused/new, focused-l1, focused-l2 (flag-guarded)"
```

---

### Task 7: UI — sidebar form and run-mode awareness

**Files:**
- Modify: `app.py` — add `focused_article_mode_enabled` and `run_mode` to the index route context
- Modify: `templates/index.html` — add focused form in sidebar, add focused L2 button condition
- Create: `tests/test_focused_ui.py`

**Interfaces:**
- Consumes: `is_feature_enabled` (already imported in Task 6); `load_artifact` (already imported in `app.py`); template context dict from `_ctx()`
- Produces: sidebar "Single article" form (visible when flag on), L2 button pointing to correct route based on `run_mode`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_focused_ui.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_focused_form_hidden_when_flag_off(admin_client):
    """Sidebar must NOT contain focused form when flag is off (default)."""
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/focused/new" not in resp.content

def test_focused_form_visible_when_flag_on(monkeypatch, admin_client):
    """Sidebar must contain focused form when flag is on."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/focused/new" in resp.content
    assert b"Single article" in resp.content

def test_cluster_form_always_present(admin_client):
    """The existing cluster start form must always be present regardless of flag."""
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/runs/new" in resp.content
    assert b"Start new run" in resp.content

def test_focused_run_shows_focused_l2_button(monkeypatch, admin_client):
    """When run_mode=focused, the L2 button must point to /layer/focused-l2."""
    import config_loader
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run", lambda rid: {
        "id": "run-focused-test",
        "topic": "Why Prices Are Rising",
        "status": "running",
        "current_stage": "gate_approved",
        "gate_status": "approved",
        "cluster_id": None,
        "total_cost_usd": 0,
        "total_llm_calls": 0,
        "total_serp_calls": 0,
        "created_at": "2026-06-29T10:00:00",
        "updated_at": "2026-06-29T10:00:00",
        "submitted_by": "admin",
    })
    monkeypatch.setattr(artifacts, "load_artifact", lambda run_id, *a: (
        {"mode": "focused", "title": "Why Prices Are Rising", "brief": "test"}
        if a == ("_pipeline", "input") else None
    ))

    resp = admin_client.get("/?run_id=run-focused-test")
    assert resp.status_code == 200
    assert b"focused-l2" in resp.content
```

- [ ] **Step 2: Run to confirm failures**

```
pytest tests/test_focused_ui.py -v
```
Expected: `test_focused_form_hidden_when_flag_off` passes, others fail (form not present yet).

- [ ] **Step 3: Add context vars to the index route in `app.py`**

In the `return templates.TemplateResponse(...)` call for the index route (around line 799), add these two keys to the `_ctx()` call:

```python
        focused_article_mode_enabled=is_feature_enabled("focused_article_mode"),
        run_mode=(load_artifact(run_id, "_pipeline", "input") or {}).get("mode", "cluster") if run_id else "cluster",
```

Place them after the existing `run_paused=run_paused,` line.

- [ ] **Step 4: Add the focused sidebar form to `templates/index.html`**

Locate the existing cluster start form (around line 16 — the `<form method="post" action="/runs/new">` block). Add the focused form block directly after the closing `</form>` tag:

```html
    {% if focused_article_mode_enabled %}
    <hr style="margin: var(--s-6) 0; border-color: var(--border);">
    <div class="eyebrow mb-4">Single article</div>
    <form method="post" action="/focused/new" class="stack-2">
      <input type="text"
             name="title"
             class="input"
             placeholder="Full article title"
             required>
      <textarea name="brief"
                class="input"
                rows="3"
                placeholder="Brief: angles, keywords, comparisons to cover"
                style="resize: vertical;"></textarea>
      <button type="submit" class="btn btn-secondary btn-block">
        ✍ Write single article
      </button>
    </form>
    {% endif %}
```

- [ ] **Step 5: Add focused-L2 button condition to `templates/index.html`**

Find where the "Run L2" button is rendered in the run dashboard (search for `focused-l2` or `run-l2` in the template — it will be inside a form or button that submits to `/runs/{{ run.id }}/layer/l2`). Replace or wrap that button so focused runs point to the focused-l2 route:

```html
    {% if run_mode == "focused" %}
      <form method="post" action="/runs/{{ run.id }}/layer/focused-l2">
        <button type="submit" class="btn btn-primary">▶ Run L2 (outline + FAQ)</button>
      </form>
    {% else %}
      <form method="post" action="/runs/{{ run.id }}/layer/l2">
        <button type="submit" class="btn btn-primary">▶ Run Layer 2</button>
      </form>
    {% endif %}
```

Note: The exact location of the L2 button depends on whether it lives in `index.html` or `_journey.html`. Search for `layer/l2` in both files to find the exact spot.

- [ ] **Step 6: Run UI tests — all must pass**

```
pytest tests/test_focused_ui.py -v
```
Expected: `4 passed`

- [ ] **Step 7: Run the full focused test suite**

```
pytest tests/test_focused_feature_flag.py tests/test_focused_state.py tests/test_outline_generator.py tests/test_focused_graph.py tests/test_focused_orchestrator.py tests/test_focused_routes.py tests/test_focused_ui.py -v
```
Expected: all pass (0 failures).

- [ ] **Step 8: Final smoke test — start the server and verify**

```bash
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

Visit `http://127.0.0.1:8000` and confirm:
- The sidebar shows only the cluster form (flag is `false`)
- Set `features.focused_article_mode: true` in `config.yaml`, restart, verify the "Single article" form appears below the cluster form
- Set back to `false`, restart, verify form disappears

- [ ] **Step 9: Commit**

```bash
git add app.py templates/index.html tests/test_focused_ui.py
git commit -m "feat(focused): UI — sidebar single-article form and run-mode-aware L2 button"
```

---

## Self-Review

**Spec coverage check:**

| Spec requirement | Task that implements it |
|---|---|
| `features.focused_article_mode` flag in config.yaml | Task 1 |
| `is_feature_enabled()` helper | Task 1 |
| `focused_title`, `focused_brief` in graph state | Task 2 |
| `outline_generator` agent (Haiku, creates cluster-of-1) | Task 3 |
| `build_focused_l2_graph()` | Task 4 |
| `node_outline_generator` node function | Task 4 |
| `start_focused_article_run()` | Task 5 |
| `run_focused_l1()` reuses `build_layer1_graph()` | Task 5 |
| `run_focused_l2()` uses `build_focused_l2_graph()` | Task 5 |
| `POST /focused/new` route (flag-guarded) | Task 6 |
| `POST /runs/{id}/layer/focused-l1` (flag-guarded) | Task 6 |
| `POST /runs/{id}/layer/focused-l2` (flag-guarded, gate-checked) | Task 6 |
| Sidebar form (conditional on flag) | Task 7 |
| L2 button points to focused-l2 for focused runs | Task 7 |
| L3 reused unchanged (`run_layer3` + existing route) | No change needed — existing route works |
| Post-L3 link engine hook reused | No change needed — `_post_layer3_hook` is run-agnostic |
| Existing cluster pipeline untouched | Enforced by constraints — verified in Task 4 step 6 |

**No placeholders found.** All steps contain concrete code.

**Type consistency:**
- `start_focused_article_run` → returns `run_id: str` ✓
- `run_focused_l1`, `run_focused_l2` → same signature as `run_layer1`/`run_layer2` ✓
- `OutlineGeneratorAgent.NAME = "outline_generator"` matches `node_outline_generator` import ✓
- `create_cluster(name, seed_topic, tenant_id)` matches actual DB signature ✓
- `create_article(title, slug, cluster_id, article_type, target_keywords, outline, tenant_id)` matches actual DB signature ✓
