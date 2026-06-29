"""
sensitivity_config.py — All 30 test configurations.
"""

SONNET = "claude-sonnet-4-6"
HAIKU  = "claude-haiku-4-5-20251001"

DEFAULT_MODELS = {"writer": SONNET, "architect": SONNET, "bulk": HAIKU}
ALL_HAIKU      = {"writer": HAIKU,  "architect": HAIKU,  "bulk": HAIKU}
ALL_SONNET     = {"writer": SONNET, "architect": SONNET, "bulk": SONNET}

# Used by all groups that are NOT testing model quality (ablations, word count).
# Haiku is ~15x cheaper per output token — agent-effect questions are
# model-agnostic so we don't need Sonnet to answer them.
CHEAP_MODELS = ALL_HAIKU

# rerun_from constants
RERUN_KW_MAPPER       = "keyword_mapper"    # copy trend+competitor; re-run kw_mapper→seo_intel→L2→L3
RERUN_CONTENT_ARCH    = "content_architect" # copy L1 fully; re-run L2→L3
RERUN_L2_AND_L3       = "l2_and_l3"        # copy L1 fully; re-run L2 (with skips)→L3
RERUN_L3_ONLY         = "l3_only"           # copy L1+L2; clone cluster; run L3 only

DEFAULT_WC = 1100

TEST_CONFIGS = [
    # ── Group 1: Model Variants ────────────────────────────────────────────
    # All use l3_only — the experiment is "how does the L3 model affect
    # writing quality?" Cluster design is held constant (baseline).
    # Only "writer" and "bulk" roles matter here; "architect" is ignored.
    {
        "name": "baseline",
        "group": "model_variants",
        "model_map": DEFAULT_MODELS,                        # writer=SONNET, bulk=HAIKU
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "all_haiku",
        "group": "model_variants",
        "model_map": ALL_HAIKU,                             # writer=HAIKU, bulk=HAIKU
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "all_sonnet",
        "group": "model_variants",
        "model_map": ALL_SONNET,                            # writer=SONNET, bulk=SONNET
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "haiku_writer",
        "group": "model_variants",
        "model_map": {"writer": HAIKU, "architect": SONNET, "bulk": SONNET},  # cheap writer, Sonnet QA
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "haiku_qa",
        "group": "model_variants",
        "model_map": {"writer": SONNET, "architect": SONNET, "bulk": HAIKU},  # Sonnet writer, Haiku QA
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "sonnet_bulk",
        "group": "model_variants",
        "model_map": {"writer": SONNET, "architect": SONNET, "bulk": SONNET},  # Sonnet for all L3
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },

    # ── Group 3: L2 Agent Ablations ────────────────────────────────────────
    # Question: does each L2 agent add value to writing quality?
    # Model-agnostic question → use CHEAP_MODELS (Haiku) to keep cost low.
    {
        "name": "no_faq_architect",
        "group": "l2_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "zero_out_state_keys": ["faq_plan"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_research_prompt",
        "group": "l2_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "zero_out_state_keys": ["research_prompt"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_faq_no_rpg",
        "group": "l2_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "zero_out_state_keys": ["faq_plan", "research_prompt"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        # bare_l2 = no faq + no RPG + no QA loop — minimal pipeline end-to-end
        "name": "bare_l2",
        "group": "l2_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "zero_out_state_keys": ["faq_plan", "research_prompt"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },

    # ── Group 4: L3 Agent Ablations ────────────────────────────────────────
    # Question: does each L3 QA agent improve the final article?
    # Model-agnostic question → use CHEAP_MODELS (Haiku).
    {
        "name": "no_fact_verifier",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_brand_auditor",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["brand_auditor"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_rewriter",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_meta_tagger",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["meta_tagger"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_qa_layer",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "writer_plus_meta_only",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "no_rewrite_only",
        "group": "l3_ablations",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["rewriter"],
        "word_count_target": DEFAULT_WC,
        "rerun_from": RERUN_L3_ONLY,
    },

    # ── Group 5: Word Count Variants ───────────────────────────────────────
    # Question: does target word count affect quality? Model-agnostic → Haiku.
    {
        "name": "short_form",
        "group": "word_count_variants",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 800,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "medium_form",
        "group": "word_count_variants",
        "model_map": CHEAP_MODELS,
        "zero_out_agents": [], "skip_l2_agents": [], "skip_l3_agents": [],
        "word_count_target": 1100,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "long_form",
        "group": "word_count_variants",
        "model_map": CHEAP_MODELS,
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
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "min_cost",
        "group": "combined_extremes",
        "model_map": ALL_HAIKU,
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "zero_out_state_keys": ["faq_plan", "research_prompt"],
        "word_count_target": 800,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        "name": "speed_optimized",
        "group": "combined_extremes",
        "model_map": {"writer": HAIKU, "architect": SONNET, "bulk": HAIKU},
        "zero_out_agents": [], "skip_l2_agents": [],
        "skip_l3_agents": ["fact_verifier", "brand_auditor", "rewriter"],
        "word_count_target": 1100,
        "rerun_from": RERUN_L3_ONLY,
    },
    {
        # Production candidate: Sonnet writer (quality matters here) + skip brand_auditor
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
    "model_variants", "l2_ablations",
    "l3_ablations", "word_count_variants", "combined_extremes",
]
