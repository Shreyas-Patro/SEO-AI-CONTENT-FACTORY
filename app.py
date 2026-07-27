"""
AllDoors Dashboard — FastAPI + HTMX.

Run with:
    uvicorn app:app --host 0.0.0.0 --port 8000
(or use start_server.bat — 0.0.0.0 is required for LAN access, e.g. Prachi/Meenakshi)
"""
import asyncio
import json
import os
import sys
import io
import threading
import time as _time
import uuid
import zipfile
import re
from auth import optional_user
import traceback as _tb_mod
from pathlib import Path
from typing import Optional
from export_for_link_engine import export_cluster_to_zip, article_to_link_engine_md
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import (
    HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse,
)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
# Add near the other local imports
from link_engine_integration import (
    get_snapshot as interlink_snapshot,
    approve_anchor,
    reject_anchor,
    edit_anchor_text,
    inject_all_approved,
    ingest_single_article,
    ingest_bulk_files,
    ingest_bulk_paste,
    reprocess_corpus,
    delete_article_by_id,
    get_all_articles_with_content,
    get_injected_with_content,
    restore_article_from_backup,
    get_run_history as get_link_run_history,
)
ROOT = Path(__file__).parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

# Local imports (after sys.path tweak so they resolve when uvicorn is run from anywhere)
from auth import (
    SESSION_COOKIE,
    USERS,
    current_user,
    login,
    make_session_cookie,
    require_admin,
    require_user,
)
from db.artifacts import (
    delete_pipeline_run,
    get_pipeline_run,
    list_artifacts,
    list_pipeline_runs,
    load_artifact,
    load_state,
    save_artifact,
    update_pipeline_run,
)
from db.sqlite_ops import (
    add_article_history,
    db_conn,
    enqueue_topic,
    get_article,
    get_articles_by_cluster,
    get_verifications_for_article,
    list_topic_queue,
    update_article,
)
from jobs import job_manager

# ─── Ingestion job store ───────────────────────────────────────────────────
ingestion_jobs: dict = {}
_run_ingest_active: dict = {}  # run_id -> job_id for the currently running ingestion

_STAGE_RANGES = {
    "extract":      (0,  10),
    "chunk":        (10, 20),
    "fact_extract": (20, 85),
    "plausibility": (85, 100),
}


def _make_job() -> tuple:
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
    run_id,
    source_name: str,
):
    from ingestion.pipeline import ingest_document

    job = ingestion_jobs[job_id]
    if run_id:
        _run_ingest_active[run_id] = job_id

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
        if run_id:
            _run_ingest_active.pop(run_id, None)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

        def _evict():
            _time.sleep(3600)
            ingestion_jobs.pop(job_id, None)
        threading.Thread(target=_evict, daemon=True).start()
from orchestrator import (
    approve_gate,
    edit_agent_output,
    load_agent_console,
    load_agent_input,
    load_agent_metadata,
    load_agent_output,
    reject_gate,
    rerun_agent,
    run_gap_analysis,
    run_layer1,
    run_layer2,
    run_layer3,
    run_focused_l1,
    run_focused_l2,
    start_focused_article_run,
    start_pipeline_run,
)
from scheduler import start_scheduler
from citation_stripper import strip_citations
import config_loader

# ─── App setup ────────────────────────────────────────────────────────────

app = FastAPI(title="AllDoors Pipeline")

Path("static").mkdir(exist_ok=True)
Path("templates").mkdir(exist_ok=True)
Path("runs").mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")
templates.env.cache = None
templates.env.auto_reload = True


@app.exception_handler(Exception)
async def _all_errors(request: Request, exc: Exception):
    tb = _tb_mod.format_exc()
    print(f"\n[500] {request.url.path}\n{tb}", flush=True)
    return HTMLResponse(
        f"<h1>500 Internal Server Error</h1>"
        f"<pre style='background:#000;color:#0f0;padding:20px;white-space:pre-wrap'>{tb}</pre>",
        status_code=500,
    )

class AuthRedirectMiddleware(BaseHTTPMiddleware):
    """
    If a route raises HTTPException(401), redirect HTML clients to /login.
    JSON clients (HTMX/fetch) still get the 401 so client-side code can
    detect the auth failure cleanly.
    """
    async def dispatch(self, request: StarletteRequest, call_next):
        response: StarletteResponse = await call_next(request)
        if response.status_code == 401:
            accepts = request.headers.get("accept", "")
            wants_html = "text/html" in accepts and "application/json" not in accepts
            if wants_html and not request.url.path.startswith("/login"):
                redirect = RedirectResponse(
                    f"/login?next={request.url.path}",
                    status_code=303,
                )
                return redirect
        return response


app.add_middleware(AuthRedirectMiddleware)


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Reads the active_tenant cookie and sets request.state.tenant_id.
    Falls back to the user's first tenant (or 'alldoors') if the cookie
    is absent or names a tenant the user cannot access.
    """
    async def dispatch(self, request: StarletteRequest, call_next):
        user = current_user(request)
        if user:
            from auth import can_access_tenant, default_tenant
            from config_loader import get_tenant_display_name
            active_tenant = request.cookies.get("active_tenant", "")
            if not active_tenant or not can_access_tenant(user, active_tenant):
                active_tenant = default_tenant(user)
            request.state.tenant_id = active_tenant
            try:
                request.state.tenant_display_name = get_tenant_display_name(active_tenant)
            except Exception:
                request.state.tenant_display_name = active_tenant
        else:
            request.state.tenant_id = "alldoors"
            request.state.tenant_display_name = "AllDoors"
        return await call_next(request)


app.add_middleware(TenantMiddleware)


@app.get("/favicon.ico", include_in_schema=False)
async def _favicon():
    return HTMLResponse(content="", status_code=204)


# ─── Constants ────────────────────────────────────────────────────────────

ALL_AGENTS = [
    ("trend_scout",                "📡 Trend Scout",      1),
    ("competitor_spy",             "🕵️ Comp Spy",         1),
    ("keyword_mapper",             "🗺️ KW Mapper",        1),
    ("content_architect",          "🏗️ Architect",        2),
    ("outline_generator",          "📐 Outline",          2),
    ("faq_architect",              "❓ FAQs",             2),
    ("research_prompt_generator",  "🔬 Research",         2),
    ("lead_writer",                "✍️ Writer",           3),
    ("fact_verifier",              "🔍 Fact Verify",      3),
    ("brand_auditor",              "🎨 Brand Audit",      3),
    ("rewriter",                   "🔄 Rewriter",         3),
    ("meta_tagger",                "🏷️ Meta Tagger",      3),
]


# ─── Helpers ──────────────────────────────────────────────────────────────

def _ctx(user: dict, request=None, **kwargs) -> dict:
    """Base template context — every template gets user, is_admin, and tenant context."""
    from auth import get_user_tenants
    from config_loader import get_tenant_display_name, list_tenants

    tenant_id = "alldoors"
    if request is not None:
        tenant_id = getattr(request.state, "tenant_id", None) or "alldoors"

    try:
        tenant_display_name = get_tenant_display_name(tenant_id)
        user_tenant_ids = get_user_tenants((user or {}).get("username", ""))
        available_tenants = [
            {"id": t, "name": get_tenant_display_name(t)}
            for t in list_tenants() if t in user_tenant_ids
        ]
    except Exception:
        tenant_display_name = tenant_id
        available_tenants = []

    return {
        "user": user,
        "is_admin": (user or {}).get("role") == "admin",
        "tenant_id": tenant_id,
        "tenant_display_name": tenant_display_name,
        "available_tenants": available_tenants,
        **kwargs,
    }


def _agent_status(run_id: str, agent_name: str) -> str:
    base = ROOT / "runs" / run_id / agent_name
    if not base.exists():
        return "pending"
    out = base / "output.json"
    meta_f = base / "metadata.json"
    if out.exists():
        if meta_f.exists():
            try:
                d = json.loads(meta_f.read_text(encoding="utf-8"))
                if d.get("status") == "failed":
                    return "failed"
            except Exception:
                pass
        return "done"
    if (base / "input.json").exists():
        return "active"
    return "pending"


def _agent_meta_summary(run_id: str, agent_name: str) -> dict:
    meta = load_agent_metadata(run_id, agent_name) or {}
    return {
        "cost_usd": meta.get("cost_usd", 0) or 0,
        "duration_seconds": meta.get("duration_seconds", 0) or 0,
        "llm_calls": meta.get("llm_calls", 0) or 0,
        "serp_calls": meta.get("serp_calls", 0) or 0,
        "validation_problems": meta.get("validation_problems") or [],
        "attempts": meta.get("attempts") or 1,
    }


def _agents_grouped(run_id: str) -> list:
    layer_labels = {
        1: "Layer 1 — Discovery",
        2: "Layer 2 — Architecture",
        3: "Layer 3 — Writing & Quality",
    }
    by_layer = {1: [], 2: [], 3: []}
    for key, label, layer in ALL_AGENTS:
        status = _agent_status(run_id, key)
        meta = _agent_meta_summary(run_id, key) if status in ("done", "failed") else {}
        by_layer[layer].append({
            "key": key,
            "label": label,
            "status": status,
            "meta": meta,
        })
    return [
        {"num": n, "label": layer_labels[n], "agents": by_layer[n]}
        for n in (1, 2, 3)
    ]


def _job_state_for_run(run_id: str) -> dict:
    return {
        "l1": job_manager.is_active(f"{run_id}:l1"),
        "l2": job_manager.is_active(f"{run_id}:l2"),
        "l3": job_manager.is_active(f"{run_id}:l3"),
        "gap": job_manager.is_active(f"{run_id}:gap"),
        "ingest": job_manager.is_active(f"{run_id}:ingest"),
        "errors": {
            "l1": job_manager.get_error(f"{run_id}:l1"),
            "l2": job_manager.get_error(f"{run_id}:l2"),
            "l3": job_manager.get_error(f"{run_id}:l3"),
            "gap": job_manager.get_error(f"{run_id}:gap"),
            "ingest": job_manager.get_error(f"{run_id}:ingest"),
        },
    }


def _layer3_summary(run_id: str) -> dict:
    """Per-cluster Layer 3 stats: how many articles done, in flight, queued."""
    run = get_pipeline_run(run_id)
    cluster_id = run.get("cluster_id") if run else None
    if not cluster_id:
        return {"total": 0, "written": 0, "drafts": 0, "needs_review": 0,
                "current_stages": {}}
    arts = get_articles_by_cluster(cluster_id)
    return {
        "total":         len(arts),
        "written":       sum(1 for a in arts if a.get("status") == "written"),
        "drafts":        sum(1 for a in arts if a.get("status") == "draft"),
        "needs_review":  sum(1 for a in arts if a.get("status") == "needs_human_review"),
        "current_stages": {
            a["title"]: a.get("current_stage", "?")
            for a in arts if a.get("current_stage") not in ("planned", "meta_tagger")
        },
    }


# ─── Auth pages (PUBLIC) ──────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = None):
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": error})


@app.post("/login")
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    user = login(username, password)
    if not user:
        return RedirectResponse("/login?error=invalid", status_code=303)
    from auth import default_tenant
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=make_session_cookie(user),
        httponly=True,
        max_age=60 * 60 * 24 * 14,  # 14 days
        samesite="lax",
    )
    response.set_cookie(
        key="active_tenant",
        value=default_tenant(user),
        httponly=False,
        max_age=60 * 60 * 24 * 14,
        samesite="lax",
    )
    return response


@app.post("/logout")
async def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie("active_tenant")
    return response


@app.post("/switch-tenant")
async def switch_tenant(
    request: Request,
    tenant_id: str = Form(...),
    next: str = Form("/"),
    user: dict = Depends(require_user),
):
    from auth import can_access_tenant
    from config_loader import list_tenants
    if tenant_id not in list_tenants() or not can_access_tenant(user, tenant_id):
        raise HTTPException(403, "Not authorized for that tenant")
    response = RedirectResponse(next, status_code=303)
    response.set_cookie(
        key="active_tenant",
        value=tenant_id,
        httponly=False,
        max_age=60 * 60 * 24 * 14,
        samesite="lax",
    )
    return response


def _slugify(text: str) -> str:
    """Fallback slug if meta_tagger didn't produce one."""
    if not text:
        return "untitled"
    s = text.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = s.strip("-")
    return s[:80] or "untitled"


def _article_to_markdown(article: dict) -> tuple[str, str]:
    """Returns (filename, markdown_content) using your real DB schema."""
    import json as _json

    title = article.get("title") or "Untitled"
    slug = article.get("slug") or _slugify(title)
    body = article.get("content_md") or ""

    # Parse schema_json for the SEO blob
    try:
        schema = _json.loads(article.get("schema_json") or "{}")
    except Exception:
        schema = {}

    # Parse target_keywords
    try:
        target_kw = _json.loads(article.get("target_keywords") or "{}")
    except Exception:
        target_kw = {}

    # Build frontmatter using YOUR actual columns
    front = ["---"]
    front.append(f'title: "{(article.get("meta_title") or title).replace(chr(34), chr(39))}"')
    front.append(f'slug: "{slug}"')

    desc = article.get("meta_description") or schema.get("meta_description") or ""
    if desc:
        front.append(f'description: "{desc.replace(chr(34), chr(39))[:300]}"')

    canonical = schema.get("canonical_url") or ""
    if canonical:
        front.append(f'canonical_url: "{canonical}"')

    primary_kw = target_kw.get("primary") or schema.get("focus_keyword") or ""
    if primary_kw:
        front.append(f'primary_keyword: "{primary_kw}"')

    secondary = target_kw.get("secondary") or []
    if secondary:
        sec_str = ", ".join(f'"{k}"' for k in secondary[:8])
        front.append(f'secondary_keywords: [{sec_str}]')

    if article.get("article_type"):
        front.append(f'type: "{article["article_type"]}"')

    front.append(f'word_count: {article.get("word_count") or 0}')
    if article.get("brand_tone_score") is not None:
        front.append(f'brand_score: {article["brand_tone_score"]}')
    if article.get("fact_check_score") is not None:
        front.append(f'fact_score: {article["fact_check_score"]}')
    if article.get("readability_score") is not None:
        front.append(f'readability_score: {article["readability_score"]}')

    # OG tags from schema
    if schema.get("og_title"):
        front.append(f'og_title: "{schema["og_title"].replace(chr(34), chr(39))}"')
    if schema.get("og_description"):
        front.append(f'og_description: "{schema["og_description"].replace(chr(34), chr(39))[:300]}"')

    # Tags + category
    if schema.get("tags"):
        tag_str = ", ".join(f'"{t}"' for t in schema["tags"][:10])
        front.append(f'tags: [{tag_str}]')
    if schema.get("category"):
        front.append(f'category: "{schema["category"]}"')

    front.append("---")
    front.append("")

# ── Strip citation markers before publishing ───────────────────
    body_clean = strip_citations(body or "")

    md = "\n".join(front) + body_clean.rstrip()

    # Append FAQ section
    try:
        faqs = _json.loads(article.get("faq_json") or "[]")
    except Exception:
        faqs = []

    if faqs and "## Frequently Asked Questions" not in body_clean:
        md += "\n\n## Frequently Asked Questions\n\n"
        for f in faqs:
            q = (f.get("question") or "").strip()
            a_text = (f.get("answer") or "").strip()
            if q and a_text:
                # Strip citations from FAQ answers too
                a_clean = strip_citations(a_text)
                md += f"### {q}\n\n{a_clean}\n\n"

    # Append JSON-LD schema as HTML comment so Hugo/Astro can pick it up
    if schema.get("schema_article") or schema.get("schema_faq") or schema.get("schema_breadcrumb"):
        md += "\n\n<!-- JSON-LD SCHEMA -->\n"
        for key in ("schema_article", "schema_faq", "schema_breadcrumb"):
            if schema.get(key):
                md += f'<script type="application/ld+json">\n'
                md += _json.dumps(schema[key], indent=2)
                md += "\n</script>\n\n"

    filename = f"{slug}.md"
    return filename, md

@app.get("/landing", response_class=HTMLResponse)
async def landing(request: Request, user: dict = Depends(optional_user)):
    return templates.TemplateResponse(request, "landing.html", {
        "user": user,
        "is_admin": (user or {}).get("role") == "admin",
        "active_page": "landing",
    })

@app.get("/about", response_class=HTMLResponse)
async def about(request: Request, user: dict = Depends(optional_user)):
    return templates.TemplateResponse(request, "about.html", {
        "user": user,
        "is_admin": (user or {}).get("role") == "admin",
        "active_page": "about",
    })

@app.get("/how-to-use", response_class=HTMLResponse)
async def how_to_use(request: Request, user: dict = Depends(optional_user)):
    return templates.TemplateResponse(request, "how_to_use.html", {
        "user": user,
        "is_admin": (user or {}).get("role") == "admin",
        "active_page": "how",
    })

@app.get("/articles/{article_id}/download")
async def article_download(article_id: str, user: dict = Depends(require_user)):
    """Download a single article as .md with frontmatter."""
    from db.sqlite_ops import get_article
    from fastapi.responses import Response

    article = get_article(article_id)
    if not article:
        raise HTTPException(404, "Article not found")

    filename, content = _article_to_markdown(article)
    return Response(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/runs/{run_id}/articles/download")
async def run_articles_download(run_id: str, user: dict = Depends(require_user)):
    """Download all articles in a run as a single .zip of .md files."""
    from fastapi.responses import Response

    run = get_pipeline_run(run_id)
    if not run or not run.get("cluster_id"):
        raise HTTPException(400, "Run has no cluster_id")

    articles = get_articles_by_cluster(run["cluster_id"]) or []
    if not articles:
        raise HTTPException(404, "No articles to download")

    # Build zip in memory
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        seen = {}
        for a in articles:
            filename, content = _article_to_markdown(a)
            # Avoid filename collisions
            if filename in seen:
                seen[filename] += 1
                base, ext = filename.rsplit(".", 1)
                filename = f"{base}-{seen[filename]}.{ext}"
            else:
                seen[filename] = 1
            zf.writestr(filename, content)

        # Also include a manifest.json with all metadata
        import json as _json
        manifest = {
            "run_id": run_id,
            "cluster_id": run["cluster_id"],
            "topic": run.get("topic"),
            "article_count": len(articles),
            "exported_at": _now() if "_now" in dir() else None,
            "articles": [],
        }
        for a in articles:
            try:
                tk = json.loads(a.get("target_keywords") or "{}")
            except Exception:
                tk = {}
            try:
                sch = json.loads(a.get("schema_json") or "{}")
            except Exception:
                sch = {}
            manifest["articles"].append({
                "id": a.get("id"),
                "title": a.get("title"),
                "meta_title": a.get("meta_title"),
                "slug": a.get("slug") or _slugify(a.get("title", "")),
                "type": a.get("article_type"),
                "status": a.get("status"),
                "word_count": a.get("word_count"),
                "brand_tone_score": a.get("brand_tone_score"),
                "fact_check_score": a.get("fact_check_score"),
                "readability_score": a.get("readability_score"),
                "primary_keyword": tk.get("primary"),
                "secondary_keywords": tk.get("secondary", []),
                "canonical_url": sch.get("canonical_url"),
                "tags": sch.get("tags", []),
                "category": sch.get("category"),
            })
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))

    buf.seek(0)
    zip_filename = f"{run.get('topic', run_id)[:40].replace(' ', '_')}-articles.zip"
    zip_filename = re.sub(r"[^\w\-.]", "", zip_filename) or f"{run_id}-articles.zip"

    return Response(
        content=buf.read(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_filename}"'},
    )

@app.get("/runs/{run_id}/articles/download_for_link_engine")
async def download_for_link_engine(
    run_id: str,
    user: dict = Depends(require_user),
):
    from fastapi.responses import Response
    run = get_pipeline_run(run_id)
    if not run or not run.get("cluster_id"):
        raise HTTPException(400, "Run has no cluster_id")
    cluster_id = run["cluster_id"]
    zip_bytes = export_cluster_to_zip(cluster_id)
    filename = f"{cluster_id}-link-engine-ready.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/articles/{article_id}/download_for_link_engine")
async def download_one_for_link_engine(
    article_id: str,
    user: dict = Depends(require_user),
):
    from fastapi.responses import Response
    from db.sqlite_ops import get_article
    article = get_article(article_id)
    if not article:
        raise HTTPException(404, "Article not found")
    filename, content = article_to_link_engine_md(article)
    return Response(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ─── Home ─────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    run_id: Optional[str] = None,
    user: Optional[dict] = Depends(optional_user),  # CHANGED from require_user
):
      # Anonymous users go to the marketing page, not the dashboard
    if not user:
        return RedirectResponse("/landing", status_code=303)
    import db.artifacts as _art
    runs = _art.list_pipeline_runs(limit=500)
    if run_id is None and runs:
        run_id = runs[0]["id"]
    run = _art.get_pipeline_run(run_id) if run_id else None
    ingestion_summary = None
    gap_analysis_result = None
    cluster_size = 0
    run_paused = False
    if run_id and run:
        try:
            ingestion_summary = _art.load_artifact(run_id, "ingestion_doc", "summary")
        except Exception:
            pass
        try:
            gap_analysis_result = _art.load_artifact(run_id, "gap_analysis", "output")
        except Exception:
            pass
        if run.get("cluster_id"):
            try:
                from db.sqlite_ops import get_cluster
                cluster = get_cluster(run["cluster_id"])
                if cluster:
                    hub   = json.loads(cluster.get("hub_article_ids",   "[]") or "[]")
                    spoke = json.loads(cluster.get("spoke_article_ids", "[]") or "[]")
                    cluster_size = len(hub) + len(spoke)
            except Exception:
                pass
        from orchestrator import _pause_flag
        run_paused = _pause_flag(run_id).exists()
    run_mode = (_art.load_artifact(run_id, "_pipeline", "input") or {}).get("mode", "cluster") if run_id else "cluster"
    return templates.TemplateResponse(request, "index.html", _ctx(user, request=request,
        runs=runs,
        run=run,
        run_id=run_id,
        agents=_agents_grouped(run_id) if run_id else [],
        layer3_summary=_layer3_summary(run_id) if run_id else None,
        job_state=_job_state_for_run(run_id) if run_id else {
            "l1": False, "l2": False, "l3": False, "errors": {}
        },
        ingestion_summary=ingestion_summary,
        gap_analysis_result=gap_analysis_result,
        cluster_size=cluster_size,
        run_paused=run_paused,
        focused_article_mode_enabled=config_loader.is_feature_enabled("focused_article_mode"),
        run_mode=run_mode,
        active_ingest_job_id=_run_ingest_active.get(run_id) if run_id else None,
        active_ingest_job=ingestion_jobs.get(_run_ingest_active.get(run_id, "")) if run_id else None,
    ))


# ─── Run management ───────────────────────────────────────────────────────

@app.post("/runs/new")
async def create_run(
    request: Request,
    topic: str = Form(...),
    user: dict = Depends(require_user),
):
    run_id = start_pipeline_run(
        topic, submitted_by=user["username"],
        tenant_id=request.state.tenant_id,
    )
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


# ─── Focused single-article mode ─────────────────────────────────────────

@app.post("/focused/new")
async def create_focused_run(
    request: Request,
    title: str = Form(...),
    brief: str = Form(""),
    user: dict = Depends(require_user),
):
    import orchestrator as _orch
    if not config_loader.is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    run_id = _orch.start_focused_article_run(
        title,
        brief=brief,
        submitted_by=user["username"],
        tenant_id=request.state.tenant_id,
    )
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/focused-l1")
async def run_focused_layer1(run_id: str, user: dict = Depends(require_user)):
    import orchestrator as _orch
    if not config_loader.is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    job_manager.submit(f"{run_id}:fl1", _orch.run_focused_l1, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/focused-l2")
async def run_focused_layer2(run_id: str, user: dict = Depends(require_user)):
    import orchestrator as _orch
    import db.artifacts as _art
    if not config_loader.is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    run = _art.get_pipeline_run(run_id)
    if not run or run.get("gate_status") != "approved":
        raise HTTPException(400, "Gate not approved — approve L1 intel before running L2")
    job_manager.submit(f"{run_id}:fl2", _orch.run_focused_l2, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/pause")
async def pause_run(run_id: str, user: dict = Depends(require_user)):
    from orchestrator import _pause_flag
    flag = _pause_flag(run_id)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.touch()
    return JSONResponse({"ok": True, "paused": True})


@app.post("/runs/{run_id}/resume")
async def resume_run(run_id: str, user: dict = Depends(require_user)):
    from orchestrator import _pause_flag
    _pause_flag(run_id).unlink(missing_ok=True)
    return JSONResponse({"ok": True, "paused": False})


@app.post("/runs/{run_id}/refresh-volumes")
async def refresh_keyword_volumes(run_id: str, user: dict = Depends(require_user)):
    """
    Re-fetch keyword volumes for the run via Google Ads Keyword Planner (or SerpAPI
    fallback), then re-patch article SEO briefs with correct per-article volumes.
    Only fetches keywords that are missing from the volume dict or have 0 volume.
    """
    from db.artifacts import save_artifact
    from agents.seo_intelligence_engine import (
        _call_keyword_planner_historical, _get_volumes_via_serpapi, _get_serpapi_key,
        fill_missing_with_placeholders,
    )
    from agents.research_prompt_generator import (
        _match_articles_to_signals, _build_article_seo_brief,
    )

    seo_data = load_agent_output(run_id, "seo_intelligence_engine") or {}
    if not seo_data:
        return JSONResponse({"ok": False, "error": "No SEO intelligence output found for this run"}, status_code=404)

    existing_volumes: dict = seo_data.get("keyword_volumes") or {}

    from agents.research_prompt_generator import _extract_head_term

    # Collect keywords to fetch: anything with 0/missing volume
    to_fetch = [kw for kw, d in existing_volumes.items()
                if not d.get("avg_monthly_searches")]

    # Also add primary keywords, head terms, and secondary keywords not yet in the dict
    rpg_data = load_agent_output(run_id, "research_prompt_generator") or {}
    existing_lower = {k.lower() for k in existing_volumes}
    for b in rpg_data.get("article_seo_briefs") or []:
        pk = b.get("primary_keyword", "")
        if pk and pk.lower() not in existing_lower:
            to_fetch.append(pk)
        # Head terms (e.g. "what is sale deed?" → "sale deed")
        ht = _extract_head_term(pk) if pk else None
        if ht and ht.lower() not in existing_lower:
            to_fetch.append(ht)
        # Secondary keywords with no volume data
        for skw in (b.get("keyword_density_plan") or {}).get("secondary_keywords") or []:
            kw_name = skw.get("keyword", "") if isinstance(skw, dict) else str(skw)
            if kw_name and kw_name.lower() not in existing_lower:
                to_fetch.append(kw_name)

    if not to_fetch:
        return JSONResponse({"ok": True, "message": "All keywords already have volume data", "fetched": 0})

    # Try Google Ads Keyword Planner (direct historical lookup), then SerpAPI fallback
    new_volumes: dict = {}
    source_used = "none"
    gkp_error = None

    gkp_result, gkp_error = _call_keyword_planner_historical(to_fetch)
    if gkp_result:
        new_volumes = gkp_result
        source_used = "Google Keyword Planner"
        _with_vol = sum(1 for v in gkp_result.values() if v.get("avg_monthly_searches", 0) > 0)
        print(f"  [refresh] GKP returned {len(gkp_result)} keywords, {_with_vol} with non-zero volume")

    # Always try SerpAPI for keywords GKP didn't return (normalize trailing ? when comparing)
    _norm_ref = lambda s: re.sub(r'[?!.,;:]+$', '', (s or '').strip()).lower()
    gkp_keys_norm = {_norm_ref(k) for k in new_volumes}
    missing_after_gkp = [k for k in to_fetch if _norm_ref(k) not in gkp_keys_norm]
    if missing_after_gkp or (not new_volumes and gkp_error):
        serpapi_key = _get_serpapi_key()
        if serpapi_key:
            try:
                serp_vols = _get_volumes_via_serpapi(missing_after_gkp or to_fetch, serpapi_key)
                if serp_vols:
                    new_volumes.update(serp_vols)
                    source_used = "Google Keyword Planner + SerpAPI" if new_volumes else "SerpAPI"
            except Exception as se:
                pass

    if not new_volumes and gkp_error:
        return JSONResponse({"ok": False, "error": f"GKP error: {gkp_error}. SerpAPI also returned nothing."})

    # Placeholders for individual keywords GKP didn't return (it's an ideas
    # generator — niche seeds simply don't appear in the response)
    fill_missing_with_placeholders(to_fetch, new_volumes)

    # Merge new volumes into existing (normalize trailing ? so GKP and PAA keys unify)
    _norm_merge = lambda s: re.sub(r'[?!.,;:]+$', '', (s or '').strip()).lower()
    existing_norms = {_norm_merge(k): k for k in existing_volumes}
    for kw, vol_data in new_volumes.items():
        if vol_data.get("source") != "not_in_gkp":
            vol_data["source"] = source_used
        matched_key = existing_norms.get(_norm_merge(kw), kw)
        existing_volumes[matched_key] = vol_data

    seo_data["keyword_volumes"] = existing_volumes
    save_artifact(run_id, "seo_intelligence_engine", "output", seo_data)

    # Re-patch article SEO briefs with updated volumes
    ca_data = load_agent_output(run_id, "content_architect") or {}
    faq_data = load_agent_output(run_id, "faq_architect") or {}
    articles = (ca_data.get("cluster_plan") or {}).get("articles") or []
    faqs_by_article = (faq_data or {}).get("faqs_by_article") or {}
    signals = seo_data.get("content_brief_signals") or []

    if articles and rpg_data:
        signal_matches = _match_articles_to_signals(articles, signals)
        new_briefs = []
        for article, signal in zip(articles, signal_matches):
            article_faqs = faqs_by_article.get(article.get("db_id"), []) or []
            brief = _build_article_seo_brief(article, signal, article_faqs, None, existing_volumes)
            new_briefs.append(brief)
        rpg_data["article_seo_briefs"] = new_briefs
        rpg_data["keyword_volumes"] = existing_volumes   # persist so brief endpoint can read it
        save_artifact(run_id, "research_prompt_generator", "output", rpg_data)

    updated = sum(1 for d in new_volumes.values() if d.get("avg_monthly_searches", 0) > 0)
    return JSONResponse({
        "ok": True,
        "source": source_used,
        "keywords_fetched": len(new_volumes),
        "keywords_with_volume": updated,
        "still_zero": len(new_volumes) - updated,
    })


@app.post("/runs/{run_id}/reset_l3")
async def reset_l3(run_id: str, user: dict = Depends(require_user)):
    update_pipeline_run(run_id, status="running", current_stage="layer2_done")
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/gate/approve")
async def gate_approve(run_id: str, user: dict = Depends(require_user)):
    approve_gate(run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/gate/reject")
async def gate_reject(run_id: str, user: dict = Depends(require_user)):
    reject_gate(run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/l1/rerun")
async def layer1_rerun(run_id: str, user: dict = Depends(require_user)):
    update_pipeline_run(run_id, status="running", gate_status="pending", current_stage="init")
    job_manager.submit(f"{run_id}:l1", run_layer1, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/focused-l1/rerun")
async def focused_layer1_rerun(run_id: str, user: dict = Depends(require_user)):
    import orchestrator as _orch
    if not config_loader.is_feature_enabled("focused_article_mode"):
        raise HTTPException(404)
    update_pipeline_run(run_id, status="running", gate_status="pending", current_stage="init")
    job_manager.submit(f"{run_id}:fl1", _orch.run_focused_l1, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/l2/rerun")
async def layer2_rerun(run_id: str, user: dict = Depends(require_user)):
    """
    Rerun Layer 2 from scratch:
    - Deletes on-disk outputs for content_architect, faq_architect, research_prompt_generator
    - Strips Layer 2 keys from PipelineState.shared so agents rebuild from Layer 1 outputs
    - Resets run to gate_pending (gate_status stays approved so run_layer2 can proceed)
    """
    import shutil
    from pathlib import Path
    from db.artifacts import load_state, save_state

    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")

    _L2_AGENTS = ["content_architect", "faq_architect", "research_prompt_generator"]
    _L2_STATE_KEYS = ["cluster_plan", "article_briefs", "faq_plan", "research_prompt",
                      "article_seo_briefs"]

    # 1. Delete agent output directories
    artifact_path = Path(run["artifact_path"])
    for agent in _L2_AGENTS:
        agent_dir = artifact_path / agent
        if agent_dir.exists():
            shutil.rmtree(agent_dir)

    # 2. Strip Layer 2 keys from PipelineState.shared
    state = load_state(run_id)
    shared = state.get("shared", {})
    for key in _L2_STATE_KEYS:
        shared.pop(key, None)
    # Remove L2 agents from completed/failed lists
    state["shared"] = shared
    state["agents_completed"] = [a for a in state.get("agents_completed", []) if a not in _L2_AGENTS]
    state["agents_failed"]    = [a for a in state.get("agents_failed", [])    if a not in _L2_AGENTS]
    save_state(run_id, state)

    # 3. Reset run status — keep gate_status=approved so run_layer2 can proceed
    update_pipeline_run(run_id, status="running", current_stage="gate_pending")

    job_manager.submit(f"{run_id}:l2", run_layer2, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/layer/{layer}")
async def run_layer(run_id: str, layer: str, user: dict = Depends(require_user)):
    if layer not in ("l1", "l2", "l3"):
        raise HTTPException(400, "Bad layer")
    fn_map = {"l1": run_layer1, "l2": run_layer2, "l3": run_layer3}
    if layer == "l3":
        run = get_pipeline_run(run_id)
        if run and run.get("status") == "completed":
            update_pipeline_run(run_id, status="running", current_stage="layer2_done")
    job_manager.submit(f"{run_id}:{layer}", fn_map[layer], run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


# ─── HTMX partials ────────────────────────────────────────────────────────

@app.get("/runs/list", response_class=HTMLResponse)
async def runs_list_partial(request: Request, user: dict = Depends(require_user)):
    runs = list_pipeline_runs(limit=500)
    return templates.TemplateResponse(request, "_runs_list.html", _ctx(user, request=request, runs=runs))


@app.get("/runs/{run_id}/agents", response_class=HTMLResponse)
async def agents_partial(
    request: Request,
    
    run_id: str,
    user: dict = Depends(require_user),
):
    return templates.TemplateResponse(request, "_agents_grid.html", _ctx(user, request=request,
        agents=_agents_grouped(run_id),
        layer3_summary=_layer3_summary(run_id),
        run_id=run_id,
    ))


@app.get("/runs/{run_id}/header", response_class=HTMLResponse)
async def header_partial(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    ingestion_summary = None
    gap_analysis_result = None
    cluster_size = 0
    try:
        ingestion_summary = load_artifact(run_id, "ingestion_doc", "summary")
    except Exception:
        pass
    try:
        gap_analysis_result = load_artifact(run_id, "gap_analysis", "output")
    except Exception:
        pass
    if run and run.get("cluster_id"):
        try:
            from db.sqlite_ops import get_cluster
            cluster = get_cluster(run["cluster_id"])
            if cluster:
                hub = json.loads(cluster.get("hub_article_ids", "[]") or "[]")
                spoke = json.loads(cluster.get("spoke_article_ids", "[]") or "[]")
                cluster_size = len(hub) + len(spoke)
        except Exception:
            pass
    from orchestrator import _pause_flag
    run_paused = _pause_flag(run_id).exists() if run_id else False
    import db.artifacts as _art
    run_mode = (_art.load_artifact(run_id, "_pipeline", "input") or {}).get("mode", "cluster")
    return templates.TemplateResponse(request, "_header.html", _ctx(user, request=request,
        run=run,
        run_id=run_id,
        job_state=_job_state_for_run(run_id),
        ingestion_summary=ingestion_summary,
        gap_analysis_result=gap_analysis_result,
        cluster_size=cluster_size,
        run_paused=run_paused,
        run_mode=run_mode,
    ))


@app.get("/runs/{run_id}/rdoc-panel", response_class=HTMLResponse)
async def rdoc_panel_partial(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    ingestion_summary = None
    gap_analysis_result = None
    cluster_size = 0
    try:
        ingestion_summary = load_artifact(run_id, "ingestion_doc", "summary")
    except Exception:
        pass
    try:
        gap_analysis_result = load_artifact(run_id, "gap_analysis", "output")
    except Exception:
        pass
    if run and run.get("cluster_id"):
        try:
            from db.sqlite_ops import get_cluster
            cluster = get_cluster(run["cluster_id"])
            if cluster:
                hub   = json.loads(cluster.get("hub_article_ids",   "[]") or "[]")
                spoke = json.loads(cluster.get("spoke_article_ids", "[]") or "[]")
                cluster_size = len(hub) + len(spoke)
        except Exception:
            pass
    active_job_id = _run_ingest_active.get(run_id)
    active_job = ingestion_jobs.get(active_job_id) if active_job_id else None
    return templates.TemplateResponse(request, "_research_doc_panel.html", _ctx(user, request=request,
        run=run,
        run_id=run_id,
        job_state=_job_state_for_run(run_id),
        ingestion_summary=ingestion_summary,
        gap_analysis_result=gap_analysis_result,
        cluster_size=cluster_size,
        active_ingest_job_id=active_job_id,
        active_ingest_job=active_job,
    ))


@app.get("/runs/{run_id}/log", response_class=HTMLResponse)
async def log_partial(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    log_file = ROOT / "runs" / run_id / "_live.log"
    text = ""
    if log_file.exists():
        try:
            text = log_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            text = ""
    text = text[-8000:] if len(text) > 8000 else text
    return templates.TemplateResponse(request, "_live_log.html", _ctx(user, request=request,
        log_text=text or "(no output yet)",
    ))


@app.get("/runs/{run_id}/log/stream")
async def log_stream(
    run_id: str,
    request: Request,
    user: dict = Depends(require_user),
):
    """Server-Sent Events stream of the live log file."""
    log_file = ROOT / "runs" / run_id / "_live.log"

    async def event_gen():
        last_size = 0
        while True:
            if await request.is_disconnected():
                break
            try:
                if log_file.exists():
                    size = log_file.stat().st_size
                    if size > last_size:
                        with log_file.open("r", encoding="utf-8", errors="replace") as f:
                            f.seek(last_size)
                            new = f.read()
                        last_size = size
                        for line in new.splitlines():
                           yield f"data: {line}\n\n"
                           await asyncio.sleep(0.05)
            except Exception as e:
                yield f"data: [stream error] {e}\n\n"
            await asyncio.sleep(1.5)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/runs/{run_id}/agent/{agent}/detail", response_class=HTMLResponse)
async def agent_detail(
    request: Request,
    run_id: str,
    agent: str,
    user: dict = Depends(require_user),
):
    inp = load_agent_input(run_id, agent)
    out = load_agent_output(run_id, agent)
    meta = load_agent_metadata(run_id, agent)
    console = load_agent_console(run_id, agent) or ""
    return templates.TemplateResponse(request, "_agent_detail.html", _ctx(user, request=request,
        run_id=run_id,
        agent=agent,
        input=json.dumps(inp, indent=2, default=str) if inp else None,
        output=json.dumps(out, indent=2, default=str) if out else None,
        meta=meta or {},
        console=console[-5000:] if console else "",
    ))


@app.get("/runs/{run_id}/agent/{agent}/view", response_class=HTMLResponse)
async def agent_view(
    request: Request,
    run_id: str,
    agent: str,
    user: dict = Depends(require_user),
):
    if agent == "competitor_spy":
        return RedirectResponse(f"/runs/{run_id}/intelligence", status_code=302)
    inp = load_agent_input(run_id, agent)
    out = load_agent_output(run_id, agent)
    meta = load_agent_metadata(run_id, agent)
    console = load_agent_console(run_id, agent) or ""
    return templates.TemplateResponse(request, "_agent_detail.html", _ctx(user, request=request,
        run_id=run_id,
        agent=agent,
        input=json.dumps(inp, indent=2, default=str) if inp else None,
        output=json.dumps(out, indent=2, default=str) if out else None,
        meta=meta or {},
        console=console[-5000:] if console else "",
    ))


@app.get("/runs/{run_id}/intelligence", response_class=HTMLResponse)
async def intelligence_view(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    intel = load_agent_output(run_id, "competitor_spy") or {}
    trend = load_agent_output(run_id, "trend_scout") or {}
    intel_brief = load_agent_output(run_id, "seo_intelligence_engine") or {}
    return templates.TemplateResponse(request, "_intelligence.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        intel=intel,
        trend=trend,
        intel_brief=intel_brief,
        active_page="pipeline",
    ))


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

    trend       = load_agent_output(run_id, "trend_scout") or {}
    keyword_map = load_agent_output(run_id, "keyword_mapper") or {}
    competitor  = load_agent_output(run_id, "competitor_spy") or {}
    seo_intel   = load_agent_output(run_id, "seo_intelligence_engine") or {}
    ca          = load_agent_output(run_id, "content_architect") or {}
    rpg         = load_agent_output(run_id, "research_prompt_generator") or {}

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
                "article_id":        a["id"],
                "title":             a.get("title", ""),
                "slug":              a.get("slug", ""),
                "type":              a.get("article_type", ""),
                "primary_keyword":   primary_kw,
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
            "paa_questions":        raw_data.get("paa_questions", []),
            "related_searches":     raw_data.get("related_searches", []),
            "autocomplete":         raw_data.get("autocomplete", []),
            "trends":               raw_data.get("trends", {}),
            "serp_results_summary": raw_data.get("serp_results_summary", []),
        },
        "keyword_groups":  keyword_map.get("keyword_groups", []),
        "keyword_summary": keyword_map.get("summary", ""),
        "serp": {
            "ownership_summary":   ownership_summary,
            "serp_features_table": seo_intel.get("serp_ownership_map", []),
            "raw_results":         competitor.get("raw_results", []),
        },
        "brief_signals":      brief_signals,
        "article_seo_briefs": rpg.get("article_seo_briefs", []),
        "snippet_snipers":    seo_intel.get("snippet_sniper", []),
        "schema_vacuums":     seo_intel.get("schema_vacuums", []),
        "keyword_volumes":    seo_intel.get("keyword_volumes", {}),
        "seo_summary":        seo_intel.get("summary", ""),
        "analysis":           trend.get("analysis", {}),
        "aeo_scores":         raw_data.get("aeo_scores", []),
        "aeo_quick_wins":     seo_intel.get("aeo_quick_wins", []),
        "volume_source":      seo_intel.get("volume_source", ""),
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

    # Merge volumes: SEO intel (signal keywords) + RPG output (secondary/head/PAA fetched later)
    seo_volumes = seo_intel.get("keyword_volumes", {})
    rpg_output  = load_agent_output(run_id, "research_prompt_generator") or {}
    rpg_volumes = rpg_output.get("keyword_volumes", {})
    all_volumes  = {**seo_volumes, **rpg_volumes}   # RPG wins on conflict (fresher)

    # Competitor articles for this keyword cluster
    comp_spy     = load_agent_output(run_id, "competitor_spy") or {}
    url_inventory = comp_spy.get("url_inventory", [])
    competitor_articles: list = []
    if primary_kw:
        pk_words = set(primary_kw.lower().split())
        seen: set = set()
        for u in sorted(url_inventory, key=lambda x: x.get("position", 99)):
            url = u.get("url") or ""
            if not url or url in seen:
                continue
            query_words = set((u.get("query") or "").lower().split())
            if pk_words & query_words and u.get("position", 99) <= 5:
                seen.add(url)
                competitor_articles.append({
                    "url":      url,
                    "title":    u.get("title", ""),
                    "domain":   u.get("domain", ""),
                    "position": u.get("position"),
                    "query":    u.get("query", ""),
                })
        competitor_articles = competitor_articles[:5]

    # Collect ALL keyword types for the volume table
    brief_sup = (matched_brief or {}).get("supporting_keywords", [])
    rpg_briefs = rpg_output.get("article_seo_briefs") or []
    rpg_brief  = next((b for b in rpg_briefs if b.get("article_id") == article_id), None)
    kdp = (rpg_brief or {}).get("keyword_density_plan") or {}
    lt_kws   = [lt.get("keyword", "") if isinstance(lt, dict) else str(lt)
                for lt in kdp.get("long_tail_keywords") or []]
    paa_kws  = (rpg_brief or {}).get("paa_questions_to_answer") or []
    sec_kws  = [s.get("keyword", "") if isinstance(s, dict) else str(s)
                for s in kdp.get("secondary_keywords") or []]
    ht = kdp.get("head_term")

    all_target_kws = list({k.lower() for k in (
        [primary_kw] + secondary_kws + brief_sup + sec_kws + lt_kws + paa_kws + ([ht] if ht else [])
    ) if k})
    # Normalize by stripping trailing punctuation (PAA questions end in "?" but GKP strips it)
    _norm_kw = lambda s: re.sub(r'[?!.,;:]+$', '', (s or '').strip()).lower()
    all_target_norms = {_norm_kw(k) for k in all_target_kws}
    all_volumes = {k: v for k, v in all_volumes.items() if _norm_kw(k) in all_target_norms}

    keyword_density_plan = kdp or None

    return JSONResponse({
        "article": {
            "id":                  article["id"],
            "title":               article.get("title", ""),
            "slug":                article.get("slug", ""),
            "type":                article.get("article_type", ""),
            "word_count_actual":   article.get("word_count") or 0,
            "word_count_target":   word_count_target,
            "fact_check_score":    article.get("fact_check_score"),
            "internal_link_count": article.get("internal_link_count") or 0,
            "meta_title":          article.get("meta_title", ""),
            "meta_description":    article.get("meta_description", ""),
            "outline":             outline,
        },
        "primary_keyword":    primary_kw,
        "secondary_keywords": secondary_kws,
        "supporting_keywords": brief_sup,
        "brief":               matched_brief,
        "keyword_volumes":     all_volumes,
        "keyword_density_plan": keyword_density_plan,
        "competitor_articles": competitor_articles,
        "seo_summary":        seo_intel.get("summary", ""),
    })


@app.post("/runs/{run_id}/agent/{agent}/rerun")
async def agent_rerun_route(
    run_id: str,
    agent: str,
    user: dict = Depends(require_user),
):
    job_manager.submit(f"{run_id}:rerun:{agent}", rerun_agent, run_id, agent)
    return JSONResponse({"ok": True})


@app.post("/runs/{run_id}/agent/{agent}/save")
async def agent_save(
    run_id: str,
    agent: str,
    output_json: str = Form(...),
    user: dict = Depends(require_user),
):
    try:
        parsed = json.loads(output_json)
        edit_agent_output(run_id, agent, parsed)
        return JSONResponse({"ok": True})
    except json.JSONDecodeError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

# ─── Article Report ───────────────────────────────────────────────────────

@app.get("/runs/{run_id}/articles/{article_id}/report", response_class=HTMLResponse)
async def article_report_view(
    request: Request,
    run_id: str,
    article_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    article = get_article(article_id)
    if not article:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Article not found")

    history = json.loads(article.get("history") or "[]")
    rewrite_count = sum(1 for h in history if isinstance(h, dict) and h.get("stage") == "rewriter")

    try:
        target_kws = json.loads(article.get("target_keywords") or "{}")
    except Exception:
        target_kws = {}

    research_data = load_agent_output(run_id, "research_prompt_generator") or {}
    seo_briefs_list = research_data.get("article_seo_briefs") or []
    seo_brief = next(
        (b for b in seo_briefs_list if isinstance(b, dict) and b.get("article_id") == article_id),
        None,
    )

    verifications = get_verifications_for_article(article_id)

    word_count_target = 0
    try:
        cluster_plan = load_agent_output(run_id, "content_architect") or {}
        planned = cluster_plan.get("cluster_plan", {}).get("articles") or []
        match = next((a for a in planned if a.get("db_id") == article_id), None)
        if match:
            word_count_target = match.get("word_count_target", 0)
    except Exception:
        pass

    return templates.TemplateResponse(request, "_article_report.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        article=article,
        article_id=article_id,
        seo_brief=seo_brief,
        rewrite_count=rewrite_count,
        target_kws=target_kws,
        verifications=verifications,
        word_count_target=word_count_target,
        active_page="pipeline",
    ))

# ─── Cluster Report ───────────────────────────────────────────────────────

@app.get("/runs/{run_id}/cluster-report", response_class=HTMLResponse)
async def cluster_report_view(
    request: Request,
    run_id: str,
    download: bool = False,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    intel_brief = load_agent_output(run_id, "seo_intelligence_engine") or {}
    keyword_map = load_agent_output(run_id, "keyword_mapper") or {}
    competitor_data = load_agent_output(run_id, "competitor_spy") or {}
    cluster_plan = load_agent_output(run_id, "content_architect") or {}
    cluster_id = run.get("cluster_id") if run else None
    articles = get_articles_by_cluster(cluster_id) if cluster_id else []

    response = templates.TemplateResponse(request, "_cluster_report.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        intel_brief=intel_brief,
        keyword_map=keyword_map,
        competitor_data=competitor_data,
        cluster_plan=cluster_plan,
        articles=articles,
        active_page="pipeline",
    ))
    if download:
        topic_slug = (run.get("topic") or "cluster").replace(" ", "-").lower()[:30] if run else "cluster"
        filename = f"cluster-report-{topic_slug}-{run_id[:8]}.html"
        response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response

# ─── Admin: Keyword Planner setup ─────────────────────────────────────────

@app.get("/admin/kp-setup", response_class=HTMLResponse)
async def kp_setup_page(request: Request, user: dict = Depends(require_user)):
    return templates.TemplateResponse(request, "_kp_setup.html", _ctx(user, request=request,
        active_page="admin",
    ))


@app.get("/admin/kp-status")
async def kp_status(user: dict = Depends(require_user)):
    import os
    _VARS = [
        "GOOGLE_DEVELOPER_TOKEN",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REFRESH_TOKEN",
        "GOOGLE_LOGIN_CUSTOMER_ID",
        "GOOGLE_CUSTOMER_IDS",
    ]
    var_status = {v: bool(os.environ.get(v)) for v in _VARS}
    try:
        import google.ads.googleads  # noqa
        library_installed = True
    except ImportError:
        library_installed = False
    all_set = all(var_status.values()) and library_installed
    return JSONResponse({"vars": var_status, "library_installed": library_installed, "all_set": all_set})


# ─── Articles ─────────────────────────────────────────────────────────────

@app.get("/runs/{run_id}/articles", response_class=HTMLResponse)
async def articles_partial(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    cluster_id = run.get("cluster_id") if run else None
    articles = []
    if cluster_id:
        articles = get_articles_by_cluster(cluster_id) or []
        for a in articles:
            try:
                a["faqs_parsed"] = json.loads(a.get("faq_json", "[]") or "[]")
            except Exception:
                a["faqs_parsed"] = []
            try:
                a["target_keywords_parsed"] = json.loads(a.get("target_keywords") or "{}")
            except Exception:
                a["target_keywords_parsed"] = {}
            try:
                schema = json.loads(a.get("schema_json") or "{}")
                a["canonical_url"] = schema.get("canonical_url", "")
            except Exception:
                a["canonical_url"] = ""

    research_data = load_agent_output(run_id, "research_prompt_generator") or {}
    seo_briefs_list = research_data.get("article_seo_briefs") or []
    seo_briefs = {
        b["article_id"]: b
        for b in seo_briefs_list
        if isinstance(b, dict) and b.get("article_id")
    }

    return templates.TemplateResponse(request, "_articles.html", _ctx(user, request=request,
        run_id=run_id,
        articles=articles,
        seo_briefs=seo_briefs,
    ))


@app.get("/runs/{run_id}/articles/{article_id}", response_class=HTMLResponse)
async def article_inspector(
    request: Request,
    run_id: str,
    article_id: str,
    user: dict = Depends(require_user),
):
    from db.sqlite_ops import get_article
    article = get_article(article_id)
    if not article:
        raise HTTPException(404, "Article not found")
    return templates.TemplateResponse(request, "_article_inspector.html", _ctx(user, request=request,
        run_id=run_id,
        article=article,
    ))


@app.get("/runs/{run_id}/report", response_class=HTMLResponse)
async def run_report(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")

    agent_rows = _agents_grouped(run_id)

    cluster_id = run.get("cluster_id")
    articles = []
    article_stats = {"written": 0, "planned": 0, "needs_review": 0, "other": 0,
                     "avg_brand": 0.0, "avg_fact": 0.0, "avg_read": 0.0}
    if cluster_id:
        articles = get_articles_by_cluster(cluster_id)
        written = [a for a in articles if a.get("status") == "written"]
        article_stats["written"] = len(written)
        article_stats["planned"] = sum(1 for a in articles if a.get("status") == "planned")
        article_stats["needs_review"] = sum(1 for a in articles if a.get("status") == "needs_human_review")
        article_stats["other"] = len(articles) - article_stats["written"] - article_stats["planned"] - article_stats["needs_review"]
        if written:
            brands = [a["brand_tone_score"] for a in written if a.get("brand_tone_score") is not None]
            facts  = [a["fact_check_score"]  for a in written if a.get("fact_check_score")  is not None]
            reads  = [a["readability_score"] for a in written if a.get("readability_score") is not None]
            article_stats["avg_brand"] = sum(brands) / len(brands) if brands else 0.0
            article_stats["avg_fact"]  = sum(facts)  / len(facts)  if facts  else 0.0
            article_stats["avg_read"]  = sum(reads)  / len(reads)  if reads  else 0.0

    errors = {k: v for k, v in _job_state_for_run(run_id)["errors"].items() if v}

    return templates.TemplateResponse(request, "_report.html", _ctx(user, request=request,
        run=run,
        run_id=run_id,
        agent_rows=agent_rows,
        articles=articles,
        article_stats=article_stats,
        errors=errors,
    ))


@app.post("/articles/{article_id}/delete")
async def article_delete(article_id: str, user: dict = Depends(require_user)):
    with db_conn() as conn:
        conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        conn.commit()
    return JSONResponse({"ok": True})


@app.post("/articles/bulk-delete")
async def articles_bulk_delete(request: Request, user: dict = Depends(require_user)):
    body = await request.json()
    article_ids = body.get("article_ids") or []
    if not article_ids or not isinstance(article_ids, list):
        raise HTTPException(400, "article_ids must be a non-empty list")
    placeholders = ",".join("?" * len(article_ids))
    with db_conn() as conn:
        conn.execute(f"DELETE FROM articles WHERE id IN ({placeholders})", article_ids)
        conn.commit()
    return JSONResponse({"ok": True, "deleted": len(article_ids)})


@app.post("/articles/{article_id}/save")
async def article_save(
    article_id: str,
    content_md: str = Form(...),
    user: dict = Depends(require_user),
):
    wc = len(content_md.split())
    update_article(article_id, content_md=content_md, word_count=wc)
    return JSONResponse({"ok": True, "word_count": wc})


@app.post("/articles/{article_id}/edit")
async def article_edit(
    article_id: str,
    content_md: str = Form(...),
    user: dict = Depends(require_user),
):
    wc = len(content_md.split())
    update_article(article_id, content_md=content_md, word_count=wc, status="edited")
    add_article_history(
        article_id, "human_edit",
        f"Edited by {user['username']} ({wc} words)",
        content_md[:500],
    )
    return JSONResponse({"ok": True, "word_count": wc})


@app.post("/articles/{article_id}/faq/{idx}/delete")
async def faq_delete(
    article_id: str,
    idx: int,
    user: dict = Depends(require_user),
):
    with db_conn() as conn:
        row = conn.execute("SELECT faq_json FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not row:
            return JSONResponse({"ok": False}, status_code=404)
        try:
            faqs = json.loads(row[0] or "[]")
        except Exception:
            faqs = []
        if 0 <= idx < len(faqs):
            faqs.pop(idx)
            conn.execute(
                "UPDATE articles SET faq_json = ? WHERE id = ?",
                (json.dumps(faqs), article_id),
            )
            conn.commit()
    return JSONResponse({"ok": True})


# ─── Interlinking ─────────────────────────────────────────────────────────

# ─── Interlinking ─────────────────────────────────────────────────────────

def _run_cluster_pass(cluster_id: str, run_id: str):
    from link_engine_bridge import cluster_pass
    print(f"[interlink] starting cluster pass for {cluster_id}")
    result = cluster_pass(cluster_id, run_id)
    print(f"[interlink] cluster pass done: {len(result.get('report', []))} candidates")


def _run_global_pass(cluster_id: str, run_id: str):
    from link_engine_bridge import global_pass
    print(f"[interlink] starting global pass for {cluster_id}")
    result = global_pass(cluster_id, run_id)
    print(f"[interlink] global pass done: {len(result.get('report', []))} candidates")


@app.post("/runs/{run_id}/interlink/reingest")
async def reingest_for_interlink(run_id: str, user: dict = Depends(require_user)):
    """Re-run the post-L3 export+ingest step without regenerating articles."""
    from orchestrator import _post_layer3_hook
    job_manager.submit(
        f"{run_id}:reingest",
        _post_layer3_hook,
        run_id,
    )
    return RedirectResponse(f"/runs/{run_id}/interlink", status_code=303)


@app.post("/runs/{run_id}/interlink/cluster")
async def run_cluster_interlink(run_id: str, user: dict = Depends(require_user)):
    run = get_pipeline_run(run_id)
    if not run or not run.get("cluster_id"):
        raise HTTPException(400, "No cluster_id")
    job_manager.submit(
        f"{run_id}:interlink_cluster",
        _run_cluster_pass,
        run["cluster_id"], run_id,
    )
    return RedirectResponse(f"/runs/{run_id}/interlink", status_code=303)


@app.post("/runs/{run_id}/interlink/global")
async def run_global_interlink(run_id: str, user: dict = Depends(require_user)):
    run = get_pipeline_run(run_id)
    if not run or not run.get("cluster_id"):
        raise HTTPException(400, "No cluster_id")
    job_manager.submit(
        f"{run_id}:interlink_global",
        _run_global_pass,
        run["cluster_id"], run_id,
    )
    return RedirectResponse(f"/runs/{run_id}/interlink", status_code=303)


@app.get("/runs/{run_id}/interlink", response_class=HTMLResponse)
async def interlink_view(
    request: Request,
    run_id: str,
    tab: str = "pending",
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    cluster_id = run.get("cluster_id") if run else None

    snapshot = interlink_snapshot(tenant_id=request.state.tenant_id)
    interlink_running = (
        job_manager.is_active(f"{run_id}:interlink_cluster")
        or job_manager.is_active(f"{run_id}:interlink_global")
    )

    return templates.TemplateResponse(request, "_interlink.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        cluster_id=cluster_id,
        snapshot=snapshot,
        interlink_running=interlink_running,
        active_tab=tab,
        active_page="pipeline",
    ))


@app.post("/interlink/anchor/{anchor_id}/approve")
async def interlink_approve(request: Request, anchor_id: str, user: dict = Depends(require_user)):
    ok = approve_anchor(anchor_id, tenant_id=request.state.tenant_id)
    return JSONResponse({"ok": ok})


@app.post("/interlink/anchor/{anchor_id}/reject")
async def interlink_reject(request: Request, anchor_id: str, user: dict = Depends(require_user)):
    ok = reject_anchor(anchor_id, tenant_id=request.state.tenant_id)
    return JSONResponse({"ok": ok})


@app.post("/interlink/anchor/{anchor_id}/edit")
async def interlink_edit(
    request: Request,
    anchor_id: str,
    anchor_text: str = Form(...),
    user: dict = Depends(require_user),
):
    ok = edit_anchor_text(anchor_id, anchor_text, tenant_id=request.state.tenant_id)
    return JSONResponse({"ok": ok})


@app.post("/runs/{run_id}/interlink/inject")
async def interlink_inject(
    request: Request,
    run_id: str,
    dry_run: bool = Form(False),
    user: dict = Depends(require_user),
):
    results = inject_all_approved(dry_run=dry_run, tenant_id=request.state.tenant_id)
    return RedirectResponse(
        f"/runs/{run_id}/interlink?tab=injected&injected={results.get('injected', 0)}",
        status_code=303,
    )


@app.post("/interlink/bulk/approve_all")
async def interlink_bulk_approve(request: Request, user: dict = Depends(require_user)):
    tid = request.state.tenant_id
    snap = interlink_snapshot(limit_pending=10000, tenant_id=tid)
    n = 0
    for p in snap.pending:
        if not p.get("error") and approve_anchor(p["anchor_id"], tenant_id=tid):
            n += 1
    return JSONResponse({"ok": True, "approved": n})


@app.post("/interlink/bulk/reject_all")
async def interlink_bulk_reject(request: Request, user: dict = Depends(require_user)):
    tid = request.state.tenant_id
    snap = interlink_snapshot(limit_pending=10000, tenant_id=tid)
    n = 0
    for p in snap.pending:
        if not p.get("error") and reject_anchor(p["anchor_id"], tenant_id=tid):
            n += 1
    return JSONResponse({"ok": True, "rejected": n})


# ── Single article add ────────────────────────────────────────────────
@app.post("/interlink/articles/add")
async def interlink_add_article(
    request: Request,
    title: str = Form(...),
    body: str = Form(...),
    slug: str = Form(""),
    url: str = Form(""),
    article_type: str = Form(""),
    user: dict = Depends(require_user),
):
    result = ingest_single_article(
        title=title, body=body, slug=slug, url=url,
        article_type=article_type, overwrite=True,
        tenant_id=request.state.tenant_id,
    )
    return JSONResponse(result)


# ── Bulk file upload ──────────────────────────────────────────────────
@app.post("/interlink/articles/bulk_upload")
async def interlink_bulk_upload(
    request: Request,
    user: dict = Depends(require_user),
):
    form = await request.form()
    files = []
    for key, val in form.multi_items():
        if key == "files" and hasattr(val, "filename"):
            content = await val.read()
            files.append({
                "filename": val.filename,
                "raw": content.decode("utf-8", errors="replace"),
            })
    overwrite = (form.get("overwrite") or "true").lower() in ("true", "1", "on")
    if not files:
        return JSONResponse({"ok": False, "error": "no files uploaded"}, status_code=400)
    result = ingest_bulk_files(files, overwrite=overwrite, tenant_id=request.state.tenant_id)
    return JSONResponse(result)


# ── Bulk paste ────────────────────────────────────────────────────────
@app.post("/interlink/articles/bulk_paste")
async def interlink_bulk_paste(
    request: Request,
    pasted: str = Form(...),
    overwrite: bool = Form(True),
    user: dict = Depends(require_user),
):
    if not pasted.strip():
        return JSONResponse({"ok": False, "error": "empty paste"}, status_code=400)
    result = ingest_bulk_paste(pasted, overwrite=overwrite, tenant_id=request.state.tenant_id)
    return JSONResponse(result)


# ── Reprocess all ─────────────────────────────────────────────────────
@app.post("/interlink/reprocess")
async def interlink_reprocess(
    request: Request,
    invalidate_phrases: bool = Form(False),
    invalidate_embeddings: bool = Form(False),
    invalidate_confidence: bool = Form(False),
    user: dict = Depends(require_user),
):
    result = reprocess_corpus(
        invalidate_phrases=invalidate_phrases,
        invalidate_embeddings=invalidate_embeddings,
        invalidate_confidence=invalidate_confidence,
        tenant_id=request.state.tenant_id,
    )
    return JSONResponse(result)


# ── Delete + restore ──────────────────────────────────────────────────
@app.post("/interlink/articles/{article_id}/delete")
async def interlink_delete_article(
    request: Request,
    article_id: str,
    delete_file: bool = Form(False),
    user: dict = Depends(require_user),
):
    ok = delete_article_by_id(article_id, delete_file=delete_file, tenant_id=request.state.tenant_id)
    return JSONResponse({"ok": ok})


@app.post("/interlink/articles/{article_id}/restore")
async def interlink_restore_article(
    request: Request,
    article_id: str,
    user: dict = Depends(require_user),
):
    ok = restore_article_from_backup(article_id, tenant_id=request.state.tenant_id)
    return JSONResponse({"ok": ok})


# ── List/render endpoints used by tabs ────────────────────────────────
@app.get("/interlink/articles", response_class=HTMLResponse)
async def interlink_articles_partial(
    request: Request,
    user: dict = Depends(require_user),
):
    articles = get_all_articles_with_content(limit=500, tenant_id=request.state.tenant_id)
    return templates.TemplateResponse(request, "_interlink_all_articles.html",
        _ctx(user, request=request, articles=articles))


@app.get("/interlink/injected", response_class=HTMLResponse)
async def interlink_injected_partial(
    request: Request,
    user: dict = Depends(require_user),
):
    injected_articles = get_injected_with_content(limit=200, tenant_id=request.state.tenant_id)
    return templates.TemplateResponse(request, "_interlink_injected.html",
        _ctx(user, request=request, injected_articles=injected_articles))


@app.get("/interlink/runs", response_class=HTMLResponse)
async def interlink_runs_partial(
    request: Request,
    user: dict = Depends(require_user),
):
    runs = get_link_run_history(limit=30, tenant_id=request.state.tenant_id)
    return templates.TemplateResponse(request, "_interlink_runs.html",
        _ctx(user, request=request, link_runs=runs))

# ─── Topic queue ──────────────────────────────────────────────────────────

@app.get("/queue", response_class=HTMLResponse)
async def queue_view(request: Request, user: dict = Depends(require_user)):
    tenant_id = request.state.tenant_id
    items = list_topic_queue(tenant_id=tenant_id, limit=100)
    return templates.TemplateResponse(request, "_queue.html", _ctx(user, request=request, items=items))


@app.post("/queue/add")
async def queue_add(
    request: Request,
    topics: str = Form(...),
    user: dict = Depends(require_user),
):
    """Accepts a textarea of newline-separated topics."""
    tenant_id = request.state.tenant_id
    added = 0
    for t in topics.splitlines():
        t = t.strip()
        if t:
            enqueue_topic(t, user["username"], tenant_id=tenant_id)
            added += 1
    return RedirectResponse(f"/queue?added={added}", status_code=303)


# ─── Admin (admin role only) ──────────────────────────────────────────────
@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, user: dict = Depends(require_admin)):
    from config_loader import get_config
    cfg = get_config()
    runs = list_pipeline_runs(limit=500)

    # Per-user activity rollup
    by_user = {}
    for r in runs:
        u = r.get("submitted_by") or "(unknown)"
        s = by_user.setdefault(u, {
            "runs": 0, "cost_usd": 0.0, "llm_calls": 0,
            "serp_calls": 0, "tokens_in": 0, "tokens_out": 0,
        })
        s["runs"] += 1
        s["cost_usd"]   += r.get("total_cost_usd", 0)   or 0
        s["llm_calls"]  += r.get("total_llm_calls", 0)  or 0
        s["serp_calls"] += r.get("total_serp_calls", 0) or 0
        s["tokens_in"]  += r.get("total_tokens_in", 0)  or 0
        s["tokens_out"] += r.get("total_tokens_out", 0) or 0

    from datetime import datetime, timedelta
    cutoff = (datetime.utcnow() - timedelta(days=7)).isoformat()
    recent = [r for r in runs if (r.get("created_at") or "") >= cutoff]
    week_total = {
        "runs": len(recent),
        "cost_usd":  sum(r.get("total_cost_usd", 0)   or 0 for r in recent),
        "llm_calls": sum(r.get("total_llm_calls", 0)  or 0 for r in recent),
    }

    # API key status — show last 4 chars only, never the full key
    def _mask(v):
        if not v: return ""
        return f"…{v[-4:]}" if len(v) >= 8 else "set"
    env_status = {
        "anthropic":  _mask(os.getenv("ANTHROPIC_API_KEY", "")),
        "serpapi":    _mask(os.getenv("SERPAPI_API_KEY", "")),
        "perplexity": _mask(os.getenv("PERPLEXITY_API_KEY", "")),
    }

    return templates.TemplateResponse(request, "_admin.html", _ctx(user, request=request,
        users=USERS,
        by_user=by_user,
        week_total=week_total,
        all_runs=runs[:50],
        env_status=env_status,
        thresholds=cfg.get("quality", {}),
        budget=cfg.get("budget", {}),
        active_page="admin",
    ))

@app.post("/admin/runs/delete")
async def admin_delete_runs(
    request: Request,
    user: dict = Depends(require_admin),
):
    form = await request.form()
    run_ids = form.getlist("run_id")
    deleted, skipped = 0, 0
    runs_dir = Path(__file__).parent / "runs"
    for rid in run_ids:
        ok = delete_pipeline_run(rid, delete_files=True)
        if ok:
            # Also remove the live-log directory under runs/ if it still exists
            live_dir = runs_dir / rid
            if live_dir.exists():
                import shutil
                shutil.rmtree(live_dir, ignore_errors=True)
            deleted += 1
        else:
            skipped += 1
    return RedirectResponse(f"/admin?tab=runs&deleted={deleted}&skipped={skipped}", status_code=303)


@app.post("/admin/api-keys")
async def admin_save_api_keys(
    request: Request,
    user: dict = Depends(require_admin),
):
    """
    Update API keys at runtime. Persists to .env on disk and updates
    os.environ for the running process. Worker processes started by
    JobManager inherit the parent env, so newly-submitted jobs pick up
    the new value.
    """
    form = await request.form()
    updates = {
        "ANTHROPIC_API_KEY":  (form.get("anthropic_api_key")  or "").strip(),
        "SERPAPI_API_KEY":    (form.get("serpapi_api_key")    or "").strip(),
        "PERPLEXITY_API_KEY": (form.get("perplexity_api_key") or "").strip(),
    }

    # Apply to live env
    for k, v in updates.items():
        if v:                      # blank input = leave unchanged
            os.environ[k] = v

    # Persist to .env (preserve unrelated lines)
    env_path = ROOT / ".env"
    existing = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                existing[k.strip()] = v.strip()

    for k, v in updates.items():
        if v:
            existing[k] = v

    env_path.write_text(
        "\n".join(f"{k}={v}" for k, v in existing.items()) + "\n",
        encoding="utf-8",
    )

    return RedirectResponse("/admin?saved=1", status_code=303)
# ─── Artifacts (read-only browser) ────────────────────────────────────────

@app.get("/runs/{run_id}/artifacts", response_class=HTMLResponse)
async def artifacts_view(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    artifacts = list_artifacts(run_id)
    return HTMLResponse(
        "<pre>" + json.dumps(artifacts, indent=2, default=str) + "</pre>"
    )
# ─── Ingestion ────────────────────────────────────────────────────────────

@app.get("/ingestion/status/{job_id}")
async def ingestion_status(job_id: str):
    """Poll endpoint — no auth needed, job IDs are UUIDs."""
    job = ingestion_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job")
    return JSONResponse(job)


@app.get("/ingestion", response_class=HTMLResponse)
async def ingestion_view(request: Request, user: dict = Depends(require_user)):
    # Tolerant imports — these helpers may not all exist yet
    raw_facts, raw_pending = [], []
    _tenant_id = request.state.tenant_id
    try:
        from db.sqlite_ops import get_facts
        raw_facts = get_facts(limit=50, tenant_id=_tenant_id) or []
    except Exception as e:
        print(f"[ingestion] get_facts failed: {e}")
    try:
        from db.sqlite_ops import get_pending_verifications
        raw_pending = get_pending_verifications(limit=20, tenant_id=_tenant_id) or []
    except Exception as e:
        print(f"[ingestion] get_pending_verifications failed: {e}")

    def _g(d, *keys, default=""):
        """Get first non-empty key from dict-like d."""
        for k in keys:
            try:
                v = d[k] if isinstance(d, dict) else getattr(d, k, None)
            except (KeyError, AttributeError):
                v = None
            if v not in (None, ""):
                return v
        return default

    facts = [{
        "statement":  str(_g(f, "statement", "fact", "text", "content", "claim")),
        "source":     str(_g(f, "source", "source_url", "origin", "url")),
        "confidence": float(_g(f, "confidence", "score", default=0) or 0),
        "created_at": str(_g(f, "created_at", "timestamp", "date")),
    } for f in raw_facts]

    pending = [{
        "claim":      str(_g(p, "claim", "statement", "fact", "text")),
        "reason":     str(_g(p, "reason", "issue", "note")),
        "article_id": str(_g(p, "article_id", "article")),
    } for p in raw_pending]

    return templates.TemplateResponse(request, "_ingestion.html", _ctx(user, request=request,
        facts=facts,
        pending=pending,
    ))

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



# ─── Run-scoped research doc ingestion ─────────────────────────────────────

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


@app.post("/runs/{run_id}/analyze-gaps")
async def analyze_gaps_route(run_id: str, user: dict = Depends(require_user)):
    """Trigger ClusterGapAnalysisAgent as a background job."""
    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    if run.get("current_stage") != "research_doc_ingested":
        raise HTTPException(400, f"Run must be in research_doc_ingested stage (currently: {run.get('current_stage')})")
    update_pipeline_run(run_id, current_stage="gap_analysis_running")
    job_manager.submit(f"{run_id}:gap", run_gap_analysis, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/skip-doc")
async def skip_research_doc(run_id: str, user: dict = Depends(require_user)):
    """Skip doc ingestion -- Layer 3 will use global KB (legacy mode)."""
    update_pipeline_run(run_id, current_stage="layer3_ready")
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.get("/runs/{run_id}/gap-analysis", response_class=HTMLResponse)
async def gap_analysis_report(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    """Show the gap analysis artifact as a human-readable report."""
    result = None
    try:
        result = load_artifact(run_id, "gap_analysis", "output") or {}
    except Exception:
        result = {}
    return templates.TemplateResponse(request, "_gap_analysis_report.html",
        _ctx(user, request=request, run_id=run_id, result=result))


# ─── Knowledge Graph ──────────────────────────────────────────────────────

@app.get("/graph", response_class=HTMLResponse)
async def graph_view(
    request: Request,
    filter_type: str = "all",
    max_nodes: int = 200,
    user: dict = Depends(require_user),
):
    """Renders the knowledge graph as an interactive HTML page."""
    from db.graph_ops import load_graph, graph_stats, get_nodes_by_type
    from viz.graph_viewer import export_to_html
    import tempfile

    G = load_graph()
    stats = graph_stats(G)
    type_counts = {}
    for n, data in G.nodes(data=True):
        t = data.get("node_type", "unknown")
        type_counts[t] = type_counts.get(t, 0) + 1

    # Render the interactive vis.js HTML to a temp file, then read it back
    graph_html = ""
    if stats["total_nodes"] > 0:
        with tempfile.NamedTemporaryFile(
            suffix=".html", delete=False, mode="w", encoding="utf-8"
        ) as tmp:
            tmp_path = tmp.name
        try:
            export_to_html(
                tmp_path,
                filter_node_type=None if filter_type == "all" else filter_type,
                max_nodes=max_nodes,
            )
            graph_html = Path(tmp_path).read_text(encoding="utf-8")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return templates.TemplateResponse(request, "_graph.html", _ctx(user, request=request,
        stats=stats,
        type_counts=type_counts,
        filter_type=filter_type,
        max_nodes=max_nodes,
        graph_html=graph_html,
    ))


@app.get("/graph/iframe", response_class=HTMLResponse)
async def graph_iframe(
    filter_type: str = "all",
    max_nodes: int = 200,
    user: dict = Depends(require_user),
):
    """Returns just the graph HTML for embedding in an iframe."""
    from viz.graph_viewer import export_to_html
    import tempfile

    with tempfile.NamedTemporaryFile(
        suffix=".html", delete=False, mode="w", encoding="utf-8"
    ) as tmp:
        tmp_path = tmp.name
    try:
        export_to_html(
            tmp_path,
            filter_node_type=None if filter_type == "all" else filter_type,
            max_nodes=max_nodes,
        )
        html = Path(tmp_path).read_text(encoding="utf-8")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return HTMLResponse(content=html)

@app.get("/api/graph/facts")
async def graph_facts_lookup(
    request: Request,
    location: str = "",
    category: str = "all",
    limit: int = 30,
    user=Depends(require_user),
):
    """Search KB facts by micromarket / locality name."""
    from db.sqlite_ops import get_facts
    facts = get_facts(
        location=location.strip() if location.strip() else None,
        category=None if category == "all" else category,
        limit=min(limit, 200),
        tenant_id=request.state.tenant_id,
    )
    return JSONResponse([
        {
            "id":             f.get("id", ""),
            "content":        f.get("content", ""),
            "category":       f.get("category", "other"),
            "location":       f.get("location", ""),
            "verbatim_quote": f.get("verbatim_quote", ""),
            "source_title":   f.get("source_title", ""),
            "confidence":     f.get("confidence", 0),
            "verified":       bool(f.get("verified", 0)),
        }
        for f in facts
    ])


# ─── Startup ──────────────────────────────────────────────────────────────

@app.on_event("startup")
def _startup():
    # start_scheduler() spawns its own daemon thread — call directly.
    start_scheduler()


# ─── OUTPUT VIEWER ────────────────────────────────────────────────────────────
import sqlite3

_LINK_ENGINE_DB = ROOT / "link_engine.db"


def _le_conn():
    return sqlite3.connect(str(_LINK_ENGINE_DB), check_same_thread=False)

@app.get("/output-viewer", response_class=HTMLResponse)
async def output_viewer_page(
    request: Request,
    run: Optional[str] = None,
    article: Optional[str] = None,
    user=Depends(require_user),
):
    return templates.TemplateResponse(
        request,
        "output_viewer.html",
        _ctx(user, request=request,
            active_page="output_viewer",
            initial_run=run or "",
            initial_article=article or "",
        ),
    )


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
            SELECT id, title, slug, article_type, word_count, status, blocked_reasons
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
            "needs_attention": a.get("status") == "needs_human_review",
            "blocked_reasons": json.loads(a["blocked_reasons"]) if a.get("blocked_reasons") else [],
        }
        for a in articles
    ])


@app.get("/api/viewer/articles/{article_id}")
async def viewer_article_content(article_id: str, user=Depends(require_user)):
    # 1. Canvas.db metadata
    with db_conn() as conn:
        cur = conn.execute(
            """
            SELECT id, title, slug, article_type, word_count,
                   meta_title, meta_description, content_md, status, blocked_reasons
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

    # 3. Fall back to alldoors.db content_md
    if not content:
        content = article.get("content_md") or ""

    # 3b. Belt-and-suspenders: strip any residual citation markers from disk
    #     files that were exported before the citation stripper was in place.
    from citation_stripper import strip_citations as _strip_citations
    content = _strip_citations(content)

    # 4. Count markdown links as proxy for injection count
    injection_count = len(re.findall(r'\[.+?\]\(.+?\)', content))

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
        "needs_attention":  article.get("status") == "needs_human_review",
        "blocked_reasons":  json.loads(article["blocked_reasons"]) if article.get("blocked_reasons") else [],
    })


def _write_article_content(article_id: str, content: str) -> dict:
    """Shared disk-or-DB write path used by manual Save and Review Companion corrections."""
    with db_conn() as conn:
        cur = conn.execute("SELECT slug FROM articles WHERE id = ?", (article_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Article not found")
        slug = row[0] or ""

    file_path = None
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute("SELECT file_path FROM articles WHERE slug = ?", (slug,))
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                file_path = le_row[0]
        except Exception:
            pass

    if not file_path:
        wc = len(content.split())
        with db_conn() as conn:
            conn.execute(
                "UPDATE articles SET content_md=?, word_count=?, updated_at=datetime('now') WHERE id=?",
                (content, wc, article_id),
            )
            conn.commit()
        return {"success": True, "saved_to": "db"}

    fp = Path(file_path)
    if not fp.exists():
        wc = len(content.split())
        with db_conn() as conn:
            conn.execute(
                "UPDATE articles SET content_md=?, word_count=?, updated_at=datetime('now') WHERE id=?",
                (content, wc, article_id),
            )
            conn.commit()
        return {"success": True, "saved_to": "db", "note": "file missing on disk"}

    bak = fp.with_suffix(".md.bak")
    if not bak.exists():
        bak.write_text(fp.read_text(encoding="utf-8"), encoding="utf-8")
    fp.write_text(content, encoding="utf-8")
    return {"success": True, "saved_to": "file", "file_path": str(fp)}


def _read_current_article_content(article_id: str) -> str:
    """Same disk-vs-DB precedence as viewer_article_content, but content only."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT slug, content_md FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Article not found")
    slug, content_md = row[0] or "", row[1] or ""
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute("SELECT file_path FROM articles WHERE slug = ?", (slug,))
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                fp = Path(le_row[0])
                if fp.exists():
                    return fp.read_text(encoding="utf-8")
        except Exception:
            pass
    return content_md


@app.post("/api/viewer/articles/{article_id}/save")
async def viewer_save_article(
    article_id: str, request: Request, user=Depends(require_user)
):
    from starlette.requests import ClientDisconnect as _ClientDisconnect
    try:
        body = await request.json()
    except _ClientDisconnect:
        return JSONResponse({"ok": False, "error": "client_disconnected"}, status_code=499)
    content = body.get("content", "")
    result = _write_article_content(article_id, content)
    return JSONResponse(result)


@app.get("/api/viewer/articles/{article_id}/facts")
async def viewer_article_facts(article_id: str, user=Depends(require_user)):
    """Return fact-check data, meta/SEO fields, KB citations, and verification queue."""
    import json as _json

    with db_conn() as conn:
        cur = conn.execute(
            """SELECT fact_check_score, flagged_claims, schema_json,
                      sourced_claims_count, unsourced_claims_count,
                      conflicting_claims_count, total_claims_checked
               FROM articles WHERE id = ?""",
            (article_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Article not found")
        cols = [d[0] for d in cur.description]
        art = dict(zip(cols, row))

        # Verification queue (pending only)
        vq_cur = conn.execute(
            """SELECT id, claim_text, issue_type, suggested_correction
               FROM verification_queue
               WHERE article_id = ? AND status = 'pending'
               ORDER BY created_at DESC LIMIT 100""",
            (article_id,),
        )
        vq_cols = [d[0] for d in vq_cur.description]
        queue = [dict(zip(vq_cols, r)) for r in vq_cur.fetchall()]

        # Fact citations
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()]
        citations = []
        if "fact_citations" in tables:
            fc_cur = conn.execute(
                """SELECT id, claim_text, fact_id, source_title, verbatim_quote, status
                   FROM fact_citations WHERE article_id = ?
                   ORDER BY created_at DESC LIMIT 200""",
                (article_id,),
            )
            fc_cols = [d[0] for d in fc_cur.description]
            citations = [dict(zip(fc_cols, r)) for r in fc_cur.fetchall()]

    # Parse JSON blobs
    try:
        flagged = _json.loads(art.get("flagged_claims") or "[]")
    except Exception:
        flagged = []
    try:
        meta = _json.loads(art.get("schema_json") or "{}")
    except Exception:
        meta = {}

    # Build SEO keywords string
    kws = meta.get("keywords", [])
    kws_str = ", ".join(kws) if isinstance(kws, list) else str(kws or "")
    sem = meta.get("semantic_keywords", [])
    sem_str = ", ".join(sem) if isinstance(sem, list) else str(sem or "")

    return JSONResponse({
        "fact_check_score":      art.get("fact_check_score"),
        "sourced":               art.get("sourced_claims_count") or 0,
        "unsourced":             art.get("unsourced_claims_count") or 0,
        "conflicting":           art.get("conflicting_claims_count") or 0,
        "total_claims":          art.get("total_claims_checked") or 0,
        "flagged_claims":        flagged,
        "verification_queue":    queue,
        "citations":             citations,
        "meta": {
            "meta_title":        meta.get("meta_title", ""),
            "meta_description":  meta.get("meta_description", ""),
            "seo_excerpt":       meta.get("seo_excerpt", ""),
            "focus_keyword":     meta.get("focus_keyword", ""),
            "keywords":          kws_str,
            "semantic_keywords": sem_str,
            "tags":              meta.get("tags", []),
            "key_takeaways":     meta.get("key_takeaways", []),
        },
    })


@app.post("/api/viewer/verification/{item_id}/resolve")
async def viewer_resolve_verification(item_id: str, user=Depends(require_user)):
    """Mark a verification queue item as resolved."""
    with db_conn() as conn:
        conn.execute(
            "UPDATE verification_queue SET status='resolved', resolved_by='human_viewer' "
            "WHERE id = ?",
            (item_id,),
        )
        conn.commit()
    return JSONResponse({"success": True, "item_id": item_id})


_WEB_VERIFICATION_FRESHNESS_HOURS = 24


@app.post("/api/viewer/articles/{article_id}/review")
async def viewer_run_review(article_id: str, request: Request, user=Depends(require_user)):
    """
    Run the Review Companion: KB status + live web check for every claim
    that actually needs one.

    Two cost-control rules, both to avoid needlessly re-paying for SerpAPI
    searches and LLM judge calls:
    - Claims the local KB already sourced with a citation skip the web
      check entirely — a KB-backed claim doesn't need a redundant live
      check, and it renders green without one (see the color rule below).
    - A claim that already has a web_verifications row checked within the
      last _WEB_VERIFICATION_FRESHNESS_HOURS reuses that result instead of
      searching again, so repeated clicks on an unedited article are
      nearly free.
    """
    from datetime import datetime, timedelta
    from db.sqlite_ops import (
        compute_claim_key, upsert_web_verification, is_claim_verified,
        get_web_verifications_for_article,
    )
    from agents.claim_matcher import locate_claim_span, strip_frontmatter
    from agents.web_verifier import verify_claims_on_web, generate_correction
    from citation_stripper import strip_citations as _strip_citations

    with db_conn() as conn:
        row = conn.execute(
            "SELECT flagged_claims FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Article not found")
    flagged_json = row[0] or "[]"

    try:
        flagged = json.loads(flagged_json)
    except Exception:
        flagged = []

    if not flagged:
        return JSONResponse({
            "claims": [], "unmatched_count": 0,
            "summary": {"verified": 0, "needs_check": 0, "flagged": 0},
        })

    tenant_id = getattr(request.state, "tenant_id", "alldoors")
    # Must match the same content the preview pane renders and /correct edits:
    # disk-first (via link_engine.db), citation markers stripped — not the raw
    # DB content_md column, which goes stale once an injected article's file
    # diverges from it. Otherwise matched_text is drawn from a different
    # representation than what gets highlighted/replaced.
    current_content = _read_current_article_content(article_id)
    current_content = _strip_citations(current_content)
    body_md = strip_frontmatter(current_content)

    existing_verifications = get_web_verifications_for_article(article_id)
    freshness_cutoff = datetime.utcnow() - timedelta(hours=_WEB_VERIFICATION_FRESHNESS_HOURS)

    web_by_text = {}
    claims_needing_fresh_check = []
    for c in flagged:
        claim_text = c.get("claim_text", "")
        if not claim_text or c.get("status") == "sourced":
            continue  # KB already sourced this — no web check needed
        cached = existing_verifications.get(claim_text)
        if cached and cached.get("checked_at"):
            try:
                checked_at = datetime.fromisoformat(cached["checked_at"])
            except ValueError:
                checked_at = None
            if checked_at and checked_at >= freshness_cutoff:
                web_by_text[claim_text] = cached
                continue
        claims_needing_fresh_check.append(claim_text)

    if claims_needing_fresh_check:
        web_results = verify_claims_on_web(claims_needing_fresh_check, tenant_id=tenant_id)
        for r in web_results:
            web_by_text[r["claim_text"]] = r
            upsert_web_verification(
                article_id, r["claim_text"], r["status"],
                source_url=r.get("source_url", ""), source_title=r.get("source_title", ""),
                matched_quote=r.get("matched_quote", ""), tenant_id=tenant_id,
            )

    out_claims = []
    unmatched = 0
    counts = {"verified": 0, "needs_check": 0, "flagged": 0}

    for c in flagged:
        claim_text = c.get("claim_text", "")
        if not claim_text:
            continue
        kb_status = c.get("status", "unsourced")
        web = web_by_text.get(claim_text, {})
        # No default here (unlike source_url/source_title below): None means
        # "no web check was attempted" (KB-sourced, skipped) — distinct from
        # "unclear" (checked, inconclusive). Only the latter should push a
        # claim to yellow; see the color rule just below.
        web_status = web.get("status")

        if is_claim_verified(article_id, claim_text):
            color = "green"
        elif kb_status == "conflicting" or web_status == "contradicted":
            color = "red"
        elif kb_status == "unsourced" or web_status == "unclear":
            color = "yellow"
        else:
            color = "green"

        counts["flagged" if color == "red" else "needs_check" if color == "yellow" else "verified"] += 1

        matched_text = locate_claim_span(claim_text, body_md)
        if not matched_text:
            unmatched += 1

        source_quote = web.get("matched_quote") or c.get("kb_fact_text") or ""
        suggested_correction = ""
        if color in ("red", "yellow") and matched_text and source_quote:
            suggested_correction = generate_correction(claim_text, matched_text, source_quote)

        out_claims.append({
            "claim_key": compute_claim_key(article_id, claim_text),
            "claim_text": claim_text,
            "matched_text": matched_text,
            "kb_status": kb_status,
            "web_status": web_status,
            "color": color,
            "source_url": web.get("source_url", ""),
            "source_title": web.get("source_title", ""),
            "matched_quote": source_quote,
            "suggested_correction": suggested_correction,
        })

    return JSONResponse({
        "claims": out_claims,
        "unmatched_count": unmatched,
        "summary": counts,
    })


@app.post("/api/viewer/articles/{article_id}/claims/{claim_key}/verify")
async def viewer_verify_claim(article_id: str, claim_key: str, request: Request, user=Depends(require_user)):
    """Operator confirms a flagged claim is fine as-is — no text change."""
    from db.sqlite_ops import compute_claim_key, mark_claim_verified
    try:
        body = await request.json()
    except Exception:
        body = {}
    claim_text = body.get("claim_text", "")
    if not claim_text or compute_claim_key(article_id, claim_text) != claim_key:
        raise HTTPException(status_code=400, detail="claim_text does not match claim_key")
    mark_claim_verified(article_id, claim_text, resolved_by=user.get("username", "human_viewer"))
    return JSONResponse({"success": True})


@app.post("/api/viewer/articles/{article_id}/claims/{claim_key}/correct")
async def viewer_correct_claim(article_id: str, claim_key: str, request: Request, user=Depends(require_user)):
    """Rewrite a claim's matched span in place, verifying nothing drifted since /review."""
    from db.sqlite_ops import compute_claim_key
    try:
        body = await request.json()
    except Exception:
        body = {}
    claim_text     = body.get("claim_text", "")
    matched_text   = body.get("matched_text", "")
    corrected_text = body.get("corrected_text", "")
    if not claim_text or compute_claim_key(article_id, claim_text) != claim_key:
        raise HTTPException(status_code=400, detail="claim_text does not match claim_key")
    if not matched_text or not corrected_text:
        raise HTTPException(status_code=400, detail="matched_text and corrected_text are required")

    current_content = _read_current_article_content(article_id)
    if current_content.count(matched_text) != 1:
        raise HTTPException(
            status_code=409,
            detail="Article changed since last review — re-run Review Companion",
        )

    new_content = current_content.replace(matched_text, corrected_text, 1)
    _write_article_content(article_id, new_content)
    return JSONResponse({"success": True, "content": new_content})


@app.get("/api/viewer/articles/{article_id}/versions")
async def viewer_list_versions(article_id: str, user=Depends(require_user)):
    from db.sqlite_ops import list_article_versions
    return JSONResponse({"versions": list_article_versions(article_id)})


@app.post("/api/viewer/articles/{article_id}/versions")
async def viewer_save_version(article_id: str, request: Request, user=Depends(require_user)):
    from db.sqlite_ops import save_article_version
    try:
        body = await request.json()
    except Exception:
        body = {}
    label = body.get("label", "")
    content = _read_current_article_content(article_id)
    result = save_article_version(
        article_id, content, version_label=label,
        created_by=user.get("username", ""),
        tenant_id=getattr(request.state, "tenant_id", "alldoors"),
    )
    if not result["ok"]:
        return JSONResponse({"versions": result["versions"]}, status_code=409)
    return JSONResponse({"success": True, "id": result["id"]})


@app.post("/api/viewer/articles/{article_id}/versions/{version_id}/restore")
async def viewer_restore_version(article_id: str, version_id: str, user=Depends(require_user)):
    from db.sqlite_ops import get_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    _write_article_content(article_id, version["content_md"])
    return JSONResponse({"success": True, "content": version["content_md"]})


@app.get("/api/viewer/articles/{article_id}/versions/{version_id}/diff")
async def viewer_version_diff(article_id: str, version_id: str, user=Depends(require_user)):
    import difflib
    from db.sqlite_ops import get_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    current = _read_current_article_content(article_id)
    diff_lines = difflib.unified_diff(
        version["content_md"].splitlines(keepends=True),
        current.splitlines(keepends=True),
        fromfile=version.get("version_label") or version_id,
        tofile="current",
    )
    return JSONResponse({"diff": "".join(diff_lines)})


@app.delete("/api/viewer/articles/{article_id}/versions/{version_id}")
async def viewer_delete_version(article_id: str, version_id: str, user=Depends(require_user)):
    from db.sqlite_ops import get_article_version, delete_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    delete_article_version(version_id)
    return JSONResponse({"success": True})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=False)