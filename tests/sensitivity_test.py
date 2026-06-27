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
            # Also verify cluster_id exists in DB (needed for l3_only configs)
            try:
                import sys as _sys
                _sys.path.insert(0, str(Path(__file__).parent.parent))
                from db.artifacts import get_pipeline_run
                from db.sqlite_ops import get_cluster
                run_rec = get_pipeline_run(run_id)
                cluster_id = (run_rec or {}).get("cluster_id")
                if cluster_id and get_cluster(cluster_id):
                    print(f"[baseline] Reusing existing baseline: {run_id}")
                    return run_id
                print("[baseline] Baseline cluster not found in DB — regenerating...")
            except Exception as e:
                print(f"[baseline] DB check failed ({e}) — regenerating baseline...")
        else:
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
    parser.add_argument("--concurrency",     type=int, default=1)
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
    if args.concurrency > 1:
        print(f"  [WARNING] --concurrency > 1 with model_variants/l1_data_ablations configs")
        print(f"            produces invalid results (monkeypatching is not thread-safe).")
        print(f"            Use --concurrency 1 for configs that use model overrides.")
        print(f"            --concurrency > 1 is safe only for l3_only configs (no model patches).")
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
