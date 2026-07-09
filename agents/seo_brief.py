"""
agents/seo_brief.py — shared accessor for the per-article SEO brief.

research_prompt_generator writes one SEO brief per article (recommended
schema, snippet format, PAA questions, keyword density plan, ...) into
StateKeys.RESEARCH_PROMPT.article_seo_briefs. Any downstream agent that
needs to act on that brief (lead_writer for article body, meta_tagger for
schema markup) should pull it through here instead of re-deriving its own
copy — a single source of truth for the article_id-keyed lookup.
"""
from db.pipeline_state import StateKeys, PipelineState


def pull_seo_brief(state: PipelineState, article_id: str) -> dict:
    """
    Retrieve the per-article SEO brief written by research_prompt_generator v7.
    Returns {} if not available (graceful fallback for older runs, or runs
    where no signal matched this article).
    """
    research_data = state.get(StateKeys.RESEARCH_PROMPT, {}) or {}
    briefs = research_data.get("article_seo_briefs") or []
    for brief in briefs:
        if isinstance(brief, dict) and brief.get("article_id") == article_id:
            return brief
    return {}


def check_semantic_coverage(text: str, keywords: dict) -> dict:
    """
    What fraction of the article's target LSI/secondary keywords actually
    appear in the final text. Shared by lead_writer (informational logging)
    and brand_auditor (real seo_score gating) so there's one implementation.
    """
    text_lower = text.lower()
    lsi_terms = keywords.get("lsi", keywords.get("supporting", [])) or []
    secondary = keywords.get("secondary", []) or []
    all_terms = list(dict.fromkeys(lsi_terms + secondary))
    if not all_terms:
        return {"coverage_pct": 100, "missing_terms": [], "present_terms": [], "total_expected": 0}
    missing = [t for t in all_terms if t.lower() not in text_lower]
    present = [t for t in all_terms if t.lower() in text_lower]
    coverage_pct = round(len(present) / len(all_terms) * 100)
    return {
        "coverage_pct": coverage_pct,
        "missing_terms": missing,
        "present_terms": present,
        "total_expected": len(all_terms),
    }
