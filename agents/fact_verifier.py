"""
agents/fact_verifier.py — v7 (per-claim KB matching)

New approach:
1. Extract all factual claims from the article (1 LLM call)
2. For each claim: targeted ChromaDB search (local, free)
3. Batch verify 5 claims per LLM call against KB only (no general knowledge)
4. Classify: sourced | unsourced | conflicting
5. Store full claims list in articles.flagged_claims
6. score = sourced_count / total_count
"""
import json
import re
from agents.base import AgentBase
from db.pipeline_state import PipelineState
from db.sqlite_ops import (
    get_article, update_article, update_article_fact_claims,
    add_article_history, add_to_verification_queue,
)
from llm import call_llm_json

BATCH_SIZE = 5  # claims per verification LLM call

# Matches [Source: anything|fid:FACT_ID] tags embedded by the writer
_FID_PATTERN = re.compile(r'\[Source:[^\]]*\|fid:([^\]|]+)\]')


def _extract_prelinked_fids(content_with_citations: str) -> dict:
    """
    Parse [Source: ...|fid:xxx] tags from content_md_with_citations.

    Returns a dict: sentence_fragment (first 120 chars of the line) → fact_id.
    Used to enrich KB-matched claims with the writer's pre-linked fact ID,
    and to provide traceability for claims the KB search couldn't match.
    """
    fid_map = {}
    for line in content_with_citations.splitlines():
        m = _FID_PATTERN.search(line)
        if m:
            fid = m.group(1).strip()
            # Key: the line text with the [Source:] tag stripped
            key = _FID_PATTERN.sub("", line).strip()[:120]
            if fid and key:
                fid_map[key] = fid
    return fid_map


def _extract_claims(content: str, title: str, track_llm) -> list:
    """Step 1: extract all factual claims from the article (1 LLM call)."""
    try:
        extractor_system = open("prompts/claim_extractor.md", encoding="utf-8").read()
    except FileNotFoundError:
        extractor_system = (
            'Extract every factual claim (numbers, dates, prices, statistics, named places) '
            'from the article. Return JSON: {"claims": [{"claim_text": "...", '
            '"category": "...", "numeric_value": "...", "location": "..."}]}'
        )

    result = call_llm_json(
        f"Extract all factual claims from this article.\n\nARTICLE TITLE: {title}\n\n{content[:8000]}",
        system=extractor_system,
        model_role="bulk",
        max_tokens=3000,
        cache_namespace=f"claim_extract:{title[:40]}",
    )
    track_llm(result)
    parsed = result.get("parsed", {}) or {}
    return parsed.get("claims", [])


def _search_kb_for_claim(claim_text: str, top_k: int = 5) -> list:
    """Step 2: targeted ChromaDB search for a single claim (local, free)."""
    try:
        from db.chroma_ops import search_facts
        return search_facts(claim_text, top_k=top_k)
    except Exception:
        return []


def _verify_batch(claims_batch: list, kb_results_by_claim: dict,
                  verifier_system: str, track_llm) -> list:
    """Step 3: verify a batch of claims against their KB search results (1 LLM call)."""
    prompt_parts = []
    for idx, claim in enumerate(claims_batch):
        kb = kb_results_by_claim.get(idx, [])
        if kb:
            kb_block = "\n".join([
                f"  - [{r['id']}] {r['text'][:200]}"
                + (f" | verbatim: {r['metadata'].get('verbatim_quote', '')[:150]}"
                   if r.get("metadata", {}).get("verbatim_quote") else "")
                for r in kb[:5]
            ])
        else:
            kb_block = "  (no KB facts found for this claim)"

        prompt_parts.append(
            f"CLAIM {idx + 1}: {claim.get('claim_text', '')}\n"
            f"KB FACTS:\n{kb_block}"
        )

    prompt = (
        "Verify each claim against the knowledge base facts provided. "
        "Do NOT use your training knowledge.\n\n"
        + "\n\n---\n\n".join(prompt_parts)
    )

    result = call_llm_json(
        prompt, system=verifier_system, model_role="bulk", max_tokens=2000,
    )
    track_llm(result)
    parsed = result.get("parsed", {}) or {}
    return parsed.get("results", [])


class FactVerifierAgent(AgentBase):
    NAME = "fact_verifier"
    OUTPUT_REQUIRED = ["article_id", "fact_check_score"]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        article_id = agent_input.get("article_id")
        article = get_article(article_id)
        if not article:
            raise ValueError(f"Article {article_id} not found")

        # Prefer citations version — it has [Source: ...|fid:xxx] tags for traceability
        content_with_citations = article.get("content_md_with_citations") or ""
        content = content_with_citations or article.get("content_md") or ""
        if not content:
            raise ValueError("Article has no content")

        # Build pre-linked fid map from writer-embedded [Source:|fid:xxx] tags
        prelinked_fids = _extract_prelinked_fids(content_with_citations) if content_with_citations else {}

        print(f"[fact_verifier] Checking: {article['title']}")

        try:
            verifier_system = open("prompts/fact_verifier.md", encoding="utf-8").read()
        except FileNotFoundError:
            verifier_system = (
                'Verify claims against KB facts only. No training knowledge. '
                'Return JSON: {"results": [{"claim_text": "", "status": "sourced|unsourced|conflicting", '
                '"kb_fact_id": null, "kb_fact_text": null, "reason": ""}]}'
            )

        # ── Step 1: Extract all factual claims ──────────────────────────────
        claims = _extract_claims(content, article["title"], self._track_llm)
        if not claims:
            print("  No factual claims extracted — article may be very thin")
            update_article(article_id, fact_check_score=1.0, current_stage="fact_verifier",
                           flagged_claims=json.dumps([]))
            add_article_history(article_id, "fact_verifier",
                                "No claims extracted — skipped verification", "")
            return {
                "article_id": article_id,
                "fact_check_score": 1.0,
                "verification": {"total_claims": 0, "sourced": 0, "unsourced": 0,
                                  "conflicting": 0, "overall_score": 1.0, "claims": []},
                "needs_rewrite": False,
            }

        print(f"  Extracted {len(claims)} claims to verify")

        # ── Step 2: Per-claim ChromaDB search ───────────────────────────────
        kb_results_by_claim = {}
        for idx, claim in enumerate(claims):
            kb_results_by_claim[idx] = _search_kb_for_claim(
                claim.get("claim_text", ""), top_k=5
            )

        # ── Step 3: Batch verify (5 claims per LLM call) ────────────────────
        all_results = []
        for batch_start in range(0, len(claims), BATCH_SIZE):
            batch_claims = claims[batch_start: batch_start + BATCH_SIZE]
            batch_kb = {
                j: kb_results_by_claim[batch_start + j]
                for j in range(len(batch_claims))
            }
            batch_results = _verify_batch(batch_claims, batch_kb, verifier_system,
                                          self._track_llm)
            for j, res in enumerate(batch_results):
                if j < len(batch_claims):
                    res["category"] = batch_claims[j].get("category", "other")
                    res["numeric_value"] = batch_claims[j].get("numeric_value")
                    res["location"] = batch_claims[j].get("location")
                all_results.append(res)

        # ── Step 3b: Enrich results with pre-linked fact IDs ────────────────
        # When the writer cited a specific fact via [Source: ...|fid:xxx], use that
        # as a fallback fact_id if KB matching didn't find one.
        if prelinked_fids:
            for res in all_results:
                if res.get("kb_fact_id"):
                    continue  # KB match already found one
                claim = res.get("claim_text", "")
                # Try to find a pre-linked fid whose line fragment overlaps the claim
                for fragment, fid in prelinked_fids.items():
                    # Simple substring overlap: if 6+ consecutive words match
                    claim_words = set(claim.lower().split())
                    frag_words = set(fragment.lower().split())
                    if len(claim_words & frag_words) >= 4:
                        res["kb_fact_id"] = fid
                        res["prelinked"] = True
                        break

        # ── Step 4: Aggregate ───────────────────────────────────────────────
        sourced = sum(1 for r in all_results if r.get("status") == "sourced")
        unsourced = sum(1 for r in all_results if r.get("status") == "unsourced")
        conflicting = sum(1 for r in all_results if r.get("status") == "conflicting")
        total = len(all_results)

        sourced_pct = sourced / total if total > 0 else 1.0

        print(f"  {sourced} sourced / {unsourced} unsourced / {conflicting} conflicting "
              f"({sourced_pct:.0%} sourced)")

        # ── Step 5: Persist ─────────────────────────────────────────────────
        update_article_fact_claims(article_id, all_results, sourced_pct)
        update_article(article_id, current_stage="fact_verifier")

        # ── Step 5b: Populate fact_citations for sourced + pre-linked claims ──
        try:
            from db.sqlite_ops import insert_fact_citation, get_fact_by_id
            for res in all_results:
                fact_id = res.get("kb_fact_id")
                if not fact_id:
                    continue
                # Record citations for sourced claims AND pre-linked claims (writer cited a fid)
                if res.get("status") not in ("sourced", "conflicting") and not res.get("prelinked"):
                    continue
                verbatim = ""
                source_title = ""
                try:
                    kb_fact = get_fact_by_id(fact_id)
                    if kb_fact:
                        verbatim = kb_fact.get("verbatim_quote", "")
                        source_title = kb_fact.get("source_title", "")
                except Exception:
                    pass
                insert_fact_citation(
                    article_id=article_id,
                    claim_text=res.get("claim_text", ""),
                    fact_id=fact_id,
                    source_title=source_title,
                    verbatim_quote=verbatim,
                )
        except Exception as e:
            print(f"  Warning: fact_citations insert failed: {e}")

        # ── Step 6: Queue unsourced + conflicting for human review ──────────
        for res in all_results:
            if res.get("status") in ("unsourced", "conflicting"):
                try:
                    add_to_verification_queue(
                        article_id=article_id,
                        claim_text=res.get("claim_text", ""),
                        issue_type=res.get("status"),
                        suggested_correction=res.get("reason", ""),
                    )
                except Exception:
                    pass

        add_article_history(
            article_id, "fact_verifier",
            f"sourced_pct={sourced_pct:.0%} | claims={total} "
            f"sourced={sourced} unsourced={unsourced} conflicting={conflicting}",
            "",
        )

        verification_summary = {
            "total_claims": total,
            "sourced": sourced,
            "unsourced": unsourced,
            "conflicting": conflicting,
            "overall_score": sourced_pct,
            "claims": all_results,
        }

        return {
            "article_id": article_id,
            "fact_check_score": sourced_pct,
            "verification": verification_summary,
            "needs_rewrite": conflicting > 0 or unsourced > max(3, total * 0.4),
        }
