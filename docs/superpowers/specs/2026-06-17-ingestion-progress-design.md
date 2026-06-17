# Ingestion Progress Observability — Design Spec

**Date:** 2026-06-17  
**Status:** Approved  
**Scope:** Both ingestion entry points — `/ingestion` page and pipeline `_research_doc_panel`

---

## Problem

Both ingestion routes (`POST /ingestion/upload` and `POST /runs/{run_id}/ingest`) call `ingest_document()` synchronously on the HTTP thread. Fact extraction takes 2–5 minutes with no feedback. The user sees only "Ingesting…" text and has no idea what's happening.

---

## Solution Overview

A step-by-step modal overlay with live polling. The modal shows 4 pipeline stages with tick marks and a progress bar. On completion it shows a summary (facts extracted, chunks, flagged count, LLM cost) with action buttons.

---

## Architecture

### 1. Job Store

A module-level dict in `app.py`:

```python
ingestion_jobs: dict[str, dict] = {}
```

Structure of a job entry:

```python
{
  "status": "running" | "done" | "error",
  "stage": "extract" | "chunk" | "fact_extract" | "plausibility",
  "stage_pct": 0–100,          # percent within current stage
  "overall_pct": 0–100,        # derived: see mapping below
  "chunks_total": int,
  "chunks_done": int,
  "facts_found": int,
  "flagged": int,
  "cost_usd": float,
  "error": str | None,
  "summary": dict | None,      # full ingest_document() return value, set on done
}
```

Overall percent mapping across stages:
- extract: 0–10%
- chunk: 10–20%
- fact_extract: 20–85% (scaled by chunk progress)
- plausibility: 85–100%

### 2. Background Thread

Both upload endpoints are refactored:

1. Save uploaded file to temp path (same as now)
2. Generate `job_id = str(uuid.uuid4())`
3. Initialise `ingestion_jobs[job_id]` with `status: "running"`
4. Launch `threading.Thread(target=_run_ingest, args=(job_id, tmp_path, ...), daemon=True).start()`
5. Return `{"ok": True, "job_id": job_id}` immediately

`_run_ingest()` calls `ingest_document()` with a `progress_cb` that writes into `ingestion_jobs[job_id]`. On completion it sets `status: "done"` and stores the summary. On exception it sets `status: "error"`.

The temp file is deleted inside `_run_ingest()` after ingestion finishes (moved out of the route handler).

### 3. Poll Endpoint

```
GET /ingestion/status/{job_id}
```

Returns the job dict as JSON. Returns 404 if the job ID is unknown. No authentication required (job IDs are UUIDs — unguessable).

Jobs are evicted from the dict after 1 hour to avoid unbounded growth (check on each write in `_run_ingest`).

---

## Backend Changes

### `app.py`

- Add `ingestion_jobs: dict` at module level
- Add `_run_ingest(job_id, tmp_path, topic, source_url, tenant_id, run_id)` function
- Add `GET /ingestion/status/{job_id}` route
- Refactor `POST /ingestion/upload` — remove blocking call, return `job_id`
- Refactor `POST /runs/{run_id}/ingest` — remove blocking call, return `job_id`; on completion update run stage to `research_doc_ingested` and save artifact (currently done synchronously in the route — move into `_run_ingest`)

### `ingestion/pipeline.py`

No changes. The `progress_cb(stage, pct)` hook is already in place for all 4 stages.

---

## Frontend Changes

### `base.html` — shared modal + JS

Add a hidden modal div that both pages can trigger:

```html
<div id="ingestModal" style="display:none"> ... </div>
```

Modal contains:
- Header: spinner icon + "Ingesting document…" / filename
- Progress bar (`<div id="ingestBar">`)
- 4 step rows (extract, chunk, fact_extract, plausibility), each with:
  - A dot (pending / active-spinner / done-tick)
  - Step name
  - Detail line (word count, chunk count, "Chunk X / N · Y facts", "N checked · M flagged")
- Done state (replaces spinner with ✅, bar turns green, summary grid appears)
- Summary grid: facts extracted, chunks, flagged (amber if > 0), cost
- Flagged warning row (hidden if flagged == 0)
- Action buttons: primary ("View ingested facts →" or "Continue →") + "Close"
- Error state: red border, error message text, "Close" button

Add a global JS function `window.startIngestionModal(jobId, filename, onDone)`:
- Shows the modal
- Polls `GET /ingestion/status/{jobId}` every 2 seconds
- Updates step dots, progress bar, and detail lines on each poll
- On `status == "done"`: transitions to done state, calls `onDone(summary)`
- On `status == "error"`: transitions to error state
- Clears the interval on terminal states

### `_ingestion.html`

Replace the current submit handler:
1. `fetch('/ingestion/upload', ...)` returns `{ok, job_id}`
2. Call `window.startIngestionModal(job_id, filename, () => location.reload())`
3. Remove the old "Ingesting…" / "✓ Done" status span logic

### `_research_doc_panel.html`

Convert the `<form method="post">` to a JS-intercepted submit:
1. `e.preventDefault()`
2. `fetch('/runs/{run_id}/ingest', ...)` returns `{ok, job_id}`
3. Call `window.startIngestionModal(job_id, filename, () => location.reload())`

The "Skip → Use Global KB" form remains a plain POST (no change needed).

---

## Data Flow

```
User clicks "Ingest"
  → JS fetch POST /ingestion/upload
  → Server saves temp file, creates job_id, starts thread
  → Returns {ok: true, job_id: "abc-123"}

JS calls startIngestionModal("abc-123", "file.pdf", onDone)
  → Modal appears, polling starts

Every 2s:
  GET /ingestion/status/abc-123
  → {status:"running", stage:"fact_extract", overall_pct:55, chunks_done:11, facts_found:37, ...}
  → Modal updates step dots + bar + detail text

When status == "done":
  → Modal transitions to summary state
  → onDone() called → page reloads (or run advances)
```

---

## Error Handling

- Network error during poll: show retry count in detail line; after 5 consecutive failures, show error state
- Ingestion exception: `_run_ingest` catches all exceptions, sets `status: "error"`, error message shown in modal
- Unknown job_id: 404 → modal shows "Session expired, please try again"
- File type rejected (server-side): still returned synchronously as HTTP 400 before a job is created; JS shows inline error (no modal)

---

## Out of Scope

- WebSocket or SSE (polling chosen for simplicity)
- Persisting job state across server restarts (in-memory only)
- Per-chunk log stream in the modal (Option C was not selected)
- Changes to the Streamlit dashboard
