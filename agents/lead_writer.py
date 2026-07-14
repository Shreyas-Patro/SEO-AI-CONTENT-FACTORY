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
from agents.seo_brief import pull_seo_brief, check_semantic_coverage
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

# Absolute ceiling — no article, of any type, may exceed this many words.
# Upstream planners (content_architect, outline_generator) already keep
# word_count_target within tighter per-type bands (spoke/focused 1000-1200,
# hub 1200-1500); this is the last-resort safety net enforced in code, not
# just in the prompt, because "HARD MAXIMUM" instructions alone do not
# reliably stop the model from overshooting.
GLOBAL_HARD_WORD_CAP = 2000
# How far over its target an article may run before we truncate it in code.
_OVERSHOOT_BUFFER = 1.15


def _truncate_to_word_cap(content_with_citations: str, content_clean: str, cap: int):
    """
    Hard-truncate an article to `cap` words, cutting only at paragraph
    boundaries so we never chop a sentence (or a citation tag) in half.

    Truncates content_with_citations and content_clean in lockstep by
    paragraph index so the two persisted versions stay structurally
    consistent (fact_verifier relies on content_with_citations, everything
    else relies on content_clean).
    """
    clean_paras = content_clean.split("\n\n")
    cited_paras = content_with_citations.split("\n\n")

    if len(clean_paras) != len(cited_paras):
        # Citation stripping changed paragraph count (shouldn't normally
        # happen) — fall back to truncating the clean version only.
        words = content_clean.split()
        if len(words) <= cap:
            return content_with_citations, content_clean
        return content_with_citations, " ".join(words[:cap])

    cum_words = 0
    keep = 0
    for i, para in enumerate(clean_paras):
        para_words = len(para.split())
        if cum_words + para_words > cap and keep > 0:
            break
        cum_words += para_words
        keep = i + 1

    return "\n\n".join(cited_paras[:keep]), "\n\n".join(clean_paras[:keep])


_FAQ_HEADING_RE = re.compile(r"^#{1,6}\s*(frequently asked questions|faqs?)\s*$", re.IGNORECASE)


def _split_faq_section(content: str):
    """
    Split article content into (body, faq_section) at the FAQ heading, if
    present. faq_section includes the heading itself. Returns (content, "")
    when no FAQ heading is found.
    """
    if not content:
        return content, ""
    paras = content.split("\n\n")
    for i, para in enumerate(paras):
        stripped = para.strip()
        first_line = stripped.splitlines()[0] if stripped else ""
        if _FAQ_HEADING_RE.match(first_line.strip()):
            return "\n\n".join(paras[:i]).rstrip(), "\n\n".join(paras[i:]).strip()
    return content, ""


def _build_faq_markdown(faqs: list) -> str:
    """
    Render the FAQ section from the structured faqs list (the trusted,
    already-persisted data faq_architect generated) rather than from
    whatever the writer LLM produced inline. This is what lets the FAQ
    section survive word-cap truncation and LLM omission without fail.
    """
    if not faqs:
        return ""
    lines = ["## Frequently Asked Questions"]
    for f in faqs:
        q = (f.get("question") or "").strip()
        a = (f.get("answer") or "").strip()
        if not q or not a:
            continue
        lines.append(f"\n### {q}\n\n{a}")
    return "\n".join(lines) if len(lines) > 1 else ""


_HEADING_STOPWORDS = {
    "the", "a", "an", "is", "are", "in", "near", "of", "to", "for", "and",
    "what", "which", "who", "where", "when", "why", "how", "best", "top",
    "does", "do", "you", "your", "on", "at", "with", "about",
}


def _heading_words(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _HEADING_STOPWORDS and len(w) > 2}


def _drop_faqs_duplicating_body_headings(content_clean: str, faqs: list) -> list:
    """
    faq_architect plans FAQs in Layer 2 before the body exists; lead_writer
    can independently add unplanned question-form H2/H3s while writing the
    body in Layer 3 (AEO rule: "All H2s as questions"). Neither process
    sees the other's final output, so the same question sometimes gets
    answered twice: once as a body section, once as an FAQ entry restating
    it. Drop any FAQ whose question shares most of its meaningful words
    with an existing H2/H3 -- the body already answers it.
    """
    if not faqs:
        return faqs
    headings = re.findall(r"^#{2,3}\s*(.+)$", content_clean, re.MULTILINE)
    heading_word_sets = [_heading_words(h) for h in headings]

    kept = []
    for faq in faqs:
        q_words = _heading_words(faq.get("question", ""))
        if not q_words:
            kept.append(faq)
            continue
        is_dup = any(
            len(q_words & hw) / len(q_words) >= 0.7
            for hw in heading_word_sets if hw
        )
        if is_dup:
            print(f"  [lead_writer] Dropping FAQ duplicating a body heading: {faq.get('question')!r}")
            continue
        kept.append(faq)
    return kept


_TLDR_HEADING_RE = re.compile(r"^[#*\s]*tl;?dr[:\s*]*$", re.IGNORECASE)


def _ensure_tldr(content: str, call_llm_fn, system: str) -> str:
    """
    Guarantee a TL;DR block sits directly under the H1.

    - If a TL;DR heading is already positioned within the first 3
      paragraphs after the H1, leave the article untouched.
    - If a TL;DR heading exists but is positioned elsewhere, cut it out
      and splice it back in directly below the H1 (dedup, don't call the LLM).
    - If no TL;DR heading exists anywhere, ask for just the bullets (cheap —
      passes the existing body as context, not a full regeneration) and
      splice the result below the H1.
    """
    if not content or not content.strip():
        return content

    paras = content.split("\n\n")
    if not paras or not paras[0].strip().startswith("#"):
        return content  # no H1 found — leave alone, nothing safe to anchor to

    h1 = paras[0]

    # Is there already a TL;DR heading, and if so, where?
    tldr_idx = None
    for i, para in enumerate(paras):
        first_line = para.strip().splitlines()[0] if para.strip() else ""
        if _TLDR_HEADING_RE.match(first_line.strip()):
            tldr_idx = i
            break

    if tldr_idx is not None:
        if tldr_idx <= 3:
            return content  # already correctly positioned near the top
        # Misplaced — cut it out and move it directly under the H1.
        # tldr_idx > 3 guarantees index 0 (the H1) is untouched by this slice.
        tldr_block = paras[tldr_idx]
        remaining = paras[:tldr_idx] + paras[tldr_idx + 1:]
        new_paras = [remaining[0], tldr_block] + remaining[1:]
        return "\n\n".join(new_paras)

    # No TL;DR anywhere — generate just the bullets from the existing body
    body_preview = "\n\n".join(paras[1:6])  # enough context, not the whole article
    result = call_llm_fn(
        f"Read this article opening and write a TL;DR summary in 3-5 bullet points. "
        f"Focus only on the key facts and takeaways. Keep it skimmable, no repetition, "
        f"no filler. Return ONLY the bullets, no heading.\n\n{body_preview}",
        system=system, model_role="bulk", max_tokens=400, temperature=0.3, use_cache=False,
    )
    bullets = (result.get("text") or "").strip()
    if not bullets:
        return content  # generation failed — don't block the article on this
    tldr_block = f"**TL;DR**\n{bullets}"
    new_paras = [h1, tldr_block] + paras[1:]
    return "\n\n".join(new_paras)


_KEY_TAKEAWAYS_HEADING_RE = re.compile(r"^[#*\s]*key\s*takeaways[:\s*]*$", re.IGNORECASE)


def _dedupe_tldr_and_key_takeaways(content: str) -> str:
    """
    Runs BEFORE _ensure_tldr. The AEO-triggered instructions (aeo_rule and
    _build_seo_block, both firing when aeo_score >= AEO_SCORE_THRESHOLD)
    separately ask for a '## Key Takeaways' block, while the unconditional
    system prompt separately asks for a '**TL;DR**' block -- both can fire
    on the same generation, producing two back-to-back bullet summaries
    that restate the same facts.

    - Both present: drop the ENTIRE Key Takeaways section (heading plus all
      of its content paragraphs) -- TL;DR already is the summary.
    - Only Key Takeaways present: rename its heading to '**TL;DR**' so
      _ensure_tldr recognizes it and doesn't inject a third block, keeping
      all of the section's content paragraphs intact.
    - Neither, or only TL;DR: no-op.

    A "section" here is the heading paragraph plus every immediately
    following paragraph up to (not including) the next heading paragraph
    or the end of the document -- not just the single paragraph
    immediately under the heading. Markdown headings and their bullet
    lists are usually split into separate paragraphs by blank lines, so
    treating only the heading paragraph as "the section" would strip the
    label but leave the duplicate bullet content orphaned in the article.
    """
    if not content or "key takeaways" not in content.lower():
        return content

    paras = content.split("\n\n")
    has_tldr = any(
        _TLDR_HEADING_RE.match(p.strip().splitlines()[0].strip())
        for p in paras if p.strip()
    )

    def _is_heading(para: str) -> bool:
        stripped = para.strip()
        if not stripped:
            return False
        first_line = stripped.splitlines()[0].strip()
        if first_line.startswith("#"):
            return True  # markdown ATX heading (H1/H2/H3...)
        # Bold-style pseudo-headings (e.g. "**TL;DR**") only count as a
        # heading boundary if they actually match a recognized heading
        # pattern -- NOT any paragraph that merely happens to start with
        # bold text (e.g. "**Note:** ..."), which would otherwise cause
        # the section scan to stop early and leave trailing bullet
        # content un-dropped/un-carried-over.
        return bool(
            _TLDR_HEADING_RE.match(first_line) or _KEY_TAKEAWAYS_HEADING_RE.match(first_line)
        )

    result = []
    renamed = False
    i = 0
    n = len(paras)
    while i < n:
        para = paras[i]
        stripped = para.strip()
        first_line = stripped.splitlines()[0] if stripped else ""
        if _KEY_TAKEAWAYS_HEADING_RE.match(first_line.strip()):
            # Collect the full section: this heading paragraph plus every
            # subsequent paragraph up to (not including) the next heading.
            section = [para]
            j = i + 1
            while j < n and not _is_heading(paras[j]):
                section.append(paras[j])
                j += 1

            if has_tldr:
                pass  # drop the whole section -- TL;DR already covers this
            elif not renamed:
                heading_stripped = section[0].strip()
                rest_of_heading_para = "\n".join(heading_stripped.splitlines()[1:])
                renamed_first = (
                    f"**TL;DR**\n{rest_of_heading_para}" if rest_of_heading_para else "**TL;DR**"
                )
                result.append(renamed_first)
                result.extend(section[1:])
                renamed = True
            else:
                # Already renamed one Key Takeaways section -- treat any
                # further occurrences as duplicates and drop them too.
                pass

            i = j
            continue

        result.append(para)
        i += 1

    return "\n\n".join(result)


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
        word_target = article_spec.get("word_count_target", 1200) if article_spec else 1200
        word_target = min(int(word_target), GLOBAL_HARD_WORD_CAP)

        keywords = json.loads(article.get("target_keywords", "{}") or "{}")
        primary_kw = (
            keywords.get("primary", article["title"])
            if isinstance(keywords, dict)
            else article["title"]
        )
        outline = json.loads(article.get("outline", "[]") or "[]")

        # -- Pull SEO brief for this article (from research_prompt_generator v7) --
        seo_brief = pull_seo_brief(state, article_id)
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
            f"The TL;DR block required above IS the key-takeaways summary — do not add a second, "
            f"separate 'Key Takeaways' section. Keep the TL;DR to 4-6 bullets, each ≤20 words. "
            f"All H2s as questions. ≥10 FAQs with 1-2 sentence, ≤25-word direct answers. "
            f"Google AI Overview clips the most direct paragraph — make every answer clip-worthy."
            if aeo_score >= AEO_SCORE_THRESHOLD
            else "11. AEO-friendly: include question H2s. The opening paragraph (2-4 sentences) must be a "
                 "complete, standalone answer to the title's question, written so it could be lifted "
                 "directly into a search snippet — this applies regardless of AEO score."
        )

        prompt = f"""Write a complete article for {getattr(self, 'company_name', 'AllDoors')} in British Indian English.

ARTICLE SPEC:
- Title: {article['title']}
- Slug: /{article['slug']}
- Type: {article['article_type']}
- Word Count: {word_target} words target — HARD MAXIMUM {word_target} words. Stop at this limit.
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
1. Target {word_target} words. HARD MAXIMUM: {word_target} words — stop immediately when you reach this limit. Do NOT pad, repeat, or add filler.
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

        # Scale generation headroom to the target instead of a flat 12000 tokens
        # (~9000 words) — that much headroom is exactly how hub/spoke articles
        # ended up 2-3x over target. ~3 tokens/word covers markdown, citation
        # tags, and FAQ overhead with room for the _OVERSHOOT_BUFFER below.
        gen_cap = min(GLOBAL_HARD_WORD_CAP, int(word_target * _OVERSHOOT_BUFFER))
        max_gen_tokens = min(6000, max(3000, int(gen_cap * 3)))

        result = call_llm(
        prompt, system=system, model_role="writer",
        max_tokens=max_gen_tokens, temperature=0.3, use_cache=False,
        cache_system=True,  # brand_voice + writer prompt = ~5k tokens, cache it
)
        self._track_llm(result)
        content = result["text"]

        # -- Post-processing --
        content = _strip_em_dashes(content)
        content = _enforce_british_indian_english(content)
        content = _dedupe_tldr_and_key_takeaways(content)
        content = _ensure_tldr(content, call_llm, system=system)

        word_count = len(content.split())

        # -- Auto-extend: fires only when article is genuinely truncated --
        # 55% threshold means a 1500-word target needs <825 words to trigger.
        # The extension prompt only adds missing outline sections, not filler.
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

        # -- Split off the FAQ section before capping the body --
        # The writer puts FAQs last, so capping the *whole* article by word
        # count truncates the tail first — silently deleting the FAQ section
        # on any article that ran long. Cap only the body, then always
        # reattach a FAQ section rebuilt from the trusted faq_json data
        # (below) so FAQs are never lost to truncation or LLM omission.
        body_with_citations, _ = _split_faq_section(content_with_citations)
        body_clean, _ = _split_faq_section(content_clean)
        body_word_count = len(body_clean.split())

        # -- Drop FAQs that just restate a body section, before they count
        # toward the FAQ word budget below --
        faqs = _drop_faqs_duplicating_body_headings(body_clean, faqs)

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        # Bug fixed here: FAQ is reattached AFTER this cap check (below), so
        # the cap must reserve room for it now, or the final total blows past
        # GLOBAL_HARD_WORD_CAP even though the body alone looked fine.
        faq_md_preview = _build_faq_markdown(faqs)
        faq_word_count = len(faq_md_preview.split()) if faq_md_preview else 0
        hard_cap = min(int(word_target * _OVERSHOOT_BUFFER), GLOBAL_HARD_WORD_CAP) - faq_word_count
        hard_cap = max(hard_cap, 300)  # never eliminate the body even if FAQ alone is huge
        if body_word_count > hard_cap:
            print(f"  Hard cap: {body_word_count} body words > {hard_cap} "
                  f"(target {word_target}, reserving {faq_word_count} for FAQ) — truncating body")
            body_with_citations, body_clean = _truncate_to_word_cap(
                body_with_citations, body_clean, hard_cap
            )
            body_word_count = len(body_clean.split())
            print(f"  Truncated body to {body_word_count} words")

        # -- Reattach FAQs unconditionally, from faq_json, not the LLM's prose --
        faq_md = _build_faq_markdown(faqs)
        if faq_md:
            content_clean = body_clean.rstrip() + "\n\n" + faq_md
            content_with_citations = body_with_citations.rstrip() + "\n\n" + faq_md
        else:
            content_clean = body_clean
            content_with_citations = body_with_citations
        clean_word_count = len(content_clean.split())
        if clean_word_count > GLOBAL_HARD_WORD_CAP * 1.1:
            print(f"  [lead_writer] WARNING: final word count {clean_word_count} exceeds "
                  f"{GLOBAL_HARD_WORD_CAP} cap by >10% after FAQ reattachment — "
                  f"hard_cap math regression, check FAQ length")

        # -- Semantic coverage (logging only — no forced gap fill) --
        semantic = check_semantic_coverage(content_clean, keywords)
        sem_coverage = semantic["coverage_pct"]
        missing_terms = semantic["missing_terms"]
        print(f"  Semantic coverage: {sem_coverage}% ({semantic['total_expected']} terms, "
              f"{len(missing_terms)} missing: {missing_terms[:5]})")

        # -- Persist BOTH versions --
        update_article(
            article_id,
            content_md=content_clean,                       # clean, for everyone else
            content_md_with_citations=content_with_citations,  # audit trail, for fact_verifier
            word_count=clean_word_count,
            faq_json=json.dumps(faqs),                       # keep in sync with what's rendered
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
            lines.append("- TL;DR IS THE TAKEAWAYS BLOCK: the TL;DR you write below the H1 (4-6 bullets,")
            lines.append("  each ≤20 words) already serves this purpose. Do NOT add a second, separate")
            lines.append("  'Key Takeaways' section restating the same facts.")
            lines.append("- QUESTION-FORMAT H2s: Every H2 heading must be phrased as a question")
            lines.append("  (e.g. '## What is the average rent in Whitefield?').")
            lines.append("- FAQ SECTION: At least 10 FAQ pairs under '## Frequently Asked Questions'.")
            lines.append("  Each answer must be 1-2 sentences, ≤25 words, and answer the question directly in sentence 1.")
            lines.append("- Direct answers beat context. Write each answer as if Google will clip just")
            lines.append("  that paragraph for an AI Overview snippet.")

        return "\n".join(lines)

    def _build_keyword_frequency_block(self, target_keywords: dict, seo_brief: dict, word_target: int) -> str:
        """
        Emit keyword placement guidance — position-based, not count-based.

        Volume informs which positions the primary keyword should occupy.
        Secondary and LSI keywords are listed for awareness only; the writer
        uses them when they fit naturally, never to hit a quota.
        """
        kdp = (seo_brief or {}).get("keyword_density_plan") if seo_brief else None

        if kdp and kdp.get("primary_keyword"):
            primary_kw = kdp["primary_keyword"]
            vol = kdp.get("primary_volume", 0)
            vol_str = f"{vol:,}/mo" if vol else ""

            # Volume determines how prominent the primary keyword placement is,
            # not how many times it repeats.
            if vol > 10_000:
                h2_guidance = "the title (implied), opening paragraph, 2 H2 headings, and conclusion"
            elif vol > 2_000:
                h2_guidance = "the title (implied), opening paragraph, 1 H2 heading, and conclusion"
            else:
                h2_guidance = "the title (implied), opening paragraph, and conclusion"

            lines = ["KEYWORD PLACEMENT GUIDANCE:"]
            lines.append(
                f'Primary keyword: "{primary_kw}"{f" ({vol_str})" if vol_str else ""}'
            )
            lines.append(f"  → Place naturally in: {h2_guidance}")
            lines.append(
                "  → Everywhere else: only use it if the sentence genuinely calls for it. "
                "Never repeat it just to increase density."
            )

            secondary_kws = kdp.get("secondary_keywords") or []
            if secondary_kws:
                lines.append(
                    "Secondary keywords — include each at least once where it fits the content:"
                )
                for kw_obj in secondary_kws[:5]:
                    kw = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    v  = kw_obj.get("volume", 0) if isinstance(kw_obj, dict) else 0
                    lines.append(f'  "{kw}"{f" ({v:,}/mo)" if v else ""}')

            long_tail_kws = kdp.get("long_tail_keywords") or []
            if long_tail_kws:
                lines.append(
                    "Supporting / LSI terms — weave in naturally when the topic comes up. "
                    "No minimum. Skip any that would feel forced:"
                )
                for kw_obj in long_tail_kws[:5]:
                    kw = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    lines.append(f'  "{kw}"')

            lines.append(
                "IMPORTANT: Do not add sentences, extend sections, or change the article "
                "structure to fit a keyword. If a keyword does not appear naturally in a "
                "section, leave it out. Reader clarity always comes first."
            )
            return "\n".join(lines)

        # -- Fallback: no SEO brief / kdp available ---------------------------
        if not target_keywords or not isinstance(target_keywords, dict):
            return ""

        primary_kw    = target_keywords.get("primary", "")
        secondary_kws = target_keywords.get("secondary", []) or []
        lsi_kws       = target_keywords.get("lsi", target_keywords.get("supporting", [])) or []

        if not primary_kw:
            return ""

        lines = ["KEYWORD PLACEMENT GUIDANCE:"]
        lines.append(f'Primary keyword: "{primary_kw}"')
        lines.append("  → Place in: opening paragraph, 1 H2 heading, conclusion")
        lines.append("  → Elsewhere: only when the sentence genuinely calls for it")
        if secondary_kws:
            lines.append("Secondary keywords — include each at least once where it fits naturally:")
            for kw in secondary_kws[:4]:
                lines.append(f'  "{kw}"')
        if lsi_kws:
            lines.append("Supporting terms — use only where contextually relevant:")
            for kw in lsi_kws[:4]:
                lines.append(f'  "{kw}"')
        lines.append(
            "IMPORTANT: Do not add or extend content to fit a keyword. "
            "Reader clarity always comes first."
        )
        return "\n".join(lines)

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