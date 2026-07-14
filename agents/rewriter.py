"""
agents/rewriter.py — surgical fixes from auditor / verifier feedback.

Two modes:
  1. fact_fix: replace flagged claims with corrections
  2. brand_fix: rewrite flagged passages preserving facts and structure
"""
import json
from agents.base import AgentBase
from agents.lead_writer import (
    GLOBAL_HARD_WORD_CAP, _truncate_to_word_cap,
    _split_faq_section, _build_faq_markdown, _drop_faqs_duplicating_body_headings,
)
from db.pipeline_state import PipelineState
from db.sqlite_ops import get_article, update_article, add_article_history
from llm import call_llm


REWRITER_SYSTEM = f"""You are a surgical content editor for AllDoors (Bangalore real estate).

You will be given:
1. The current article markdown
2. A list of specific issues to fix

Your job: produce a NEW version of the article with the issues fixed and EVERYTHING ELSE INTACT.

Rules:
- Preserve all H1/H2/H3 structure
- Preserve every internal link (the [anchor](/slug) format)
- Preserve all citations (the [Source: ...] format)
- Preserve the FAQ section verbatim if present
- Preserve the TL;DR block directly under the H1 if present; if the article has no TL;DR, add one there (3-5 bullets, key facts only)
- Only change what the issues say to change
- Keep the article close to its original length — small additions to fix issues are fine,
  but NEVER let the total exceed {GLOBAL_HARD_WORD_CAP} words. If a fix would push the
  article over that limit, trim less-important detail elsewhere to make room.
- Apply all fixes in one pass; return the FULL revised article

Brand voice: knowledgeable, conversational ("you/your"), Bangalore-native, every paragraph has a number/date/name/source, short paragraphs (max 3 sentences)."""


class RewriterAgent(AgentBase):
    NAME = "rewriter"
    OUTPUT_REQUIRED = ["article_id", "fixes_applied"]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        article_id = agent_input["article_id"]
        article = get_article(article_id)
        if not article:
            raise ValueError(f"Article {article_id} not found")

        content = article.get("content_md", "")
        if not content:
            raise ValueError(f"Article {article_id} has no content yet")

        fact_issues = agent_input.get("fact_issues", []) or []
        brand_issues = agent_input.get("brand_issues", []) or []
        readability_score = agent_input.get("readability_score", 0)
        brief = agent_input.get("rewrite_brief") or {}
        priorities = brief.get("priorities", [])
        priority_block = "\n".join(
    f"- [{p['severity'].upper()}] {p['dimension']}: {p['instruction']}"
    for p in priorities
)
        if not fact_issues and not brand_issues:
            print(f"[rewriter] No issues — skipping")
            return {"article_id": article_id, "fixes_applied": 0, "skipped": True}

        print(f"[rewriter] {article['title']} — "
              f"{len(fact_issues)} fact issues, {len(brand_issues)} brand issues")

        # -- Build the issues block --
        issues_text = []
        for c in fact_issues[:15]:
            claim = c.get("claim_text", "")
            issue = c.get("issue_type", "?")
            fix = c.get("suggested_correction", "")
            issues_text.append(f"FACT ISSUE [{issue}]: \"{claim}\"\n  → fix: {fix or 'remove or correct with citation'}")

        for p in brand_issues[:15]:
            orig = p.get("original_text", "")
            dim = p.get("dimension", "?")
            rewrite = p.get("suggested_rewrite", "")
            issues_text.append(f"BRAND ISSUE [{dim}, score {p.get('score','?')}]: \"{orig}\"\n  → rewrite: {rewrite}")

        if readability_score and readability_score < 55:
            issues_text.append(
                f"READABILITY: Flesch reading ease is {readability_score} (target ≥55). "
                f"Shorten sentences, use plainer words. Aim for grade 10."
            )

        prompt = f"""Apply these fixes to the article below.

ARTICLE:
---
{content}
---

ISSUES TO FIX ({len(issues_text)} total):
{chr(10).join(issues_text)}

Return the COMPLETE revised article. Preserve all structure, links, citations, and FAQ section."""

        # Scale headroom to the article's current length instead of a flat
        # 12000 tokens — the rewriter returns the FULL article, so it needs
        # roughly the same budget as the original plus a small fix buffer.
        original_word_count = len(content.split())
        gen_cap = min(GLOBAL_HARD_WORD_CAP, int(original_word_count * 1.15))
        max_gen_tokens = min(6000, max(3000, int(gen_cap * 3)))

        result = call_llm(
            prompt, system=REWRITER_SYSTEM, model_role="writer",
            max_tokens=max_gen_tokens, temperature=0.3, use_cache=False, cache_system=True,
        )
        self._track_llm(result)

        new_content_raw = result["text"]

        # Same dual-save logic as lead_writer — keep DB consistent
        from citation_stripper import strip_citations_with_stats
        new_content_clean, strip_stats = strip_citations_with_stats(new_content_raw)
        new_word_count = len(new_content_clean.split())

        print(f"  Citation stripper: removed {strip_stats.get('total_removed', 0)} markers "
              f"from rewrite")

        # -- Split off the FAQ section before capping the body --
        # Same issue as lead_writer: the rewrite keeps the FAQ section last,
        # so capping the whole article truncates the tail first and silently
        # drops it. Cap the body only, then always reattach a FAQ section
        # rebuilt from the article's persisted faq_json (source of truth),
        # not whatever the rewrite LLM echoed back.
        body_raw, _ = _split_faq_section(new_content_raw)
        body_clean, _ = _split_faq_section(new_content_clean)
        body_word_count = len(body_clean.split())

        # -- Drop FAQs that just restate a body section, before they count
        # toward the FAQ word budget below --
        faqs = json.loads(article.get("faq_json", "[]") or "[]")
        faqs = _drop_faqs_duplicating_body_headings(body_clean, faqs)

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        faq_word_count = len(_build_faq_markdown(faqs).split()) if faqs else 0
        hard_cap = max(GLOBAL_HARD_WORD_CAP - faq_word_count, 300)
        if body_word_count > hard_cap:
            print(f"  Hard cap: {body_word_count} body words > {hard_cap} "
                  f"(reserving {faq_word_count} for FAQ) -- truncating rewrite body")
            body_raw, body_clean = _truncate_to_word_cap(
                body_raw, body_clean, hard_cap
            )
            body_word_count = len(body_clean.split())
            print(f"  Truncated body to {body_word_count} words")

        faq_md = _build_faq_markdown(faqs)
        if faq_md:
            new_content_clean = body_clean.rstrip() + "\n\n" + faq_md
            new_content_raw = body_raw.rstrip() + "\n\n" + faq_md
        else:
            new_content_clean = body_clean
            new_content_raw = body_raw
        new_word_count = len(new_content_clean.split())
        if new_word_count > GLOBAL_HARD_WORD_CAP * 1.1:
            print(f"  [rewriter] WARNING: final word count {new_word_count} exceeds "
                  f"{GLOBAL_HARD_WORD_CAP} cap by >10% after FAQ reattachment — "
                  f"hard_cap math regression, investigate before next run")

        update_article(
            article_id,
            content_md=new_content_clean,
            content_md_with_citations=new_content_raw,
            word_count=new_word_count,
            faq_json=json.dumps(faqs),
            current_stage="rewriter",
        )

        # -- Validate no citations leaked into the clean version --
        from citation_stripper import validate_no_citations
        try:
            validate_no_citations(new_content_clean, article_id)
        except ValueError as e:
            print(f"  [rewriter] WARNING: {e}")

        add_article_history(
            article_id, "rewriter",
            f"Applied {len(fact_issues)} fact + {len(brand_issues)} brand fixes "
            f"(stripped {strip_stats.get('total_removed', 0)} citations)",
            new_content_clean[:500],
        )

        print(f"  [ok] Rewrite complete — {new_word_count} words")

        return {
            "article_id": article_id,
            "fixes_applied": len(fact_issues) + len(brand_issues),
            "new_word_count": new_word_count,
        }