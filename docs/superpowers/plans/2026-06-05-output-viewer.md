# Output Viewer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an "Output Viewer" tab to the FastAPI dashboard that lets users browse articles from any pipeline run in a live split editor (CodeMirror 6 left, marked.js preview right), with a SERP preview card, manual save, and client-side download.

**Architecture:** Five new `@app.get/@app.post` routes added directly to `app.py`. One new Jinja2 template (`output_viewer.html`) extending `base.html` using `{% block body %}` and `{% block scripts_extra %}`. Data sourced from `data/canvas.db` (runs + article metadata, joined via `pipeline_runs.cluster_id → articles.cluster_id`) and `link_engine.db` at project root (file paths to injected `.md` files in `data/published_articles/`). All frontend interactivity is vanilla JS + ES-module CDN libraries — no build step.

**Tech Stack:** FastAPI, SQLite (`data/canvas.db` + `link_engine.db`), Jinja2, CodeMirror 6 (esm.sh CDN), marked.js (jsDelivr CDN), vanilla JS Fetch API.

---

## File Map

| Action | File | Responsibility |
|---|---|---|
| Modify | `app.py` | 5 new route functions (page + 4 API endpoints) |
| Modify | `templates/base.html` | Add "Output Viewer" nav link |
| Create | `templates/output_viewer.html` | Full viewer page: layout, CSS, JS |
| Modify | `dashboard_components/output_viewer.py` | "Open in Viewer →" deep-link button |
| Create | `tests/test_output_viewer.py` | API endpoint tests |

---

## Task 1: Nav Link + Page Route

**Files:**
- Modify: `templates/base.html` (~line 42, after the "Docs" link)
- Modify: `app.py` (add after last route block)
- Create: `tests/test_output_viewer.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_output_viewer.py`:

```python
import pytest
from fastapi.testclient import TestClient
from app import app
from auth import require_user


def _mock_user():
    class U:
        username = "test"
        role = "admin"
        name = "Test"
    return U()


app.dependency_overrides[require_user] = _mock_user


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_output_viewer_page_loads(client):
    r = client.get("/output-viewer")
    assert r.status_code == 200
    assert "Output Viewer" in r.text
```

- [ ] **Step 2: Run test to confirm it fails**

```
pytest tests/test_output_viewer.py::test_output_viewer_page_loads -v
```

Expected: FAIL — 404 Not Found

- [ ] **Step 3: Add nav link to `templates/base.html`**

Find the line with the "Docs" link (~line 42):
```html
        <a href="/how-to-use" {% if active_page == 'how' %}class="active"{% endif %}>Docs</a>
```
Add immediately after it:
```html
        <a href="/output-viewer" {% if active_page == 'output_viewer' %}class="active"{% endif %}>Output Viewer</a>
```

- [ ] **Step 4: Add page route to `app.py`**

At the end of `app.py`, before any `if __name__ == "__main__":` block:

```python
# ─── OUTPUT VIEWER ────────────────────────────────────────────────────────────

@app.get("/output-viewer", response_class=HTMLResponse)
async def output_viewer_page(
    request: Request,
    run: Optional[str] = None,
    article: Optional[str] = None,
    user=Depends(require_user),
):
    is_admin = getattr(user, "role", "") == "admin"
    return templates.TemplateResponse(
        "output_viewer.html",
        {
            "request": request,
            "active_page": "output_viewer",
            "user": user,
            "is_admin": is_admin,
            "initial_run": run or "",
            "initial_article": article or "",
        },
    )
```

- [ ] **Step 5: Create stub template**

Create `templates/output_viewer.html`:

```html
{% extends "base.html" %}
{% block title %}Output Viewer{% endblock %}
{% block body %}
<div style="padding:2rem;color:#e2e8f0">
  <h1>Output Viewer</h1>
</div>
{% endblock %}
```

- [ ] **Step 6: Run test — expect PASS**

```
pytest tests/test_output_viewer.py::test_output_viewer_page_loads -v
```

Expected: PASS

- [ ] **Step 7: Commit**

```
git add templates/base.html app.py templates/output_viewer.html tests/test_output_viewer.py
git commit -m "feat(viewer): add /output-viewer route and nav link"
```

---

## Task 2: API — List Runs

**Files:**
- Modify: `app.py`
- Modify: `tests/test_output_viewer.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_output_viewer.py`:

```python
def test_viewer_runs_returns_list(client):
    r = client.get("/api/viewer/runs")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    if data:
        run = data[0]
        assert "run_id" in run
        assert "created_at" in run
        assert "topic" in run
        assert "article_count" in run
```

- [ ] **Step 2: Run test to confirm it fails**

```
pytest tests/test_output_viewer.py::test_viewer_runs_returns_list -v
```

Expected: FAIL — 404 Not Found

- [ ] **Step 3: Add route to `app.py`** (inside the OUTPUT VIEWER section)

```python
@app.get("/api/viewer/runs")
async def viewer_runs(user=Depends(require_user)):
    with db_conn() as conn:
        cur = conn.execute(
            """
            SELECT pr.id, pr.topic, pr.created_at, pr.cluster_id,
                   COUNT(a.id) AS article_count
            FROM pipeline_runs pr
            LEFT JOIN articles a ON a.cluster_id = pr.cluster_id
            GROUP BY pr.id
            ORDER BY pr.created_at DESC
            """
        )
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return JSONResponse([
        {
            "run_id":        r["id"],
            "topic":         r["topic"] or "Untitled",
            "created_at":    r["created_at"] or "",
            "cluster_id":    r["cluster_id"] or "",
            "article_count": r["article_count"],
        }
        for r in rows
    ])
```

- [ ] **Step 4: Run test — expect PASS**

```
pytest tests/test_output_viewer.py::test_viewer_runs_returns_list -v
```

Expected: PASS

- [ ] **Step 5: Commit**

```
git add app.py tests/test_output_viewer.py
git commit -m "feat(viewer): GET /api/viewer/runs"
```

---

## Task 3: API — Articles for a Run

**Files:**
- Modify: `app.py`
- Modify: `tests/test_output_viewer.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_output_viewer.py`:

```python
def test_viewer_articles_for_run(client):
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    run_id = runs[0]["run_id"]
    r = client.get(f"/api/viewer/runs/{run_id}/articles")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    if data:
        a = data[0]
        assert "article_id" in a
        assert "slug" in a
        assert "title" in a
        assert "filename" in a
        assert "article_type" in a


def test_viewer_articles_unknown_run_returns_empty(client):
    r = client.get("/api/viewer/runs/nonexistent-run-xyz/articles")
    assert r.status_code == 200
    assert r.json() == []
```

- [ ] **Step 2: Run tests to confirm they fail**

```
pytest tests/test_output_viewer.py::test_viewer_articles_for_run tests/test_output_viewer.py::test_viewer_articles_unknown_run_returns_empty -v
```

Expected: both FAIL — 404

- [ ] **Step 3: Add route to `app.py`**

```python
@app.get("/api/viewer/runs/{run_id}/articles")
async def viewer_articles_for_run(run_id: str, user=Depends(require_user)):
    with db_conn() as conn:
        cur = conn.execute(
            "SELECT cluster_id FROM pipeline_runs WHERE id = ?", (run_id,)
        )
        row = cur.fetchone()
        if not row or not row[0]:
            return JSONResponse([])
        cluster_id = row[0]
        cur = conn.execute(
            """
            SELECT id, title, slug, article_type, word_count
            FROM articles
            WHERE cluster_id = ?
            ORDER BY article_type, title
            """,
            (cluster_id,),
        )
        cols = [d[0] for d in cur.description]
        articles = [dict(zip(cols, r)) for r in cur.fetchall()]
    return JSONResponse([
        {
            "article_id":   a["id"],
            "slug":         a["slug"] or "",
            "title":        a["title"] or a["slug"] or "Untitled",
            "filename":     f"{a['slug']}.md" if a["slug"] else "untitled.md",
            "article_type": a["article_type"] or "spoke",
            "word_count":   a["word_count"] or 0,
        }
        for a in articles
    ])
```

- [ ] **Step 4: Run tests — expect PASS**

```
pytest tests/test_output_viewer.py::test_viewer_articles_for_run tests/test_output_viewer.py::test_viewer_articles_unknown_run_returns_empty -v
```

Expected: both PASS

- [ ] **Step 5: Commit**

```
git add app.py tests/test_output_viewer.py
git commit -m "feat(viewer): GET /api/viewer/runs/{run_id}/articles"
```

---

## Task 4: API — Article Content

**Files:**
- Modify: `app.py`
- Modify: `tests/test_output_viewer.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_output_viewer.py`:

```python
def test_viewer_article_content(client):
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    articles = client.get(f"/api/viewer/runs/{runs[0]['run_id']}/articles").json()
    if not articles:
        pytest.skip("No articles for first run")
    r = client.get(f"/api/viewer/articles/{articles[0]['article_id']}")
    assert r.status_code == 200
    data = r.json()
    assert "content" in data
    assert "slug" in data
    assert "meta_title" in data
    assert "meta_description" in data
    assert "article_type" in data
    assert "word_count" in data
    assert "injection_count" in data
    assert isinstance(data["content"], str)


def test_viewer_article_not_found(client):
    r = client.get("/api/viewer/articles/nonexistent-article-xyz")
    assert r.status_code == 404
```

- [ ] **Step 2: Run tests to confirm they fail**

```
pytest tests/test_output_viewer.py::test_viewer_article_content tests/test_output_viewer.py::test_viewer_article_not_found -v
```

Expected: both FAIL — 404

- [ ] **Step 3: Add `import sqlite3` to `app.py`** if not already in the imports block (grep first: `grep -n "import sqlite3" app.py`). Add with the other stdlib imports if missing:

```python
import sqlite3
```

- [ ] **Step 4: Add the `_le_conn` helper and route to `app.py`** (inside OUTPUT VIEWER section)

```python
import re as _re

_LINK_ENGINE_DB = ROOT / "link_engine.db"


def _le_conn():
    return sqlite3.connect(str(_LINK_ENGINE_DB), check_same_thread=False)


@app.get("/api/viewer/articles/{article_id}")
async def viewer_article_content(article_id: str, user=Depends(require_user)):
    # 1. Canvas.db metadata
    with db_conn() as conn:
        cur = conn.execute(
            """
            SELECT id, title, slug, article_type, word_count,
                   meta_title, meta_description, content_md
            FROM articles WHERE id = ?
            """,
            (article_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Article not found")
        cols = [d[0] for d in cur.description]
        article = dict(zip(cols, row))

    slug = article["slug"] or ""
    content = ""
    file_path = None

    # 2. Try injected file from link_engine.db
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute(
                "SELECT file_path FROM articles WHERE slug = ?", (slug,)
            )
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                file_path = le_row[0]
                fp = Path(file_path)
                if fp.exists():
                    content = fp.read_text(encoding="utf-8")
        except Exception:
            pass

    # 3. Fall back to canvas.db content_md
    if not content:
        content = article.get("content_md") or ""

    # 4. Count markdown links as proxy for injection count
    injection_count = len(_re.findall(r'\[.+?\]\(.+?\)', content))

    return JSONResponse({
        "article_id":       article["id"],
        "slug":             slug,
        "title":            article["title"] or "",
        "meta_title":       article["meta_title"] or "",
        "meta_description": article["meta_description"] or "",
        "article_type":     article["article_type"] or "spoke",
        "word_count":       article["word_count"] or 0,
        "injection_count":  injection_count,
        "file_path":        file_path or "",
        "content":          content,
    })
```

- [ ] **Step 5: Run tests — expect PASS**

```
pytest tests/test_output_viewer.py::test_viewer_article_content tests/test_output_viewer.py::test_viewer_article_not_found -v
```

Expected: both PASS

- [ ] **Step 6: Commit**

```
git add app.py tests/test_output_viewer.py
git commit -m "feat(viewer): GET /api/viewer/articles/{id} — serve content from disk"
```

---

## Task 5: API — Save Article

**Files:**
- Modify: `app.py`
- Modify: `tests/test_output_viewer.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_output_viewer.py`:

```python
def test_viewer_save_not_found(client):
    r = client.post(
        "/api/viewer/articles/nonexistent-article-xyz/save",
        json={"content": "# Test"},
    )
    assert r.status_code == 404


def test_viewer_save_returns_200_or_409(client):
    """200 if article has an injected file; 409 if no file path exists yet."""
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    articles = client.get(f"/api/viewer/runs/{runs[0]['run_id']}/articles").json()
    if not articles:
        pytest.skip("No articles")
    r = client.post(
        f"/api/viewer/articles/{articles[0]['article_id']}/save",
        json={"content": "# Test save content"},
    )
    assert r.status_code in (200, 409)
    if r.status_code == 200:
        assert r.json()["success"] is True
```

- [ ] **Step 2: Run tests to confirm they fail**

```
pytest tests/test_output_viewer.py::test_viewer_save_not_found tests/test_output_viewer.py::test_viewer_save_returns_200_or_409 -v
```

Expected: both FAIL — 404 (route doesn't exist)

- [ ] **Step 3: Add route to `app.py`**

```python
@app.post("/api/viewer/articles/{article_id}/save")
async def viewer_save_article(
    article_id: str, request: Request, user=Depends(require_user)
):
    body = await request.json()
    content = body.get("content", "")

    # Get slug from canvas.db
    with db_conn() as conn:
        cur = conn.execute("SELECT slug FROM articles WHERE id = ?", (article_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Article not found")
        slug = row[0] or ""

    # Get file_path from link_engine.db
    file_path = None
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute(
                "SELECT file_path FROM articles WHERE slug = ?", (slug,)
            )
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                file_path = le_row[0]
        except Exception:
            pass

    if not file_path:
        raise HTTPException(
            status_code=409,
            detail="No file path found — article may not have been injected yet",
        )

    fp = Path(file_path)
    if not fp.exists():
        raise HTTPException(
            status_code=409, detail=f"File not found on disk: {file_path}"
        )

    # Back up original on first save
    bak = fp.with_suffix(".md.bak")
    if not bak.exists():
        bak.write_text(fp.read_text(encoding="utf-8"), encoding="utf-8")

    fp.write_text(content, encoding="utf-8")
    return JSONResponse({"success": True, "file_path": str(fp)})
```

- [ ] **Step 4: Run tests — expect PASS**

```
pytest tests/test_output_viewer.py::test_viewer_save_not_found tests/test_output_viewer.py::test_viewer_save_returns_200_or_409 -v
```

Expected: both PASS

- [ ] **Step 5: Run full test file**

```
pytest tests/test_output_viewer.py -v
```

Expected: all PASS

- [ ] **Step 6: Commit**

```
git add app.py tests/test_output_viewer.py
git commit -m "feat(viewer): POST /api/viewer/articles/{id}/save — write to disk with .bak"
```

---

## Task 6: HTML Template — Full Layout + CSS

**Files:**
- Modify: `templates/output_viewer.html` (replace stub)

- [ ] **Step 1: Replace `templates/output_viewer.html` with full layout**

```html
{% extends "base.html" %}
{% block title %}Output Viewer{% endblock %}

{% block head_extra %}
<style>
  body { overflow: hidden; }

  .vw-wrap {
    display: flex; flex-direction: column;
    height: calc(100vh - 52px);
    background: #0d0f1a; color: #e2e8f0;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    font-size: 13px;
  }

  /* Top bar */
  .vw-topbar { background:#111827; border-bottom:1px solid #1f2937; padding:7px 16px; display:flex; flex-direction:column; gap:6px; flex-shrink:0; }
  .vw-row    { display:flex; align-items:center; gap:10px; }
  .vw-lbl    { color:#6b7280; font-size:10px; text-transform:uppercase; letter-spacing:.08em; white-space:nowrap; min-width:50px; }
  .vw-sel    { background:#1f2937; border:1px solid #374151; border-radius:6px; color:#e2e8f0; padding:5px 10px; font-size:12px; flex:1; max-width:480px; cursor:pointer; }
  .vw-spacer { flex:1; }
  .vw-ctr    { color:#6b7280; font-size:11px; white-space:nowrap; }
  .vw-badge  { font-size:11px; padding:3px 10px; border-radius:10px; white-space:nowrap; }
  .badge-saved   { background:#052e16; color:#4ade80; border:1px solid #166534; }
  .badge-unsaved { background:#431407; color:#fb923c; border:1px solid #9a3412; }
  .vw-btn { display:inline-flex; align-items:center; gap:5px; padding:5px 13px; border-radius:6px; font-size:12px; font-weight:500; border:none; cursor:pointer; white-space:nowrap; }
  .btn-save     { background:#1d4ed8; color:#fff; }
  .btn-download { background:#065f46; color:#6ee7b7; }
  .vw-btn:disabled { opacity:.45; cursor:not-allowed; }

  /* Frontmatter + SERP */
  .vw-fm  { background:#111827; border-bottom:1px solid #1f2937; padding:8px 16px; display:flex; align-items:stretch; flex-shrink:0; flex-wrap:wrap; }
  .vw-fm-fields { display:flex; gap:20px; align-items:center; flex-wrap:wrap; flex:1; }
  .vw-ff  { display:flex; flex-direction:column; gap:2px; }
  .vw-fl  { color:#4b5563; font-size:10px; text-transform:uppercase; letter-spacing:.08em; }
  .vw-fv  { color:#e2e8f0; font-size:12px; max-width:200px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .fv-slug  { color:#60a5fa; font-family:monospace; font-size:11px; }
  .fv-type  { color:#a78bfa; }
  .fv-count { color:#34d399; }
  .vw-sep { width:1px; background:#1f2937; margin:0 18px; flex-shrink:0; }

  /* SERP card */
  .vw-serp { background:#080d14; border:1px solid #1e3a5f; border-radius:8px; padding:9px 13px; min-width:280px; max-width:340px; flex-shrink:0; }
  .serp-lbl   { color:#374151; font-size:9px; text-transform:uppercase; letter-spacing:.1em; margin-bottom:4px; }
  .serp-url   { color:#22c55e; font-size:11px; margin-bottom:2px; }
  .serp-title { color:#60a5fa; font-size:13px; font-weight:500; margin-bottom:3px; line-height:1.25; }
  .serp-desc  { color:#94a3b8; font-size:11px; line-height:1.45; }
  .serp-cts   { display:flex; gap:12px; margin-top:5px; }
  .sc-ok   { font-size:10px; color:#4ade80; }
  .sc-warn { font-size:10px; color:#fbbf24; }
  .sc-err  { font-size:10px; color:#f87171; }

  /* Split pane */
  .vw-split { display:flex; flex:1; overflow:hidden; }
  .vw-pane  { flex:1; display:flex; flex-direction:column; overflow:hidden; }
  .vw-ph    { background:#111827; padding:5px 14px; font-size:10px; text-transform:uppercase; letter-spacing:.1em; border-bottom:1px solid #1f2937; display:flex; align-items:center; gap:6px; flex-shrink:0; }
  .ph-editor  { color:#60a5fa; }
  .ph-preview { color:#818cf8; }
  .vw-dot  { width:6px; height:6px; border-radius:50%; display:inline-block; }
  .dot-b { background:#3b82f6; }
  .dot-p { background:#8b5cf6; }
  .vw-div { width:3px; background:#1f2937; flex-shrink:0; transition:background .15s; cursor:col-resize; }
  .vw-div:hover { background:#3b82f6; }

  /* Editor */
  #vw-ed { flex:1; overflow:auto; background:#0d1117; }
  #vw-ed .cm-editor  { height:100%; font-size:13px; line-height:1.75; }
  #vw-ed .cm-scroller { overflow:auto; }

  /* Preview */
  #vw-pv { flex:1; overflow:auto; padding:20px 28px; background:#0f1117; }
  #vw-pv h1 { font-size:20px;font-weight:700;color:#f1f5f9;margin-bottom:12px; }
  #vw-pv h2 { font-size:15px;font-weight:600;color:#cbd5e1;margin:18px 0 8px; }
  #vw-pv h3 { font-size:13px;font-weight:600;color:#94a3b8;margin:14px 0 6px; }
  #vw-pv p  { color:#94a3b8;line-height:1.75;margin-bottom:12px;font-size:13px; }
  #vw-pv a  { color:#60a5fa;text-decoration:underline; }
  #vw-pv strong { color:#f1f5f9; }
  #vw-pv em { color:#c3b1e1;font-style:italic; }
  #vw-pv code { background:#1e2030;padding:1px 5px;border-radius:3px;font-family:monospace;font-size:12px; }
  #vw-pv ul,#vw-pv ol { padding-left:20px;color:#94a3b8;line-height:1.75;font-size:13px;margin-bottom:12px; }
  #vw-pv li { margin-bottom:3px; }
  #vw-pv blockquote { border-left:3px solid #374151;padding-left:12px;color:#6b7280;margin:12px 0; }

  /* Toast */
  .vw-toast { position:fixed;bottom:20px;right:20px;background:#450a0a;border:1px solid #991b1b;color:#fca5a5;padding:10px 16px;border-radius:8px;font-size:13px;z-index:9999;animation:vw-fi .2s ease; }
  @keyframes vw-fi { from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none} }

  .vw-empty { display:flex;align-items:center;justify-content:center;flex:1;color:#374151;font-size:14px; }
</style>
{% endblock %}

{% block body %}
<div class="vw-wrap">

  <!-- Top bar -->
  <div class="vw-topbar">
    <div class="vw-row">
      <span class="vw-lbl">Run</span>
      <select id="vw-run" class="vw-sel"><option value="">Loading…</option></select>
      <span class="vw-spacer"></span>
      <span id="vw-status" class="vw-badge badge-saved">● All saved</span>
      <button id="vw-save"     class="vw-btn btn-save"     disabled>💾 Save</button>
      <button id="vw-download" class="vw-btn btn-download" disabled>↓ Download .md</button>
    </div>
    <div class="vw-row">
      <span class="vw-lbl">Article</span>
      <select id="vw-art" class="vw-sel"><option value="">— select a run first —</option></select>
      <span id="vw-ctr" class="vw-ctr"></span>
    </div>
  </div>

  <!-- Frontmatter + SERP bar -->
  <div class="vw-fm">
    <div class="vw-fm-fields">
      <div class="vw-ff"><span class="vw-fl">SEO Title</span><span id="fm-title" class="vw-fv" title="">—</span></div>
      <div class="vw-ff"><span class="vw-fl">Meta Desc</span><span id="fm-desc"  class="vw-fv" title="">—</span></div>
      <div class="vw-ff"><span class="vw-fl">Slug</span>     <span id="fm-slug"  class="vw-fv fv-slug">—</span></div>
      <div class="vw-ff"><span class="vw-fl">Type</span>     <span id="fm-type"  class="vw-fv fv-type">—</span></div>
      <div class="vw-ff"><span class="vw-fl">Words</span>    <span id="fm-words" class="vw-fv fv-count">—</span></div>
      <div class="vw-ff"><span class="vw-fl">Links</span>    <span id="fm-links" class="vw-fv fv-count">—</span></div>
    </div>
    <div class="vw-sep"></div>
    <div class="vw-serp">
      <div class="serp-lbl">Google Preview</div>
      <div id="sp-url"   class="serp-url">—</div>
      <div id="sp-title" class="serp-title">—</div>
      <div id="sp-desc"  class="serp-desc">—</div>
      <div class="serp-cts">
        <span id="sp-tct" class="sc-ok">Title: 0/60</span>
        <span id="sp-dct" class="sc-ok">Desc: 0/160</span>
      </div>
    </div>
  </div>

  <!-- Split pane -->
  <div class="vw-split">
    <div class="vw-pane">
      <div class="vw-ph ph-editor"><span class="vw-dot dot-b"></span> Markdown Editor</div>
      <div id="vw-ed"></div>
    </div>
    <div class="vw-div"></div>
    <div class="vw-pane">
      <div class="vw-ph ph-preview"><span class="vw-dot dot-p"></span> Rendered Preview</div>
      <div id="vw-pv"><div class="vw-empty">Select a run and article to begin</div></div>
    </div>
  </div>

</div>

<script>
  window._VW = {
    initialRun:     "{{ initial_run }}",
    initialArticle: "{{ initial_article }}",
    domain:         "alldoors.in/blogs",
  };
</script>
{% endblock %}

{% block scripts_extra %}
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script type="module">
/* placeholder — JS added in Task 7 */
console.log("Output Viewer loaded");
</script>
{% endblock %}
```

- [ ] **Step 2: Start server, open `/output-viewer`, verify layout renders**

```
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/output-viewer`. Expect: nav shows "Output Viewer" active, two dropdown rows, SERP card, split pane visible. No console errors.

- [ ] **Step 3: Commit**

```
git add templates/output_viewer.html
git commit -m "feat(viewer): full layout and CSS"
```

---

## Task 7: Full JavaScript — Editor, Preview, SERP, Cascade, Save, Download

**Files:**
- Modify: `templates/output_viewer.html` — replace the `{% block scripts_extra %}` placeholder script

- [ ] **Step 1: Replace the `<script type="module">` placeholder** inside `{% block scripts_extra %}` with this complete script (keep the `<script src="marked...">` line before it):

```html
<script type="module">
import { EditorView, basicSetup } from 'https://esm.sh/codemirror@6.0.1';
import { markdown }               from 'https://esm.sh/@codemirror/lang-markdown@6.3.2';
import { oneDark }                from 'https://esm.sh/@codemirror/theme-one-dark@6.1.2';

// ── State ──────────────────────────────────────────────────────────────────
const { initialRun, initialArticle, domain } = window._VW;
let currentArticleId = null;
let isDirty          = false;
let editor           = null;

// ── Helpers ────────────────────────────────────────────────────────────────
const el  = id  => document.getElementById(id);
const txt = (id, v) => { el(id).textContent = v; };

function parseFrontmatter(content) {
  const m = content.match(/^---\n([\s\S]*?)\n---/);
  if (!m) return {};
  const fm = {};
  m[1].split('\n').forEach(line => {
    const ci = line.indexOf(':');
    if (ci === -1) return;
    fm[line.slice(0, ci).trim()] = line.slice(ci + 1).trim().replace(/^["']|["']$/g, '');
  });
  return fm;
}

function getBody(content) {
  const m = content.match(/^---\n[\s\S]*?\n---\n([\s\S]*)/);
  return m ? m[1] : content;
}

function setStatus(state) {
  const b = el('vw-status');
  if (state === 'saved') {
    b.textContent = '● All saved';
    b.className   = 'vw-badge badge-saved';
    isDirty = false;
  } else {
    b.textContent = '● Unsaved changes';
    b.className   = 'vw-badge badge-unsaved';
  }
}

function showToast(msg) {
  const t = document.createElement('div');
  t.className   = 'vw-toast';
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 4000);
}

function updateCounter(sel) {
  el('vw-ctr').textContent = sel.options.length
    ? `${sel.selectedIndex + 1} of ${sel.options.length}` : '';
}

// ── Sync functions (run on every keystroke) ─────────────────────────────────
function syncPreview(content) {
  el('vw-pv').innerHTML = marked.parse(getBody(content));
}

function syncFmBar(content) {
  const fm    = parseFrontmatter(content);
  const title = fm.meta_title || fm.seo_title || '';
  const desc  = fm.meta_description || '';
  txt('fm-title', title || '—');
  txt('fm-desc',  desc  || '—');
  txt('fm-slug',  fm.slug || '—');
  txt('fm-type',  fm.article_type || '—');
  txt('fm-words', getBody(content).trim().split(/\s+/).filter(Boolean).length.toLocaleString());
  el('fm-title').title = title;
  el('fm-desc').title  = desc;
}

function syncSerp(content) {
  const fm    = parseFrontmatter(content);
  const title = fm.meta_title || fm.seo_title || fm.title || '';
  const desc  = fm.meta_description || '';
  const slug  = (fm.slug || '').replace(/^\//, '');
  txt('sp-url',   `${domain}${slug ? ' › ' + slug : ''}`);
  txt('sp-title', title || '—');
  txt('sp-desc',  desc  || '—');
  setCount('sp-tct', title.length, 60,  'Title');
  setCount('sp-dct', desc.length,  160, 'Desc');
}

function setCount(id, len, max, label) {
  const e = el(id);
  e.textContent = `${label}: ${len}/${max}`;
  e.className   = len > max ? 'sc-err' : len >= max * 0.92 ? 'sc-warn' : 'sc-ok';
}

// ── Editor ─────────────────────────────────────────────────────────────────
editor = new EditorView({
  extensions: [
    basicSetup,
    markdown(),
    oneDark,
    EditorView.lineWrapping,
    EditorView.updateListener.of(u => {
      if (!u.docChanged) return;
      const c = editor.state.doc.toString();
      syncPreview(c);
      syncFmBar(c);
      syncSerp(c);
      if (!isDirty) { isDirty = true; setStatus('unsaved'); }
    }),
  ],
  parent: el('vw-ed'),
});

function setEditorContent(text) {
  editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: text } });
  isDirty = false;
}

// ── Data loading ───────────────────────────────────────────────────────────
async function loadRuns() {
  const runs = await fetch('/api/viewer/runs').then(r => r.json());
  const sel  = el('vw-run');
  sel.innerHTML = runs.length
    ? runs.map(r =>
        `<option value="${r.run_id}">${r.run_id} — ${(r.created_at||'').slice(0,10)} — ${r.article_count} articles — ${r.topic}</option>`
      ).join('')
    : '<option value="">No runs found</option>';

  if (initialRun && runs.find(r => r.run_id === initialRun)) sel.value = initialRun;
  if (sel.value) await loadArticles(sel.value, initialArticle || null);
}

async function loadArticles(runId, preselect) {
  const arts = await fetch(`/api/viewer/runs/${runId}/articles`).then(r => r.json());
  const sel  = el('vw-art');
  sel.innerHTML = arts.length
    ? arts.map(a => `<option value="${a.article_id}">${a.filename}</option>`).join('')
    : '<option value="">No articles for this run</option>';
  updateCounter(sel);
  if (preselect && arts.find(a => a.article_id === preselect)) sel.value = preselect;
  if (sel.value) await loadArticle(sel.value);
}

async function loadArticle(articleId) {
  currentArticleId = articleId;
  el('vw-save').disabled     = false;
  el('vw-download').disabled = false;

  const data = await fetch(`/api/viewer/articles/${articleId}`).then(r => r.json());

  setEditorContent(data.content || '');
  syncPreview(data.content || '');

  // Seed fm bar from DB (overridden by syncFmBar on first keystroke)
  txt('fm-title', data.meta_title       || '—');
  txt('fm-desc',  data.meta_description || '—');
  txt('fm-slug',  data.slug             || '—');
  txt('fm-type',  data.article_type     || '—');
  txt('fm-words', (data.word_count || 0).toLocaleString());
  txt('fm-links', `${data.injection_count || 0} injected`);
  el('fm-title').title = data.meta_title       || '';
  el('fm-desc').title  = data.meta_description || '';

  syncSerp(data.content || '');
  setStatus('saved');
}

// ── Events ─────────────────────────────────────────────────────────────────
el('vw-run').addEventListener('change', e => {
  if (e.target.value) loadArticles(e.target.value, null);
});

el('vw-art').addEventListener('change', e => {
  updateCounter(e.target);
  if (e.target.value) loadArticle(e.target.value);
});

el('vw-save').addEventListener('click', async () => {
  if (!currentArticleId) return;
  try {
    const res = await fetch(`/api/viewer/articles/${currentArticleId}/save`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ content: editor.state.doc.toString() }),
    });
    res.ok ? setStatus('saved') : showToast(`Save failed (${res.status})`);
  } catch (err) {
    showToast('Save failed — ' + err.message);
  }
});

el('vw-download').addEventListener('click', () => {
  const content = editor.state.doc.toString();
  const fm      = parseFrontmatter(content);
  const slug    = (fm.slug || 'article').replace(/^\//, '').replace(/\//g, '-');
  const blob    = new Blob([content], { type: 'text/markdown' });
  const url     = URL.createObjectURL(blob);
  const a       = Object.assign(document.createElement('a'), { href: url, download: `${slug}.md` });
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
});

// ── Boot ───────────────────────────────────────────────────────────────────
loadRuns();
</script>
```

- [ ] **Step 2: Restart server and run full smoke test in browser**

```
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/output-viewer`. Check each of:
1. Run dropdown loads actual runs from DB
2. Selecting a run populates article dropdown
3. Selecting an article loads content into editor with syntax highlighting
4. Right pane renders markdown body
5. Typing in editor updates right pane live
6. Typing `meta_title:` value in frontmatter → SERP title and char count update
7. Typing `meta_description:` → SERP desc and char count update
8. Click Save → badge flips to "All saved"
9. Click Download → `.md` file downloads named after the slug

- [ ] **Step 3: Commit**

```
git add templates/output_viewer.html
git commit -m "feat(viewer): full JS — editor, preview, SERP, cascade selects, save, download"
```

---

## Task 8: Streamlit "Open in Viewer" Button

**Files:**
- Modify: `dashboard_components/output_viewer.py`

- [ ] **Step 1: Read the article rendering section**

Open `dashboard_components/output_viewer.py`. Search for `st.download_button` — that's the per-article download button. Note the variable name used for `run_id` in that scope (from `_fetch_runs()` and the selected run logic above it).

- [ ] **Step 2: Add "Open in Viewer →" link next to each article's download button**

Find the block that calls `st.download_button` for `.md` and add immediately after:

```python
# After: st.download_button(label="⬇ .md", ...)
_art_id = article.get("id", "")
_run_id = selected_run.get("id", "") if selected_run else ""
if _art_id and _run_id:
    st.link_button(
        "Open in Viewer →",
        f"http://127.0.0.1:8000/output-viewer?run={_run_id}&article={_art_id}",
    )
```

Note: replace `selected_run` with whatever variable holds the currently selected run dict in your reading of the file. The key needed is `"id"` (the pipeline run's ID string like `"prun-4114565a-5e6"`).

- [ ] **Step 3: Run Streamlit and verify**

```
streamlit run dashboard/app.py
```

Navigate to the Output Viewer section. Expect: each article shows "Open in Viewer →" button. Clicking it opens the FastAPI viewer at `http://127.0.0.1:8000/output-viewer?run=...&article=...` pre-loaded to that article.

- [ ] **Step 4: Commit**

```
git add dashboard_components/output_viewer.py
git commit -m "feat(viewer): add 'Open in Viewer' deep-link in Streamlit output tab"
```

---

## Final Smoke Test

- [ ] `pytest tests/test_output_viewer.py -v` — all PASS
- [ ] Open `/output-viewer` → select run → select article → editor loads with injected markdown
- [ ] Edit `meta_title` in frontmatter → SERP card title and char count update live
- [ ] Edit body → preview pane updates live, word count updates
- [ ] Click Save → "All saved" badge, `.md.bak` created on disk
- [ ] Click Download → file downloads named `{slug}.md`
- [ ] Open Streamlit output tab → "Open in Viewer →" links present per article
- [ ] `git push`
