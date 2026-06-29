"""
pipeline_runner.py — executes one sensitivity test configuration.

No production files are modified. All overrides are applied via monkeypatching
within a try/finally block to guarantee cleanup even on failure.
"""
import contextlib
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
    "faq_architect":             ("agents.faq_architect",             "FAQArchitectAgent"),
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
        cost_usd   = 0.0
        serp_calls = 0
        llm_calls  = 0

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


@contextmanager
def _hub_only_faq_patch():
    """
    Limit faq_architect to the hub article only.

    In test configs only the hub article is written in L3, so generating FAQs
    for all 15 cluster articles wastes ~$0.19 per applicable config.
    Savings across ~16 configs: ~$3.

    Works by temporarily replacing get_articles_by_cluster with a version that
    filters to hub_article_ids from the cluster plan in PipelineState.
    """
    import agents.faq_architect as _fa
    from db.pipeline_state import StateKeys as _SK

    OrigClass = _fa.FAQArchitectAgent

    class _HubOnlyFAQ(OrigClass):
        def _validate_output(self, output):
            # Skip the ≥3-article count check — hub-only intentionally returns 1
            if not isinstance(output, dict):
                return ["output is not a dict"]
            problems = []
            for key in ("faqs_by_article", "total_faqs"):
                if key not in output:
                    problems.append(f"Missing required key: {key}")
            if not output.get("faqs_by_article"):
                problems.append("faqs_by_article is empty")
            return problems

        def _execute(self, state, agent_input):
            cluster_plan = state.get(_SK.CLUSTER_PLAN, {}) or {}
            hub_ids = set(cluster_plan.get("hub_article_ids") or [])

            if not hub_ids:
                print("  [hub_only_faq] hub_article_ids absent — running full faq_architect")
                return super()._execute(state, agent_input)

            import db.sqlite_ops as _db
            _orig_get = _db.get_articles_by_cluster

            def _hub_only_get(cluster_id):
                all_arts = _orig_get(cluster_id)
                hub_arts = [a for a in all_arts if a["id"] in hub_ids]
                print(f"  [hub_only_faq] {len(all_arts)} articles → {len(hub_arts)} hub only")
                return hub_arts if hub_arts else all_arts[:1]

            _db.get_articles_by_cluster = _hub_only_get
            try:
                return super()._execute(state, agent_input)
            finally:
                _db.get_articles_by_cluster = _orig_get

    _fa.FAQArchitectAgent = _HubOnlyFAQ
    try:
        yield
    finally:
        _fa.FAQArchitectAgent = OrigClass


@contextmanager
def _frozen_kb_patch(facts: list):
    """
    Patch LeadWriterAgent._pull_kb_facts to return the same frozen fact list
    for every article. Ensures all 30 configs see identical KB input so that
    only the config variables — not KB data — differ between runs.
    """
    import agents.lead_writer as _lw
    orig = _lw.LeadWriterAgent._pull_kb_facts
    _lw.LeadWriterAgent._pull_kb_facts = lambda self, *args, **kwargs: facts[:20]
    try:
        yield
    finally:
        _lw.LeadWriterAgent._pull_kb_facts = orig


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


def _error_result(name: str, group: str, baseline_run_id: str,
                  started_at: str, t0: float, error: str,
                  run_id: str = None, config: dict = None) -> dict:
    return {
        "config_name":            name,
        "group":                  group,
        "status":                 "failed",
        "error":                  error,
        "run_id":                 run_id,
        "baseline_run_id":        baseline_run_id,
        "started_at":             started_at,
        "completed_at":           datetime.now().isoformat(),
        "total_duration_seconds": round(time.time() - t0, 1),
        "config_definition":      config or {},
    }


def run_config(baseline_run_id: str, config: dict, frozen_kb_facts: list = None,
               max_attempts: int = 3) -> dict:
    """
    Execute one test configuration. Returns the raw result dict
    (without judge scores — those are added in sensitivity_test.py).

    Retries up to max_attempts times on transient failures (API errors,
    network drops). Each retry creates a fresh test run so there is no
    risk of reusing a partially-written run.

    frozen_kb_facts: if provided, LeadWriterAgent._pull_kb_facts is patched to
    return this list for all articles, guaranteeing identical KB input across
    every config so that only the config variables differ.
    """
    name      = config["name"]
    model_map = config["model_map"]
    skip_l2   = config.get("skip_l2_agents", [])
    skip_l3   = config.get("skip_l3_agents", [])

    started_at = datetime.now().isoformat()
    t0 = time.time()

    # ── Retry loop — each attempt creates a fresh run_id ─────────────────
    run_id   = None
    last_exc = None

    for attempt in range(1, max_attempts + 1):
        try:
            attempt_run_id = setup_test_run(baseline_run_id, config)
            print(f"\n[{name}] Attempt {attempt}/{max_attempts} | run_id={attempt_run_id}")

            with contextlib.ExitStack() as stack:
                stack.enter_context(_model_override(model_map))
                stack.enter_context(_agent_skips(skip_l2, skip_l3, attempt_run_id))
                stack.enter_context(_suppress_post_l3_hook())
                if frozen_kb_facts is not None:
                    stack.enter_context(_frozen_kb_patch(frozen_kb_facts))
                # Hub-only FAQ: only when faq_architect isn't already being skipped.
                # Saves ~$0.19/config by not generating FAQs for 14 articles never written.
                if "faq_architect" not in skip_l2:
                    stack.enter_context(_hub_only_faq_patch())
                _execute_layers(attempt_run_id, config, baseline_run_id)

            run_id = attempt_run_id  # mark success
            break

        except KeyboardInterrupt:
            raise  # propagate immediately — don't retry on manual abort

        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                wait = 30 * (2 ** (attempt - 1))  # 30s, 60s, 120s
                print(f"[{name}] Attempt {attempt} failed ({type(exc).__name__}: {exc}). "
                      f"Retrying in {wait}s...")
                time.sleep(wait)
            else:
                print(f"[{name}] All {max_attempts} attempts failed. Last error: {exc}")

    if run_id is None:
        return _error_result(
            name, config["group"], baseline_run_id, started_at, t0,
            error=f"All {max_attempts} attempts failed. Last: {last_exc}",
            config=config,
        )

    # ── Collect results (DB reads — no retry needed) ──────────────────────
    try:
        article_id = get_hub_article_id(run_id)
        print(f"[{name}] hub article_id={article_id}")

        agent_metrics   = collect_agent_metrics(run_id)
        writer_snapshot = build_writer_input_snapshot(run_id, article_id)
        article         = collect_article(run_id, article_id)

    except Exception as exc:
        return _error_result(
            name, config["group"], baseline_run_id, started_at, t0,
            error=f"Failed collecting results after successful run: {exc}",
            run_id=run_id, config=config,
        )

    elapsed = round(time.time() - t0, 1)

    # Aggregate totals
    totals = {
        "total_cost_usd":         sum(m["cost_usd"]      for m in agent_metrics.values()),
        "total_duration_seconds": elapsed,
        "total_llm_calls":        sum(m["llm_calls"]     for m in agent_metrics.values()),
        "total_tokens_in":        sum(m["tokens_in"]     for m in agent_metrics.values()),
        "total_tokens_out":       sum(m["tokens_out"]    for m in agent_metrics.values()),
        "total_serp_calls":       sum(m["serp_calls"]    for m in agent_metrics.values()),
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
        # Re-run: keyword_mapper -> seo_intel -> L2 -> L3
        _orch.rerun_agent(run_id, "keyword_mapper")
        _orch.rerun_agent(run_id, "seo_intelligence_engine")
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_CONTENT_ARCH:
        # Re-run: L2 (from content_architect) -> L3
        # zero_out_agents already applied to seo_intel or keyword_mapper artifacts
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_L2_AND_L3:
        # Re-run: full L2 with skipped agents -> L3
        _orch.run_layer2(run_id)
        _finish_l3(run_id, wc_target, baseline_run_id=None)

    elif rerun_from == RERUN_L3_ONLY:
        # Clone baseline cluster -> patch WC -> run L3 on hub article only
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
