# Pipeline Journey Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a two-panel observability page at `/runs/{run_id}/journey` that lets users trace the full content pipeline: input keyword → PAA questions → related searches → SERP data → keyword brief → final article.

**Architecture:** Three backend endpoints added to `app.py` (HTML page route + two JSON APIs). A single `_journey.html` template fetches all run data in one shot from `/api/journey/{run_id}` and renders five sequential stage tabs client-side. Article-level brief data is fetched on demand via `/api/journey/{run_id}/article/{article_id}/brief` when an article is selected in the left rail.

**Tech Stack:** FastAPI + Jinja2 (existing), vanilla JS (no new frameworks), `marked.js` (already CDN-loaded in output_viewer), `load_agent_output` / `get_pipeline_run` / `get_article` / `get_articles_by_cluster` helpers (all existing in app.py).

## Global Constraints

- Read-only page — no editing, no POSTs from the journey page
- All agent output files live at `runs/{run_id}/{agent_name}/output.json`
- `load_agent_output(run_id, agent_name)` already imported in `app.py` from `orchestrator.py` — returns dict or None
- Template extends `base.html` and follows the pattern of `_intelligence.html`
- `_ctx(user, request=request, **kwargs)` is the standard template context builder in `app.py`
- Tests use `fastapi.testclient.TestClient` and `app.dependency_overrides[require_user]` — see `tests/test_output_viewer.py` for the exact pattern
- `get_articles_by_cluster(cluster_id)` returns `list[dict]` with keys: `id`, `title`, `slug`, `article_type`, `word_count`, `fact_check_score`, `internal_link_count`, `meta_title`, `meta_description`, `content_md`

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `app.py` | Modify | Add 3 new routes: HTML page + 2 JSON APIs |
| `templates/_journey.html` | Create | Full two-panel UI, all 5 stage tabs, JS data loading |
| `templates/_runs_list.html` | Modify | Add "Journey" link to each run row |
| `tests/test_journey.py` | Create | Route smoke tests + API shape tests |

---

## Task 1: Backend Routes

**Files:**
- Modify: `app.py` (add after line ~1147, after the `intelligence_view` function)
- Create: `tests/test_journey.py`

**Interfaces:**
- Produces:
  - `GET /runs/{run_id}/journey?article={article_id}` → HTML (200 or 404)
  - `GET /api/journey/{run_id}` → JSON (shape described below)
  - `GET /api/journey/{run_id}/article/{article_id}/brief` → JSON (shape described below)

---

- [ ] **Step 1: Write failing tests**

Create `tests/test_journey.py`:

```python
import pytest
from fastapi.testclient import TestClient
from app import app
from auth import require_user


def _mock_user():
    return {"username": "test", "role": "admin", "name": "Test"}


app.dependency_overrides[require_user] = _mock_user


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_journey_page_404_on_bad_run(client):
    r = client.get("/runs/nonexistent-run-id/journey")
    assert r.status_code == 404


def test_journey_api_404_on_bad_run(client):
    r = client.get("/api/journey/nonexistent-run-id")
    assert r.status_code == 404


def test_journey_api_shape(client):
    from db.artifacts import list_pipeline_runs
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    r = client.get(f"/api/journey/{run_id}")
    assert r.status_code == 200
    data = r.json()
    assert "run" in data
    assert "articles" in data
    assert "trend" in data
    assert "keyword_groups" in data
    assert "serp" in data
    assert "brief_signals" in data
    assert "keyword_volumes" in data
    assert isinstance(data["articles"], list)
    assert isinstance(data["keyword_groups"], list)
    assert "paa_questions" in data["trend"]
    assert "related_searches" in data["trend"]
    assert "ownership_summary" in data["serp"]
    assert "serp_features_table" in data["serp"]
    assert "raw_results" in data["serp"]


def test_journey_article_brief_404_on_bad_article(client):
    from db.artifacts import list_pipeline_runs
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    r = client.get(f"/api/journey/{run_id}/article/nonexistent-article-id/brief")
    assert r.status_code == 404


def test_journey_article_brief_shape(client):
    from db.artifacts import list_pipeline_runs
    from db.sqlite_ops import db_conn
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    run = runs[0]
    if not run.get("cluster_id"):
        pytest.skip("Run has no cluster_id")
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM articles WHERE cluster_id = ? LIMIT 1",
            (run["cluster_id"],)
        ).fetchone()
    if not row:
        pytest.skip("No articles for this run")
    article_id = row[0]
    r = client.get(f"/api/journey/{run_id}/article/{article_id}/brief")
    assert r.status_code == 200
    data = r.json()
    assert "article" in data
    assert "primary_keyword" in data
    assert "secondary_keywords" in data
    assert "keyword_volumes" in data
    assert "id" in data["article"]
    assert "word_count_target" in data["article"]
    assert "outline" in data["article"]
```

- [ ] **Step 2: Run tests to verify they fail**

```
pytest tests/test_journey.py -v
```
Expected: all tests fail with `404` or `AttributeError` (routes don't exist yet).

- [ ] **Step 3: Add the three routes to app.py**

In `app.py`, find the block after the `intelligence_view` function (around line 1147). Add the following three routes:

```python
# ─── Pipeline Journey ──────────────────────────────────────────────────────

@app.get("/runs/{run_id}/journey", response_class=HTMLResponse)
async def journey_view(
    request: Request,
    run_id: str,
    article: str = "",
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return templates.TemplateResponse(request, "_journey.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        initial_article=article,
        active_page="pipeline",
    ))


@app.get("/api/journey/{run_id}")
async def journey_api(run_id: str, user: dict = Depends(require_user)):
    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    trend      = load_agent_output(run_id, "trend_scout") or {}
    keyword_map = load_agent_output(run_id, "keyword_mapper") or {}
    competitor  = load_agent_output(run_id, "competitor_spy") or {}
    seo_intel   = load_agent_output(run_id, "seo_intelligence_engine") or {}
    ca          = load_agent_output(run_id, "content_architect") or {}

    brief_signals = seo_intel.get("content_brief_signals", [])
    brief_by_kw   = {b.get("primary_keyword", "").lower(): b for b in brief_signals}

    ca_articles = (ca.get("cluster_plan") or {}).get("articles", [])
    ca_by_db_id = {a.get("db_id"): a for a in ca_articles if a.get("db_id")}
    ca_by_slug  = {a.get("slug"): a for a in ca_articles if a.get("slug")}

    articles = []
    if run.get("cluster_id"):
        for a in get_articles_by_cluster(run["cluster_id"]):
            ca_art = ca_by_db_id.get(a["id"]) or ca_by_slug.get(a.get("slug", "")) or {}
            tk = ca_art.get("target_keywords") or {}
            primary_kw = tk.get("primary", "") if isinstance(tk, dict) else ""
            opp_score  = brief_by_kw.get(primary_kw.lower(), {}).get("opportunity_score", 0)
            articles.append({
                "article_id":       a["id"],
                "title":            a.get("title", ""),
                "slug":             a.get("slug", ""),
                "type":             a.get("article_type", ""),
                "primary_keyword":  primary_kw,
                "opportunity_score": opp_score,
            })

    domain_counts: dict = {}
    for row in competitor.get("serp_ownership", []):
        w = row.get("winner", "")
        if w:
            domain_counts[w] = domain_counts.get(w, 0) + 1
    ownership_summary = sorted(domain_counts.items(), key=lambda x: -x[1])

    raw_data = trend.get("raw_data", {})

    return JSONResponse({
        "run": {
            "id":             run["id"],
            "topic":          run.get("topic", ""),
            "created_at":     run.get("created_at", ""),
            "total_cost_usd": run.get("total_cost_usd"),
        },
        "articles":        articles,
        "trend": {
            "paa_questions":      raw_data.get("paa_questions", []),
            "related_searches":   raw_data.get("related_searches", []),
            "autocomplete":       raw_data.get("autocomplete", [])[:30],
            "trends":             raw_data.get("trends", {}),
            "serp_results_summary": raw_data.get("serp_results_summary", []),
        },
        "keyword_groups":   keyword_map.get("keyword_groups", []),
        "keyword_summary":  keyword_map.get("summary", ""),
        "serp": {
            "ownership_summary":  ownership_summary,
            "serp_features_table": seo_intel.get("serp_ownership_map", []),
            "raw_results":        competitor.get("raw_results", []),
        },
        "brief_signals":    brief_signals,
        "keyword_volumes":  seo_intel.get("keyword_volumes", {}),
        "seo_summary":      seo_intel.get("summary", ""),
    })


@app.get("/api/journey/{run_id}/article/{article_id}/brief")
async def journey_article_brief(
    run_id: str,
    article_id: str,
    user: dict = Depends(require_user),
):
    article = get_article(article_id)
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    seo_intel = load_agent_output(run_id, "seo_intelligence_engine") or {}
    ca        = load_agent_output(run_id, "content_architect") or {}

    ca_articles = (ca.get("cluster_plan") or {}).get("articles", [])
    ca_art = next(
        (a for a in ca_articles
         if a.get("db_id") == article_id or a.get("slug") == article.get("slug")),
        {}
    )

    tk = ca_art.get("target_keywords") or {}
    primary_kw      = tk.get("primary", "") if isinstance(tk, dict) else ""
    secondary_kws   = tk.get("secondary", []) if isinstance(tk, dict) else []
    word_count_target = ca_art.get("word_count_target") or article.get("word_count") or 0
    outline = ca_art.get("outline", [])

    brief_signals = seo_intel.get("content_brief_signals", [])
    matched_brief = next(
        (b for b in brief_signals
         if primary_kw and b.get("primary_keyword", "").lower() == primary_kw.lower()),
        None
    )

    all_volumes   = seo_intel.get("keyword_volumes", {})
    relevant_kws  = {k.lower() for k in ([primary_kw] + secondary_kws) if k}
    volumes       = {k: v for k, v in all_volumes.items() if k.lower() in relevant_kws}

    return JSONResponse({
        "article": {
            "id":                 article["id"],
            "title":              article.get("title", ""),
            "slug":               article.get("slug", ""),
            "type":               article.get("article_type", ""),
            "word_count_actual":  article.get("word_count") or 0,
            "word_count_target":  word_count_target,
            "fact_check_score":   article.get("fact_check_score"),
            "internal_link_count": article.get("internal_link_count") or 0,
            "meta_title":         article.get("meta_title", ""),
            "meta_description":   article.get("meta_description", ""),
            "outline":            outline,
        },
        "primary_keyword":   primary_kw,
        "secondary_keywords": secondary_kws,
        "brief":             matched_brief,
        "keyword_volumes":   volumes,
        "seo_summary":       seo_intel.get("summary", ""),
    })
```

- [ ] **Step 4: Run tests to verify they pass**

```
pytest tests/test_journey.py -v
```
Expected: all 5 tests pass.

- [ ] **Step 5: Commit**

```bash
git add app.py tests/test_journey.py
git commit -m "feat: add journey API endpoints and HTML route"
```

---

## Task 2: Template — Shell, Left Rail, Stage 1 (Trend)

**Files:**
- Create: `templates/_journey.html`

**Interfaces:**
- Consumes: `GET /api/journey/{run_id}` (Task 1)
- Template variables available from Jinja2: `run_id` (str), `initial_article` (str, may be empty)

---

- [ ] **Step 1: Create the template with shell layout and Stage 1**

Create `templates/_journey.html`:

```html
{% extends "base.html" %}
{% block title %}Journey — {{ run.topic or run_id }}{% endblock %}

{% block head_extra %}
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<style>
  /* ── Shell ── */
  .jny-wrap { display:flex; flex-direction:column; height:calc(100vh - 52px); overflow:hidden; background:#0d0f1a; color:#e2e8f0; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; font-size:13px; }
  .jny-topbar { background:#111827; border-bottom:1px solid #1f2937; padding:8px 16px; display:flex; align-items:center; gap:12px; flex-shrink:0; }
  .jny-topbar select { background:#1f2937; border:1px solid #374151; border-radius:6px; color:#e2e8f0; padding:4px 10px; font-size:12px; cursor:pointer; }
  .jny-topbar a { color:#6b7280; font-size:12px; text-decoration:none; }
  .jny-topbar a:hover { color:#e2e8f0; }
  .jny-body { display:flex; flex:1; overflow:hidden; }

  /* ── Left Rail ── */
  .jny-rail { width:240px; flex-shrink:0; background:#111827; border-right:1px solid #1f2937; display:flex; flex-direction:column; overflow:hidden; }
  .jny-rail-meta { padding:12px; border-bottom:1px solid #1f2937; flex-shrink:0; }
  .jny-topic { font-size:15px; font-weight:700; color:#f1f5f9; margin-bottom:4px; }
  .jny-meta-row { font-size:11px; color:#6b7280; }
  .jny-art-head { padding:8px 12px 4px; font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; flex-shrink:0; }
  .jny-art-list { flex:1; overflow-y:auto; }
  .jny-art-item { padding:8px 12px; cursor:pointer; border-bottom:1px solid #1a2030; }
  .jny-art-item:hover { background:#1a2535; }
  .jny-art-item.selected { background:#1e3a5f; border-left:3px solid #3b82f6; }
  .jny-art-title { font-size:12px; color:#cbd5e1; line-height:1.3; margin-bottom:3px; }
  .jny-art-kw { font-size:10px; color:#60a5fa; font-family:monospace; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .jny-art-score { font-size:10px; color:#34d399; float:right; }

  /* ── Main Panel ── */
  .jny-main { flex:1; display:flex; flex-direction:column; overflow:hidden; }
  .jny-tabs { display:flex; background:#0d0f1a; border-bottom:1px solid #1f2937; padding:0 16px; flex-shrink:0; }
  .jny-tab { padding:10px 16px; font-size:12px; font-weight:500; color:#6b7280; cursor:pointer; border-bottom:2px solid transparent; white-space:nowrap; }
  .jny-tab:hover { color:#94a3b8; }
  .jny-tab.active { color:#60a5fa; border-bottom-color:#3b82f6; }
  .jny-stage { flex:1; overflow-y:auto; padding:20px 24px; display:none; }
  .jny-stage.active { display:block; }

  /* ── Stage shared components ── */
  .jny-section { margin-bottom:28px; }
  .jny-section-title { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.1em; color:#4b5563; margin-bottom:10px; }
  .jny-hero { display:flex; align-items:center; gap:12px; background:#111827; border:1px solid #1f2937; border-radius:8px; padding:14px 18px; margin-bottom:20px; }
  .jny-hero-kw { font-size:18px; font-weight:700; color:#f1f5f9; }
  .badge { font-size:11px; padding:3px 9px; border-radius:10px; font-weight:600; white-space:nowrap; }
  .badge-up { background:#052e16; color:#4ade80; border:1px solid #166534; }
  .badge-down { background:#450a0a; color:#f87171; border:1px solid #991b1b; }
  .badge-flat { background:#1f2937; color:#9ca3af; border:1px solid #374151; }
  .badge-info { background:#1e3a5f; color:#93c5fd; border:1px solid #1d4ed8; }
  .badge-hub { background:#2d1b69; color:#c4b5fd; border:1px solid #6d28d9; }
  .badge-spoke { background:#1c3535; color:#5eead4; border:1px solid #0f766e; }
  .badge-faq { background:#3b1f00; color:#fb923c; border:1px solid #c2410c; }
  .badge-low { background:#052e16; color:#4ade80; }
  .badge-med { background:#2d1b00; color:#fbbf24; }
  .badge-high { background:#450a0a; color:#f87171; }
  .jny-callout { background:#0f1e35; border:1px solid #1e3a5f; border-radius:6px; padding:12px 16px; font-size:12px; color:#93c5fd; line-height:1.6; margin-bottom:16px; }

  /* ── Stage 1: PAA pills ── */
  .paa-grid { display:flex; flex-wrap:wrap; gap:6px; }
  .paa-pill { font-size:11px; padding:5px 11px; border-radius:14px; cursor:pointer; border:1px solid #374151; background:#1f2937; color:#cbd5e1; transition:background .15s; position:relative; }
  .paa-pill.covered { background:#052e16; color:#4ade80; border-color:#166534; }
  .paa-pill:hover .paa-tooltip { display:block; }
  .paa-tooltip { display:none; position:absolute; bottom:calc(100% + 6px); left:0; background:#1e293b; border:1px solid #334155; border-radius:6px; padding:6px 10px; font-size:11px; color:#e2e8f0; white-space:nowrap; z-index:10; min-width:180px; max-width:300px; white-space:normal; }

  /* ── Stage 1: related searches ── */
  .rs-group { margin-bottom:14px; }
  .rs-group-name { font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; margin-bottom:6px; }
  .rs-tags { display:flex; flex-wrap:wrap; gap:5px; }
  .rs-tag { font-size:11px; padding:3px 9px; border-radius:10px; background:#1f2937; color:#94a3b8; border:1px solid #374151; }

  /* ── Stage 2: keyword table ── */
  .kw-table { width:100%; border-collapse:collapse; font-size:12px; }
  .kw-table th { background:#0d0f1a; padding:8px 10px; font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; text-align:left; border-bottom:1px solid #1f2937; }
  .kw-table td { padding:8px 10px; border-bottom:1px solid #1a2030; vertical-align:middle; }
  .kw-table tr:hover td { background:#111827; }
  .kw-table tr.expanded td { background:#111827; }
  .kw-expand-row td { background:#0d1525 !important; padding:8px 16px 12px; }
  .kw-chips { display:flex; flex-wrap:wrap; gap:5px; margin-top:4px; }
  .kw-chip { font-size:10px; padding:2px 8px; border-radius:8px; background:#1f2937; color:#94a3b8; border:1px solid #374151; }
  .opp-bar { display:inline-block; height:6px; border-radius:3px; background:#1d4ed8; vertical-align:middle; }

  /* ── Stage 3: SERP ── */
  .domain-strip { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:16px; }
  .domain-pill { font-size:11px; padding:4px 12px; border-radius:12px; background:#1f2937; border:1px solid #374151; color:#e2e8f0; }
  .domain-pill span { color:#60a5fa; font-weight:700; }
  .serp-table { width:100%; border-collapse:collapse; font-size:12px; }
  .serp-table th { background:#0d0f1a; padding:8px 10px; font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; text-align:left; border-bottom:1px solid #1f2937; }
  .serp-table td { padding:8px 10px; border-bottom:1px solid #1a2030; vertical-align:top; }
  .serp-table tr.clickable { cursor:pointer; }
  .serp-table tr.clickable:hover td { background:#111827; }
  .serp-accordion td { background:#0d1525 !important; padding:0 !important; }
  .serp-results-inner { padding:10px 16px; }
  .sr-item { padding:8px 0; border-bottom:1px solid #1a2030; }
  .sr-item:last-child { border-bottom:none; }
  .sr-pos { display:inline-block; width:22px; height:22px; border-radius:50%; background:#1f2937; color:#9ca3af; font-size:10px; font-weight:700; text-align:center; line-height:22px; margin-right:8px; }
  .sr-title { color:#60a5fa; font-size:12px; }
  .sr-url { color:#4ade80; font-size:10px; font-family:monospace; margin:2px 0; }
  .sr-snippet { color:#94a3b8; font-size:11px; line-height:1.5; }
  .feat-badge { font-size:10px; padding:2px 6px; border-radius:8px; margin-right:3px; background:#1f2937; color:#94a3b8; border:1px solid #374151; }
  .feat-paa { background:#1e3a5f; color:#93c5fd; }
  .feat-snippet { background:#052e16; color:#4ade80; }
  .feat-ai { background:#2d1b69; color:#c4b5fd; }

  /* ── Stage 4: Brief ── */
  .brief-hero { background:#111827; border:1px solid #1f2937; border-radius:8px; padding:14px 18px; margin-bottom:20px; }
  .brief-art-title { font-size:15px; font-weight:700; color:#f1f5f9; margin-bottom:8px; }
  .brief-art-meta { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  .brief-kw-primary { font-size:14px; font-weight:700; color:#60a5fa; margin-bottom:8px; }
  .brief-kw-sec { display:flex; flex-wrap:wrap; gap:5px; }
  .vol-table { width:100%; border-collapse:collapse; font-size:12px; }
  .vol-table th { background:#0d0f1a; padding:7px 10px; font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; text-align:left; border-bottom:1px solid #1f2937; }
  .vol-table td { padding:7px 10px; border-bottom:1px solid #1a2030; }
  .paa-answer-list { list-style:none; padding:0; margin:0; }
  .paa-answer-list li { padding:6px 0; border-bottom:1px solid #1a2030; color:#cbd5e1; font-size:12px; display:flex; gap:8px; }
  .paa-num { color:#3b82f6; font-weight:700; font-size:11px; min-width:16px; }
  .brief-signals-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(160px,1fr)); gap:10px; }
  .brief-signal-card { background:#111827; border:1px solid #1f2937; border-radius:6px; padding:10px; }
  .bsc-label { font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; margin-bottom:4px; }
  .bsc-value { font-size:13px; font-weight:600; color:#e2e8f0; }
  .brief-all-cards { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:12px; }
  .brief-card { background:#111827; border:1px solid #1f2937; border-radius:8px; padding:14px; }
  .brief-card-title { font-size:12px; font-weight:600; color:#f1f5f9; margin-bottom:6px; }
  .brief-card-kw { font-size:12px; color:#60a5fa; margin-bottom:8px; }

  /* ── Stage 5: Article ── */
  .art-stats-bar { display:flex; gap:20px; background:#111827; border:1px solid #1f2937; border-radius:8px; padding:12px 18px; margin-bottom:20px; align-items:center; flex-wrap:wrap; }
  .art-stat { display:flex; flex-direction:column; gap:2px; }
  .art-stat-label { font-size:10px; text-transform:uppercase; letter-spacing:.08em; color:#4b5563; }
  .art-stat-value { font-size:14px; font-weight:700; color:#e2e8f0; }
  .wc-bar-wrap { background:#1f2937; border-radius:3px; height:6px; width:120px; overflow:hidden; }
  .wc-bar-fill { height:100%; background:#1d4ed8; border-radius:3px; transition:width .3s; }
  .serp-card { background:#080d14; border:1px solid #1e3a5f; border-radius:8px; padding:12px 16px; margin-bottom:20px; max-width:600px; }
  .serp-card-url { color:#4ade80; font-size:11px; margin-bottom:3px; }
  .serp-card-title { color:#60a5fa; font-size:15px; font-weight:600; margin-bottom:4px; }
  .serp-card-desc { color:#94a3b8; font-size:12px; line-height:1.5; }
  .art-two-col { display:grid; grid-template-columns:240px 1fr; gap:20px; }
  .art-outline { background:#111827; border:1px solid #1f2937; border-radius:8px; padding:14px; font-size:12px; height:fit-content; position:sticky; top:0; }
  .outline-item { padding:3px 0; color:#94a3b8; }
  .outline-h2 { color:#cbd5e1; font-weight:600; margin-top:6px; }
  .outline-h3 { color:#6b7280; padding-left:12px; font-size:11px; }
  .art-content { background:#111827; border:1px solid #1f2937; border-radius:8px; padding:20px; }
  .art-content h1,.art-content h2 { color:#f1f5f9; border-bottom:1px solid #1f2937; padding-bottom:6px; margin-top:20px; }
  .art-content h3 { color:#cbd5e1; margin-top:16px; }
  .art-content p { color:#94a3b8; line-height:1.7; }
  .art-content a { color:#60a5fa; }
  .art-content code { background:#1f2937; padding:2px 6px; border-radius:4px; font-size:11px; }
  .art-content blockquote { border-left:3px solid #3b82f6; padding-left:12px; color:#6b7280; }
  .art-no-select { display:flex; align-items:center; justify-content:center; height:200px; color:#4b5563; font-size:14px; flex-direction:column; gap:8px; }
  .jny-open-btn { display:inline-flex; align-items:center; gap:6px; padding:7px 14px; background:#1d4ed8; color:#fff; border-radius:6px; font-size:12px; font-weight:500; text-decoration:none; margin-bottom:16px; }
  .jny-open-btn:hover { background:#2563eb; }
</style>
{% endblock %}

{% block body %}
<div class="jny-wrap">

  <!-- Topbar -->
  <div class="jny-topbar">
    <span style="color:#6b7280;font-size:11px;text-transform:uppercase;letter-spacing:.08em;">Pipeline Journey</span>
    <span id="jny-topic-chip" style="font-size:13px;font-weight:600;color:#f1f5f9;">{{ run.topic or run_id }}</span>
    <span style="flex:1"></span>
    <a href="/runs/{{ run_id }}">← back to run</a>
  </div>

  <div class="jny-body">
    <!-- Left Rail -->
    <div class="jny-rail">
      <div class="jny-rail-meta">
        <div class="jny-topic" id="jny-rail-topic">{{ run.topic or run_id }}</div>
        <div class="jny-meta-row" id="jny-rail-date">{{ (run.created_at or '')[:10] }}</div>
        <div class="jny-meta-row" id="jny-rail-cost"></div>
      </div>
      <div class="jny-art-head">Articles</div>
      <div class="jny-art-list" id="jny-art-list">
        <div style="padding:12px;color:#4b5563;font-size:12px;">Loading…</div>
      </div>
    </div>

    <!-- Main Panel -->
    <div class="jny-main">
      <div class="jny-tabs">
        <div class="jny-tab active" onclick="showTab(1)">1 · Trend</div>
        <div class="jny-tab" onclick="showTab(2)">2 · Keywords</div>
        <div class="jny-tab" onclick="showTab(3)">3 · SERP</div>
        <div class="jny-tab" onclick="showTab(4)">4 · Brief</div>
        <div class="jny-tab" onclick="showTab(5)">5 · Article</div>
      </div>

      <!-- Stage 1: Trend -->
      <div class="jny-stage active" id="stage-1">
        <div style="color:#4b5563;font-size:13px;">Loading…</div>
      </div>

      <!-- Stage 2: Keywords -->
      <div class="jny-stage" id="stage-2">
        <div style="color:#4b5563;font-size:13px;">Loading…</div>
      </div>

      <!-- Stage 3: SERP -->
      <div class="jny-stage" id="stage-3">
        <div style="color:#4b5563;font-size:13px;">Loading…</div>
      </div>

      <!-- Stage 4: Brief -->
      <div class="jny-stage" id="stage-4">
        <div style="color:#4b5563;font-size:13px;">Select an article in the left rail to see its brief.</div>
      </div>

      <!-- Stage 5: Article -->
      <div class="jny-stage" id="stage-5">
        <div style="color:#4b5563;font-size:13px;">Select an article in the left rail to view it.</div>
      </div>
    </div>
  </div>
</div>

<script>
const RUN_ID          = {{ run_id | tojson }};
const INITIAL_ARTICLE = {{ initial_article | tojson }};
let journeyData    = null;
let selectedId     = null;
let briefData      = null;
let articleContent = null;
let currentTab     = 1;

// ── Utilities ──────────────────────────────────────────────────────────────
function esc(s) {
  return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function el(id) { return document.getElementById(id); }

function showTab(n) {
  currentTab = n;
  document.querySelectorAll('.jny-tab').forEach((t,i) => t.classList.toggle('active', i+1===n));
  document.querySelectorAll('.jny-stage').forEach((s,i) => s.classList.toggle('active', i+1===n));
}

// ── Left rail ──────────────────────────────────────────────────────────────
function renderRail(articles) {
  if (!articles.length) {
    el('jny-art-list').innerHTML = '<div style="padding:12px;color:#4b5563;font-size:12px;">No articles found.</div>';
    return;
  }
  el('jny-art-list').innerHTML = articles.map(a => `
    <div class="jny-art-item${selectedId===a.article_id?' selected':''}"
         id="rail-${esc(a.article_id)}"
         onclick="selectArticle(${JSON.stringify(a.article_id)})">
      <div class="jny-art-score">${a.opportunity_score||''}</div>
      <div class="jny-art-title">${esc(a.title)}</div>
      <div class="jny-art-kw">${esc(a.primary_keyword||a.slug)}</div>
    </div>`).join('');
}

function updateRailSelection() {
  document.querySelectorAll('.jny-art-item').forEach(el => el.classList.remove('selected'));
  const node = document.getElementById(`rail-${selectedId}`);
  if (node) node.classList.add('selected');
}

// ── Stage 1: Trend ─────────────────────────────────────────────────────────
function buildPaaCoverage(briefSignals) {
  const map = {};
  for (const b of briefSignals) {
    for (const q of (b.paa_questions_to_answer || [])) {
      if (!map[q]) map[q] = [];
      map[q].push(b.primary_keyword);
    }
  }
  return map;
}

function groupRelatedSearches(searches, topic) {
  const stopWords = new Set(topic.toLowerCase().split(/\s+/));
  const groups = {};
  for (const s of searches) {
    const words = s.toLowerCase().split(/\s+/).filter(w => !stopWords.has(w) && w.length > 2);
    const key = words[0] || 'other';
    if (!groups[key]) groups[key] = [];
    groups[key].push(s);
  }
  return groups;
}

function renderStage1() {
  const t = journeyData.trend;
  const tr = t.trends || {};
  const dir = tr.direction === 'up' ? 'badge-up' : tr.direction === 'down' ? 'badge-down' : 'badge-flat';
  const dirText = tr.direction === 'up' ? '▲ Trending up' : tr.direction === 'down' ? '▼ Trending down' : '→ Stable';
  const paaCoverage = buildPaaCoverage(journeyData.brief_signals);
  const rsGroups = groupRelatedSearches(t.related_searches, journeyData.run.topic);

  const paaHtml = t.paa_questions.map(q => {
    const covered = paaCoverage[q];
    const cls = covered ? 'paa-pill covered' : 'paa-pill';
    const tip = covered
      ? `<span class="paa-tooltip">Covered by: ${esc(covered.join(', '))}</span>`
      : `<span class="paa-tooltip">Not covered by any article brief</span>`;
    return `<span class="${cls}">${esc(q)}${tip}</span>`;
  }).join('');

  const rsHtml = Object.entries(rsGroups).sort((a,b) => b[1].length - a[1].length).slice(0, 15).map(([key, items]) =>
    `<div class="rs-group">
      <div class="rs-group-name">${esc(key)}</div>
      <div class="rs-tags">${items.slice(0,12).map(s => `<span class="rs-tag">${esc(s)}</span>`).join('')}</div>
    </div>`
  ).join('');

  const acHtml = t.autocomplete.map(s => `<div style="padding:3px 0;color:#94a3b8;font-family:monospace;font-size:11px;">${esc(s)}</div>`).join('');

  el('stage-1').innerHTML = `
    <div class="jny-hero">
      <span class="jny-hero-kw">${esc(journeyData.run.topic)}</span>
      <span class="badge ${dir}">${dirText}</span>
      ${tr.average_interest ? `<span class="badge badge-flat">avg interest: ${tr.average_interest}</span>` : ''}
      ${tr.peak_interest ? `<span class="badge badge-flat">peak: ${tr.peak_interest}</span>` : ''}
    </div>

    <div class="jny-section">
      <div class="jny-section-title">People Also Ask (${t.paa_questions.length}) — <span style="color:#4ade80">green = covered in a brief</span></div>
      <div class="paa-grid">${paaHtml}</div>
    </div>

    <div class="jny-section">
      <div class="jny-section-title">Related Searches (${t.related_searches.length})</div>
      ${rsHtml}
    </div>

    <div class="jny-section">
      <div class="jny-section-title">Autocomplete Suggestions</div>
      <div style="background:#111827;border:1px solid #1f2937;border-radius:6px;padding:10px 14px;max-height:200px;overflow-y:auto;">
        ${acHtml}
      </div>
    </div>`;
}

// ── Init ────────────────────────────────────────────────────────────────────
async function init() {
  journeyData = await fetch(`/api/journey/${RUN_ID}`).then(r => r.json());
  if (journeyData.run.total_cost_usd) {
    el('jny-rail-cost').textContent = `$${Number(journeyData.run.total_cost_usd).toFixed(4)}`;
  }
  renderRail(journeyData.articles);
  renderStage1();
  renderStage2();
  renderStage3();
  if (INITIAL_ARTICLE) {
    await selectArticle(INITIAL_ARTICLE);
    showTab(4);
  }
}

init();
</script>
{% endblock %}
```

- [ ] **Step 2: Verify the page loads (smoke test)**

Start the server and open `/runs/{any_run_id}/journey` in the browser. Verify:
- Left rail shows articles
- Stage 1 tab is active and shows PAA pills, related searches, autocomplete
- Green pills appear for PAA questions that are in a brief
- Topbar shows the topic and "← back to run" link
- No JS console errors

- [ ] **Step 3: Commit**

```bash
git add templates/_journey.html
git commit -m "feat: journey template shell, left rail, and Stage 1 (Trend)"
```

---

## Task 3: Stage 2 (Keywords) + Stage 3 (SERP)

**Files:**
- Modify: `templates/_journey.html` (add `renderStage2` and `renderStage3` JS functions, replacing the placeholder `Loading…` content)

**Interfaces:**
- Consumes: `journeyData.keyword_groups`, `journeyData.keyword_summary`, `journeyData.serp` (from Task 1 API)

---

- [ ] **Step 1: Add renderStage2 to the `<script>` block**

In `templates/_journey.html`, add the following function **before the `init()` call** at the bottom of the `<script>` block:

```javascript
// ── Stage 2: Keywords ──────────────────────────────────────────────────────
function renderStage2() {
  const groups = [...journeyData.keyword_groups].sort((a,b) => (b.opportunity_score||0) - (a.opportunity_score||0));

  const intentColor = { informational:'badge-info', transactional:'badge-up', navigational:'badge-flat', commercial:'badge-med' };

  const rows = groups.map((g, i) => {
    const barW = Math.round((g.opportunity_score||0) / 100 * 80);
    const compCls = g.competition === 'low' ? 'badge-low' : g.competition === 'high' ? 'badge-high' : 'badge-med';
    const supKws = (g.supporting_keywords||[]).map(k => `<span class="kw-chip">${esc(k)}</span>`).join('');
    return `
      <tr class="clickable" onclick="toggleKwExpand(${i})">
        <td style="font-weight:600;color:#cbd5e1">${esc(g.group_name||'')}</td>
        <td style="color:#60a5fa">${esc(g.primary_keyword||'')}</td>
        <td><span class="badge ${intentColor[g.intent]||'badge-flat'}">${esc(g.intent||'')}</span></td>
        <td style="color:#94a3b8">${esc(g.estimated_volume||'')}</td>
        <td><span class="badge ${compCls}">${esc(g.competition||'')}</span></td>
        <td><span class="opp-bar" style="width:${barW}px"></span> <span style="font-size:11px;color:#6b7280">${g.opportunity_score||0}</span></td>
      </tr>
      <tr class="kw-expand-row" id="kw-exp-${i}" style="display:none">
        <td colspan="6">
          <div style="color:#6b7280;font-size:10px;text-transform:uppercase;letter-spacing:.08em;margin-bottom:6px;">Supporting keywords</div>
          <div class="kw-chips">${supKws}</div>
        </td>
      </tr>`;
  }).join('');

  el('stage-2').innerHTML = `
    ${journeyData.keyword_summary ? `<div class="jny-callout">${esc(journeyData.keyword_summary)}</div>` : ''}
    <div class="jny-section">
      <div class="jny-section-title">Keyword Groups (${groups.length}) — click row to expand supporting keywords</div>
      <div style="overflow-x:auto">
        <table class="kw-table">
          <thead><tr>
            <th>Group</th><th>Primary Keyword</th><th>Intent</th>
            <th>Est. Volume</th><th>Competition</th><th>Opp. Score</th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>`;
}

window.toggleKwExpand = function(i) {
  const row = document.getElementById(`kw-exp-${i}`);
  if (row) row.style.display = row.style.display === 'none' ? '' : 'none';
};
```

- [ ] **Step 2: Add renderStage3 to the `<script>` block**

Add the following function right after `renderStage2`, still before `init()`:

```javascript
// ── Stage 3: SERP ──────────────────────────────────────────────────────────
function renderStage3() {
  const serp = journeyData.serp;

  const ownershipHtml = serp.ownership_summary.length
    ? serp.ownership_summary.slice(0, 8).map(([domain, count]) =>
        `<span class="domain-pill">${esc(domain)} <span>${count}</span></span>`
      ).join('')
    : '<span style="color:#4b5563;font-size:12px;">No ownership data</span>';

  // Build raw_results index by query for accordion
  const rawByQuery = {};
  for (const r of (serp.raw_results||[])) {
    rawByQuery[(r.query||'').toLowerCase()] = r.results || [];
  }

  const featRows = (serp.serp_features_table||[]).map((row, i) => {
    const domains = (row.top_domains||[]).slice(0,3).map(d =>
      `<span style="font-size:11px;color:#94a3b8;display:block">${esc(d)}</span>`).join('');
    const feats = (row.serp_features||[]).map(f => {
      const cls = f.includes('people_also') ? 'feat-badge feat-paa'
                : f.includes('featured') ? 'feat-badge feat-snippet'
                : f.includes('ai') ? 'feat-badge feat-ai'
                : 'feat-badge';
      const label = f.replace(/_/g,' ').replace('people also ask','PAA').replace('featured snippet','FS').replace('ai overview','AI');
      return `<span class="${cls}">${esc(label)}</span>`;
    }).join('');
    const oppCls = row.opportunity==='high' ? 'badge-up' : row.opportunity==='low' ? 'badge-high' : 'badge-med';
    const rawResults = rawByQuery[(row.query||'').toLowerCase()] || [];
    const resultsHtml = rawResults.slice(0,5).map(r => `
      <div class="sr-item">
        <span class="sr-pos">${r.position||'?'}</span>
        <span class="sr-title">${esc(r.title||'')}</span><br>
        <div class="sr-url">${esc((r.link||'').replace(/^https?:\/\//,'').split('/')[0])}</div>
        <div class="sr-snippet">${esc(r.snippet||'')}</div>
      </div>`).join('');
    return `
      <tr class="clickable" onclick="toggleSerpAccordion(${i})">
        <td style="color:#cbd5e1;max-width:220px">${esc(row.query||'')}</td>
        <td>${domains}</td>
        <td>${feats}</td>
        <td style="text-align:center;font-family:monospace;font-size:12px;color:#94a3b8">${row.aeo_score||'—'}</td>
        <td><span class="badge ${oppCls}">${esc(row.opportunity||'—')}</span></td>
      </tr>
      <tr class="serp-accordion" id="serp-acc-${i}" style="display:none">
        <td colspan="5">
          <div class="serp-results-inner">
            ${rawResults.length ? resultsHtml : '<span style="color:#4b5563;font-size:12px;">No raw results stored</span>'}
          </div>
        </td>
      </tr>`;
  }).join('');

  el('stage-3').innerHTML = `
    <div class="jny-section">
      <div class="jny-section-title">Competitor Ownership (queries dominated)</div>
      <div class="domain-strip">${ownershipHtml}</div>
    </div>
    <div class="jny-section">
      <div class="jny-section-title">SERP Features — click row to see top organic results</div>
      <div style="overflow-x:auto">
        <table class="serp-table">
          <thead><tr>
            <th>Query</th><th>Top Domains</th><th>Features</th><th>AEO</th><th>Opportunity</th>
          </tr></thead>
          <tbody>${featRows}</tbody>
        </table>
      </div>
    </div>`;
}

window.toggleSerpAccordion = function(i) {
  const row = document.getElementById(`serp-acc-${i}`);
  if (row) row.style.display = row.style.display === 'none' ? '' : 'none';
};
```

- [ ] **Step 3: Verify Stages 2 and 3 render correctly**

Open `/runs/{run_id}/journey` and click tabs 2 and 3:
- Stage 2: keyword groups table sorted by opportunity score, click row expands supporting keywords
- Stage 3: domain ownership strip, SERP features table, click a row expands organic results accordion

- [ ] **Step 4: Commit**

```bash
git add templates/_journey.html
git commit -m "feat: journey Stage 2 (Keywords) and Stage 3 (SERP)"
```

---

## Task 4: Stage 4 (Brief) + Stage 5 (Article)

**Files:**
- Modify: `templates/_journey.html` (add `selectArticle`, `renderStage4`, `renderStage5` JS functions)

**Interfaces:**
- Consumes: `GET /api/journey/{run_id}/article/{article_id}/brief` → `briefData` (Task 1)
- Consumes: `GET /api/viewer/articles/{article_id}` → `articleContent` (existing endpoint)
- `briefData` shape: `{ article: {id, title, slug, type, word_count_actual, word_count_target, fact_check_score, internal_link_count, meta_title, meta_description, outline[]}, primary_keyword, secondary_keywords[], brief: {paa_questions_to_answer[], recommended_schema, snippet_format, opportunity_score, aeo_opportunity_score, competitor_to_beat}, keyword_volumes: {kw: {avg_monthly_searches, volume_range, competition}}, seo_summary }`
- `articleContent` shape: `{ content: "markdown string", ... }` (from existing viewer API)

---

- [ ] **Step 1: Add selectArticle, renderStage4, renderStage5 to the `<script>` block**

Add the following three functions before `init()` in `templates/_journey.html`:

```javascript
// ── Article selection ───────────────────────────────────────────────────────
async function selectArticle(articleId) {
  selectedId = articleId;
  updateRailSelection();
  [briefData, articleContent] = await Promise.all([
    fetch(`/api/journey/${RUN_ID}/article/${articleId}/brief`).then(r => r.json()),
    fetch(`/api/viewer/articles/${articleId}`).then(r => r.json()),
  ]);
  renderStage4();
  renderStage5();
  if (currentTab >= 4) showTab(currentTab);
}

// ── Stage 4: Brief ─────────────────────────────────────────────────────────
function renderStage4() {
  if (!briefData) {
    el('stage-4').innerHTML = '<div class="art-no-select"><span>Select an article in the left rail to see its brief.</span></div>';
    return;
  }
  const a = briefData.article;
  const b = briefData.brief || {};
  const typeCls = a.type === 'hub' ? 'badge-hub' : a.type === 'faq' ? 'badge-faq' : 'badge-spoke';

  // Keyword volumes table
  const volRows = Object.entries(briefData.keyword_volumes).map(([kw, v]) => {
    const compCls = (v.competition||'') === 'low' ? 'badge-low' : (v.competition||'') === 'high' ? 'badge-high' : 'badge-med';
    return `<tr>
      <td style="color:#cbd5e1">${esc(kw)}</td>
      <td style="font-family:monospace;color:#34d399">${v.avg_monthly_searches != null ? v.avg_monthly_searches.toLocaleString() : '—'}</td>
      <td><span class="badge ${compCls}">${esc(v.volume_range||'—')}</span></td>
      <td><span class="badge ${compCls}">${esc(v.competition||'—')}</span></td>
    </tr>`;
  }).join('');

  // PAA to answer
  const paaHtml = (b.paa_questions_to_answer||[]).map((q,i) =>
    `<li><span class="paa-num">${i+1}.</span>${esc(q)}</li>`
  ).join('');

  // Brief signal cards
  const signals = [
    { label: 'Schema',       value: b.recommended_schema || '—' },
    { label: 'Snippet Format', value: b.snippet_format || '—' },
    { label: 'Opp. Score',   value: b.opportunity_score ?? '—' },
    { label: 'AEO Score',    value: b.aeo_opportunity_score ?? '—' },
    { label: 'Competitor',   value: b.competitor_to_beat || 'None' },
  ];
  const signalsHtml = signals.map(s =>
    `<div class="brief-signal-card"><div class="bsc-label">${esc(s.label)}</div><div class="bsc-value">${esc(String(s.value))}</div></div>`
  ).join('');

  el('stage-4').innerHTML = `
    <div class="brief-hero">
      <div class="brief-art-title">${esc(a.title)}</div>
      <div class="brief-art-meta">
        <span class="badge ${typeCls}">${esc(a.type||'article')}</span>
        <span style="font-family:monospace;font-size:11px;color:#60a5fa">/${esc(a.slug)}</span>
        <span style="font-size:11px;color:#6b7280">target: ${a.word_count_target.toLocaleString()} words</span>
      </div>
    </div>

    <div class="jny-section">
      <div class="jny-section-title">Target Keywords</div>
      <div class="brief-kw-primary">${esc(briefData.primary_keyword)}</div>
      <div class="brief-kw-sec">
        ${(briefData.secondary_keywords||[]).map(k => `<span class="kw-chip" style="font-size:12px">${esc(k)}</span>`).join('')}
      </div>
    </div>

    ${volRows ? `
    <div class="jny-section">
      <div class="jny-section-title">Keyword Volumes</div>
      <table class="vol-table">
        <thead><tr><th>Keyword</th><th>Avg Monthly</th><th>Volume Range</th><th>Competition</th></tr></thead>
        <tbody>${volRows}</tbody>
      </table>
    </div>` : ''}

    ${paaHtml ? `
    <div class="jny-section">
      <div class="jny-section-title">PAA Questions to Answer (${(b.paa_questions_to_answer||[]).length})</div>
      <ul class="paa-answer-list">${paaHtml}</ul>
    </div>` : ''}

    <div class="jny-section">
      <div class="jny-section-title">Brief Signals</div>
      <div class="brief-signals-grid">${signalsHtml}</div>
    </div>

    ${briefData.seo_summary ? `
    <div class="jny-section">
      <div class="jny-section-title">Why this brief?</div>
      <div class="jny-callout">${esc(briefData.seo_summary)}</div>
    </div>` : ''}`;
}

// ── Stage 5: Article ────────────────────────────────────────────────────────
function renderStage5() {
  if (!briefData || !articleContent) {
    el('stage-5').innerHTML = '<div class="art-no-select"><span>Select an article in the left rail to view it.</span></div>';
    return;
  }
  const a = briefData.article;
  const wca = a.word_count_actual || 0;
  const wct = a.word_count_target || 1;
  const wcPct = Math.min(100, Math.round(wca / wct * 100));
  const fcs   = a.fact_check_score != null ? `${a.fact_check_score}%` : '—';

  // Outline tree
  const outlineHtml = (a.outline||[]).map(line => {
    const trimmed = line.trimStart();
    if (trimmed.startsWith('H2:')) return `<div class="outline-item outline-h2">${esc(trimmed.slice(3).trim())}</div>`;
    if (trimmed.startsWith('H3:')) return `<div class="outline-item outline-h3">${esc(trimmed.slice(3).trim())}</div>`;
    return `<div class="outline-item" style="color:#4b5563">${esc(trimmed)}</div>`;
  }).join('');

  const content = articleContent.content || '';
  const rendered = typeof marked !== 'undefined' ? marked.parse(content) : `<pre>${esc(content)}</pre>`;

  el('stage-5').innerHTML = `
    <a class="jny-open-btn" href="/output-viewer?run=${RUN_ID}&article=${esc(a.id)}" target="_blank">↗ Open in Viewer</a>

    <div class="art-stats-bar">
      <div class="art-stat">
        <div class="art-stat-label">Words</div>
        <div class="art-stat-value">${wca.toLocaleString()} <span style="font-size:11px;color:#4b5563">/ ${wct.toLocaleString()}</span></div>
        <div class="wc-bar-wrap"><div class="wc-bar-fill" style="width:${wcPct}%"></div></div>
      </div>
      <div class="art-stat">
        <div class="art-stat-label">Fact Score</div>
        <div class="art-stat-value">${fcs}</div>
      </div>
      <div class="art-stat">
        <div class="art-stat-label">Internal Links</div>
        <div class="art-stat-value">${a.internal_link_count}</div>
      </div>
    </div>

    ${(a.meta_title || a.meta_description) ? `
    <div class="serp-card">
      <div class="serp-card-url">${esc((a.slug||'').replace(/^\/*/,''))}</div>
      <div class="serp-card-title">${esc(a.meta_title||a.title||'')}</div>
      <div class="serp-card-desc">${esc(a.meta_description||'')}</div>
    </div>` : ''}

    <div class="art-two-col">
      <div class="art-outline">
        <div style="font-size:10px;text-transform:uppercase;letter-spacing:.08em;color:#4b5563;margin-bottom:8px;">Outline</div>
        ${outlineHtml || '<div style="color:#4b5563;font-size:12px;">No outline data</div>'}
      </div>
      <div class="art-content">${rendered}</div>
    </div>`;
}
```

- [ ] **Step 2: Verify Stages 4 and 5**

Open `/runs/{run_id}/journey`, click an article in the left rail, then click tab 4:
- Brief hero shows article title, type badge, slug, word count target
- Keyword volumes table shows avg monthly searches
- PAA questions list is numbered
- Brief signal cards show schema, snippet format, scores

Click tab 5:
- Stats bar shows word count with progress bar, fact score, link count
- SERP card shows meta title and description
- Two-column layout: outline tree on left, rendered markdown on right
- "Open in Viewer" button links to the viewer page

- [ ] **Step 3: Commit**

```bash
git add templates/_journey.html
git commit -m "feat: journey Stage 4 (Brief) and Stage 5 (Article) with article filtering"
```

---

## Task 5: Entry Point

**Files:**
- Modify: `templates/_runs_list.html`

---

- [ ] **Step 1: Add Journey link to the run list**

`templates/_runs_list.html` currently renders each run as a single `<a>` tag. Replace it with a row that includes both the existing link and a "Journey" link:

Current content of `_runs_list.html`:
```html
{% if runs %}
<ul class="run-list">
  {% for r in runs %}
  <li>
    <a href="/?run_id={{ r.id }}">
      <code>{{ r.id[-8:] }}</code>
      <span class="topic">{{ (r.topic or '')[:20] }}</span>
      <span class="status status-{{ r.status or 'unknown' }}">{{ r.status or '?' }}</span>
    </a>
  </li>
  {% endfor %}
</ul>
{% else %}
<p class="muted">No runs yet.</p>
{% endif %}
```

Replace with:
```html
{% if runs %}
<ul class="run-list">
  {% for r in runs %}
  <li style="display:flex;align-items:center;gap:8px;">
    <a href="/?run_id={{ r.id }}" style="flex:1">
      <code>{{ r.id[-8:] }}</code>
      <span class="topic">{{ (r.topic or '')[:20] }}</span>
      <span class="status status-{{ r.status or 'unknown' }}">{{ r.status or '?' }}</span>
    </a>
    <a href="/runs/{{ r.id }}/journey"
       style="font-size:11px;padding:3px 9px;border-radius:8px;background:#1e3a5f;color:#93c5fd;border:1px solid #1d4ed8;text-decoration:none;white-space:nowrap;flex-shrink:0;"
       title="View pipeline journey for this run">
      Journey
    </a>
  </li>
  {% endfor %}
</ul>
{% else %}
<p class="muted">No runs yet.</p>
{% endif %}
```

- [ ] **Step 2: Verify the Journey link appears**

Open the home page (or any page with the runs sidebar). Confirm each run row now has a "Journey" chip that links to `/runs/{run_id}/journey`.

- [ ] **Step 3: End-to-end smoke test**

```
pytest tests/test_journey.py -v
```
All 5 tests should pass.

- [ ] **Step 4: Commit**

```bash
git add templates/_runs_list.html
git commit -m "feat: add Journey entry point to run list sidebar"
```

---

## Self-Review

**Spec coverage check:**
- ✅ URL `/runs/{run_id}/journey` — Task 1
- ✅ Deep-link `?article={id}` — Task 1 route + Task 2 `INITIAL_ARTICLE` + `init()` auto-selects and shows tab 4
- ✅ Two-panel layout (left rail + main panel) — Task 2
- ✅ Left rail: topic chip, date, cost, article list with primary keyword + opp score — Task 2
- ✅ 5 stage tabs (sticky) — Task 2
- ✅ Stage 1: hero row (trend direction), PAA pills with coverage coloring, related searches grouped, autocomplete — Task 2
- ✅ Stage 2: keyword groups table, expandable rows, summary callout — Task 3
- ✅ Stage 3: competitor ownership strip, SERP features table, raw results accordion — Task 3
- ✅ Stage 4: article hero, target keywords, volume table, PAA list, brief signals, reasoning callout — Task 4
- ✅ Stage 4 "no article" state — Task 4 `renderStage4` early return
- ✅ Stage 5: stats bar, SERP preview, outline + rendered markdown, Open in Viewer button — Task 4
- ✅ Clicking article on stages 1–3 does NOT auto-advance (only `selectArticle` re-renders 4+5; `showTab` stays at current) — Task 4
- ✅ Clicking article on stage 4 or 5 re-filters immediately (`if (currentTab >= 4) showTab(currentTab)`) — Task 4
- ✅ "Journey" entry point in runs list — Task 5
- ✅ `/api/journey/{run_id}` endpoint — Task 1
- ✅ `/api/journey/{run_id}/article/{article_id}/brief` endpoint — Task 1
- ✅ Tests for all endpoints — Task 1
- ✅ marked.js reused from output_viewer — Task 2 CDN import
- ✅ `load_agent_output` helper reused — Task 1 backend code
