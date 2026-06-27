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
    "keyword_mapper":    ["trend_scout", "competitor_spy"],
    "content_architect": ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine"],
    "l2_and_l3":         ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine"],
    "l3_only":           ["trend_scout", "competitor_spy", "keyword_mapper", "seo_intelligence_engine",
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
    from orchestrator import start_pipeline_run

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
        # Approve gate directly so run_layer2 proceeds without calling orchestrator.approve_gate
        update_pipeline_run(run_id, gate_status="approved", current_stage="gate_approved",
                            status="running")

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

        if not cluster_row:
            raise RuntimeError(f"Cluster {baseline_cluster_id} not found in DB")

        cluster = dict(zip(cluster_cols, cluster_row))
        old_hub_ids   = json.loads(cluster.get("hub_article_ids",   "[]") or "[]")
        old_spoke_ids = json.loads(cluster.get("spoke_article_ids", "[]") or "[]")
        new_hub_ids   = [id_map.get(i, i) for i in old_hub_ids]
        new_spoke_ids = [id_map.get(i, i) for i in old_spoke_ids]
        cluster["id"]                = new_cluster_id
        cluster["hub_article_ids"]   = json.dumps(new_hub_ids)
        cluster["spoke_article_ids"] = json.dumps(new_spoke_ids)
        conn.execute(
            f"INSERT INTO clusters ({', '.join(cluster_cols)}) VALUES ({', '.join('?' * len(cluster_cols))})",
            [cluster.get(c) for c in cluster_cols],
        )
        if not new_hub_ids:
            raise RuntimeError(
                f"Baseline cluster {baseline_cluster_id} has empty hub_article_ids — "
                "re-run baseline with --reset-baseline"
            )
        hub_article_id = new_hub_ids[0]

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
