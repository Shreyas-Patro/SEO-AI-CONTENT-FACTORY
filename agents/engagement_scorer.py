"""
agents/engagement_scorer.py — craft/engagement scoring, separate from
brand_auditor's compliance checks.

Composite score = 0.4 * deterministic_signals + 0.6 * llm_rubric.
Same pattern as brand_auditor.py's composite scoring, but scores whether
the writing is actually engaging to read, not whether it complies with
brand rules -- a flat, mechanically-hedged article can pass every
brand_auditor check and still score low here.
"""

BANNED_PHRASES = [
    "in today's fast-paced world",
    "when it comes to",
    "unlock the potential",
    "navigate the landscape",
    "in conclusion",
    "it's important to note",
    "at the end of the day",
    "in the world of",
    "whether you're a",
    "look no further",
]


def _deterministic_engagement_signals(content_md: str) -> dict:
    text = content_md
    text_lower = text.lower()
    word_count = len(text.split())
    if word_count == 0:
        return {"deterministic_score": 0.0, "banned_phrases_found": [], "repetitive_openers": False}

    banned_found = [p for p in BANNED_PHRASES if p in text_lower]
    banned_penalty = min(6.0, len(banned_found) * 2.0)

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip() and not p.startswith("#")]
    opener_words = []
    for p in paragraphs:
        first_line = p.splitlines()[0] if p else ""
        words = first_line.split()
        if words:
            opener_words.append(words[0].lower().strip(".,!?"))

    repetitive_openers = False
    if len(opener_words) >= 4:
        most_common_count = max((opener_words.count(w) for w in set(opener_words)), default=0)
        repetitive_openers = (most_common_count / len(opener_words)) > 0.4

    repetition_penalty = 3.0 if repetitive_openers else 0.0

    deterministic_score = max(0.0, 10.0 - banned_penalty - repetition_penalty)

    return {
        "deterministic_score": round(deterministic_score, 2),
        "banned_phrases_found": banned_found,
        "repetitive_openers": repetitive_openers,
    }


_ENGAGEMENT_SYSTEM = """You are an editorial judge for {company_name}, a Bangalore real estate content publisher.

Score this article on three dimensions, 1-10 each:
1. HOOK — does the opening earn continued reading beyond just answering the query, or is it generic throat-clearing?
2. RHYTHM — does sentence length and structure vary, or does every sentence feel the same length and shape?
3. KEEP_READING — overall: would a real human reader keep reading this, or skim and leave?

Return STRICT JSON:
{{
  "hook_score": 7,
  "rhythm_score": 6,
  "keep_reading_score": 7,
  "feedback": "1-2 sentences on what would most improve engagement"
}}"""


def score_engagement(content_md: str, company_name: str, call_llm_json_fn) -> dict:
    signals = _deterministic_engagement_signals(content_md)

    system = _ENGAGEMENT_SYSTEM.format(company_name=company_name)
    prompt = f"Score this article's engagement:\n\n{content_md[:6000]}"
    result = call_llm_json_fn(prompt, system=system, model_role="bulk", max_tokens=1024,
                               cache_namespace=f"{company_name}:engagement_scorer")
    parsed = result.get("parsed", {}) or {}
    llm_composite = (
        parsed.get("hook_score", 7) + parsed.get("rhythm_score", 7) + parsed.get("keep_reading_score", 7)
    ) / 3.0

    final_score = round(0.4 * signals["deterministic_score"] + 0.6 * llm_composite, 2)

    return {
        "engagement_score": final_score,
        "llm_score": round(llm_composite, 2),
        "deterministic_signals": signals,
        "hook_feedback": parsed.get("feedback", ""),
        "_llm_result": result,  # caller uses this for _track_llm cost tracking
    }
