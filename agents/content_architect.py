"""
agents/content_architect.py — v5.1 (truncation filter fix)
"""

import json
import re
from db.sqlite_ops import create_cluster, update_cluster, create_article
from db.pipeline_state import StateKeys, PipelineState
from llm import call_llm_json
from agents.base import AgentBase


def _slugify(text):
    s = (text or "").lower()
    s = re.sub(r'[^a-z0-9\s-]', '', s)
    s = re.sub(r'[\s_-]+', '-', s).strip('-')
    return s[:80] or "article"


class ContentArchitectAgent(AgentBase):
    NAME = "content_architect"
    READS_STATE = [StateKeys.KEYWORD_MAP, StateKeys.INTELLIGENCE_BRIEF]
    WRITES_STATE = [StateKeys.CLUSTER_PLAN]
    OUTPUT_REQUIRED = ["cluster_id", "cluster_plan", "articles_created"]
    OUTPUT_NON_EMPTY = ["cluster_plan"]
    MAX_VALIDATION_RETRIES = 2

    def __init__(self, pipeline_run_id, cluster_id=None, article_id=None, tenant_id="alldoors"):
        super().__init__(pipeline_run_id, cluster_id, article_id)
        self.tenant_id = tenant_id
        self._expected_min_articles = 0

    def _validate_output(self, output):
        """Custom validation on top of base checks."""
        problems = super()._validate_output(output)

        # The base class flags any total_articles mismatch as "truncated".
        # We replace that with a smarter reconciling check below, so drop it here.
        problems = [p for p in problems if "truncated" not in p.lower()]

        cluster_plan = output.get("cluster_plan", {}) if isinstance(output, dict) else {}
        articles = cluster_plan.get("articles", [])

        if len(articles) < 1:
            problems.append("cluster_plan.articles is empty")

        hubs = [a for a in articles if a.get("type") == "hub"]
        if len(hubs) == 0 and len(articles) > 0:
            problems.append("no hub article in plan")

        for i, a in enumerate(articles):
            if not a.get("title"):
                problems.append(f"articles[{i}] missing title")
            if not a.get("type"):
                problems.append(f"articles[{i}] missing type")

        # Reconciling truncation check: trust the actual count
        declared = cluster_plan.get("total_articles", 0)
        actual = len(articles)

        # Reconcile: actual count is the truth
        cluster_plan["total_articles"] = actual

        TRUNCATION_THRESHOLD = 3
        MIN_ARTICLES = 5

        if actual < MIN_ARTICLES:
            problems.append(f"only {actual} articles inserted (need ≥{MIN_ARTICLES})")
        elif declared - actual >= TRUNCATION_THRESHOLD:
            problems.append(
                f"declared {declared} but only {actual} articles — likely truncated"
            )
        elif declared != actual:
            print(
                f"  Note: LLM declared {declared}, inserted {actual} — using actual count"
            )

        return problems

    def _build_fallback_keyword_groups(self, topic):
        return [
            {"group_name": f"{topic} Overview", "primary_keyword": topic, "priority": "high"},
            {"group_name": f"{topic} Property Prices", "primary_keyword": f"{topic} property prices", "priority": "high"},
            {"group_name": f"{topic} Rental Market", "primary_keyword": f"rent in {topic}", "priority": "high"},
            {"group_name": f"{topic} Connectivity", "primary_keyword": f"{topic} connectivity", "priority": "medium"},
            {"group_name": f"{topic} Lifestyle", "primary_keyword": f"things to do in {topic}", "priority": "medium"},
            {"group_name": f"{topic} Schools & Hospitals", "primary_keyword": f"schools and hospitals in {topic}", "priority": "low"},
            {"group_name": f"{topic} FAQ", "primary_keyword": f"{topic} FAQ", "priority": "low"},
        ]

    _TIMELY_WORDS = frozenset([
        "news", "update", "latest", "upcoming", "2026", "new", "launch",
        "announced", "stopped", "closed", "banned", "changed", "revised",
    ])

    def _build_rising_queries_block(self, rising_queries: list) -> str:
        if not rising_queries:
            return ""
        timely = [q for q in rising_queries if any(w in q.lower() for w in self._TIMELY_WORDS)]
        evergreen = [q for q in rising_queries if q not in timely]
        lines = ["\nRISING QUERIES (trending now — act fast for traffic):"]
        if timely:
            lines.append("\nTIMELY SPOKE ARTICLES (time-sensitive — write these first):")
            for q in timely[:5]:
                lines.append(f'  - "{q}" → dedicated article, publish ASAP')
        if evergreen:
            lines.append("\nEVERGREEN SECTION INSERTS (add as H2 sections in matching spoke):")
            for q in evergreen[:8]:
                lines.append(f'  - "{q}" → insert as H2 section in most relevant spoke article')
        lines.append("\nRULE: Timely spoke articles go FIRST in articles array. Set notes='TIMELY — publish first'.")
        return "\n".join(lines)

    def _build_intelligence_summary(self, intel_brief: dict) -> str:
        """Build an SEO intelligence summary block for the Content Architect prompt."""
        signals = intel_brief.get("content_brief_signals", [])
        if not signals:
            return ""

        sorted_signals = sorted(signals, key=lambda s: s.get("priority", 0), reverse=True)

        lines = ["\nSEO INTELLIGENCE (use to prioritise and size articles):"]
        for sig in sorted_signals[:10]:
            kw = sig.get("primary_keyword", "").replace("\n", " ").replace("\r", "")
            priority = sig.get("priority", 0)
            vol = sig.get("est_monthly_searches", 0)
            has_vacuum = sig.get("has_schema_vacuum", False)
            aeo = sig.get("aeo_opportunity_score", 0)
            comp = sig.get("competitor_to_beat", {}) or {}
            competition_level = sig.get("competition", "medium")

            comp_str = f"{comp.get('domain', '')} pos {comp.get('position', '?')}" if comp.get("domain") else "UNCOVERED"
            vol_str = f"{vol:,}/mo" if vol else "unknown"

            flags = []
            if not comp.get("domain"):
                flags.append("UNCOVERED QUERY — zero major competitor, write FIRST")
            if has_vacuum:
                flags.append("SCHEMA VACUUM — free rich result with correct markup")
            if aeo >= 80:
                flags.append(f"AEO {aeo} — AI overview target, needs answer-first H2s + ≥10 FAQs")

            line = f'- "{kw}" | vol: {vol_str} | competition: {competition_level} | priority: {priority} | competitor: {comp_str}'
            lines.append(line)
            if flags:
                lines.append(f"  ⚡ {' | '.join(flags)}")

        lines.append("\nORDERING RULE: Output articles sorted by SEO priority:")
        lines.append("  1. UNCOVERED queries first (no competition = easiest page-1 ranking)")
        lines.append("  2. SCHEMA VACUUM articles next (free rich result if schema is correct)")
        lines.append("  3. High AEO score (≥80) articles next")
        lines.append("  4. Remaining by keyword volume descending")
        lines.append("The first article in your JSON array should be the highest SEO priority.")

        return "\n".join(lines)

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        topic = agent_input.get("topic") or state.topic or ""

        kw_map = (
            agent_input.get("keyword_map")
            or agent_input.get("keyword_data", {}).get("keyword_map")
            or state.get(StateKeys.KEYWORD_MAP, {})
            or {}
        )

        kw_groups = kw_map.get("keyword_groups", [])
        if not kw_groups:
            print(f"  [!]  No keyword_groups — building enriched fallback for {topic}")
            trend_state = state.get(StateKeys.TREND_DATA, {}) or {}
            raw = trend_state.get("raw_data", {}) or {}
            paa = (raw.get("paa_questions") or [])[:8]
            related = (raw.get("related_searches") or [])[:8]

            kw_groups = self._build_fallback_keyword_groups(topic)

            if paa:
                kw_groups.append({
                    "group_name": f"{topic} FAQs from SERPs",
                    "primary_keyword": f"{topic} questions",
                    "supporting_keywords": [
                        str(p) if not isinstance(p, dict) else p.get("question", "")
                        for p in paa
                    ],
                    "intent": "informational",
                    "estimated_volume": "medium",
                    "competition": "low",
                    "opportunity_score": 75,
                })

            if related:
                kw_groups.append({
                    "group_name": f"{topic} Related Topics",
                    "primary_keyword": f"{topic} related",
                    "supporting_keywords": related,
                    "intent": "informational",
                    "estimated_volume": "medium",
                    "competition": "medium",
                    "opportunity_score": 60,
                })

            kw_map = {**kw_map, "keyword_groups": kw_groups}

        intel_brief = state.get(StateKeys.INTELLIGENCE_BRIEF, {}) or {}
        intel_summary = self._build_intelligence_summary(intel_brief)

        # Rising queries from trend data
        trend_state = state.get(StateKeys.TREND_DATA, {}) or {}
        raw_trends = (trend_state.get("raw_data", {}) or {}).get("trends", {}) or {}
        rising_queries = raw_trends.get("rising_queries", []) or []
        if not rising_queries:
            serp_insights = (trend_state.get("raw_data", {}) or {}).get("serp_based_insights", {}) or {}
            rising_queries = serp_insights.get("assumed_rising_queries", []) or []
        rising_block = self._build_rising_queries_block(rising_queries)
        if rising_queries:
            print(f"  {len(rising_queries)} rising queries found ({len([q for q in rising_queries if any(w in q.lower() for w in self._TIMELY_WORDS)])} timely)")

        # Enrich keyword groups with real volumes from intelligence brief signals
        if intel_brief:
            vol_map = {
                sig.get("primary_keyword", "").lower(): (sig.get("volume") or {}).get("avg_monthly_searches", 0)
                for sig in intel_brief.get("content_brief_signals", [])
                if sig.get("primary_keyword")
            }
            enriched = 0
            for g in kw_groups:
                pk = g.get("primary_keyword", "").lower()
                real_vol = vol_map.get(pk, 0)
                if real_vol:
                    g["est_monthly_searches"] = real_vol
                    g["estimated_volume"] = "high" if real_vol >= 10000 else ("medium" if real_vol >= 500 else "low")
                    enriched += 1
            if enriched:
                print(f"  Enriched {enriched} keyword groups with real volume data")

        self._expected_min_articles = max(int(len(kw_groups) * 0.6), 5)

        print(f"\n[{self.NAME}] Designing cluster for: {topic}")
        print(f"  {len(kw_groups)} keyword groups, expecting ≥{self._expected_min_articles} articles")

        relevant_facts = []
        try:
            from db.chroma_ops import search_facts
            facts = search_facts(f"{topic} Bangalore", top_k=10)
            relevant_facts = [{"text": f.get("text", "")[:200]} for f in facts]
        except Exception:
            pass

        existing_titles = []
        try:
            from db.graph_ops import load_graph, get_nodes_by_type
            G = load_graph()
            existing_articles = get_nodes_by_type(G, "article")
            existing_titles = [a.get("label", "") for a in existing_articles[:15]]
        except Exception:
            pass

        try:
            prompt_template = open("prompts/content_architect.md", encoding="utf-8").read()
        except FileNotFoundError:
            prompt_template = "You are a content strategist. Design a hub-spoke content cluster. Return JSON only."

        retry_clause = ""
        if self._retry_attempt > 1 and self._retry_problems:
            retry_clause = (
                "\n\n[!] PREVIOUS RESPONSE WAS INVALID:\n"
                + "\n".join(f"  - {p}" for p in self._retry_problems)
                + "\nFix every issue.\n"
            )

        expected_articles = max(len(kw_groups), 8)

        _wc_table = {
            "high":   {"hub": "1200-1500", "spoke": "1000-1200", "sub_spoke": "1000-1200", "faq": "1500-2000"},
            "medium": {"hub": "1200-1500", "spoke": "1000-1200", "sub_spoke": "800-1200",  "faq": "1200-1800"},
            "low":    {"hub": "1200-1500", "spoke": "1000-1200", "sub_spoke": "800-1000",  "faq": "1000-1500"},
        }

        # Build competition-aware word count guidance from keyword groups
        competition_counts = {}
        for g in kw_groups:
            comp = g.get("competition", "medium")
            competition_counts[comp] = competition_counts.get(comp, 0) + 1
        dominant_competition = max(competition_counts, key=competition_counts.get, default="medium")
        if dominant_competition not in _wc_table:
            dominant_competition = "medium"

        word_count_guidance = _wc_table[dominant_competition]

        # Competitor depth floor: if a competitor's fetched page exceeds our table target,
        # beat it by 20% — but never past the hub hard cap (1500). The model already
        # tends to overshoot hub articles; we must not hand it a higher ceiling to chase.
        _HUB_MAX = 1500
        comp_max = max(
            (sig.get("competitor_max_word_count", 0)
             for sig in intel_brief.get("content_brief_signals", [])),
            default=0,
        )
        if comp_max > 1000:
            depth_floor = min(_HUB_MAX, int(comp_max * 1.2))
            # Override hub target if competitor depth exceeds our table guidance
            hub_upper = int(word_count_guidance["hub"].split("-")[-1])
            if depth_floor > hub_upper:
                new_upper = min(_HUB_MAX, depth_floor)
                new_lower = min(new_upper - 200, hub_upper)
                word_count_guidance = dict(word_count_guidance)
                word_count_guidance["hub"] = f"{new_lower}-{new_upper}"
                print(f"  Competitor depth floor: {comp_max}w → hub target raised to {new_lower}-{new_upper}w (capped at {_HUB_MAX})")

        prompt = f"""Design a content cluster for "{topic}" in Bangalore.

KEYWORD STRATEGY ({len(kw_groups)} keyword groups):
{json.dumps(kw_map, indent=2, default=str)[:8000]}
{intel_summary[:3000]}
{rising_block[:1500]}

RELEVANT FACTS:
{json.dumps(relevant_facts, indent=2)[:1500]}

EXISTING ARTICLES (avoid duplication):
{json.dumps(existing_titles, indent=2)[:800]}

REQUIREMENTS:
- At least {expected_articles} articles total.
- 1-2 hub articles, 4-8 spoke articles, 2-4 sub-spoke articles, 1 FAQ article.
- WORD COUNT TARGETS (competition level: {dominant_competition}):
  hub: {word_count_guidance["hub"]} words | spoke: {word_count_guidance["spoke"]} words |
  sub_spoke: {word_count_guidance["sub_spoke"]} words | faq: {word_count_guidance["faq"]} words
  UNCOVERED QUERY articles: add 20% to the target (easier to rank = worth more depth)
- Every article needs: title, slug, type (hub|spoke|sub_spoke|faq), target_keywords,
  word_count_target, outline (H2/H3 list), internal_links, faq_count, notes.
- "total_articles" MUST equal the actual count of articles array items.
- Slugs: lowercase, hyphenated, URL-safe.
{retry_clause}
Return the full cluster plan as JSON."""

        result = call_llm_json(
            prompt,
            system=prompt_template,
            model_role="architect",
            max_tokens=16000,
            cache_namespace=f"{topic}:content_architect{self._retry_suffix()}",
        )

        self._track_llm(result)

        cluster_plan = result.get("parsed", {})
        articles = cluster_plan.get("articles", [])

        # Hard ceiling (and hub floor) per article type — LLM sometimes exceeds the
        # guidance range. These match the upper bounds of _wc_table and the _HUB_MAX
        # competitor depth cap. Hub also gets a floor so it stays in the 1200-1500 band.
        # Absolute safety net regardless of type: GLOBAL_HARD_WORD_CAP (see lead_writer.py).
        _WC_CEILING = {"hub": 1500, "spoke": 1200, "sub_spoke": 1200, "faq": 2000}
        _WC_FLOOR = {"hub": 1200}
        _SECTION_CEILING = {"hub": 10, "spoke": 8, "sub_spoke": 8, "faq": 14}
        for art in articles:
            art_type = art.get("type", "spoke")
            wc_cap = _WC_CEILING.get(art_type, 1500)
            wc_floor = _WC_FLOOR.get(art_type)
            sec_cap = _SECTION_CEILING.get(art_type, 10)
            wc = art.get("word_count_target")
            if isinstance(wc, (int, float)):
                if wc > wc_cap:
                    print(f"  Capping '{art.get('title','?')}' word_count_target {wc} → {wc_cap}")
                    art["word_count_target"] = wc_cap
                elif wc_floor and wc < wc_floor:
                    print(f"  Raising '{art.get('title','?')}' word_count_target {wc} → {wc_floor}")
                    art["word_count_target"] = wc_floor
            outline = art.get("outline") or []
            if len(outline) > sec_cap:
                print(f"  Trimming '{art.get('title','?')}' outline {len(outline)} → {sec_cap} sections")
                art["outline"] = outline[:sec_cap]

        cluster_id = self.cluster_id or create_cluster(topic, topic)
        self.cluster_id = cluster_id

        hub_ids, spoke_ids, faq_ids = [], [], []
        successful_inserts = 0
        failed_inserts = 0

        for art in articles:
            try:
                requested_slug = art.get("slug") or _slugify(art.get("title", ""))
                article_id = create_article(
                    title=art.get("title", "Untitled"),
                    slug=requested_slug,
                    cluster_id=cluster_id,
                    article_type=art.get("type", "spoke"),
                    target_keywords=art.get("target_keywords", {}),
                    outline=art.get("outline", []),
                )
                art["db_id"] = article_id
                successful_inserts += 1

                if art.get("type") == "hub":
                    hub_ids.append(article_id)
                elif art.get("type") == "faq":
                    faq_ids.append(article_id)
                else:
                    spoke_ids.append(article_id)

            except Exception as e:
                failed_inserts += 1
                print(f"  [!]  Insert failed for '{art.get('title','?')}': {e}")

        print(f"  Inserted {successful_inserts}/{len(articles)} articles")

        try:
            update_cluster(
                cluster_id,
                hub_article_ids=json.dumps(hub_ids),
                spoke_article_ids=json.dumps(spoke_ids),
                faq_article_ids=json.dumps(faq_ids),
                cluster_plan=json.dumps(cluster_plan),
                keyword_map=json.dumps(kw_map),
            )
        except Exception as e:
            print(f"  [!]  update_cluster failed: {e}")

        return {
            "cluster_id": cluster_id,
            "cluster_plan": cluster_plan,
            "articles_created": successful_inserts,
            "articles_failed": failed_inserts,
        }