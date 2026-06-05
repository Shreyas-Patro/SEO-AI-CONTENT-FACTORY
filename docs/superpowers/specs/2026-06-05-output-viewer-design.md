# Output Viewer — Design Spec
**Date:** 2026-06-05  
**Status:** Approved  
**Branch:** fact-referencing-fix

---

## Overview

A new "Output Viewer" tab in the existing FastAPI dashboard that lets users browse articles produced by any previous pipeline run, view and edit the full markdown (frontmatter + body) in a split live-editor, see a live SERP preview, and download the final `.md` file.

Triggered after interlink injection is complete — the viewer shows the final state of each article including all injected hyperlinks.

---

## Goals

- Browse articles from any previous pipeline run
- View the complete final output: YAML frontmatter (SEO metadata) + markdown body
- Live split view: left = editable CodeMirror editor, right = rendered markdown preview
- SERP preview card (title, description, URL as they appear in Google) with character count indicators
- Manual save writes edits back to disk
- Client-side download of the `.md` file
- Jump directly to a specific article from the existing Streamlit output tab

---

## Architecture

### New files

| File | Purpose |
|---|---|
| `routes/output_viewer.py` | FastAPI router — all 5 endpoints for this feature |
| `templates/output_viewer.html` | Jinja2 template — full page HTML + embedded JS |

### Modified files

| File | Change |
|---|---|
| `app.py` | Register `routes/output_viewer.py` router |
| `templates/base.html` (or nav partial) | Add "Output Viewer" nav tab |
| `dashboard_components/output_viewer.py` | Add "Open in Viewer →" button per article row |

---

## API Endpoints

All endpoints live under the `output_viewer` router, mounted at `/`.

### `GET /output-viewer`
Serves `output_viewer.html`. Accepts optional query params:
- `?run=<run_id>` — pre-selects a run on load
- `?article=<article_id>` — pre-selects an article within that run

### `GET /api/viewer/runs`
Returns list of all pipeline runs, newest first.

```json
[
  {
    "run_id": "prun-4114565a",
    "created_at": "2026-06-05T14:32:00",
    "cluster_name": "Canvas Homes Cluster",
    "article_count": 12,
    "has_injections": true
  }
]
```

Source: `canvas.db` → `pipeline_runs` joined with `articles` (count) and `link_engine.db` → `injections` (has_injections flag).

### `GET /api/viewer/runs/{run_id}/articles`
Returns articles for a run.

```json
[
  {
    "article_id": 42,
    "slug": "how-to-build-a-granny-flat",
    "filename": "how-to-build-a-granny-flat.md",
    "article_type": "hub",
    "injection_count": 8
  }
]
```

Source: `canvas.db` → `articles` WHERE `run_id = ?`, joined with injection count from `link_engine.db`.

### `GET /api/viewer/articles/{article_id}`
Returns full article content for the editor.

```json
{
  "article_id": 42,
  "filename": "how-to-build-a-granny-flat.md",
  "file_path": "data/link_engine_content/how-to-build-a-granny-flat.md",
  "content": "---\ntitle: \"How to Build...\"\nseo_title: \"...\"\nmeta_description: \"...\"\nslug: /how-to-build-a-granny-flat\narticle_type: hub\nword_count: 3412\n---\n\n# How to Build...\n\nBody content here...",
  "seo_title": "How to Build a Granny Flat in Australia — 2024",
  "meta_description": "Step-by-step guide...",
  "slug": "/how-to-build-a-granny-flat",
  "article_type": "hub",
  "word_count": 3412,
  "injection_count": 8
}
```

Source: `canvas.db` → `articles` for metadata. File content read from disk at `data/link_engine_content/{slug}.md` (path derived from slug, not a stored column).

### `POST /api/viewer/articles/{article_id}/save`
Writes edited content back to disk.

**Request body:**
```json
{ "content": "---\ntitle: ...\n---\n\n# Updated content..." }
```

**Response:**
```json
{ "success": true, "file_path": "data/link_engine_content/how-to-build-a-granny-flat.md" }
```

Behaviour: overwrites `data/link_engine_content/{slug}.md` (path derived from article slug). The existing inject pipeline already creates `.md.bak` backups before its writes; the save endpoint creates its own `.md.bak` on first save if one doesn't already exist.

---

## Frontend

### Template structure (`output_viewer.html`)

```
<nav>   Dashboard | Articles | Link Engine | [Output Viewer] | Settings
<topbar row 1>   Run: <select> | run badge | [All saved / Unsaved] [Save] [Download .md]
<topbar row 2>   Article: <select> | "N of M"
<fm-bar>         SEO Title | Meta Desc | Slug | Type | Words | Links  ||  [SERP card]
<split>
  <pane left>    CodeMirror 6 editor (full markdown — frontmatter + body)
  <divider>
  <pane right>   marked.js rendered preview
```

### JS libraries (CDN, no build step)

| Library | Version | Purpose |
|---|---|---|
| CodeMirror 6 | `@codemirror/lang-markdown` | Left pane editor with markdown syntax highlighting |
| marked.js | latest | Right pane markdown → HTML renderer |

Both loaded from `jsDelivr` CDN via `<script type="module">`.

### Behaviour

**Run → Article cascade**
1. Page loads → `GET /api/viewer/runs` → populate run `<select>`
2. If `?run=` query param present, pre-select that run
3. Run change → `GET /api/viewer/runs/{id}/articles` → repopulate article `<select>`, reset "N of M" counter
4. If `?article=` query param present, pre-select that article
5. Article change → `GET /api/viewer/articles/{id}` → load content into CodeMirror, update frontmatter bar and SERP card

**Live preview sync** (CodeMirror `updateListener`, fires on every keystroke)
1. Parse frontmatter block (text between first `---` delimiters) → update SERP card (`seo_title`, `meta_description`, `slug`) and frontmatter bar fields
2. Parse body (text after closing `---`) → `marked.parse(body)` → inject into right pane innerHTML
3. Recount words in body → update word count chip
4. Flip status badge to "Unsaved changes" on first edit

**SERP card live updates**
- Reads `seo_title` and `meta_description` from frontmatter on every keystroke
- Character count: title ≤ 60 shows green ✓, title 55–60 shows amber ⚠, title > 60 shows red ✗ (same thresholds for desc at 160)
- URL line: `{domain} › {slug}` where domain is read from `config.yaml` (`site.domain` field, fallback `canvas-homes.com.au`)

**Save**
- Click "Save" → `POST /api/viewer/articles/{id}/save` with full editor text as `content`
- On success → flip badge to "All saved"
- On error → show inline error toast ("Save failed — check server logs")

**Download**
- Click "Download .md" → JS creates `new Blob([editorContent], {type: 'text/markdown'})` → creates temporary `<a download="{slug}.md">` → programmatically clicks it → removes element
- Downloads current editor state (includes any unsaved edits)

### "Open in Viewer" integration

In `dashboard_components/output_viewer.py` (Streamlit), each article row gets a new button:

```python
st.link_button("Open in Viewer →", f"/output-viewer?run={run_id}&article={article_id}")
```

This opens the FastAPI viewer pre-loaded to that exact run + article.

---

## Data Sources Summary

| Data | Source |
|---|---|
| Pipeline runs list | `canvas.db` → `pipeline_runs` |
| Articles per run | `canvas.db` → `articles` WHERE `run_id` |
| Injection count per article | `link_engine.db` → `injections` |
| Markdown content (read) | Disk: `data/link_engine_content/{slug}.md` (slug from `canvas.db`) |
| Markdown content (write) | Disk: same file, overwrite; `.md.bak` created on first save |
| Domain for SERP URL | `config.yaml` → `site.domain` |

---

## Error States

| Scenario | Behaviour |
|---|---|
| `.md` file missing on disk | Editor shows error message: "File not found at {path}" — read-only mode |
| Save fails (disk write error) | Toast: "Save failed — check server logs". Badge stays "Unsaved". |
| Run has no articles | Article dropdown shows "No articles for this run" |
| Article has no injections | Injection count shows "0 injected" (not an error) |

---

## Out of Scope

- Diff view (before/after injection) — future feature
- Multi-article batch download — future feature  
- Syncing edits back to `canvas.db` `articles` table — saves go to disk only; DB stays as the source of truth for metadata, disk is the source of truth for content
