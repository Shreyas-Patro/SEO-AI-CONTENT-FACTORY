"""
agents/seo_intelligence_engine.py — SEO Intelligence Engine

Sits in Layer 1, after keyword_mapper, before content_architect.

READS:  TREND_DATA, COMPETITOR_DATA, KEYWORD_MAP
WRITES: INTELLIGENCE_BRIEF

What it does (zero new SERP calls — processes data already collected):
  1. SERP Feature Ownership Map  — per query: who owns the featured snippet,
     PAA presence, AI overview presence, which SERP features exist
  2. Featured Snippet Sniper     — competitor snippets ranked by takeover score.
     Short snippet + thin content type + weak position = high score = easy win.
  3. Schema Vacuums              — queries with no structured data in results.
     Publish the same content with correct schema → claim rich results for free.
  4. AEO Quick Wins              — queries with AEO score ≥ 70 and no strong
     existing answer. Fastest path to being cited in AI overviews.
  5. Keyword Volumes             — real volumes from Google Ads Keyword Planner
     if credentials configured, else enhanced proxy volumes. Cached 30 days.
  6. Content Brief Signals       — per keyword group: snippet format, schema type,
     PAA questions to answer, competitor to beat, priority score. Consumed by
     research_prompt_generator to produce SEO-enriched article outlines.

Keyword Planner credentials (all optional — falls back to proxy if absent):
  GOOGLE_DEVELOPER_TOKEN
  GOOGLE_CLIENT_ID
  GOOGLE_CLIENT_SECRET
  GOOGLE_REFRESH_TOKEN
  GOOGLE_LOGIN_CUSTOMER_ID  (MCC/manager account)
  GOOGLE_CUSTOMER_IDS       (comma-separated child account IDs — first one is used)
"""

import os
import re
from collections import defaultdict

from agents.base import AgentBase
from db.pipeline_state import StateKeys, PipelineState
from db.sqlite_ops import cache_get, cache_set


# -- Thresholds ----------------------------------------------------------------
_THIN_SNIPPET_CHARS = 120   # snippets shorter than this = vulnerable to takeover
_WEAK_POSITION = 5          # position 5+ with a snippet = contestable
_AEO_WIN_THRESHOLD = 70     # AEO score ≥ this = quick-win target
_KP_CACHE_DAYS = 30         # Keyword Planner results cached for 30 days
_MAX_AEO_WINS = 25          # cap on returned AEO quick wins
_PAA_MIN_OVERLAP = 2        # min shared meaningful words to match PAA to a group


# -- Schema type inference -----------------------------------------------------

def _infer_schema_type(query: str) -> str:
    """Map a query to the most appropriate schema.org type."""
    q = query.lower()
    if any(q.startswith(w) for w in ("how to ", "how do i ", "steps to ", "process of ")) or "guide to " in q:
        return "HowTo"
    if any(w in q for w in (
        "faq", "questions", "can i ", "should i ", "do i need",
        "is it legal", "documents required", "what happens if",
    )):
        return "FAQPage"
    if any(w in q for w in ("best ", "top ", "list of ", "types of ", "areas in", "localities in")):
        return "ItemList"
    if any(w in q for w in (" vs ", "compare ", "difference between ", " or ")):
        return "Article"  # Comparison content — Article + table beats ItemList here
    return "Article"


def _infer_snippet_format(query: str) -> str:
    """What format should the answer take to win a featured snippet?"""
    q = query.lower()
    if any(q.startswith(w) for w in ("how to ", "how do i ", "steps to ")):
        return "numbered-steps"
    if any(w in q for w in ("best ", "top ", "list of ", "types of ")):
        return "bulleted-list"
    if any(w in q for w in ("what is ", "define ", "meaning of ", "what are ")):
        return "definition-paragraph"
    if any(w in q for w in (" vs ", "compare ", "difference between ")):
        return "comparison-table"
    return "paragraph"


# -- Snippet sniper scoring ----------------------------------------------------

def _sniper_score(url_entry: dict, has_featured_snippet: bool) -> int:
    """
    Score 0–100: how easy is it to displace this competitor URL's snippet?
    Higher = easier to take over.
    """
    if not has_featured_snippet:
        return 0

    score = 40  # base — there's a snippet to win

    snippet_len = len(url_entry.get("snippet", ""))
    if snippet_len < 80:
        score += 30   # very thin — almost certainly beatable
    elif snippet_len < _THIN_SNIPPET_CHARS:
        score += 15   # thin

    position = url_entry.get("position") or 10
    if position >= _WEAK_POSITION:
        score += 20   # ranking poorly while holding snippet = fragile
    elif position >= 3:
        score += 8

    content_type = url_entry.get("content_type", "")
    if content_type == "thin":
        score += 15
    elif content_type == "listing":
        score += 8

    return min(score, 100)


def _takeover_strategy(query: str, sniper_score: int) -> str:
    q = query.lower()
    if sniper_score >= 80:
        return (
            "High-priority target. Lead with a direct answer ≤40 words (exact query phrase as "
            "an H2), then full body. Add the matching schema type. Competitor's snippet is thin "
            "— a properly structured answer will displace it."
        )
    if q.startswith("how to") or "steps" in q:
        return (
            "Format as numbered steps with a one-sentence intro. Competitor's how-to is weak. "
            "A proper HowTo schema with clear steps will win this snippet."
        )
    if any(w in q for w in ("what is", "what are", "meaning", "define")):
        return (
            "Lead with a tight definition sentence, then elaborate. Competitor's definition is "
            "too brief. A structured Article with clear definition paragraph wins here."
        )
    if any(w in q for w in ("best", "top", "list")):
        return (
            "Structured list with sub-descriptions + comparison table. Competitor lacks "
            "organisation. Add ItemList schema — Google prefers structured lists for this query."
        )
    return (
        "Write a comprehensive, directly-worded answer. Add schema markup. Competitor's "
        "content is thin — a properly structured, schema-annotated page will take the snippet."
    )


# -- PAA matching --------------------------------------------------------------

_STOPWORDS = {
    "in", "of", "the", "a", "an", "to", "for", "and", "or",
    "how", "what", "is", "are", "does", "do", "can", "i",
    "will", "be", "on", "at", "by", "from", "with", "it",
}


def _match_paa_to_group(paa_questions: list, keywords: list) -> list:
    """Return PAA questions that share ≥2 meaningful words with any keyword in this group."""
    kw_words = set()
    for kw in keywords:
        kw_words.update(w for w in kw.lower().split() if w not in _STOPWORDS)

    matched = []
    for q in paa_questions:
        text = q if isinstance(q, str) else (q.get("question") or "")
        if not text:
            continue
        q_words = set(w for w in text.lower().split() if w not in _STOPWORDS)
        if len(kw_words & q_words) >= _PAA_MIN_OVERLAP:
            matched.append(text)
    return matched[:5]


# -- Priority scoring ----------------------------------------------------------

# Inline copy of question prefixes (mirrors RPG — kept here to avoid circular import)
_QUESTION_PREFIXES_SEO = (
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


def _extract_head_term_seo(keyword: str) -> str | None:
    """'what is sale deed?' → 'sale deed'. Returns None for non-question keywords."""
    kw = keyword.lower().strip().rstrip("?").strip()
    for prefix in _QUESTION_PREFIXES_SEO:
        if kw.startswith(prefix):
            head = kw[len(prefix):].strip()
            if len(head) > 2:
                return head
    return None


def _best_subphrase_seo(keyword: str, vols_lower: dict) -> tuple[str | None, int]:
    """Find the highest-volume n-gram sub-phrase of `keyword`, skipping the exact keyword.
    N-gram only — no word-overlap — so only literally-contained phrases qualify.
    Used for TCV: 'sale deed documents required' (90/mo) → 'sale deed' (14,800/mo)."""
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


def _compute_priority(
    group: dict, volume_data: dict, aeo_score: int, has_vacuum: bool,
    total_capturable_vol: int = 0,
) -> int:
    score = min(group.get("opportunity_score", 50), 100)

    # Use total capturable volume (primary + head term + secondary keywords)
    # if available; fall back to just the primary keyword volume.
    effective_vol = total_capturable_vol if total_capturable_vol > 0 \
                    else volume_data.get("avg_monthly_searches", 0)
    if effective_vol >= 10000:
        score += 20
    elif effective_vol >= 1000:
        score += 10
    elif effective_vol >= 100:
        score += 5

    if aeo_score >= 80:
        score += 15
    elif aeo_score >= 60:
        score += 8

    if has_vacuum:
        score += 10  # easy rich-result win

    return min(score, 100)


# -- Keyword Planner integration -----------------------------------------------

_KP_REQUIRED_ENV = [
    "GOOGLE_DEVELOPER_TOKEN",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_REFRESH_TOKEN",
    "GOOGLE_LOGIN_CUSTOMER_ID",
    "GOOGLE_CUSTOMER_IDS",
]


def _kp_configured() -> bool:
    return all(os.environ.get(k) for k in _KP_REQUIRED_ENV)


def _volume_to_range(avg: int) -> str:
    if avg >= 100_000:
        return "100K+"
    if avg >= 10_000:
        return "10K-100K"
    if avg >= 1_000:
        return "1K-10K"
    if avg >= 100:
        return "100-1K"
    return "<100"


def _gkp_client():
    """Build and return a GoogleAdsClient from env vars."""
    from google.ads.googleads.client import GoogleAdsClient  # type: ignore
    customer_ids_raw = os.environ["GOOGLE_CUSTOMER_IDS"]
    child_customer_id = customer_ids_raw.split(",")[0].strip()
    client = GoogleAdsClient.load_from_dict({
        "developer_token": os.environ["GOOGLE_DEVELOPER_TOKEN"],
        "client_id":       os.environ["GOOGLE_CLIENT_ID"],
        "client_secret":   os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token":   os.environ["GOOGLE_REFRESH_TOKEN"],
        "login_customer_id": os.environ["GOOGLE_LOGIN_CUSTOMER_ID"],
        "use_proto_plus":  True,
    })
    return client, child_customer_id


def _call_keyword_planner_historical(keywords: list) -> tuple:
    """
    Direct volume lookup via GenerateKeywordHistoricalMetrics.

    Returns (results_dict, error_str_or_None).
    results_dict: {keyword_text: {"avg_monthly_searches": int, ...}}
    error_str:    None on success, human-readable error on failure.

    Processes keywords in batches of 20 with retry-on-429.
    The API rate-limits to ~1 call/sec per method; we sleep 5 s between
    batches and retry once on 429 with the suggested backoff + 2 s buffer.
    """
    import time, re as _re
    if not keywords:
        return {}, None
    try:
        client, customer_id = _gkp_client()
        kpi_service = client.get_service("KeywordPlanIdeaService")
        results = {}

        def _do_batch(batch):
            req = client.get_type("GenerateKeywordHistoricalMetricsRequest")
            req.customer_id = customer_id
            req.language = "languageConstants/1000"
            req.geo_target_constants.append("geoTargetConstants/2356")  # India
            req.keywords.extend(batch)
            return kpi_service.generate_keyword_historical_metrics(request=req)

        for i in range(0, len(keywords), 20):
            batch = [k for k in keywords[i:i + 20] if k]
            if not batch:
                continue
            # Pause between batches to stay under the per-method rate limit
            if i > 0:
                time.sleep(5)
            for attempt in range(3):
                try:
                    response = _do_batch(batch)
                    break
                except Exception as retry_err:
                    err_str = str(retry_err)
                    if "429" in err_str or "exhausted" in err_str.lower():
                        # Parse "Retry in N seconds" from error message
                        m = _re.search(r"Retry in (\d+) second", err_str)
                        wait = int(m.group(1)) + 2 if m else 10
                        print(f"  [seo_intel] GKP rate limit hit, waiting {wait}s (attempt {attempt+1}/3)")
                        time.sleep(wait)
                        if attempt == 2:
                            raise
                    else:
                        raise
            for result in response.results:
                kw = result.text
                m  = result.keyword_metrics
                if m is None:
                    avg, comp = 0, "n/a"
                else:
                    avg  = m.avg_monthly_searches or 0
                    comp = str(m.competition.name).lower() if hasattr(m, "competition") else "n/a"
                results[kw] = {
                    "avg_monthly_searches": avg,
                    "volume_range": _volume_to_range(avg),
                    "competition":  comp,
                    "source": "Google Keyword Planner",
                }
        return results, None
    except Exception as e:
        err = str(e)
        print(f"  [seo_intel] GKP historical metrics error: {err}")
        return {}, err


def _call_keyword_planner(keywords: list) -> dict:
    """
    Keyword discovery via GenerateKeywordIdeas.

    Used during the initial SEO intelligence run to discover high-volume keyword
    IDEAS from a topic seed.  For looking up volumes for specific known keywords
    (secondary keywords, PAA questions, long-tail terms) use
    _call_keyword_planner_historical() which is a direct lookup.

    Returns {keyword: {"avg_monthly_searches": int, "volume_range": str, "competition": str}}
    """
    try:
        client, customer_id = _gkp_client()
        kpi_service = client.get_service("KeywordPlanIdeaService")

        request = client.get_type("GenerateKeywordIdeasRequest")
        request.customer_id = customer_id
        request.language = "languageConstants/1000"
        request.geo_target_constants.append("geoTargetConstants/2356")  # India
        request.include_adult_keywords = False
        request.keyword_seed.keywords.extend(keywords[:20])

        results = {}
        for idea in kpi_service.generate_keyword_ideas(request=request):
            kw  = idea.text
            m   = idea.keyword_idea_metrics
            avg = m.avg_monthly_searches or 0
            results[kw] = {
                "avg_monthly_searches": avg,
                "volume_range": _volume_to_range(avg),
                "competition":  str(m.competition.name).lower(),
                "source": "Google Keyword Planner",
            }
        return results

    except Exception as e:
        print(f"  [seo_intel] Keyword Planner API error: {e}")
        return {}


def _get_serpapi_key() -> str:
    try:
        from config_loader import cfg
        return cfg.get("serpapi", {}).get("api_key") or cfg.get("serpapi_key") or ""
    except Exception:
        pass
    return os.environ.get("SERPAPI_KEY") or os.environ.get("SERPAPI_API_KEY") or ""


def _get_volumes_via_serpapi(keywords: list, serpapi_key: str) -> dict:
    """
    Batch keyword volume lookup via SerpAPI Google Keyword Planner endpoint.
    Returns {keyword: {avg_monthly_searches, volume_range, competition, source}}.
    Processes up to 10 keywords per API call.
    """
    try:
        from serpapi import GoogleSearch
    except ImportError:
        return {}

    volumes = {}
    for i in range(0, len(keywords), 10):
        batch = [kw for kw in keywords[i:i + 10] if kw]
        if not batch:
            continue
        try:
            params = {
                "engine": "google_ads",
                "api_key": serpapi_key,
                "keywords": ",".join(batch),
                "location": "India",
                "gl": "in",
                "hl": "en",
            }
            results = GoogleSearch(params).get_dict()
            for kw_result in results.get("keywords_results", []):
                kw = kw_result.get("keyword", "").lower()
                avg = 0
                monthly = kw_result.get("monthly_searches")
                if isinstance(monthly, list) and monthly:
                    avg = int(sum(m.get("monthly_searches", 0) for m in monthly) / len(monthly))
                elif isinstance(monthly, (int, float)):
                    avg = int(monthly)
                if kw:
                    volumes[kw] = {
                        "avg_monthly_searches": avg,
                        "volume_range": _volume_to_range(avg),
                        "competition": kw_result.get("competition", "medium") if avg else "n/a",
                        "source": "serpapi",
                    }
        except Exception as e:
            print(f"  [seo_intel] SerpAPI volume batch failed: {e}")
    return volumes


def fill_missing_with_placeholders(requested: list, volumes: dict) -> None:
    """
    For every keyword we tried to fetch that wasn't returned by GKP or SerpAPI,
    add a placeholder entry so the UI shows '<100' instead of '—'.

    GKP is an ideas generator — it doesn't do direct lookups.  Niche keywords
    simply don't appear in its response even when used as seeds.  A placeholder
    makes it explicit that we tried, and that the keyword has negligible volume.
    Mutates `volumes` in place.
    """
    existing_lower = {k.lower() for k in volumes}
    for kw in requested:
        if kw and kw.lower() not in existing_lower:
            volumes[kw] = {
                "avg_monthly_searches": 0,
                "volume_range": "<100",
                "competition": "n/a",
                "source": "not_in_gkp",
            }
            existing_lower.add(kw.lower())


# Enhanced proxy: maps keyword_mapper's estimated_volume to a concrete number
_PROXY_BY_ESTIMATE = {
    "high":   {"avg_monthly_searches": 3000, "volume_range": "1K-10K",  "competition": "high"},
    "medium": {"avg_monthly_searches": 500,  "volume_range": "100-1K",  "competition": "medium"},
    "low":    {"avg_monthly_searches": 150,  "volume_range": "<100",    "competition": "low"},
}


def _proxy_volumes(keyword_groups: list) -> dict:
    results = {}
    for group in keyword_groups:
        kw = group.get("primary_keyword", "")
        if not kw:
            continue
        estimate = group.get("estimated_volume", "low")
        results[kw] = dict(_PROXY_BY_ESTIMATE.get(estimate, _PROXY_BY_ESTIMATE["low"]))
        results[kw]["source"] = "proxy"
    return results


def _fetch_keyword_volumes(keyword_groups: list, topic: str) -> tuple[dict, str]:
    """
    Return (volumes_dict, source_label).
    volumes_dict: {primary_keyword: {avg_monthly_searches, volume_range, competition}}
    Caches real API results for _KP_CACHE_DAYS days.
    """
    # v2 suffix: bust caches built before head-term seeding was added
    cache_key = f"kp_volumes_v2:{topic.lower().replace(' ', '_')}"
    cached = cache_get(cache_key)
    if cached:
        print("  [seo_intel] Keyword volumes: cache hit")
        return cached, "Google Keyword Planner (cached)"

    # Always seed with the head term and its year variant first so Keyword Planner
    # returns the base volume. keyword_groups only contain question-format primaries
    # ("how to calculate...") and miss the plain head term entirely.
    from config_loader import current_year
    _year = current_year()
    _head_terms = [topic, f"{topic} {_year}"]
    _group_keywords = [g.get("primary_keyword", "") for g in keyword_groups if g.get("primary_keyword")]
    _head_lc = {t.lower() for t in _head_terms}
    keywords = _head_terms + [kw for kw in _group_keywords if kw.lower() not in _head_lc]

    if _kp_configured():
        print("  [seo_intel] Calling Google Keyword Planner...")
        volumes = _call_keyword_planner(keywords)
        if volumes:
            cache_set(cache_key, volumes, ttl_days=_KP_CACHE_DAYS)
            return volumes, "Google Keyword Planner"
        print("  [seo_intel] Keyword Planner returned no data — trying SerpAPI")

    serpapi_key = _get_serpapi_key()
    if serpapi_key:
        print("  [seo_intel] Fetching volumes via SerpAPI Google Ads...")
        volumes = _get_volumes_via_serpapi(keywords, serpapi_key)
        if volumes:
            cache_set(cache_key, volumes, ttl_days=_KP_CACHE_DAYS)
            return volumes, "SerpAPI"
        print("  [seo_intel] SerpAPI returned no volume data — falling back to proxy")
    else:
        print("  [seo_intel] No SerpAPI key — using enhanced proxy volumes")

    return _proxy_volumes(keyword_groups), "enhanced proxy"


# -- Main agent ----------------------------------------------------------------

class SeoIntelligenceEngine(AgentBase):
    NAME = "seo_intelligence_engine"
    READS_STATE = [StateKeys.TREND_DATA, StateKeys.COMPETITOR_DATA, StateKeys.KEYWORD_MAP]
    WRITES_STATE = [StateKeys.INTELLIGENCE_BRIEF]
    OUTPUT_REQUIRED = [
        "serp_ownership_map",
        "snippet_sniper",
        "schema_vacuums",
        "aeo_quick_wins",
        "keyword_volumes",
        "content_brief_signals",
    ]
    OUTPUT_NON_EMPTY = ["content_brief_signals"]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        topic = agent_input.get("topic") or state.topic or ""
        trend_data = (
            agent_input.get("trend_data")
            or state.get(StateKeys.TREND_DATA, {})
            or {}
        )
        competitor_data = (
            agent_input.get("competitor_data")
            or state.get(StateKeys.COMPETITOR_DATA, {})
            or {}
        )
        keyword_map = (
            agent_input.get("keyword_map")
            or state.get(StateKeys.KEYWORD_MAP, {})
            or {}
        )

        print(f"[seo_intelligence_engine] Processing: {topic!r}")

        # -- Unpack upstream signals ------------------------------------------
        raw_data = trend_data.get("raw_data") or {}
        aeo_scores       = raw_data.get("aeo_scores") or []
        paa_questions    = raw_data.get("paa_questions") or []
        serp_summary     = raw_data.get("serp_results_summary") or []

        url_inventory    = competitor_data.get("url_inventory") or []
        comp_serp_own    = competitor_data.get("serp_ownership") or []   # LLM-generated
        comp_aeo_opps    = competitor_data.get("aeo_opportunities") or []
        comp_raw_results = competitor_data.get("raw_results") or []

        keyword_groups   = keyword_map.get("keyword_groups") or []

        # -- Build index structures --------------------------------------------
        # aeo_scores indexed by query
        aeo_by_query: dict = {}
        for a in aeo_scores:
            if isinstance(a, dict) and a.get("query"):
                aeo_by_query[a["query"]] = a

        # serp_summary indexed by query
        serp_by_query: dict = {}
        for s in serp_summary:
            if isinstance(s, dict) and s.get("query"):
                serp_by_query[s["query"]] = s

        # url_inventory grouped by query
        urls_by_query: dict = defaultdict(list)
        for u in url_inventory:
            if isinstance(u, dict) and u.get("query"):
                urls_by_query[u["query"]].append(u)

        # competitor_spy LLM SERP ownership indexed by query
        comp_own_by_query: dict = {}
        for entry in comp_serp_own:
            if isinstance(entry, dict) and entry.get("query"):
                comp_own_by_query[entry["query"]] = entry

        print(
            f"  Signals loaded: {len(aeo_scores)} AEO scores | "
            f"{len(paa_questions)} PAA questions | "
            f"{len(url_inventory)} competitor URLs | "
            f"{len(keyword_groups)} keyword groups"
        )

        # -- 1. SERP Ownership Map --------------------------------------------
        serp_ownership_map = self._build_serp_ownership_map(
            aeo_scores, aeo_by_query, serp_by_query, urls_by_query, comp_own_by_query
        )

        # -- 2. Snippet Sniper ------------------------------------------------
        snippet_sniper = self._build_snippet_sniper(aeo_by_query, urls_by_query)

        # -- 3. Schema Vacuums ------------------------------------------------
        schema_vacuums = self._find_schema_vacuums(aeo_scores)

        # -- 4. AEO Quick Wins ------------------------------------------------
        aeo_quick_wins = self._find_aeo_quick_wins(aeo_scores, comp_aeo_opps)

        # -- 5. Keyword Volumes ------------------------------------------------
        print("  Fetching keyword volumes...")
        keyword_volumes, volume_source = _fetch_keyword_volumes(keyword_groups, topic)

        # -- 6. Content Brief Signals (per keyword group) ---------------------
        content_brief_signals = self._build_content_brief_signals(
            keyword_groups, keyword_volumes,
            serp_ownership_map, snippet_sniper,
            schema_vacuums, aeo_quick_wins, paa_questions
        )

        # -- 7. Keyword Plan (volume-ranked per-group plan with density targets) -
        keyword_plan = self._build_keyword_plan(keyword_volumes, keyword_groups, topic)

        # -- Summary ----------------------------------------------------------
        n_sniper_high   = sum(1 for s in snippet_sniper if s["sniper_score"] >= 70)
        n_vacuums       = len(schema_vacuums)
        n_aeo_wins      = len(aeo_quick_wins)

        top_kw_str = ""
        if keyword_plan.get("top_keywords_by_volume"):
            top = keyword_plan["top_keywords_by_volume"][0]
            top_kw_str = f" | top keyword: {top['keyword']} ({top['volume']:,}/mo)"

        summary = (
            f"{topic!r}: "
            f"{n_sniper_high} high-priority snippet targets | "
            f"{n_vacuums} schema vacuums | "
            f"{n_aeo_wins} AEO quick wins | "
            f"volumes via {volume_source}"
            f"{top_kw_str}"
        )
        print(f"  {summary}")

        return {
            "topic": topic,
            "serp_ownership_map": serp_ownership_map,
            "snippet_sniper": snippet_sniper,
            "schema_vacuums": schema_vacuums,
            "aeo_quick_wins": aeo_quick_wins,
            "keyword_volumes": keyword_volumes,
            "volume_source": volume_source,
            "content_brief_signals": content_brief_signals,
            "keyword_plan": keyword_plan,
            "summary": summary,
        }

    # -------------------------------------------------------------------------
    # 1. SERP OWNERSHIP MAP
    # -------------------------------------------------------------------------

    def _build_serp_ownership_map(
        self,
        aeo_scores: list,
        aeo_by_query: dict,
        serp_by_query: dict,
        urls_by_query: dict,
        comp_own_by_query: dict,
    ) -> list:
        """
        Per query: who owns the featured snippet, PAA presence, AI overview,
        which SERP features exist, what schema type to target.

        Featured snippet ownership is approximated from the top-ranked competitor
        URL for that query (best proxy without storing the full answer_box per query).
        The LLM-generated competitor_spy serp_ownership is used as a secondary signal.
        """
        ownership_map = []
        seen = set()

        for aeo in aeo_scores:
            if not isinstance(aeo, dict):
                continue
            query = aeo.get("query", "")
            if not query or query in seen:
                continue
            seen.add(query)

            urls          = urls_by_query.get(query, [])
            serp          = serp_by_query.get(query, {})
            comp_entry    = comp_own_by_query.get(query, {})
            serp_features = aeo.get("serp_features", [])
            has_snippet   = aeo.get("has_featured_snippet", False)
            has_ai_ov     = aeo.get("has_ai_overview", False)
            has_paa       = "people_also_ask" in serp_features

            # Infer snippet owner from top competitor URL (position ≤ 3 proxy)
            snippet_owner_domain = None
            snippet_owner_url    = None
            if has_snippet and urls:
                top = min(urls, key=lambda u: u.get("position") or 99)
                if (top.get("position") or 99) <= 3:
                    snippet_owner_domain = top.get("domain")
                    snippet_owner_url    = top.get("url")
            # Fall back to LLM-derived winner
            if not snippet_owner_domain and comp_entry.get("winner"):
                snippet_owner_domain = comp_entry["winner"]

            top_domains = [r.get("domain", "") for r in serp.get("top_results", [])]

            opportunity = _classify_opportunity(
                has_snippet, snippet_owner_domain,
                has_ai_ov, aeo.get("score", 50),
                comp_entry.get("opportunity", "medium"),
            )

            ownership_map.append({
                "query":               query,
                "has_featured_snippet": has_snippet,
                "snippet_owner_domain": snippet_owner_domain,
                "snippet_owner_url":    snippet_owner_url,
                "has_paa":             has_paa,
                "has_ai_overview":     has_ai_ov,
                "top_domains":         top_domains,
                "serp_features":       serp_features,
                "aeo_score":           aeo.get("score", 50),
                "opportunity":         opportunity,
                "recommended_schema":  _infer_schema_type(query),
                "comp_reason":         comp_entry.get("reason", ""),
            })

        ownership_map.sort(key=lambda x: x["aeo_score"], reverse=True)
        print(f"  SERP ownership map: {len(ownership_map)} queries")
        return ownership_map

    # -------------------------------------------------------------------------
    # 2. SNIPPET SNIPER
    # -------------------------------------------------------------------------

    def _build_snippet_sniper(
        self, aeo_by_query: dict, urls_by_query: dict
    ) -> list:
        """
        For every query where a featured snippet exists: find the competitor URL
        and score how easy it is to take over. One target per query (best score).
        """
        targets = []

        for query, urls in urls_by_query.items():
            aeo = aeo_by_query.get(query, {})
            if not aeo.get("has_featured_snippet"):
                continue

            # Score each competitor URL — pick the highest-scoring one
            best_score = -1
            best_url   = None
            for u in urls:
                sc = _sniper_score(u, has_featured_snippet=True)
                if sc > best_score:
                    best_score = sc
                    best_url   = u

            if best_url is None or best_score < 30:
                continue

            snippet_text = best_url.get("snippet", "")
            targets.append({
                "query":                   query,
                "sniper_score":            best_score,
                "current_owner_domain":    best_url.get("domain"),
                "current_owner_url":       best_url.get("url"),
                "current_owner_position":  best_url.get("position"),
                "current_owner_type":      best_url.get("content_type"),
                "their_snippet_text":      snippet_text,
                "snippet_length":          len(snippet_text),
                "recommended_format":      _infer_snippet_format(query),
                "recommended_schema":      _infer_schema_type(query),
                "takeover_strategy":       _takeover_strategy(query, best_score),
                "est_impressions_at_pos1": best_url.get("estimated_monthly_impressions", 0),
                "word_count":              best_url.get("word_count", 0),
            })

        targets.sort(key=lambda x: x["sniper_score"], reverse=True)
        n_high = sum(1 for t in targets if t["sniper_score"] >= 70)
        print(f"  Snippet sniper: {len(targets)} targets ({n_high} high-priority ≥70)")
        return targets

    # -------------------------------------------------------------------------
    # 3. SCHEMA VACUUMS
    # -------------------------------------------------------------------------

    def _find_schema_vacuums(self, aeo_scores: list) -> list:
        """
        Queries with no structured data in the SERP = zero-competition rich-result
        opportunity. Add schema → own the space.

        A vacuum = no featured_snippet AND no ai_overview AND no rich-result features.
        """
        _RICH_FEATURES = {
            "featured_snippet", "ai_overview", "faq_results",
            "how_to_results", "rich_snippet", "knowledge_panel",
        }

        vacuums = []
        for aeo in aeo_scores:
            if not isinstance(aeo, dict):
                continue
            features = set(aeo.get("serp_features", []))
            if features & _RICH_FEATURES:
                continue  # already has rich content — not a vacuum

            aeo_score = aeo.get("score", 50)
            query     = aeo.get("query", "")
            schema    = _infer_schema_type(query)
            opp       = "high" if aeo_score >= 70 else "medium" if aeo_score >= 50 else "low"

            vacuums.append({
                "query":             query,
                "aeo_score":         aeo_score,
                "recommended_schema": schema,
                "serp_features_present": list(features),
                "opportunity":       opp,
                "action": (
                    f"No competitor uses structured data here. "
                    f"Publish with {schema} markup → own the rich result with zero competition."
                ),
            })

        vacuums.sort(key=lambda x: x["aeo_score"], reverse=True)
        print(f"  Schema vacuums: {len(vacuums)} found")
        return vacuums

    # -------------------------------------------------------------------------
    # 4. AEO QUICK WINS
    # -------------------------------------------------------------------------

    def _find_aeo_quick_wins(
        self, aeo_scores: list, comp_aeo_opps: list
    ) -> list:
        """
        Queries + competitor-identified AEO opportunities with score ≥ 70 and no
        strong existing answer. Fastest path to AI overview citations.

        Merges two signal sources:
          - trend_scout aeo_scores (0-100 scale)
          - competitor_spy aeo_opportunities (1-10 scale, normalised to 0-100)
        """
        wins   = []
        seen_q = set()

        # From trend_scout AEO scores
        for aeo in aeo_scores:
            if not isinstance(aeo, dict):
                continue
            score = aeo.get("score", 0)
            if score < _AEO_WIN_THRESHOLD:
                continue
            query = aeo.get("query", "")
            if not query or query in seen_q:
                continue
            seen_q.add(query)
            wins.append({
                "type":                "serp_query",
                "query":               query,
                "opportunity_score":   score,
                "has_featured_snippet": aeo.get("has_featured_snippet", False),
                "has_ai_overview":     aeo.get("has_ai_overview", False),
                "competitor_present":  aeo.get("competitor_present", False),
                "source":              "trend_scout",
                "recommended_format":  (
                    "Direct-answer paragraph ≤40 words at the top, then full detail. "
                    "Use the query phrase as an H2."
                ),
            })

        # From competitor_spy LLM-identified AEO opportunities (1-10 → 0-100)
        for opp in comp_aeo_opps:
            if not isinstance(opp, dict):
                continue
            raw_score = opp.get("opportunity_score", 0)
            score = raw_score * 10  # normalise
            if score < _AEO_WIN_THRESHOLD:
                continue
            question = opp.get("question", "")
            if not question or question in seen_q:
                continue
            seen_q.add(question)
            wins.append({
                "type":                  "aeo_opportunity",
                "query":                 question,
                "opportunity_score":     score,
                "answer_quality":        opp.get("answer_quality", "none"),
                "currently_answered_by": opp.get("currently_answered_by"),
                "source":                "competitor_spy",
                "recommended_format":    opp.get("recommended_format", "direct-answer"),
            })

        wins.sort(key=lambda x: x["opportunity_score"], reverse=True)
        print(f"  AEO quick wins: {len(wins[:_MAX_AEO_WINS])} (score ≥ {_AEO_WIN_THRESHOLD})")
        return wins[:_MAX_AEO_WINS]

    # -------------------------------------------------------------------------
    # 6. KEYWORD PLAN (volume-ranked per-group plan with density targets)
    # -------------------------------------------------------------------------

    def _build_keyword_plan(
        self,
        keyword_volumes: dict,
        keyword_groups: list,
        topic: str,
        default_word_target: int = 2000,
    ) -> dict:
        """
        Build a data-backed keyword plan from real SerpAPI volumes.

        For each keyword group from keyword_mapper, finds the highest-volume
        SerpAPI keyword matching that group, classifies secondary/long-tail
        keywords, and computes density targets via _density_targets().
        """
        sorted_all = sorted(
            [(kw, d) for kw, d in keyword_volumes.items()
             if d.get("avg_monthly_searches", 0) > 0],
            key=lambda x: x[1]["avg_monthly_searches"],
            reverse=True,
        )
        top_keywords = [
            {
                "keyword":      kw,
                "volume":       d["avg_monthly_searches"],
                "volume_range": d.get("volume_range", ""),
                "competition":  d.get("competition", "medium"),
            }
            for kw, d in sorted_all[:30]
        ]

        group_plans = []
        for group in keyword_groups:
            if not isinstance(group, dict):
                continue

            original_primary = group.get("primary_keyword", "")
            supporting       = group.get("supporting_keywords", []) or []
            group_name       = group.get("group_name", original_primary)

            group_text = (original_primary + " " + group_name + " " + " ".join(supporting)).lower()
            group_words = {
                w for w in group_text.split()
                if len(w) > 3 and w not in _STOPWORDS
            }

            matching = []
            for kp_kw, kp_data in keyword_volumes.items():
                kp_words = {
                    w for w in kp_kw.lower().split()
                    if len(w) > 3 and w not in _STOPWORDS
                }
                if len(group_words & kp_words) >= 1 and kp_data.get("avg_monthly_searches", 0) > 0:
                    matching.append({
                        "keyword":      kp_kw,
                        "volume":       kp_data["avg_monthly_searches"],
                        "volume_range": kp_data.get("volume_range", ""),
                        "competition":  kp_data.get("competition", "medium"),
                        "overlap":      len(group_words & kp_words),
                    })

            if not matching:
                group_plans.append({
                    "group_name":                group_name,
                    "original_primary":          original_primary,
                    "recommended_primary":       original_primary,
                    "recommended_primary_volume": 0,
                    "primary_justification":     "No SerpAPI volume data found for this group",
                    "secondary_keywords":        [],
                    "long_tail_keywords":        [],
                    "density_targets":           _density_targets(original_primary, 0, default_word_target),
                })
                continue

            matching.sort(key=lambda x: (x["volume"], x["overlap"]), reverse=True)
            recommended = matching[0]
            secondary   = [kw for kw in matching[1:11] if kw["volume"] >= 100][:5]
            long_tail   = [kw for kw in matching[1:16] if kw["volume"] < 100][:5]

            original_lower = original_primary.lower()
            rec_lower      = recommended["keyword"].lower()
            if original_lower == rec_lower or original_lower in rec_lower:
                justification = (
                    f"{recommended['volume']:,}/mo via SerpAPI "
                    f"({recommended['volume_range']}, {recommended['competition']} competition)"
                )
            else:
                orig_vol = next(
                    (kw["volume"] for kw in matching if kw["keyword"].lower() == original_lower),
                    0,
                )
                orig_str = f"{orig_vol:,}/mo" if orig_vol else "no volume data"
                justification = (
                    f"Switched from '{original_primary}' ({orig_str}) to "
                    f"'{recommended['keyword']}' ({recommended['volume']:,}/mo, "
                    f"{recommended['volume_range']}, {recommended['competition']} competition) "
                    f"— higher search volume"
                )

            group_plans.append({
                "group_name":                group_name,
                "original_primary":          original_primary,
                "recommended_primary":       recommended["keyword"],
                "recommended_primary_volume": recommended["volume"],
                "primary_justification":     justification,
                "secondary_keywords":        secondary,
                "long_tail_keywords":        long_tail,
                "density_targets":           _density_targets(
                    recommended["keyword"],
                    recommended["volume"],
                    default_word_target,
                ),
            })

        if top_keywords:
            top = top_keywords[0]
            print(
                f"  Keyword plan: {len(group_plans)} groups | "
                f"top keyword: {top['keyword']} ({top['volume']:,}/mo)"
            )
        return {
            "groups":                  group_plans,
            "top_keywords_by_volume":  top_keywords,
            "total_keywords_analyzed": len(keyword_volumes),
            "volume_source":           "SerpAPI" if keyword_volumes else "none",
        }

    # -------------------------------------------------------------------------
    # 7. CONTENT BRIEF SIGNALS (per keyword group)
    # -------------------------------------------------------------------------

    def _build_content_brief_signals(
        self,
        keyword_groups: list,
        keyword_volumes: dict,
        serp_ownership_map: list,
        snippet_sniper: list,
        schema_vacuums: list,
        aeo_quick_wins: list,
        paa_questions: list,
    ) -> list:
        """
        For each keyword group from keyword_mapper, produce a signals dict that
        research_prompt_generator will use to enrich article outlines.

        Each signal dict tells the outline generator:
          - what snippet format to structure the article around
          - what schema type to add
          - which PAA questions to answer as dedicated sections
          - which competitor URL to beat (and what their snippet looks like)
          - whether this query has a schema vacuum (free rich-result win)
          - real or proxy volume estimate
          - a composite priority score
        """
        # Index signals by query for O(1) lookup
        own_by_q    = {o["query"]: o for o in serp_ownership_map}
        sniper_by_q = {s["query"]: s for s in snippet_sniper}
        vacuum_by_q = {v["query"]: v for v in schema_vacuums}
        aeo_by_q    = {a["query"]: a for a in aeo_quick_wins}

        brief_signals = []

        for group in keyword_groups:
            if not isinstance(group, dict):
                continue

            primary_kw  = group.get("primary_keyword", "")
            supporting  = group.get("supporting_keywords", []) or []
            all_kws     = [primary_kw] + supporting

            # Volume lookup: try exact → supporting → n-gram sub-phrase → word-overlap.
            # IMPORTANT: check for non-zero volume at each step — an exact 0-volume
            # match is not "found" and must still fall through to the overlap search.
            def _has_vol(d):
                return bool(d and d.get("avg_monthly_searches", 0))

            # 1. Exact match (case-insensitive)
            volume_data = (
                keyword_volumes.get(primary_kw)
                or keyword_volumes.get(primary_kw.lower())
                or {}
            )
            # 2. Supporting keyword exact match
            if not _has_vol(volume_data):
                for kw in supporting:
                    vol = keyword_volumes.get(kw) or keyword_volumes.get(kw.lower())
                    if _has_vol(vol):
                        volume_data = vol
                        break
            # 3. N-gram sub-phrase search: find highest-volume sub-phrase in the dict
            if not _has_vol(volume_data) and keyword_volumes:
                words = [w for w in primary_kw.lower().split() if len(w) > 2]
                best_vol, best_kp_key = 0, None
                for length in range(min(len(words), 5), 1, -1):
                    for start in range(len(words) - length + 1):
                        phrase = " ".join(words[start:start + length])
                        if phrase == primary_kw.lower():
                            continue
                        kp_data = keyword_volumes.get(phrase)
                        if kp_data:
                            vol = kp_data.get("avg_monthly_searches", 0)
                            if vol > best_vol:
                                best_vol, best_kp_key = vol, phrase
                if best_kp_key:
                    volume_data = {
                        **keyword_volumes[best_kp_key],
                        "matched_from": best_kp_key,
                        "source": "kp_subphrase",
                    }
            # 4. Word-overlap fallback: highest-traffic keyword with ≥1 shared word
            if not _has_vol(volume_data) and keyword_volumes:
                group_text = (primary_kw + " " + " ".join(supporting)).lower()
                group_words = {
                    w for w in group_text.split()
                    if len(w) > 3 and w not in _STOPWORDS
                }
                best_vol, best_kp_key = 0, None
                for kp_kw, kp_data in keyword_volumes.items():
                    kp_words = {
                        w for w in kp_kw.lower().split()
                        if len(w) > 3 and w not in _STOPWORDS
                    }
                    if len(group_words & kp_words) >= 1:
                        vol = kp_data.get("avg_monthly_searches", 0)
                        if vol > best_vol:
                            best_vol, best_kp_key = vol, kp_kw
                if best_kp_key:
                    volume_data = {
                        **keyword_volumes[best_kp_key],
                        "matched_from": best_kp_key,
                        "source": "kp_best_volume",
                    }
            _suggested_primary = volume_data.get("matched_from", "")

            # Collect matching SERP signals across all keywords in this group
            group_own     = [own_by_q[kw]    for kw in all_kws if kw in own_by_q]
            group_snipers = [sniper_by_q[kw] for kw in all_kws if kw in sniper_by_q]
            group_vacs    = [vacuum_by_q[kw] for kw in all_kws if kw in vacuum_by_q]
            group_aeo     = [aeo_by_q[kw]    for kw in all_kws if kw in aeo_by_q]

            # Best schema type: vacuums get extra weight (fast win)
            schema_votes: dict = defaultdict(int)
            for o in group_own:
                schema_votes[o.get("recommended_schema", "Article")] += 1
            for v in group_vacs:
                schema_votes[v.get("recommended_schema", "Article")] += 2
            recommended_schema = (
                max(schema_votes, key=schema_votes.get)
                if schema_votes
                else _infer_schema_type(primary_kw)
            )

            # Snippet format from primary keyword (most reliable signal)
            snippet_format = _infer_snippet_format(primary_kw)

            # PAA questions relevant to this group
            group_paa = _match_paa_to_group(paa_questions, all_kws)

            # Best competitor to beat (highest sniper score in this group)
            competitor_to_beat = None
            competitor_max_word_count = 0
            if group_snipers:
                best = max(group_snipers, key=lambda s: s["sniper_score"])
                competitor_to_beat = {
                    "domain":        best.get("current_owner_domain"),
                    "url":           best.get("current_owner_url"),
                    "position":      best.get("current_owner_position"),
                    "sniper_score":  best.get("sniper_score"),
                    "their_snippet": best.get("their_snippet_text", "")[:200],
                    "strategy":      best.get("takeover_strategy", ""),
                }
                competitor_max_word_count = max(
                    (s.get("word_count", 0) for s in group_snipers), default=0
                )

            has_vacuum = len(group_vacs) > 0

            # Max AEO score across matched queries
            max_aeo = max(
                (a.get("opportunity_score", 0) for a in group_aeo),
                default=0,
            )
            if not max_aeo and group_own:
                max_aeo = max(
                    (o.get("aeo_score", 0) for o in group_own),
                    default=0,
                )

            # Total capturable volume: primary + head term + secondary keywords (deduplicated)
            # This is the realistic monthly search pool the article can rank across —
            # not just its primary keyword.
            _vols_lc = {k.lower(): v for k, v in keyword_volumes.items()}
            _head_kw  = _extract_head_term_seo(primary_kw)
            _head_vol = (_vols_lc.get((_head_kw or "").lower()) or {}).get("avg_monthly_searches", 0)
            _tcv_seen = {primary_kw.lower()} | ({_head_kw.lower()} if _head_kw else set())
            total_capturable_vol = volume_data.get("avg_monthly_searches", 0) + _head_vol
            # Sub-phrase cluster head: add even when primary has its own volume.
            # E.g. "sale deed documents required" (90/mo) → "sale deed" (14,800/mo).
            _sub_ph, _sub_ph_vol = _best_subphrase_seo(primary_kw, _vols_lc)
            if _sub_ph and _sub_ph not in _tcv_seen and _sub_ph_vol > 0:
                _tcv_seen.add(_sub_ph)
                total_capturable_vol += _sub_ph_vol
            for _sk in (group.get("secondary_keywords") or []) + supporting:
                _skn = (_sk.get("keyword", "") if isinstance(_sk, dict) else str(_sk)).lower()
                if _skn and _skn not in _tcv_seen:
                    _tcv_seen.add(_skn)
                    total_capturable_vol += (_vols_lc.get(_skn) or {}).get("avg_monthly_searches", 0)

            priority = _compute_priority(group, volume_data, max_aeo, has_vacuum, total_capturable_vol)

            brief_signals.append({
                "keyword_group":        group.get("group_name", primary_kw),
                "primary_keyword":      primary_kw,
                "supporting_keywords":  supporting,
                "intent":               group.get("intent", "informational"),
                "competition":          group.get("competition", "medium"),
                "opportunity_score":    group.get("opportunity_score", 50),
                "priority":             priority,

                # Volume
                "volume":               volume_data,
                "total_capturable_volume": total_capturable_vol,
                "suggested_primary_keyword": _suggested_primary,

                # Schema + format signals
                "recommended_schema":  recommended_schema,
                "snippet_format":      snippet_format,

                # Content directives for research_prompt_generator
                "paa_questions_to_answer": group_paa,
                "competitor_to_beat":      competitor_to_beat,
                "has_schema_vacuum":       has_vacuum,
                "aeo_opportunity_score":   max_aeo,

                # Useful for outline generator to know how much signal we have
                "serp_signals_matched": len(group_own),

                # Competitor content depth (from fetched pages — 0 if not fetched)
                "competitor_max_word_count": competitor_max_word_count,
            })

        brief_signals.sort(key=lambda x: x["priority"], reverse=True)
        print(f"  Content brief signals: {len(brief_signals)} keyword groups enriched")
        return brief_signals


# -- Stand-alone helpers -------------------------------------------------------

def _classify_opportunity(
    has_snippet: bool,
    snippet_owner: object,
    has_ai_overview: bool,
    aeo_score: int,
    comp_opportunity: str,
) -> str:
    """Classify overall opportunity level for a query."""
    if not has_snippet and not has_ai_overview and aeo_score >= 70:
        return "high"   # completely open — no competitor owns this space
    if has_snippet and aeo_score >= 60:
        return "medium"  # can displace current holder
    if comp_opportunity == "high":
        return "high"
    if comp_opportunity == "medium" or aeo_score >= 50:
        return "medium"
    return "low"


def _density_targets(primary_kw: str, avg_volume: int, word_target: int) -> dict:
    """Compute keyword frequency targets from monthly search volume.

    Counts are fixed against a 1,200-word density basis — they do NOT scale
    with the article's word_target. This prevents inflated word counts from
    bloating keyword quotas and pressuring the writer to pad content.
    """
    if avg_volume > 10_000:
        per_1000 = 3.0
    elif avg_volume > 2_000:
        per_1000 = 2.5
    elif avg_volume > 500:
        per_1000 = 2.0
    else:
        per_1000 = 1.5

    DENSITY_BASIS = 1_200
    primary_count   = max(2, min(6, round(per_1000 * DENSITY_BASIS / 1000)))
    secondary_count = max(1, min(4, primary_count - 1))
    lsi_count       = max(1, primary_count // 3)

    return {
        "primary":   {"keyword": primary_kw, "target_count": primary_count, "per_1000_words": per_1000},
        "secondary": {"target_count": secondary_count},
        "lsi":       {"target_count": lsi_count},
        "word_target_assumed": word_target,
    }
