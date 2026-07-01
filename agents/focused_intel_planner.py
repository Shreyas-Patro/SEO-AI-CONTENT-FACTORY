"""
agents/focused_intel_planner.py — Focused Article Intel Planner

Runs BEFORE the L1 LangGraph in focused single-article mode only.
Takes an editorial title + brief and produces:
  - core_topic: the actual Google-searchable keyword (strips "Complete Guide", year, etc.)
  - geo_context: location if the topic is geo-specific
  - topic_type: category for downstream classification
  - section_intent_map: per-section search intent + candidate queries
  - curated_queries: 8-12 SERP queries, ready for trend_scout + competitor_spy
  - competitor_domains: topic-appropriate competitor domains for competitor_spy
    (replaces the hardcoded real-estate portal list for non-listing topics)

This is NOT an AgentBase subclass — it runs outside the graph as a plain function
called by orchestrator.run_focused_l1 before build_layer1_graph().
"""

from llm import call_llm_json
from config_loader import current_year

_SYSTEM_PROMPT = """You are a senior SEO strategist. Given an article title and editorial brief,
your job is to extract the real search landscape so a content team can do effective SERP research.

Return STRICT JSON only — no markdown, no commentary."""

_USER_PROMPT_TEMPLATE = """Article title: "{title}"
Editorial brief: "{brief}"
Current year: {year}

Do the following:

1. CORE TOPIC — Strip all editorial decoration from the title ("Complete Guide", "Ultimate Guide",
   "{year}", "Everything You Need to Know", etc.) to get the actual Google-searchable keyword.
   Example: "BBMP Property Tax – Complete Guide 2026" → "BBMP property tax"

2. GEO CONTEXT — If the topic is location-specific, extract the location. Otherwise null.

3. TOPIC TYPE — Classify as one of:
   property_tax | govt_process | real_estate | property_document | finance | lifestyle | other

4. COMPETITOR DOMAINS — Identify 4-6 domains that actually rank for this topic in Google India.
   Think about what KIND of sites answer this query, not what sites list properties.
   Rules:
   - For property_tax / govt_process / property_document: think financial advice sites, legal sites,
     official portals, news sites (e.g. cleartax.in, bankbazaar.com, legaldesk.com, ndtv.com)
   - For real_estate (buying/renting): listing portals are correct (magicbricks.com, housing.com)
   - For finance: financial comparison/advice sites (policybazaar.com, bankbazaar.com, investopedia.in)
   - Always include 1-2 large general content sites likely to have covered this topic
   - Do NOT default to real estate portals (magicbricks, nobroker, 99acres) unless the topic is
     genuinely about buying/renting property
   - Use exact domain names without https:// (e.g. "cleartax.in" not "https://cleartax.in")

5. SECTION INTENT MAP — For each section in the brief, identify its search intent and 1-2 queries
   people actually type. SKIP sections with no independent search intent:
   "Intro", "Introduction", "Overview", "Conclusion", "FAQ" are covered by head queries — omit them.

6. CURATED QUERY PORTFOLIO — Build exactly 8-12 queries following these rules:
   - 2 head queries: broadest intent, shows the full competitive landscape
   - 1 freshness query: "[core_topic] {year}"
   - 2-3 PAA-harvest queries: question format (how/what/why) to surface People Also Ask boxes
   - 3-5 section queries: one per high-ambiguity section from the brief (not every section needs one)
   - Max 12 total, no duplicates
   - Queries must be what people ACTUALLY TYPE in Google — not editorial paraphrases
   - Include geo context naturally where it makes the query more specific (e.g. "BBMP property tax"
     already implies Bangalore; don't add "Bangalore" redundantly)

Return this exact JSON structure:
{{
  "core_topic": "string",
  "geo_context": "string or null",
  "topic_type": "string",
  "competitor_domains": ["domain1.com", "domain2.com"],
  "section_intent_map": [
    {{
      "section": "string",
      "intent": "how_to|informational|transactional|problem",
      "queries": ["string", "string"]
    }}
  ],
  "curated_queries": [
    {{"query": "string", "group": "core|how_to|faq_paa|long_tail", "priority": 1}}
  ]
}}"""


def plan_focused_intel(title: str, brief: str) -> dict:
    """
    One LLM call: title + brief → core_topic + curated SERP query portfolio.
    Called by orchestrator.run_focused_l1 before the LangGraph is built.
    Returns the parsed plan dict; on failure returns a safe fallback.
    """
    year = current_year()
    prompt = _USER_PROMPT_TEMPLATE.format(title=title, brief=brief, year=year)

    print(f"[focused_intel_planner] Extracting core topic + query portfolio for: {title!r}")

    wrapper = call_llm_json(
        prompt,
        system=_SYSTEM_PROMPT,
        model_role="architect",
        max_tokens=2000,
        cache_namespace=f"focused_intel:{title}",
    )

    plan = wrapper.get("parsed") if isinstance(wrapper, dict) else None

    if not _is_valid_plan(plan):
        print(f"  [focused_intel_planner] LLM parse failed — using title-derived fallback")
        plan = _fallback_plan(title, brief, year)

    core_topic = plan.get("core_topic") or title
    n_queries = len(plan.get("curated_queries") or [])
    n_competitors = len(plan.get("competitor_domains") or [])
    print(f"  core_topic: {core_topic!r} | {n_queries} queries planned | {n_competitors} competitor domains")

    return plan


def _is_valid_plan(plan: object) -> bool:
    if not isinstance(plan, dict):
        return False
    if not plan.get("core_topic"):
        return False
    queries = plan.get("curated_queries")
    if not isinstance(queries, list) or len(queries) < 3:
        return False
    return True


def _fallback_plan(title: str, brief: str, year: int) -> dict:
    """
    Minimal fallback when the LLM call fails or returns unusable JSON.
    Strips common editorial suffixes from the title and builds a small
    but valid query portfolio so the run does not die.
    """
    import re
    core = title
    # Strip year references
    core = re.sub(r'\b20\d{2}\b', '', core).strip()
    # Strip common editorial decorators
    for phrase in (
        "complete guide", "ultimate guide", "everything you need to know",
        "comprehensive guide", "full guide", "beginners guide", "step by step guide",
    ):
        core = re.sub(re.escape(phrase), '', core, flags=re.IGNORECASE).strip()
    # Strip trailing punctuation / dashes
    core = re.sub(r'[\-–—|:,]+$', '', core).strip()
    core = core or title

    queries = [
        {"query": core,                      "group": "core",    "priority": 1},
        {"query": f"{core} {year}",          "group": "core",    "priority": 2},
        {"query": f"what is {core}",         "group": "faq_paa", "priority": 2},
        {"query": f"how to {core}",          "group": "how_to",  "priority": 2},
        {"query": f"{core} guide",           "group": "how_to",  "priority": 3},
    ]

    return {
        "core_topic": core,
        "geo_context": None,
        "topic_type": "other",
        "competitor_domains": [],
        "section_intent_map": [],
        "curated_queries": queries,
    }
