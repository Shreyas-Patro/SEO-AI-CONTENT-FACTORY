"""
agents/web_verifier.py

On-demand live-web fact verification for the Output Viewer's Review
Companion. Not a pipeline AgentBase stage — this is only ever invoked by a
human clicking "Run Review Companion" in the viewer, never during a
pipeline run. Always runs fresh (no cache short-circuit on the search or
fetch steps) so results reflect the current state of the web every time.
"""
import re
from config_loader import get_serpapi_key
from llm import call_llm_json

_MAX_RESULTS_PER_CLAIM = 3
_FETCH_TIMEOUT_SECONDS = 5
_FETCH_TEXT_TRUNCATE = 2000


def _safe_print(msg: str) -> None:
    """
    print() that never raises. Claim text in this content domain routinely
    contains non-ASCII characters (e.g. the rupee sign, ₹) which crash a
    plain print() on a Windows console using a legacy code page — that
    would turn a graceful "log and continue" error path into a hard crash.
    """
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "backslashreplace").decode("ascii"))


def _search_web_for_claim(claim_text: str, tenant_id: str) -> list:
    """SerpAPI organic results for a claim. Returns [] on any failure."""
    try:
        from serpapi import GoogleSearch
        api_key = get_serpapi_key(tenant_id)
        params = {
            "q": claim_text,
            "api_key": api_key,
            "engine": "google",
            "num": 10,
            "gl": "in",
            "hl": "en",
        }
        result = GoogleSearch(params).get_dict()
        if result.get("error"):
            return []
        return (result.get("organic_results") or [])[:_MAX_RESULTS_PER_CLAIM]
    except Exception as e:
        _safe_print(f"  [web_verifier] search failed for {claim_text[:60]!r}: {e}")
        return []


def _fetch_page_text(url: str) -> str:
    """
    Fetch a URL and strip it to plain text. Same httpx + regex approach as
    agents/competitor_spy.py::_fetch_competitor_content — no BeautifulSoup
    dependency. Returns "" on any failure.
    """
    try:
        import httpx
        headers = {"User-Agent": "Mozilla/5.0 (compatible; review-companion-bot/1.0)"}
        resp = httpx.get(url, timeout=_FETCH_TIMEOUT_SECONDS, headers=headers, follow_redirects=True)
        if resp.status_code != 200:
            return ""
        html = resp.text
        html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:_FETCH_TEXT_TRUNCATE]
    except Exception as e:
        _safe_print(f"  [web_verifier] fetch failed for {url[:60]}: {e}")
        return ""


def _judge_claim(claim_text: str, evidence: list, judge_system: str) -> dict:
    """
    evidence: list of {"url", "title", "text"} — page text if fetched, else
    the SerpAPI snippet. One LLM call. Returns
    {"status", "source_index", "matched_quote"}.

    Never raises — an LLM failure (rate limit, network blip, billing issue,
    etc.) for one claim must degrade to "unclear" rather than crash the
    whole batch of claims being reviewed.
    """
    if not evidence:
        return {"status": "unclear", "source_index": None, "matched_quote": ""}

    blocks = "\n\n".join(
        f"SOURCE {i}: {e['title']} ({e['url']})\n{e['text'][:_FETCH_TEXT_TRUNCATE]}"
        for i, e in enumerate(evidence)
    )
    prompt = f"CLAIM: {claim_text}\n\n{blocks}"
    try:
        result = call_llm_json(
            prompt, system=judge_system, model_role="bulk", max_tokens=500,
            cache_namespace=f"web_verify:{claim_text[:40]}",
        )
    except Exception as e:
        _safe_print(f"  [web_verifier] judge LLM call failed for {claim_text[:60]!r}: {e}")
        return {"status": "unclear", "source_index": None, "matched_quote": ""}
    parsed = result.get("parsed", {}) or {}
    return {
        "status": parsed.get("status", "unclear"),
        "source_index": parsed.get("source_index"),
        "matched_quote": parsed.get("matched_quote", ""),
    }


def verify_claims_on_web(claim_texts: list, tenant_id: str = "alldoors") -> list:
    """
    For each claim in claim_texts, search the web, fetch the top results,
    and have an LLM judge the claim against that evidence.

    Returns one dict per input claim (same order):
        {"claim_text", "status": "confirmed"|"contradicted"|"unclear",
         "source_url", "source_title", "matched_quote"}
    """
    try:
        judge_system = open("prompts/web_verifier_judge.md", encoding="utf-8").read()
    except FileNotFoundError:
        judge_system = (
            'Judge the claim against the sources only, not training knowledge. '
            'Return ONLY JSON: {"status": "confirmed|contradicted|unclear", '
            '"source_index": 0, "matched_quote": ""}'
        )

    out = []
    for claim_text in claim_texts:
        results = _search_web_for_claim(claim_text, tenant_id)
        evidence = []
        for r in results:
            url = r.get("link", "")
            title = r.get("title", "")
            text = _fetch_page_text(url) if url else ""
            if not text:
                text = r.get("snippet", "")
            if text:
                evidence.append({"url": url, "title": title, "text": text})

        verdict = _judge_claim(claim_text, evidence, judge_system)
        idx = verdict.get("source_index")
        source = evidence[idx] if isinstance(idx, int) and 0 <= idx < len(evidence) else None

        out.append({
            "claim_text": claim_text,
            "status": verdict.get("status", "unclear"),
            "source_url": source["url"] if source else "",
            "source_title": source["title"] if source else "",
            "matched_quote": verdict.get("matched_quote", ""),
        })
    return out


def generate_correction(claim_text: str, matched_text: str, source_quote: str) -> str:
    """
    Rewrite matched_text using source_quote's facts, sized to drop back into
    the original sentence. Returns "" if no source quote is available, or if
    the LLM call fails (rate limit, network blip, billing issue, etc.) or
    gives nothing usable — a correction failure for one claim must not
    crash the whole batch of claims being reviewed.
    """
    if not source_quote:
        return ""
    try:
        writer_system = open("prompts/correction_writer.md", encoding="utf-8").read()
    except FileNotFoundError:
        writer_system = (
            "Rewrite the flagged phrase using only the source quote's facts. "
            'Return ONLY JSON: {"corrected_text": "..."}'
        )
    prompt = (
        f"CLAIM: {claim_text}\n"
        f"FLAGGED PHRASE: {matched_text}\n"
        f"SOURCE QUOTE: {source_quote}"
    )
    try:
        result = call_llm_json(
            prompt, system=writer_system, model_role="bulk", max_tokens=300,
            cache_namespace=f"correction:{matched_text[:40]}",
        )
    except Exception as e:
        _safe_print(f"  [web_verifier] correction LLM call failed for {matched_text[:60]!r}: {e}")
        return ""
    parsed = result.get("parsed", {}) or {}
    return parsed.get("corrected_text", "") or ""
