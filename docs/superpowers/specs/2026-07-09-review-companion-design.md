# Review Companion — Design Spec
**Date:** 2026-07-09
**Status:** Approved
**Branch:** output-verif-and-system-prompt-upgrade

---

## Overview

Today, verifying a generated article means leaving the Output Viewer: copying claims into a separate Google search tab to check facts, and pasting text into a Claude/Gemini chat to sanity-check style. Fact verification inside the tool only ever checks the local knowledge base (`agents/fact_verifier.py` via ChromaDB) — it never checks the live web, which is the real reason the operator still tabs out.

This project adds a **Review Companion**: a button in the existing Output Viewer that runs every claim in the article against both the local KB and the live web, then shows the verdicts as inline color highlights directly on the article the operator is already looking at — with a fixed-position side panel for source, suggested correction, and one-click fixes. It also adds a small, capped version-checkpoint system so corrections aren't a one-way trip.

Style/brand-voice review is explicitly **out of scope** — that's the existing `brand_auditor` pipeline stage's job. This project is about closing the fact-verification gap only.

---

## Goals

- Verify every factual claim in an article against the live web (not just the local KB) from inside the Output Viewer.
- Show verification results as inline highlights directly on the existing rendered-preview pane — no new mode, no layout change when idle.
- Put source + suggested correction in one consistent, fixed location (not a popup that jumps to the click point).
- Let the operator fix a flagged claim with one click (rewrite) or confirm it's fine as-is with one click (no rewrite).
- Let the operator checkpoint article state as a named version (up to 4) and restore/diff against past checkpoints.

## Non-Goals

- Style / brand-voice inline checking (stays with `brand_auditor`).
- Automatic web verification during the pipeline run — this is entirely operator-triggered from the viewer.
- Unlimited version history — hard cap of 4 checkpoints per article.
- Paragraph-level UI/tracking — superseded by claim-level inline highlighting (see "Design History" below).

---

## Design History (for context)

The first pass at this design proposed a paragraph-by-paragraph card list with a separate "Review" mode that replaced the split editor. User feedback rejected this twice during brainstorming:

1. The existing markdown-editor/rendered-preview split view must stay **intact** — no new mode that swaps it out.
2. Highlights should render **inline**, directly on the existing preview pane, color-coded red/yellow/green — not as separate paragraph cards.
3. The inspector should **not** be a popup positioned near the click — it needs one consistent, fixed location on the page. A side-by-side mockup comparison (docked right sidebar vs. bottom drawer) was used to decide; **docked right sidebar** was chosen.
4. Version control was added on top of this: up to 4 named checkpoints per article, explicit "Save as version" action (not automatic on every autosave).

The design below reflects the final, approved shape.

---

## Architecture

Three new pieces layered on the existing FastAPI Output Viewer (`app.py` + `templates/output_viewer.html`), no changes to the pipeline or `agents/fact_verifier.py`:

1. **`agents/web_verifier.py`** (new module, plain callable — not a pipeline `AgentBase` stage, since it's human-triggered, not part of the graph). For a batch of claims: SerpAPI search each claim (reusing the existing per-tenant `serpapi_api_key` from `config.yaml`, same pattern as `agents/competitor_spy.py`) → fetch full text of the top 2-3 organic results via `httpx` → strip HTML to plain text → one LLM call per claim, judging `confirmed` / `contradicted` / `unclear` against the fetched text (falls back to SerpAPI snippets alone if every fetch fails, so one dead link doesn't kill the check) → returns verdict + source URL + supporting quote.

2. **`agents/claim_matcher.py`** (new module). Locates each claim's exact text span inside the article body so it can be highlighted and, later, replaced. Converts the markdown body to plain text with a small regex stripper (headers, `**bold**`, `_italic_`, `[text](url)` links, inline code — mirrors what `marked.js` renders, so the result reads the same as the rendered preview's text), then fuzzy-matches each claim against that plain text (same word-overlap heuristic already used for `prelinked_fids` in `fact_verifier.py`) to find the best-matching contiguous substring. Returns the literal `matched_text` found (or `None` if no confident match) — not offsets, since offsets in the Python-side plain text don't correspond to DOM positions in the browser-rendered HTML anyway. Because `matched_text` is real text that survived markdown-stripping, it reads the same way marked.js will render it, so it can be located again client-side with a plain (non-fuzzy) substring search.

3. **Highlight overlay** (viewer-side JS + one new backend endpoint). "Run Review Companion" calls the backend, which combines KB status (`flagged_claims`, already computed by the pipeline) with a fresh `web_verifier` pass on every claim and `claim_matcher` span lookup, and returns each claim with its `matched_text` and a combined color. The JS does a plain substring search for each claim's `matched_text` inside the preview pane's rendered text nodes and wraps the match in a colored `<span>` highlight — no fuzzy matching needed client-side, since `matched_text` is guaranteed (by `claim_matcher`) to be literal text drawn from the article body.

4. **Docked review sidebar** (new fixed-position column in `output_viewer.html`, appears once Review Companion has run). Clicking a highlighted span fills the sidebar with that claim's status, source, and suggested correction, with "Apply correction" and "Mark as verified" actions.

5. **Version checkpoints** (new table + toolbar control). Explicit "Save as version" button; up to 4 stored `content_md` snapshots per article with restore/diff.

---

## Data Model

Two new tables, added via the existing inline-migration pattern in `db/sqlite_ops.py` (try/except `ALTER TABLE` / `CREATE TABLE IF NOT EXISTS`, same style used for the `fact_citations` migration).

### `web_verifications`

Latest live-web verdict per claim. Overwritten on re-verify (no history kept). Also serves as the 24-hour freshness cache `/review` checks before re-searching a claim — see the cost controls note under Web Verifier Module.

```sql
CREATE TABLE IF NOT EXISTS web_verifications (
    id            TEXT PRIMARY KEY,
    article_id    TEXT NOT NULL,
    claim_key     TEXT NOT NULL,        -- sha1(article_id + claim_text), stable join key
    claim_text    TEXT,
    status        TEXT,                 -- confirmed | contradicted | unclear
    source_url    TEXT,
    source_title  TEXT,
    matched_quote TEXT,
    checked_at    TEXT,
    tenant_id     TEXT NOT NULL DEFAULT 'alldoors',
    UNIQUE(article_id, claim_key)
);
CREATE INDEX IF NOT EXISTS idx_web_verifications_article ON web_verifications(article_id);
```

### `article_versions`

Up to 4 checkpoints per article, oldest-blocks-not-drops when the cap is hit (per operator's explicit choice).

```sql
CREATE TABLE IF NOT EXISTS article_versions (
    id            TEXT PRIMARY KEY,
    article_id    TEXT NOT NULL,
    version_label TEXT,                 -- e.g. "v1", or an operator note
    content_md    TEXT NOT NULL,        -- full snapshot at save time
    created_at    TEXT,
    created_by    TEXT,
    tenant_id     TEXT NOT NULL DEFAULT 'alldoors'
);
CREATE INDEX IF NOT EXISTS idx_article_versions_article ON article_versions(article_id);
```

Application-level rule (not DB-enforced): before inserting a 5th row for an `article_id`, the save endpoint returns `409` with the existing 4 versions listed, so the UI can prompt the operator to delete one first.

### Claim identity

Claims themselves are still not first-class rows (they live in `articles.flagged_claims` as JSON, per the existing `fact_verifier.py` design — unchanged). `claim_key = sha1(article_id + claim_text)` is the stable join key used to correlate a claim across `flagged_claims`, `fact_citations`, and the new `web_verifications`, without touching the claim-extraction pipeline.

---

## Web Verifier Module

`agents/web_verifier.py`:

```python
def verify_claims_on_web(claims: list[dict], tenant_id: str) -> list[dict]:
    """
    For each claim: {"claim_text": str, ...}
    Returns: {"claim_text", "status": "confirmed"|"contradicted"|"unclear",
              "source_url", "source_title", "matched_quote"}
    """
```

Per claim that actually gets a web check (see cost controls below):
1. SerpAPI search (`google-search-results`, already a dependency) using the tenant's configured key.
2. Take top 3 organic results; fetch each with `httpx` (5s timeout each, skip failures — one dead link shouldn't sink the claim).
3. Strip fetched HTML to plain text — reuse the httpx + regex extraction already in `agents/competitor_spy.py::_fetch_competitor_content` (strip `<script>`/`<style>` blocks, strip tags, collapse whitespace). No new dependency.
4. Judge: claim + up to 3 fetched texts (truncated) → `confirmed`/`contradicted`/`unclear`, cite which source, extract the supporting/contradicting quote. **Batched**: up to 5 claims' evidence packed into one LLM call (`_JUDGE_BATCH_SIZE` in `agents/web_verifier.py`), mirroring `agents/fact_verifier.py`'s existing `BATCH_SIZE=5` pattern — cuts LLM call count ~5x relative to one call per claim.
5. If every fetch failed, judge against SerpAPI snippets alone instead — same three statuses, no separate "degraded" state (keeps the UI simple), but the LLM is instructed to note lower confidence in its reasoning (surfaced in `matched_quote`/reason text, not a new field).

**Cost controls (revised after initial real-world use surfaced actual SerpAPI/Anthropic spend as a concern):** the original "always fresh, re-verify everything" design was too expensive in practice. `/review` now applies two rules before calling `verify_claims_on_web` at all:
- **Skip claims the local KB already sourced.** A claim with `kb_status == "sourced"` never gets a web check — no SerpAPI search, no judge call. It renders green on the KB citation alone (a KB-sourced claim doesn't need a redundant live check). Only `unsourced`/`conflicting` claims — the ones a web check can actually add value for — get searched.
- **Reuse a still-fresh cached result.** Before searching a claim, `/review` checks `web_verifications` for an existing row less than 24 hours old (`_WEB_VERIFICATION_FRESHNESS_HOURS` in `app.py`) and reuses it instead of re-searching. Repeated clicks on an unedited article within the same day cost nothing extra for claims already checked.

Only claims that clear both filters (KB-unsourced/conflicting AND no fresh cached result) get a real SerpAPI search + judge call. Cost/latency now scales with the number of claims actually needing a fresh check, not the article's total claim count; the UI must still show a clear in-progress state (see below) since a fully-cold review of an article with many unsourced claims can still take a while.

---

## API Endpoints (new, added to `app.py`)

### `POST /api/viewer/articles/{id}/review`
Runs the full pass. Reads current claims from `articles.flagged_claims` (KB status), calls `verify_claims_on_web` for all of them, upserts `web_verifications`, runs `claim_matcher` to locate each claim's span, computes each claim's combined color, and returns:

```json
{
  "claims": [
    {
      "claim_key": "a1b2...",
      "claim_text": "can be built up to 90m² in all NSW council areas without any approval process",
      "matched_text": "90m² in all NSW council areas without any approval process",
      "kb_status": "conflicting",
      "web_status": "contradicted",
      "color": "red",
      "source_url": "https://planning.nsw.gov.au/granny-flats",
      "source_title": "NSW Planning — Granny Flats",
      "matched_quote": "...complying development still requires a CDC for secondary dwellings over 60m² in most LGAs...",
      "suggested_correction": "60m² under complying development in most council areas — larger flats up to 90m² may need a full DA"
    }
  ],
  "unmatched_count": 0,
  "summary": { "verified": 3, "needs_check": 2, "flagged": 1 }
}
```
Color rule, checked in this order: (1) if a **resolved** `verification_queue` row exists for this `(article_id, claim_text)` — i.e. the operator already clicked "Mark as verified" for this claim — color is **green**, full stop, regardless of what a fresh KB/web check says. This makes a human confirmation durable across repeated Review Companion runs instead of being silently overwritten by the next automated pass. Otherwise: (2) **red** if `kb_status == "conflicting"` or `web_status == "contradicted"`; (3) **yellow** if either status is `unsourced`/`unclear`/not-yet-checked and not already red; (4) **green** otherwise. `suggested_correction` is generated by a follow-up LLM call only for red/yellow claims that have a usable source quote (KB verbatim quote or web `matched_quote`) — a rewrite of `matched_text` in the source's terms, sized to drop into the sentence in place of the original span. Claims `claim_matcher` couldn't confidently locate are counted in `unmatched_count` and still included in the array (with `matched_text: null`) so the sidebar can list them even though nothing highlights inline.

Note on `{claim_key}`: it's a one-way hash (`sha1(article_id + claim_text)`), so the two endpoints below can't reverse it back to `claim_text` from the URL alone. The client already has the full claim object from `/review`, so it sends `claim_text` in the body too; the backend recomputes the hash and asserts it matches the path param (defensive check) before proceeding by `claim_text`.

### `POST /api/viewer/articles/{id}/claims/{claim_key}/verify`
Body: `{ "claim_text": "..." }`. Mark-as-verified. Not every claim has an existing `verification_queue` row (only claims the KB pass flagged as unsourced/conflicting get queued today — a claim that's yellow purely because of an `unclear` web verdict never was). So this endpoint upserts a `verification_queue` row for `(article_id, claim_text)` if none exists, then sets it `status='resolved', resolved_by='human_viewer'` — unifying "mark as verified" as always going through `verification_queue` regardless of why the claim was originally flagged. No text change; the claim renders green on the next `/review` call per the color rule above.

### `POST /api/viewer/articles/{id}/claims/{claim_key}/correct`
Body: `{ "claim_text": "...", "matched_text": "...", "corrected_text": "..." }` — the client sends back the exact `matched_text` it got from `/review` (and highlighted) so the backend can verify nothing has drifted. Does `content_md.replace(matched_text, corrected_text, 1)` on the article body — but only after confirming `matched_text` still occurs exactly once in the current `content_md`; if it's missing (article edited since the last `/review`) or occurs more than once (ambiguous — refuse rather than guess which occurrence), returns `409` rather than corrupting the file. On success, saves via the existing save path (`viewer_save_article`'s logic) so autosave/dirty-state behavior is unchanged, and returns the updated `content`.

### `GET /api/viewer/articles/{id}/versions`
Returns up to 4 stored versions, newest first, plus a `current` marker (unsaved-as-version state).

### `POST /api/viewer/articles/{id}/versions`
Body: `{ "label": "post first review pass" }` (optional). Saves current `content_md` as a new version. Returns `409` with the existing version list if already at 4.

### `POST /api/viewer/articles/{id}/versions/{version_id}/restore`
Overwrites current content with that version's snapshot (goes through the normal save path — restoring doesn't itself consume a version slot).

### `GET /api/viewer/articles/{id}/versions/{version_id}/diff`
Returns a line-level diff between the given version and current content (unified diff, computed with Python's `difflib` — no new dependency), for the "View diff" action.

---

## Frontend

### Toolbar
One new button next to the existing Save/Download controls: `🔎 Run Review Companion`. While running, it shows a spinner/disabled state (`Reviewing… (4/14 claims)` if progress can be streamed, otherwise a plain spinner) — this can take a while since every claim gets a fresh web check. A new `🕘 Versions (n/4)` button opens the version list.

### Highlight overlay
Before Review Companion runs, the right-hand preview pane is pixel-identical to today — no highlights, no layout change. After it runs, for each claim with a non-null `matched_text` the JS walks the pane's rendered text nodes doing a plain (exact, non-fuzzy) substring search for `matched_text` — reliable because `claim_matcher` already guaranteed that text is literal article content — and wraps the first match in a colored `<span>` (green/yellow/red per the API's `color` field) with a `title` attribute for the hover tooltip (one-line verdict) and a click handler that opens the sidebar.

**Any edit to the article (typing, or an Apply-correction) clears the highlight overlay back to plain preview** until Review Companion is run again — this is a deliberate reliability rule: a highlight glued to text that has since shifted would be actively misleading, so it's removed rather than left stale. Exception: applying a correction removes only that one span's highlight immediately (it's now been fixed) without clearing the others, since the API knows exactly what changed.

### Docked review sidebar
Fixed third column on the right, appears once Review Companion has run (collapses back when dismissed or when highlights are cleared by an edit). Clicking a highlighted span fills it with:
- Status (red/yellow icon + label)
- The claim text
- Source: KB verbatim quote + source title, or web source URL + matched quote (whichever the color came from; if both contributed, show both)
- Suggested correction text (if generated)
- Two actions side by side: **✓ Apply correction** (calls the `/correct` endpoint, rewrites the span) and **Mark as verified** (calls the `/verify` endpoint, turns it green with no text change)

Sidebar footer always shows the run summary (`🟩 3 verified · 🟨 2 needs check · 🟥 1 flagged`) and, if `unmatched_count > 0`, a note listing claims that couldn't be located inline so nothing is silently hidden.

### Version list
Opened from the toolbar button: shows "Current (unsaved as version)" with a "Save as version" action, plus up to 4 saved versions each with "View diff" and "Restore". Saving a 5th version shows the same list with a prompt to delete one before the save can proceed.

---

## Error States

| Scenario | Behaviour |
|---|---|
| SerpAPI key missing/invalid for tenant | `/review` returns claims with `web_status: "unclear"` for all, reason noting web check unavailable; KB status still shown. Toast: "Web verification unavailable — check SerpAPI key". |
| All page fetches fail for a claim | Falls back to snippet-only judging (still one of the 3 statuses), not a separate error state. |
| Claim can't be span-matched in text | Included in response with `matched_text: null`, counted in `unmatched_count`, listed in sidebar footer. |
| `/correct` called after text moved, or `matched_text` now occurs more than once, since last `/review` | Returns `409`; UI toasts "Article changed since last review — re-run Review Companion" rather than corrupting the file or guessing which occurrence to replace. |
| Saving a 5th version | Returns `409` with the 4 existing versions; UI shows the version list with a delete prompt instead of the save silently failing. |
| Review Companion run on an article with 0 claims | Returns empty `claims: []`, sidebar shows "No factual claims to verify". |

---

## Testing Plan

- Unit tests for `agents/web_verifier.py`: mock SerpAPI + httpx responses, verify status classification (confirmed/contradicted/unclear) and the snippet-only fallback path.
- Unit tests for `agents/claim_matcher.py`: markdown-to-plaintext stripping (headers, bold, italic, links, inline code) against fixture bodies, and span location for a known claim, including a deliberately-unmatchable claim (paraphrased beyond the overlap threshold) to verify it returns `None`/lands in `unmatched_count` rather than crashing or mismatching.
- API tests for `/review`, `/correct` (including the stale-offset 409 case), `/versions` (including the cap-at-4 409 case), `/versions/{id}/restore`, `/versions/{id}/diff`.
- Manual verification in-browser: run Review Companion on a real article with at least one deliberately wrong fact, confirm red highlight + correct source + sane suggested correction, apply it, confirm the highlight clears and the text is actually correct in both panes.

---

## Out of Scope

- Style / brand-voice inline checking (existing `brand_auditor` pipeline stage covers this separately).
- Automatic web verification during pipeline runs — this project is 100% on-demand, human-triggered from the Output Viewer.
- Version history beyond 4 checkpoints, or automatic versioning on every save.
- Paragraph-level review tracking (superseded — see Design History).
