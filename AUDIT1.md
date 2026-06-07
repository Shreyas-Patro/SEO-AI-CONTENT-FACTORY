# Audit: Fact Grounding, Ingestion Quality & Verification Redesign

**Date:** 2026-06-06  
**Scope:** Layer 3 writing quality, ingestion pipeline, fact verification, scoring, and output viewer  
**Status:** Read-only audit — no code changed

---

## Table of Contents

1. [System Map (how it actually works today)](#1-system-map)
2. [Issue A — Ingestion: paraphrase destroys fidelity](#2-issue-a--ingestion-paraphrase-destroys-fidelity)
3. [Issue B — Lead Writer: hallucinated gap-fill is legalized](#3-issue-b--lead-writer-hallucinated-gap-fill-is-legalized)
4. [Issue C — Fact Verifier: verifies against "general knowledge" not the research doc](#4-issue-c--fact-verifier-wrong-verification-source)
5. [Issue D — Scoring: meaningless number](#5-issue-d--scoring-meaningless-number)
6. [Issue E — Verification Queue: exists but is orphaned](#6-issue-e--verification-queue-exists-but-is-orphaned)
7. [Issue F — No traceability from article claim to source document](#7-issue-f--zero-traceability)
8. [What the redesign needs to do](#8-what-the-redesign-needs-to-do)
9. [Proposed changes, file by file](#9-proposed-changes-file-by-file)
10. [Schema additions needed](#10-schema-additions-needed)
11. [Priority order for implementation](#11-priority-order-for-implementation)

---

## 1. System Map

Here is how data actually flows today, with problem points marked:

```
Research doc (.md/.pdf/.docx)
    ↓
ingestion/extract.py          — raw text extraction (OK)
    ↓
ingestion/chunk.py            — RecursiveCharacterTextSplitter 500 chars (PROBLEM A1)
    ↓
ingestion/pipeline.py         — one LLM call per chunk
                              — prompt says "paraphrase to 1 sentence" (PROBLEM A2)
                              — verbatim text discarded after paraphrase (PROBLEM A3)
    ↓
SQLite: facts.content         — paraphrase only stored, no original quote
ChromaDB: facts collection    — embeds the paraphrase
    ↓
agents/lead_writer.py
  _pull_kb_facts()            — semantic search using article title + outline headings (PROBLEM B1)
  _identify_fact_gaps()       — finds sections with no KB match
  _batched_gap_fill()         — LLM GENERATES estimates for gaps (PROBLEM B2)
  _format_facts_block()       — mixes KB facts and generated estimates in writer prompt
    ↓
call_llm() → article content  — writer uses KB facts AND gap-fill estimates (PROBLEM B3)
  content_md_with_citations   — [Source: filename] markers in text
  content_md (clean)          — markers stripped, used for display/download
    ↓
agents/fact_verifier.py
  search_facts(title, top_k=15) — retrieves 15 loosely-related facts (PROBLEM C1)
  LLM verifies "against KB or general knowledge" (PROBLEM C2)
  chunks article into 3 pieces, verifies each independently (PROBLEM C3)
  returns avg_score, defaults to 0.7 on parse failure (PROBLEM D1)
    ↓
verification_queue             — flagged claims inserted but never shown with resolve button
articles.fact_check_score      — average of chunk scores (PROBLEM D2)
articles.flagged_claims        — column exists but is NEVER POPULATED (PROBLEM E4)
    ↓
Output Viewer                  — shows fact_score as bare number, no claim detail (PROBLEM E1)
                               — Issues tab always empty because flagged_claims never written
                               — verification_queue has no resolve/approve UI (PROBLEM E2)
```

---

## 2. Issue A — Ingestion: Paraphrase Destroys Fidelity

**Files:** `ingestion/pipeline.py:173`, `ingestion/chunk.py:8`, `prompts/fact_extractor.md`

### A1 — Chunk size is too small for real estate research docs

`chunk_text()` defaults to `chunk_size=500, chunk_overlap=50`. That is roughly 80-100 words — less than one average paragraph. The `ingest_document()` call passes `chunk_size=800, chunk_overlap=100` which is better, but `chunk_text()` itself defaults to 500/50, so anything calling it directly uses the smaller window.

The deeper problem: character-based chunking has no awareness of document structure. A markdown table:

```
| Location    | 1BHK Rent | 2BHK Rent | YoY Change |
|-------------|-----------|-----------|------------|
| HSR Layout  | ₹18,000   | ₹28,000   | +9%        |
| Koramangala | ₹22,000   | ₹35,000   | +11%       |
```

The header row ends up in chunk N and the data rows in chunk N+1. Chunk N+1 produces facts with no column-name context. Chunk N produces facts with no numeric data. Both are useless or misleading.

### A2 — The extractor paraphrases instead of preserving verbatim text

`prompts/fact_extractor.md` line 3:
> statement: the fact, paraphrased to ~1 sentence

And the inline `FACT_EXTRACTION_SYSTEM` in `ingestion/pipeline.py:40` says the same.

What this does in practice: "The average 2BHK rent in Whitefield as of Q3 2025 per the NestAway market report was ₹32,500 per month" becomes something like "Whitefield 2BHK rents average around ₹32,500 monthly." The date qualifier, the report name, and the precision of "Q3 2025" are often dropped during paraphrasing. The LLM chooses what to keep.

The consequence: when the fact verifier later checks "did the article say ₹32,500 or ₹35,000?", it compares against the paraphrase — not the researcher's original sentence. If the paraphrase dropped "Q3 2025", you lose the ability to catch an article that says "currently ₹32,500" when the actual data point is from Q3 2025 and may be stale.

### A3 — Verbatim source text is permanently discarded

`insert_fact()` in `db/sqlite_ops.py:205` accepts: `content, source_id, source_url, source_title, source_date, category, location, confidence`. There is no `verbatim_quote` field. The original sentence that produced the fact is gone the moment the LLM paraphrases it. There is no way to reconstruct "what exactly did the research doc say about this."

### A4 — Filter drops non-numeric facts the researcher deliberately wrote

`prompts/fact_extractor.md`:
> Drop: Marketing language, opinions, vague claims. Facts with no specifics (e.g. "the area is nice").

If a researcher writes "The area has excellent schools nearby including Inventure Academy and Stonehill International", this is likely filtered out as having "no specifics" (no price or number). But it is a verifiable, useful fact. The filter is calibrated only for numeric claims and silently discards qualitative research notes.

### A5 — Plausibility check samples only 50 facts and does not store chunk context

The plausibility check at `ingestion/pipeline.py:246` samples `all_facts[:50]`. If a run ingests 300 facts, 250 are never plausibility-checked. Also, each plausibility check is done without the surrounding chunk text, so the LLM has no context to assess whether a number is reasonable ("₹500 rent" means something very different for a small shop vs a 3BHK flat).

---

## 3. Issue B — Lead Writer: Hallucinated Gap-Fill Is Legalized

**Files:** `agents/lead_writer.py:40` (GAP_FILL_SYSTEM_TEMPLATE), `agents/lead_writer.py:386` (_batched_gap_fill)

### B1 — KB retrieval is too generic, not targeted to what the article will claim

`_pull_kb_facts()` at `lead_writer.py:312` runs queries:
```
[primary_kw, f"{primary_kw} Bangalore", topic]
+ first 15 outline headings joined with topic
```

This is breadth-first retrieval. You get up to 50 loosely-related facts but they are not matched to individual article sections. The writer's prompt receives fact #23 about "HSR rental trends" while it is writing the "Property Appreciation" section, and either ignores it or force-fits it. There is no guarantee that the facts retrieved correspond to the claims the article will need to make.

### B2 — Gap-fill is LLM-generated hallucination, explicitly permitted by the pipeline

When `_identify_fact_gaps()` finds outline sections with no matching KB text, `_batched_gap_fill()` calls an LLM with:

```
GAP_FILL_SYSTEM_TEMPLATE:
  "IMPORTANT: These facts are for editorial guidance only.
   The writer MUST label any fact from this response as 'approximate' or 'estimated'"
```

This call produces numbers like "the typical monthly rent for a 2BHK in this area is around ₹30,000-₹35,000" — not from any research document, but from the LLM's training data. These estimates get injected into the writer's prompt in the `_format_facts_block()` next to real KB facts, just labeled `[ESTIMATE]`.

The result: an article can contain "The average 2BHK rent in Hebbal is approximately ₹35,000 per month as of 2026 (local market estimates)" — a number from the LLM's training data, formatted to look like a cited claim.

### B3 — No post-generation check that the writer used only KB-sourced facts

After writing, the pipeline calls `citation_stripper.strip_citations_with_stats()` which removes `[Source: ...]` markers to produce `content_md`. There is no step that:
- Checks whether every statistic in the article has a `[Source:]` marker referencing a real KB fact
- Checks whether any `[ESTIMATE]` markers survived into the published version
- Counts how many facts in the article have KB backing vs. are from the writer's training data

The `content_md_with_citations` is stored for the fact verifier, but the fact verifier does not parse the `[Source:]` markers — it runs its own extraction on the text.

### B4 — The outline is architect-generated, not research-doc-driven

The content architect (`agents/content_architect.py`) generates article outlines from keyword groups and SERP data. It consults the KB for context (`search_facts(f"{topic} Bangalore", top_k=10)`) but the outline structure is primarily driven by SEO opportunity, not by what the research documents actually cover.

This means sections may be architected for which no research data exists. A section like "## Infrastructure Plans for 2027" may appear in the outline because it is SEO-relevant — but if the researcher's document has no data on 2027 infrastructure, the writer will use gap-fill or hallucinate.

---

## 4. Issue C — Fact Verifier: Wrong Verification Source

**Files:** `agents/fact_verifier.py:69`, `prompts/fact_verifier.md`

### C1 — Verifies against "general knowledge", not the research document

`prompts/fact_verifier.md` line 10:
> verify against KB or general knowledge

"General knowledge" means the LLM's training data. The LLM does not know that your research document says "HSR Layout 2BHK rents: ₹28,000" — it knows from training data that HSR Layout is an expensive area. This is not verification; it is the LLM guessing whether the number sounds right.

### C2 — KB context is 15 facts retrieved by article title, not by individual claims

```python
facts = search_facts(article["title"], top_k=15)
kb_context = "\n".join([f"- KB: {f['text'][:200]}" for f in facts])
```

One query on the article title returns 15 broadly-related facts. These facts are then used as context for verifying every claim in the entire article — a property prices section, a connectivity section, a schools section, and a FAQ section all share the same 15 facts as reference material.

A specific claim like "Whitefield has 3 tier-1 hospitals within 2km" will not have a matching KB fact in those 15 results (which were retrieved for the article title "Whitefield Real Estate Guide 2026"), so the verifier calls it `unverifiable`. The fact may actually be in the KB if you searched "Whitefield hospital healthcare", but it was never looked up.

This produces false positives (real facts marked unverifiable because KB wasn't queried correctly) and false negatives (hallucinated facts marked verified because they sound plausible to the LLM).

### C3 — Article split into 3 chunks loses intra-article consistency

`_chunk_article(content_md, target_chunks=3)` splits by paragraph count into 3 roughly equal sections. A claim about property prices in section 1 and a conflicting claim in section 3 will never be compared against each other — each chunk is verified independently.

### C4 — Score defaults to 0.7 on parse failure

```python
chunk_scores.append(
    verification.get("summary", {}).get("overall_score", 0.7)
)
```

If the LLM returns malformed JSON for a chunk (which happens), the chunk gets 0.7. An article where all 3 chunks fail to parse returns `avg_score = 0.7`. The `needs_rewrite` threshold is `avg_score < 0.85`, so this article does not trigger rewrite. A broken verifier run silently "passes" the article.

---

## 5. Issue D — Scoring: Meaningless Number

**Files:** `agents/fact_verifier.py:93`, `db/sqlite_ops.py:119`, `dashboard_components/output_viewer.py:199`

### D1 — `fact_check_score` is an average of LLM vibes

The stored `articles.fact_check_score` is:
```
average(chunk_scores)
  where each chunk_score = LLM-assigned "overall_score" for 1/3 of article
                         = 0.7 default on LLM failure
```

This number does not answer any meaningful question:
- What % of claims in this article came from the research document? (Unknown)
- How many claims have no KB source? (Unknown)  
- How many numbers in this article differ from what the KB says? (Unknown)

### D2 — Score is visible in the UI but completely unactionable

`output_viewer.py:199` shows `c2.metric("Fact", f"{fs:.2f}")`. A human looking at "Fact: 0.87" has no idea what it means. It does not link to which claims passed or failed. It does not tell you whether 0.87 means "13% of claims are wrong" or "the LLM felt 87% confident about this article." It communicates nothing.

### D3 — `needs_rewrite` threshold is arbitrary

```python
"needs_rewrite": avg_score < 0.85 or flagged > 3
```

`avg_score < 0.85` would trigger on "87 claims verified, 13 flagged" and also on "LLM returned 0.84 vibes score for a perfectly sourced article." There is no relationship between this threshold and actual article quality or sourcing.

---

## 6. Issue E — Verification Queue: Exists but Is Orphaned

**Files:** `db/sqlite_ops.py:447`, `dashboard_components/ingestion_view.py:121`, `dashboard_components/article_review.py:109`

### E1 — The queue is populated from two sources but humans cannot act on it

`add_to_verification_queue()` is called from:
- `ingestion/pipeline.py:263` — plausibility-failed facts during ingestion
- `agents/fact_verifier.py:99` — flagged/unverifiable claims from articles

The table schema has the right shape: `claim_text`, `issue_type`, `suggested_correction`, `status`, `resolved_by`, `resolved_at`.

`resolve_verification()` exists at `db/sqlite_ops.py:469` but is never called from any UI anywhere in the codebase.

### E2 — Ingestion view shows queue items but has no action buttons

`ingestion_view.py:126` renders each pending item with just `st.write(v["claim_text"])` and `st.caption(f"Suggested: {v['suggested_correction']}")`. No button. No resolution. No way to dismiss. No link to the article the claim came from.

### E3 — `flagged_claims` column in the articles table is never populated

`article_review.py:109`:
```python
flagged = article.get("flagged_claims") or []
```

`fact_verifier.py` never writes to `articles.flagged_claims`. It writes to `verification_queue` (separate table) and updates `articles.fact_check_score` (a single number). The "⚠️ Issues" tab in the article review always renders "No flagged claims" regardless of how many verification queue entries exist for that article. This is a broken UI.

### E4 — No link between verification queue and article ID in the UI

Queue entries have `article_id` in the schema, but the ingestion_view only shows a flat list of pending items with no grouping by article and no link to open the relevant article.

---

## 7. Issue F — Zero Traceability

This is the core of what you described: there is no way to verify that what is written in an article came from the exact research document.

### What the traceability chain should look like

```
Article claim: "Property prices in Hebbal rose 22% in FY2025"
    → tracked to Fact ID: fact-abc123 (from ChromaDB)
    → stored in SQLite: facts table, source_id → sources table
    → sources.title = "hebbal_research.md"
    → facts.verbatim_quote = "Hebbal witnessed 22% price appreciation in
       FY2024-25, driven by airport proximity and ORR connectivity"
```

With this chain, a human reviewer can open the research doc, find that exact sentence, and confirm the article stated it correctly (FY2024-25, not FY2025).

### What you actually have

```
Article claim: "Property prices in Hebbal rose 22% in FY2025"
    → [Source: hebbal_research.md] marker in content_md_with_citations
    → The [Source:] marker is stripped in content_md
    → No fact_id is recorded for this specific claim
    → Even if you find the research doc, no chunk position is stored
    → Even if you find the fact in the DB, facts.content is a paraphrase
      that may or may not have preserved "FY2024-25" vs "FY2025"
```

There is no mechanism to answer: "Did the researcher's document actually say this number?"

### Why traceability is structurally impossible today

1. The lead writer records which fact_ids were retrieved (via `_mark_facts_used_in_article`) but not which fact_id backed which specific sentence.
2. `[Source: filename]` markers in `content_md_with_citations` are never parsed by the fact verifier — the verifier extracts claims from the clean text independently.
3. Even with a fact_id, `facts.content` is a paraphrase, not the researcher's exact words.
4. There is no `chunk_index` or `verbatim_quote` stored in the facts table.

---

## 8. What the Redesign Needs to Do

### Core principle change

**Currently:** The fact verifier asks "Is this claim plausible according to general knowledge?"  
**Must become:** The fact verifier asks "Was this specific claim found in the research documents we ingested?"

Any claim not found in the research documents must be flagged for human review. The human then marks it as "verified externally" or flags it for removal from the article.

### The six things that must change

**1. Ingestion must store verbatim quotes.**
Every extracted fact needs a `verbatim_quote` field containing the original sentence(s) from the research doc. This is what the human reviewer reads to confirm an article claim is correct. Without it, you can never know what the researcher actually wrote.

**2. Fact extraction must be complete, not filtered.**
Stop dropping facts because they lack numbers. If the researcher wrote it, capture it. The filtering can happen downstream at retrieval time (search returns the most relevant facts), not at extraction time where information is permanently lost.

**3. The fact verifier must verify per-claim, not per-chunk.**
For each factual claim extracted from the article, run a targeted ChromaDB search. Report whether a matching KB fact exists, and if it does, whether the numbers/dates are consistent. Stop using "general knowledge" as a verification source.

**4. "Unsourced" replaces "unverifiable" as the primary flag type.**
A claim is **unsourced** if no KB fact covers it (regardless of whether it sounds plausible). A claim is **conflicting** if a KB fact covers it but the numbers differ. These are different from "unverifiable" (can't tell either way). The pipeline currently conflates these.

**5. The score must be a sourcing coverage metric.**
Replace `fact_check_score` (LLM vibes average) with `sourced_pct` = sourced claims / total claims. This is a meaningful number: 85% means 85% of factual claims in this article have a matching research-doc-backed KB fact. 60% means 40% of claims have no research backing.

**6. The human review loop must be closed.**
Flagged claims must appear in the article review UI with a "Mark as verified" button. A human who independently verified a claim (e.g., checked a third-party source) should be able to clear the flag. An unflagged article should have zero unsourced claims, or all unsourced claims must be human-approved.

---

## 9. Proposed Changes, File by File

### `ingestion/pipeline.py` + `ingestion/chunk.py`

- Increase default chunk size to 1000 chars / 150 overlap to reduce mid-sentence splits
- After the LLM extracts a fact's `statement`, also ask it to extract `verbatim_quote`: the exact sentence(s) from the chunk text that the fact is based on
- Store `verbatim_quote` and `chunk_index` when calling `insert_fact()`
- Soften the extraction filter: capture all claims the researcher made, including non-numeric ones. The "has no specifics" filter should be removed entirely; let retrieval quality decide what's relevant.
- For tables: add a pre-processing step that converts markdown tables to sentence form before chunking (e.g., each row becomes "In [Location], 1BHK rent is ₹X and 2BHK is ₹Y")

### `prompts/fact_extractor.md`

Change the statement instruction:
> **statement**: the fact as stated in the text (preserve key numbers, dates, and qualifiers exactly).  
> **verbatim_quote**: the exact sentence or sentences from the text that state this fact.

Remove the `Drop:` filter for "facts with no specifics." Only drop genuinely empty filler ("this is a great area").

### `agents/fact_verifier.py` — complete redesign

Stop the 3-chunk approach. New flow:

1. Extract a list of all factual claims from the article (numbers, statistics, named prices, dates, percentage changes, named organisations, school/hospital names). One LLM call, returns a JSON array of `{claim_text, category, numeric_value_if_any}`.

2. For each claim, search ChromaDB: `search_facts(claim_text, top_k=5)` — targeted per-claim search.

3. For each claim + top results, call LLM to classify:
   - `sourced`: a KB fact matches this claim (number/date consistent)
   - `unsourced`: no KB fact covers this claim
   - `conflicting`: a KB fact exists but number/date differs
   - Include the matching `fact_id` when status is `sourced` or `conflicting`

4. Store the full claim list into `articles.flagged_claims` as JSON (all claims, with their status).

5. Compute `sourced_pct = sourced_count / total_count` and store as `articles.fact_check_score`.

6. Insert `unsourced` and `conflicting` claims into `verification_queue` (as today) with enhanced fields: `kb_match_fact_id`, `kb_match_verbatim` (the verbatim_quote from the matching fact if status is conflicting).

7. Return `needs_rewrite = True` if any `conflicting` claim exists (numbers are wrong), or `unsourced_count > N` (too many ungrounded claims).

### `prompts/fact_verifier.md`

Replace the current prompt entirely. New structure:

```
You are verifying whether a single factual claim in an article is 
backed by the knowledge base.

CLAIM: [single claim text]

KNOWLEDGE BASE FACTS (top matches from search):
[5 KB facts]

Classify the claim:
- sourced: a KB fact directly supports this claim with consistent numbers/dates
- unsourced: no KB fact covers this claim
- conflicting: a KB fact exists but the numbers or dates differ

Return JSON only:
{
  "status": "sourced|unsourced|conflicting",
  "kb_fact_id": "fact-id if sourced or conflicting, else null",
  "kb_fact_text": "the matching KB fact text if applicable",
  "reason": "one sentence explaining the classification"
}
```

Remove all references to "general knowledge." Do not infer from training data.

### `agents/lead_writer.py`

- Remove `_batched_gap_fill()` or make it a hard opt-in. Gap-fill should not run automatically.
- If gap-fill is kept, move it out of the facts block into a clearly-separated `DO NOT CITE — LLM ESTIMATES ONLY` section at the bottom of the prompt. The writer should be instructed to write "limited data available" rather than using estimates if no KB fact exists for a section.
- Improve `_pull_kb_facts()`: do per-section targeted retrieval, not just bulk queries. For each H2 heading in the outline, run a separate `search_facts(f"{heading} {topic}", top_k=8)` and tag which facts correspond to which section.

### `db/sqlite_ops.py`

Add columns and update functions (schema changes listed in section 10).  
Add `update_article_fact_claims()` helper that writes the full claims JSON to `articles.flagged_claims` and updates the new count columns.

### `dashboard_components/ingestion_view.py`

Wire the resolve button. After each pending verification item, add:
```python
if st.button("✅ Mark resolved", key=f"resolve_{v['id']}"):
    resolve_verification(v["id"], resolved_by="human")
    st.rerun()
```
Group items by `article_id` with a link to open the article.

### `dashboard_components/output_viewer.py` — Add Fact Report tab

Add a new tab to `_render_article_card()`:

**Tab: "🔍 Fact Check"**
- Header metric: `sourced_pct` as a progress bar. Green ≥80%, yellow 60-79%, red <60%.
- Subtitle: "X of Y factual claims are sourced from research documents."
- Expandable list of all claims with status pills: green "sourced", orange "unsourced", red "conflicting".
- For sourced claims: show the matching KB fact text and verbatim_quote from the research doc.
- For unsourced/conflicting claims: show "Mark as verified externally" button (calls `resolve_verification()`).

---

## 10. Schema Additions Needed

### `facts` table — add verbatim quote and chunk tracking

```sql
ALTER TABLE facts ADD COLUMN verbatim_quote TEXT DEFAULT '';
ALTER TABLE facts ADD COLUMN chunk_index INTEGER DEFAULT 0;
ALTER TABLE facts ADD COLUMN chunk_text_raw TEXT DEFAULT '';
```

`verbatim_quote`: exact sentence(s) from the research doc  
`chunk_index`: which chunk (0-indexed) produced this fact  
`chunk_text_raw`: the full raw chunk text (useful for debugging extractions)

### `articles` table — structured fact sourcing columns

```sql
ALTER TABLE articles ADD COLUMN sourced_claims_count INTEGER DEFAULT 0;
ALTER TABLE articles ADD COLUMN unsourced_claims_count INTEGER DEFAULT 0;
ALTER TABLE articles ADD COLUMN conflicting_claims_count INTEGER DEFAULT 0;
ALTER TABLE articles ADD COLUMN total_claims_checked INTEGER DEFAULT 0;
```

The existing `flagged_claims` column is already defined but never populated. The redesigned fact verifier will populate it with the full claims JSON array.

### `verification_queue` table — enhanced human review fields

```sql
ALTER TABLE verification_queue ADD COLUMN claim_location TEXT DEFAULT '';
ALTER TABLE verification_queue ADD COLUMN kb_match_fact_id TEXT DEFAULT '';
ALTER TABLE verification_queue ADD COLUMN kb_match_verbatim TEXT DEFAULT '';
```

`claim_location`: section heading or paragraph number where the claim appears  
`kb_match_fact_id`: the fact that was found to conflict (for conflicting claims)  
`kb_match_verbatim`: the verbatim_quote from that fact so the reviewer sees both side-by-side

---

## 11. Priority Order for Implementation

| Priority | Change | Why |
|----------|--------|-----|
| **P0** | Store `verbatim_quote` in fact extraction | Enables all downstream traceability; nothing else works without this |
| **P0** | Redesign fact verifier: per-claim KB matching, no general knowledge | Core correctness fix; the current verifier is fundamentally inverted |
| **P0** | Populate `articles.flagged_claims` from redesigned verifier | Fixes the broken Issues tab in article review |
| **P1** | Replace `fact_check_score` with `sourced_pct` + count columns | Makes the score mean something human-readable |
| **P1** | Add "Mark as verified" and "Mark conflicting" buttons to verification queue UI | Closes the human review loop for the first time |
| **P1** | Add Fact Check tab to output viewer showing per-claim status | Makes flagged claims visible and actionable |
| **P2** | Disable or hard-quarantine gap-fill in lead_writer | Stops the hallucination pathway; can be done independently |
| **P2** | Improve chunk size and add table-to-sentence preprocessing | Improves extraction completeness for structured research docs |
| **P2** | Soften extractor filter: capture all researcher-written claims | Stops losing non-numeric facts permanently |
| **P3** | Per-section targeted KB retrieval in lead_writer | Better facts reach the writer for the right sections |
| **P3** | Per-sentence `[Source: fact_id]` tracking in article (not just filename) | Full end-to-end traceability chain |
