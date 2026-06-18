"""
agents/research_prompt_generator.py — v7 (SEO-enriched)

Reads CLUSTER_PLAN, FAQ_PLAN, and (optionally) INTELLIGENCE_BRIEF.

Changes from v6:
  - Pulls content_brief_signals from the SEO Intelligence Engine
  - Matches each article in the cluster to its SEO signals (snippet format,
    schema type, PAA questions, competitor to beat, keyword volume)
  - Injects those signals into the master research prompt so Perplexity knows
    exactly what level of answer quality is needed and what questions to cover
  - Emits article_seo_briefs — a per-article dict that lead_writer reads
    directly instead of re-deriving SEO context from raw intelligence data
  - Degrades gracefully: if INTELLIGENCE_BRIEF is absent, behaviour is
    identical to v6
"""
import json
from db.pipeline_state import StateKeys, PipelineState
from llm import call_llm_json
from agents.base import AgentBase
from config_loader import current_year


AUTHORITATIVE_SOURCES = [
    # Government / Regulatory
    "rera.karnataka.gov.in", "bbmp.gov.in", "bda.karnataka.gov.in",
    "kar.nic.in", "incometax.gov.in", "rbi.org.in", "sebi.gov.in",
    "nhb.org.in", "moneycontrol.com",

    # Real Estate Research
    "knightfrank.co.in", "knightfrank.com", "jll.co.in", "jll.com",
    "anarock.com", "cbre.com", "cushmanwakefield.com", "colliers.com",
    "savills.in", "vestian.com", "propequity.in",

    # News / Industry
    "livemint.com", "economictimes.indiatimes.com", "business-standard.com",
    "thehindubusinessline.com", "moneylife.in", "constructionworld.in",
    "realestate-investments.com", "realtyplusmag.com",

    # Marketplaces (listing data, not editorial)
    "magicbricks.com", "nobroker.in", "housing.com", "99acres.com",
    "commonfloor.com", "makaan.com", "squareyards.com",

    # Local
    "deccanherald.com", "thehindu.com/news/cities/bangalore",
    "bangaloremirror.indiatimes.com",

    # Banking / Finance
    "sbi.co.in", "hdfcbank.com", "icicibank.com", "lichousing.com",
    "axisbank.com", "kotak.com", "bajajhousingfinance.in",
]


SYSTEM_PROMPT = """You are a senior research strategist for {company_name}.

Produce a SINGLE master research prompt for Perplexity (or any deep research tool) that, when answered, will provide every factual claim needed across the entire content cluster — including the FAQs.

The master prompt MUST:
1. State the topic clearly with current year context ({year}).
2. Demand citations from authoritative sources only — list them explicitly.
3. Demand freshness: data from the last 18 months unless inherently historical.
4. Structure the research into sections matching the article cluster.
5. Demand source URLs in markdown format.
6. Demand SPECIFIC numbers — exact prices, percentages, dates, named entities.
7. Demand both city-level and locality-specific data where relevant.
8. Include the PAA questions listed per article as explicit research questions.
9. Specify British Indian English ("flat" not "apartment", "lakh"/"crore", "BBMP", "RERA").
10. Be ONE coherent prompt — readable in <60 seconds, executable in one Perplexity query.
11. For each article that has a competitor URL to beat: include a note requesting research at
    the same depth or greater than that competitor's existing content.
12. For articles targeting a featured snippet: include a note requesting that Perplexity
    structure its answer in the format specified (paragraph / numbered-steps / bulleted-list /
    comparison-table) so the ingested research can be reproduced in the same format.
13. For queries marked UNCOVERED QUERY or SCHEMA VACUUM in the HIGHEST PRIORITY RESEARCH TARGETS
    section: produce research at double the depth of standard sections. These are zero-competition
    ranking opportunities where comprehensive first-mover content wins — every fact, number,
    and sub-question must be answered authoritatively.

The output research will populate our knowledge graph and feed our Lead Writer.

Return STRICT JSON:
{{
  "master_research_prompt": "<1200-1800 word prompt>",
  "research_questions": [
    {{"section": "Property Prices", "questions": ["What is the average price per sqft for 2BHK in HSR Layout in Q1 {year}?", "..."]}}
  ],
  "freshness_requirements": {{"default": "last 18 months", "exceptions": "historical claims may use any era"}},
  "source_priority": ["rera.karnataka.gov.in", "..."],
  "estimated_perplexity_queries": 1,
  "estimated_perplexity_cost_usd": 0.20
}}

NO markdown fences. Return raw JSON only."""


# ── SEO signal matching ───────────────────────────────────────────────────────

_STOPWORDS = {
    "in", "of", "the", "a", "an", "to", "for", "and", "or",
    "how", "what", "is", "are", "does", "do", "can", "i", "will",
    "be", "on", "at", "by", "from", "with", "it", "guide", "complete",
}


def _keyword_overlap(text_a: str, text_b: str) -> int:
    """Count meaningful shared words between two strings."""
    def words(t):
        return {w for w in t.lower().split() if w not in _STOPWORDS}
    return len(words(text_a) & words(text_b))


def _match_article_to_signal(article: dict, content_brief_signals: list) -> dict:
    """
    Find the best-matching content_brief_signal for an article, based on
    keyword overlap between the article title/primary_keyword and the signal's
    primary_keyword and keyword_group name.

    Returns {} if no signal scores ≥ 1 overlap.
    """
    title = article.get("title", "")
    article_kw = ""
    kw_field = article.get("target_keywords")
    if isinstance(kw_field, dict):
        article_kw = kw_field.get("primary", "")
    elif isinstance(kw_field, str):
        article_kw = kw_field

    compare_text = f"{title} {article_kw}"

    best_score = 0
    best_signal = {}
    for signal in content_brief_signals:
        if not isinstance(signal, dict):
            continue
        signal_text = f"{signal.get('primary_keyword', '')} {signal.get('keyword_group', '')}"
        score = _keyword_overlap(compare_text, signal_text)
        if score > best_score:
            best_score = score
            best_signal = signal

    return best_signal if best_score >= 1 else {}


def _build_article_seo_brief(
    article: dict,
    signal: dict,
    article_faqs: list,
    group_plan: dict | None = None,
) -> dict:
    """
    Assemble the per-article SEO brief that lead_writer will receive.
    Merges article metadata with matched intelligence signals and,
    when available, the volume-ranked keyword plan from seo_intelligence_engine.
    """
    volume     = signal.get("volume", {})
    competitor = signal.get("competitor_to_beat")

    keyword_density_plan = None
    if group_plan and group_plan.get("recommended_primary"):
        dt = group_plan.get("density_targets") or {}
        keyword_density_plan = {
            "primary_keyword":      group_plan["recommended_primary"],
            "primary_volume":       group_plan.get("recommended_primary_volume", 0),
            "primary_target_count": (dt.get("primary") or {}).get("target_count", 0),
            "secondary_keywords":   group_plan.get("secondary_keywords", []),
            "long_tail_keywords":   group_plan.get("long_tail_keywords", []),
            "density_targets":      dt,
            "primary_justification": group_plan.get("primary_justification", ""),
        }

    return {
        # Article identity
        "article_id":       article.get("db_id"),
        "title":            article.get("title", ""),
        "article_type":     article.get("type", "spoke"),

        # SEO targets
        "primary_keyword":     signal.get("primary_keyword") or article.get("title", ""),
        "supporting_keywords": signal.get("supporting_keywords", []),
        "recommended_schema":  signal.get("recommended_schema", "Article"),
        "snippet_format":      signal.get("snippet_format", "paragraph"),

        # Directives for the writer
        "paa_questions_to_answer": signal.get("paa_questions_to_answer", [])
                                   + [f.get("question", "") for f in article_faqs][:3],
        "has_schema_vacuum":   signal.get("has_schema_vacuum", False),
        "aeo_opportunity_score": signal.get("aeo_opportunity_score", 0),

        # Volume
        "est_monthly_searches": volume.get("avg_monthly_searches", 0),
        "volume_range":         volume.get("volume_range", "unknown"),
        "volume_source":        volume.get("source", "proxy"),

        # Competitor context
        "competitor_to_beat": competitor,

        # Snippet strategy — plain language directive for the writer
        "snippet_directive": _build_snippet_directive(
            signal.get("snippet_format", "paragraph"),
            signal.get("recommended_schema", "Article"),
            competitor,
        ),

        # Volume-backed keyword density plan (None when seo_intel ran without volumes)
        "keyword_density_plan": keyword_density_plan,
    }


def _build_snippet_directive(snippet_format: str, schema: str, competitor: dict | None) -> str:
    """Plain-English writing directive derived from snippet format + schema."""
    directives = {
        "numbered-steps": (
            "Open with a one-sentence summary of the process, then a numbered step list. "
            "Each step: one bold verb phrase as the heading, then 2-3 sentences of detail. "
            f"Add {schema} structured data markup."
        ),
        "bulleted-list": (
            "Open with a one-sentence intro. Then a bulleted list — each item bold + 1 sentence. "
            f"Follow with a comparison table if 3+ items share common attributes. "
            f"Add {schema} structured data markup."
        ),
        "definition-paragraph": (
            "Open with a tight definition (1 sentence, ≤25 words, exact query phrase included). "
            "Then expand in structured sections. "
            f"Add {schema} structured data markup."
        ),
        "comparison-table": (
            "Open with a 2-3 sentence summary of the comparison. "
            "Then a formatted comparison table (markdown). Then prose sections per dimension. "
            f"Add {schema} structured data markup."
        ),
        "paragraph": (
            "Open with a direct answer to the query (≤40 words, exact query phrase as H2). "
            f"Then full body. Add {schema} structured data markup."
        ),
    }
    base = directives.get(snippet_format, directives["paragraph"])

    if competitor and competitor.get("sniper_score", 0) >= 60:
        their_snippet = (competitor.get("their_snippet") or "")[:120]
        base += (
            f" The current snippet holder is {competitor.get('domain')} "
            f"(position {competitor.get('position')}). "
        )
        if their_snippet:
            base += f"Their current answer: \"{their_snippet}\". Write a materially better answer."

    return base


def _build_seo_section_for_prompt(article: dict, signal: dict, faqs: list) -> str:
    """
    Build the per-article SEO context block that gets injected into the
    master research prompt so Perplexity knows what depth is required.
    """
    if not signal:
        return ""

    lines = []
    paa = signal.get("paa_questions_to_answer", [])
    if paa:
        lines.append("  Research must answer these PAA questions explicitly:")
        for q in paa[:5]:
            lines.append(f"    - {q}")

    competitor = signal.get("competitor_to_beat")
    if competitor and competitor.get("url"):
        lines.append(
            f"  Benchmark: beat {competitor['domain']} at position {competitor.get('position')} "
            f"(sniper score {competitor.get('sniper_score', 0)}/100). "
            f"Their current snippet: \"{(competitor.get('their_snippet') or '')[:100]}\""
        )

    fmt = signal.get("snippet_format", "")
    schema = signal.get("recommended_schema", "")
    if fmt:
        lines.append(f"  Target snippet format: {fmt} | Schema type: {schema}")

    vol = signal.get("volume", {})
    if vol.get("avg_monthly_searches"):
        lines.append(
            f"  Keyword volume: ~{vol['avg_monthly_searches']:,}/mo "
            f"({vol.get('volume_range', '')}) via {vol.get('source', 'proxy')}"
        )

    return "\n".join(lines)


def _build_priority_research_block(content_brief_signals: list) -> str:
    """
    Surfaces uncovered queries (zero competitor) and schema vacuums as highest-priority
    research targets. Perplexity is told to give these double the research depth.
    """
    uncovered = [
        s for s in content_brief_signals
        if not (s.get("competitor_to_beat") or {}).get("domain")
    ]
    vacuums = [
        s for s in content_brief_signals
        if s.get("has_schema_vacuum")
    ]

    if not uncovered and not vacuums:
        return ""

    lines = [
        "\nHIGHEST PRIORITY RESEARCH TARGETS",
        "(zero or weak competition — first article published wins the SERP position):",
        "For these queries, produce MORE comprehensive research than any other section.",
        "There is no strong competitor to benchmark against — depth and accuracy are the moat.\n",
    ]

    for sig in uncovered[:5]:
        kw = sig.get("primary_keyword", "")
        vol = (sig.get("volume") or {}).get("avg_monthly_searches", 0)
        paa = sig.get("paa_questions_to_answer", [])
        vol_str = f"~{vol:,}/mo" if vol else "unknown volume"
        lines.append(f'UNCOVERED QUERY: "{kw}" ({vol_str})')
        lines.append("  No major competitor ranks for this. First authoritative article = first-page rank.")
        lines.append("  Cover all angles: history, current data, costs, process, common mistakes.")
        if paa:
            lines.append(f"  Must answer: {'; '.join(paa[:4])}")
        lines.append("")

    for sig in vacuums[:3]:
        kw = sig.get("primary_keyword", "")
        schema = sig.get("recommended_schema", "Article")
        lines.append(f'SCHEMA VACUUM: "{kw}"')
        lines.append(f"  No competitor uses {schema} structured data for this query.")
        lines.append("  Research facts in a structured, schema-ready format (Q&A pairs or numbered steps).")
        lines.append("")

    return "\n".join(lines)


# ── Agent ─────────────────────────────────────────────────────────────────────

class ResearchPromptGeneratorAgent(AgentBase):
    NAME = "research_prompt_generator"
    READS_STATE = [StateKeys.CLUSTER_PLAN, StateKeys.FAQ_PLAN]
    WRITES_STATE = [StateKeys.RESEARCH_PROMPT]
    OUTPUT_REQUIRED = ["master_research_prompt", "research_questions"]
    OUTPUT_NON_EMPTY = ["master_research_prompt", "research_questions"]

    def _validate_output(self, output):
        problems = super()._validate_output(output)
        prompt = output.get("master_research_prompt", "") if isinstance(output, dict) else ""
        if isinstance(prompt, str):
            if len(prompt) < 800:
                problems.append(f"master_research_prompt too short ({len(prompt)} chars)")
            if len(prompt) > 12000:
                # Truncate rather than hard-fail — Perplexity rejects prompts >~10k chars
                output["master_research_prompt"] = prompt[:11500] + "\n\n[Research prompt truncated to fit Perplexity's input limit.]"
            if "—" in prompt:
                problems.append("em-dashes detected in research prompt")
        return problems

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        topic = agent_input.get("topic") or state.topic or ""
        cluster_plan = (
            agent_input.get("cluster_plan")
            or state.get(StateKeys.CLUSTER_PLAN, {})
            or {}
        )
        faq_plan = (
            agent_input.get("faq_plan")
            or state.get(StateKeys.FAQ_PLAN, {})
            or {}
        )

        # Intelligence brief is optional — degrades to v6 behaviour if absent
        intelligence_brief = (
            agent_input.get("intelligence_brief")
            or state.get(StateKeys.INTELLIGENCE_BRIEF, {})
            or {}
        )
        content_brief_signals = intelligence_brief.get("content_brief_signals") or []
        volume_source = intelligence_brief.get("volume_source", "proxy")

        keyword_plan        = intelligence_brief.get("keyword_plan") or {}
        group_plans_by_name = {
            g["group_name"]: g
            for g in (keyword_plan.get("groups") or [])
            if isinstance(g, dict) and g.get("group_name")
        }

        seo_enriched = bool(content_brief_signals)
        print(
            f"[{self.NAME}] Building research prompt for: {topic!r} "
            f"({'SEO-enriched' if seo_enriched else 'no intelligence brief'})"
        )

        articles = cluster_plan.get("articles", []) or []
        faqs_by_article = (faq_plan.get("faqs_by_article") or {})

        # ── Match each article to its SEO signals ───────────────────────────
        article_seo_briefs = []
        compact_articles = []

        for article in articles:
            article_faqs = faqs_by_article.get(article.get("db_id"), []) or []
            signal     = _match_article_to_signal(article, content_brief_signals)
            group_plan = group_plans_by_name.get(signal.get("keyword_group", ""))
            seo_brief  = _build_article_seo_brief(article, signal, article_faqs, group_plan)
            article_seo_briefs.append(seo_brief)

            kw = article.get("target_keywords") or {}
            seo_block = _build_seo_section_for_prompt(article, signal, article_faqs)

            compact_articles.append({
                "title":           article.get("title"),
                "type":            article.get("type"),
                "primary_keyword": kw.get("primary", "") if isinstance(kw, dict) else "",
                "outline":         (article.get("outline") or [])[:10],
                "faqs":            [f.get("question", "") for f in article_faqs],
                # SEO block injected only when signals are available
                **({"seo_directives": seo_block} if seo_block else {}),
            })

        # ── Build LLM prompt ────────────────────────────────────────────────
        priority_block = _build_priority_research_block(content_brief_signals)
        seo_preamble = ""
        if seo_enriched:
            top_signals = sorted(
                content_brief_signals, key=lambda s: s.get("priority", 0), reverse=True
            )[:5]
            seo_preamble = f"""
SEO INTELLIGENCE CONTEXT (from SEO Intelligence Engine — volume source: {volume_source}):
Top priority keyword groups by composite score:
{json.dumps([{
    "group": s.get("keyword_group"),
    "primary_keyword": s.get("primary_keyword"),
    "volume_range": s.get("volume", {}).get("volume_range", "?"),
    "recommended_schema": s.get("recommended_schema"),
    "snippet_format": s.get("snippet_format"),
    "aeo_score": s.get("aeo_opportunity_score", 0),
    "priority": s.get("priority", 0),
} for s in top_signals], indent=2)}

The research prompt must ensure Perplexity produces answers in the formats and at the depth
required to win featured snippets and AEO positions for these keyword groups.
"""

        llm_prompt = f"""Build a master Perplexity research prompt for: "{topic}" (Bangalore real estate, current year {current_year()}).

CONTENT CLUSTER ({len(articles)} articles, with FAQs and SEO directives embedded):
{json.dumps(compact_articles, indent=2)[:8000]}
{seo_preamble}
{priority_block}
AUTHORITATIVE SOURCES TO PRIORITISE:
{json.dumps(AUTHORITATIVE_SOURCES[:30])}

The output prompt should produce a research document that, when ingested into our knowledge base,
will allow our writers to draft every article in the cluster with:
  - Every claim cited
  - Every FAQ answered at PAA-winning depth
  - Every number current as of {current_year()}
  - Answers structured to win featured snippets in the specified formats

Build the master research prompt as JSON.
"""

        result = call_llm_json(
            llm_prompt,
            system=SYSTEM_PROMPT.format(
                company_name=getattr(self, "company_name", "AllDoors"),
                year=current_year(),
            ),
            model_role="architect",
            max_tokens=16000,
            cache_namespace=f"{topic}:research_prompt_v7{self._retry_suffix()}",
        )
        self._track_llm(result)

        output = result.get("parsed", {}) or {}
        output.setdefault("estimated_perplexity_queries", 1)
        output.setdefault("estimated_perplexity_cost_usd", 0.30)
        output.setdefault("freshness_requirements", {"default": "last 18 months"})
        output.setdefault("source_priority", AUTHORITATIVE_SOURCES[:15])

        # Strip em-dashes from the prompt text
        rp = output.get("master_research_prompt", "")
        if "—" in rp:
            output["master_research_prompt"] = rp.replace("—", ", ")

        # Attach the per-article SEO briefs for lead_writer
        output["article_seo_briefs"] = article_seo_briefs
        output["seo_enriched"] = seo_enriched
        output["volume_source"] = volume_source

        n_with_signals = sum(1 for b in article_seo_briefs if b.get("competitor_to_beat"))
        n_with_paa     = sum(1 for b in article_seo_briefs if b.get("paa_questions_to_answer"))
        n_with_kdp     = sum(1 for b in article_seo_briefs if b.get("keyword_density_plan"))
        print(
            f"  Articles: {len(articles)} | "
            f"SEO-matched: {sum(1 for b in article_seo_briefs if b.get('est_monthly_searches', 0) > 0)} | "
            f"With competitor target: {n_with_signals} | "
            f"With PAA questions: {n_with_paa} | "
            f"With keyword density plan: {n_with_kdp}"
        )

        return output
