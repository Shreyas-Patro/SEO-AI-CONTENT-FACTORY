# Sensitivity Test Framework — Design Spec
**Date:** 2026-06-27  
**Topic:** LangGraph pipeline sensitivity testing  
**Status:** Approved for implementation planning

---

## 1. Purpose

Run the full AI agent pipeline against a fixed test topic ("HSR Layout") under 30 different configurations, capturing detailed metrics and a structured LLM quality judgement for each. The goal is to measure the marginal impact of every agent and model choice on cost, speed, and final article quality — without running any LLM inference during result analysis. All analysis is done post-run by loading the exported data into Claude.

---

## 2. Scope

**What is tested:** The full blog content pipeline from keyword mapping through article writing and QA.

**What is NOT tested:** Ingestion, interlinking, link engine, auth, or dashboard UI.

**Fixed inputs across all runs:**
- Topic: `HSR Layout`
- Tenant: `alldoors`
- SERP data: collected once in the shared baseline run; raw SerpAPI responses are frozen and reused verbatim by all subsequent configs.

---

## 3. File Layout

```
tests/
  sensitivity_test.py         ← CLI entry point and orchestration engine
  sensitivity_config.py       ← test matrix definition (all 30 configs as a list of dicts)
  benchmark_judge.py          ← single Haiku LLM judge (article quality + input utilisation)
  hsr_benchmark.py            ← frozen HSR Layout benchmark spec (H2s, PAAs, keywords, tone rules)
  sensitivity_results/
    .baseline_run_id           ← persists baseline run_id across invocations
    {config_name}.json         ← per-config result (written as each config completes)
    master_export.json         ← all configs combined (assembled at end)
    metrics_summary.csv        ← one row per config, all numeric metrics
    agents_detail.csv          ← one row per agent per config
    articles/
      {config_name}.md         ← full article markdown per config
  sensitivity_report.html      ← self-contained visual report (no CDN)
```

---

## 4. Baseline Phase

On first run (or if `.baseline_run_id` is missing/corrupted):

1. Create a pipeline run via `start_pipeline_run("HSR Layout", tenant_id="alldoors")`
2. Run **L1 in full**: `trend_scout` → `competitor_spy` → `keyword_mapper` → `seo_intelligence_engine`
   - This is the only point where SerpAPI is called
   - Raw SERP responses are persisted in the run's artifact store
3. Run **L2 in full**: `content_architect` → `faq_architect` → `research_prompt_generator`
4. Write the resulting `run_id` to `tests/sensitivity_results/.baseline_run_id`

On subsequent runs: read `.baseline_run_id`, verify the artifact directory exists, skip directly to the test matrix loop. The baseline can be regenerated with `--reset-baseline`.

---

## 5. Test Matrix — 30 Configurations

Each config is a dict with: `name`, `group`, `model_map`, `zero_out_agents`, `skip_l2_agents`, `skip_l3_agents`, `word_count_target`, `rerun_from`.

`rerun_from` tells the runner which layer to start from for this config (see Section 6).

### Group 1 — Model Variants (6 configs)
SERP data fixed. Re-runs from `keyword_mapper` so the LLM-analysis step reflects the model change.

| Config name | writer | architect | bulk |
|---|---|---|---|
| `baseline` | sonnet-4-6 | sonnet-4-6 | haiku-4-5 |
| `all_haiku` | haiku-4-5 | haiku-4-5 | haiku-4-5 |
| `all_sonnet` | sonnet-4-6 | sonnet-4-6 | sonnet-4-6 |
| `haiku_writer` | **haiku-4-5** | sonnet-4-6 | haiku-4-5 |
| `haiku_architect` | sonnet-4-6 | **haiku-4-5** | haiku-4-5 |
| `sonnet_bulk` | sonnet-4-6 | sonnet-4-6 | **sonnet-4-6** |

### Group 2 — L1 Data Ablations (6 configs)
Zero out the specified agent's output before it reaches downstream agents. Re-runs from `keyword_mapper` (or the first downstream consumer of the zeroed data) so the ablation actually propagates through L2 into the article.

| Config name | What is zeroed | Re-runs from |
|---|---|---|
| `no_trend_data` | trend_scout output | keyword_mapper |
| `no_competitor_data` | competitor_spy output | keyword_mapper |
| `no_seo_intel_data` | seo_intelligence_engine output | content_architect |
| `no_keyword_mapper_data` | keyword_mapper output | seo_intel + L2 |
| `no_trend_no_competitor` | trend_scout + competitor_spy | keyword_mapper |
| `bare_l1` | trend_scout + competitor_spy + seo_intel | keyword_mapper |

"Zeroing" means: copy the baseline artifact, replace the agent's output JSON with an empty/neutral stub that satisfies downstream schema validation, then run downstream layers normally.

### Group 3 — L2 Agent Ablations (4 configs)
Re-runs L2 with specified agent skipped, then L3.

| Config name | Skipped in L2 | Effect |
|---|---|---|
| `no_faq_architect` | faq_architect | Writer gets no FAQ plan; FAQ section absent or writer-generated |
| `no_research_prompt` | research_prompt_generator | Writer gets no SEO brief or keyword density plan |
| `no_faq_no_rpg` | faq_architect + research_prompt_generator | Writer gets only content_architect outline |
| `bare_l2` | faq_architect + research_prompt_generator | Alias for above, emphasising the minimal L2 state |

### Group 4 — L3 Agent Ablations (7 configs)
Re-runs L3 only. Skipped agents are no-ops: their input is passed through as their output unchanged.

| Config name | Skipped in L3 |
|---|---|
| `no_fact_verifier` | fact_verifier |
| `no_brand_auditor` | brand_auditor |
| `no_rewriter` | rewriter |
| `no_meta_tagger` | meta_tagger |
| `no_qa_layer` | fact_verifier + brand_auditor + rewriter |
| `writer_plus_meta_only` | fact_verifier + brand_auditor + rewriter (same as above, different label) |
| `no_rewrite_only` | rewriter only (fact + brand audits run, no rewrite) |

### Group 5 — Word Count Variants (3 configs)
Re-runs L3 only. Before L3 starts, the `word_count_target` field in the cached content_architect artifact is patched to the test value.

| Config name | word_count_target |
|---|---|
| `short_form` | 800 |
| `medium_form` | 1100 |
| `long_form` | 1500 |

### Group 6 — Combined Extremes (4 configs)

| Config name | Description | Re-runs from |
|---|---|---|
| `max_quality` | all_sonnet + all agents + 1500w | keyword_mapper |
| `min_cost` | all_haiku + no_qa_layer + bare_l2 + 800w | keyword_mapper |
| `speed_optimized` | haiku_writer + no_qa_layer + 1100w | keyword_mapper |
| `production_candidate` | baseline + skip brand_auditor only + 1100w | L3 |

---

## 6. Override Mechanism

### 6a. Model override
Monkeypatch `config_loader.get_model` and `llm.get_model` (since `llm.py` imports it at module level) before each config run. Restore original after.

```python
import config_loader, llm as llm_mod

_orig_get_model = config_loader.get_model

def _apply_model_override(model_map: dict):
    def _override(role="bulk"):
        return model_map.get(role, _orig_get_model(role))
    config_loader.get_model = _override
    llm_mod.get_model = _override          # patch the alias llm.py holds

def _restore_model_override():
    config_loader.get_model = _orig_get_model
    llm_mod.get_model = _orig_get_model
```

### 6b. L1 data zeroing
For each agent to zero out, load its `output.json` from the baseline artifact store, replace with a neutral stub, write to the test run's artifact directory before downstream agents execute.

Stubs preserve required schema keys with empty values so downstream agents don't crash on missing keys.

### 6c. L2 agent skipping
Before running `run_layer2_partial()`, set a skip list. Each skipped agent writes a pass-through artifact (empty output that satisfies the downstream schema) and records `status: skipped` in its metadata.

### 6d. L3 agent skipping
Same pattern: skipped L3 agents write a pass-through and record `status: skipped`. The article content passes through unchanged from `lead_writer` → skipped agents → `meta_tagger`.

### 6e. Word count override
Before running L3: load the test run's `content_architect/output.json`, update `cluster_plan.articles[0].word_count_target` to the test value, write back.

---

## 7. Execution Engine

### Concurrency
- Default: **4 configs run in parallel** using `concurrent.futures.ThreadPoolExecutor`
- Each config has its own `run_id` → its own `runs/{run_id}/` directory → no artifact conflicts
- SQLite uses WAL mode; brief writes during concurrent runs are safe
- Configurable via `--concurrency N` flag (use `--concurrency 1` to debug sequentially)

### Resume
- Before starting a config, check if `sensitivity_results/{config_name}.json` exists
- If it does and `status == "completed"`, skip it
- `--force` flag re-runs all configs regardless

### Baseline artifact linking
- When setting up a test run from the baseline, **hard-link** (not copy) artifact files that won't be mutated
- Only copy files that will be modified (e.g., agent outputs being zeroed or patched)
- Saves disk I/O and storage for 30 runs

### Error handling
- If a config run fails, write `status: "failed"` + error to its result JSON and continue to next config
- Failed configs are included in the report with a clear failure indicator
- Do not halt the full suite on a single config failure

---

## 8. Data Captured Per Config

```json
{
  "config_name": "no_competitor_data",
  "group": "l1_data_ablations",
  "status": "completed",
  "config_definition": {
    "model_map": { "writer": "claude-sonnet-4-6", "architect": "claude-sonnet-4-6", "bulk": "claude-haiku-4-5-20251001" },
    "zero_out_agents": ["competitor_spy"],
    "skip_l2_agents": [],
    "skip_l3_agents": [],
    "word_count_target": 1100,
    "rerun_from": "keyword_mapper"
  },
  "run_id": "prun-xxxx",
  "baseline_run_id": "prun-yyyy",
  "started_at": "2026-06-27T10:14:00",
  "completed_at": "2026-06-27T10:18:42",
  "total_duration_seconds": 282,
  "total_cost_usd": 0.148,
  "total_llm_calls": 21,
  "total_tokens_in": 48200,
  "total_tokens_out": 9800,
  "total_serp_calls": 0,
  "agent_metrics": {
    "keyword_mapper": {
      "status": "completed",
      "cost_usd": 0.004,
      "duration_seconds": 12.1,
      "llm_calls": 1,
      "llm_cache_hits": 0,
      "tokens_in": 1820,
      "tokens_out": 640,
      "serp_calls": 0,
      "serp_cache_hits": 0,
      "attempts": 1,
      "validation_problems": []
    },
    "seo_intelligence_engine": { "...": "..." },
    "content_architect":       { "...": "..." },
    "faq_architect":           { "...": "..." },
    "research_prompt_generator": { "...": "..." },
    "lead_writer":             { "...": "..." },
    "fact_verifier":           { "...": "..." },
    "brand_auditor":           { "...": "..." },
    "rewriter":                { "...": "..." },
    "meta_tagger":             { "...": "..." }
  },
  "writer_input_snapshot": {
    "seo_brief_present": true,
    "faq_count": 6,
    "competitor_signals_in_brief": false,
    "keyword_density_plan_present": true,
    "word_count_target": 1100,
    "outline_sections": 9,
    "paa_questions_in_brief": 5
  },
  "article": {
    "word_count": 1087,
    "content_md": "...full article markdown...",
    "brand_tone_score": 82,
    "fact_check_score": 91,
    "readability_score": 78,
    "meta_title": "HSR Layout Bangalore: 2025 Guide — Rent, Buy & Live",
    "meta_description": "...",
    "faq_count": 5
  },
  "judge": {
    "model_used": "claude-haiku-4-5-20251001",
    "tokens_in": 580,
    "tokens_out": 240,
    "cost_usd": 0.0027,
    "article_quality": {
      "h2_structure": 8,
      "keyword_density": 7,
      "data_richness": 9,
      "paa_coverage": 7,
      "tone_compliance": 9,
      "subtotal": 40
    },
    "input_utilisation": {
      "seo_brief_followed": true,
      "competitor_signals_used": false,
      "trend_data_used": true,
      "faq_data_incorporated": true,
      "research_prompt_followed": true,
      "subtotal": 40
    },
    "total_score": 80,
    "verdict": "SEO brief followed closely; keyword density on target. Competitor comparative language absent — consistent with competitor data being zeroed. Trend signals (metro 2026, property rates) present. FAQ section well-formed."
  }
}
```

---

## 9. Export Files

| File | Contents | Primary use |
|---|---|---|
| `results/{config_name}.json` | Full detail for one config (schema above) | Paste individual config into Claude for deep analysis |
| `results/master_export.json` | All 30 configs in one array | Upload to Claude for cross-config analysis |
| `results/metrics_summary.csv` | One row per config: all numeric metrics + scores | Paste into Claude or open in Excel |
| `results/agents_detail.csv` | One row per (config × agent): all agent metrics | Per-agent cost/time breakdown |
| `results/articles/{config}.md` | Full article markdown | Claude can compare prose across configs |
| `sensitivity_report.html` | Visual charts (self-contained, no CDN) | Human-readable overview |

`master_export.json` is assembled by streaming `results/*.json` files at the end — not held in memory during runs.

---

## 10. Visual Report (`sensitivity_report.html`)

Self-contained HTML with embedded Chart.js. No external dependencies. Sections:

1. **Run summary** — timestamp, baseline run_id, configs completed/failed, total cost, total time
2. **Score comparison table** — one row per config, sortable: total_score, article_quality, utilisation_score, cost, time, word_count
3. **Cost bar chart** — total cost per config, stacked by agent
4. **Time bar chart** — total duration per config, stacked by agent
5. **Token breakdown** — tokens_in vs tokens_out per config
6. **Score radar chart** — overlaid per group (model variants / L1 ablations / L3 ablations etc.)
7. **Input utilisation matrix** — heatmap: configs × 5 utilisation flags (green/red)
8. **Article previews** — collapsible, first 600 chars of each article with word count and pipeline scores
9. **Agent cost heatmap** — which agents cost the most in which configs
10. **Raw data links** — links to each `results/{config}.json`

---

## 11. LLM Judge Design

**Model:** `claude-haiku-4-5-20251001`  
**When:** After each config's L3 completes, before the next config starts (non-blocking — judge runs in a thread while next config begins)  
**Cost per call:** ~$0.003  
**Total judge cost for 30 configs:** ~$0.09

**Prompt structure:**
- System: HSR Layout benchmark spec embedded once (H2 requirements, PAA list, keyword targets, tone rules) — `cache_system=True` so it's cached across all 30 calls
- User: writer_input_snapshot JSON + article content_md
- Prefill: `{"article_quality": {` to force JSON output without preamble

**Output schema (strict JSON):**
```json
{
  "article_quality": {
    "h2_structure": 0-10,
    "keyword_density": 0-10,
    "data_richness": 0-10,
    "paa_coverage": 0-10,
    "tone_compliance": 0-10,
    "subtotal": 0-50
  },
  "input_utilisation": {
    "seo_brief_followed": true/false,
    "competitor_signals_used": true/false,
    "trend_data_used": true/false,
    "faq_data_incorporated": true/false,
    "research_prompt_followed": true/false,
    "subtotal": 0-50
  },
  "total_score": 0-100,
  "verdict": "one sentence"
}
```

---

## 12. CLI Interface

```bash
# Run full suite (uses existing baseline if present)
python tests/sensitivity_test.py

# Reset baseline and run everything fresh
python tests/sensitivity_test.py --reset-baseline

# Run specific groups only
python tests/sensitivity_test.py --groups model_variants l3_ablations

# Run specific configs
python tests/sensitivity_test.py --configs baseline all_haiku no_competitor_data

# Set concurrency (default 4)
python tests/sensitivity_test.py --concurrency 2

# Re-run failed configs only
python tests/sensitivity_test.py --failed-only

# Skip judge calls (raw metrics only)
python tests/sensitivity_test.py --no-judge

# Generate report from existing results without re-running
python tests/sensitivity_test.py --report-only
```

---

## 13. What This Does NOT Do

- Does not modify any production pipeline code
- Does not write to the main application database (uses isolated run artifacts)
- Does not run any analysis LLM calls during the test — the judge only scores, never interprets trends across configs
- Does not call SerpAPI more than once per baseline (subsequent runs use frozen SERP data)
- Does not require the FastAPI server to be running (calls orchestrator functions directly)
