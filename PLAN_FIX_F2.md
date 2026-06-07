# Fix F2 — Redesign Fact Verifier: Per-Claim KB Matching
**Priority:** P0  
**Audit Finding:** Issues C1, C2, C3, C4  
**Files Changed:** `agents/fact_verifier.py`, `prompts/fact_verifier.md` (new), add `prompts/claim_extractor.md` (new file)  
**API Calls Made by Fix:** More LLM calls per article (1 extraction + ~N/5 verification batches vs 3 chunks). Uses `model_role="bulk"` (cheapest model).  
**Estimated Time:** 2 hours  
**Depends On:** F1 (verbatim_quote stored in ChromaDB metadata — enables showing source quotes)

---

## Problem

The current verifier:
1. Retrieves 15 KB facts by article title (too broad, not per-claim)
2. Splits article into 3 chunks and verifies each chunk against "KB OR general knowledge"
3. Returns a vague `overall_score` averaged across chunks, defaulting to 0.7 on failure

This produces: false positives (hallucinated numbers that sound plausible pass), false negatives (real sourced facts marked unverifiable because they weren't in the 15 retrieved facts).

The fix: extract every factual claim from the article → for each claim, do a targeted ChromaDB search → classify each claim as sourced, unsourced, or conflicting against the KB only.

---

## New Verification Flow

```
Article text (content_md_with_citations)
    ↓
Step 1: Extract all factual claims (1 LLM call)
    → [{claim_text, category, numeric_value}]  — ~15-30 claims per 2500-word article
    ↓
Step 2: Per-claim ChromaDB search (local, free)
    → For each claim: search_facts(claim_text, top_k=5)
    → [{fact_id, text, metadata.verbatim_quote, distance}]
    ↓  
Step 3: Batch verify claims (5 claims per LLM call, model_role="bulk")
    → Each batch returns per-claim {status, kb_fact_id, kb_fact_text, reason}
    → status: "sourced" | "unsourced" | "conflicting"
    ↓
Step 4: Aggregate + store
    → articles.flagged_claims = full claims JSON
    → articles.fact_check_score = sourced_count / total_count
    → verification_queue: insert unsourced + conflicting claims
    → return needs_rewrite if conflicting > 0 or unsourced_count > threshold
```

---

## Changes

### Step 1 — Create `prompts/claim_extractor.md` (new file)

This prompt extracts factual claims from an article for verification.

```markdown
You are a claim extractor. Your job is to find every specific factual claim in an article.

A factual claim is any sentence or phrase that asserts:
- A specific number (prices, percentages, counts, areas, distances, years)
- A specific date or time period
- A named organisation, place, or institution with an assertion about it
- A statistic or ranking
- A before/after comparison

Do NOT include: opinions, recommendations, general descriptions without specifics, rhetorical questions, internal links, or FAQs that re-state information already captured.

Extract EVERY claim. For an article with 30 specific stats, return 30 claims.

Return ONLY JSON:
{
  "claims": [
    {
      "claim_text": "The exact sentence or phrase containing the claim.",
      "category": "property|rental|infrastructure|lifestyle|legal|finance|other",
      "numeric_value": "the key number if present, e.g. '₹28,000' or '18%' or null",
      "location": "the locality if mentioned, else null"
    }
  ]
}

If the article has no factual claims, return {"claims": []}.
```

---

### Step 2 — Create new `prompts/fact_verifier.md`

Replace the entire existing file:

```markdown
You are a fact checker for Canvas Homes. Your ONLY reference is the knowledge base facts provided below. Do NOT use your training knowledge to verify or refute claims.

For each claim given, check whether a knowledge base fact supports it:
- "sourced": a KB fact directly covers this claim and the numbers/dates are consistent
- "conflicting": a KB fact covers this topic but the numbers or dates differ from the claim  
- "unsourced": no KB fact covers this claim at all

Rules:
- If no KB facts are provided for a claim, mark it "unsourced" — never guess from training data
- "consistent" means within 10% for prices/percentages (rounding/approximation is OK)
- "conflicting" means the article states a significantly different number than the KB fact
- Do not mark a claim "sourced" just because the topic area matches — the specific number or assertion must match

Return ONLY JSON:
{
  "results": [
    {
      "claim_text": "the claim text as given",
      "status": "sourced|unsourced|conflicting",
      "kb_fact_id": "the fact id if sourced or conflicting, else null",
      "kb_fact_text": "the matching KB fact text if applicable, else null",
      "reason": "one sentence explaining the classification"
    }
  ]
}
```

---

### Step 3 — Rewrite `agents/fact_verifier.py`

Replace the entire file with the following:

```python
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
from agents.base import AgentBase
from db.pipeline_state import PipelineState
from db.sqlite_ops import (
    get_article, update_article, add_article_history, add_to_verification_queue,
)
from llm import call_llm_json

BATCH_SIZE = 5  # claims per verification LLM call


def _extract_claims(content: str, title: str, system: str, track_llm) -> list:
    """Step 1: extract all factual claims from the article."""
    try:
        extractor_system = open("prompts/claim_extractor.md", encoding="utf-8").read()
    except FileNotFoundError:
        extractor_system = (
            "Extract every factual claim (numbers, dates, prices, statistics, named places) "
            "from the article. Return JSON: {\"claims\": [{\"claim_text\": \"...\", "
            "\"category\": \"...\", \"numeric_value\": \"...\", \"location\": \"...\"}]}"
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
    """Step 2: targeted ChromaDB search for a single claim."""
    try:
        from db.chroma_ops import search_facts
        results = search_facts(claim_text, top_k=top_k)
        return results
    except Exception:
        return []


def _verify_batch(claims_batch: list, kb_results_by_claim: dict,
                  system: str, track_llm) -> list:
    """Step 3: verify a batch of claims against their KB search results."""
    prompt_parts = []
    for idx, claim in enumerate(claims_batch):
        kb = kb_results_by_claim.get(idx, [])
        kb_block = "\n".join([
            f"  - [{r['id']}] {r['text'][:200]}"
            + (f" | verbatim: {r['metadata'].get('verbatim_quote', '')[:150]}" 
               if r.get('metadata', {}).get('verbatim_quote') else "")
            for r in kb[:5]
        ]) if kb else "  (no KB facts found for this claim)"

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
        prompt, system=system, model_role="bulk",
        max_tokens=2000,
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

        # Use citations version for better context; fall back to clean version
        content = (
            article.get("content_md_with_citations")
            or article.get("content_md")
            or ""
        )
        if not content:
            raise ValueError("Article has no content")

        print(f"[fact_verifier] Checking: {article['title']}")

        try:
            verifier_system = open("prompts/fact_verifier.md", encoding="utf-8").read()
        except FileNotFoundError:
            verifier_system = (
                "Verify claims against KB facts only. No training knowledge. "
                "Return JSON: {\"results\": [{\"claim_text\": \"\", \"status\": \"sourced|unsourced|conflicting\", "
                "\"kb_fact_id\": null, \"kb_fact_text\": null, \"reason\": \"\"}]}"
            )

        # ── Step 1: Extract all factual claims ──
        claims = _extract_claims(content, article["title"], verifier_system,
                                 self._track_llm)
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

        # ── Step 2: ChromaDB search per claim ──
        kb_results_by_claim = {}
        for idx, claim in enumerate(claims):
            kb_results_by_claim[idx] = _search_kb_for_claim(
                claim.get("claim_text", ""), top_k=5
            )

        # ── Step 3: Batch verify ──
        all_results = []
        for batch_start in range(0, len(claims), BATCH_SIZE):
            batch_claims = claims[batch_start: batch_start + BATCH_SIZE]
            batch_kb = {
                j: kb_results_by_claim[batch_start + j]
                for j in range(len(batch_claims))
            }
            batch_results = _verify_batch(batch_claims, batch_kb, verifier_system,
                                          self._track_llm)

            # Merge claim metadata into results
            for j, res in enumerate(batch_results):
                if j < len(batch_claims):
                    res["category"] = batch_claims[j].get("category", "other")
                    res["numeric_value"] = batch_claims[j].get("numeric_value")
                    res["location"] = batch_claims[j].get("location")
                all_results.append(res)

        # ── Step 4: Aggregate ──
        sourced = sum(1 for r in all_results if r.get("status") == "sourced")
        unsourced = sum(1 for r in all_results if r.get("status") == "unsourced")
        conflicting = sum(1 for r in all_results if r.get("status") == "conflicting")
        total = len(all_results)

        sourced_pct = sourced / total if total > 0 else 1.0

        print(f"  {sourced} sourced / {unsourced} unsourced / {conflicting} conflicting "
              f"({sourced_pct:.0%} coverage)")

        # ── Step 5: Persist ──
        update_article(
            article_id,
            fact_check_score=round(sourced_pct, 4),
            flagged_claims=json.dumps(all_results),
            current_stage="fact_verifier",
        )

        # ── Step 6: Queue unsourced + conflicting for human review ──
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
            # needs_rewrite if any numbers conflict OR too many unsourced
            "needs_rewrite": conflicting > 0 or unsourced > max(3, total * 0.4),
        }
```

---

## Test to Run

Create `tests/test_fix_f2_verifier.py`:

```python
"""
F2 test: Verify the new fact_verifier structure works.
Uses mock LLM responses — no real API calls.
"""
import sys, os, json, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch, MagicMock

print("=== F2 Test: Redesigned Fact Verifier ===\n")
passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS {label}")
        passed += 1
    else:
        print(f"  FAIL {label} {detail}")
        failed += 1

# 1. Prompt files exist
check("claim_extractor.md exists",
      os.path.exists("prompts/claim_extractor.md"))
check("fact_verifier.md updated (no 'general knowledge' mention)",
      "general knowledge" not in open("prompts/fact_verifier.md").read()
      if os.path.exists("prompts/fact_verifier.md") else False)

# 2. New fact_verifier.py imports correctly
try:
    from agents.fact_verifier import FactVerifierAgent, _extract_claims, _search_kb_for_claim, _verify_batch
    check("FactVerifierAgent imports", True)
    check("_extract_claims function exists", True)
    check("_search_kb_for_claim function exists", True)
    check("_verify_batch function exists", True)
except ImportError as e:
    check("FactVerifierAgent imports", False, str(e))
    check("_extract_claims function exists", False)
    check("_search_kb_for_claim function exists", False)
    check("_verify_batch function exists", False)

# 3. _search_kb_for_claim returns empty list gracefully when ChromaDB is empty
results = _search_kb_for_claim("property prices in HSR Layout", top_k=5)
check("_search_kb_for_claim returns list", isinstance(results, list))

# 4. Old _chunk_article function should NOT exist in the new file
try:
    from agents.fact_verifier import _chunk_article
    check("OLD _chunk_article removed from verifier", False,
          "_chunk_article still exists — should be removed")
except ImportError:
    check("OLD _chunk_article removed from verifier", True)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F2 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F2 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f2_verifier.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Verification method | 3-chunk LLM, "general knowledge" | Per-claim, KB only |
| LLM calls per article | 3 (fixed) | 1 + ceil(N_claims/5) |
| Score meaning | Vague LLM vibes, 0.7 default | sourced_pct = sourced/total |
| KB lookup | 15 facts from article-title search | 5 facts per individual claim |
| articles.flagged_claims | Never populated | Full claims list with status |
| needs_rewrite trigger | avg_score < 0.85 or flagged > 3 | conflicting > 0 OR unsourced > 40% |
| verification_queue | unsourced + flagged inserted | unsourced + conflicting inserted |
| General knowledge fallback | Used | Removed entirely |
