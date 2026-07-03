"""
agents/outline_generator.py

Focused Article Mode: replaces content_architect for single-article runs.
Reads title + brief + L1 intel → generates H2/H3 outline → creates cluster-of-1 in DB.
Model: Haiku (bulk role). One LLM call.
"""
import json
import re

from agents.base import AgentBase
from db.pipeline_state import StateKeys, PipelineState
from db.sqlite_ops import create_cluster, create_article
from llm import call_llm_json


_OUTLINE_SYSTEM = """You are a senior content strategist for a real estate company.

Given an article title, editorial brief, keyword data, and competitor intelligence,
generate a complete H2/H3 outline for a single SEO-optimised article.

Return STRICT JSON only:
{
  "outline": ["H2: Section heading", "H3: Subsection", "H2: Another section", ...],
  "word_count_target": 1400,
  "article_type": "guide"
}

Rules:
- outline must contain 6-10 items total (H2 and H3 headings)
- Every item is prefixed with "H2: " or "H3: " exactly
- The first H2 must directly answer the primary question in the article title
- Include at least 2 PAA questions from the intel as dedicated H2 headings
- The final H2 must be "H2: Frequently Asked Questions"
- word_count_target: integer between 1000 and 1500 — 1500 is a hard maximum, never exceed it
- article_type: one of "guide", "listicle", "faq", "comparison", "local"
- Use British Indian English in heading text (e.g. "flat" not "apartment", "locality" not "neighborhood")
- NO em-dashes in headings"""


def _slugify(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    return s[:80] or "article"


def _derive_word_count_target(max_volume: int) -> int:
    if max_volume > 10_000:
        return 1500
    if max_volume > 2_000:
        return 1400
    if max_volume > 500:
        return 1200
    return 1000


def _build_prompt(title: str, brief: str, keyword_map: dict, intel_brief: dict) -> str:
    groups = keyword_map.get("keyword_groups", []) or []
    primary_kw = groups[0].get("primary_keyword", title) if groups else title
    secondary_kws = [g.get("primary_keyword", "") for g in groups[1:5] if g.get("primary_keyword")]

    # Collect PAA questions from intel brief
    paa = []
    for sig in (intel_brief.get("content_brief_signals") or []):
        paa.extend(sig.get("paa_questions", []) or [])
    paa = list(dict.fromkeys(paa))[:8]  # deduplicate, cap at 8

    # Derive suggested word count from keyword volumes
    # keyword_mapper writes estimated_volume as "high"/"medium"/"low" strings
    _VOL_MAP = {"high": 15_000, "medium": 3_000, "low": 200}
    max_vol = max(
        (_VOL_MAP.get(g.get("estimated_volume", "low"), 0) for g in groups),
        default=0
    )
    suggested_wc = _derive_word_count_target(max_vol)

    return f"""Article title: {title}
Editorial brief: {brief or "(none provided)"}
Primary keyword: {primary_kw}
Secondary keywords: {json.dumps(secondary_kws)}
Suggested word count target: {suggested_wc}

PAA questions from SERP (include at least 2 as H2 headings):
{json.dumps(paa, indent=2)}

Generate the complete H2/H3 outline for this single article. Return JSON only."""


class OutlineGeneratorAgent(AgentBase):
    NAME = "outline_generator"
    READS_STATE = [StateKeys.KEYWORD_MAP, StateKeys.INTELLIGENCE_BRIEF]
    WRITES_STATE = []
    OUTPUT_REQUIRED = ["cluster_id", "article_id"]
    OUTPUT_NON_EMPTY = ["outline"]
    MAX_VALIDATION_RETRIES = 2

    def _validate_output(self, output):
        problems = super()._validate_output(output)
        outline = output.get("outline", [])
        if isinstance(outline, list) and len(outline) < 3:
            problems.append(
                f"outline has only {len(outline)} sections (need >=3)"
            )
        return problems

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        title = agent_input.get("title") or state.topic or ""
        brief = agent_input.get("brief", "") or ""

        keyword_map = state.get(StateKeys.KEYWORD_MAP, {}) or {}
        intel_brief = state.get(StateKeys.INTELLIGENCE_BRIEF, {}) or {}

        print(f"[outline_generator] Title: {title}")
        print(f"  Brief: {brief[:100] or '(none)'}")

        prompt = _build_prompt(title, brief, keyword_map, intel_brief)
        result = call_llm_json(
            prompt,
            system=_OUTLINE_SYSTEM,
            model_role="bulk",
            max_tokens=2000,
            cache_namespace=f"outline:{title[:40]}",
        )
        self._track_llm(result)

        parsed = result.get("parsed", {}) or {}
        outline = parsed.get("outline") or []
        word_count_target = int(parsed.get("word_count_target") or 1500)
        article_type = parsed.get("article_type") or "guide"

        # Focused articles must not exceed 1500 words — cap target and trim sections
        # so the writer doesn't over-generate to fill an over-ambitious outline.
        _MAX_WORDS = 1500
        _MAX_SECTIONS = 10  # H2+H3 combined: ~150 words/section at 1500 words
        if word_count_target > _MAX_WORDS:
            print(f"  Capping word_count_target {word_count_target} → {_MAX_WORDS} (focused mode max)")
            word_count_target = _MAX_WORDS
        if len(outline) > _MAX_SECTIONS:
            print(f"  Trimming outline {len(outline)} → {_MAX_SECTIONS} sections (focused mode max)")
            outline = outline[:_MAX_SECTIONS]

        print(f"  Outline: {len(outline)} sections, target: {word_count_target} words")

        # Derive target_keywords for the article.
        # Prefer the intelligence brief's top recommended keyword (volume-calibrated
        # by seo_intel). Fallback: first keyword group's primary. Last resort: title.
        groups = keyword_map.get("keyword_groups", []) or []
        intel_kp = (intel_brief.get("keyword_plan") or {})
        intel_groups = intel_kp.get("groups") or []
        top_intel_kw = (
            intel_groups[0].get("recommended_primary")
            or intel_groups[0].get("original_primary")
        ) if intel_groups else ""
        primary_kw = top_intel_kw or (groups[0].get("primary_keyword", title) if groups else title)
        secondary = [g.get("primary_keyword", "") for g in groups[1:4] if g.get("primary_keyword")]
        target_keywords = {"primary": primary_kw, "secondary": secondary, "lsi": []}

        # Create cluster-of-1
        cluster_id = create_cluster(
            name=title,
            seed_topic=title,
            tenant_id=self.tenant_id,
        )

        # Create single article record
        title_slug = _slugify(title)
        article_id = create_article(
            title=title,
            slug=title_slug,
            cluster_id=cluster_id,
            article_type=article_type,
            target_keywords=target_keywords,
            outline=outline,
            tenant_id=self.tenant_id,
        )

        print(f"  Created cluster {cluster_id}, article {article_id}")

        # Write minimal CLUSTER_PLAN — same schema as content_architect output.
        # target_keywords must be included here so research_prompt_generator and
        # lead_writer can find them via cluster_plan.articles[i].target_keywords
        # (they read from state, not the DB).
        cluster_plan = {
            "cluster_id": cluster_id,
            "total_articles": 1,
            "articles": [{
                "db_id": article_id,
                "title": title,
                "slug": title_slug,
                "type": article_type,
                "word_count_target": word_count_target,
                "outline": outline,
                "internal_links": [],
                "target_keywords": target_keywords,
            }],
        }
        state.set(StateKeys.CLUSTER_PLAN, cluster_plan)

        return {
            "cluster_id": cluster_id,
            "article_id": article_id,
            "outline": outline,
            "word_count_target": word_count_target,
            "article_type": article_type,
        }
