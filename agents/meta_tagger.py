"""
agents/meta_tagger.py — v6 
"""

import json
from agents.base import AgentBase
from agents.seo_brief import pull_seo_brief
from db.pipeline_state import PipelineState
from db.sqlite_ops import get_article, update_article, add_article_history
from llm import call_llm_json


def _truncate_at_word_boundary(text: str, max_len: int) -> str:
    """Truncate text to max_len characters without cutting a word in half."""
    if len(text) <= max_len:
        return text
    truncated = text[:max_len]
    last_space = truncated.rfind(" ")
    if last_space > 0:
        return truncated[:last_space]
    return truncated


def _needs_correction(meta: dict, primary_kw: str) -> dict:
    title = meta.get("meta_title", "") or ""
    desc = meta.get("meta_description", "") or ""
    return {
        "title_too_long": len(title) > 65,
        "title_too_short": len(title) < 55 and len(title) > 0,
        "desc_too_long": len(desc) > 160,
        "desc_too_short": len(desc) < 155 and len(desc) > 0,
        "keyword_missing_from_title": bool(primary_kw) and primary_kw.lower() not in title.lower(),
    }


class MetaTaggerAgent(AgentBase):
    NAME = "meta_tagger"
    OUTPUT_REQUIRED = ["article_id", "meta"]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        article_id = agent_input.get("article_id")
        article = get_article(article_id)
        if not article:
            raise ValueError(f"Article {article_id} not found")

        print(f"[meta_tagger] Tagging: {article['title']}")
        content = article.get("content_md", "")
        faqs = json.loads(article.get("faq_json", "[]") or "[]")

        # SEO Intelligence Engine already picked the best schema.org type for
        # this query (HowTo for step guides, ItemList for "best of" listicles,
        # FAQPage for question-heavy queries, Article otherwise) — use it
        # instead of letting the LLM default to a generic Article every time.
        seo_brief = pull_seo_brief(state, article_id)
        recommended_schema = seo_brief.get("recommended_schema") or "Article"
        has_schema_vacuum = seo_brief.get("has_schema_vacuum", False)

        try:
            system = open("prompts/meta_tagger.md", encoding="utf-8").read()
        except FileNotFoundError:
            system = "Generate SEO meta tags and schema markup. Return JSON."

        schema_note = f"\nRECOMMENDED SCHEMA TYPE: {recommended_schema}"
        if has_schema_vacuum:
            schema_note += (
                " — SCHEMA VACUUM: no competitor uses this structured data for this "
                "query, correct markup here is a zero-competition rich-result win."
            )

        prompt = f"""Generate complete SEO + AEO meta package for this article.

TITLE: {article['title']}
SLUG: {article['slug']}
TYPE: {article['article_type']}
KEYWORDS: {article.get('target_keywords', '{}')}
WORD COUNT: {article.get('word_count', 0)}
{schema_note}

CONTENT (first 600 words):
{content[:2400]}

FAQS ({len(faqs)}):
{json.dumps(faqs[:8], indent=2)[:2500]}

Generate ALL of:
1. meta_title (55-65 chars, includes primary keyword + relavant keywords)
2. meta_description (155-160 chars, includes keyword + CTA)
3. og_title, og_description (slightly more shareable phrasing)
4. focus_keyword
5. keywords (10-12)
6. semantic_keywords (5-8 LSI phrases)
7. tags (8-10)
8. category if applicable (one of: Locality Guide, Property Type, Legal, Finance, Lifestyle, Infrastructure, Market Analysis)
9. target_audience
10. content_intent (informational|transactional|navigational|comparison)
11. schema_article (JSON-LD, @type = {recommended_schema} — see SCHEMA TYPE GUIDE for the required shape per type)
12. schema_faq (JSON-LD FAQPage from the article's FAQs)
13. schema_breadcrumb (Home > Bangalore > <article title>)
14. image_alt_suggestions (hero + 1 per main section)
15. key_takeaways (3-5 bullets summarizing the article's main insights for AI overview targeting)
16. seo_excerpt (under 300 chars — one punchy, factual sentence a CMS can use as the article teaser; no fluff, no "discover", lead with the strongest insight)

Return STRICT JSON. No markdown fences."""
        result = call_llm_json(prompt, system=system, model_role="bulk", max_tokens=4096,
                               cache_namespace=f"{article_id}:meta_tagger{self._retry_suffix()}")
        self._track_llm(result)

        meta = result.get("parsed", {})

        primary_kw = article.get("target_keywords", "{}")
        try:
            primary_kw = (json.loads(primary_kw or "{}") or {}).get("primary", "")
        except Exception:
            primary_kw = ""

        checks = _needs_correction(meta, primary_kw)
        if checks["title_too_long"]:
            meta["meta_title"] = _truncate_at_word_boundary(meta.get("meta_title", ""), 65)
        if checks["desc_too_long"]:
            meta["meta_description"] = _truncate_at_word_boundary(meta.get("meta_description", ""), 160)

        needs_reprompt = checks["title_too_short"] or checks["desc_too_short"] or checks["keyword_missing_from_title"]
        if needs_reprompt:
            print(f"  [meta_tagger] title/description need correction: {checks}")
            correction_prompt = f"""The meta title and/or description below don't meet requirements. Fix ONLY these two fields.

CURRENT meta_title: {meta.get('meta_title', '')}
CURRENT meta_description: {meta.get('meta_description', '')}
PRIMARY KEYWORD (must appear in title): {primary_kw}

Requirements: meta_title 55-65 characters including the primary keyword. meta_description 155-160 characters.

Return STRICT JSON: {{"meta_title": "...", "meta_description": "..."}}"""
            correction_result = call_llm_json(
                correction_prompt, system="You are an SEO meta tag editor. Fix only what's asked.",
                model_role="bulk", max_tokens=300,
                cache_namespace=f"{article_id}:meta_tagger_correction{self._retry_suffix()}",
            )
            self._track_llm(correction_result)
            corrected = correction_result.get("parsed", {}) or {}
            if corrected.get("meta_title"):
                meta["meta_title"] = corrected["meta_title"]
            if corrected.get("meta_description"):
                meta["meta_description"] = corrected["meta_description"]

        update_article(article_id,
                       meta_title=meta.get("meta_title", ""),
                       meta_description=meta.get("meta_description", ""),
                       schema_json=json.dumps(meta),
                       current_stage="meta_tagger")
        add_article_history(article_id, "meta_tagger", "Meta tags generated", "")

        print(f"  [ok] Meta tagged")
        return {"article_id": article_id, "meta": meta}