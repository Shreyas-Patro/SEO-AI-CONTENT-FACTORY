"""
agents/cluster_gap_analysis.py -- ClusterGapAnalysisAgent

Runs once per cluster, BEFORE Layer 3 begins, after a research doc has been
ingested against the run. Makes ONE batched Claude API call for all gap
sections across all articles, stores results in run state as SUPPLEMENTARY_FACTS.
"""
import json
from agents.base import AgentBase
from db.pipeline_state import PipelineState, StateKeys
from db.artifacts import save_artifact


class ClusterGapAnalysisAgent(AgentBase):
    NAME = "cluster_gap_analysis"
    READS_STATE = [StateKeys.CLUSTER_PLAN, StateKeys.INGESTED_FACT_IDS]

    # Section keyword fragments that indicate a critical, high-value section.
    # Critical sections get a lower fact threshold (1 vs 2) for gap detection.
    CRITICAL_TYPES = [
        "price", "cost", "rent", "developer", "connectivity", "metro",
        "possession", "amenities", "bhk", "floor", "size", "invest",
    ]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        from llm import call_llm_json
        from db.sqlite_ops import get_facts_by_run

        topic = agent_input.get("topic") or state.topic
        cluster_plan = state.require(StateKeys.CLUSTER_PLAN)
        tenant_id = getattr(self, "tenant_id", "alldoors")

        # 1. Load all run-scoped facts (single SQL query)
        facts = get_facts_by_run(self.run_id, tenant_id)
        print(f"[gap_analysis] {len(facts)} run-scoped facts loaded for run {self.run_id}")

        if not facts:
            print("[gap_analysis] No run-scoped facts found -- skipping gap fill")
            state.set(StateKeys.SUPPLEMENTARY_FACTS, {})
            result = {
                "supplementary_facts": {}, "gaps_found": 0,
                "facts_from_doc": 0, "supplementary_facts_count": 0,
                "sections_gap_filled": 0,
            }
            save_artifact(self.run_id, "gap_analysis", "output", result)
            return result

        # 2. Build coverage map (local keyword matching, no API)
        coverage = self._build_coverage_map(cluster_plan, facts)

        # 3. Identify gaps (local, no API)
        gaps = self._identify_gaps(coverage, cluster_plan)
        total_gaps = sum(len(v) for v in gaps.values())
        print(f"[gap_analysis] {total_gaps} gap sections across {len(gaps)} articles")

        if not gaps:
            state.set(StateKeys.SUPPLEMENTARY_FACTS, {})
            result = {
                "supplementary_facts": {}, "gaps_found": 0,
                "facts_from_doc": len(facts), "supplementary_facts_count": 0,
                "sections_gap_filled": 0,
            }
            save_artifact(self.run_id, "gap_analysis", "output", result)
            return result

        # 4. ONE batched Claude call for all gaps across the whole cluster
        supplementary = self._batched_gap_fill(topic, facts, gaps, cluster_plan)

        # 5. Persist to state and to disk
        state.set(StateKeys.SUPPLEMENTARY_FACTS, supplementary)

        supp_count = sum(
            len(fact_list)
            for heading_dict in supplementary.values()
            for fact_list in heading_dict.values()
        )
        sections_filled = sum(
            sum(1 for facts_list in headings.values() if facts_list)
            for headings in supplementary.values()
        )

        result = {
            "supplementary_facts": supplementary,
            "gaps_found": total_gaps,
            "facts_from_doc": len(facts),
            "supplementary_facts_count": supp_count,
            "sections_gap_filled": sections_filled,
        }
        save_artifact(self.run_id, "gap_analysis", "output", result)
        print(f"[gap_analysis] Done: {sections_filled} sections filled, {supp_count} headings synthesised")
        return result

    # -- Local helpers (no LLM, no network) ----------------------------------

    def _build_coverage_map(self, cluster_plan: dict, facts: list) -> dict:
        """
        For each article x section heading, collect fact IDs whose content
        contains at least one keyword from the heading (words > 3 chars).
        Returns {slug: {heading: [fact_id, ...]}}
        """
        facts_lower = [(f["id"], f["content"].lower()) for f in facts]
        coverage = {}
        for article in cluster_plan.get("articles", []):
            slug = article.get("slug", "")
            outline = article.get("outline", []) or []
            coverage[slug] = {}
            for heading_raw in outline:
                heading = heading_raw.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading:
                    continue
                kws = [w.lower() for w in heading.split() if len(w) > 3]
                matched = [
                    fid for fid, ftxt in facts_lower
                    if any(kw in ftxt for kw in kws)
                ]
                coverage[slug][heading] = matched
        return coverage

    def _identify_gaps(self, coverage: dict, cluster_plan: dict) -> dict:
        """
        Flag sections with insufficient fact coverage.
        Threshold: critical sections need >= 1 fact; others need >= 2.
        Returns {slug: [heading, ...]} for slugs that have at least one gap.
        """
        gaps = {}
        for article in cluster_plan.get("articles", []):
            slug = article.get("slug", "")
            outline = article.get("outline", []) or []
            article_gaps = []
            for heading_raw in outline:
                heading = heading_raw.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading:
                    continue
                fact_ids = coverage.get(slug, {}).get(heading, [])
                is_critical = any(ct in heading.lower() for ct in self.CRITICAL_TYPES)
                threshold = 1 if is_critical else 2
                if len(fact_ids) < threshold:
                    article_gaps.append(heading)
            if article_gaps:
                gaps[slug] = article_gaps
        return gaps

    # -- Single batched Claude call ------------------------------------------

    def _batched_gap_fill(
        self, topic: str, facts: list, gaps: dict, cluster_plan: dict
    ) -> dict:
        from llm import call_llm_json

        tenant = getattr(self, "company_name", "AllDoors")

        # Condense facts for context -- first 60, truncated to 150 chars each
        facts_condensed = [
            "{}: {}".format(f.get("category", "general"), f["content"][:150])
            for f in facts[:60]
        ]

        # Build gap list with article title context
        articles_by_slug = {
            a.get("slug", ""): a for a in cluster_plan.get("articles", [])
        }
        gap_list = []
        for slug, headings in gaps.items():
            article = articles_by_slug.get(slug, {})
            gap_list.append({
                "article_title": article.get("title", slug),
                "article_slug": slug,
                "gap_sections": headings,
            })

        system = (
            "You are a research assistant for {} (Bangalore real estate).\n"
            "Given known facts from a research document and a list of article outline sections\n"
            "that have insufficient fact coverage, synthesise supplementary facts for those sections.\n"
            "\nRules:\n"
            "- Only synthesise facts reasonably knowable about this topic in Bangalore.\n"
            "- Do NOT invent specific statistics, percentages, or report names.\n"
            "- Use British Indian English: flat not apartment, lakh/crore not million.\n"
            "- NEVER use em-dashes.\n"
            "- Return STRICT JSON matching this schema exactly:\n"
            '{{\n  "supplementary_facts": {{\n    "article-slug": {{\n      "Section Heading": ["fact sentence 1", "fact sentence 2"]\n    }}\n  }}\n}}'
        ).format(tenant)

        facts_text = "\n".join(facts_condensed)
        gaps_text = json.dumps(gap_list, indent=2)
        prompt = (
            "Topic: {}\n\n"
            "KNOWN FACTS FROM RESEARCH DOCUMENT ({} total, first 60 shown):\n"
            "{}\n\n"
            "ARTICLES WITH GAP SECTIONS (sections marked for supplementary fact synthesis):\n"
            "{}\n\n"
            "For each gap section, provide 2-3 specific, grounded supplementary facts about\n"
            "{} in Bangalore. Return strict JSON only."
        ).format(topic, len(facts), facts_text, gaps_text, topic)

        result = call_llm_json(
            prompt,
            system=system,
            model_role="bulk",
            max_tokens=4000,
        )
        self._track_llm(result)
        parsed = result.get("parsed", {}) or {}
        return parsed.get("supplementary_facts", {})
