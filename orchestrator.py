"""
Pipeline Orchestrator v7 — LangGraph-backed, with post-L3 hook.

PUBLIC API (unchanged so the dashboard keeps working):
- start_pipeline_run(topic, notes)
- run_layer1(run_id) → executes the layer1 graph
- approve_gate(run_id), reject_gate(run_id)
- run_layer2(run_id), run_layer3(run_id, article_ids=None)
- run_gap_analysis(run_id) → runs ClusterGapAnalysisAgent, sets stage to layer3_ready
- rerun_agent(run_id, agent_name) — single-node rerun
- load_agent_output / load_agent_input / load_agent_metadata / load_agent_console
- edit_agent_output, edit_state_key, get_full_run_state

NEW in v7:
- run_layer3() now triggers _post_layer3_hook() on success, which:
    1. Exports cluster articles to data/published_articles/<cluster_id>/
    2. Runs link_engine.process_directory() in-process to ingest + match + score
    3. Updates the run's current_stage to "interlink_ready"
"""
from pathlib import Path
import time
import traceback

from db.artifacts import (
    init_artifact_tables, create_pipeline_run, update_pipeline_run, get_pipeline_run,
    save_artifact, load_artifact, list_pipeline_runs, increment_run_counters,
)
from db.pipeline_state import PipelineState, StateKeys
from db.sqlite_ops import init_db, get_articles_by_cluster

init_db()
init_artifact_tables()


_RUNS_DIR = Path(__file__).parent / "runs"


def _pause_flag(run_id: str) -> Path:
    return _RUNS_DIR / run_id / ".paused"


def check_pause(run_id: str):
    """Block between nodes while a pause flag file exists. Checks every second."""
    flag = _pause_flag(run_id)
    if flag.exists():
        print(f"[Pipeline {run_id}] ⏸ Paused — waiting for resume...")
        update_pipeline_run(run_id, status="paused")
        while flag.exists():
            time.sleep(1)
        print(f"[Pipeline {run_id}] ▶ Resumed")
        update_pipeline_run(run_id, status="running")


def start_pipeline_run(topic, notes="", submitted_by="", tenant_id="alldoors"):
    try:
        run_id = create_pipeline_run(topic, notes=notes, submitted_by=submitted_by)
    except TypeError:
        run_id = create_pipeline_run(topic, notes=notes)
    save_artifact(run_id, "_pipeline", "input", {
        "topic": topic, "notes": notes, "submitted_by": submitted_by,
        "tenant_id": tenant_id,
    })
    state = PipelineState.load(run_id)
    state.topic = topic
    state.save()
    return run_id


def approve_gate(run_id):
    update_pipeline_run(run_id, gate_status="approved", current_stage="gate_approved")


def reject_gate(run_id):
    update_pipeline_run(run_id, gate_status="rejected", status="cancelled")


def _build_initial_state(run_id):
    run = get_pipeline_run(run_id)
    # Recover tenant_id saved at run-creation time
    try:
        from db.artifacts import load_artifact
        _input = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        _input = {}
    tenant_id = _input.get("tenant_id", "alldoors")
    return {
        "run_id": run_id,
        "topic": run["topic"],
        "cluster_id": run.get("cluster_id"),
        "tenant_id": tenant_id,
        "current_stage": run.get("current_stage", "init"),
        "gate_status": run.get("gate_status", "pending"),
        "layer1_done": False,
        "layer2_done": False,
        "articles_queue": [],
        "current_article_id": None,
        "completed_articles": [],
        "failed_articles": [],
        "article_iteration": {},
        "article_scores": {},
        "last_fact_verifier_output": {},
        "last_brand_auditor_output": {},
        "total_cost_usd": run.get("total_cost_usd", 0) or 0,
        "total_llm_calls": run.get("total_llm_calls", 0) or 0,
        "total_serp_calls": run.get("total_serp_calls", 0) or 0,
        "errors": [],
    }


def run_layer1(run_id):
    from graph.pipeline import build_layer1_graph
    graph = build_layer1_graph()
    init_state = _build_initial_state(run_id)
    config = {"configurable": {"thread_id": f"{run_id}-l1"}}
    print(f"\n{'='*60}\n[Pipeline {run_id}] Layer 1 (LangGraph)\n{'='*60}")

    final_state = None
    for event in graph.stream(init_state, config=config):
        for node_name, node_output in event.items():
            print(f"  [ok] {node_name}")
            final_state = node_output
            check_pause(run_id)

    update_pipeline_run(run_id, current_stage="gate_pending", gate_status="pending")
    return final_state


def run_layer2(run_id):
    from graph.pipeline import build_layer2_graph
    run = get_pipeline_run(run_id)
    if run.get("gate_status") != "approved":
        raise RuntimeError(f"Gate not approved. Status: {run.get('gate_status')}")

    graph = build_layer2_graph()
    init_state = _build_initial_state(run_id)
    config = {"configurable": {"thread_id": f"{run_id}-l2"}}
    print(f"\n{'='*60}\n[Pipeline {run_id}] Layer 2 (LangGraph)\n{'='*60}")

    final_state = None
    for event in graph.stream(init_state, config=config):
        for node_name, node_output in event.items():
            print(f"  [ok] {node_name}")
            final_state = node_output
            check_pause(run_id)
    # Pause for research doc ingestion before Layer 3 begins
    update_pipeline_run(run_id, current_stage="awaiting_research_doc")
    return final_state


def run_layer3(run_id, article_ids=None):
    from graph.pipeline import build_layer3_graph
    run = get_pipeline_run(run_id)
    if not run.get("cluster_id"):
        raise RuntimeError("No cluster_id — run Layer 2 first")

    graph = build_layer3_graph()
    init_state = _build_initial_state(run_id)
    if article_ids:
        init_state["articles_queue"] = article_ids
        init_state["current_article_id"] = article_ids[0]
    config = {
        "configurable": {"thread_id": f"{run_id}-l3"},
        "recursion_limit": 200,
    }

    print(f"\n{'='*60}\n[Pipeline {run_id}] Layer 3 (LangGraph + quality loop)\n{'='*60}")
    final_state = None
    for event in graph.stream(init_state, config=config):
        for node_name, node_output in event.items():
            print(f"  [ok] {node_name}")
            final_state = node_output
            check_pause(run_id)

    update_pipeline_run(run_id, status="completed", current_stage="done")

    # -- NEW: auto-trigger interlinking ingestion ------------------------
    try:
        _post_layer3_hook(run_id)
    except Exception as e:
        print(f"[post-L3 hook] FAILED but Layer 3 already completed: {e}")
        print(traceback.format_exc())
        # Don't re-raise — L3 success is what matters; interlinking can be retried manually.

    return final_state


def run_gap_analysis(run_id):
    """
    Triggered by POST /runs/{run_id}/analyze-gaps after a research doc is ingested.
    Runs ClusterGapAnalysisAgent (one Claude call for the whole cluster),
    then sets run stage to 'layer3_ready'.
    """
    from agents.cluster_gap_analysis import ClusterGapAnalysisAgent

    run = get_pipeline_run(run_id)
    if not run:
        raise ValueError(f"Run {run_id} not found")

    try:
        _input = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        _input = {}
    tenant_id = _input.get("tenant_id", "alldoors")

    update_pipeline_run(run_id, current_stage="gap_analysis_running")

    agent = ClusterGapAnalysisAgent(
        run_id,
        cluster_id=run.get("cluster_id"),
        tenant_id=tenant_id,
    )
    result = agent.run({"topic": run["topic"]})

    update_pipeline_run(run_id, current_stage="layer3_ready")
    print(f"[gap_analysis] Run {run_id} -> layer3_ready")
    return result


def _post_layer3_hook(run_id):
    """
    Runs immediately after Layer 3 completes successfully.

    Steps:
      1. Export cluster articles to data/published_articles/<cluster_id>/
      2. Run link_engine.process_directory() to ingest + match + score
      3. Update run's current_stage to 'interlink_ready'

    All exceptions are caught and logged; a hook failure must NOT roll back L3.
    """
    print(f"\n{'='*60}\n[Pipeline {run_id}] Post-L3: auto-interlink\n{'='*60}")

    run = get_pipeline_run(run_id)
    cluster_id = run.get("cluster_id")
    if not cluster_id:
        print("[post-L3] No cluster_id, skipping")
        return

    # 1. Export articles to the link engine's corpus dir
    try:
        from export_for_link_engine import export_cluster_to_dir
        export_root = Path("data/published_articles") / cluster_id
        if export_root.exists():
            # Clear stale files from a previous L3 run on the same cluster
            import shutil
            shutil.rmtree(export_root)
        paths = export_cluster_to_dir(cluster_id, export_root)
        print(f"[post-L3] Exported {len(paths)} articles to {export_root}")
    except Exception as e:
        print(f"[post-L3] Export failed: {e}")
        update_pipeline_run(run_id, current_stage="interlink_export_failed")
        raise

    # 2. Ingest into the link engine
    try:
        from link_engine.db.session import get_session_factory
        from link_engine.stages.article_ops import process_directory

        session = get_session_factory()()
        try:
            def _progress(msg, frac):
                print(f"[post-L3 ingest] {int(frac*100):3d}% — {msg}")

            summary = process_directory(
                export_root,
                session,
                progress_callback=_progress,
            )
            print(f"[post-L3] Ingest complete: "
                  f"new={summary.get('new', 0)} "
                  f"changed={summary.get('changed', 0)} "
                  f"unchanged={summary.get('unchanged', 0)} "
                  f"matches={summary.get('matches_found', 0)} "
                  f"anchors_passed={summary.get('anchors_passed', 0)}")
        finally:
            session.close()
    except Exception as e:
        print(f"[post-L3] Link-engine ingest failed: {e}")
        print(traceback.format_exc())
        update_pipeline_run(run_id, current_stage="interlink_ingest_failed")
        raise

    # 3. Mark the run as ready for human interlink review
    update_pipeline_run(run_id, current_stage="interlink_ready")
    print(f"[post-L3] Cluster {cluster_id} ready for interlink review.")


# -- Focused single-article mode -----------------------------------------
def start_focused_article_run(title, brief="", submitted_by="", tenant_id="alldoors"):
    """
    Start a focused single-article run. Uses the full article title as the topic
    so L1 SERP calls are focused on the specific keyword.
    """
    run_id = create_pipeline_run(title, notes=brief, submitted_by=submitted_by)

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
    Runs FocusedIntelPlanner first to extract core_topic + curated queries
    from the editorial title + brief, then injects them into initial state
    so trend_scout and competitor_spy skip template query generation.
    """
    try:
        from graph.pipeline import build_layer1_graph
        from agents.focused_intel_planner import plan_focused_intel
        from db.artifacts import save_artifact as _save_artifact

        try:
            _input = load_artifact(run_id, "_pipeline", "input") or {}
        except Exception:
            _input = {}

        title = _input.get("title", "") or _input.get("topic", "")
        brief = _input.get("brief", "")

        # Run the intel planner before the graph — one LLM call that extracts
        # the real search topic and a curated SERP query portfolio from the brief.
        intel_plan = plan_focused_intel(title, brief)
        _save_artifact(run_id, "focused_intel_plan", "output", intel_plan)

        graph = build_layer1_graph()
        init_state = _build_initial_state(run_id)
        # Use the real searchable topic, not the editorial title
        init_state["topic"] = intel_plan.get("core_topic") or title
        init_state["focused_title"] = title
        init_state["focused_brief"] = brief
        # Pre-planned queries — trend_scout + competitor_spy use these instead of templates
        init_state["override_queries"] = intel_plan.get("curated_queries") or []
        # Topic-appropriate competitors — competitor_spy uses these instead of hardcoded portal list
        override_competitors = intel_plan.get("competitor_domains") or []
        if override_competitors:
            init_state["override_competitors"] = override_competitors

        config = {"configurable": {"thread_id": f"{run_id}-fl1"}}
        print(f"\n{'='*60}\n[Pipeline {run_id}] Focused L1 (LangGraph)\n{'='*60}")

        final_state = None
        try:
            for event in graph.stream(init_state, config=config):
                for node_name, node_output in event.items():
                    print(f"  [ok] {node_name}")
                    final_state = node_output
                    check_pause(run_id)
        except Exception as e:
            print(f"[focused_l1] Graph stream failed: {e}")
            traceback.print_exc()
            update_pipeline_run(run_id, status="failed", current_stage="focused_l1_failed")
            raise

        update_pipeline_run(run_id, current_stage="gate_pending", gate_status="pending")
        return final_state
    except Exception as e:
        traceback.print_exc()
        update_pipeline_run(run_id, status="failed", current_stage="focused_l1_failed")
        raise


def run_focused_l2(run_id):
    """
    Focused L2: runs outline_generator → faq_architect → research_prompt.
    Gate must be approved before calling this.
    """
    try:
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
        init_state["focused_title"] = _input.get("title", run.get("topic", ""))
        init_state["focused_brief"] = _input.get("brief", "")

        config = {"configurable": {"thread_id": f"{run_id}-fl2"}}
        print(f"\n{'='*60}\n[Pipeline {run_id}] Focused L2 (LangGraph)\n{'='*60}")

        final_state = None
        try:
            for event in graph.stream(init_state, config=config):
                for node_name, node_output in event.items():
                    print(f"  [ok] {node_name}")
                    final_state = node_output
                    check_pause(run_id)
        except Exception as e:
            print(f"[focused_l2] Graph stream failed: {e}")
            traceback.print_exc()
            update_pipeline_run(run_id, status="failed", current_stage="focused_l2_failed")
            raise

        update_pipeline_run(run_id, current_stage="awaiting_research_doc")
        return final_state
    except Exception as e:
        traceback.print_exc()
        update_pipeline_run(run_id, status="failed", current_stage="focused_l2_failed")
        raise


# -- Single-agent reruns (kept for dashboard) ----------------------------
def rerun_agent(run_id, agent_name, extra_input=None):
    AGENT_MAP = {
        "competitor_spy": "agents.competitor_spy:CompetitorSpyAgent",
        "keyword_mapper": "agents.keyword_mapper:KeywordMapperAgent",
        "seo_intelligence_engine": "agents.seo_intelligence_engine:SeoIntelligenceEngine",
        "content_architect": "agents.content_architect:ContentArchitectAgent",
        "faq_architect": "agents.faq_architect:FAQArchitectAgent",
        "research_prompt_generator": "agents.research_prompt_generator:ResearchPromptGeneratorAgent",
        "lead_writer": "agents.lead_writer:LeadWriterAgent",
        "fact_verifier": "agents.fact_verifier:FactVerifierAgent",
        "brand_auditor": "agents.brand_auditor:BrandAuditorAgent",
        "rewriter": "agents.rewriter:RewriterAgent",
        "meta_tagger": "agents.meta_tagger:MetaTaggerAgent",
    }
    run = get_pipeline_run(run_id)
    if not run:
        raise ValueError(f"Run {run_id} not found")

    if agent_name == "trend_scout":
        from agents.trend_scout import run_trend_scout
        state = PipelineState.load(run_id)
        _input_artifact_ts = {}
        try:
            from db.artifacts import load_artifact as _la
            _input_artifact_ts = _la(run_id, "_pipeline", "input") or {}
        except Exception:
            pass
        _tid = _input_artifact_ts.get("tenant_id", "alldoors")
        result = run_trend_scout(run["topic"], cluster_id=run.get("cluster_id"), tenant_id=_tid)
        save_artifact(run_id, "trend_scout", "output", result)
        state.set(StateKeys.TREND_DATA, result)
        return result

    if agent_name not in AGENT_MAP:
        raise ValueError(f"Unknown agent: {agent_name}")

    module_path, class_name = AGENT_MAP[agent_name].split(":")
    import importlib
    mod = importlib.import_module(module_path)
    AgentClass = getattr(mod, class_name)

    _input_artifact = {}
    try:
        from db.artifacts import load_artifact
        _input_artifact = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        pass
    _tenant_id = _input_artifact.get("tenant_id", "alldoors")

    agent = AgentClass(run_id, cluster_id=run.get("cluster_id"),
                       article_id=(extra_input or {}).get("article_id"),
                       tenant_id=_tenant_id)
    inp = {"topic": run["topic"]}
    if agent_name == "faq_architect":
        inp["cluster_id"] = run.get("cluster_id")
    if extra_input:
        inp.update(extra_input)
    return agent.run(inp)


# -- Accessors used by dashboard -----------------------------------------
def load_agent_output(run_id, agent_name): return load_artifact(run_id, agent_name, "output")
def load_agent_input(run_id, agent_name):  return load_artifact(run_id, agent_name, "input")
def load_agent_metadata(run_id, agent_name): return load_artifact(run_id, agent_name, "metadata")
def load_agent_console(run_id, agent_name):
    r = load_artifact(run_id, agent_name, "console")
    return r if r is not None else ""

def edit_agent_output(run_id, agent_name, new_output):
    save_artifact(run_id, agent_name, "output", new_output)

def edit_state_key(run_id, key, new_value):
    state = PipelineState.load(run_id)
    state.set(key, new_value)

def get_full_run_state(run_id):
    run = get_pipeline_run(run_id)
    if not run: return None
    state = PipelineState.load(run_id)
    snap = {
        "run": run,
        "state": {"topic": state.topic, "stage": state.stage,
                  "agents_completed": state.agents_completed,
                  "shared_keys": list(state.shared.keys())},
        "outputs": {}, "metadata": {}, "consoles": {},
    }
    for agent in [
        "trend_scout","competitor_spy","keyword_mapper","seo_intelligence_engine",
        "content_architect","faq_architect","research_prompt_generator",
        "lead_writer","fact_verifier","brand_auditor","rewriter","meta_tagger",
    ]:
        snap["outputs"][agent] = load_artifact(run_id, agent, "output")
        snap["metadata"][agent] = load_artifact(run_id, agent, "metadata") or {}
        snap["consoles"][agent] = load_artifact(run_id, agent, "console") or ""
    return snap