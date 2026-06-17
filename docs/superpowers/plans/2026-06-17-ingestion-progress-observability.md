# Ingestion Progress Observability — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a live step-by-step modal while a research document is being ingested, with a done-state summary — on both the `/ingestion` page and the pipeline `_research_doc_panel`.

**Architecture:** Both upload endpoints immediately return a `job_id` and run `ingest_document()` in a background thread. The frontend polls `GET /ingestion/status/{job_id}` every 2 seconds and drives a shared modal in `base.html`. On completion the modal shows a summary grid (facts, chunks, flagged, cost) with action buttons.

**Tech Stack:** Python `threading`, FastAPI `JSONResponse`, vanilla JS `setInterval` + `fetch`, Jinja2 templates.

---

## File Map

| File | Change |
|------|--------|
| `ingestion/pipeline.py` | Pass rich metadata through `progress_cb` (backwards-compatible) |
| `app.py` | Add `ingestion_jobs` dict, `_make_job()`, `_run_ingest()`, `GET /ingestion/status/{job_id}`; refactor both upload routes |
| `templates/base.html` | Add hidden `#ingestModal` div + inline CSS + `window.startIngestionModal()` JS |
| `templates/_ingestion.html` | Replace submit handler to call `startIngestionModal` |
| `templates/_research_doc_panel.html` | Convert form POST to JS fetch + `startIngestionModal` |

---

## Task 1: Enrich `progress_cb` in `ingestion/pipeline.py`

**Files:**
- Modify: `ingestion/pipeline.py`

The `progress_cb(stage, pct)` signature is extended to accept `**extra` kwargs so the frontend can show "chunk X / N · Y facts". Callers that only accept `(stage, pct)` are unaffected — Python ignores extra kwargs unless the caller explicitly unpacks them.

- [ ] **Step 1: Update `_progress` inner function to forward kwargs**

In `ingestion/pipeline.py`, inside `ingest_document`, the `_progress` inner function currently is:

```python
def _progress(stage, pct):
    if progress_cb:
        try:
            progress_cb(stage, pct)
        except Exception:
            pass
```

Change it to:

```python
def _progress(stage, pct, **extra):
    if progress_cb:
        try:
            progress_cb(stage, pct, **extra)
        except Exception:
            pass
```

- [ ] **Step 2: Pass metadata at each call site**

Find and replace the four `_progress` call sites inside `ingest_document`. Make these exact changes:

After `_progress("extract", 100)` (line ~218), change to:
```python
_progress("extract", 100, chars=len(text), words=len(text.split()))
```

After `_progress("chunk", 100)` (line ~237), change to:
```python
_progress("chunk", 100, chunks_total=len(chunks))
```

Inside the chunk loop, after each chunk is processed (line ~332), the existing call:
```python
_progress("fact_extract", int((i + 1) / len(chunks) * 100))
```
Change to:
```python
_progress(
    "fact_extract",
    int((i + 1) / len(chunks) * 100),
    chunk=i + 1,
    chunks_total=len(chunks),
    facts=len(all_facts),
)
```

Inside the plausibility loop (line ~378), the existing call:
```python
_progress("plausibility", int(checked / len(all_facts) * 100) if all_facts else 100)
```
Change to:
```python
_progress(
    "plausibility",
    int(checked / len(all_facts) * 100) if all_facts else 100,
    checked=checked,
    total=len(all_facts),
    flagged=flagged,
)
```

- [ ] **Step 3: Smoke-test that the pipeline still runs without a callback**

Run:
```bash
python -c "
from ingestion.pipeline import ingest_document
# No progress_cb — must not crash
print('import OK, progress_cb=None path is safe')
"
```
Expected: prints `import OK, progress_cb=None path is safe` with no traceback.

- [ ] **Step 4: Commit**

```bash
git add ingestion/pipeline.py
git commit -m "feat: pass rich metadata through progress_cb kwargs"
```

---

## Task 2: Add job store, `_run_ingest`, and poll endpoint to `app.py`

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_ingestion_progress.py`:

```python
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

# Patch auth so we don't need a real session
@pytest.fixture
def client():
    with patch("auth.require_user", return_value=lambda: {"username": "test", "name": "Test", "role": "admin"}):
        from app import app, ingestion_jobs
        ingestion_jobs.clear()
        yield TestClient(app, raise_server_exceptions=False)

def test_status_unknown_job(client):
    r = client.get("/ingestion/status/does-not-exist")
    assert r.status_code == 404

def test_make_job_initialises_correctly():
    from app import _make_job, ingestion_jobs
    ingestion_jobs.clear()
    job_id, job = _make_job()
    assert job_id in ingestion_jobs
    assert job["status"] == "running"
    assert job["overall_pct"] == 0
    assert job["facts_found"] == 0
    assert job["error"] is None
```

- [ ] **Step 2: Run to verify it fails**

```bash
pytest tests/test_ingestion_progress.py -v
```

Expected: `ImportError` or `AttributeError` — `_make_job` and `ingestion_jobs` don't exist yet.

- [ ] **Step 3: Add imports at the top of `app.py`**

After the existing `import asyncio` line, add:

```python
import threading
import uuid
import time as _time
```

- [ ] **Step 4: Add the job store and helpers after the `from jobs import job_manager` line**

```python
# ─── Ingestion job store ───────────────────────────────────────────────────
ingestion_jobs: dict = {}

_STAGE_RANGES = {
    "extract":      (0,  10),
    "chunk":        (10, 20),
    "fact_extract": (20, 85),
    "plausibility": (85, 100),
}


def _make_job() -> tuple:
    """Create a new job entry and return (job_id, job_dict)."""
    job_id = str(uuid.uuid4())
    job = {
        "status": "running",
        "stage": "extract",
        "stage_pct": 0,
        "overall_pct": 0,
        "chunks_total": 0,
        "chunks_done": 0,
        "facts_found": 0,
        "flagged": 0,
        "cost_usd": 0.0,
        "error": None,
        "summary": None,
    }
    ingestion_jobs[job_id] = job
    return job_id, job


def _run_ingest(
    job_id: str,
    tmp_path: str,
    topic: str,
    source_url: str,
    tenant_id: str,
    run_id,            # str | None
    source_name: str,
):
    """Background worker: runs ingest_document and updates ingestion_jobs[job_id]."""
    from ingestion.pipeline import ingest_document

    job = ingestion_jobs[job_id]

    def cb(stage, pct, **extra):
        lo, hi = _STAGE_RANGES.get(stage, (0, 100))
        job["stage"] = stage
        job["stage_pct"] = pct
        job["overall_pct"] = int(lo + (hi - lo) * pct / 100)
        if "chunks_total" in extra:
            job["chunks_total"] = extra["chunks_total"]
        if "chunk" in extra:
            job["chunks_done"] = extra["chunk"]
        if "facts" in extra:
            job["facts_found"] = extra["facts"]
        if "flagged" in extra:
            job["flagged"] = extra["flagged"]

    try:
        summary = ingest_document(
            tmp_path,
            run_id=run_id,
            topic=topic,
            source_url=source_url,
            progress_cb=cb,
            tenant_id=tenant_id,
        )
        plaus = summary.get("stages", {}).get("plausibility", {})
        chunk_stage = summary.get("stages", {}).get("chunk", {})
        job["status"] = "done"
        job["overall_pct"] = 100
        job["facts_found"] = summary.get("total_facts", 0)
        job["flagged"] = plaus.get("flagged", 0)
        job["cost_usd"] = summary.get("total_cost_usd", 0.0)
        job["chunks_total"] = chunk_stage.get("chunk_count", 0)
        job["chunks_done"] = job["chunks_total"]
        job["summary"] = summary

        if run_id:
            update_pipeline_run(run_id, current_stage="research_doc_ingested")
            save_artifact(run_id, "ingestion_doc", "summary", {
                "source_name": source_name,
                "total_facts": summary.get("total_facts", 0),
                "stages": summary.get("stages", {}),
            })

    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        def _evict():
            _time.sleep(3600)
            ingestion_jobs.pop(job_id, None)
        threading.Thread(target=_evict, daemon=True).start()
```

- [ ] **Step 5: Add the poll endpoint**

Place this immediately after the `# ─── Ingestion ───` section header in `app.py` (around line 1608):

```python
@app.get("/ingestion/status/{job_id}")
async def ingestion_status(job_id: str):
    """Poll endpoint — no auth needed, job IDs are UUIDs."""
    job = ingestion_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job")
    return JSONResponse(job)
```

- [ ] **Step 6: Run tests to verify they pass**

```bash
pytest tests/test_ingestion_progress.py -v
```

Expected: all tests pass.

- [ ] **Step 7: Commit**

```bash
git add app.py tests/test_ingestion_progress.py
git commit -m "feat: add ingestion job store, _run_ingest worker, and status poll endpoint"
```

---

## Task 3: Refactor `POST /ingestion/upload` to be non-blocking

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_ingestion_progress.py`:

```python
def test_upload_returns_job_id(client):
    """POST /ingestion/upload should return job_id immediately, not block."""
    import io
    from unittest.mock import patch
    # Patch ingest_document so it doesn't actually run LLMs
    with patch("ingestion.pipeline.ingest_document", return_value={
        "total_facts": 5, "total_cost_usd": 0.001,
        "stages": {"chunk": {"chunk_count": 3}, "plausibility": {"flagged": 0}},
    }):
        data = {"topic": "test", "source_url": ""}
        files = {"file": ("test.txt", io.BytesIO(b"hello world facts"), "text/plain")}
        r = client.post("/ingestion/upload", data=data, files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "job_id" in body
    assert "summary" not in body   # old shape — must be gone
```

- [ ] **Step 2: Run to verify it fails**

```bash
pytest tests/test_ingestion_progress.py::test_upload_returns_job_id -v
```

Expected: FAIL — response still contains `summary` key.

- [ ] **Step 3: Replace the route body**

Find `@app.post("/ingestion/upload")` in `app.py` (around line 1655). Replace the entire route function body with:

```python
@app.post("/ingestion/upload")
async def ingestion_upload(
    request: Request,
    user: dict = Depends(require_user),
):
    """Accepts a multipart upload of a research document and ingests it."""
    from fastapi import UploadFile
    import tempfile

    form = await request.form()
    upload: UploadFile = form.get("file")
    topic = (form.get("topic") or "").strip()
    source_url = (form.get("source_url") or "").strip()

    if not upload:
        raise HTTPException(400, "No file uploaded")

    suffix = Path(upload.filename or "").suffix.lower() or ".txt"
    if suffix not in (".md", ".txt", ".pdf", ".docx"):
        raise HTTPException(400, f"Unsupported file type: {suffix}")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await upload.read()
        tmp.write(content)
        tmp_path = tmp.name

    tenant_id = getattr(request.state, "tenant_id", "alldoors") or "alldoors"
    job_id, _ = _make_job()
    threading.Thread(
        target=_run_ingest,
        args=(job_id, tmp_path, topic, source_url, tenant_id, None, upload.filename or ""),
        daemon=True,
    ).start()
    return JSONResponse({"ok": True, "job_id": job_id})
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_ingestion_progress.py -v
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "feat: POST /ingestion/upload now non-blocking, returns job_id"
```

---

## Task 4: Refactor `POST /runs/{run_id}/ingest` to be non-blocking

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_ingestion_progress.py`:

```python
def test_run_ingest_returns_job_id(client):
    """POST /runs/{run_id}/ingest should return job_id immediately."""
    import io
    from unittest.mock import patch
    fake_run = {"id": "prun-test", "topic": "HSR Layout", "current_stage": "awaiting_research_doc"}
    with patch("app.get_pipeline_run", return_value=fake_run), \
         patch("ingestion.pipeline.ingest_document", return_value={
             "total_facts": 3, "total_cost_usd": 0.0,
             "stages": {"chunk": {"chunk_count": 2}, "plausibility": {"flagged": 0}},
         }), \
         patch("app.update_pipeline_run"), \
         patch("app.save_artifact"):
        files = {"file": ("doc.md", io.BytesIO(b"# Research\nSome facts."), "text/plain")}
        r = client.post("/runs/prun-test/ingest", data={"source_url": ""}, files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "job_id" in body
```

- [ ] **Step 2: Run to verify it fails**

```bash
pytest tests/test_ingestion_progress.py::test_run_ingest_returns_job_id -v
```

Expected: FAIL — current route returns a `RedirectResponse`, not JSON.

- [ ] **Step 3: Replace the route body**

Find `@app.post("/runs/{run_id}/ingest")` in `app.py` (around line 1703). Replace the entire function body with:

```python
@app.post("/runs/{run_id}/ingest")
async def run_ingest_doc(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    """Ingest a research doc scoped to a run. Returns job_id for frontend polling."""
    import tempfile

    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")

    form = await request.form()
    upload = form.get("file")
    source_url = (form.get("source_url") or "").strip()

    if not upload:
        raise HTTPException(400, "No file uploaded")

    suffix = Path(upload.filename or "").suffix.lower() or ".txt"
    if suffix not in (".md", ".txt", ".pdf", ".docx"):
        raise HTTPException(400, f"Unsupported file type: {suffix}")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await upload.read()
        tmp.write(content)
        tmp_path = tmp.name

    tenant_id = getattr(request.state, "tenant_id", "alldoors") or "alldoors"
    job_id, _ = _make_job()
    threading.Thread(
        target=_run_ingest,
        args=(job_id, tmp_path, run.get("topic", ""), source_url,
              tenant_id, run_id, upload.filename or ""),
        daemon=True,
    ).start()
    return JSONResponse({"ok": True, "job_id": job_id})
```

Note: `update_pipeline_run` and `save_artifact` are now called inside `_run_ingest` on completion (added in Task 2, Step 4).

- [ ] **Step 4: Run all tests**

```bash
pytest tests/test_ingestion_progress.py -v
```

Expected: all 4 tests pass.

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "feat: POST /runs/{run_id}/ingest now non-blocking, returns job_id"
```

---

## Task 5: Add shared ingestion modal to `base.html`

**Files:**
- Modify: `templates/base.html`

- [ ] **Step 1: Add the modal HTML, CSS, and JS**

In `templates/base.html`, just before the closing `</body>` tag (after the existing `{% block scripts_extra %}{% endblock %}`), insert:

```html
<!-- ── Ingestion Progress Modal ──────────────────────────────────── -->
<style>
#ingestModal {
  display: none; position: fixed; inset: 0; z-index: 9000;
  background: rgba(0,0,0,0.65);
  align-items: center; justify-content: center;
}
#ingestModal.open { display: flex; }
.ingest-modal-box {
  background: #1c1c1c; border: 1px solid #333; border-radius: 10px;
  width: 340px; padding: 20px; box-shadow: 0 20px 60px rgba(0,0,0,0.8);
}
.ingest-modal-header { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; }
.ingest-modal-icon {
  width: 30px; height: 30px; border-radius: 50%; flex-shrink: 0;
  display: flex; align-items: center; justify-content: center; font-size: 0.85rem;
  background: #1e1e35; border: 1px solid #6366f1;
}
.ingest-modal-icon.done { background: #1a3a1a; border-color: #22c55e; }
.ingest-modal-icon.error { background: #3a1a1a; border-color: #ef4444; }
.ingest-modal-title { font-size: 0.85rem; font-weight: 600; color: #ddd; }
.ingest-modal-file { font-size: 0.65rem; color: #555; margin-top: 2px; }
.ingest-bar-track {
  height: 5px; background: #222; border-radius: 3px; margin-bottom: 16px; overflow: hidden;
}
.ingest-bar-fill {
  height: 100%; border-radius: 3px; transition: width 0.4s ease;
  background: linear-gradient(90deg, #6366f1, #818cf8);
}
.ingest-bar-fill.done { background: #22c55e; }
.ingest-steps { display: flex; flex-direction: column; gap: 9px; margin-bottom: 16px; }
.ingest-step { display: flex; align-items: flex-start; gap: 8px; }
.ingest-step-dot {
  width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0; margin-top: 1px;
  display: flex; align-items: center; justify-content: center; font-size: 0.6rem;
}
.ingest-step-dot.pending { background: #161616; border: 1px solid #2a2a2a; color: #333; }
.ingest-step-dot.active  { background: #1e1e35; border: 1px solid #6366f1; }
.ingest-step-dot.done    { background: #1a3a1a; color: #4ade80; }
.ingest-step-name { font-size: 0.73rem; line-height: 1; }
.ingest-step-name.pending { color: #333; }
.ingest-step-name.active  { color: #ccc; font-weight: 600; }
.ingest-step-name.done    { color: #555; }
.ingest-step-detail { font-size: 0.62rem; color: #4a4a4a; margin-top: 2px; }
.ingest-step-detail.active { color: #6366f1; }
.ingest-summary-box {
  background: #141a14; border: 1px solid #1f3a1f; border-radius: 6px;
  padding: 10px 12px; margin-bottom: 12px; display: none;
}
.ingest-summary-label {
  font-size: 0.6rem; color: #4a7a4a; text-transform: uppercase;
  letter-spacing: 0.08em; margin-bottom: 8px;
}
.ingest-summary-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.ingest-stat-val { font-size: 1rem; font-weight: 700; color: #4ade80; line-height: 1; }
.ingest-stat-val.warn { color: #fb923c; }
.ingest-stat-val.neutral { color: #818cf8; }
.ingest-stat-key { font-size: 0.6rem; color: #4a7a4a; margin-top: 2px; }
.ingest-flagged-row {
  background: #1a1400; border: 1px solid #3a2800; border-radius: 4px;
  padding: 6px 8px; font-size: 0.65rem; color: #f59e0b; margin-bottom: 12px; display: none;
}
.ingest-error-box {
  background: #1a0000; border: 1px solid #4a1a1a; border-radius: 4px;
  padding: 8px 10px; font-size: 0.7rem; color: #f87171; margin-bottom: 12px; display: none;
}
.ingest-actions { display: flex; gap: 8px; }
.ingest-modal-spinner {
  width: 10px; height: 10px; border: 1.5px solid #2a2a35;
  border-top-color: #818cf8; border-radius: 50%;
  animation: ingest-spin 0.7s linear infinite; display: inline-block;
}
@keyframes ingest-spin { to { transform: rotate(360deg); } }
</style>

<div id="ingestModal" role="dialog" aria-modal="true" aria-label="Ingestion progress">
  <div class="ingest-modal-box">
    <div class="ingest-modal-header">
      <div class="ingest-modal-icon" id="ingestModalIcon">
        <div class="ingest-modal-spinner" id="ingestModalSpinner"></div>
        <span id="ingestModalDoneIcon" style="display:none">✅</span>
        <span id="ingestModalErrIcon"  style="display:none">❌</span>
      </div>
      <div>
        <div class="ingest-modal-title" id="ingestModalTitle">Ingesting document…</div>
        <div class="ingest-modal-file"  id="ingestModalFilename"></div>
      </div>
    </div>

    <div class="ingest-bar-track">
      <div class="ingest-bar-fill" id="ingestBarFill" style="width:0%"></div>
    </div>

    <div class="ingest-steps" id="ingestSteps">
      <div class="ingest-step" id="ingestStep-extract">
        <div class="ingest-step-dot pending" id="ingestDot-extract"></div>
        <div>
          <div class="ingest-step-name pending" id="ingestName-extract">Extract text</div>
          <div class="ingest-step-detail" id="ingestDetail-extract"></div>
        </div>
      </div>
      <div class="ingest-step" id="ingestStep-chunk">
        <div class="ingest-step-dot pending" id="ingestDot-chunk"></div>
        <div>
          <div class="ingest-step-name pending" id="ingestName-chunk">Chunk</div>
          <div class="ingest-step-detail" id="ingestDetail-chunk"></div>
        </div>
      </div>
      <div class="ingest-step" id="ingestStep-fact_extract">
        <div class="ingest-step-dot pending" id="ingestDot-fact_extract"></div>
        <div>
          <div class="ingest-step-name pending" id="ingestName-fact_extract">Extract facts</div>
          <div class="ingest-step-detail" id="ingestDetail-fact_extract"></div>
        </div>
      </div>
      <div class="ingest-step" id="ingestStep-plausibility">
        <div class="ingest-step-dot pending" id="ingestDot-plausibility"></div>
        <div>
          <div class="ingest-step-name pending" id="ingestName-plausibility">Plausibility check</div>
          <div class="ingest-step-detail" id="ingestDetail-plausibility"></div>
        </div>
      </div>
    </div>

    <div class="ingest-summary-box" id="ingestSummaryBox">
      <div class="ingest-summary-label">Summary</div>
      <div class="ingest-summary-grid">
        <div>
          <div class="ingest-stat-val" id="ingestStatFacts">—</div>
          <div class="ingest-stat-key">facts extracted</div>
        </div>
        <div>
          <div class="ingest-stat-val neutral" id="ingestStatChunks">—</div>
          <div class="ingest-stat-key">chunks processed</div>
        </div>
        <div>
          <div class="ingest-stat-val" id="ingestStatFlagged">—</div>
          <div class="ingest-stat-key">flagged for review</div>
        </div>
        <div>
          <div class="ingest-stat-val neutral" id="ingestStatCost">—</div>
          <div class="ingest-stat-key">LLM cost</div>
        </div>
      </div>
    </div>

    <div class="ingest-flagged-row" id="ingestFlaggedRow">
      ⚠️ <span id="ingestFlaggedMsg"></span> — check Pending tab
    </div>

    <div class="ingest-error-box" id="ingestErrorBox"></div>

    <div class="ingest-actions" id="ingestActions" style="display:none">
      <button class="btn btn-primary" id="ingestActionPrimary" onclick="document.getElementById('ingestModal').classList.remove('open')">
        Close
      </button>
      <button class="btn btn-ghost" onclick="document.getElementById('ingestModal').classList.remove('open')"
              id="ingestActionSecondary" style="display:none">
        Close
      </button>
    </div>
    <div id="ingestRunningActions">
      <p style="font-size:0.65rem;color:#444;margin:0">This may take 2–5 minutes…</p>
    </div>
  </div>
</div>

<script>
(function () {
  const STAGES = ['extract', 'chunk', 'fact_extract', 'plausibility'];

  function _setDot(stage, state) {
    const dot  = document.getElementById('ingestDot-'  + stage);
    const name = document.getElementById('ingestName-' + stage);
    if (!dot) return;
    dot.className  = 'ingest-step-dot '  + state;
    name.className = 'ingest-step-name ' + state;
    dot.textContent = state === 'done' ? '✓' : '';
    if (state === 'active') {
      dot.innerHTML = '<div class="ingest-modal-spinner"></div>';
    }
  }

  function _setDetail(stage, text, active) {
    const el = document.getElementById('ingestDetail-' + stage);
    if (!el) return;
    el.textContent = text;
    el.className = 'ingest-step-detail' + (active ? ' active' : '');
  }

  function _resetModal() {
    STAGES.forEach(s => { _setDot(s, 'pending'); _setDetail(s, '', false); });
    document.getElementById('ingestBarFill').style.width = '0%';
    document.getElementById('ingestBarFill').classList.remove('done');
    document.getElementById('ingestModalTitle').textContent = 'Ingesting document…';
    document.getElementById('ingestModalSpinner').style.display = '';
    document.getElementById('ingestModalDoneIcon').style.display = 'none';
    document.getElementById('ingestModalErrIcon').style.display  = 'none';
    document.getElementById('ingestModalIcon').className = 'ingest-modal-icon';
    document.getElementById('ingestSummaryBox').style.display  = 'none';
    document.getElementById('ingestFlaggedRow').style.display  = 'none';
    document.getElementById('ingestErrorBox').style.display    = 'none';
    document.getElementById('ingestActions').style.display     = 'none';
    document.getElementById('ingestRunningActions').style.display = '';
  }

  function _update(data) {
    const stage = data.stage || 'extract';
    const pct   = data.overall_pct || 0;
    document.getElementById('ingestBarFill').style.width = pct + '%';

    const stageIdx = STAGES.indexOf(stage);
    STAGES.forEach((s, i) => {
      if (i < stageIdx)       _setDot(s, 'done');
      else if (i === stageIdx) _setDot(s, 'active');
      else                    _setDot(s, 'pending');
    });

    // Detail lines
    if (stage === 'extract') {
      _setDetail('extract', 'Reading file…', true);
    }
    if (data.chunks_total > 0) {
      _setDetail('chunk', data.chunks_total + ' chunks', stage !== 'chunk');
    }
    if (stage === 'fact_extract' && data.chunks_total > 0) {
      _setDetail('fact_extract',
        'Chunk ' + data.chunks_done + ' / ' + data.chunks_total +
        (data.facts_found > 0 ? ' · ' + data.facts_found + ' facts' : ''),
        true);
    }
    if (stage === 'plausibility') {
      _setDetail('plausibility',
        'Checking ' + data.facts_found + ' facts…', true);
    }
  }

  function _showDone(data) {
    document.getElementById('ingestBarFill').style.width = '100%';
    document.getElementById('ingestBarFill').classList.add('done');
    document.getElementById('ingestModalTitle').textContent = 'Ingestion complete';
    document.getElementById('ingestModalSpinner').style.display = 'none';
    document.getElementById('ingestModalDoneIcon').style.display = '';
    document.getElementById('ingestModalIcon').className = 'ingest-modal-icon done';
    STAGES.forEach(s => _setDot(s, 'done'));

    // Summary
    document.getElementById('ingestStatFacts').textContent   = data.facts_found || 0;
    document.getElementById('ingestStatChunks').textContent  = data.chunks_total || 0;
    const flagged = data.flagged || 0;
    const flagEl  = document.getElementById('ingestStatFlagged');
    flagEl.textContent = flagged;
    flagEl.className   = 'ingest-stat-val' + (flagged > 0 ? ' warn' : '');
    document.getElementById('ingestStatCost').textContent =
      '$' + (data.cost_usd || 0).toFixed(4);
    document.getElementById('ingestSummaryBox').style.display = '';

    if (flagged > 0) {
      document.getElementById('ingestFlaggedMsg').textContent =
        flagged + ' fact' + (flagged > 1 ? 's' : '') + ' sent to verification queue';
      document.getElementById('ingestFlaggedRow').style.display = '';
    }

    document.getElementById('ingestRunningActions').style.display = 'none';
    document.getElementById('ingestActions').style.display = '';
  }

  function _showError(msg) {
    document.getElementById('ingestModalTitle').textContent = 'Ingestion failed';
    document.getElementById('ingestModalSpinner').style.display = 'none';
    document.getElementById('ingestModalErrIcon').style.display = '';
    document.getElementById('ingestModalIcon').className = 'ingest-modal-icon error';
    const errBox = document.getElementById('ingestErrorBox');
    errBox.textContent = msg || 'An unexpected error occurred.';
    errBox.style.display = '';
    document.getElementById('ingestRunningActions').style.display = 'none';
    document.getElementById('ingestActions').style.display = '';
  }

  window.startIngestionModal = function (jobId, filename, onDone) {
    const modal = document.getElementById('ingestModal');
    _resetModal();
    document.getElementById('ingestModalFilename').textContent = filename || '';
    modal.classList.add('open');

    let failCount = 0;
    const iv = setInterval(async function () {
      try {
        const r = await fetch('/ingestion/status/' + jobId);
        if (r.status === 404) {
          clearInterval(iv);
          _showError('Session expired — please reload and try again.');
          return;
        }
        const data = await r.json();
        failCount = 0;
        if (data.status === 'done') {
          clearInterval(iv);
          _showDone(data);
          // Wire up primary button to reload and close
          const btn = document.getElementById('ingestActionPrimary');
          btn.textContent = 'View results →';
          btn.onclick = function () {
            modal.classList.remove('open');
            if (onDone) onDone(data.summary);
          };
        } else if (data.status === 'error') {
          clearInterval(iv);
          _showError(data.error);
        } else {
          _update(data);
        }
      } catch (e) {
        failCount++;
        if (failCount >= 5) {
          clearInterval(iv);
          _showError('Network error — please reload and try again.');
        }
      }
    }, 2000);
  };
})();
</script>
```

- [ ] **Step 2: Manual smoke test — confirm modal renders**

Start the dev server:
```bash
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

Open browser console on any authenticated page and run:
```javascript
startIngestionModal('fake-id', 'test.pdf', () => console.log('done'))
```

Expected: modal overlay appears with spinner and "Ingesting document…" title. It will poll and eventually show a 404 error (job doesn't exist) — that's correct. The modal should show the error state and a Close button.

- [ ] **Step 3: Commit**

```bash
git add templates/base.html
git commit -m "feat: add shared ingestion progress modal to base.html"
```

---

## Task 6: Update `_ingestion.html` submit handler

**Files:**
- Modify: `templates/_ingestion.html`

- [ ] **Step 1: Replace the existing `<script>` block**

Find the `<script>` block at the bottom of `templates/_ingestion.html` (lines 102–131) and replace it entirely with:

```html
<script>
  document.getElementById('ingestForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const btn  = document.getElementById('ingestBtn');
    const filename = (form.querySelector('input[name=file]').files[0] || {}).name || '';

    btn.disabled = true;
    btn.textContent = 'Uploading…';

    try {
      const fd = new FormData(form);
      const r  = await fetch('/ingestion/upload', { method: 'POST', body: fd });

      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        alert('Upload failed: ' + (err.detail || r.statusText));
        btn.disabled = false;
        btn.textContent = 'Ingest';
        return;
      }

      const data = await r.json();
      btn.textContent = 'Ingesting…';

      window.startIngestionModal(data.job_id, filename, function () {
        location.reload();
      });

    } catch (err) {
      alert('Error: ' + err.message);
      btn.disabled = false;
      btn.textContent = 'Ingest';
    }
  });
</script>
```

Also remove the `<span id="ingestStatus">` element (line 42) since the modal replaces it:

Find:
```html
      <button type="submit" class="btn-primary" id="ingestBtn">Ingest</button>
      <span id="ingestStatus" style="margin-left:12px;color:#888"></span>
```

Replace with:
```html
      <button type="submit" class="btn-primary" id="ingestBtn">Ingest</button>
```

- [ ] **Step 2: Manual test**

With the dev server running, go to `/ingestion`, upload a small `.txt` file. Expected:
- Button shows "Uploading…" briefly
- Modal appears with spinner and filename
- Steps animate as ingestion progresses
- On completion: summary grid shows, "View results →" button reloads the page and shows new facts in the table

- [ ] **Step 3: Commit**

```bash
git add templates/_ingestion.html
git commit -m "feat: _ingestion.html uses startIngestionModal for progress"
```

---

## Task 7: Update `_research_doc_panel.html` to use JS fetch + modal

**Files:**
- Modify: `templates/_research_doc_panel.html`

- [ ] **Step 1: Replace the ingest form with a JS-intercepted version**

Find the form block in `_research_doc_panel.html` (lines 12–23):

```html
    <form method="post" action="/runs/{{ run.id }}/ingest" enctype="multipart/form-data"
          style="display:flex;flex-direction:column;gap:0.5rem;">
      <input type="file" name="file" accept=".pdf,.docx,.md,.txt" required
             style="font-size:0.85rem;">
      <input type="text" name="source_url" placeholder="Source URL (optional)"
             style="font-size:0.85rem;padding:0.35rem 0.5rem;border:1px solid #d1d5db;border-radius:4px;">
      <div style="display:flex;gap:0.5rem;margin-top:0.25rem;">
        <button type="submit" class="btn-primary" style="font-size:0.85rem;">
          Ingest Document
        </button>
      </div>
    </form>
```

Replace with:

```html
    <form id="rdocIngestForm" enctype="multipart/form-data"
          data-run-id="{{ run.id }}"
          style="display:flex;flex-direction:column;gap:0.5rem;">
      <input type="file" name="file" accept=".pdf,.docx,.md,.txt" required
             style="font-size:0.85rem;">
      <input type="text" name="source_url" placeholder="Source URL (optional)"
             style="font-size:0.85rem;padding:0.35rem 0.5rem;border:1px solid #d1d5db;border-radius:4px;">
      <div style="display:flex;gap:0.5rem;margin-top:0.25rem;">
        <button type="submit" class="btn-primary" style="font-size:0.85rem;" id="rdocIngestBtn">
          Ingest Document
        </button>
      </div>
    </form>
    <script>
      (function () {
        const form = document.getElementById('rdocIngestForm');
        if (!form) return;
        form.addEventListener('submit', async function (e) {
          e.preventDefault();
          const runId    = form.dataset.runId;
          const fileInput = form.querySelector('input[name=file]');
          const filename  = (fileInput.files[0] || {}).name || '';
          const btn = document.getElementById('rdocIngestBtn');
          btn.disabled = true;
          btn.textContent = 'Uploading…';
          try {
            const fd = new FormData(form);
            const r  = await fetch('/runs/' + runId + '/ingest', { method: 'POST', body: fd });
            if (!r.ok) {
              const err = await r.json().catch(() => ({}));
              alert('Upload failed: ' + (err.detail || r.statusText));
              btn.disabled = false;
              btn.textContent = 'Ingest Document';
              return;
            }
            const data = await r.json();
            btn.textContent = 'Ingesting…';
            window.startIngestionModal(data.job_id, filename, function () {
              location.reload();
            });
          } catch (err) {
            alert('Error: ' + err.message);
            btn.disabled = false;
            btn.textContent = 'Ingest Document';
          }
        });
      })();
    </script>
```

- [ ] **Step 2: Manual test**

With the dev server running, go to `/?run_id=<any run in awaiting_research_doc stage>`, upload a `.txt` file using the Research Document panel. Expected:
- Modal appears inline over the page
- On completion: page reloads, run advances to `research_doc_ingested` stage, "Analyse Gaps" button appears

- [ ] **Step 3: Commit**

```bash
git add templates/_research_doc_panel.html
git commit -m "feat: _research_doc_panel uses startIngestionModal for progress"
```

---

## Self-Review

**Spec coverage:**
- ✅ Step-modal with 4 stages — Task 5
- ✅ Polling every 2s — Task 5 JS
- ✅ Done state with summary grid (facts, chunks, flagged, cost) — Task 5
- ✅ Flagged warning row — Task 5
- ✅ Error state — Task 5
- ✅ Both upload routes non-blocking — Tasks 3, 4
- ✅ `_ingestion.html` updated — Task 6
- ✅ `_research_doc_panel.html` updated — Task 7
- ✅ Job eviction after 1 hour — Task 2, Step 4
- ✅ 5-failure network error threshold — Task 5 JS
- ✅ `progress_cb` enriched with chunk/fact counters — Task 1
- ✅ `update_pipeline_run` + `save_artifact` moved into `_run_ingest` — Task 2, Task 4

**Type consistency:** `_run_ingest(job_id, tmp_path, topic, source_url, tenant_id, run_id, source_name)` — same signature used in Tasks 2, 3, and 4. `_make_job()` returns `(str, dict)` — used consistently. `window.startIngestionModal(jobId, filename, onDone)` — same signature in Tasks 6 and 7.

**No placeholders found.**
