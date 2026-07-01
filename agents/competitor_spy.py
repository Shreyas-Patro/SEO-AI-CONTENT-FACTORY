"""
agents/competitor_spy.py — v5 (Full Intelligence Engine)

Two-phase agent:
  Phase 1 — SERP: run all probe queries, collect every URL with position/title/snippet
  Phase 2 — LLM: synthesise everything into a full competitive intelligence brief

New in v5:
  - Per-URL inventory with content-type classification
  - Estimated monthly impressions (CTR model × query volume proxy)
  - SERP ownership map (who ranks for what)
  - AEO opportunity matrix
  - Strategic brief with priority content recommendations
  - domain_stats summary per competitor

Impression estimate method:
  impressions ≈ CTR(position) × query_volume_proxy
  - CTR by position from industry research (Sistrix 2023):
      pos 1=28.4%, 2=14.8%, 3=10.3%, 4=7.3%, 5=5.2%, 6=3.9%, 7=2.8%, 8=2.2%, 9=1.8%, 10=1.5%
  - Query volume proxy by group (conservative estimates for Bangalore long-tail):
      core=2000, how_to=1500, comparison=600, faq_paa=800, long_tail=300, default=500
  These are estimates for relative comparison, not real traffic figures.
"""
import json
import os
from collections import defaultdict

from agents.base import AgentBase
from db.pipeline_state import StateKeys, PipelineState
import re

from llm import call_llm_json
from serpapi import GoogleSearch
from config_loader import current_year


# -- CTR model (Sistrix 2023 study) ------------------------------------------
_CTR = {1: 0.284, 2: 0.148, 3: 0.103, 4: 0.073, 5: 0.052,
        6: 0.039, 7: 0.028, 8: 0.022, 9: 0.018, 10: 0.015}

# -- Query volume proxies (monthly, Bangalore long-tail) ---------------------
_VOL = {
    "core": 2000, "how_to": 1500, "comparison": 600,
    "faq_paa": 800, "official_portals": 700, "fees_timeline": 600,
    "risks_faqs": 500, "long_tail": 300,
}
_VOL_DEFAULT = 500

COMPETITOR_DOMAINS = ["magicbricks.com", "nobroker.in", "housing.com", "99acres.com"]

_CONTENT_FETCH_CACHE_DAYS = 5
_MAX_CONTENT_FETCHES = 8   # cap total HTTP fetches per run


def _fetch_competitor_content(url: str) -> dict:
    """
    Fetch a competitor URL and extract word count + structural signals.
    Uses httpx + regex — no BeautifulSoup dependency.
    Returns {} on any error so callers can skip silently.
    """
    from db.sqlite_ops import cache_get, cache_set
    import hashlib
    cache_key = f"content_depth:{hashlib.md5(url.encode()).hexdigest()[:16]}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    try:
        import httpx
        headers = {"User-Agent": "Mozilla/5.0 (compatible; research-bot/1.0)"}
        resp = httpx.get(url, timeout=8, headers=headers, follow_redirects=True)
        if resp.status_code != 200:
            return {}
        html = resp.text

        # Strip script/style blocks
        html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
        # Strip all tags
        text = re.sub(r"<[^>]+>", " ", html)
        # Collapse whitespace
        text = re.sub(r"\s+", " ", text).strip()

        word_count = len(text.split())
        h2_count = len(re.findall(r"<h2[^>]*>", resp.text, re.IGNORECASE))
        has_faq_schema = ('"FAQPage"' in resp.text or '"faqpage"' in resp.text.lower())
        has_howto_schema = '"HowTo"' in resp.text

        result = {
            "url": url,
            "word_count": word_count,
            "h2_count": h2_count,
            "has_faq_schema": has_faq_schema,
            "has_howto_schema": has_howto_schema,
        }
        cache_set(cache_key, result, ttl_days=_CONTENT_FETCH_CACHE_DAYS)
        return result
    except Exception as e:
        print(f"  [content_fetch] {url[:60]} — {e}")
        return {}


def _get_serpapi_key():
    try:
        from config_loader import cfg
        return cfg.get("serpapi", {}).get("api_key") or cfg.get("serpapi_key")
    except Exception:
        pass
    return os.environ.get("SERPAPI_KEY") or os.environ.get("SERPAPI_API_KEY")


def _estimate_impressions(position: int, query_group: str) -> int:
    ctr = _CTR.get(position, 0.01)
    vol = _VOL.get(query_group, _VOL_DEFAULT)
    return int(ctr * vol)


def _classify_content_type(url: str, title: str, snippet: str) -> str:
    url_l = url.lower()
    title_l = title.lower()
    snip_l = snippet.lower()
    if any(x in url_l for x in ["/property/", "/listings/", "/buy/", "/rent/", "for-sale", "for-rent"]):
        return "listing"
    if any(x in url_l for x in ["/guide/", "/how-to/", "/complete-guide", "/ultimate-guide"]):
        return "hub"
    if any(x in title_l for x in ["complete guide", "ultimate guide", "everything you need"]):
        return "hub"
    if any(x in title_l for x in ["how to", "step by step", "process", "procedure", "checklist"]):
        return "spoke"
    if any(x in title_l for x in ["faq", "questions", "what is", "meaning of"]):
        return "spoke"
    if len(snip_l) < 80:
        return "thin"
    if any(x in url_l for x in ["/blog/", "/articles/", "/news/", "/post/"]):
        return "blog"
    return "spoke"


SYSTEM_PROMPT = """You are the head of competitive intelligence for {company_name}.

You have been given full SERP data for "{topic}" — every URL a competitor has ranked for,
their positions, and estimated impressions.

Your job: produce the most insightful competitive intelligence brief possible.

Analyse:
1. Per competitor: overall strength, content depth, what they've built, what they're missing
2. SERP ownership: which queries are locked up, which are contestable
3. AEO gaps: PAA questions with no strong answer currently in the SERPs
4. Strategic priorities: exactly what {company_name} should build first and why
5. Quick wins: queries where competitors rank poorly (position 5+) that we can overtake fast

Be specific. Name actual URLs. Reference actual positions. Give actual priority recommendations.

Return STRICT JSON only — no markdown, no commentary:
{{
  "competitor_summary": [
    {{
      "competitor": "magicbricks.com",
      "total_urls": 6,
      "depth": "hub|spoke|listing|blog|thin",
      "strengths": "specific description",
      "weaknesses": "specific description",
      "most_dangerous_url": "https://..."
    }}
  ],
  "serp_ownership": [
    {{
      "query": "string",
      "winner": "domain or null",
      "winner_position": 1,
      "opportunity": "high|medium|low",
      "reason": "one sentence"
    }}
  ],
  "aeo_opportunities": [
    {{
      "question": "string",
      "currently_answered_by": "domain or null",
      "answer_quality": "strong|thin|none",
      "opportunity_score": 9,
      "recommended_format": "how-to|definition|comparison|checklist"
    }}
  ],
  "coverage_gaps": [
    {{
      "gap": "string",
      "priority": "high|medium|low",
      "suggested_article_type": "hub|spoke|sub_spoke|faq",
      "rationale": "one sentence"
    }}
  ],
  "strategic_brief": {{
    "priority_content": ["string — specific title + why"],
    "quick_wins": ["string — query + who to beat + their position"],
    "estimated_monthly_traffic_gap": 0,
    "total_competitor_impressions": 0,
    "summary": "2-3 sentences executive summary"
  }},
  "our_advantages": ["string"],
  "overall_summary": "2 sentences"
}}"""


class CompetitorSpyAgent(AgentBase):
    NAME = "competitor_spy"
    READS_STATE = [StateKeys.TREND_DATA]
    WRITES_STATE = [StateKeys.COMPETITOR_DATA]
    OUTPUT_REQUIRED = ["topic", "competitor_coverage", "raw_results", "analysis"]
    OUTPUT_NON_EMPTY = ["competitor_coverage"]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        topic = agent_input.get("topic") or state.topic or ""
        trend_data = (
            agent_input.get("trend_data")
            or state.get(StateKeys.TREND_DATA, {})
            or {}
        )
        print(f"[competitor_spy] Analyzing: {topic}")

        api_key = _get_serpapi_key()
        _competitors = (
            agent_input.get("override_competitors")
            or getattr(self, "competitors", None)
            or COMPETITOR_DOMAINS
        )
        if agent_input.get("override_competitors"):
            print(f"  Using {len(_competitors)} topic-specific competitor domains (focused mode)")

        # -- Phase 1: SERP collection -----------------------------------------
        domain_hits = {d: 0 for d in _competitors}
        raw_results = []
        url_inventory = []   # all competitor URLs found
        uncovered = []
        seen_urls = set()

        # Focused mode: trend_scout already ran the same queries — reuse those
        # SERP results instead of making a duplicate set of API calls.
        _serp_full = (
            trend_data.get("raw_data", {}).get("serp_results_full") or []
        ) if agent_input.get("override_queries") else []

        def _process_organic(organic, query, group):
            """Shared helper: extract URL inventory entries from one query's organic results."""
            result_entry = {
                "query": query,
                "group": group,
                "results": [
                    {
                        "position": r.get("position"),
                        "title": r.get("title", ""),
                        "link": r.get("link", ""),
                        "snippet": r.get("snippet", ""),
                    }
                    for r in organic[:10]
                ],
            }
            raw_results.append(result_entry)

            competitor_found = False
            for r in organic[:10]:
                link = r.get("link", "")
                pos = r.get("position", 10)
                title = r.get("title", "")
                snippet = r.get("snippet", "")
                for domain in _competitors:
                    if domain in link:
                        domain_hits[domain] += 1
                        competitor_found = True
                        if link not in seen_urls:
                            seen_urls.add(link)
                            url_inventory.append({
                                "url": link,
                                "title": title,
                                "domain": domain,
                                "position": pos,
                                "query": query,
                                "group": group,
                                "snippet": snippet[:200],
                                "content_type": _classify_content_type(link, title, snippet),
                                "estimated_monthly_impressions": _estimate_impressions(pos, group),
                            })
                        break

            if not competitor_found:
                uncovered.append(query)

        if _serp_full:
            # Focused mode: zero additional SERP calls — consume trend_scout's data
            print(f"  Reusing {len(_serp_full)} SERP result sets from trend_scout (focused mode, 0 additional calls)")
            for serp_entry in _serp_full:
                _process_organic(
                    serp_entry.get("organic_results", []),
                    serp_entry.get("query", ""),
                    serp_entry.get("group", "core"),
                )

        elif api_key:
            queries = self._build_queries(topic, trend_data, agent_input=agent_input)
            print(f"  Built {len(queries)} probe queries")

            for i, q_obj in enumerate(queries, 1):
                query = q_obj["query"] if isinstance(q_obj, dict) else q_obj
                group = q_obj.get("group", "core") if isinstance(q_obj, dict) else "core"
                print(f"  [{i}/{len(queries)}] {query}")
                try:
                    organic = self._search(query, api_key)
                    self.track_serp(cache_hit=False)
                    _process_organic(organic, query, group)

                except Exception as e:
                    print(f"    SERP error: {e}")
                    raw_results.append({"query": query, "group": group, "error": str(e)})
        else:
            print("  No SerpAPI key — using trend_scout competitor data only")
            scout_coverage = trend_data.get("competitor_tracker", {}) or {}
            for d in _competitors:
                domain_hits[d] = scout_coverage.get(d, 0)

        # -- Fetch content depth for top competitor URLs ---------------------
        # Pick top-ranked URL per query (position ≤ 3), up to _MAX_CONTENT_FETCHES total
        fetched_urls: set = set()
        if url_inventory:
            # Sort by position ascending — fetch best-ranked URLs first
            ranked = sorted(url_inventory, key=lambda u: u.get("position") or 99)
            for u in ranked:
                if len(fetched_urls) >= _MAX_CONTENT_FETCHES:
                    break
                if (u.get("position") or 99) > 3:
                    continue  # only fetch top-3-ranked pages
                url = u.get("url", "")
                if not url or url in fetched_urls:
                    continue
                fetched_urls.add(url)
                depth = _fetch_competitor_content(url)
                if depth:
                    u["word_count"] = depth.get("word_count", 0)
                    u["h2_count"] = depth.get("h2_count", 0)
                    u["has_faq_schema"] = depth.get("has_faq_schema", False)
            if fetched_urls:
                print(f"  Content depth: fetched {len(fetched_urls)} competitor pages")

        # -- Build domain_stats -----------------------------------------------
        domain_stats = {}
        for domain in _competitors:
            urls = [u for u in url_inventory if u["domain"] == domain]
            if not urls:
                domain_stats[domain] = {
                    "total_urls": 0, "avg_position": None,
                    "total_estimated_impressions": 0,
                    "content_types": {}, "best_ranking_url": None,
                    "best_ranking_position": None,
                }
                continue
            positions = [u["position"] for u in urls if u["position"]]
            type_counts = defaultdict(int)
            for u in urls:
                type_counts[u["content_type"]] += 1
            best = min(urls, key=lambda u: u["position"] or 999)
            domain_stats[domain] = {
                "total_urls": len(urls),
                "avg_position": round(sum(positions) / len(positions), 1) if positions else None,
                "total_estimated_impressions": sum(u["estimated_monthly_impressions"] for u in urls),
                "content_types": dict(type_counts),
                "best_ranking_url": best["url"],
                "best_ranking_position": best["position"],
            }

        # -- Phase 2: LLM synthesis -------------------------------------------
        print("  Running LLM intelligence synthesis...")

        paa_questions = []
        raw_data = trend_data.get("raw_data", {}) or {}
        for q in (raw_data.get("paa_questions") or trend_data.get("paa_questions") or [])[:15]:
            paa_questions.append(q.get("question") if isinstance(q, dict) else str(q))

        compact_inventory = []
        for u in url_inventory[:40]:
            compact_inventory.append({
                "domain": u["domain"],
                "title": u["title"][:100],
                "url": u["url"],
                "position": u["position"],
                "query": u["query"],
                "content_type": u["content_type"],
                "est_impressions": u["estimated_monthly_impressions"],
            })

        synthesis_prompt = f"""Topic: "{topic}" | Company: {getattr(self, "company_name", "AllDoors")}

DOMAIN HIT COUNTS ({len(raw_results)} probe queries):
{json.dumps(domain_hits, indent=2)}

DOMAIN STATS:
{json.dumps(domain_stats, indent=2)}

COMPETITOR URL INVENTORY (top 40 of {len(url_inventory)} total):
{json.dumps(compact_inventory, indent=2)[:6000]}

UNCOVERED QUERIES ({len(uncovered)} — no competitor in top 10):
{json.dumps(uncovered[:20], indent=2)}

PAA QUESTIONS FROM TREND SCOUT:
{json.dumps(paa_questions[:15], indent=2)}

Total estimated competitor impressions/month: {sum(s['total_estimated_impressions'] for s in domain_stats.values())}

Produce the full intelligence brief."""

        wrapper = call_llm_json(
            synthesis_prompt,
            system=SYSTEM_PROMPT.format(
                company_name=getattr(self, "company_name", "AllDoors"),
                topic=topic,
            ),
            model_role="architect",
            max_tokens=6000,
            cache_namespace=f"{topic}:competitor_spy_v5{self._retry_suffix()}",
        )
        self._track_llm(wrapper)
        analysis = wrapper.get("parsed", {}) if isinstance(wrapper, dict) else {}

        total_competitor_impressions = sum(
            s["total_estimated_impressions"] for s in domain_stats.values()
        )
        if isinstance(analysis, dict) and "strategic_brief" in analysis:
            analysis["strategic_brief"]["total_competitor_impressions"] = total_competitor_impressions

        summary = (
            f"{topic!r}: "
            + ", ".join(f"{d.split('.')[0]}={c}" for d, c in domain_hits.items())
            + f" | {len(uncovered)} uncovered | {len(url_inventory)} URLs found"
            + f" | ~{total_competitor_impressions:,} est. impressions/mo"
        )
        print(f"  {summary}")

        return {
            "topic": topic,
            "competitor_coverage": domain_hits,
            "raw_results": raw_results,
            "uncovered_queries": uncovered,
            "url_inventory": url_inventory,
            "domain_stats": domain_stats,
            "analysis": analysis,
            "coverage_gaps": analysis.get("coverage_gaps", []) if isinstance(analysis, dict) else [],
            "serp_ownership": analysis.get("serp_ownership", []) if isinstance(analysis, dict) else [],
            "aeo_opportunities": analysis.get("aeo_opportunities", []) if isinstance(analysis, dict) else [],
            "strategic_brief": analysis.get("strategic_brief", {}) if isinstance(analysis, dict) else {},
            "summary": summary,
        }

    def _build_queries(self, topic, trend_data, agent_input=None):
        # Focused mode: planner already produced the right queries — use them directly
        if agent_input and agent_input.get("override_queries"):
            queries = agent_input["override_queries"]
            print(f"  Using {len(queries)} pre-planned queries (focused mode)")
            return queries

        classification = trend_data.get("classification", {}) or {}
        is_builder = classification.get("is_builder", False)
        is_locality = classification.get("is_locality", False)
        categories = classification.get("categories", []) or []

        # Fallback: if trend scout misclassified, detect locality from the topic
        # itself by checking whether detected_localities is non-empty
        if not is_locality and not is_builder:
            detected = classification.get("detected_localities") or []
            if detected:
                is_locality = True

        # Legal/document topics (Vault Proptech — property_document, govt_office_process, etc.)
        is_legal_doc = any(c in categories for c in (
            "property_document", "govt_office_process", "property_tax",
            "property_finance", "legal_dispute",
        ))

        if is_builder:
            builders = classification.get("detected_builders") or [topic]
            builder = builders[0]
            base = [
                {"query": f"{builder} reviews", "group": "core"},
                {"query": f"{builder} projects Bangalore", "group": "core"},
                {"query": f"{builder} construction quality", "group": "core"},
                {"query": f"{builder} delays complaints", "group": "risks_faqs"},
                {"query": f"{builder} vs Sobha", "group": "comparison"},
                {"query": f"{builder} vs Prestige", "group": "comparison"},
                {"query": f"is {builder} a good builder", "group": "faq_paa"},
            ]
        elif is_locality:
            locs = classification.get("detected_localities") or [topic]
            loc = locs[0]
            base = [
                {"query": f"{loc} property", "group": "core"},
                {"query": f"{loc} apartments", "group": "core"},
                {"query": f"{loc} 2bhk for sale", "group": "core"},
                {"query": f"buy flat in {loc}", "group": "core"},
                {"query": f"{loc} real estate review", "group": "core"},
                {"query": f"living in {loc}", "group": "faq_paa"},
                {"query": f"{loc} property prices {current_year()}", "group": "core"},
            ]
        elif is_legal_doc:
            base = [
                {"query": f"{topic} Bangalore", "group": "core"},
                {"query": f"{topic} registration process", "group": "how_to"},
                {"query": f"how to get {topic}", "group": "how_to"},
                {"query": f"{topic} stamp duty Karnataka", "group": "fees_timeline"},
                {"query": f"{topic} fees charges", "group": "fees_timeline"},
                {"query": f"{topic} documents required", "group": "how_to"},
                {"query": f"{topic} online Karnataka", "group": "how_to"},
                {"query": f"{topic} vs sale deed", "group": "comparison"},
                {"query": f"{topic} problems issues", "group": "risks_faqs"},
                {"query": f"{topic} validity legal", "group": "risks_faqs"},
            ]
        else:
            base = [
                {"query": f"{topic} Bangalore", "group": "core"},
                {"query": f"{topic} reviews", "group": "core"},
                {"query": f"{topic} guide", "group": "how_to"},
                {"query": f"{topic} {current_year()}", "group": "core"},
                {"query": f"best {topic}", "group": "comparison"},
                {"query": f"how to {topic} Bangalore", "group": "how_to"},
                {"query": f"{topic} process step by step", "group": "how_to"},
                {"query": f"{topic} documents required", "group": "how_to"},
                {"query": f"{topic} fees charges", "group": "fees_timeline"},
                {"query": f"{topic} online apply", "group": "how_to"},
            ]

        raw_data = trend_data.get("raw_data", {}) or {}
        paa = raw_data.get("paa_questions") or trend_data.get("paa_questions") or []
        for q in paa[:3]:
            text = q.get("question") if isinstance(q, dict) else str(q)
            if text and text not in [b["query"] for b in base]:
                base.append({"query": text, "group": "faq_paa"})

        return base

    def _search(self, query, api_key):
        params = {
            "q": query,
            "api_key": api_key,
            "engine": "google",
            "num": 10,
            "gl": "in",
            "hl": "en",
            "location": "Bangalore, Karnataka, India",
        }
        result = GoogleSearch(params).get_dict()
        if result.get("error"):
            raise RuntimeError(f"SerpAPI: {result['error']}")
        return result.get("organic_results", []) or []
