# Sensitivity Test Framework — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a 30-configuration pipeline sensitivity test harness that measures the marginal impact of every agent and model choice on cost, speed, and article quality — exporting everything as structured JSON/CSV for post-run Claude analysis.

**Architecture:** A standalone Python test suite that monkeypatches model lookups and agent classes to inject overrides without touching production code. A shared baseline run captures SERP data once; all 30 configs fork from it, re-running only the layers relevant to each variation. Results are written incrementally per config and assembled into a self-contained HTML report at the end.

**Tech Stack:** Python 3.11 stdlib (`concurrent.futures`, `argparse`, `csv`, `shutil`, `pathlib`), existing `orchestrator.py`, `db/artifacts.py`, `db/sqlite_ops.py`, `llm.py`, `config_loader.py`, LangGraph (already installed).

## Global Constraints

- Topic fixed as `"HSR Layout"`, tenant fixed as `"alldoors"`
- SerpAPI called exactly once (the shared baseline L1 run)
- No modifications to any production file (`orchestrator.py`, `graph/`, `agents/`, `llm.py`, `config_loader.py`)
- Judge model hard-coded to `claude-haiku-4-5-20251001`
- All test files live under `tests/`; results under `tests/sensitivity_results/`
- `sensitivity_report.html` written to project root (next to `app.py`)
- Concurrency default 4; each config gets its own `run_id` / `runs/{run_id}/` directory
- Resume: skip a config if `tests/sensitivity_results/{name}.json` exists with `status == "completed"`
- `_post_layer3_hook` must be suppressed in all test runs (avoids link-engine side-effects)
- For "l3_only" configs: clone baseline cluster + articles in DB before running L3, so parallel runs don't clobber each other's DB rows

---

## File Map

| File | New / Modified | Responsibility |
|---|---|---|
| `tests/hsr_benchmark.py` | New | Frozen HSR Layout benchmark spec (pure data, no imports) |
| `tests/benchmark_judge.py` | New | Single Haiku LLM judge — article quality + input utilisation |
| `tests/sensitivity_config.py` | New | All 30 test configs as Python dicts + helper accessors |
| `tests/test_run_manager.py` | New | Create test runs, copy/link artifacts, zero-out stubs, clone clusters, collect results |
| `tests/pipeline_runner.py` | New | Model override context manager, agent skip patches, per-config execution logic |
| `tests/report_generator.py` | New | Render `sensitivity_report.html` from result dicts |
| `tests/sensitivity_test.py` | New | CLI entry point — baseline management, parallel execution, CSV/JSON export |

---

## Task 1: Scaffolding + hsr_benchmark.py

**Files:**
- Create: `tests/__init__.py` (empty)
- Create: `tests/sensitivity_results/.gitkeep`
- Create: `tests/sensitivity_results/articles/.gitkeep`
- Create: `tests/hsr_benchmark.py`

**Interfaces:**
- Produces: `BENCHMARK` dict consumed by `benchmark_judge.py`

- [ ] **Step 1: Create directory structure**

```bash
mkdir -p tests/sensitivity_results/articles
touch tests/__init__.py
touch tests/sensitivity_results/.gitkeep
touch tests/sensitivity_results/articles/.gitkeep
```

- [ ] **Step 2: Write `tests/hsr_benchmark.py`**

```python
"""
Frozen HSR Layout benchmark spec.
All values are derived from the benchmark document provided June 2026.
No imports — pure data.
"""

BENCHMARK = {
    "topic": "HSR Layout",
    "target_url_slug": "/hsr-layout-bangalore-guide",
    "word_count_range": (1500, 2000),
    "primary_keyword": "hsr layout",
    "primary_keyword_density_target": 0.012,  # 1.2%

    "required_h2_sections": [
        "What is HSR Layout",          # full form + history
        "HSR Layout Sectors",          # zone by zone
        "Metro",                       # connectivity 2025
        "Rent Prices",                 # tabular data
        "Property Rates",              # investment outlook
        "Schools",                     # amenities
        "Startup Hub",                 # co-working
        "Koramangala",                 # comparison
        "Final Verdict",               # CTA
    ],

    "paa_questions": [
        "What is the full form of HSR Layout?",
        "Is HSR Layout good for living in Bangalore?",
        "What is the average rent in HSR Layout?",
        "Is HSR Layout near metro station?",
        "What are the sectors in HSR Layout?",
        "Is HSR Layout expensive compared to Koramangala?",
    ],

    "autocomplete_signals": [
        "hsr layout bangalore",
        "hsr layout full form",
        "hsr layout property rates 2025",
        "hsr layout metro station",
        "startup offices hsr layout",
    ],

    "rising_queries": [
        "hsr layout metro 2025",
        "hsr layout property rates 2025",
        "hsr layout blue line metro",
        "flats for rent hsr layout 2bhk 2025",
    ],

    "keyword_density_targets": {
        "hsr layout":                  0.012,
        "hsr layout bangalore":        0.008,
        "flats for rent in hsr layout": 0.006,
        "hsr layout property rates":   0.004,
        "hsr layout metro station":    0.003,
        "hsr layout sectors":          0.003,
    },

    "tone_rules": [
        "third-person narration",
        "authoritative yet accessible",
        "no superlatives",
        "British Indian English (flat not apartment, lakh not million)",
        "no em-dashes",
    ],

    "data_requirements": [
        "rent price table by BHK type",
        "property rate per sqft range",
        "sector characterisation table",
        "metro station timeline",
        "HSR vs Koramangala comparison table",
    ],

    "on_page_checklist": [
        "primary keyword in first 100 words",
        "primary keyword in last paragraph",
        "at least one data table",
        "FAQ section with PAA-aligned questions",
        "word count 1500-2000",
    ],
}

# The full benchmark article text — used by judge as the gold-standard prose reference.
BENCHMARK_ARTICLE_EXCERPT = """
HSR Layout stands for Hosur–Sarjapur Road Layout — a name that directly describes
its geography. The Bangalore Development Authority (BDA) planned the area starting
in 1985. Today it has evolved into a premium mixed-use suburb with strong commercial
and co-living activity.

Sectors 1–7 are laid out in a grid of north-south mains and east-west crosses.
Sector 2 and Sector 1 command a premium for rentals and buying.

Rent: 1 BHK ₹15,000–30,000 | 2 BHK ₹28,000–55,000 | 3 BHK ₹45,000–1,30,000.
Property rates: ₹11,000–18,000 per sqft.

Blue Line metro station under construction within the layout, targeted mid-2026.
Yellow Line at Silk Board already operational.

Top schools: National Public School, Euro School HSR, JSS Public School.
Co-working: WeWork, Bhive, Innov8 all present.

HSR Layout vs Koramangala: HSR wins on rent-per-sqft and family friendliness;
Koramangala wins on nightlife and dining.
""".strip()
```

- [ ] **Step 3: Verify import**

```bash
cd "C:\Users\Shrey\OneDrive\Desktop\BlogContent-AI-Agent-Swarm"
python -c "from tests.hsr_benchmark import BENCHMARK; print(len(BENCHMARK['required_h2_sections']), 'H2s,', len(BENCHMARK['paa_questions']), 'PAAs')"
```

Expected: `9 H2s, 6 PAAs`

- [ ] **Step 4: Commit**

```bash
git add tests/__init__.py tests/hsr_benchmark.py tests/sensitivity_results/.gitkeep tests/sensitivity_results/articles/.gitkeep
git commit -m "feat(sensitivity): scaffold + hsr benchmark spec"
```

---

## Task 2: benchmark_judge.py

**Files:**
- Create: `tests/benchmark_judge.py`

**Interfaces:**
- Consumes: `BENCHMARK` from `tests/hsr_benchmark.py`; `call_llm` from `llm.py`
- Produces: `judge_article(content_md: str, writer_input_snapshot: dict, config_name: str) -> dict`

The judge returns the exact schema from spec Section 11. Uses `cache_system=True` so the benchmark system prompt is cached across all 30 calls (5-min Anthropic cache TTL, refreshed on each hit).

- [ ] **Step 1: Write `tests/benchmark_judge.py`**

```python
"""
benchmark_judge.py — single Haiku LLM judge.

Scores the generated article on:
  - Article quality vs HSR benchmark (5 dims × 10 pts = 50 pts)
  - Input utilisation (5 binary flags × 10 pts = 50 pts)
Total: 0–100.

One call per config. System prompt is cached server-side across all 30 calls.
"""
import json
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.hsr_benchmark import BENCHMARK

JUDGE_MODEL = "claude-haiku-4-5-20251001"

_SYSTEM = f"""You are an SEO content quality judge evaluating a blog article about HSR Layout, Bangalore.

## Benchmark Specification

Primary keyword: "{BENCHMARK['primary_keyword']}" — target density {BENCHMARK['primary_keyword_density_target']*100:.1f}%

Required H2 sections (9 total):
{chr(10).join(f"  - {h}" for h in BENCHMARK['required_h2_sections'])}

PAA questions that must be answered:
{chr(10).join(f"  - {q}" for q in BENCHMARK['paa_questions'])}

Tone rules:
{chr(10).join(f"  - {r}" for r in BENCHMARK['tone_rules'])}

Data requirements (at least 3 of 5 must be present):
{chr(10).join(f"  - {d}" for d in BENCHMARK['data_requirements'])}

## Scoring Rules

article_quality (max 50):
  h2_structure (0-10): how many required H2 sections are present and substantive? 10 = all 9 present.
  keyword_density (0-10): does "hsr layout" appear at ~1.2% density with correct placement?
  data_richness (0-10): are rent tables, property rates, sector data, comparison tables present?
  paa_coverage (0-10): how many of the 6 PAA questions are answered in the body?
  tone_compliance (0-10): third-person, no superlatives, British Indian English, no em-dashes?

input_utilisation (max 50, binary flags — true=10pts, false=0pts):
  seo_brief_followed: does keyword density / H2 structure match what an SEO brief would specify?
  competitor_signals_used: is there comparative language about other localities / competitors?
  trend_data_used: are 2025/2026 angles, rising queries (metro, property rates) referenced?
  faq_data_incorporated: is there a FAQ section with ≥3 PAA-aligned questions?
  research_prompt_followed: does the outline follow the 9-H2 structure from the brief?

Return STRICT JSON only — no preamble, no markdown fences:
{{
  "article_quality": {{
    "h2_structure": <int 0-10>,
    "keyword_density": <int 0-10>,
    "data_richness": <int 0-10>,
    "paa_coverage": <int 0-10>,
    "tone_compliance": <int 0-10>,
    "subtotal": <int 0-50>
  }},
  "input_utilisation": {{
    "seo_brief_followed": <bool>,
    "competitor_signals_used": <bool>,
    "trend_data_used": <bool>,
    "faq_data_incorporated": <bool>,
    "research_prompt_followed": <bool>,
    "subtotal": <int 0-50>
  }},
  "total_score": <int 0-100>,
  "verdict": "<one sentence summary of strengths and weaknesses>"
}}"""


def judge_article(
    content_md: str,
    writer_input_snapshot: dict,
    config_name: str,
) -> dict:
    """
    Score an article against the HSR benchmark.

    Args:
        content_md:            Full article markdown text.
        writer_input_snapshot: Dict with keys: seo_brief_present, faq_count,
                               competitor_signals_in_brief, keyword_density_plan_present,
                               word_count_target, outline_sections, paa_questions_in_brief.
        config_name:           Config identifier (used only in error messages).

    Returns:
        Dict matching the judge output schema, plus model_used / tokens_in /
        tokens_out / cost_usd for audit.
    """
    from llm import call_llm

    user_prompt = f"""Config: {config_name}

Writer received:
{json.dumps(writer_input_snapshot, indent=2)}

Article to evaluate ({len(content_md.split())} words):
---
{content_md[:8000]}
---
"""

    result = call_llm(
        prompt=user_prompt,
        system=_SYSTEM,
        model_role=None,          # bypassed — we set model directly below
        max_tokens=512,
        temperature=0.0,
        use_cache=True,
        cache_system=True,
        cache_namespace=f"judge:{config_name}",
        prefill='{"article_quality": {',
    )

    # call_llm returns a wrapper dict; extract the text
    raw_text = result.get("content", "") or result.get("text", "") or ""
    if not raw_text.startswith("{"):
        raw_text = '{"article_quality": {' + raw_text

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        # Attempt recovery
        import re
        match = re.search(r'\{.*\}', raw_text, re.DOTALL)
        parsed = json.loads(match.group()) if match else {}

    # Compute subtotals if missing (defensive)
    aq = parsed.get("article_quality", {})
    iu = parsed.get("input_utilisation", {})
    aq["subtotal"] = sum(aq.get(k, 0) for k in ("h2_structure", "keyword_density", "data_richness", "paa_coverage", "tone_compliance"))
    iu["subtotal"] = sum(10 for k in ("seo_brief_followed", "competitor_signals_used", "trend_data_used", "faq_data_incorporated", "research_prompt_followed") if iu.get(k))
    parsed["total_score"] = aq["subtotal"] + iu["subtotal"]

    return {
        "model_used": JUDGE_MODEL,
        "tokens_in":  result.get("tokens_in", 0),
        "tokens_out": result.get("tokens_out", 0),
        "cost_usd":   result.get("cost_usd", 0.0),
        "cached":     result.get("cached", False),
        "article_quality":    aq,
        "input_utilisation":  iu,
        "total_score":        parsed.get("total_score", 0),
        "verdict":            parsed.get("verdict", ""),
    }
```

**Note:** `call_llm` uses `model = get_model(model_role)` internally. Since the judge must always use Haiku regardless of the active model override, patch the call: replace `model_role=None` with a direct model injection. Read `llm.py:30-80` to confirm the exact kwarg — it may be `model` or `model_override`. If `call_llm` does not accept a direct model string, add a thin wrapper that temporarily patches `get_model` to return `JUDGE_MODEL` for the duration of the judge call.

- [ ] **Step 2: Read `llm.py` lines 30-100 to confirm how to force the Haiku model**

```bash
python -c "import inspect, sys; sys.path.insert(0,''); from llm import call_llm; print(inspect.signature(call_llm))"
```

If `call_llm` has no `model` kwarg, add a helper at the top of `benchmark_judge.py`:

```python
import contextlib
import config_loader as _cl

@contextlib.contextmanager
def _force_haiku():
    orig = _cl.get_model
    _cl.get_model = lambda role="bulk": JUDGE_MODEL
    import llm as _llm
    _llm.get_model = _cl.get_model
    try:
        yield
    finally:
        _cl.get_model = orig
        _llm.get_model = orig
```

Then wrap the `call_llm` call inside `with _force_haiku():`.

- [ ] **Step 3: Smoke-test the judge (no API call — mock the llm)**

Create `tests/test_benchmark_judge.py`:

```python
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_judge_output_schema():
    """Judge returns correct schema shape when llm is mocked."""
    import unittest.mock as mock

    fake_llm_result = {
        "content": json.dumps({
            "article_quality": {
                "h2_structure": 8, "keyword_density": 7, "data_richness": 9,
                "paa_coverage": 7, "tone_compliance": 9, "subtotal": 40
            },
            "input_utilisation": {
                "seo_brief_followed": True, "competitor_signals_used": False,
                "trend_data_used": True, "faq_data_incorporated": True,
                "research_prompt_followed": True, "subtotal": 40
            },
            "total_score": 80,
            "verdict": "Strong article with clear keyword placement."
        }),
        "tokens_in": 500, "tokens_out": 200, "cost_usd": 0.003, "cached": False,
    }

    with mock.patch("llm.call_llm", return_value=fake_llm_result):
        from tests.benchmark_judge import judge_article
        result = judge_article(
            content_md="# HSR Layout\n\nThis is the hsr layout bangalore guide...",
            writer_input_snapshot={"seo_brief_present": True, "faq_count": 5,
                                   "competitor_signals_in_brief": True,
                                   "keyword_density_plan_present": True,
                                   "word_count_target": 1100,
                                   "outline_sections": 9, "paa_questions_in_brief": 5},
            config_name="test_config",
        )

    assert "article_quality" in result
    assert "input_utilisation" in result
    assert "total_score" in result
    assert result["total_score"] == 80
    assert result["article_quality"]["subtotal"] == 40
    assert result["input_utilisation"]["subtotal"] == 40
    print("PASS: judge output schema correct")

if __name__ == "__main__":
    test_judge_output_schema()
```

- [ ] **Step 4: Run the test**

```bash
python tests/test_benchmark_judge.py
```

Expected: `PASS: judge output schema correct`

- [ ] **Step 5: Commit**

```bash
git add tests/benchmark_judge.py tests/test_benchmark_judge.py
git commit -m "feat(sensitivity): benchmark judge — Haiku single-call scorer"
```

---

## Task 3: sensitivity_config.py — Test Matrix

**Files:**
- Create: `tests/sensitivity_config.py`

**Interfaces:**
- Produces:
  - `TEST_CONFIGS: list[dict]` — all 30 configs
  - `get_configs_for_groups(groups: list[str]) -> list[dict]`
  - `get_config_by_name(name: str) -> dict`
  - `RERUN_FROM` constants: `"keyword_mapper"`, `"content_architect"`, `"l2_and_l3"`, `"l3_only"`

Each config dict shape:
```python
{
    "name": str,
    "group": str,           # "model_variants" | "l1_data_ablations" | "l2_ablations" | "l3_ablations" | "word_count_variants" | "combined_extremes"
    "model_map": {          # keys: "writer", "architect", "bulk"
        "writer":    str,
        "architect": str,
        "bulk":      str,
    },
    "zero_out_agents": list[str],    # L1 agents whose output to stub before downstream runs
    "skip_l2_agents":  list[str],    # L2 agents to no-op
    "skip_l3_agents":  list[str],    # L3 agents to no-op
    "word_count_target": int,        # patched into content_architect output before L3
    "rerun_from": str,               # one of RERUN_FROM constants
}
```

- [ ] **Step 1: Write `tests/sensitivity_config.py`**

```python
"""
sensitivity_config.py — All 30 test configurations.
"""

SONNET = "claude-sonnet-4-6"
HAIKU  = "claude-haiku-4-5-20251001"

DEFAULT_MODELS = {"writer": SONNET, "architect": SONNET, "bulk": HAIKU}
ALL_HAIKU      = {"writer": HAIKU,  "architect": HAIKU,  "bulk": HAIKU}
ALL_SONNET     = {"writer": SONNET, "architect": SONNET, "bulk": SONNET}

# rerun_from constants
RERUN_KW_MAPPER       = "keyword_mapper"    # copy trend+competitor; re-run kw_mapper→seo_intel→L2→L3
RERUN_CONTENT_ARCH    = "content_architect" # copy L1 fully; re-run L2→L3
RERUN_L2_AND_L3       = "l2_and_l3"        # copy L1 fully; re-run L2 (with skips)→L3
RERUN_L3_ONLY         = "l3_only"           # copy L1+L2; clone cluster; run L3 only

DEFAULT_WC = 1100

TEST_CONFIGS = [
    # ── Group 1: Model Variants ────────────────────────────────────────────
    {
        "name": "baseline",
        "group": "model_variants",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "all_haiku",
        "group": "model_variants",
        "model_map": ALL_HAIKU,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "all_sonnet",
        "group": "model_variants",
        "model_map": ALL_SONNET,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "haiku_writer",
        "group": "model_variants",
        "model_map": {"writer": HAIKU, "architect": SONNET, "bulk": HAIKU},
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "haiku_architect",
        "group": "model_variants",
        "model_map": {"writer": SONNET, "architect": HAIKU, "bulk": HAIKU},
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "sonnet_bulk",
        "group": "model_variants",
        "model_map": {"writer": SONNET, "architect": SONNET, "bulk": SONNET},
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },

    # ── Group 2: L1 Data Ablations ─────────────────────────────────────────
    {
        "name": "no_trend_data",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["trend_scout"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "no_competitor_data",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["competitor_spy"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "no_seo_intel_data",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["seo_intelligence_engine"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_CONTENT_ARCH,
    },
    {
        "name": "no_keyword_mapper_data",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["keyword_mapper"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_CONTENT_ARCH,
    },
    {
        "name": "no_trend_no_competitor",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["trend_scout", "competitor_spy"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "bare_l1",
        "group": "l1_data_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": ["trend_scout", "competitor_spy", "seo_intelligence_engine"],
        "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_KW_MAPPER,
    },

    # ── Group 3: L2 Agent Ablations ────────────────────────────────────────
    {
        "name": "no_faq_architect",
        "group": "l2_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": ["faq_architect"],
        "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L2_AND_L3,
    },
    {
        "name": "no_research_prompt",
        "group": "l2_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": ["research_prompt_generator"],
        "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L2_AND_L3,
    },
    {
        "name": "no_faq_no_rpg",
        "group": "l2_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": ["faq_architect", "research_prompt_generator"],
        "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L2_AND_L3,
    },
    {
        "name": "bare_l2",
        "group": "l2_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": ["faq_architect", "research_prompt_generator"],
        "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L2_AND_L3,
    },

    # ── Group 4: L3 Agent Ablations ────────────────────────────────────────
    {
        "name": "no_fact_verifier",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_brand_auditor",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["brand_auditor"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_rewriter",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_meta_tagger",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["meta_tagger"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_qa_layer",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "writer_plus_meta_only",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_rewrite_only",
        "group": "l3_ablations",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },

    # ── Group 5: Word Count Variants ───────────────────────────────────────
    {
        "name": "short_form",
        "group": "word_count_variants",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 800,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "medium_form",
        "group": "word_count_variants",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 1100,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "long_form",
        "group": "word_count_variants",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 1500,
        "rerun_from": RERUN_L3_ONLY,
    },

    # ── Group 6: Combined Extremes ─────────────────────────────────────────
    {
        "name": "max_quality",
        "group": "combined_extremes",
        "model_map": ALL_SONNET,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 1500,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "min_cost",
        "group": "combined_extremes",
        "model_map": ALL_HAIKU,
        "zero_out_agents": [],
        "skip_l2_agents": ["faq_architect", "research_prompt_generator"],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": 800,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "speed_optimized",
        "group": "combined_extremes",
        "model_map": {"writer": HAIKU, "architect": SONNET, "bulk": HAIKU},
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": 1100,
        "rerun_from": RERUN_KW_MAPPER,
    },
    {
        "name": "production_candidate",
        "group": "combined_extremes",
        "model_map": DEFAULT_MODELS,
        "zero_out_agents": [],
        "skip_l2_agents": [],
        "skip_l3_agents": ["brand_auditor"],
        "word_count_target": 1100,
        "rerun_from": RERUN_L3_ONLY,
    },
]


def get_configs_for_groups(groups: list) -> list:
    return [c for c in TEST_CONFIGS if c["group"] in groups]


def get_config_by_name(name: str) -> dict:
    for c in TEST_CONFIGS:
        if c["name"] == name:
            return c
    raise KeyError(f"No config named {name!r}")


ALL_GROUPS = [
    "model_variants", "l1_data_ablations", "l2_ablations",
    "l3_ablations", "word_count_variants", "combined_extremes",
]
```

- [ ] **Step 2: Verify config count and uniqueness**

```bash
python -c "
from tests.sensitivity_config import TEST_CONFIGS
names = [c['name'] for c in TEST_CONFIGS]
print(f'{len(TEST_CONFIGS)} configs')
dups = [n for n in names if names.count(n) > 1]
print(f'Duplicates: {dups or \"none\"}')
groups = {}
for c in TEST_CONFIGS:
    groups[c['group']] = groups.get(c['group'], 0) + 1
for g, n in groups.items():
    print(f'  {g}: {n}')
"
```

Expected: `30 configs`, no duplicates, groups sum to 30.

- [ ] **Step 3: Commit**

```bash
git add tests/sensitivity_config.py
git commit -m "feat(sensitivity): 30-config test matrix"
```

---

## Task 4: test_run_manager.py

**Files:**
- Create: `tests/test_run_manager.py`

**Interfaces:**
- Consumes: `db/artifacts.py`, `db/sqlite_ops.py`, `orchestrator.py`
- Produces:
  - `setup_test_run(baseline_run_id: str, config: dict) -> str` — creates new run_id, copies/links artifacts
  - `zero_out_agent(run_id: str, agent_name: str) -> None` — writes stub output
  - `patch_word_count_target(run_id: str, word_count: int) -> None`
  - `clone_baseline_cluster(baseline_run_id: str, test_run_id: str) -> tuple[str, str]` — returns (new_cluster_id, hub_article_id)
  - `get_hub_article_id(run_id: str) -> str`
  - `build_writer_input_snapshot(run_id: str, article_id: str) -> dict`
  - `collect_agent_metrics(run_id: str) -> dict` — all agent metadata.json as nested dict
  - `collect_article(run_id: str, article_id: str) -> dict`

**L1 stubs** — neutral output dicts that satisfy downstream schema validation:

```python
L1_STUBS = {
    "trend_scout": {
        "paa_questions": [], "autocomplete": [], "related_searches": [],
        "trends": {}, "serp_results_summary": [],
        "raw_data": {"paa_questions": [], "autocomplete": [], "related_searches": [],
                     "trends": {}, "serp_results_summary": [], "aeo_scores": []},
        "analysis": {}, "cost_usd": 0, "serp_calls_used": 0,
    },
    "competitor_spy": {
        "competitor_coverage": [], "coverage_gaps": [], "our_advantages": [],
        "raw_results": [], "url_inventory": [], "serp_ownership": [],
    },
    "seo_intelligence_engine": {
        "content_brief_signals": [], "snippet_sniper": [], "schema_vacuums": [],
        "aeo_quick_wins": [], "keyword_volumes": {}, "serp_ownership_map": [],
        "summary": "", "volume_source": "stub",
    },
    "keyword_mapper": {
        "keyword_groups": [], "summary": "", "total_keywords": 0,
    },
}
```

- [ ] **Step 1: Write `tests/test_run_manager.py`**

```python
"""
test_run_manager.py — artifact management for sensitivity test runs.
"""
import json
import os
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.artifacts import (
    get_pipeline_run, save_artifact, load_artifact, update_pipeline_run,
)
from db.sqlite_ops import db_conn, get_articles_by_cluster

RUNS_DIR = Path(__file__).parent.parent / "runs"

# ── Neutral stubs for zeroed L1 agents ─────────────────────────────────────
L1_STUBS = {
    "trend_scout": {
        "paa_questions": [], "autocomplete": [], "related_searches": [],
        "trends": {}, "serp_results_summary": [],
        "raw_data": {"paa_questions": [], "autocomplete": [], "related_searches": [],
                     "trends": {}, "serp_results_summary": [], "aeo_scores": []},
        "analysis": {}, "cost_usd": 0, "serp_calls_used": 0,
    },
    "competitor_spy": {
        "competitor_coverage": [], "coverage_gaps": [], "our_advantages": [],
        "raw_results": [], "url_inventory": [], "serp_ownership": [],
    },
    "seo_intelligence_engine": {
        "content_brief_signals": [], "snippet_sniper": [], "schema_vacuums": [],
        "aeo_quick_wins": [], "keyword_volumes": {}, "serp_ownership_map": [],
        "summary": "", "volume_source": "stub",
    },
    "keyword_mapper": {
        "keyword_groups": [], "summary": "", "total_keywords": 0,
    },
}

# Agents whose artifacts are copied from baseline for each rerun_from strategy
_COPY_FOR_STRATEGY = {
    "keyword_mapper":   ["trend_scout", "competitor_spy"],
    "content_architect": ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine"],
    "l2_and_l3":        ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine"],
    "l3_only":          ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine",
                         "content_architect", "faq_architect", "research_prompt_generator"],
}

ALL_TRACKED_AGENTS = [
    "trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine",
    "content_architect", "faq_architect", "research_prompt_generator",
    "lead_writer", "fact_verifier", "brand_auditor", "rewriter", "meta_tagger",
]

SKIPPED_META = {
    "status": "skipped", "duration_seconds": 0, "cost_usd": 0,
    "llm_calls": 0, "llm_cache_hits": 0, "tokens_in": 0, "tokens_out": 0,
    "serp_calls": 0, "serp_cache_hits": 0, "attempts": 0,
    "validation_problems": [], "validation_passed": True,
}


def _hardlink_tree(src: Path, dst: Path) -> None:
    """Hard-link all files from src/ into dst/. Falls back to copy if cross-device."""
    if not src.exists():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(item, target)
            except OSError:
                shutil.copy2(item, target)


def setup_test_run(baseline_run_id: str, config: dict) -> str:
    """
    Create a new pipeline run seeded from baseline artifacts.
    Returns the new run_id.
    """
    from orchestrator import start_pipeline_run, approve_gate

    run_id = start_pipeline_run(
        "HSR Layout",
        notes=f"sensitivity:{config['name']}",
        tenant_id="alldoors",
    )

    baseline_dir = RUNS_DIR / baseline_run_id
    test_dir = RUNS_DIR / run_id

    # Copy / hard-link agents from baseline based on strategy
    for agent_name in _COPY_FOR_STRATEGY.get(config["rerun_from"], []):
        _hardlink_tree(baseline_dir / agent_name, test_dir / agent_name)

    # Copy _pipeline input artifact so agents can read tenant_id
    _hardlink_tree(baseline_dir / "_pipeline", test_dir / "_pipeline")

    # Apply zero-outs (overwrite the hard-linked output with a stub)
    for agent_name in config.get("zero_out_agents", []):
        zero_out_agent(run_id, agent_name)

    # For l3_only: copy cluster_id from baseline so L3 can find articles
    if config["rerun_from"] == "l3_only":
        baseline_run = get_pipeline_run(baseline_run_id)
        update_pipeline_run(run_id, cluster_id=baseline_run.get("cluster_id"),
                            gate_status="approved", status="running",
                            current_stage="layer2_done")
    else:
        # Approve gate so run_layer2 proceeds
        approve_gate(run_id)
        update_pipeline_run(run_id, status="running")

    return run_id


def zero_out_agent(run_id: str, agent_name: str) -> None:
    """Replace an agent's output artifact with a neutral stub."""
    stub = L1_STUBS.get(agent_name, {})
    save_artifact(run_id, agent_name, "output", stub)
    save_artifact(run_id, agent_name, "metadata", {
        **SKIPPED_META,
        "agent": agent_name,
        "status": "zeroed",
        "completed_at": datetime.now().isoformat(),
    })


def patch_word_count_target(run_id: str, word_count: int) -> None:
    """
    Overwrite word_count_target in all articles in content_architect output.
    Called before L3 runs.
    """
    ca_out = load_artifact(run_id, "content_architect", "output") or {}
    articles = (ca_out.get("cluster_plan") or {}).get("articles", [])
    for art in articles:
        art["word_count_target"] = word_count
    if articles:
        save_artifact(run_id, "content_architect", "output", ca_out)


def clone_baseline_cluster(baseline_run_id: str, test_run_id: str) -> tuple:
    """
    Duplicate the baseline cluster + articles in the DB under new IDs.
    Links the new cluster_id to test_run_id.
    Returns (new_cluster_id, hub_article_id).
    """
    baseline_run = get_pipeline_run(baseline_run_id)
    baseline_cluster_id = baseline_run.get("cluster_id")
    if not baseline_cluster_id:
        raise RuntimeError(f"Baseline run {baseline_run_id} has no cluster_id")

    new_cluster_id = str(uuid.uuid4())
    id_map = {}  # old_id -> new_id

    with db_conn() as conn:
        # Get column names for articles table
        cursor = conn.execute("SELECT * FROM articles LIMIT 0")
        art_cols = [d[0] for d in cursor.description]

        rows = conn.execute(
            "SELECT * FROM articles WHERE cluster_id = ?",
            (baseline_cluster_id,)
        ).fetchall()

        for row in rows:
            art = dict(zip(art_cols, row))
            new_id = str(uuid.uuid4())
            id_map[art["id"]] = new_id
            art["id"] = new_id
            art["cluster_id"] = new_cluster_id
            # Reset L3 fields so they start fresh
            for field in ("content_md", "word_count", "brand_tone_score",
                          "fact_check_score", "readability_score",
                          "meta_title", "meta_description", "slug"):
                art[field] = None
            art["status"] = "planned"
            art["current_stage"] = "planned"
            art["history"] = "[]"
            placeholders = ", ".join("?" * len(art_cols))
            conn.execute(
                f"INSERT INTO articles ({', '.join(art_cols)}) VALUES ({placeholders})",
                [art.get(c) for c in art_cols],
            )

        # Clone cluster record
        cluster_cursor = conn.execute("SELECT * FROM clusters LIMIT 0")
        cluster_cols = [d[0] for d in cluster_cursor.description]
        cluster_row = conn.execute(
            "SELECT * FROM clusters WHERE id = ?", (baseline_cluster_id,)
        ).fetchone()

        hub_article_id = None
        if cluster_row:
            cluster = dict(zip(cluster_cols, cluster_row))
            old_hub_ids   = json.loads(cluster.get("hub_article_ids",   "[]") or "[]")
            old_spoke_ids = json.loads(cluster.get("spoke_article_ids", "[]") or "[]")
            new_hub_ids   = [id_map.get(i, i) for i in old_hub_ids]
            new_spoke_ids = [id_map.get(i, i) for i in old_spoke_ids]
            cluster["id"]               = new_cluster_id
            cluster["hub_article_ids"]  = json.dumps(new_hub_ids)
            cluster["spoke_article_ids"] = json.dumps(new_spoke_ids)
            conn.execute(
                f"INSERT INTO clusters ({', '.join(cluster_cols)}) VALUES ({', '.join('?' * len(cluster_cols))})",
                [cluster.get(c) for c in cluster_cols],
            )
            hub_article_id = new_hub_ids[0] if new_hub_ids else (list(id_map.values())[0] if id_map else None)

        conn.commit()

    # Link new cluster to test run
    update_pipeline_run(test_run_id, cluster_id=new_cluster_id)
    return new_cluster_id, hub_article_id


def get_hub_article_id(run_id: str) -> str:
    """Return the first (hub) article ID for this run's cluster."""
    run = get_pipeline_run(run_id)
    cluster_id = run.get("cluster_id")
    if not cluster_id:
        raise RuntimeError(f"Run {run_id} has no cluster_id")

    with db_conn() as conn:
        cluster_row = conn.execute(
            "SELECT hub_article_ids FROM clusters WHERE id = ?", (cluster_id,)
        ).fetchone()
        if cluster_row and cluster_row[0]:
            hub_ids = json.loads(cluster_row[0] or "[]")
            if hub_ids:
                return hub_ids[0]

    # Fallback: first article in cluster
    arts = get_articles_by_cluster(cluster_id) or []
    if not arts:
        raise RuntimeError(f"No articles in cluster {cluster_id}")
    return arts[0]["id"]


def build_writer_input_snapshot(run_id: str, article_id: str) -> dict:
    """
    Extract a summary of what the lead_writer received as input.
    Reads from the lead_writer's saved input artifact.
    """
    writer_input = load_artifact(run_id, "lead_writer", "input") or {}
    rpg_out = load_artifact(run_id, "research_prompt_generator", "output") or {}
    faq_out = load_artifact(run_id, "faq_architect", "output") or {}
    ca_out  = load_artifact(run_id, "content_architect", "output") or {}

    # SEO brief for this article
    seo_briefs = rpg_out.get("article_seo_briefs") or []
    seo_brief = next((b for b in seo_briefs if b.get("article_id") == article_id), None)

    # FAQs for this article
    faqs_by_article = faq_out.get("faqs_by_article") or {}
    faq_list = faqs_by_article.get(article_id) or []

    # Outline from content_architect
    ca_articles = (ca_out.get("cluster_plan") or {}).get("articles") or []
    ca_art = next((a for a in ca_articles if a.get("db_id") == article_id), {})
    outline = ca_art.get("outline") or []

    # Check competitor signals in brief
    brief_str = json.dumps(seo_brief or {})
    competitor_signals = any(kw in brief_str.lower() for kw in
                             ["competitor", "rival", "alternative", "compared", "vs"])

    return {
        "seo_brief_present":             seo_brief is not None,
        "faq_count":                     len(faq_list),
        "competitor_signals_in_brief":   competitor_signals,
        "keyword_density_plan_present":  bool((seo_brief or {}).get("keyword_density_plan")),
        "word_count_target":             ca_art.get("word_count_target") or 1100,
        "outline_sections":              len(outline),
        "paa_questions_in_brief":        len((seo_brief or {}).get("paa_questions_to_answer") or []),
    }


def collect_agent_metrics(run_id: str) -> dict:
    """Read metadata.json for every agent. Returns nested dict keyed by agent name."""
    metrics = {}
    for agent_name in ALL_TRACKED_AGENTS:
        meta = load_artifact(run_id, agent_name, "metadata") or {}
        metrics[agent_name] = {
            "status":              meta.get("status", "pending"),
            "cost_usd":            meta.get("cost_usd", 0) or 0,
            "duration_seconds":    meta.get("duration_seconds", 0) or 0,
            "llm_calls":           meta.get("llm_calls", 0) or 0,
            "llm_cache_hits":      meta.get("llm_cache_hits", 0) or 0,
            "tokens_in":           meta.get("tokens_in", 0) or 0,
            "tokens_out":          meta.get("tokens_out", 0) or 0,
            "serp_calls":          meta.get("serp_calls", 0) or 0,
            "serp_cache_hits":     meta.get("serp_cache_hits", 0) or 0,
            "attempts":            meta.get("attempts", 0) or 0,
            "validation_problems": meta.get("validation_problems") or [],
        }
    return metrics


def collect_article(run_id: str, article_id: str) -> dict:
    """Read final article from DB."""
    from db.sqlite_ops import get_article
    art = get_article(article_id) or {}
    content_md = art.get("content_md") or ""
    try:
        faq_count = len(json.loads(art.get("faq_json") or "[]"))
    except Exception:
        faq_count = 0
    return {
        "word_count":        art.get("word_count") or len(content_md.split()),
        "content_md":        content_md,
        "brand_tone_score":  art.get("brand_tone_score"),
        "fact_check_score":  art.get("fact_check_score"),
        "readability_score": art.get("readability_score"),
        "meta_title":        art.get("meta_title") or "",
        "meta_description":  art.get("meta_description") or "",
        "faq_count":         faq_count,
    }
```

- [ ] **Step 2: Smoke-test artifact collection (reads an existing run)**

```bash
python -c "
import sys; sys.path.insert(0,'')
from tests.test_run_manager import collect_agent_metrics, L1_STUBS
print('L1_STUBS keys:', list(L1_STUBS.keys()))
print('collect_agent_metrics signature OK')
"
```

Expected: prints stub keys, no import error.

- [ ] **Step 3: Commit**

```bash
git add tests/test_run_manager.py
git commit -m "feat(sensitivity): test run manager — artifact setup, clone, collect"
```

---

## Task 5: pipeline_runner.py

**Files:**
- Create: `tests/pipeline_runner.py`

**Interfaces:**
- Consumes: `tests/test_run_manager.py`, `tests/sensitivity_config.py`, `orchestrator.py`, `graph/nodes.py` (via monkeypatching), `agents/*`
- Produces:
  - `run_baseline(topic: str) -> str` — runs full L1+L2, returns run_id
  - `run_config(baseline_run_id: str, config: dict) -> dict` — executes one config, returns raw result dict (no judge yet)

**Key mechanisms:**

**Model override** — must patch both the `config_loader` module attribute AND the `llm` module's local name binding, since `llm.py` uses `from config_loader import get_model` (local binding):

```python
import config_loader as _cl
import llm as _llm
_original_get_model = _cl.get_model
```

**Agent skip patches** — monkeypatch the agent CLASS in its module before LangGraph's node function runs. The node functions do `from agents.X import XAgent` inside the function body, which reads the current module attribute at call time:

```python
import agents.fact_verifier as _fv_mod
_orig = _fv_mod.FactVerifierAgent
_fv_mod.FactVerifierAgent = _make_skip_class("fact_verifier", run_id)
# ... run graph ...
_fv_mod.FactVerifierAgent = _orig
```

**`_post_layer3_hook` suppression** — patch orchestrator module before calling `run_layer3`:

```python
import orchestrator as _orch
_orig_hook = _orch._post_layer3_hook
_orch._post_layer3_hook = lambda run_id: None
```

- [ ] **Step 1: Write `tests/pipeline_runner.py`**

```python
"""
pipeline_runner.py — executes one sensitivity test configuration.

No production files are modified. All overrides are applied via monkeypatching
within a try/finally block to guarantee cleanup even on failure.
"""
import importlib
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config_loader as _cl
import llm as _llm
import orchestrator as _orch
from db.artifacts import save_artifact, update_pipeline_run
from tests.test_run_manager import (
    setup_test_run, patch_word_count_target, clone_baseline_cluster,
    get_hub_article_id, build_writer_input_snapshot,
    collect_agent_metrics, collect_article, SKIPPED_META,
)

_ORIGINAL_GET_MODEL = _cl.get_model
_ORIGINAL_HOOK      = _orch._post_layer3_hook

# Map: agent_name -> (module_path, class_attribute_name)
_L2_AGENT_MODULES = {
    "faq_architect":           ("agents.faq_architect",           "FAQArchitectAgent"),
    "research_prompt_generator": ("agents.research_prompt_generator", "ResearchPromptGeneratorAgent"),
}
_L3_AGENT_MODULES = {
    "fact_verifier": ("agents.fact_verifier", "FactVerifierAgent"),
    "brand_auditor": ("agents.brand_auditor", "BrandAuditorAgent"),
    "rewriter":      ("agents.rewriter",      "RewriterAgent"),
    "meta_tagger":   ("agents.meta_tagger",   "MetaTaggerAgent"),
}


def _make_skip_class(agent_name: str, run_id: str):
    """Return a no-op class that writes 'skipped' metadata and leaves DB untouched."""
    class _SkippedAgent:
        def __init__(self, *args, **kwargs):
            self._run_id = run_id

        def run(self, agent_input):
            save_artifact(self._run_id, agent_name, "input",  agent_input or {})
            save_artifact(self._run_id, agent_name, "output", {})
            save_artifact(self._run_id, agent_name, "metadata", {
                **SKIPPED_META,
                "agent": agent_name,
                "completed_at": datetime.now().isoformat(),
            })
            return {}

    _SkippedAgent.__name__ = f"Skipped_{agent_name}"
    return _SkippedAgent


@contextmanager
def _model_override(model_map: dict):
    """Temporarily replace get_model with a version that reads from model_map."""
    def _override(role="bulk"):
        return model_map.get(role, _ORIGINAL_GET_MODEL(role))

    _cl.get_model  = _override
    _llm.get_model = _override
    try:
        yield
    finally:
        _cl.get_model  = _ORIGINAL_GET_MODEL
        _llm.get_model = _ORIGINAL_GET_MODEL


@contextmanager
def _agent_skips(skip_l2: list, skip_l3: list, run_id: str):
    """Monkeypatch listed agent classes to no-ops. Restores originals on exit."""
    patches = []  # list of (module, attr_name, original_class)

    all_skips = {**{n: _L2_AGENT_MODULES[n] for n in skip_l2 if n in _L2_AGENT_MODULES},
                 **{n: _L3_AGENT_MODULES[n] for n in skip_l3 if n in _L3_AGENT_MODULES}}

    for agent_name, (mod_path, class_attr) in all_skips.items():
        mod = importlib.import_module(mod_path)
        orig = getattr(mod, class_attr)
        setattr(mod, class_attr, _make_skip_class(agent_name, run_id))
        patches.append((mod, class_attr, orig))

    try:
        yield
    finally:
        for mod, attr, orig in patches:
            setattr(mod, attr, orig)


@contextmanager
def _suppress_post_l3_hook():
    _orch._post_layer3_hook = lambda run_id: None
    try:
        yield
    finally:
        _orch._post_layer3_hook = _ORIGINAL_HOOK


def run_baseline(topic: str = "HSR Layout") -> str:
    """
    Run full L1+L2 for the given topic. Returns run_id.
    Gate is auto-approved so L2 can proceed.
    This is the ONLY place SerpAPI is called.
    """
    run_id = _orch.start_pipeline_run(topic, tenant_id="alldoors")
    print(f"[baseline] run_id={run_id}")

    print("[baseline] Running Layer 1...")
    _orch.run_layer1(run_id)

    print("[baseline] Auto-approving gate...")
    _orch.approve_gate(run_id)

    print("[baseline] Running Layer 2...")
    with _suppress_post_l3_hook():
        _orch.run_layer2(run_id)

    print(f"[baseline] Done. run_id={run_id}")
    return run_id


def run_config(baseline_run_id: str, config: dict) -> dict:
    """
    Execute one test configuration. Returns the raw result dict
    (without judge scores — those are added in sensitivity_test.py).
    """
    name       = config["name"]
    rerun_from = config["rerun_from"]
    model_map  = config["model_map"]
    skip_l2    = config.get("skip_l2_agents", [])
    skip_l3    = config.get("skip_l3_agents", [])
    wc_target  = config.get("word_count_target", 1100)

    print(f"\n[{name}] Setting up test run (rerun_from={rerun_from})...")
    started_at = datetime.now().isoformat()
    t0 = time.time()

    run_id = setup_test_run(baseline_run_id, config)
    print(f"[{name}] run_id={run_id}")

    try:
        with _model_override(model_map), _agent_skips(skip_l2, skip_l3, run_id), _suppress_post_l3_hook():
            _execute_layers(run_id, config, baseline_run_id)

        # After layers complete, get hub article id
        article_id = get_hub_article_id(run_id)
        print(f"[{name}] hub article_id={article_id}")

        agent_metrics      = collect_agent_metrics(run_id)
        writer_snapshot    = build_writer_input_snapshot(run_id, article_id)
        article            = collect_article(run_id, article_id)

    except Exception as exc:
        elapsed = round(time.time() - t0, 1)
        return {
            "config_name":         name,
            "group":               config["group"],
            "status":              "failed",
            "error":               str(exc),
            "run_id":              run_id,
            "baseline_run_id":     baseline_run_id,
            "started_at":          started_at,
            "completed_at":        datetime.now().isoformat(),
            "total_duration_seconds": elapsed,
            "config_definition":   config,
        }

    elapsed = round(time.time() - t0, 1)

    # Aggregate totals
    totals = {
        "total_cost_usd":    sum(m["cost_usd"]         for m in agent_metrics.values()),
        "total_duration_seconds": elapsed,
        "total_llm_calls":   sum(m["llm_calls"]        for m in agent_metrics.values()),
        "total_tokens_in":   sum(m["tokens_in"]        for m in agent_metrics.values()),
        "total_tokens_out":  sum(m["tokens_out"]       for m in agent_metrics.values()),
        "total_serp_calls":  sum(m["serp_calls"]       for m in agent_metrics.values()),
    }

    print(f"[{name}] Done in {elapsed}s | cost=${totals['total_cost_usd']:.4f} | words={article['word_count']}")

    return {
        "config_name":         name,
        "group":               config["group"],
        "status":              "completed",
        "config_definition":   config,
        "run_id":              run_id,
        "baseline_run_id":     baseline_run_id,
        "started_at":          started_at,
        "completed_at":        datetime.now().isoformat(),
        **totals,
        "agent_metrics":       agent_metrics,
        "writer_input_snapshot": writer_snapshot,
        "article":             article,
        "judge":               None,  # filled in by sensitivity_test.py after this returns
    }


def _execute_layers(run_id: str, config: dict, baseline_run_id: str) -> None:
    """
    Run the pipeline layers appropriate for this config's rerun_from strategy.
    Model override and skip patches are already active (applied by caller).
    """
    from tests.sensitivity_config import (
        RERUN_KW_MAPPER, RERUN_CONTENT_ARCH, RERUN_L2_AND_L3, RERUN_L3_ONLY,
    )

    rerun_from = config["rerun_from"]
    wc_target  = config.get("word_count_target", 1100)

    if rerun_from == RERUN_KW_MAPPER:
        # Re-run: keyword_mapper → seo_intel → L2 → L3
        _orch.rerun_agent(run_id, "keyword_mapper")
        _orch.rerun_agent(run_id, "seo_intelligence_engine")
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_CONTENT_ARCH:
        # Re-run: L2 (from content_architect) → L3
        # zero_out_agents already applied to seo_intel or keyword_mapper artifacts
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_L2_AND_L3:
        # Re-run: full L2 with skipped agents → L3
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_L3_ONLY:
        # Clone baseline cluster → patch WC → run L3 on hub article only
        _, hub_article_id = clone_baseline_cluster(baseline_run_id, run_id)
        patch_word_count_target(run_id, wc_target)
        _orch.run_layer3(run_id, article_ids=[hub_article_id])

    else:
        raise ValueError(f"Unknown rerun_from: {rerun_from!r}")


def _finish_l3(run_id: str, wc_target: int, baseline_run_id) -> None:
    """Patch word count, get hub article, run L3 for hub only."""
    patch_word_count_target(run_id, wc_target)
    hub_id = get_hub_article_id(run_id)
    _orch.run_layer3(run_id, article_ids=[hub_id])
```

- [ ] **Step 2: Smoke-test import**

```bash
python -c "from tests.pipeline_runner import run_baseline, run_config; print('OK')"
```

Expected: `OK` (no import errors).

- [ ] **Step 3: Commit**

```bash
git add tests/pipeline_runner.py
git commit -m "feat(sensitivity): pipeline runner — model override + agent skip execution engine"
```

---

## Task 6: sensitivity_test.py — CLI + Export

**Files:**
- Create: `tests/sensitivity_test.py`

**Interfaces:**
- Consumes: all prior modules
- Produces: `tests/sensitivity_results/{name}.json`, `master_export.json`, `metrics_summary.csv`, `agents_detail.csv`, `articles/{name}.md`, calls `report_generator.generate_report()`

- [ ] **Step 1: Write `tests/sensitivity_test.py`**

```python
"""
sensitivity_test.py — CLI entry point for the sensitivity test suite.

Usage:
  python tests/sensitivity_test.py                          # full suite
  python tests/sensitivity_test.py --reset-baseline         # regenerate baseline
  python tests/sensitivity_test.py --groups model_variants  # specific groups
  python tests/sensitivity_test.py --configs baseline all_haiku
  python tests/sensitivity_test.py --concurrency 2
  python tests/sensitivity_test.py --failed-only
  python tests/sensitivity_test.py --no-judge
  python tests/sensitivity_test.py --report-only
"""
import argparse
import csv
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS_DIR  = Path(__file__).parent / "sensitivity_results"
ARTICLES_DIR = RESULTS_DIR / "articles"
BASELINE_ID_FILE = RESULTS_DIR / ".baseline_run_id"
REPORT_PATH  = Path(__file__).parent.parent / "sensitivity_report.html"

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
ARTICLES_DIR.mkdir(parents=True, exist_ok=True)

_results_lock = threading.Lock()


# ── Baseline management ────────────────────────────────────────────────────

def get_or_create_baseline(reset: bool = False) -> str:
    from tests.pipeline_runner import run_baseline

    if not reset and BASELINE_ID_FILE.exists():
        run_id = BASELINE_ID_FILE.read_text().strip()
        # Verify baseline artifacts still exist
        runs_dir = Path(__file__).parent.parent / "runs" / run_id
        if runs_dir.exists() and (runs_dir / "trend_scout").exists():
            print(f"[baseline] Reusing existing baseline: {run_id}")
            return run_id
        print("[baseline] Baseline directory missing — regenerating...")

    print("[baseline] Running full L1+L2 baseline...")
    run_id = run_baseline("HSR Layout")
    BASELINE_ID_FILE.write_text(run_id)
    print(f"[baseline] Saved baseline run_id: {run_id}")
    return run_id


# ── Single config execution ────────────────────────────────────────────────

def execute_config(baseline_run_id: str, config: dict, run_judge: bool) -> dict:
    """Run one config and return its full result dict (with judge if run_judge)."""
    from tests.pipeline_runner import run_config
    from tests.benchmark_judge import judge_article

    result = run_config(baseline_run_id, config)

    if run_judge and result["status"] == "completed":
        article   = result.get("article", {})
        snapshot  = result.get("writer_input_snapshot", {})
        try:
            judge_result = judge_article(
                content_md=article.get("content_md", ""),
                writer_input_snapshot=snapshot,
                config_name=config["name"],
            )
            result["judge"] = judge_result
        except Exception as e:
            result["judge"] = {"error": str(e), "total_score": 0}

    return result


# ── Write outputs for one completed config ─────────────────────────────────

def write_config_outputs(result: dict) -> None:
    name = result["config_name"]

    # Strip content_md from result before saving JSON (save it separately as .md)
    content_md = (result.get("article") or {}).pop("content_md", "") or ""

    result_path = RESULTS_DIR / f"{name}.json"
    result_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    article_path = ARTICLES_DIR / f"{name}.md"
    article_path.write_text(content_md, encoding="utf-8")

    print(f"  → Saved {name}.json ({len(content_md.split())} words)")


# ── Export: master JSON ────────────────────────────────────────────────────

def write_master_export(results: list) -> None:
    master_path = RESULTS_DIR / "master_export.json"
    with open(master_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"[export] master_export.json written ({len(results)} configs)")


# ── Export: CSVs ───────────────────────────────────────────────────────────

_METRIC_COLS = [
    "config_name", "group", "status",
    "total_cost_usd", "total_duration_seconds", "total_llm_calls",
    "total_tokens_in", "total_tokens_out", "total_serp_calls",
    "word_count", "brand_tone_score", "fact_check_score", "readability_score",
    "judge_total_score", "judge_article_quality", "judge_utilisation",
    "judge_h2", "judge_kw_density", "judge_data", "judge_paa", "judge_tone",
    "seo_brief_present", "faq_count", "competitor_signals_in_brief",
    "keyword_density_plan_present", "word_count_target", "outline_sections",
]

_AGENT_COLS = [
    "config_name", "group", "agent",
    "status", "cost_usd", "duration_seconds",
    "llm_calls", "llm_cache_hits", "tokens_in", "tokens_out",
    "serp_calls", "serp_cache_hits", "attempts",
]


def write_csvs(results: list) -> None:
    summary_path = RESULTS_DIR / "metrics_summary.csv"
    detail_path  = RESULTS_DIR / "agents_detail.csv"

    with open(summary_path, "w", newline="", encoding="utf-8") as sf, \
         open(detail_path,  "w", newline="", encoding="utf-8") as df:

        sw = csv.DictWriter(sf, fieldnames=_METRIC_COLS, extrasaction="ignore")
        dw = csv.DictWriter(df, fieldnames=_AGENT_COLS,  extrasaction="ignore")
        sw.writeheader()
        dw.writeheader()

        for r in results:
            art   = r.get("article") or {}
            snap  = r.get("writer_input_snapshot") or {}
            judge = r.get("judge") or {}
            aq    = judge.get("article_quality") or {}
            iu    = judge.get("input_utilisation") or {}

            sw.writerow({
                "config_name":        r.get("config_name"),
                "group":              r.get("group"),
                "status":             r.get("status"),
                "total_cost_usd":     r.get("total_cost_usd"),
                "total_duration_seconds": r.get("total_duration_seconds"),
                "total_llm_calls":    r.get("total_llm_calls"),
                "total_tokens_in":    r.get("total_tokens_in"),
                "total_tokens_out":   r.get("total_tokens_out"),
                "total_serp_calls":   r.get("total_serp_calls"),
                "word_count":         art.get("word_count"),
                "brand_tone_score":   art.get("brand_tone_score"),
                "fact_check_score":   art.get("fact_check_score"),
                "readability_score":  art.get("readability_score"),
                "judge_total_score":  judge.get("total_score"),
                "judge_article_quality": aq.get("subtotal"),
                "judge_utilisation":  iu.get("subtotal"),
                "judge_h2":           aq.get("h2_structure"),
                "judge_kw_density":   aq.get("keyword_density"),
                "judge_data":         aq.get("data_richness"),
                "judge_paa":          aq.get("paa_coverage"),
                "judge_tone":         aq.get("tone_compliance"),
                "seo_brief_present":  snap.get("seo_brief_present"),
                "faq_count":          snap.get("faq_count"),
                "competitor_signals_in_brief": snap.get("competitor_signals_in_brief"),
                "keyword_density_plan_present": snap.get("keyword_density_plan_present"),
                "word_count_target":  snap.get("word_count_target"),
                "outline_sections":   snap.get("outline_sections"),
            })

            for agent_name, m in (r.get("agent_metrics") or {}).items():
                dw.writerow({
                    "config_name":   r.get("config_name"),
                    "group":         r.get("group"),
                    "agent":         agent_name,
                    "status":        m.get("status"),
                    "cost_usd":      m.get("cost_usd"),
                    "duration_seconds": m.get("duration_seconds"),
                    "llm_calls":     m.get("llm_calls"),
                    "llm_cache_hits": m.get("llm_cache_hits"),
                    "tokens_in":     m.get("tokens_in"),
                    "tokens_out":    m.get("tokens_out"),
                    "serp_calls":    m.get("serp_calls"),
                    "serp_cache_hits": m.get("serp_cache_hits"),
                    "attempts":      m.get("attempts"),
                })

    print(f"[export] metrics_summary.csv + agents_detail.csv written")


# ── Main ───────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Sensitivity test suite")
    parser.add_argument("--reset-baseline",  action="store_true")
    parser.add_argument("--groups",          nargs="+")
    parser.add_argument("--configs",         nargs="+")
    parser.add_argument("--concurrency",     type=int, default=4)
    parser.add_argument("--failed-only",     action="store_true")
    parser.add_argument("--no-judge",        action="store_true")
    parser.add_argument("--report-only",     action="store_true")
    args = parser.parse_args()

    from tests.sensitivity_config import TEST_CONFIGS, ALL_GROUPS, get_configs_for_groups, get_config_by_name
    from tests import report_generator

    # ── Report-only mode ──────────────────────────────────────────────────
    if args.report_only:
        results = _load_existing_results()
        html = report_generator.generate_report(results)
        REPORT_PATH.write_text(html, encoding="utf-8")
        print(f"[report] Written to {REPORT_PATH}")
        return

    # ── Baseline ─────────────────────────────────────────────────────────
    baseline_run_id = get_or_create_baseline(reset=args.reset_baseline)

    # ── Select configs ────────────────────────────────────────────────────
    if args.configs:
        configs = [get_config_by_name(n) for n in args.configs]
    elif args.groups:
        configs = get_configs_for_groups(args.groups)
    else:
        configs = list(TEST_CONFIGS)

    if args.failed_only:
        configs = [c for c in configs if _is_failed(c["name"])]

    # Skip already-completed configs (resume mode)
    pending = [c for c in configs if not _is_completed(c["name"])]
    skipped_count = len(configs) - len(pending)
    if skipped_count:
        print(f"[resume] Skipping {skipped_count} already-completed configs")

    print(f"\n{'='*60}")
    print(f"Sensitivity Test Suite")
    print(f"  Baseline: {baseline_run_id}")
    print(f"  Configs to run: {len(pending)} / {len(configs)}")
    print(f"  Concurrency: {args.concurrency}")
    print(f"  Judge: {'disabled' if args.no_judge else 'enabled (Haiku)'}")
    print(f"{'='*60}\n")

    run_judge = not args.no_judge
    completed_results = []

    # ── Parallel execution ────────────────────────────────────────────────
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = {
            pool.submit(execute_config, baseline_run_id, cfg, run_judge): cfg
            for cfg in pending
        }
        for future in as_completed(futures):
            cfg    = futures[future]
            result = future.result()
            with _results_lock:
                write_config_outputs(result)
                completed_results.append(result)

    # ── Load existing completed results (for configs skipped via resume) ──
    all_results = _load_existing_results()

    # ── Export ────────────────────────────────────────────────────────────
    print("\n[export] Writing master_export.json...")
    write_master_export(all_results)
    print("[export] Writing CSVs...")
    write_csvs(all_results)

    # ── Report ────────────────────────────────────────────────────────────
    print("[report] Generating HTML report...")
    html = report_generator.generate_report(all_results)
    REPORT_PATH.write_text(html, encoding="utf-8")
    print(f"[report] Written to {REPORT_PATH}")

    # ── Summary ───────────────────────────────────────────────────────────
    ok  = sum(1 for r in all_results if r.get("status") == "completed")
    bad = sum(1 for r in all_results if r.get("status") == "failed")
    total_cost = sum((r.get("total_cost_usd") or 0) for r in all_results)
    print(f"\n{'='*60}")
    print(f"Done: {ok} completed, {bad} failed | Total cost: ${total_cost:.4f}")
    print(f"{'='*60}")


def _is_completed(config_name: str) -> bool:
    p = RESULTS_DIR / f"{config_name}.json"
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d.get("status") == "completed"
    except Exception:
        return False


def _is_failed(config_name: str) -> bool:
    p = RESULTS_DIR / f"{config_name}.json"
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d.get("status") == "failed"
    except Exception:
        return False


def _load_existing_results() -> list:
    results = []
    for f in sorted(RESULTS_DIR.glob("*.json")):
        if f.name == "master_export.json":
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            # Re-attach article markdown
            md_path = ARTICLES_DIR / f"{d.get('config_name', f.stem)}.md"
            if md_path.exists() and d.get("article"):
                d["article"]["content_md"] = md_path.read_text(encoding="utf-8")
            results.append(d)
        except Exception:
            pass
    return results


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify CLI parses correctly**

```bash
python tests/sensitivity_test.py --help
```

Expected: prints usage without error.

- [ ] **Step 3: Commit**

```bash
git add tests/sensitivity_test.py
git commit -m "feat(sensitivity): CLI runner — parallel execution, resume, export"
```

---

## Task 7: report_generator.py — HTML Report

**Files:**
- Create: `tests/report_generator.py`

**Interfaces:**
- Consumes: list of result dicts from `_load_existing_results()`
- Produces: `generate_report(results: list) -> str` — self-contained HTML

- [ ] **Step 1: Write `tests/report_generator.py`**

```python
"""
report_generator.py — renders sensitivity_report.html.

Self-contained: Chart.js is embedded as a data URI / inline script.
No external network calls. Works offline.
"""
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Minimal Chart.js 4.x UMD build — fetched once and embedded.
# Replace this placeholder with the actual minified content of
# https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js
# Download it once: curl -o tests/_chartjs.min.js <url>
# Then: CHARTJS = open('tests/_chartjs.min.js').read()
# For development, we load it from disk if present, else stub.
def _load_chartjs() -> str:
    candidate = os.path.join(os.path.dirname(__file__), "_chartjs.min.js")
    if os.path.exists(candidate):
        with open(candidate, encoding="utf-8") as f:
            return f.read()
    # Stub — charts will not render but HTML structure is valid
    return "console.warn('Chart.js not embedded — run: python tests/download_chartjs.py');"


def generate_report(results: list) -> str:
    if not results:
        return "<html><body><h1>No results yet.</h1></body></html>"

    now      = datetime.now().strftime("%Y-%m-%d %H:%M")
    ok       = [r for r in results if r.get("status") == "completed"]
    failed   = [r for r in results if r.get("status") == "failed"]
    total_cost = sum((r.get("total_cost_usd") or 0) for r in ok)

    chartjs = _load_chartjs()

    # ── Data prep ──────────────────────────────────────────────────────────
    config_names   = [r["config_name"] for r in results]
    groups         = sorted({r.get("group", "") for r in results})
    group_colours  = {g: c for g, c in zip(groups, [
        "#6366f1", "#f59e0b", "#10b981", "#ef4444", "#3b82f6", "#8b5cf6",
    ])}

    def _val(r, *keys, default=0):
        v = r
        for k in keys:
            v = (v or {}).get(k, default) if isinstance(v, dict) else default
        return v if v is not None else default

    costs     = [_val(r, "total_cost_usd")         for r in results]
    durations = [_val(r, "total_duration_seconds")  for r in results]
    words     = [_val(r, "article", "word_count")   for r in results]
    scores    = [_val(r, "judge", "total_score")    for r in results]
    colours   = [group_colours.get(r.get("group",""), "#94a3b8") for r in results]

    # Input utilisation matrix (5 flags per config)
    UTIL_FLAGS = ["seo_brief_followed", "competitor_signals_used",
                  "trend_data_used", "faq_data_incorporated", "research_prompt_followed"]
    util_matrix = {
        r["config_name"]: {
            f: _val(r, "judge", "input_utilisation", f, default=False)
            for f in UTIL_FLAGS
        }
        for r in results
    }

    # Per-agent cost stacked bar data
    ALL_AGENTS = ["lead_writer", "fact_verifier", "brand_auditor", "rewriter", "meta_tagger",
                  "research_prompt_generator", "faq_architect", "content_architect",
                  "seo_intelligence_engine", "keyword_mapper"]
    AGENT_COLORS = ["#6366f1","#f59e0b","#10b981","#ef4444","#3b82f6",
                    "#8b5cf6","#ec4899","#14b8a6","#f97316","#84cc16"]
    agent_cost_datasets = []
    for i, agent in enumerate(ALL_AGENTS):
        agent_cost_datasets.append({
            "label": agent,
            "data":  [_val(r, "agent_metrics", agent, "cost_usd") for r in results],
            "backgroundColor": AGENT_COLORS[i % len(AGENT_COLORS)],
        })

    # Table rows
    table_rows = ""
    for r in results:
        status_badge = (
            '<span style="color:#10b981">✓</span>' if r.get("status") == "completed"
            else '<span style="color:#ef4444">✗</span>'
        )
        art   = r.get("article") or {}
        judge = r.get("judge") or {}
        aq    = (judge.get("article_quality") or {})
        iu    = (judge.get("input_utilisation") or {})
        snap  = r.get("writer_input_snapshot") or {}

        util_flags_html = "".join(
            f'<span title="{f}" style="color:{"#10b981" if iu.get(f) else "#ef4444"}">{"✓" if iu.get(f) else "✗"}</span> '
            for f in UTIL_FLAGS
        )

        table_rows += f"""
        <tr>
          <td>{status_badge} {r.get("config_name","")}</td>
          <td><span style="color:{group_colours.get(r.get('group',''),'#94a3b8')}">{r.get("group","")}</span></td>
          <td>{judge.get("total_score","—")}</td>
          <td>{aq.get("subtotal","—")}</td>
          <td>{iu.get("subtotal","—")}</td>
          <td>${(r.get("total_cost_usd") or 0):.4f}</td>
          <td>{int(r.get("total_duration_seconds") or 0)}s</td>
          <td>{art.get("word_count","—")}</td>
          <td>{art.get("brand_tone_score","—")}</td>
          <td>{art.get("fact_check_score","—")}</td>
          <td>{util_flags_html}</td>
          <td><a href="sensitivity_results/{r.get('config_name','')}.json" target="_blank">JSON</a></td>
        </tr>"""

    # Article preview cards
    article_cards = ""
    for r in ok[:15]:  # limit to first 15 to keep file manageable
        art_md = (r.get("article") or {}).get("content_md") or ""
        preview = art_md[:600].replace("<", "&lt;").replace(">", "&gt;")
        judge   = r.get("judge") or {}
        article_cards += f"""
        <details style="margin:8px 0;border:1px solid #334155;border-radius:6px;padding:8px">
          <summary style="cursor:pointer;font-weight:600">{r['config_name']}
            — score: {judge.get('total_score','?')} / 100
            — {(r.get('article') or {}).get('word_count','?')} words
          </summary>
          <p style="color:#94a3b8;font-size:13px;font-style:italic">{judge.get('verdict','')}</p>
          <pre style="font-size:12px;white-space:pre-wrap;color:#e2e8f0">{preview}...</pre>
        </details>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sensitivity Test Report — HSR Layout — {now}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: #0f172a; color: #e2e8f0; font-family: system-ui, sans-serif; padding: 24px; }}
  h1 {{ font-size: 22px; color: #f8fafc; margin-bottom: 4px; }}
  h2 {{ font-size: 16px; color: #94a3b8; margin: 28px 0 12px; text-transform: uppercase; letter-spacing:.05em }}
  .meta {{ color: #64748b; font-size: 13px; margin-bottom: 24px; }}
  .stat-row {{ display: flex; gap: 16px; margin-bottom: 24px; flex-wrap: wrap; }}
  .stat {{ background: #1e293b; border-radius: 8px; padding: 16px 20px; min-width: 140px; }}
  .stat .val {{ font-size: 28px; font-weight: 700; color: #6366f1; }}
  .stat .lbl {{ font-size: 12px; color: #64748b; margin-top: 2px; }}
  .chart-row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 24px; }}
  .chart-box {{ background: #1e293b; border-radius: 8px; padding: 16px; }}
  canvas {{ max-height: 280px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; background: #1e293b; border-radius: 8px; overflow: hidden; }}
  th {{ background: #0f172a; color: #94a3b8; padding: 10px 8px; text-align: left; font-weight: 600; font-size: 11px; text-transform: uppercase; }}
  td {{ padding: 9px 8px; border-top: 1px solid #0f172a; vertical-align: middle; }}
  tr:hover td {{ background: #263348; }}
  a {{ color: #6366f1; text-decoration: none; }}
  .overflow {{ overflow-x: auto; }}
</style>
</head>
<body>
<h1>Sensitivity Test Report — HSR Layout</h1>
<p class="meta">Generated: {now} | Baseline run + {len(results)} configurations</p>

<div class="stat-row">
  <div class="stat"><div class="val">{len(ok)}</div><div class="lbl">Completed</div></div>
  <div class="stat"><div class="val">{len(failed)}</div><div class="lbl">Failed</div></div>
  <div class="stat"><div class="val">${total_cost:.3f}</div><div class="lbl">Total cost (excl. baseline)</div></div>
  <div class="stat"><div class="val">{max((judge.get("total_score") or 0) for r in ok for judge in [r.get("judge") or {}]) if ok else 0}</div><div class="lbl">Best judge score</div></div>
</div>

<h2>Score & Cost Comparison</h2>
<div class="chart-row">
  <div class="chart-box"><canvas id="scoreChart"></canvas></div>
  <div class="chart-box"><canvas id="costChart"></canvas></div>
</div>

<div class="chart-row">
  <div class="chart-box"><canvas id="timeChart"></canvas></div>
  <div class="chart-box"><canvas id="wordChart"></canvas></div>
</div>

<h2>Per-Agent Cost Breakdown</h2>
<div class="chart-box" style="margin-bottom:24px">
  <canvas id="agentCostChart" style="max-height:350px"></canvas>
</div>

<h2>All Configs — Results Table</h2>
<div class="overflow" style="margin-bottom:24px">
<table>
  <thead><tr>
    <th>Config</th><th>Group</th><th>Score</th><th>Quality</th><th>Utilisation</th>
    <th>Cost</th><th>Time</th><th>Words</th><th>Brand</th><th>Fact</th>
    <th>Input flags</th><th>Data</th>
  </tr></thead>
  <tbody>{table_rows}</tbody>
</table>
</div>

<h2>Article Previews</h2>
{article_cards}

<script>
{chartjs}
</script>
<script>
const names   = {json.dumps(config_names)};
const costs   = {json.dumps(costs)};
const dur     = {json.dumps(durations)};
const words   = {json.dumps(words)};
const scores  = {json.dumps(scores)};
const colours = {json.dumps(colours)};

function makeBar(id, label, data, colours) {{
  new Chart(document.getElementById(id), {{
    type: 'bar',
    data: {{ labels: names, datasets: [{{ label, data, backgroundColor: colours }}] }},
    options: {{
      plugins: {{ legend: {{ display: false }} }},
      scales: {{
        x: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }} }}, grid: {{ color: '#1e293b' }} }},
        y: {{ ticks: {{ color: '#94a3b8' }}, grid: {{ color: '#334155' }} }},
      }},
    }},
  }});
}}

makeBar('scoreChart', 'Judge score (/100)', scores, colours);
makeBar('costChart',  'Cost (USD)',          costs,  colours);
makeBar('timeChart',  'Duration (s)',        dur,    colours);
makeBar('wordChart',  'Word count',          words,  colours);

// Stacked agent cost
new Chart(document.getElementById('agentCostChart'), {{
  type: 'bar',
  data: {{ labels: names, datasets: {json.dumps(agent_cost_datasets)} }},
  options: {{
    plugins: {{ legend: {{ labels: {{ color: '#94a3b8', font: {{ size: 11 }} }} }} }},
    scales: {{
      x: {{ stacked: true, ticks: {{ color: '#94a3b8', font: {{ size: 10 }} }}, grid: {{ color: '#1e293b' }} }},
      y: {{ stacked: true, ticks: {{ color: '#94a3b8' }}, grid: {{ color: '#334155' }} }},
    }},
  }},
}});
</script>
</body>
</html>"""
    return html
```

- [ ] **Step 2: Download Chart.js once**

Create `tests/download_chartjs.py`:

```python
"""Run once to embed Chart.js locally so the report has no external deps."""
import urllib.request, os
url = "https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"
out = os.path.join(os.path.dirname(__file__), "_chartjs.min.js")
print(f"Downloading Chart.js to {out}...")
urllib.request.urlretrieve(url, out)
print(f"Done. ({os.path.getsize(out)//1024} KB)")
```

```bash
python tests/download_chartjs.py
```

Expected: `Done. (~215 KB)`

- [ ] **Step 3: Smoke-test report generation**

```python
# tests/test_report.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_report_generates():
    from tests import report_generator
    fake_results = [{
        "config_name": "baseline", "group": "model_variants", "status": "completed",
        "total_cost_usd": 0.12, "total_duration_seconds": 180, "total_llm_calls": 15,
        "total_tokens_in": 20000, "total_tokens_out": 5000, "total_serp_calls": 0,
        "agent_metrics": {},
        "writer_input_snapshot": {
            "seo_brief_present": True, "faq_count": 5, "competitor_signals_in_brief": True,
            "keyword_density_plan_present": True, "word_count_target": 1100,
            "outline_sections": 9, "paa_questions_in_brief": 5,
        },
        "article": {
            "word_count": 1087, "content_md": "# HSR Layout\n\nTest article.",
            "brand_tone_score": 82, "fact_check_score": 91, "readability_score": 78,
            "meta_title": "HSR Layout Guide", "meta_description": "...", "faq_count": 5,
        },
        "judge": {
            "total_score": 78,
            "article_quality": {"h2_structure": 8, "keyword_density": 7, "data_richness": 8,
                                "paa_coverage": 7, "tone_compliance": 8, "subtotal": 38},
            "input_utilisation": {"seo_brief_followed": True, "competitor_signals_used": True,
                                  "trend_data_used": True, "faq_data_incorporated": True,
                                  "research_prompt_followed": False, "subtotal": 40},
            "verdict": "Strong article with good keyword coverage.",
        },
    }]
    html = report_generator.generate_report(fake_results)
    assert "<title>Sensitivity Test Report" in html
    assert "baseline" in html
    assert len(html) > 5000
    print(f"PASS: report generated ({len(html)} chars)")

if __name__ == "__main__":
    test_report_generates()
```

```bash
python tests/test_report.py
```

Expected: `PASS: report generated (NNNNN chars)`

- [ ] **Step 4: Commit**

```bash
git add tests/report_generator.py tests/download_chartjs.py tests/test_report.py
git commit -m "feat(sensitivity): HTML report generator with embedded Chart.js"
```

---

## Task 8: Dry Run — Baseline Only

Before running all 30 configs, verify the baseline + one config end-to-end. Run with `--concurrency 1` and a single config to catch any wiring issues before the full suite.

- [ ] **Step 1: Run baseline + one config**

```bash
python tests/sensitivity_test.py --configs baseline --concurrency 1 --no-judge
```

Expected:
- Prints `[baseline] Running full L1+L2 baseline...` (first run only) or `[baseline] Reusing existing baseline: prun-xxxx`
- Prints `[baseline] run_id=prun-xxxx`
- Prints `[baseline] Done in Xs`
- Creates `tests/sensitivity_results/baseline.json`
- Creates `tests/sensitivity_results/articles/baseline.md`

- [ ] **Step 2: Inspect baseline.json**

```bash
python -c "
import json
from pathlib import Path
d = json.loads(Path('tests/sensitivity_results/baseline.json').read_text())
print('Status:', d['status'])
print('Words:', d['article']['word_count'])
print('Cost:', d['total_cost_usd'])
print('Agents done:', [k for k,v in d['agent_metrics'].items() if v['status']=='completed'])
"
```

Expected: `Status: completed`, `Words: 800-1500`, all 10 agents present.

- [ ] **Step 3: Run with judge enabled**

```bash
python tests/sensitivity_test.py --configs baseline --concurrency 1
```

Expected: `baseline.json` now has `judge.total_score` populated.

- [ ] **Step 4: Commit**

```bash
git add tests/sensitivity_results/.gitkeep
git commit -m "test(sensitivity): dry run baseline verified"
```

---

## Task 9: Full Suite Run

- [ ] **Step 1: Run all 30 configs**

```bash
python tests/sensitivity_test.py --concurrency 4
```

Monitor: configs print `[{name}] Done in Xs | cost=$X.XXXX | words=NNNN` as they complete. Estimated total wall-clock: 25-40 min at concurrency 4.

- [ ] **Step 2: Check for failures**

```bash
python -c "
import json
from pathlib import Path
results = [json.loads(f.read_text()) for f in sorted(Path('tests/sensitivity_results').glob('*.json')) if f.name != 'master_export.json']
failed = [r['config_name'] for r in results if r.get('status') == 'failed']
print(f'{len(results)} results, {len(failed)} failed:', failed or 'none')
"
```

- [ ] **Step 3: Re-run failed configs only**

```bash
python tests/sensitivity_test.py --failed-only --concurrency 1
```

- [ ] **Step 4: Open report**

```bash
start sensitivity_report.html
```

Expected: HTML report opens in browser with all 30 configs charted.

- [ ] **Step 5: Final commit**

```bash
git add sensitivity_report.html tests/sensitivity_results/master_export.json tests/sensitivity_results/metrics_summary.csv tests/sensitivity_results/agents_detail.csv
git commit -m "feat(sensitivity): full 30-config suite results + visual report"
```

---

## Self-Review

**Spec coverage check:**

| Spec section | Task covering it |
|---|---|
| Baseline phase (S4) | Task 8 (dry run) + Task 5 `run_baseline` |
| 30 configs (S5) | Task 3 |
| Model override (S6a) | Task 5 `_model_override` |
| L1 data zeroing (S6b) | Task 4 `zero_out_agent` + L1_STUBS |
| L2 agent skipping (S6c) | Task 5 `_agent_skips` |
| L3 agent skipping (S6d) | Task 5 `_agent_skips` |
| Word count override (S6e) | Task 4 `patch_word_count_target` |
| Parallel execution (S7) | Task 6 ThreadPoolExecutor |
| Resume (S7) | Task 6 `_is_completed` |
| Hard-link artifacts (S7) | Task 4 `_hardlink_tree` |
| Error handling (S7) | Task 5 try/except in `run_config` |
| Data schema (S8) | Task 4 `collect_agent_metrics` + `collect_article` |
| Export files (S9) | Task 6 `write_master_export`, `write_csvs`, `write_config_outputs` |
| Visual report (S10) | Task 7 |
| LLM judge (S11) | Task 2 |
| CLI interface (S12) | Task 6 argparse |
| No production changes (S13) | Enforced throughout — all monkeypatching is local to test files |

**Placeholder scan:** None found — all steps have complete code.

**Type consistency:**
- `setup_test_run` returns `str` (run_id) — consumed correctly in `run_config`
- `clone_baseline_cluster` returns `tuple[str, str]` — destructured correctly in `_execute_layers`
- `collect_agent_metrics` returns `dict[str, dict]` — iterated correctly in `write_csvs`
- `judge_article` returns `dict` — accessed with `.get()` throughout

**One gap fixed:** `l3_only` configs that share the baseline cluster_id would overwrite each other's DB rows during parallel execution. Fixed in Task 4 via `clone_baseline_cluster` — each config gets its own cluster_id and article_ids before L3 runs.
