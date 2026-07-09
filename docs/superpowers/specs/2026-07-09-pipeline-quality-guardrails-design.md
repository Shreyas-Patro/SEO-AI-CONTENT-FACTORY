# Pipeline Quality Guardrails — Design

**Date:** 2026-07-09
**Status:** Approved by Shreyas 2026-07-09, ready for implementation plan
**Scope:** Layer 3 writing pipeline (`agents/lead_writer.py`, `agents/rewriter.py`, `agents/brand_auditor.py`, `agents/meta_tagger.py`, `graph/supervisor_node.py`, `prompts/lead_writer.md`, `prompts/brand_voice.md`, `config.yaml`, `db/sqlite_ops.py`)

## Problem

A code-level audit (not just prior docs) found five concrete, still-live root causes behind "articles feel unintelligent, inconsistent, barely SEO optimized, and overshoot word limits." The unifying pattern: the pipeline computes quality signals (word counts, SEO coverage, `needs_rewrite`, semantic coverage) but very few of them are actually read and acted on downstream — a compute-and-forget architecture, not a guardrail architecture.

1. **TL;DR presence is inconsistent.** It's a prompt instruction only (`prompts/lead_writer.md`), with no code-level enforcement or presence check — unlike the FAQ section, which is structurally guaranteed via `_split_faq_section()`/`_build_faq_markdown()`. Measured: 32% of a recent published-article sample have no TL;DR.
2. **Word limits still overshoot.** `lead_writer.py`'s hard word cap (`_truncate_to_word_cap`) truncates the article *body* only, against `GLOBAL_HARD_WORD_CAP`. The FAQ section (every article gets ~8 FAQs, ~450-500 words) is reattached afterward, uncounted, with no final combined-total check. Measured real examples: an article capped at 2000 words landed at 2418 (+21%); one capped at 1200 landed at 1785 (+49%). `agents/rewriter.py` has the identical pattern. `tests/test_lead_writer_faq_survival.py` only asserts FAQ survives truncation — never asserts the final combined word count.
3. **No SEO compliance verification.** `seo_brief`/`seo_intelligence_engine` produce real signals (keyword density plan, recommended schema, PAA questions) injected into the writer prompt as advisory instructions, but nothing downstream checks the final article complied. `_check_semantic_coverage()` computes real coverage data but only logs it. The schema-type classifier (`_infer_schema_type()`) defaults to generic `"Article"` for most real query shapes. Meta title/description lengths are never validated.
4. **No engagement/style guardrail.** `brand_auditor.py`'s five scored dimensions (knowledgeable, conversational, bangalore_native, helpful, specific) are compliance checks, not craft checks — a flat, mechanically-hedged article that cites sources and says "you" enough scores well. Real DB check: readability 35-47 against a 55 floor, fact_check_score 0-0.57 against a 0.85 floor on nearly every recent article, yet every one reaches "ready to publish." The rewrite loop caps at 2 iterations then force-accepts regardless of outcome (`needs_rewrite` fires true on 84% of recent runs and is read by nothing downstream). `rewriter.py` is explicitly a "surgical editor" forbidden from touching anything except the specifically flagged issue — it cannot inject voice or restructure for flow.
5. **Prompt lacks concrete technique.** `prompts/brand_voice.md` asks for "conversational... occasional rhetorical questions" with no concrete, checkable technique — the writer LLM has no specific rule to follow beyond a vague tone description.

## Fixes

### Mechanical fixes (code-level, no LLM rewrite loop, run once per article)

**1. TL;DR — extract-or-retry.** Add `_TLDR_HEADING_RE` (same pattern as the existing `_FAQ_HEADING_RE`) to detect a TL;DR section positioned immediately after the H1 (within the first ~3 paragraphs). If found there, leave as-is. If missing or misplaced, issue one small follow-up `call_llm` call asking only for TL;DR bullets (passes the already-generated body as context, not a full regeneration), then splice the result in directly below the H1. Runs before `_truncate_to_word_cap` so TL;DR can never be a truncation casualty. Mirrored in `rewriter.py`.

**2. Word cap — shrink body budget for FAQ.** In both `lead_writer.py` and `rewriter.py`, before truncating the body:
```python
# existing overshoot multiplier (confirmed 1.15 in current code) stays as-is; only the
# subtraction of faq_word_count and the floor are new
faq_word_count = len(faq_md.split()) if faq_md else 0
hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - faq_word_count
hard_cap = max(hard_cap, 300)  # floor so body is never fully eliminated if FAQ alone is large
```
Truncate the body to this reduced `hard_cap`, so the final published article (TL;DR + body + FAQ) respects the intended ceiling. Add a max-side check to `_validate_output` as a regression safety net (not a normal control path):
```python
if word_count > GLOBAL_HARD_WORD_CAP * 1.1:
    problems.append(f"word_count too high ({word_count}), hard cap not enforced correctly")
```

**3. Meta tag correction.** In `meta_tagger.py`, validate `meta_title` (55-65 chars), `meta_description` (155-160 chars), and primary-keyword presence in the title. Too long → truncate at a word boundary in code. Too short or missing keyword → one corrective re-prompt scoped to just the title/description fields (not the article body), reusing the existing `call_llm_json` call with corrective instructions appended. This runs *after* the supervisor loop has already passed the article — looping a full-article rewrite over a title being a few characters long is wasteful.

### Judgment fixes (stay in the existing iterative rewrite loop, same 2-iteration cap + circuit breaker)

**4. SEO compliance score.** New `seo_score` computed in `brand_auditor._execute()` (which already loads the article and has `pull_seo_brief()` available):
- Reuse `_check_semantic_coverage()` (currently computed in `lead_writer.py` but only logged) — move the call into `brand_auditor.py`.
- PAA-questions-answered — for each `seo_brief.paa_questions_to_answer`, check it (or a close paraphrase) appears as an H2/H3.
- Primary keyword present in the title and opening paragraph.
- Broaden `_infer_schema_type()`'s keyword-prefix classification beyond its current narrow how-to/list/FAQ matching so fewer real query shapes fall through to the generic `Article` default.

```python
seo_score = brand_out.get("seo_score", 1.0)
seo_gap = min_seo - seo_score   # min_seo from config.yaml, default 0.7
```
Added to `supervisor_node.py`'s `needs_fix` condition and the rewrite brief's `priorities` list, same pattern as the existing fact/brand/readability priorities.

**5. Engagement score.** New scoring function in `brand_auditor.py` (or a new `agents/engagement_scorer.py` if it grows large — decide during implementation), following the same composite pattern already used for `brand_score`:
- **Deterministic (40% weight):** a curated banned-AI-phrase list ("in today's fast-paced world," "when it comes to," "unlock the potential," "navigate the landscape," "in conclusion," and similar), penalized the same way em-dashes are today. Paragraph-opening-word repetition (if >40% of paragraphs open with the same word/structure, penalize).
- **LLM rubric (60% weight):** scores hook quality (does the opening earn continued reading beyond just answering the query), sentence-rhythm variety, and overall "would a human keep reading this" judgment, 1-10.

Stored as `engagement_score` on the article — independent from `brand_score`, not folded in, so it's visible and reasoned about on its own rather than averaged away.
```yaml
quality:
  min_engagement_score: 6.5
```
`supervisor_node.py` gets `engagement_gap = min_engagement - engagement_score`, same rewrite-loop treatment.

**6. Gate behavior — hard block on exhaustion.** The circuit breaker in `supervisor_node.py` currently force-accepts after 2 iterations with no progress ("MAX ITERATIONS, accepting"). Change: on exhaustion (iteration cap reached, or circuit breaker triggers with no score improvement) while `needs_fix` is still true, set the article to a new terminal state instead of advancing to `meta_tagger`:
```python
article.needs_attention = True
article.blocked_reasons = json.dumps([dim for dim in ("fact_gap","brand_gap","readability_gap","seo_gap","engagement_gap") if gaps[dim] > 0])
```
The article stops advancing through the graph and does not reach publish-ready state until a human resolves it (out of scope for this pass how resolution UI works beyond the minimal badge in fix #7 — that's the next project).

**7. Minimal Output Viewer visibility.** Add a "Needs Attention" status badge and filter to the existing FastAPI Output Viewer article list (`templates/output_viewer.html` + its backing `GET /api/viewer/articles` route in `app.py`), showing `needs_attention` status and a human-readable rendering of `blocked_reasons`. This is not the full paragraph-level verification tab (that's a separate, subsequent project) — just enough that a hard-blocked article is never silently invisible.

**8. Prompt craft update.** Rewrite the relevant section of `prompts/brand_voice.md` (currently just "conversational... occasional rhetorical questions") to give the writer LLM the same rules it will be graded on:
- The banned-phrase list (kept in sync with the engagement scorer's list — deliberately redundant, same pattern as the existing em-dash and superlative-stacking rules being stated in both the prompt and enforced in code).
- An instruction against uniform paragraph-opening structure (vary between a fact-led opener, a question, and a direct statement across consecutive paragraphs).
- A concrete-over-generic rule with a worked example: "the flyover cuts commute to Whitefield by 12 minutes" beats "great connectivity" — one paired example, not an abstract rule alone.

## Data model changes

`articles` table (`db/sqlite_ops.py`):
```sql
ALTER TABLE articles ADD COLUMN seo_compliance_score REAL DEFAULT NULL;
ALTER TABLE articles ADD COLUMN engagement_score REAL DEFAULT NULL;
ALTER TABLE articles ADD COLUMN needs_attention BOOLEAN DEFAULT 0;
ALTER TABLE articles ADD COLUMN blocked_reasons TEXT DEFAULT NULL;  -- JSON array, e.g. ["engagement_gap", "seo_gap"]
```
`needs_attention` is a separate flag rather than a repurposed `current_stage` value, so an article can sit at `current_stage='meta_tagger'` *and* `needs_attention=1` simultaneously — distinguishing this from today's silent force-accept.

`config.yaml` `quality:` block gains:
```yaml
quality:
  min_seo_compliance_score: 0.7
  min_engagement_score: 6.5
```

## Control flow changes

No new graph nodes. `brand_auditor`'s output grows two new fields (`seo_score`, `engagement_score`). `supervisor_node.py`'s `node_supervisor()` reads both alongside the existing `fact_score`/`brand_score`/`readability`, adds `seo_gap`/`engagement_gap` to the `needs_fix` condition and the rewrite brief's `priorities` list — same iteration cap and circuit-breaker mechanics, just two more dimensions. On exhaustion, the only behavior change is: instead of force-accepting, write `needs_attention=1` + `blocked_reasons` and stop advancing. `meta_tagger`'s length correction is a local inline retry inside its own `_execute()` — no loop-back edge needed, still a single node.

## Testing

- `tests/test_lead_writer_tldr_survival.py` — TL;DR detection regex, splice-below-H1 behavior, survival through truncation. Mirrors the existing `test_lead_writer_faq_survival.py`.
- `tests/test_word_cap_with_faq.py` — hard-cap math correctly subtracts FAQ word count; final combined total never exceeds `GLOBAL_HARD_WORD_CAP`; floor behavior when FAQ alone is large.
- `tests/test_meta_tagger_length_correction.py` — title/description truncation and corrective re-prompt paths.
- `tests/test_engagement_scorer.py` — banned-phrase detection, paragraph-opening-repetition detection, composite scoring.
- `tests/test_seo_compliance_checks.py` — broadened schema classifier cases, PAA-coverage check, keyword-in-opening-paragraph check.
- `tests/test_supervisor_needs_attention.py` — `needs_attention` triggers correctly only on genuine exhaustion with a real gap remaining; previously-passing articles are unaffected; `blocked_reasons` correctly lists the failing dimensions.

## Rollout

New articles only — no backfill or reprocessing of existing published content. The `needs_attention` state and badge apply from the first run generated after this ships.

## Explicit non-goals (this pass)

- The in-tool verification/Output Viewer upgrade (paragraph-by-paragraph review UI, live-web verification for unsourced claims) is a separate, subsequent design — deliberately sequenced after this one per user decision (2026-07-09).
- No change to the ingestion pipeline or `fact_verifier` — both were found to already be substantially fixed from the prior (2026-06-06) audit; the one gap found (`needs_rewrite` computed but never read downstream) is addressed here via the `needs_attention` gate, which supersedes the dead `needs_rewrite` flag as the actual blocking signal.
- No wiring of `link_engine` (the disconnected internal-linking engine) — explicitly deferred to its own follow-up project given it's a separate DB/integration with its own risk profile.
- No new LLM-judged dimension beyond `engagement_score` — five existing brand dimensions plus this one is treated as sufficient for now, not expanded further.
