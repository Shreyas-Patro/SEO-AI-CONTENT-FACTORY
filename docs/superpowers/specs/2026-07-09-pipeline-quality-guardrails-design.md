# Pipeline Quality Guardrails — Design

**Date:** 2026-07-09
**Status:** Approved by Shreyas 2026-07-09, ready for implementation plan
**Scope:** Layer 3 writing pipeline (`agents/lead_writer.py`, `agents/rewriter.py`, `agents/brand_auditor.py`, `agents/meta_tagger.py`, `agents/seo_intelligence_engine.py`, `graph/supervisor_node.py`, `graph/edges.py`, `graph/pipeline.py`, `prompts/lead_writer.md`, `config.yaml`, `db/sqlite_ops.py`, `app.py`, `templates/output_viewer.html`)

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
Truncate the body to this reduced `hard_cap`, so the final published article (TL;DR + body + FAQ) respects the intended ceiling. **Correction made during implementation planning:** the original idea of adding this as a `_validate_output` problem was rejected — `LeadWriterAgent.MAX_VALIDATION_RETRIES = 1` (lead_writer.py:197), and `AgentBase.run()` raises `ValidationError` up through the graph node once retries are exhausted (base.py:328-337), which is unhandled at the `node_lead_writer` call site — this would crash the entire pipeline run on the exact regression it's meant to catch, and a retry can't fix a deterministic code bug anyway (it just re-runs the same truncation math against a fresh LLM generation). Use a warning log instead, matching the existing citation-validation pattern (lead_writer.py:448-452):
```python
final_word_count = len(content_clean.split())
if final_word_count > GLOBAL_HARD_WORD_CAP * 1.1:
    print(f"  [lead_writer] WARNING: final word count {final_word_count} exceeds "
          f"{GLOBAL_HARD_WORD_CAP} cap by >10% — hard_cap math regression, check FAQ length")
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

**6. Gate behavior — hard block on exhaustion.** **Correction made during implementation planning (2026-07-09):** the real graph node (`graph/supervisor_node.py::node_supervisor` — confirmed as the function actually wired into `graph/pipeline.py`'s conditional edge, not `graph/edges.py::supervisor_after_audit`, which is dead code imported but never called — see cleanup item below) already sets `status="needs_human_review"` on iteration-cap exhaustion (supervisor_node.py:95). So no new `needs_attention` boolean column is needed — reuse the existing `status` value. What's actually missing: (a) the `needs_fix` condition doesn't yet consider `seo_gap`/`engagement_gap`, (b) nothing records *why* an article was flagged, and (c) nothing surfaces this to the operator (confirmed: `app.py`'s `needs_human_review` count only feeds a per-run aggregate stat on the run-report page, never the Output Viewer's article list or content endpoints). Fix:
```python
if iter_count >= max_iter:
    reasons = [dim for dim, gap in (
        ("fact", fact_gap), ("brand", brand_gap), ("readability", read_gap),
        ("seo", seo_gap), ("engagement", engagement_gap),
    ) if gap > 0]
    update_article(article_id, status="needs_human_review", blocked_reasons=json.dumps(reasons))
```
The article still physically advances to `meta_tagger`/`advance_queue` (no graph-topology change — that stays out of scope, see non-goals), but the operator now has both the flag and the reason.

**7. Minimal Output Viewer visibility.** **Corrected to match actual UI** (the Output Viewer's article picker is a plain `<select>` dropdown of filenames, `templates/output_viewer.html:445`, not a card list): prefix the dropdown option text with a warning marker when `status == 'needs_human_review'`, and add a status chip to the existing frontmatter bar (`.vw-fm-fields`, alongside the existing Slug/Type/Words/Links chips) showing the blocked reasons when the loaded article is flagged. Backing routes `GET /api/viewer/runs/{run_id}/articles` and `GET /api/viewer/articles/{article_id}` (`app.py`) need `status` and `blocked_reasons` added to their SELECT and JSON response. This is not the full paragraph-level verification tab (that's a separate, subsequent project) — just enough that a hard-blocked article is never silently invisible.

**Cleanup (discovered during planning, in scope because it's the exact function this fix touches):** `graph/edges.py::supervisor_after_audit` is a complete, never-called duplicate of `node_supervisor`'s decision logic (confirmed via repo-wide grep — imported in `graph/pipeline.py` but the import is unused there). Delete it so a future maintainer editing quality-gate logic doesn't edit the dead copy by mistake.

**8. Prompt craft update.** **Corrected target:** the vague "conversational... occasional rhetorical questions" line (spec originally said `brand_voice.md`) is actually in the shared `prompts/lead_writer.md`'s "YOUR BRAND VOICE" section (lines 24-32) — this file is loaded for every article regardless of tenant, unlike `brand_voice_alldoors.md`/`brand_voice_vault.md`, which are short formatting/identity blurbs with no craft guidance to begin with. Rewrite that section to give the writer LLM the same rules it will be graded on:
- The banned-phrase list (kept in sync with the engagement scorer's list — deliberately redundant, same pattern as the existing em-dash and superlative-stacking rules being stated in both the prompt and enforced in code).
- An instruction against uniform paragraph-opening structure (vary between a fact-led opener, a question, and a direct statement across consecutive paragraphs).
- A concrete-over-generic rule with a worked example: "the flyover cuts commute to Whitefield by 12 minutes" beats "great connectivity" — one paired example, not an abstract rule alone.

## Data model changes

`articles` table (`db/sqlite_ops.py`):
```sql
ALTER TABLE articles ADD COLUMN seo_compliance_score REAL DEFAULT NULL;
ALTER TABLE articles ADD COLUMN engagement_score REAL DEFAULT NULL;
ALTER TABLE articles ADD COLUMN blocked_reasons TEXT DEFAULT NULL;  -- JSON array, e.g. ["engagement", "seo"]
```
No new status flag — reuses the existing `status='needs_human_review'` value already set by `node_supervisor` on iteration exhaustion (confirmed live in current code, just not surfaced anywhere the operator looks). `blocked_reasons` is the only new column, recording which gap dimensions were still failing when the loop gave up.

`config.yaml` `quality:` block gains:
```yaml
quality:
  min_seo_compliance_score: 0.7
  min_engagement_score: 6.5
```

## Control flow changes

No new graph nodes. `brand_auditor`'s output grows two new fields (`seo_score`, `engagement_score`). `supervisor_node.py`'s `node_supervisor()` reads both alongside the existing `fact_score`/`brand_score`/`readability`, adds `seo_gap`/`engagement_gap` to the `needs_fix` condition and the rewrite brief's `priorities` list — same iteration cap and circuit-breaker mechanics, just two more dimensions. On exhaustion, the only behavior change is: `status="needs_human_review"` (already happens today) now also gets a `blocked_reasons` JSON array alongside it. `meta_tagger`'s length correction is a local inline retry inside its own `_execute()` — no loop-back edge needed, still a single node. `graph/edges.py::supervisor_after_audit` and its now-unused import in `graph/pipeline.py` are deleted.

## Testing

- `tests/test_lead_writer_tldr_survival.py` — TL;DR detection regex, splice-below-H1 behavior, survival through truncation. Mirrors the existing `test_lead_writer_faq_survival.py`.
- `tests/test_word_cap_with_faq.py` — hard-cap math correctly subtracts FAQ word count; final combined total never exceeds `GLOBAL_HARD_WORD_CAP`; floor behavior when FAQ alone is large; warning log fires (doesn't raise) if the cap is somehow still breached.
- `tests/test_meta_tagger_length_correction.py` — title/description truncation and corrective re-prompt paths.
- `tests/test_engagement_scorer.py` — banned-phrase detection, paragraph-opening-repetition detection, composite scoring.
- `tests/test_seo_compliance_checks.py` — broadened schema classifier cases, PAA-coverage check, keyword-in-opening-paragraph check.
- `tests/test_supervisor_blocked_reasons.py` — `blocked_reasons` populated correctly only on genuine exhaustion with a real gap remaining; previously-passing articles are unaffected; reasons list matches the actual failing dimensions.

## Rollout

New articles only — no backfill or reprocessing of existing published content. The `blocked_reasons` column and Output Viewer indicator apply from the first run generated after this ships.

## Explicit non-goals (this pass)

- The in-tool verification/Output Viewer upgrade (paragraph-by-paragraph review UI, live-web verification for unsourced claims) is a separate, subsequent design — deliberately sequenced after this one per user decision (2026-07-09).
- No change to the ingestion pipeline or `fact_verifier` — both were found to already be substantially fixed from the prior (2026-06-06) audit; the one gap found (`needs_rewrite` computed but never read downstream) is superseded by `blocked_reasons` as the actual signal operators will see.
- No wiring of `link_engine` (the disconnected internal-linking engine) — explicitly deferred to its own follow-up project given it's a separate DB/integration with its own risk profile.
- No new LLM-judged dimension beyond `engagement_score` — five existing brand dimensions plus this one is treated as sufficient for now, not expanded further.
