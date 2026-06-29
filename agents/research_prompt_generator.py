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
import re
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


# -- Head-term extraction from question keywords -------------------------------

_QUESTION_PREFIXES = (
    "what is ", "what are ", "what does ", "what do ", "what was ",
    "how to ", "how does ", "how do ", "how is ", "how are ", "how much ",
    "why is ", "why are ", "why does ", "why do ",
    "who is ", "who are ", "who owns ", "who founded ", "who built ",
    "when is ", "when are ", "when does ", "when was ",
    "where is ", "where are ", "where to ",
    "which is ", "which are ",
    "can i ", "can you ", "should i ", "should you ",
    "is it ", "is there ", "are there ", "will it ",
    "define ", "meaning of ", "difference between ",
)


def _extract_head_term(keyword: str) -> str | None:
    """
    For a question keyword like 'what is sale deed?' return the head term 'sale deed'.
    Returns None for non-question keywords.
    """
    kw = keyword.lower().strip().rstrip("?").strip()
    for prefix in _QUESTION_PREFIXES:
        if kw.startswith(prefix):
            head = kw[len(prefix):].strip()
            if len(head) > 2:
                return head
    return None


# -- SEO signal matching -------------------------------------------------------

_STOPWORDS = {
    "in", "of", "the", "a", "an", "to", "for", "and", "or",
    "how", "what", "is", "are", "does", "do", "can", "i", "will",
    "be", "on", "at", "by", "from", "with", "it", "guide", "complete",
}


def _topic_universal_words(vols_lower: dict) -> set:
    """Words that appear in > 40% of keyword dict keys — topic/location words that
    shouldn't drive word-overlap matching (e.g. 'varthur', 'bangalore' in a Varthur cluster)."""
    from collections import Counter
    n = len(vols_lower)
    if n < 5:
        return set()
    freq: Counter = Counter()
    for kw in vols_lower:
        for w in {w for w in kw.split() if len(w) > 3 and w not in _STOPWORDS}:
            freq[w] += 1
    return {w for w, c in freq.items() if c / n > 0.40}


def _best_volume_match(keyword: str, vols_lower: dict) -> tuple[str, dict]:
    """
    Primary volume lookup: exact → n-gram sub-phrase → word-overlap.
    Overlap uses Jaccard > 0.30 on CONTENT words only (topic-universal words like
    location names that appear in > 40% of keywords are excluded from the Jaccard calc
    to prevent false matches across unrelated articles in the same topic cluster).
    Returns the first match with non-zero volume, falling back to exact (possibly 0).
    """
    kw_clean = keyword.lower().strip().rstrip("?").strip()
    exact = vols_lower.get(kw_clean) or {}
    if exact.get("avg_monthly_searches", 0):
        return kw_clean, exact

    words = [w for w in kw_clean.split() if len(w) > 2]
    best_kw, best_data, best_vol = kw_clean, exact, 0

    for length in range(min(len(words), 5), 1, -1):
        for start in range(len(words) - length + 1):
            phrase = " ".join(words[start:start + length])
            if phrase == kw_clean:
                continue
            d = vols_lower.get(phrase)
            if d:
                v = d.get("avg_monthly_searches", 0)
                if v > best_vol:
                    best_kw, best_data, best_vol = phrase, d, v

    if best_vol > 0:
        return best_kw, best_data

    # Word-overlap: exclude topic-universal words (e.g. the location name) from Jaccard.
    # Also require ≥ 2 content words — a single word is too ambiguous to drive matching.
    universal = _topic_universal_words(vols_lower)
    kw_words = {w for w in words if len(w) > 3 and w not in _STOPWORDS and w not in universal}
    if len(kw_words) >= 2:
        for kp_kw, kp_data in vols_lower.items():
            v = kp_data.get("avg_monthly_searches", 0)
            if v <= best_vol:
                continue
            kp_words = {w for w in kp_kw.split() if len(w) > 3 and w not in _STOPWORDS and w not in universal}
            if not kp_words:
                continue
            overlap = kw_words & kp_words
            if not overlap:
                continue
            jaccard = len(overlap) / len(kw_words | kp_words)
            if jaccard > 0.30:
                best_kw, best_data, best_vol = kp_kw, kp_data, v

    return best_kw, (best_data if best_vol > 0 else exact)


def _best_subphrase_volume(keyword: str, vols_lower: dict) -> tuple[str | None, int]:
    """
    Find the HIGHEST-VOLUME n-gram sub-phrase of `keyword`, skipping the exact keyword.
    N-gram only (no word-overlap) — we want a phrase literally contained in the keyword.
    E.g. 'sale deed documents required' → 'sale deed' (14,800/mo).
    Returns (phrase, volume) or (None, 0).
    """
    kw_clean = keyword.lower().strip().rstrip("?").strip()
    words = [w for w in kw_clean.split() if len(w) > 2]
    best_kw, best_vol = None, 0

    for length in range(min(len(words), 5), 1, -1):
        for start in range(len(words) - length + 1):
            phrase = " ".join(words[start:start + length])
            if phrase == kw_clean:
                continue
            d = vols_lower.get(phrase)
            if d:
                v = d.get("avg_monthly_searches", 0)
                if v > best_vol:
                    best_kw, best_vol = phrase, v

    return (best_kw, best_vol) if best_vol > 0 else (None, 0)


def _keyword_overlap(text_a: str, text_b: str) -> int:
    """Count meaningful shared alphanumeric words between two strings."""
    def words(t):
        tokens = re.findall(r'[a-z0-9]+', t.lower())
        return {w for w in tokens if w not in _STOPWORDS and len(w) > 1}
    return len(words(text_a) & words(text_b))


def _article_compare_text(article: dict) -> str:
    kw_field = article.get("target_keywords")
    if isinstance(kw_field, dict):
        article_kw = kw_field.get("primary", "")
    elif isinstance(kw_field, str):
        article_kw = kw_field
    else:
        article_kw = ""
    return f"{article.get('title', '')} {article_kw}"


def _match_articles_to_signals(articles: list, content_brief_signals: list) -> list:
    """
    Match each article to its best content_brief_signal using exclusive assignment —
    each signal can only be claimed by one article.

    Pass 1: exact match on primary_keyword (article target_keywords.primary == signal primary_keyword).
    Pass 2: greedy score-based matching for remaining articles (highest score first).

    Returns a list of signals parallel to `articles` (empty dict when no match found).
    """
    results = [{}] * len(articles)
    claimed = set()  # indices into content_brief_signals that are already claimed

    # Pass 1 — exact primary keyword match (case-insensitive)
    for i, article in enumerate(articles):
        kw_field = article.get("target_keywords")
        if isinstance(kw_field, dict):
            primary = kw_field.get("primary", "").lower().strip()
        elif isinstance(kw_field, str):
            primary = kw_field.lower().strip()
        else:
            primary = ""

        if not primary:
            continue

        for j, signal in enumerate(content_brief_signals):
            if j in claimed or not isinstance(signal, dict):
                continue
            if signal.get("primary_keyword", "").lower().strip() == primary:
                results[i] = signal
                claimed.add(j)
                break

    # Pass 2 — score-based greedy exclusive matching for unmatched articles
    unmatched_indices = [i for i, r in enumerate(results) if not r]
    if unmatched_indices:
        scored = []
        for i in unmatched_indices:
            compare_text = _article_compare_text(articles[i])
            for j, signal in enumerate(content_brief_signals):
                if j in claimed or not isinstance(signal, dict):
                    continue
                sig_text = f"{signal.get('primary_keyword', '')} {signal.get('keyword_group', '')}"
                score = _keyword_overlap(compare_text, sig_text)
                if score >= 1:
                    scored.append((score, i, j, signal))

        scored.sort(key=lambda x: x[0], reverse=True)
        article_claimed = set()
        for score, i, j, signal in scored:
            if i in article_claimed or j in claimed:
                continue
            results[i] = signal
            claimed.add(j)
            article_claimed.add(i)

    return results


def _match_article_to_signal(article: dict, content_brief_signals: list) -> dict:
    """Single-article signal match (non-exclusive). Kept for compatibility."""
    compare_text = _article_compare_text(article)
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


def _build_long_tail_kws(group_plan: dict | None, vols_lower: dict) -> list:
    """Return long-tail keyword dicts from the matched keyword-group plan.

    group_plan.long_tail_keywords already carry SerpAPI volumes; we also
    overlay any fresher GKP volumes from vols_lower if available.
    """
    if not group_plan:
        return []
    raw = group_plan.get("long_tail_keywords") or []
    result = []
    for lt in raw[:6]:
        if isinstance(lt, dict):
            kw_name = lt.get("keyword", "")
            gp_vol  = lt.get("volume", 0)
        else:
            kw_name = str(lt)
            gp_vol  = 0
        if not kw_name:
            continue
        kv_entry = vols_lower.get(kw_name.lower()) or {}
        volume   = kv_entry.get("avg_monthly_searches", 0) or gp_vol
        result.append({
            "keyword":      kw_name,
            "volume":       volume,
            "volume_range": kv_entry.get("volume_range") or lt.get("volume_range", "") if isinstance(lt, dict) else kv_entry.get("volume_range", ""),
            "competition":  kv_entry.get("competition") or lt.get("competition", "") if isinstance(lt, dict) else kv_entry.get("competition", ""),
        })
    return result


def _build_article_seo_brief(
    article: dict,
    signal: dict,
    article_faqs: list,
    group_plan: dict | None = None,
    keyword_volumes: dict | None = None,
) -> dict:
    """
    Assemble the per-article SEO brief that lead_writer will receive.

    The article's own target_keywords (set by content_architect) are the SOURCE
    OF TRUTH for what query this article targets. The matched SEO signal only
    contributes tactical intelligence: PAA questions, competitor to beat, schema
    type, snippet format, AEO score. It never overrides the article's keywords.
    """
    # -- Article's own keywords — never overridden by the signal -------------
    kw_field = article.get("target_keywords")
    if isinstance(kw_field, dict):
        article_primary   = kw_field.get("primary", "") or article.get("title", "")
        article_secondary = kw_field.get("secondary", []) or []
    elif isinstance(kw_field, str):
        article_primary   = kw_field or article.get("title", "")
        article_secondary = []
    else:
        article_primary   = article.get("title", "")
        article_secondary = []

    # -- Volume lookup ---------------------------------------------------------
    # Exact match first; if 0-volume, sub-phrase + overlap fallback finds the
    # best related keyword (e.g. 'varthur house rent' → 'varthur house for rent')
    _vols_lower = {k.lower(): v for k, v in (keyword_volumes or {}).items()}
    exact_vol_data = _vols_lower.get(article_primary.lower()) or {}
    avg_vol = exact_vol_data.get("avg_monthly_searches", 0)
    if not avg_vol:
        # Try signal volume as second source (may have been matched via overlap)
        avg_vol = (signal.get("volume") or {}).get("avg_monthly_searches", 0)
    vol_data = exact_vol_data or signal.get("volume", {}) or {}

    # -- Head-term detection ---------------------------------------------------
    # 1. Question keywords: strip prefix → "what is sale deed?" → "sale deed"
    head_term = _extract_head_term(article_primary)
    head_vol_data = _vols_lower.get((head_term or "").lower(), {}) if head_term else {}
    head_vol = head_vol_data.get("avg_monthly_searches", 0)

    # 2. Non-question / 0-volume primary: find best matching keyword via sub-phrase
    #    or overlap scan. This captures the cluster head term for TCV
    #    (e.g. 'sale deed documents required' also ranks for 'sale deed' 14.8K).
    _best_kw, _best_data = _best_volume_match(article_primary, _vols_lower)
    _best_vol = _best_data.get("avg_monthly_searches", 0)
    if _best_vol > 0 and _best_kw.lower() != article_primary.lower():
        if not head_term:
            # Non-question keyword: show the best match as head term in UI
            head_term     = _best_kw
            head_vol_data = _best_data
            head_vol      = _best_vol
        elif _best_vol > head_vol and _best_kw.lower() != (head_term or "").lower():
            # Question keyword but best sub-phrase is higher — keep both, pick bigger
            # The question head_term stays for display; _best_kw adds to TCV separately
            pass  # handled below in TCV computation

    # Density calibration: use the larger of primary or question-extracted head term.
    # Sub-phrase matches (non-question) are NOT used for density — they're a different query.
    _q_head_vol = head_vol if _extract_head_term(article_primary) else 0
    effective_vol = max(avg_vol, _q_head_vol) if _q_head_vol else max(avg_vol, 0)

    competitor = signal.get("competitor_to_beat")

    # -- Keyword density plan — uses article's primary keyword ----------------
    DENSITY_BASIS = 1_200
    per_1000 = effective_vol / 1_000 if effective_vol else 2.0
    p_count  = max(2, min(6, round(per_1000 * DENSITY_BASIS / 1000)))

    if group_plan and group_plan.get("density_targets"):
        # Use density targets from group_plan (volume-calibrated by seo_intel)
        # but keep the article's own keyword
        dt = group_plan.get("density_targets") or {}
        p_count = (dt.get("primary") or {}).get("target_count", p_count)
    else:
        dt = {
            "primary":   {"target_count": p_count, "per_1000_words": round(per_1000, 2)},
            "secondary": {"target_count": max(1, p_count - 1)},
            "lsi":       {"target_count": max(1, p_count // 3)},
        }

    # Secondary keywords: head term goes first (highest priority) if it exists
    secondary_kws = [
        {"keyword": kw, "volume": (_vols_lower.get(kw.lower()) or {}).get("avg_monthly_searches", 0)}
        for kw in article_secondary[:5]
    ]
    if head_term:
        # Insert head term at the top unless already present
        already_present = any(
            s.get("keyword", "").lower() == head_term.lower()
            for s in secondary_kws
        )
        if not already_present:
            secondary_kws.insert(0, {
                "keyword":    head_term,
                "volume":     head_vol,
                "is_head_term": True,
            })

    vol_justification = f"{avg_vol:,}/mo" if avg_vol else "unknown volume"
    if head_term and head_vol:
        vol_justification += f" | head term '{head_term}': {head_vol:,}/mo"
    elif head_term:
        vol_justification += f" | head term '{head_term}' (volume not in index)"

    long_tail_kws = _build_long_tail_kws(group_plan, _vols_lower)

    # Total capturable volume: every unique keyword this article realistically ranks for
    _seen_tcv = {article_primary.lower()}
    total_capturable_vol = avg_vol
    if head_term:
        _seen_tcv.add(head_term.lower())
        total_capturable_vol += head_vol
    # Sub-phrase / cluster head term from _best_volume_match (when primary had 0 volume)
    if _best_vol > 0 and _best_kw.lower() not in _seen_tcv:
        _seen_tcv.add(_best_kw.lower())
        total_capturable_vol += _best_vol
    # ALWAYS check for high-volume sub-phrase even when primary has its own volume.
    # E.g. "sale deed documents required" (90/mo) → "sale deed" (14,800/mo) adds to TCV.
    _sub_phrase, _sub_vol = _best_subphrase_volume(article_primary, _vols_lower)
    if _sub_phrase and _sub_phrase.lower() not in _seen_tcv and _sub_vol > 0:
        _seen_tcv.add(_sub_phrase.lower())
        total_capturable_vol += _sub_vol
    for _skw in secondary_kws:
        _sk = (_skw.get("keyword", "") if isinstance(_skw, dict) else str(_skw)).lower()
        if _sk and _sk not in _seen_tcv:
            _seen_tcv.add(_sk)
            total_capturable_vol += (_skw.get("volume", 0) if isinstance(_skw, dict) else 0)
    for _lt in long_tail_kws:
        _ltk = (_lt.get("keyword", "") if isinstance(_lt, dict) else str(_lt)).lower()
        if _ltk and _ltk not in _seen_tcv:
            _seen_tcv.add(_ltk)
            total_capturable_vol += (_lt.get("volume", 0) if isinstance(_lt, dict) else 0)

    keyword_density_plan = {
        "primary_keyword":         article_primary,
        "primary_volume":          avg_vol,
        "head_term":               head_term,
        "head_term_volume":        head_vol,
        "effective_volume":        effective_vol,
        "total_capturable_volume": total_capturable_vol,
        "primary_target_count":    p_count,
        "secondary_keywords":      secondary_kws,
        "long_tail_keywords":      long_tail_kws,
        "density_targets":         dt,
        "primary_justification":   vol_justification if (avg_vol or head_vol) else "Volume data unavailable",
    }

    return {
        # Article identity
        "article_id":   article.get("db_id"),
        "title":        article.get("title", ""),
        "article_type": article.get("type", "spoke"),

        # Keywords — always from the article, never from the signal
        "primary_keyword":     article_primary,
        "supporting_keywords": article_secondary,

        # Tactical intelligence from the matched signal
        "recommended_schema":  signal.get("recommended_schema", "Article"),
        "snippet_format":      signal.get("snippet_format", "paragraph"),
        "paa_questions_to_answer": signal.get("paa_questions_to_answer", [])
                                   + [f.get("question", "") for f in article_faqs][:3],
        "paa_volumes": {
            q: (_vols_lower.get(q.lower()) or {}).get("avg_monthly_searches", 0)
            for q in (signal.get("paa_questions_to_answer", []) + [f.get("question", "") for f in article_faqs][:3])
            if q
        },
        "has_schema_vacuum":     signal.get("has_schema_vacuum", False),
        "aeo_opportunity_score": signal.get("aeo_opportunity_score", 0),

        # Volume — looked up directly for the article's own primary keyword
        "est_monthly_searches":      effective_vol,
        "total_capturable_volume":   total_capturable_vol,
        "volume_range":              vol_data.get("volume_range", "unknown"),
        "volume_source":             vol_data.get("source", "proxy"),

        # Competitor context
        "competitor_to_beat": competitor,
        "snippet_directive": _build_snippet_directive(
            signal.get("snippet_format", "paragraph"),
            signal.get("recommended_schema", "Article"),
            competitor,
        ),

        # Density plan always built — never None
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


# -- Agent ---------------------------------------------------------------------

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
        volume_source  = intelligence_brief.get("volume_source", "proxy")
        keyword_volumes = intelligence_brief.get("keyword_volumes") or {}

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

        # -- Match each article to its SEO signals (exclusive assignment) ---
        article_seo_briefs = []
        compact_articles = []

        signal_matches = _match_articles_to_signals(articles, content_brief_signals)

        for article, signal in zip(articles, signal_matches):
            article_faqs = faqs_by_article.get(article.get("db_id"), []) or []
            group_plan = group_plans_by_name.get(signal.get("keyword_group", ""))
            seo_brief  = _build_article_seo_brief(
                article, signal, article_faqs, group_plan, keyword_volumes
            )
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

        # -- Build LLM prompt ------------------------------------------------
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

        # -- Fetch volumes for head terms + secondary keywords ---------------
        # Head terms and secondary keywords are not fetched by seo_intelligence_engine
        # (which only fetches signal keywords), so we batch-fetch them here.
        _vols_lower_now = {k.lower(): v for k, v in keyword_volumes.items()}
        extra_to_fetch = []
        for b in article_seo_briefs:
            kdp = b.get("keyword_density_plan") or {}
            # Head term (e.g. "sale deed" from "what is sale deed?")
            ht = kdp.get("head_term")
            if ht and not _vols_lower_now.get(ht.lower(), {}).get("avg_monthly_searches"):
                extra_to_fetch.append(ht)
            # Secondary keywords with no volume yet
            for skw in kdp.get("secondary_keywords") or []:
                kw_name = skw.get("keyword", "") if isinstance(skw, dict) else str(skw)
                if kw_name and not _vols_lower_now.get(kw_name.lower(), {}).get("avg_monthly_searches"):
                    extra_to_fetch.append(kw_name)
            # Long-tail keywords with no volume yet
            for lt in kdp.get("long_tail_keywords") or []:
                kw_name = lt.get("keyword", "") if isinstance(lt, dict) else str(lt)
                if kw_name and not _vols_lower_now.get(kw_name.lower(), {}).get("avg_monthly_searches"):
                    extra_to_fetch.append(kw_name)
            # PAA questions — question keywords that also carry search volume
            for q in b.get("paa_questions_to_answer") or []:
                if q and not _vols_lower_now.get(q.lower(), {}).get("avg_monthly_searches"):
                    extra_to_fetch.append(q)

        # Deduplicate while preserving order
        seen: set = set()
        unique_extra = [k for k in extra_to_fetch if not (k.lower() in seen or seen.add(k.lower()))]

        if unique_extra:
            try:
                from agents.seo_intelligence_engine import (
                    _call_keyword_planner_historical, _get_volumes_via_serpapi, _get_serpapi_key,
                )
                extra_volumes, _gkp_err = _call_keyword_planner_historical(unique_extra)
                extra_volumes = extra_volumes or {}
                # Always try SerpAPI for keywords GKP missed
                missing = [k for k in unique_extra if not any(r.lower() == k.lower() for r in extra_volumes)]
                if missing:
                    serpapi_key = _get_serpapi_key()
                    if serpapi_key:
                        serp_vols = _get_volumes_via_serpapi(missing, serpapi_key) or {}
                        extra_volumes.update(serp_vols)
                from agents.seo_intelligence_engine import fill_missing_with_placeholders
                fill_missing_with_placeholders(unique_extra, extra_volumes)
                keyword_volumes.update(extra_volumes)
                _vols_lower_now.update({k.lower(): v for k, v in extra_volumes.items()})
                # Rebuild all briefs so secondary/long-tail volumes reflect reality
                for i, (art, sig) in enumerate(zip(articles, signal_matches)):
                    art_faqs = faqs_by_article.get(art.get("db_id"), []) or []
                    gp = group_plans_by_name.get(sig.get("keyword_group", ""))
                    article_seo_briefs[i] = _build_article_seo_brief(
                        art, sig, art_faqs, gp, keyword_volumes
                    )
                print(f"  [RPG] Fetched {len(extra_volumes)} extra keyword volumes (head terms + secondaries + long-tail + PAA)")
            except Exception as e:
                print(f"  [RPG] Extra keyword volume fetch skipped: {e}")

        # Attach the per-article SEO briefs for lead_writer
        output["article_seo_briefs"] = article_seo_briefs
        output["seo_enriched"] = seo_enriched
        output["volume_source"] = volume_source
        # Persist the full keyword_volumes (including extra-fetched secondary/head-term
        # volumes) so the journey brief endpoint can surface them in the Keywords tab.
        output["keyword_volumes"] = keyword_volumes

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
