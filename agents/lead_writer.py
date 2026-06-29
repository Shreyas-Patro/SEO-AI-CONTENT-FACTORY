"""
agents/lead_writer.py — v7

Improvements over v6:
1. Reads FAQ_PLAN from state (or article.faq_json)
2. Injects current year from config
3. Strips em-dashes post-generation
4. Pulls KB facts via batched ChromaDB queries
5. British Indian English enforced
6. Temperature 0.3 for writer (lower = less hallucination)
7. Validates word count and citation density
"""
import json
import re
from agents.base import AgentBase
from db.pipeline_state import StateKeys, PipelineState
from db.sqlite_ops import (
    get_article, update_article, add_article_history, get_articles_by_cluster,
)
from llm import call_llm, call_llm_json
from config_loader import current_year


def _mark_facts_used_in_article(fact_ids: list, article_id: str) -> None:
    """Update used_in_articles for each fact ID — append article_id if not already present."""
    from db.sqlite_ops import get_fact_by_id, update_fact
    for fid in fact_ids:
        try:
            fact = get_fact_by_id(fid)
            if not fact:
                continue
            used = json.loads(fact.get("used_in_articles", "[]") or "[]")
            if article_id not in used:
                used.append(article_id)
                update_fact(fid, used_in_articles=json.dumps(used))
        except Exception:
            pass


# Set to True ONLY if you explicitly want the writer to use LLM-generated estimates
# for outline sections with no KB coverage. Default: False.
# When False, sections with no KB facts get a "limited data" note instead.
GAP_FILL_ENABLED = False
AEO_SCORE_THRESHOLD = 70


GAP_FILL_SYSTEM_TEMPLATE = """You are a research assistant for AllDoors (Bangalore real estate).

You are given a list of outline sections that need supporting facts. For EACH section,
provide 2-4 specific data points the writer can cite.

IMPORTANT: These facts are for editorial guidance only. The writer MUST label any fact
from this response as "approximate" or "estimated" — never as a verified citation.
Do NOT invent specific report names or claim these come from real publications.

Rules:
- All data must be plausible for Bangalore real estate as of {YEAR_RANGE}
- For source, use ONLY: "local market estimates", "industry estimates {YEAR}", or "approximate as of {YEAR}"
- NEVER cite "Knight Frank", "JLL", "Anarock", or any specific report by name — those citations are for verified KB facts only
- Use British Indian English: "flat" not "apartment", "locality" not "neighborhood", "lakh"/"crore" not "millions"
- NEVER use em-dashes (—). Use commas, semicolons, or full stops.
- If you cannot supply a plausible estimate for a section, return "needs_external_research" for that section

Return STRICT JSON only:
{{
  "facts_by_section": {{
    "Section heading 1": [
      {{"fact": "...", "source": "local market estimates {YEAR}"}},
      {{"fact": "...", "source": "approximate as of {YEAR}"}}
    ]
  }}
}}"""


def _strip_em_dashes(text: str) -> str:
    """Convert em-dashes (—) and en-dashes (–) to commas + space."""
    if not text:
        return text
    # Em-dash with optional spaces around → ", "
    text = re.sub(r"\s*—\s*", ", ", text)
    text = re.sub(r"\s*–\s*", ", ", text)
    # Triple-dash sometimes used as separator → keep as paragraph break
    text = re.sub(r"\s*---+\s*", "\n\n", text)
    return text


def _enforce_british_indian_english(text: str) -> str:
    """Run targeted replacements to enforce British Indian English."""
    if not text:
        return text
    replacements = [
        (r"\bneighborhood\b", "locality"),
        (r"\bneighborhoods\b", "localities"),
        (r"\bapartment\b(?!\s+complex)", "flat"),
        (r"\bapartments\b(?!\s+complex)", "flats"),
        (r"\brickshaw\b", "auto"),
        (r"\bsidewalk\b", "footpath"),
        (r"\bcustomized\b", "customised"),
        (r"\bauthorized\b", "authorised"),
        (r"\bcolor\b", "colour"),
        (r"\bcenter\b", "centre"),
        (r"\bmillion\s+rupees\b", "ten lakh rupees"),
        (r"\b1,?000,?000 rupees\b", "10 lakh rupees"),
    ]
    for pat, rep in replacements:
        text = re.sub(pat, rep, text, flags=re.IGNORECASE)
    return text


class LeadWriterAgent(AgentBase):
    NAME = "lead_writer"
    READS_STATE = [StateKeys.CLUSTER_PLAN, StateKeys.TREND_DATA]
    OUTPUT_REQUIRED = ["article_id", "word_count"]
    MAX_VALIDATION_RETRIES = 1

    def _validate_output(self, output):
        problems = super()._validate_output(output)
        word_count = output.get("word_count", 0)
        if word_count < 800:
            problems.append(f"word_count too low ({word_count})")
        return problems

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        article_id = agent_input.get("article_id")
        topic = agent_input.get("topic") or state.topic
        rewrite_feedback = agent_input.get("rewrite_feedback")

        article = get_article(article_id)
        if not article:
            raise ValueError(f"Article {article_id} not found")

        print(f"[lead_writer] Writing: {article['title']}")

        # -- Article spec from cluster plan --
        cluster_plan = state.get(StateKeys.CLUSTER_PLAN, {}) or {}
        article_spec = self._find_spec(cluster_plan, article)
        word_target = article_spec.get("word_count_target", 2500) if article_spec else 2500

        keywords = json.loads(article.get("target_keywords", "{}") or "{}")
        primary_kw = (
            keywords.get("primary", article["title"])
            if isinstance(keywords, dict)
            else article["title"]
        )
        outline = json.loads(article.get("outline", "[]") or "[]")

        # -- Pull SEO brief for this article (from research_prompt_generator v7) --
        seo_brief = self._pull_seo_brief(state, article_id)
        if seo_brief:
            print(f"  SEO brief: schema={seo_brief.get('recommended_schema')} | "
                  f"format={seo_brief.get('snippet_format')} | "
                  f"PAA questions={len(seo_brief.get('paa_questions_to_answer', []))}")

        # -- Pull FAQs (from state OR article.faq_json) --
        faqs = self._pull_faqs(state, article_id, article)
        print(f"  FAQs to embed: {len(faqs)}")

        aeo_score = int(seo_brief.get("aeo_opportunity_score", 0) if seo_brief else 0)
        if aeo_score >= AEO_SCORE_THRESHOLD and len(faqs) < 10:
            print(f"  AEO article (score {aeo_score}) has only {len(faqs)} FAQs — writer will be instructed to generate ≥10")

        # -- Pull KB facts --
        kb_facts = self._pull_kb_facts(article, primary_kw, topic, outline, state)
        print(f"  KB facts retrieved: {len(kb_facts)}")

        # -- Identify gaps --
        sections_needing_facts = self._identify_fact_gaps(outline, kb_facts)
        gap_facts = {}
        if sections_needing_facts and GAP_FILL_ENABLED:
            gap_facts = self._batched_gap_fill(
                article["title"], primary_kw, sections_needing_facts, topic
            )
        elif sections_needing_facts:
            print(f"  Note: {len(sections_needing_facts)} sections have no KB coverage. "
                  f"Writer will note 'limited data' for: {sections_needing_facts[:3]}")

        # -- Build the writing prompt --
        try:
            bv = self.brand_voice if getattr(self, "brand_voice", "") else open("prompts/brand_voice.md", encoding="utf-8").read()
            writer_prompt = open("prompts/lead_writer.md", encoding="utf-8").read()
            system = f"{writer_prompt}\n\n---\n\n{bv}"
        except FileNotFoundError:
            system = self._fallback_system()

        # Inject current year into system prompt
        system = system.replace("{CURRENT_YEAR}", str(current_year()))

        serp_context = self._extract_serp_context(state, article)
        cluster_articles = (
            get_articles_by_cluster(self.cluster_id) if self.cluster_id else []
        )
        link_context = self._build_link_context(article_id, cluster_articles, article_spec)
        faq_block = self._faq_block(faqs)
        facts_block = self._format_facts_block(
            kb_facts, gap_facts,
            sections_needing_facts if not GAP_FILL_ENABLED else [],
        )

        seo_block = self._build_seo_block(seo_brief)
        kw_freq_block = self._build_keyword_frequency_block(keywords, seo_brief, word_target)

        # same threshold as _build_seo_block
        aeo_rule = (
            f"11. AEO (score {aeo_score}/100 — HIGH): ANSWER-FIRST opening (≤50 words answering the title question). "
            f"'## Key Takeaways' block after intro (4-6 bullets, each ≤20 words). "
            f"All H2s as questions. ≥10 FAQs with ≤50-word direct answers. "
            f"Google AI Overview clips the most direct paragraph — make every answer clip-worthy."
            if aeo_score >= AEO_SCORE_THRESHOLD
            else "11. AEO-friendly: include question H2s, answer the title question in the opening paragraph."
        )

        prompt = f"""Write a complete article for {getattr(self, 'company_name', 'AllDoors')} in British Indian English.

ARTICLE SPEC:
- Title: {article['title']}
- Slug: /{article['slug']}
- Type: {article['article_type']}
- MINIMUM Word Count: {word_target}
- Primary Keyword: {primary_kw}
- Secondary Keywords: {json.dumps(keywords.get('secondary', []) if isinstance(keywords, dict) else [])}
- Current Year: {current_year()}

OUTLINE:
{json.dumps(outline, indent=2)}

{facts_block}

{serp_context}

{seo_block}

{kw_freq_block}

{link_context}
{faq_block}

REWRITE FEEDBACK (if present, address these specifically):
{rewrite_feedback or "None"}

CRITICAL RULES:
1. Target {word_target} words. Stop when every section is fully covered — do NOT pad, repeat, or add filler content to reach the target.
2. Every section has specific numbers, dates, prices, or named sources.
3. Paragraphs: 2-3 sentences ideal, max 4.
4. AT LEAST 3 internal links in [text](/slug) format.
5. H1 once. ## for H2. ### for H3.
6. End with the FAQ section if FAQs are provided.
7. British Indian English: "locality", "flat", "auto", "lakh", "crore", "favourable", "colour".
8. NO EM-DASHES (—). Use commas or full stops.
9. Cite every statistic inline using the exact [Source: ...] tag shown next to the fact.
   Tags may contain a fact ID like [Source: report.md|fid:abc123] — copy the FULL tag verbatim.
10. For sections labelled "LIMITED KB COVERAGE": write 1-2 sentences stating that
    detailed research data is not currently available for this topic in our knowledge base.
    Do NOT draw on training knowledge. Do NOT estimate, approximate, or invent any
    numbers or percentages. Simply note the data gap and move to the next section.
{aeo_rule}

Write the complete article now."""

        result = call_llm(
        prompt, system=system, model_role="writer",
        max_tokens=12000, temperature=0.3, use_cache=False,
        cache_system=True,  # brand_voice + writer prompt = ~5k tokens, cache it
)
        self._track_llm(result)
        content = result["text"]

        # -- Post-processing --
        content = _strip_em_dashes(content)
        content = _enforce_british_indian_english(content)

        word_count = len(content.split())

        # -- Auto-extend only for genuinely incomplete articles --
        # Threshold is 55% of target — fires only when major outline sections are
        # clearly missing, not when the writer finished the topic concisely.
        if word_count < int(word_target * 0.55):
            print(f"  Auto-extending: {word_count} < {int(word_target * 0.55)} (genuinely short)")
            extension = call_llm(
                f"This article is {word_count} words and appears to be missing major sections. "
                f"Review the article below and identify any topics from the outline that were not covered. "
                f"Add ONLY those missing sections — do NOT add content for the sake of length. "
                f"Keep British Indian English. NO em-dashes. Return ONLY the new sections in markdown:\n\n{content[:6000]}",
                system=system, model_role="writer",
                max_tokens=6000, temperature=0.4, use_cache=False,
            )
            self._track_llm(extension)
            extension_text = _strip_em_dashes(extension["text"])
            extension_text = _enforce_british_indian_english(extension_text)
            content = content.rstrip() + "\n\n" + extension_text
            word_count = len(content.split())

       # -- Strip citations to make the published version --
        # content_md_with_citations: original, has [Source] markers, used by fact_verifier
        # content_md: clean, no markers, used by everyone else (auditor, rewriter, downloads, link engine)
        from citation_stripper import strip_citations_with_stats
        content_with_citations = content
        content_clean, strip_stats = strip_citations_with_stats(content)
        clean_word_count = len(content_clean.split())

        print(f"  Citation stripper: removed {strip_stats.get('total_removed', 0)} markers "
              f"({clean_word_count} clean words vs {word_count} raw)")

        # -- Semantic gap fill --
        semantic = self._check_semantic_coverage(content_clean, keywords, seo_brief)
        sem_coverage = semantic["coverage_pct"]
        missing_terms = semantic["missing_terms"]
        print(f"  Semantic coverage: {sem_coverage}% ({semantic['total_expected']} terms, "
              f"{len(missing_terms)} missing)")
        if missing_terms and sem_coverage < self._SEMANTIC_COVERAGE_THRESHOLD:
            top_missing = missing_terms[:8]
            print(f"  Semantic gap fill: inserting {len(top_missing)} missing terms")
            gap_fill = call_llm(
                f"The article is missing these semantically important terms: {', '.join(top_missing)}.\n"
                f"Add 1-2 SHORT paragraphs (50-80 words each) that naturally incorporate these terms. "
                f"Keep British Indian English. NO em-dashes. Return ONLY the new paragraphs in markdown:\n\n"
                f"{content_clean[:4000]}",
                system=system, model_role="writer",
                max_tokens=600, temperature=0.3, use_cache=False,
            )
            self._track_llm(gap_fill)
            gap_text = _strip_em_dashes(gap_fill["text"])
            gap_text = _enforce_british_indian_english(gap_text)
            content_clean = content_clean.rstrip() + "\n\n" + gap_text
            clean_word_count = len(content_clean.split())
            semantic_after = self._check_semantic_coverage(content_clean, keywords, seo_brief)
            print(f"  Semantic coverage after fill: {semantic_after['coverage_pct']}%")

        # -- Persist BOTH versions --
        update_article(
            article_id,
            content_md=content_clean,                       # clean, for everyone else
            content_md_with_citations=content_with_citations,  # audit trail, for fact_verifier
            word_count=clean_word_count,
            status="written",
            current_stage="lead_writer",
        )

        # -- Validate no citations leaked into the clean version --
        from citation_stripper import validate_no_citations
        try:
            validate_no_citations(content_clean, article_id)
        except ValueError as e:
            print(f"  [lead_writer] WARNING: {e}")

        # Track which KB facts were used in this article
        try:
            if kb_facts:
                fact_ids = [f.get("id") for f in kb_facts if f.get("id")]
                if fact_ids:
                    _mark_facts_used_in_article(fact_ids, article_id)
        except Exception:
            pass  # non-critical, don't block the write

        add_article_history(
            article_id, "lead_writer",
            f"Written {word_count} raw words → {clean_word_count} after stripping "
            f"{strip_stats.get('total_removed', 0)} citations"
            + (" (rewrite)" if rewrite_feedback else ""),
            content_clean[:500],
        )

        try:
            from db.chroma_ops import store_article_embedding
            store_article_embedding(
                article_id, content_clean,   # embed the clean version
                {"title": article["title"], "slug": article["slug"]}
            )
        except Exception:
            pass

        print(f"  Done: {clean_word_count} clean words (target: {word_target}, raw was {word_count})")
        return {
            "article_id": article_id,
            "word_count": clean_word_count,
            "semantic_coverage_pct": sem_coverage,
        }
    # --- SEO brief helpers ---------------------------------------------

    def _pull_seo_brief(self, state: PipelineState, article_id: str) -> dict:
        """
        Retrieve the per-article SEO brief written by research_prompt_generator v7.
        Returns {} if not available (graceful fallback for older runs).
        """
        research_data = state.get(StateKeys.RESEARCH_PROMPT, {}) or {}
        briefs = research_data.get("article_seo_briefs") or []
        for brief in briefs:
            if isinstance(brief, dict) and brief.get("article_id") == article_id:
                return brief
        return {}

    def _build_seo_block(self, seo_brief: dict) -> str:
        """
        Format the SEO brief into a prompt block for the writing LLM.
        Returns empty string when no brief is available.
        """
        if not seo_brief:
            return ""

        lines = ["SEO DIRECTIVES (follow these exactly — they determine whether this article",
                 "wins a featured snippet and AEO citations):"]

        # Schema + format
        schema = seo_brief.get("recommended_schema", "")
        fmt = seo_brief.get("snippet_format", "")
        if schema:
            lines.append(f"- Schema type to implement: {schema}")
        if fmt:
            lines.append(f"- Snippet format: {fmt}")

        # Snippet directive (plain-English instruction from intelligence engine)
        directive = seo_brief.get("snippet_directive", "")
        if directive:
            lines.append(f"- Snippet strategy: {directive}")

        # Volume context
        vol_range = seo_brief.get("volume_range", "")
        searches = seo_brief.get("est_monthly_searches", 0)
        if vol_range and vol_range != "unknown":
            searches_str = f" (~{searches:,}/mo)" if searches else ""
            lines.append(f"- Target keyword volume: {vol_range}{searches_str}")

        # PAA questions — must appear as dedicated H2/H3 sections
        paa = seo_brief.get("paa_questions_to_answer") or []
        if paa:
            lines.append(
                "- People Also Ask questions — each MUST appear as its own H2 or H3 section "
                "with a direct answer as the first sentence:"
            )
            for q in paa[:5]:
                lines.append(f"    ## {q}")

        # Schema vacuum — free win
        if seo_brief.get("has_schema_vacuum"):
            lines.append(
                f"- SCHEMA VACUUM: no competitor uses {schema} structured data for these queries. "
                "Adding correct schema markup is a zero-competition rich-result win."
            )

        # Competitor to beat
        comp = seo_brief.get("competitor_to_beat")
        if comp and comp.get("domain"):
            sniper = comp.get("sniper_score", 0)
            their_snippet = (comp.get("their_snippet") or "")[:150]
            lines.append(
                f"- Competitor target: {comp['domain']} at position {comp.get('position')} "
                f"(takeover score {sniper}/100)."
            )
            if their_snippet:
                lines.append(f"  Their current snippet: \"{their_snippet}\"")
                lines.append("  Write a materially better, more complete answer.")

        # AEO directives — injected when score >= AEO_SCORE_THRESHOLD
        aeo = int(seo_brief.get("aeo_opportunity_score", 0))
        if aeo >= AEO_SCORE_THRESHOLD:
            lines.append(f"\nAEO STRUCTURE REQUIRED (score {aeo}/100 — Google AI Overview target):")
            lines.append("- ANSWER-FIRST OPENING: The first paragraph (≤50 words) must directly answer")
            lines.append("  the primary question implied by the article title. No preamble.")
            lines.append("- KEY TAKEAWAYS BLOCK: Add a '## Key Takeaways' section immediately after")
            lines.append("  the intro. 4-6 bullet points, each ≤20 words, each a complete standalone fact.")
            lines.append("- QUESTION-FORMAT H2s: Every H2 heading must be phrased as a question")
            lines.append("  (e.g. '## What is the average rent in Whitefield?').")
            lines.append("- FAQ SECTION: At least 10 FAQ pairs under '## Frequently Asked Questions'.")
            lines.append("  Each answer must be ≤50 words and answer the question directly in sentence 1.")
            lines.append("- Direct answers beat context. Write each answer as if Google will clip just")
            lines.append("  that paragraph for an AI Overview snippet.")

        return "\n".join(lines)

    def _build_keyword_frequency_block(self, target_keywords: dict, seo_brief: dict, word_target: int) -> str:
        """
        Emit a keyword usage directive.

        Primary path: uses keyword_density_plan from the SEO brief (data-backed,
        real volumes from SerpAPI via seo_intelligence_engine).

        Fallback: infers counts from est_monthly_searches (proxy volumes).
        """
        # -- Primary path: use pre-computed keyword density plan --------------
        kdp = (seo_brief or {}).get("keyword_density_plan") if seo_brief else None
        if kdp and kdp.get("primary_keyword") and kdp.get("primary_target_count"):
            primary_kw    = kdp["primary_keyword"]
            vol           = kdp.get("primary_volume", 0)
            primary_freq  = kdp["primary_target_count"]
            dt            = kdp.get("density_targets") or {}
            secondary_freq = (dt.get("secondary") or {}).get("target_count", max(2, primary_freq // 2))
            lsi_freq       = (dt.get("lsi") or {}).get("target_count", max(1, primary_freq // 4))
            justification  = kdp.get("primary_justification", "")
            vol_str        = f"{vol:,}/mo" if vol else "unknown volume"

            lines = [
                f"KEYWORD USAGE TARGETS (data-backed from SerpAPI: {vol_str}, "
                f"{word_target}-word article):"
            ]
            if justification:
                lines.append(f"Rationale: {justification}")
            lines.append(f'- Primary "{primary_kw}": use exactly {primary_freq} times')
            lines.append("  Place in: H1, first paragraph, 2-3 H2 headings, conclusion.")

            secondary_kws = kdp.get("secondary_keywords") or []
            if secondary_kws:
                lines.append(f"- Secondary keywords — use each {secondary_freq} times:")
                for kw_obj in secondary_kws[:5]:
                    kw  = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    v   = kw_obj.get("volume", 0) if isinstance(kw_obj, dict) else 0
                    tag = f" ({v:,}/mo)" if v else ""
                    lines.append(f'    "{kw}"{tag}')

            long_tail_kws = kdp.get("long_tail_keywords") or []
            if long_tail_kws:
                lines.append(
                    f"- Long-tail / LSI keywords — use each {lsi_freq}-{lsi_freq + 1} times "
                    f"(natural placement only):"
                )
                for kw_obj in long_tail_kws[:5]:
                    kw  = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    v   = kw_obj.get("volume", 0) if isinstance(kw_obj, dict) else 0
                    tag = f" ({v:,}/mo)" if v else ""
                    lines.append(f'    "{kw}"{tag}')

            lines.append("Do NOT stuff keywords — every use must read naturally in context.")
            return "\n".join(lines)

        # -- Fallback: infer from est_monthly_searches (proxy volumes) --------
        if not target_keywords or not isinstance(target_keywords, dict):
            return ""

        vol = int(seo_brief.get("est_monthly_searches", 0) if seo_brief else 0)

        if vol > 10_000:
            base_per_1000 = 3.0
        elif vol > 2_000:
            base_per_1000 = 2.5
        elif vol > 500:
            base_per_1000 = 2.0
        else:
            base_per_1000 = 1.5

        DENSITY_BASIS  = 1_200
        primary_freq   = max(2, min(6, round(base_per_1000 * DENSITY_BASIS / 1000)))
        secondary_freq = max(1, min(4, primary_freq - 1))
        lsi_freq       = max(1, primary_freq // 3)

        primary_kw    = target_keywords.get("primary", "")
        secondary_kws = target_keywords.get("secondary", []) or []
        lsi_kws       = target_keywords.get("lsi", target_keywords.get("supporting", [])) or []

        if not primary_kw:
            return ""

        vol_str = f"{vol:,}/mo" if vol else "unknown volume"
        lines = [f"KEYWORD USAGE TARGETS ({vol_str} — {word_target} word article):"]
        lines.append(f'- Primary "{primary_kw}": use exactly {primary_freq} times')
        lines.append("  Place in: H1, first paragraph, 2-3 H2 headings, conclusion.")
        if secondary_kws:
            lines.append(f"- Secondary keywords: use each {secondary_freq} times")
            for kw in secondary_kws[:5]:
                lines.append(f'    "{kw}"')
        if lsi_kws:
            lines.append(f"- LSI/supporting keywords: use each {lsi_freq}-{lsi_freq + 1} times (natural placement only)")
            for kw in lsi_kws[:5]:
                lines.append(f'    "{kw}"')
        lines.append("Do NOT stuff keywords — every use must read naturally in context.")
        return "\n".join(lines)

    _SEMANTIC_COVERAGE_THRESHOLD = 60  # % of LSI terms that must appear; below this triggers gap fill

    def _check_semantic_coverage(self, text: str, keywords: dict, seo_brief: dict) -> dict:
        text_lower = text.lower()
        lsi_terms = keywords.get("lsi", keywords.get("supporting", [])) or []
        secondary = keywords.get("secondary", []) or []
        # Include secondary keywords in coverage check
        all_terms = list(dict.fromkeys(lsi_terms + secondary))  # dedup, preserve order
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

    # --- Helpers ------------------------------------------------------
    def _find_spec(self, cluster_plan, article):
        for a in cluster_plan.get("articles", []):
            if a.get("slug") == article["slug"] or a.get("db_id") == article["id"]:
                return a
        return {}

    def _pull_faqs(self, state, article_id, article):
        """Pull FAQs from FAQ_PLAN state, fall back to article.faq_json."""
        # First try state
        faq_plan = state.get(StateKeys.FAQ_PLAN, {}) or {}
        faqs_by_article = faq_plan.get("faqs_by_article", {}) or {}
        if article_id in faqs_by_article and faqs_by_article[article_id]:
            return faqs_by_article[article_id]
        # Fall back to article column
        try:
            return json.loads(article.get("faq_json", "[]") or "[]")
        except Exception:
            return []

    def _pull_global_kb_facts(self, article, primary_kw, topic, outline):
        """
        Per-section ChromaDB lookup.

        Returns facts tagged with which section they best match.
        General facts (primary_kw, topic) are tagged as 'general'.
        Section-specific facts are tagged with the section heading.
        """
        facts = []
        facts_by_section = {}

        try:
            from db.chroma_ops import search_facts
            seen = set()
            location_filter = {"location": topic} if topic else None

            def _fetch_dedupe(query, top_k=8):
                results = []
                if location_filter:
                    try:
                        for f in search_facts(query, top_k=top_k,
                                              where_filter=location_filter):
                            if f["text"] not in seen:
                                seen.add(f["text"])
                                results.append(f)
                    except Exception:
                        pass
                for f in search_facts(query, top_k=top_k):
                    if f["text"] not in seen:
                        seen.add(f["text"])
                        results.append(f)
                return results

            # General queries
            for q in [primary_kw, f"{primary_kw} Bangalore", topic]:
                for f in _fetch_dedupe(q, top_k=10):
                    f["_section"] = "general"
                    facts.append(f)
                    facts_by_section.setdefault("general", []).append(f)

            # Per-section queries
            for h in outline[:20]:
                heading = h.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading or heading.startswith("#"):
                    continue
                for f in _fetch_dedupe(f"{heading} {topic}", top_k=6):
                    f["_section"] = heading
                    facts.append(f)
                    facts_by_section.setdefault(heading, []).append(f)

        except Exception as e:
            print(f"  Warning: ChromaDB search failed: {e}")
            print(f"  Warning: Article will be written WITHOUT knowledge base facts.")
            self._kb_failed = True
            return facts

        self._kb_facts_by_section = facts_by_section
        print(f"  KB facts: {len(facts)} total across {len(facts_by_section)} sections")
        return facts

    def _pull_kb_facts(self, article, primary_kw, topic, outline, state=None):
        """
        Dispatcher: uses run-scoped mode if INGESTED_FACT_IDS is in state,
        otherwise falls back to global ChromaDB KB (legacy mode).
        """
        if state is None:
            from db.pipeline_state import PipelineState
            state = PipelineState.load(self.run_id)

        from db.pipeline_state import StateKeys
        if state.get(StateKeys.INGESTED_FACT_IDS):
            return self._pull_run_scoped_facts(article, outline, state)
        return self._pull_global_kb_facts(article, primary_kw, topic, outline)

    def _pull_run_scoped_facts(self, article, outline, state):
        """
        Run-scoped mode: one SQL query for doc facts + dict lookup for
        supplementary facts pre-computed by ClusterGapAnalysisAgent.
        No ChromaDB queries.
        """
        from db.sqlite_ops import get_facts_by_run
        from db.pipeline_state import StateKeys

        tenant_id = getattr(self, "tenant_id", "alldoors")
        facts_raw = get_facts_by_run(self.run_id, tenant_id)

        # Supplementary facts from ClusterGapAnalysisAgent (may be absent on skip)
        supplementary = state.get(StateKeys.SUPPLEMENTARY_FACTS) or {}
        article_supp = supplementary.get(article.get("slug", ""), {})

        # Section-based assignment
        facts_by_section = self._organize_facts_by_section(facts_raw, outline)

        # Merge supplementary facts into the section map
        for heading, supp_list in article_supp.items():
            section_facts = facts_by_section.setdefault(heading, [])
            for text in supp_list:
                section_facts.append({
                    "id": "",
                    "text": text,
                    "metadata": {"source": "gap_analysis_synthesised"},
                    "distance": 0,
                    "_section": heading,
                })

        # Flatten for downstream consumers + mark sections
        result = []
        seen = set()
        for section, sfacts in facts_by_section.items():
            for f in sfacts:
                txt = f.get("text", "")
                if txt and txt not in seen:
                    seen.add(txt)
                    f["_section"] = section
                    result.append(f)

        self._kb_facts_by_section = facts_by_section
        doc_count = len(facts_raw)
        supp_count = sum(len(v) for v in article_supp.values())
        print(f"  [run-scoped] {len(result)} facts -- {doc_count} from doc, {supp_count} supplementary")
        return result

    def _organize_facts_by_section(self, facts_raw: list, outline: list) -> dict:
        """
        Assign each fact to the first outline section whose heading keywords
        appear in the fact content. Facts matching no heading go to 'general'.
        Pure local string matching -- no embeddings, no API calls.
        """
        headings = [
            h.replace("H2: ", "").replace("H3: ", "").strip()
            for h in outline
        ]
        facts_by_section = {"general": []}

        for f in facts_raw:
            text_lower = f["content"].lower()
            assigned = False
            for heading in headings:
                if not heading:
                    continue
                kws = [w.lower() for w in heading.split() if len(w) > 3]
                if any(kw in text_lower for kw in kws):
                    entry = {
                        "id": f["id"],
                        "text": f["content"],
                        "metadata": {
                            "source": f.get("source_title", ""),
                            "category": f.get("category", ""),
                            "location": f.get("location", ""),
                        },
                        "distance": 0,
                    }
                    facts_by_section.setdefault(heading, []).append(entry)
                    assigned = True
                    break

            if not assigned:
                facts_by_section["general"].append({
                    "id": f["id"],
                    "text": f["content"],
                    "metadata": {
                        "source": f.get("source_title", ""),
                        "category": f.get("category", ""),
                        "location": f.get("location", ""),
                    },
                    "distance": 0,
                })

        return facts_by_section

    def _identify_fact_gaps(self, outline, kb_facts):
        if not outline or not kb_facts:
            return []
        kb_text = " ".join([f.get("text", "") for f in kb_facts]).lower()
        _synonyms = {
            "cost": ["price", "rate", "rent", "fee", "charge", "lakh", "crore"],
            "price": ["cost", "rate", "rent", "lakh", "crore", "psf", "sq ft"],
            "rent": ["rental", "lease", "monthly", "tenancy"],
            "connectivity": ["transport", "metro", "bus", "road", "commute", "travel"],
            "school": ["education", "college", "university", "institution"],
            "hospital": ["healthcare", "clinic", "medical", "doctor"],
            "lifestyle": ["restaurant", "cafe", "mall", "park", "leisure"],
            "infrastructure": ["road", "water", "power", "drainage", "civic"],
            "invest": ["return", "appreciation", "yield", "capital", "roi"],
        }
        gaps = []
        for h in outline:
            heading = h.replace("H2: ", "").replace("H3: ", "").strip()
            if not heading or heading.startswith("#"):
                continue
            keywords = [w.lower() for w in heading.split() if len(w) > 3]
            if not keywords:
                continue
            expanded = set(keywords)
            for kw in keywords:
                for base, syns in _synonyms.items():
                    if base in kw or kw in base:
                        expanded.update(syns)
            hits = sum(1 for w in expanded if w in kb_text)
            if hits < 1:
                gaps.append(heading)
        return gaps[:8]

    def _batched_gap_fill(self, title, primary_kw, sections, topic):
        """
        ONE LLM call to fill ALL gap sections with generated estimates.

        WARNING: These estimates come from the LLM's training data, NOT from any
        research document. After F2 (verifier redesign), every estimate generated here
        will be flagged as "unsourced" by the fact verifier.

        Only enable this (GAP_FILL_ENABLED = True) if:
        - You have very thin KB coverage and prefer approximate data to blank sections
        - You understand all gap-fill estimates will appear in the verification queue
        - A human will review and approve every estimate before publishing
        """
        gap_fill_system = GAP_FILL_SYSTEM_TEMPLATE.format(
            YEAR_RANGE=f"{current_year()-1}-{current_year()+1}",
            YEAR=current_year(),
        )
        prompt = f"""Article title: {title}
Primary keyword: {primary_kw}
Topic context: {topic}
Current year: {current_year()}

Sections needing supporting facts:
{json.dumps(sections, indent=2)}

For each section, provide 2-4 specific data points the writer can cite."""
        result = call_llm_json(
            prompt, system=gap_fill_system, model_role="bulk",
            max_tokens=3000,
            cache_namespace=f"{topic}:gapfill:{title[:30]}",
        )
        self._track_llm(result)
        parsed = result.get("parsed", {}) or {}
        return parsed.get("facts_by_section", {})

    def _format_facts_block(self, kb_facts, gap_facts, sections_without_data=None):
        out = []
        if kb_facts:
            out.append("FACTS FROM OUR KNOWLEDGE BASE (verified — use with citations):")
            out.append("These facts are organised by the section they are most relevant to.")
            out.append("Use facts in the section they are listed under.")
            out.append("")

            facts_by_section = getattr(self, "_kb_facts_by_section", {})
            if facts_by_section:
                for section, sfacts in facts_by_section.items():
                    if not sfacts:
                        continue
                    label = ("GENERAL (use anywhere)"
                             if section == "general"
                             else f"FOR SECTION: {section}")
                    out.append(f"  [{label}]")
                    for f in sfacts[:8]:
                        source = f.get("metadata", {}).get("source", "AllDoors Research")
                        fid = f.get("id", "")
                        tag = f"[Source: {source}|fid:{fid}]" if fid else f"[Source: {source}]"
                        out.append(f"  - {f['text']} {tag}")
                    out.append("")
            else:
                for f in kb_facts[:50]:
                    source = f.get("metadata", {}).get("source", "AllDoors Research")
                    fid = f.get("id", "")
                    tag = f"[Source: {source}|fid:{fid}]" if fid else f"[Source: {source}]"
                    out.append(f"- {f['text']} {tag}")
                out.append("")

        if gap_facts and GAP_FILL_ENABLED:
            out.append("GAP-FILL ESTIMATES (label as 'estimated' — NEVER as verified citations):")
            for section, facts in gap_facts.items():
                out.append(f"  Section: {section}")
                for f in (facts or []):
                    if isinstance(f, dict):
                        out.append(f"    - {f.get('fact','')} [ESTIMATE — {f.get('source','')}]")
            out.append("")

        if sections_without_data:
            out.append("SECTIONS WITH LIMITED KB COVERAGE (no research data found):")
            out.append("For the following sections, write 1-2 sentences noting that detailed")
            out.append("research data is not available for this topic in our knowledge base.")
            out.append("Do NOT draw on training knowledge. Do NOT estimate, approximate, or")
            out.append("invent any numbers or percentages. Note the gap and move on.")
            for s in sections_without_data:
                out.append(f"  - {s}")
            out.append("")

        if not out:
            kb_failed = getattr(self, "_kb_failed", False)
            if kb_failed:
                return (
                    "WARNING: Knowledge base unavailable. "
                    "ALL facts in this article must be estimated. "
                    "Label every statistic as 'approximately' or 'estimated as of "
                    f"{current_year()}'. "
                    "Do NOT cite specific reports you cannot verify."
                )
            return "NOTE: Limited research facts. Use approximations and label them 'as of [date]'."
        return "\n".join(out)

    def _extract_serp_context(self, state, article):
        out = []
        trend_data = state.get(StateKeys.TREND_DATA, {}) or {}
        raw = trend_data.get("raw_data", {}) or {}
        paa = raw.get("paa_questions", [])
        title_words = set(article["title"].lower().split())
        relevant = []
        for q in paa[:30]:
            q_text = q if isinstance(q, str) else q.get("question", "")
            q_words = set(q_text.lower().split())
            if len(title_words & q_words) >= 2:
                relevant.append(q_text)
        if relevant:
            out.append("REAL QUESTIONS PEOPLE SEARCH (answer these):")
            for q in relevant[:8]:
                out.append(f"- {q}")
        analysis = trend_data.get("analysis", {}) or {}
        comp = analysis.get("competitor_insights", [])
        if comp:
            out.append("\nCOMPETITOR WEAKNESSES TO EXPLOIT:")
            for c in comp[:3]:
                out.append(f"- {c.get('competitor','?')}: {c.get('weakness','')}")
        return "\n".join(out) if out else ""

    def _build_link_context(self, article_id, cluster_articles, article_spec):
        others = [a for a in cluster_articles if a["id"] != article_id]
        if article_spec and article_spec.get("internal_links"):
            out = "REQUIRED INTERNAL LINKS (use these exact slugs and anchors):\n"
            for link in article_spec["internal_links"]:
                out += f'- /{link["target_slug"]} as: "{link["anchor_text"]}"\n'
            return out
        return "ARTICLES IN CLUSTER (link to >=3):\n" + "\n".join(
            [f"- [{a['title']}](/{a['slug']})" for a in others[:10]]
        )

    def _faq_block(self, faqs):
        if not faqs:
            return ""
        out = "\n\nFAQ SECTION (include at the bottom under '## Frequently Asked Questions'):\n"
        for f in faqs:
            out += f"\nQ: {f.get('question','')}\nA: {f.get('answer','')}\n"
        return out

    def _fallback_system(self):
        return (
            f"You write data-backed conversational articles for {getattr(self, 'company_name', 'AllDoors')} "
            f"(Bangalore real estate). British Indian English. NO em-dashes. "
            f"Use 'you/your', short paragraphs, H2 every 300-400 words, question-format H2s, "
            f"end with takeaway. Start with H1. Cite every stat inline. Current year: {current_year()}."
        )