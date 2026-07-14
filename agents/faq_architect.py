"""
agents/faq_architect.py — v5.1 (generates FAQs for ALL articles reliably)
"""

import json
import re
import re as _re_faq
from db.sqlite_ops import get_articles_by_cluster, update_article
from db.pipeline_state import StateKeys, PipelineState
from llm import call_llm_json
from agents.base import AgentBase


def _tighten_faq_answer(answer: str, max_words: int = 30) -> str:
    """
    Mechanical backstop for FAQ answer length -- same pattern as the
    meta-tag length correction: fix in code rather than an LLM round-trip,
    since the fix (cut at a sentence boundary) is deterministic. Prefers
    keeping whole sentences; only hard-cuts mid-sentence if the first
    sentence alone already exceeds the limit.
    """
    if not answer:
        return answer
    words = answer.split()
    if len(words) <= max_words:
        return answer

    sentences = _re_faq.split(r"(?<=[.!?])\s+", answer.strip())
    kept = []
    word_count = 0
    for sentence in sentences:
        sentence_words = len(sentence.split())
        if not kept and sentence_words > max_words:
            # First sentence alone is already over the limit -- stop here
            # so we fall through to the hard-cut path below, rather than
            # appending an oversized sentence unconditionally.
            break
        if word_count + sentence_words > max_words and kept:
            break
        kept.append(sentence)
        word_count += sentence_words
        if word_count >= max_words:
            break

    if kept:
        return " ".join(kept)

    # First sentence alone is already over the limit -- hard-cut it.
    return " ".join(words[:max_words]).rstrip(",;:") + "."


# Stopwords excluded from topical word-overlap checks below, so that
# structural/generic words shared by nearly every question and title in a
# cluster (who/what/where/is/in/near/...) can't by themselves satisfy an
# overlap threshold and produce a false "relevant" match. Equivalent in
# intent to lead_writer._HEADING_STOPWORDS / _heading_words (added in Task
# 3), which does the same filtering for its own "same topic?" check on
# body headings -- kept as a local copy here (rather than imported) so
# this module doesn't reach into another agent module's private constant.
_FAQ_RELEVANCE_STOPWORDS = {
    "the", "a", "an", "is", "are", "in", "near", "of", "to", "for", "and",
    "what", "which", "who", "where", "when", "why", "how", "best", "top",
    "does", "do", "you", "your", "on", "at", "with", "about",
}


def _relevance_words(text: str) -> set:
    """
    Extract meaningful words (non-stopword, length > 2) from text for the
    topical word-overlap checks below. Filtering stopwords first prevents
    generic words -- articles, prepositions, question words -- from
    inflating overlap counts on questions that share no real content with
    the article's actual topic.
    """
    if not text:
        return set()
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _FAQ_RELEVANCE_STOPWORDS and len(w) > 2}


def _relevant_paa_for_article(paa_questions: list, title: str, primary_kw: str) -> list:
    """
    Filter the raw PAA question list (real SERP data from trend_scout) down to
    the ones relevant to this article, via word overlap on title + primary
    keyword -- same matching approach lead_writer already uses for its own
    PAA context block, so results stay consistent between FAQ generation and
    the article body's "questions people search for" section.
    """
    title_words = set(title.lower().split())
    kw_words = set(primary_kw.lower().split()) if primary_kw else set()
    relevant = []
    for q in paa_questions:
        q_text = q if isinstance(q, str) else q.get("question", "")
        if not q_text:
            continue
        q_words = set(q_text.lower().split())
        if len(title_words & q_words) >= 2 or (kw_words and len(kw_words & q_words) >= 2):
            relevant.append(q_text)
    return relevant[:8]


def _format_outline_headings(outline: list) -> str:
    """
    Render an article's planned H2/H3 headings as a short comma-joined
    string for the FAQ prompt, so FAQ generation knows what the body will
    already cover and doesn't invent a question the body already answers.
    """
    if not outline:
        return ""
    headings = []
    for line in outline:
        text = line.strip()
        if text.upper().startswith("H2:") or text.upper().startswith("H3:"):
            text = text.split(":", 1)[1].strip()
        if text:
            headings.append(text)
    return ", ".join(headings)


def _is_faq_relevant_to_article(question: str, title: str, primary_kw: str, outline_headings: str) -> bool:
    """
    Same word-overlap approach as _relevant_paa_for_article, but applied to
    EVERY FAQ (real-PAA-derived and invented alike) as a final gate, and
    with stopword filtering (via _relevance_words) so generic words shared
    by nearly every question and title in the cluster -- "where", "is",
    "in", even the cluster's own place name -- can't inflate the overlap
    count on their own. Real PAA questions are already pre-filtered before
    reaching the LLM, so they'll almost always pass this too -- this exists
    to catch invented questions that drifted onto a sibling article's topic
    (e.g. a restaurant or hospital question landing in a location/pincode
    guide).
    """
    if not question:
        return False
    q_words = _relevance_words(question)
    if not q_words:
        return False
    title_words = _relevance_words(title)
    kw_words = _relevance_words(primary_kw)
    outline_words = _relevance_words(outline_headings)

    if len(title_words & q_words) >= 2:
        return True
    if kw_words and len(kw_words & q_words) >= 2:
        return True
    if outline_words and len(outline_words & q_words) >= 3:
        return True
    return False


FAQ_SYSTEM = """You are an AEO specialist for {company_name}.

You MUST generate 5-8 FAQs for EVERY article listed below. Do NOT skip any article.

Some articles below list "Real PAA" questions — actual "People Also Ask" queries pulled from
live Google SERPs for this topic, meaning proven search demand. When Real PAA questions are
listed for an article, you MUST use them as-is (light rephrasing for grammar/flow only, never
discard or replace them) and only invent additional questions if fewer than 5 real ones are
listed. Invented questions must be genuinely distinct from the real ones, not near-duplicates.

Each FAQ must:
- Be a real question people search for (start with who/what/where/when/why/how)
- Have a direct answer in 1-2 short sentences, 15-25 words maximum -- lead with the
  number or fact that answers the question, no throat-clearing
- Include at least one specific data point where possible
- Target a unique long-tail keyword
- NOT duplicate a topic already listed as something "Body will already cover" for that
  article -- if a topic is already a planned section, don't also make it an FAQ
- NOT belong to a different article's topic (e.g. don't ask about restaurants, hospitals,
  or schools in an article about pincode/location -- that's a different article's job)

CRITICAL: Your response MUST contain an entry for EVERY article_id provided.
If you have 12 articles, you must return 12 keys in faqs_by_article.

Return STRICT JSON only — no markdown, no commentary:
{{
  "faqs_by_article": {{
    "art-xxxxx": [
      {{"question": "...", "answer": "...", "target_keyword": "..."}}
    ]
  }},
  "total_faqs": 72,
  "summary": "..."
}}"""


class FAQArchitectAgent(AgentBase):
    NAME = "faq_architect"
    READS_STATE = [StateKeys.KEYWORD_MAP, StateKeys.CLUSTER_PLAN]
    WRITES_STATE = [StateKeys.FAQ_PLAN]
    OUTPUT_REQUIRED = ["faqs_by_article", "total_faqs"]
    OUTPUT_NON_EMPTY = ["faqs_by_article"]

    def _validate_output(self, output):
        problems = super()._validate_output(output)
        if isinstance(output, dict):
            fba = output.get("faqs_by_article", {})
            expected = output.get("expected_articles", 6)
            # In focused (single-article) runs expected == 1, so min_required == 1.
            # In cluster runs (expected >= 6) min_required stays at 3.
            min_required = max(1, min(3, expected))
            if isinstance(fba, dict) and len(fba) < min_required:
                problems.append(
                    f"Only {len(fba)} articles have FAQs — expected at least {min_required}. "
                    f"LLM likely truncated. Will retry with stronger prompt."
                )
        return problems

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        cluster_id = agent_input.get("cluster_id") or self.cluster_id or state.cluster_id
        topic = agent_input.get("topic") or state.topic or ""

        print(f"[{self.NAME}] Generating FAQs for cluster {cluster_id}")

        kw_map = (
            agent_input.get("keyword_map")
            or state.get(StateKeys.KEYWORD_MAP, {})
            or {}
        )
        kw_groups = kw_map.get("keyword_groups", [])

        cluster_plan = (
            agent_input.get("cluster_plan")
            or state.get(StateKeys.CLUSTER_PLAN, {})
            or {}
        )

        # Get articles from DB
        articles = get_articles_by_cluster(cluster_id) if cluster_id else []
        print(f"  Found {len(articles)} articles in DB")

        if not articles:
            return {"faqs_by_article": {}, "total_faqs": 0, "total_articles": 0, "summary": "No articles found"}

        # Real PAA questions from live SERPs (trend_scout, Layer 1) — proven search
        # demand, not LLM guesses. Matched per article the same way lead_writer
        # matches PAA to article titles for its own SERP-context block.
        trend_data = state.get(StateKeys.TREND_DATA, {}) or {}
        raw_paa = (trend_data.get("raw_data", {}) or {}).get("paa_questions", [])

        # Build article list with IDs prominently displayed
        article_lines = []
        for art in articles:
            outline = json.loads(art.get("outline", "[]") or "[]")
            keywords = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = keywords.get("primary", art["title"]) if isinstance(keywords, dict) else art["title"]
            line = f'  - ID: "{art["id"]}" | Title: "{art["title"]}" | Type: {art["article_type"]} | Primary KW: "{pk}"'
            outline_headings = _format_outline_headings(outline)
            if outline_headings:
                line += f" | Body will already cover: {outline_headings}"
            if raw_paa:
                relevant_paa = _relevant_paa_for_article(raw_paa, art["title"], pk)
                if relevant_paa:
                    line += f" | Real PAA: {json.dumps(relevant_paa)}"
            article_lines.append(line)

        articles_block = "\n".join(article_lines)

        # Retry-aware prompt
        retry_note = ""
        if self._retry_attempt > 1:
            retry_note = f"""

WARNING: YOUR PREVIOUS RESPONSE ONLY HAD FAQs FOR A FEW ARTICLES.
YOU MUST GENERATE FAQs FOR ALL {len(articles)} ARTICLES.
Every article ID listed below MUST appear as a key in faqs_by_article."""

        prompt = f"""Generate 5-8 FAQs for EACH of these {len(articles)} articles about "{topic}".

ARTICLES (you MUST generate FAQs for every single one):
{articles_block}

KEYWORD GROUPS for context:
{json.dumps(kw_groups[:5], indent=2, default=str)[:2000]}
{retry_note}

Return JSON with faqs_by_article containing ALL {len(articles)} article IDs as keys."""

        # Use architect model (Sonnet) for reliability on large structured output
        result = call_llm_json(
            prompt, system=FAQ_SYSTEM.format(company_name=getattr(self, "company_name", "AllDoors")),
            model_role="architect",
            max_tokens=16000,
            cache_namespace=f"{topic}:faq_v2{self._retry_suffix()}",
        )
        self._track_llm(result)

        parsed = result.get("parsed", {})
        faqs_by_article = parsed.get("faqs_by_article", {})

        # Build a lookup so the relevance filter has title/keyword/outline context per article
        articles_by_id = {a["id"]: a for a in articles}

        def _filter_relevant(art_id: str, faqs: list) -> list:
            art = articles_by_id.get(art_id)
            if not art:
                return faqs
            kw = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = kw.get("primary", art["title"]) if isinstance(kw, dict) else art["title"]
            outline_headings = _format_outline_headings(json.loads(art.get("outline", "[]") or "[]"))
            kept = []
            for faq in faqs:
                if not _is_faq_relevant_to_article(faq.get("question", ""), art["title"], pk, outline_headings):
                    print(f"  [faq_architect] Dropping off-topic FAQ for {art_id}: {faq.get('question')!r}")
                    continue
                faq["answer"] = _tighten_faq_answer(faq.get("answer", ""))
                kept.append(faq)
            return kept

        # Persist FAQs on each article in DB
        total_faqs = 0
        for art_id, faqs in faqs_by_article.items():
            if isinstance(faqs, list):
                faqs = _filter_relevant(art_id, faqs)
                faqs_by_article[art_id] = faqs
                total_faqs += len(faqs)
                try:
                    update_article(art_id, faq_json=json.dumps(faqs))
                except Exception as e:
                    print(f"  Warning: Could not save FAQs for {art_id}: {e}")

       # -- Gap-fill: re-prompt for any article with no FAQs ----------
        all_article_ids = {a["id"] for a in articles}
        missing_ids = all_article_ids - set(faqs_by_article.keys())

        if missing_ids:
            print(f"  Gap-fill: {len(missing_ids)} articles still missing FAQs")
            missing_articles = [a for a in articles if a["id"] in missing_ids]

            gap_block = "\n".join([
                f'  - ID: "{a["id"]}" | Title: "{a["title"]}" | Type: {a["article_type"]}'
                for a in missing_articles
            ])

            gap_prompt = f"""You previously missed FAQs for these {len(missing_articles)} articles. Generate 5-8 FAQs for EACH:

{gap_block}

Return JSON with faqs_by_article keyed by these exact IDs.
"""
            gap_result = call_llm_json(
                gap_prompt, system=FAQ_SYSTEM.format(company_name=getattr(self, "company_name", "AllDoors")),
                model_role="architect", max_tokens=12000,
                cache_namespace=f"{topic}:faq_gapfill{self._retry_suffix()}",
            )
            self._track_llm(gap_result)

            gap_parsed = gap_result.get("parsed", {})
            gap_faqs = gap_parsed.get("faqs_by_article", {})
            for art_id, faqs in gap_faqs.items():
                if isinstance(faqs, list) and faqs:
                    faqs = _filter_relevant(art_id, faqs)
                    faqs_by_article[art_id] = faqs
                    total_faqs += len(faqs)
                    try:
                        update_article(art_id, faq_json=json.dumps(faqs))
                    except Exception:
                        pass

        print(f"  Done: {total_faqs} FAQs across {len(faqs_by_article)}/{len(articles)} articles")

        return {
            "faqs_by_article": faqs_by_article,
            "total_faqs": total_faqs,
            "total_articles": len(faqs_by_article),
            "expected_articles": len(articles),
            "coverage_pct": round(100 * len(faqs_by_article) / max(len(articles), 1), 1),
            "summary": parsed.get("summary", f"{total_faqs} FAQs for {len(faqs_by_article)} articles"),
        }