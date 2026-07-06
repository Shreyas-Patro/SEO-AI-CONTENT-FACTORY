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
