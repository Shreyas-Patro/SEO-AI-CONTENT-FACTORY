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
import contextlib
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


import config_loader as _cl


@contextlib.contextmanager
def _force_haiku():
    """
    Temporarily patch config_loader.get_model and llm.get_model so that
    call_llm always uses JUDGE_MODEL (Haiku) regardless of the active
    model override set in config.yaml.
    """
    orig_cl  = _cl.get_model
    import llm as _llm
    orig_llm = _llm.get_model
    _cl.get_model  = lambda role="bulk": JUDGE_MODEL
    _llm.get_model = lambda role="bulk": JUDGE_MODEL
    try:
        yield
    finally:
        _cl.get_model  = orig_cl
        _llm.get_model = orig_llm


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

    with _force_haiku():
        result = call_llm(
            prompt=user_prompt,
            system=_SYSTEM,
            model_role="bulk",        # _force_haiku patches get_model to return JUDGE_MODEL
            max_tokens=512,
            temperature=0.0,
            use_cache=True,
            cache_system=True,
            cache_namespace=f"judge:{config_name}",
            prefill='{"article_quality": {',
        )

    # call_llm returns a dict with "text" key (not "content")
    raw_text = result.get("text", "") or result.get("content", "") or ""
    if not raw_text.startswith("{"):
        raw_text = '{"article_quality": {' + raw_text

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        # Attempt recovery
        import re
        match = re.search(r'\{.*\}', raw_text, re.DOTALL)
        parsed = json.loads(match.group()) if match else {}

    # Compute subtotals defensively (recompute always to guarantee arithmetic)
    aq = parsed.get("article_quality", {})
    iu = parsed.get("input_utilisation", {})
    aq["subtotal"] = sum(
        aq.get(k, 0)
        for k in ("h2_structure", "keyword_density", "data_richness", "paa_coverage", "tone_compliance")
    )
    iu["subtotal"] = sum(
        10
        for k in ("seo_brief_followed", "competitor_signals_used", "trend_data_used",
                  "faq_data_incorporated", "research_prompt_followed")
        if iu.get(k)
    )
    total = aq["subtotal"] + iu["subtotal"]

    return {
        "model_used":          JUDGE_MODEL,
        "tokens_in":           result.get("tokens_in", 0),
        "tokens_out":          result.get("tokens_out", 0),
        "cost_usd":            result.get("cost_usd", 0.0),
        "cached":              result.get("cached", False),
        "article_quality":     aq,
        "input_utilisation":   iu,
        "total_score":         total,
        "verdict":             parsed.get("verdict", ""),
    }
