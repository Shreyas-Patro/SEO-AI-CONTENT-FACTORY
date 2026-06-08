# Multi-Tenant Productization Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the single-tenant "Canvas Homes" SEO pipeline into a multi-tenant internal tool supporting AllDoors (formerly Canvas Homes) and Vault Proptech, with per-company API keys, brand voices, interlinking corpora, and role-based access for three users.

**Architecture:** Tenant identity is stored per-user in `auth.py`; a FastAPI middleware reads the logged-in user's tenant and injects `request.state.tenant_id` for all downstream route handlers. Config, agent prompts, brand voice files, and both SQLite databases are keyed by tenant_id. Vault Proptech gets its own link engine database file (`data/link_engine_vault.db`) for a completely separate interlinking corpus. Trend Scout gains new topic categories for Vault's legal/document domain without removing any existing real-estate categories.

**Tech Stack:** FastAPI, Jinja2 templates, HTMX, SQLite (sqlite3 + SQLAlchemy ORM), Uvicorn, itsdangerous session cookies, Python 3.11+, sentence-transformers, Anthropic SDK.

**Confirmed facts:**
- AllDoors base URL: `https://alldoors.in/blogs/`
- Vault base URL: `https://www.vaultproptech.com/blogs/`
- Vault Proptech = legal services company (ekhata, bkhata, property documents), Bangalore, educational/how-to content
- Admin = username `shreyas`, role = `admin`
- Redis config exists in `config.yaml` but is **not implemented** anywhere in Python — ignore it
- Both companies get separate Anthropic + SerpAPI keys

---

## Natural Sub-Plan Splits

If you want to hand off or parallelise, these phases are independently shippable (after Phase 1):

| Phase Group | What it delivers | Depends on |
|---|---|---|
| Phase 1 — Rename | "Canvas Homes" gone from codebase | Nothing |
| Phase 2 — Config + Auth | Per-tenant keys, RBAC, middleware | Phase 1 |
| Phase 3 — Database | tenant_id on all DB tables | Phase 2 |
| Phase 4 — Agents | Brand voice, company name, Trend Scout extensions | Phase 2 |
| Phase 5 — Vault setup | Vault brand voice, link engine, new topic categories | Phase 3 + 4 |
| Phase 6 — LAN hosting | All 3 users on the network | Phase 2 |

---

## File Map — Created or Modified

### Phase 1 — Rename
- Modify: `app.py:94`
- Modify: `auth.py:2,57,60`
- Modify: `agents/lead_writer.py:187`
- Modify: `agents/brand_auditor.py:123`
- Modify: `agents/competitor_spy.py:30`
- Modify: `agents/faq_architect.py:12`
- Modify: `agents/research_prompt_generator.py:47`
- Modify: `agents/trend_scout.py:1080`
- Modify: `templates/output_viewer.html:249`
- Modify: `templates/about.html:13`
- Modify: `prompts/brand_voice.md:1`
- Modify: `config.yaml:18,28` (db path and queue name — queue key is dead config but clean it anyway)

### Phase 2 — Config + Auth
- Modify: `config.yaml` — add `tenants:` block
- Modify: `config_loader.py` — add tenant-aware accessor functions
- Modify: `auth.py` — new USERS dict with tenant field
- Modify: `app.py` — add TenantMiddleware, update login route, add `/switch-tenant` route
- Modify: `templates/_header.html` — tenant badge + admin switcher

### Phase 3 — Database
- Create: `migrations/001_add_tenant_id.py`
- Modify: `db/sqlite_ops.py` — add tenant_id param to all query functions
- Modify: `link_engine/db/models.py` — add tenant_id to Article, Run, Error
- Create: `link_engine/db/migrate_tenant.py`
- Modify: `app.py` — all routes pass tenant_id to db calls

### Phase 4 — Agent Layer
- Create: `prompts/brand_voice_alldoors.md`
- Create: `prompts/brand_voice_vault.md`
- Modify: `agents/base.py` — add tenant_id, load brand voice + company name per tenant
- Modify: `agents/lead_writer.py` — use `self.brand_voice`, `self.company_name`
- Modify: `agents/brand_auditor.py` — same
- Modify: `agents/competitor_spy.py` — use `self.competitors`
- Modify: `agents/faq_architect.py` — use `self.company_name`
- Modify: `agents/research_prompt_generator.py` — same
- Modify: `agents/trend_scout.py` — add VAULT_LEGAL_TOPICS + classify_topic extension
- Modify: `orchestrator.py` — pass tenant_id to all agent constructors
- Modify: `llm.py` — prefix cache key with tenant_id

### Phase 5 — Vault Setup
- Modify: `link_engine_integration.py` — add tenant_id param to all public functions
- Modify: `link_engine/db/models.py` — engine factory accepts db_path
- Modify: `app.py` — `/interlink/*` routes pass tenant_id
- Modify: `config_loader.py` — add `get_link_engine_db_path(tenant_id)`

### Phase 6 — LAN Hosting
- Modify: `.env` — add per-tenant key variables
- Create: `start_server.bat`

---

## Phase 1 — Rename "Canvas Homes" → "AllDoors"

> Lowest risk. Do this first so every file touched after never says "Canvas Homes".

### Task 1.1 — Python source files

**Files:**
- Modify: `app.py:94`, `auth.py:2,60`, `agents/lead_writer.py:187`, `agents/brand_auditor.py:123`, `agents/competitor_spy.py:30`, `agents/faq_architect.py:12`, `agents/research_prompt_generator.py:47`, `agents/trend_scout.py:1080`

- [ ] **Step 1: Grep first to confirm all hit locations**

```powershell
Select-String -Path "app.py","auth.py","agents\*.py" -Pattern "Canvas Homes" | Select-Object Filename, LineNumber, Line
```

- [ ] **Step 2: Edit `app.py:94`**

```python
# Before:
app = FastAPI(title="Canvas Homes Pipeline")
# After:
app = FastAPI(title="AllDoors Pipeline")
```

- [ ] **Step 3: Edit `auth.py` — docstring line 2 and admin email line 60**

Line 2: `auth.py — minimal multi-user auth for Canvas Homes.` → `auth.py — minimal multi-user auth for AllDoors.`

Line 60: `"email": "shreyas@canvas-homes.com"` → `"email": "shreyas@alldoors.in"`

- [ ] **Step 4: In each agent file, change "Canvas Homes" to "AllDoors" in the system prompt string only**

- `agents/lead_writer.py:187` — `"Write a complete article for Canvas Homes"` → `"...for AllDoors"`
- `agents/brand_auditor.py:123` — `"brand guardian for Canvas Homes"` → `"...for AllDoors"`
- `agents/competitor_spy.py:30` — `"intelligence analyst for Canvas Homes"` → `"...for AllDoors"`
- `agents/faq_architect.py:12` — `"AEO specialist for Canvas Homes"` → `"...for AllDoors"`
- `agents/research_prompt_generator.py:47` — `"research strategist for Canvas Homes"` → `"...for AllDoors"`
- `agents/trend_scout.py:1080` — `"trend analyst for Canvas Homes"` → `"...for AllDoors"`

- [ ] **Step 5: Commit**

```bash
git add app.py auth.py agents/lead_writer.py agents/brand_auditor.py agents/competitor_spy.py agents/faq_architect.py agents/research_prompt_generator.py agents/trend_scout.py
git commit -m "rebrand: Canvas Homes → AllDoors in Python source"
```

---

### Task 1.2 — Templates, prompts, config

**Files:**
- Modify: `templates/output_viewer.html:249`, `templates/about.html:13`, `prompts/brand_voice.md:1`, `config.yaml:18,28`

- [ ] **Step 1: Grep templates and prompts**

```powershell
Select-String -Path "templates\*.html","prompts\*.md" -Pattern "Canvas Homes|canvas-homes|canvashomes" | Select-Object Filename, LineNumber, Line
```

- [ ] **Step 2: Edit `templates/output_viewer.html:249`**

```html
<!-- Before: -->
<a href="https://canvashomes-e5979.uc.r.appspot.com/" target="_blank" class="cms-open-btn">🌐 Open Canvas Homes CMS ↗</a>
<!-- After: -->
<a href="#" target="_blank" class="cms-open-btn">🌐 Open AllDoors CMS ↗</a>
```

- [ ] **Step 3: Edit `templates/about.html:13`**

Replace "Canvas Homes is a one-person operation..." with "AllDoors is a Bangalore-focused real estate platform..."

- [ ] **Step 4: Edit `prompts/brand_voice.md:1`**

```markdown
# AllDoors — Brand Voice Guide
```

- [ ] **Step 5: Edit `config.yaml` paths and queue**

```yaml
# Before:
paths:
  database: "data/canvas.db"
redis:
  queue_name: "canvas_pipeline"

# After:
paths:
  database: "data/alldoors.db"
redis:
  queue_name: "alldoors_pipeline"   # Note: Redis is dead config — no Python implementation
```

- [ ] **Step 6: Rename the database file on disk**

```powershell
Rename-Item data\canvas.db data\alldoors.db
```

Do the same for any WAL/SHM sidecar files:

```powershell
if (Test-Path data\canvas.db-wal) { Rename-Item data\canvas.db-wal data\alldoors.db-wal }
if (Test-Path data\canvas.db-shm) { Rename-Item data\canvas.db-shm data\alldoors.db-shm }
```

- [ ] **Step 7: Commit**

```bash
git add templates/output_viewer.html templates/about.html prompts/brand_voice.md config.yaml
git commit -m "rebrand: Canvas Homes → AllDoors in templates, prompts, config"
```

---

## Phase 2 — Per-Tenant Config + Auth + Middleware

### Task 2.1 — Extend config.yaml with tenants block

**Files:** Modify `config.yaml` — append at the end

- [ ] **Step 1: Add tenants section**

```yaml
# ─── TENANTS ─────────────────────────────────────────────────────────
tenants:

  alldoors:
    display_name: "AllDoors"
    city: "Bangalore"
    base_url: "https://alldoors.in/blogs/"
    link_engine_db: "data/link_engine.db"
    brand_voice_file: "prompts/brand_voice_alldoors.md"
    anthropic_api_key: ${ALLDOORS_ANTHROPIC_API_KEY}
    serpapi_api_key: ${ALLDOORS_SERPAPI_API_KEY}
    content_domain: "real_estate"
    competitors:
      - magicbricks.com
      - nobroker.in
      - housing.com
      - 99acres.com
      - commonfloor.com

  vault_proptech:
    display_name: "Vault Proptech"
    city: "Bangalore"
    base_url: "https://www.vaultproptech.com/blogs/"
    link_engine_db: "data/link_engine_vault.db"
    brand_voice_file: "prompts/brand_voice_vault.md"
    anthropic_api_key: ${VAULT_ANTHROPIC_API_KEY}
    serpapi_api_key: ${VAULT_SERPAPI_API_KEY}
    content_domain: "legal_services"
    competitors:
      - landlordlegal.in
      - vaastu.com
      - squareyards.com
```

> `content_domain` is a string the Trend Scout reads to decide which category set to use — `"real_estate"` for AllDoors (existing behaviour), `"legal_services"` for Vault (new categories in Phase 4).

- [ ] **Step 2: Commit**

```bash
git add config.yaml
git commit -m "config: add per-tenant block for alldoors and vault_proptech"
```

---

### Task 2.2 — Update config_loader.py

**Files:** Modify `config_loader.py`

- [ ] **Step 1: Replace `get_anthropic_key()` and `get_serpapi_key()` with tenant-aware versions, add new accessors**

The existing `get_anthropic_key()` (line 39) and `get_serpapi_key()` (line 46) take no arguments. Replace them with versions that accept an optional `tenant_id` and fall back to the global key. This keeps all existing call sites working without changes.

```python
def get_tenant_config(tenant_id: str) -> dict:
    tenants = cfg.get("tenants", {})
    if tenant_id not in tenants:
        raise RuntimeError(f"Unknown tenant '{tenant_id}'. Valid: {list(tenants.keys())}")
    return tenants[tenant_id]


def get_anthropic_key(tenant_id: str | None = None) -> str:
    if tenant_id:
        key = get_tenant_config(tenant_id).get("anthropic_api_key", "")
        if key:
            return key
    key = cfg["anthropic"]["api_key"]
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY missing — check .env")
    return key


def get_serpapi_key(tenant_id: str | None = None) -> str:
    if tenant_id:
        key = get_tenant_config(tenant_id).get("serpapi_api_key", "")
        if key:
            return key
    key = cfg["serpapi"]["api_key"]
    if not key:
        raise RuntimeError("SERPAPI_API_KEY missing — check .env")
    return key


def get_brand_voice_path(tenant_id: str) -> str:
    return get_tenant_config(tenant_id)["brand_voice_file"]


def get_base_url(tenant_id: str) -> str:
    return get_tenant_config(tenant_id)["base_url"]


def get_link_engine_db_path(tenant_id: str) -> str:
    return get_tenant_config(tenant_id)["link_engine_db"]


def get_tenant_display_name(tenant_id: str) -> str:
    return get_tenant_config(tenant_id)["display_name"]


def get_content_domain(tenant_id: str) -> str:
    """Returns 'real_estate' or 'legal_services' — drives Trend Scout category selection."""
    return get_tenant_config(tenant_id).get("content_domain", "real_estate")


def get_competitors(tenant_id: str) -> list[str]:
    return get_tenant_config(tenant_id).get("competitors", [])


def list_tenants() -> list[str]:
    return list(cfg.get("tenants", {}).keys())
```

- [ ] **Step 2: Verify no duplicate function definitions**

```powershell
Select-String -Path "config_loader.py" -Pattern "^def " | Select-Object LineNumber, Line
```

Expected: one entry each for `get_anthropic_key`, `get_serpapi_key`.

- [ ] **Step 3: Commit**

```bash
git add config_loader.py
git commit -m "config_loader: add tenant-aware accessors, update key functions to accept tenant_id"
```

---

### Task 2.3 — Rebuild USERS dict in auth.py

**Files:** Modify `auth.py:55-86`

- [ ] **Step 1: Replace the USERS dict**

```python
USERS: dict[str, dict] = {
    "shreyas": {
        "password": "SET_BEFORE_SHARING",
        "name": "Shreyas",
        "role": "admin",
        "email": "shreyas@alldoors.in",
        "tenants": ["alldoors", "vault_proptech"],
    },
    "prachi": {
        "password": "SET_BEFORE_SHARING",
        "name": "Prachi Sharma",
        "role": "operator",
        "email": "prachi@alldoors.in",
        "tenants": ["alldoors"],
    },
    "meenakshi": {
        "password": "SET_BEFORE_SHARING",
        "name": "Meenakshi",
        "role": "operator",
        "email": "meenakshi@vaultproptech.com",
        "tenants": ["vault_proptech"],
    },
}
```

> Set real passwords before sharing access. The `hmac.compare_digest` check already in `auth.py` is constant-time and safe for an internal LAN tool.

- [ ] **Step 2: Add tenant helpers after USERS dict**

```python
def get_user_tenants(username: str) -> list[str]:
    return USERS.get(username, {}).get("tenants", [])


def can_access_tenant(username: str, tenant_id: str) -> bool:
    return tenant_id in get_user_tenants(username)


def default_tenant(username: str) -> str:
    tenants = get_user_tenants(username)
    if not tenants:
        raise RuntimeError(f"User '{username}' has no assigned tenants")
    return tenants[0]
```

- [ ] **Step 3: Verify `require_admin` still works**

Read the `require_admin` function in `auth.py`. It checks `user["role"] == "admin"`. The new dict still has `role: "admin"` for shreyas — no change needed.

- [ ] **Step 4: Commit**

```bash
git add auth.py
git commit -m "auth: rebuild USERS for Shreyas/Prachi/Meenakshi with tenant field"
```

---

### Task 2.4 — Add TenantMiddleware and tenant switcher to app.py

**Files:** Modify `app.py`

- [ ] **Step 1: Add TenantMiddleware class (add after AuthRedirectMiddleware class)**

```python
class TenantMiddleware(BaseHTTPMiddleware):
    """
    Sets request.state.tenant_id from the active_tenant cookie.
    Falls back to the user's default tenant. Falls back to 'alldoors'
    for unauthenticated routes so they don't crash.
    """
    async def dispatch(self, request: StarletteRequest, call_next):
        from auth import current_user, can_access_tenant, default_tenant as _default_tenant
        from config_loader import get_tenant_display_name

        user = current_user(request)   # sync — adjust to await if your version is async
        if user:
            username = user.get("username", "")
            active = request.cookies.get("active_tenant", "")
            if active and can_access_tenant(username, active):
                tenant_id = active
            else:
                tenant_id = _default_tenant(username)
        else:
            tenant_id = "alldoors"

        request.state.tenant_id = tenant_id
        try:
            request.state.tenant_display_name = get_tenant_display_name(tenant_id)
        except Exception:
            request.state.tenant_display_name = tenant_id

        return await call_next(request)
```

- [ ] **Step 2: Register TenantMiddleware (add AFTER the existing `app.add_middleware(AuthRedirectMiddleware)` line)**

```python
app.add_middleware(TenantMiddleware)
```

Starlette runs middlewares in reverse registration order, so TenantMiddleware runs first (reads tenant from cookie), then AuthRedirectMiddleware handles 401s.

- [ ] **Step 3: Update login POST handler to set active_tenant cookie**

Find the POST `/login` handler. After the existing session cookie is set on the response, add:

```python
from auth import default_tenant as _default_tenant
response.set_cookie("active_tenant", _default_tenant(username), httponly=True)
```

- [ ] **Step 4: Add `/switch-tenant` route (admin only)**

```python
@app.get("/switch-tenant")
async def switch_tenant(
    request: Request,
    tenant: str,
    user=Depends(require_admin),
):
    from config_loader import list_tenants
    if tenant not in list_tenants():
        raise HTTPException(status_code=400, detail="Unknown tenant")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie("active_tenant", tenant, httponly=True)
    return response
```

- [ ] **Step 5: Add `_template_ctx` helper to centralise template variables**

```python
def _template_ctx(request: Request, **extra) -> dict:
    """Inject tenant context into every template render."""
    from auth import get_user_tenants
    from config_loader import get_tenant_display_name, list_tenants
    user = getattr(request.state, "user", None)
    username = user.get("username", "") if user else ""
    user_tenants = get_user_tenants(username)
    return {
        "request": request,
        "tenant_id": getattr(request.state, "tenant_id", "alldoors"),
        "tenant_display_name": getattr(request.state, "tenant_display_name", "AllDoors"),
        "available_tenants": [
            {"id": t, "name": get_tenant_display_name(t)} for t in user_tenants
        ],
        **extra,
    }
```

Gradually replace `{"request": request, ...}` in route handlers with `_template_ctx(request, ...)`.

- [ ] **Step 6: Commit**

```bash
git add app.py
git commit -m "app: add TenantMiddleware, tenant switcher route, _template_ctx helper"
```

---

### Task 2.5 — Add tenant badge + admin switcher to header template

**Files:** Modify `templates/_header.html`

- [ ] **Step 1: Add tenant badge to the navigation bar (visible to all users)**

Find the nav bar section in `_header.html`. Add before the user menu:

```html
<span class="tenant-badge" style="background:#1a3c5e;color:#fff;padding:3px 10px;border-radius:4px;font-size:0.8em;font-weight:600;letter-spacing:0.5px;">
  {{ tenant_display_name }}
</span>
```

- [ ] **Step 2: Add tenant switcher (visible to admin only)**

```html
{% if user and user.role == "admin" %}
<form method="GET" action="/switch-tenant" style="display:inline">
  <select name="tenant" onchange="this.form.submit()" style="font-size:0.8em;padding:2px 6px;border-radius:4px;">
    {% for t in available_tenants %}
    <option value="{{ t.id }}" {% if t.id == tenant_id %}selected{% endif %}>{{ t.name }}</option>
    {% endfor %}
  </select>
</form>
{% endif %}
```

- [ ] **Step 3: Commit**

```bash
git add templates/_header.html
git commit -m "ui: add tenant badge and admin tenant switcher to header"
```

---

## Phase 3 — Database Multi-Tenancy

### Task 3.1 — Migrate main pipeline database

**Files:**
- Create: `migrations/001_add_tenant_id.py`
- Modify: `db/sqlite_ops.py`

- [ ] **Step 1: Create migration script**

Create `migrations/001_add_tenant_id.py`:

```python
"""
Migration 001 — backfill tenant_id='alldoors' on all tables in data/alldoors.db.
Run once: python migrations/001_add_tenant_id.py
"""
import sqlite3
from pathlib import Path

DB = Path("data/alldoors.db")

TABLES = [
    "sources", "facts", "clusters", "articles", "topic_queue",
    "agent_runs", "verification_queue", "fact_citations",
]

def run():
    if not DB.exists():
        print(f"Database not found at {DB} — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    for table in TABLES:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if "tenant_id" in cols:
            print(f"  {table}: tenant_id already present, skipping")
            continue
        conn.execute(f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'alldoors'")
        print(f"  {table}: added tenant_id, backfilled 'alldoors'")
    conn.commit()
    conn.close()
    print("Migration 001 complete.")

if __name__ == "__main__":
    run()
```

- [ ] **Step 2: Run migration**

```powershell
python migrations/001_add_tenant_id.py
```

Expected output lists each table with "added" or "already present".

- [ ] **Step 3: Update `init_db()` in `db/sqlite_ops.py` to include `tenant_id` in all CREATE TABLE statements**

For every `CREATE TABLE IF NOT EXISTS` block, add:
```sql
tenant_id TEXT NOT NULL DEFAULT 'alldoors',
```

This ensures new tables created from scratch (e.g. in tests or a fresh Vault install) include the column.

- [ ] **Step 4: Add `tenant_id` param to all public query functions**

Pattern — apply to `list_topic_queue`, `get_articles_by_cluster`, `get_clusters`, `enqueue_topic`, and every other function that reads/writes to a tenanted table:

```python
# Before:
def list_topic_queue():
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM topic_queue ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]

# After:
def list_topic_queue(tenant_id: str = "alldoors"):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM topic_queue WHERE tenant_id = ? ORDER BY created_at DESC",
            (tenant_id,)
        ).fetchall()
    return [dict(r) for r in rows]
```

For INSERT functions, add `tenant_id` to the column list and bind it:
```python
conn.execute(
    "INSERT INTO topic_queue (id, topic, tenant_id, ...) VALUES (?, ?, ?, ...)",
    (new_id, topic, tenant_id, ...)
)
```

- [ ] **Step 5: Update all call sites in `app.py`**

For every route that calls an `sqlite_ops` function, add:
```python
tenant_id = request.state.tenant_id
rows = list_topic_queue(tenant_id=tenant_id)
```

- [ ] **Step 6: Commit**

```bash
git add migrations/001_add_tenant_id.py db/sqlite_ops.py app.py
git commit -m "db: add tenant_id to main db schema, queries, and route call sites"
```

---

### Task 3.2 — Migrate link engine database

**Files:**
- Modify: `link_engine/db/models.py`
- Create: `link_engine/db/migrate_tenant.py`

- [ ] **Step 1: Add `tenant_id` column to `Article` model and fix uniqueness constraint**

In `Article` class:
```python
# Add this column:
tenant_id = Column(String, nullable=False, default="alldoors")

# Remove unique=True from slug:
slug = Column(String, nullable=False)   # was: unique=True

# Add table-level constraint (after column definitions):
__table_args__ = (
    UniqueConstraint("tenant_id", "slug", name="uq_tenant_slug"),
)
```

- [ ] **Step 2: Add `tenant_id` to `Run` and `Error` models**

```python
# In Run class:
tenant_id = Column(String, nullable=False, default="alldoors")

# In Error class:
tenant_id = Column(String, nullable=False, default="alldoors")
```

- [ ] **Step 3: Make the SQLAlchemy engine factory accept a db_path**

Find where the SQLAlchemy engine is created (likely in `link_engine/db/models.py` or a `db.py` helper). Change from a module-level global to a function:

```python
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

def get_engine(db_path: str):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    return engine

def get_session(db_path: str):
    engine = get_engine(db_path)
    Session = sessionmaker(bind=engine)
    return Session()
```

- [ ] **Step 4: Create backfill migration**

Create `link_engine/db/migrate_tenant.py`:

```python
"""
Backfill tenant_id='alldoors' in data/link_engine.db.
Run once: python link_engine/db/migrate_tenant.py
"""
import sqlite3
from pathlib import Path

DB = Path("data/link_engine.db")

def run():
    if not DB.exists():
        print(f"{DB} not found — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    for table in ["articles", "runs", "errors"]:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if "tenant_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'alldoors'")
            print(f"  {table}: added tenant_id")
        else:
            print(f"  {table}: already has tenant_id")
    conn.commit()
    conn.close()
    print("Link engine migration complete.")

if __name__ == "__main__":
    run()
```

- [ ] **Step 5: Run migration**

```powershell
python link_engine/db/migrate_tenant.py
```

- [ ] **Step 6: Commit**

```bash
git add link_engine/db/models.py link_engine/db/migrate_tenant.py
git commit -m "link_engine: add tenant_id to Article/Run/Error, db_path-aware engine factory"
```

---

## Phase 4 — Agent & Prompt Layer

### Task 4.1 — Create brand voice files

**Files:**
- Create: `prompts/brand_voice_alldoors.md`
- Create: `prompts/brand_voice_vault.md`

- [ ] **Step 1: Copy current brand_voice.md → brand_voice_alldoors.md**

```powershell
Copy-Item prompts\brand_voice.md prompts\brand_voice_alldoors.md
```

The heading on line 1 already says "AllDoors" after Phase 1. Verify:
```powershell
Get-Content prompts\brand_voice_alldoors.md -TotalCount 1
```

- [ ] **Step 2: Create `prompts/brand_voice_vault.md`**

Vault Proptech is a **legal services company** — their content is educational and how-to. Tone is authoritative but plain-language. No property listings, no market trends.

```markdown
# Vault Proptech — Brand Voice Guide

## CRITICAL FORMATTING RULES (zero tolerance)
- **NEVER use em-dashes (—) or en-dashes (–).** Use commas, full stops, or semicolons.
- **British Indian English only.** Use "locality" not "neighborhood"; "flat" not "apartment";
  "lakh"/"crore" not "millions"; "favourable" not "favorable"; "authorised" not "authorized".
- **Current year is {CURRENT_YEAR}.** Never name 2024 as recent. Say "last year" or "this year".
- **Numbers**: Indian conventions: ₹1,50,000 not ₹150,000. Use "lakh" and "crore" not millions.

---
## Who We Are

Vault Proptech is a Bangalore-based legal services platform that helps property buyers, sellers,
and owners navigate Karnataka's property documentation system — ekhata, bkhata, khata
transfers, encumbrance certificates, BBMP and BDA approvals, and everything in between.

We demystify the legal layer of property ownership so ordinary people can handle it
themselves or know exactly what to ask their lawyer.

---
## Core Voice Attributes

### 1. EDUCATIONAL (Plain-Language Authority)

We explain government processes in simple steps. Every article should leave the reader
knowing exactly what to do next.

**DO:** "Step 1: Visit the BBMP ward office with your sale deed and Aadhaar. Step 2: Submit Form X..."
**DON'T:** "Consult a legal expert for this process."

### 2. PRECISE (Document Names Matter)

Use the correct official names for every document and form. Never paraphrase government
terminology — readers will use these exact names at the counter.

**DO:** "An ekhata (also called Form 9) is the BBMP's record of property ownership."
**DON'T:** "A document showing you own the property."

### 3. REASSURING (Not Intimidating)

Government processes feel scary to most people. Our job is to make them feel manageable.
Short steps, clear checklists, plain language.

### 4. BANGALORE-NATIVE

Reference the actual offices, wards, helpline numbers, and online portals that exist in
Bangalore today. Never use generic national references when a Karnataka-specific one exists.

**DO:** "Visit kaveri.karnataka.gov.in to download your EC."
**DON'T:** "Visit the registration portal."

---
## Tone Mix
- 70% Educational — step-by-step guides, checklists, document explanations
- 20% Informative — what the rule is, what the law says, what the BBMP requires
- 10% Reassuring — "this is simpler than it sounds", "most people complete this in one visit"

---
## Content Focus Areas
- ekhata (Form 9) — what it is, how to apply, how to transfer, A vs B register
- bkhata — what it means, risks, conversion process
- Khata transfer after sale or inheritance
- Encumbrance Certificate (EC) — how to get it, how to read it
- BBMP property tax — calculation, payment, dispute
- Sale deed — what to check before signing
- RERA registration — what it means for buyers
- BDA allotment — process and documents
- Occupancy Certificate (OC) — why it matters, how to get it
- Power of Attorney (PoA) — when to use, risks

---
## What to Avoid
- Never describe market prices or investment returns — that is AllDoors territory
- Never say "best area", "hot locality", "investment opportunity"
- Never name competitors
- No exclamation marks in explanatory content
- Never say "it depends" without immediately explaining what it depends on
```

- [ ] **Step 3: Commit**

```bash
git add prompts/brand_voice_alldoors.md prompts/brand_voice_vault.md
git commit -m "prompts: create per-tenant brand voice files (alldoors copy, vault legal services)"
```

---

### Task 4.2 — Thread tenant_id through AgentBase

**Files:** Modify `agents/base.py`

- [ ] **Step 1: Add tenant_id to `AgentBase.__init__`**

Find the `__init__` signature in `AgentBase`. Add `tenant_id: str = "alldoors"` as a parameter.

In the body, add:

```python
self.tenant_id = tenant_id
from config_loader import (
    get_brand_voice_path, get_tenant_display_name,
    get_anthropic_key, get_competitors, get_content_domain
)
self.company_name = get_tenant_display_name(tenant_id)
self.brand_voice = open(get_brand_voice_path(tenant_id), encoding="utf-8").read()
self.competitors = get_competitors(tenant_id)
self.content_domain = get_content_domain(tenant_id)
self.anthropic_key = get_anthropic_key(tenant_id)
```

- [ ] **Step 2: Update any LLM call sites in `base.py` that call `get_anthropic_key()` without a tenant**

Search for `get_anthropic_key()` in `agents/base.py`. Replace with `self.anthropic_key` (already set above).

- [ ] **Step 3: Commit**

```bash
git add agents/base.py
git commit -m "agents: add tenant_id to AgentBase, load brand voice and company name per tenant"
```

---

### Task 4.3 — Update individual agents to use self.brand_voice / self.company_name

**Files:** Modify `agents/lead_writer.py`, `agents/brand_auditor.py`, `agents/competitor_spy.py`, `agents/faq_architect.py`, `agents/research_prompt_generator.py`

- [ ] **Step 1: `agents/lead_writer.py`**

Find (around line 167):
```python
brand_voice = open("prompts/brand_voice.md", encoding="utf-8").read()
system = f"{writer_prompt}\n\n---\n\n{brand_voice}"
```
Replace with:
```python
system = f"{writer_prompt}\n\n---\n\n{self.brand_voice}"
```

Find (around line 187):
```python
f"""Write a complete article for AllDoors in British Indian English.
```
Replace with:
```python
f"""Write a complete article for {self.company_name} in British Indian English.
```

- [ ] **Step 2: `agents/brand_auditor.py`**

Find:
```python
brand_voice = open("prompts/brand_voice.md", encoding="utf-8").read()
```
Replace with `brand_voice = self.brand_voice`

Change `SYSTEM_PROMPT = """You are the brand guardian for AllDoors...` to use `self.company_name`:

```python
# Make it an instance method instead of a module-level constant:
def _build_system_prompt(self):
    return f"""You are the brand guardian for {self.company_name}..."""
```

Update the call site that references `SYSTEM_PROMPT` to call `self._build_system_prompt()`.

- [ ] **Step 3: `agents/competitor_spy.py`**

Find the hardcoded competitors list (around line 30). Replace with:

```python
competitors_bullet = "\n".join(f"- {c}" for c in self.competitors)
# Inject into the system prompt using an f-string or .replace()
```

- [ ] **Step 4: `agents/faq_architect.py` and `agents/research_prompt_generator.py`**

Same pattern — replace hardcoded "AllDoors" with `self.company_name` in every system prompt string.

- [ ] **Step 5: Update `llm.py` cache key to include tenant_id**

Find the cache key construction in `llm.py` (around line 46). Prepend `tenant_id`:

```python
# Before:
cache_key = hashlib.md5(f"{model}:{prompt}".encode()).hexdigest()
# After:
cache_key = hashlib.md5(f"{tenant_id}:{model}:{prompt}".encode()).hexdigest()
```

The `tenant_id` must come from a parameter added to the LLM call function signature. Trace `call_llm_json` to understand its call chain and add it.

- [ ] **Step 6: Commit**

```bash
git add agents/lead_writer.py agents/brand_auditor.py agents/competitor_spy.py agents/faq_architect.py agents/research_prompt_generator.py llm.py
git commit -m "agents: use self.brand_voice and self.company_name; cache key includes tenant_id"
```

---

### Task 4.4 — Add Vault topic categories to Trend Scout (additive only)

> This is the key change for Vault's legal services domain. We ADD new constants and a new branch in `classify_topic`. Nothing existing is removed or modified.

**Files:** Modify `agents/trend_scout.py`

- [ ] **Step 1: Add Vault legal constants after `LOCALITY_NEIGHBORS` (around line 271)**

Add this block to `agents/trend_scout.py`:

```python
# ─────────────────────────────────────────────────────────
# VAULT PROPTECH — LEGAL SERVICES TOPIC CATEGORIES
# (additive — does not change real-estate categories above)
# ─────────────────────────────────────────────────────────

VAULT_LEGAL_TOPICS = {
    "property_document": {
        "signals": [
            "ekhata", "e-khata", "form 9", "bkhata", "b-khata", "b register",
            "a register", "khata transfer", "khata extract", "khata certificate",
            "encumbrance certificate", "ec", "sale deed", "gift deed",
            "partition deed", "settlement deed", "release deed", "relinquishment deed",
            "mutation", "patta", "phani", "rtc extract", "revenue records",
            "title deed", "title search", "title verification", "title certificate",
            "original documents", "link documents",
            "occupancy certificate", "oc", "completion certificate",
            "plan approval", "building plan", "commencement certificate",
            "possession certificate", "allotment letter",
        ],
        "description": "Property ownership and title documents",
    },
    "govt_office_process": {
        "signals": [
            "bbmp", "bda", "bmrda", "revenue department", "sub-registrar office",
            "kaveri online", "kaveri2", "bhoomi", "dishaank",
            "ward office", "aro office", "tahsildar",
            "property tax", "bbmp tax", "betterment charges",
            "khata registration", "khata bifurcation", "khata amalgamation",
            "layout approval", "dcrp", "zoning", "conversion order",
            "noc", "no objection certificate", "agriculture to residential",
            "section 109", "section 79a", "section 79b",
        ],
        "description": "Government offices, portals, and administrative processes",
    },
    "legal_how_to": {
        "signals": [
            "how to apply", "how to get", "how to transfer", "how to check",
            "how to download", "how to register", "how to pay",
            "documents required", "documents needed", "checklist",
            "step by step", "process", "procedure", "guide",
            "online apply", "offline apply", "self apply",
            "fees", "charges", "stamp duty", "registration charges",
            "timeline", "how long", "days required", "processing time",
        ],
        "description": "How-to guides for property legal processes",
    },
    "legal_risk": {
        "signals": [
            "bkhata risk", "illegal layout", "unapproved layout", "unauthorized",
            "encroachment", "dispute", "court case", "legal notice",
            "forged documents", "fake documents", "fraud",
            "benami", "benamidars", "undisclosed ownership",
            "loan against property", "mortgage risk",
            "power of attorney misuse", "poa risks",
        ],
        "description": "Legal risks and red flags in property transactions",
    },
}

# VAULT_BANGALORE_SPECIFIC_SCHEMES — government schemes and programmes
VAULT_BANGALORE_SCHEMES = [
    "PMAY", "Pradhan Mantri Awas Yojana",
    "BDA sites allotment", "BDA flats",
    "BBMP regularisation scheme", "akrama sakrama",
    "revenue site regularisation",
    "Karnataka housing board", "KHB",
    "slum clearance board", "KSCB",
    "Gruha Jyoti", "Gruha Lakshmi",
]
```

- [ ] **Step 2: Add `classify_topic_vault` function after the existing `classify_topic` function**

```python
def classify_topic_vault(topic: str) -> dict:
    """
    Classify a topic using Vault Proptech's legal-services category set.
    Called instead of classify_topic() when content_domain == 'legal_services'.
    """
    topic_lower = topic.lower().strip()
    matches = []

    # Check scheme names
    for scheme in VAULT_BANGALORE_SCHEMES:
        if scheme.lower() in topic_lower:
            if "govt_scheme" not in matches:
                matches.append("govt_scheme")

    # Check legal categories
    for category, config in VAULT_LEGAL_TOPICS.items():
        for signal in config.get("signals", []):
            if signal in topic_lower:
                if category not in matches:
                    matches.append(category)
                break

    # Also check the standard legal and process categories
    for category in ("legal", "process"):
        cfg_cat = TOPIC_CATEGORIES.get(category, {})
        for signal in cfg_cat.get("signals", []):
            if signal in topic_lower:
                if category not in matches:
                    matches.append(category)
                break

    if not matches:
        matches.append("legal_how_to")  # default for Vault

    return {
        "categories": matches,
        "primary_category": matches[0],
        "detected_localities": [],
        "detected_builders": [],
        "is_locality": False,
        "is_builder": False,
        "is_cross_cutting": len(matches) > 1,
    }
```

- [ ] **Step 3: Add `_generate_queries_vault_legal` function**

This generates search queries for Vault's legal topics. Add after `_generate_queries_builder`:

```python
def _generate_queries_vault_legal(topic: str, classification: dict) -> dict:
    """Generate SERP queries for a Vault Proptech legal topic."""
    bangalore_context = "Bangalore" if "bangalore" not in topic.lower() else ""
    suffix = f" {bangalore_context}".strip()
    
    queries = {
        "core": [
            f"{topic}{suffix}",
            f"what is {topic}",
            f"{topic} meaning in Kannada",
            f"{topic} Karnataka",
        ],
        "how_to": [
            f"how to apply for {topic}{suffix}",
            f"how to get {topic} online",
            f"{topic} documents required",
            f"{topic} process step by step",
            f"{topic} registration process",
        ],
        "official_portals": [
            f"{topic} kaveri online",
            f"{topic} bhoomi portal",
            f"{topic} bbmp online",
            f"{topic} BBMP ward office",
        ],
        "fees_timeline": [
            f"{topic} fees charges",
            f"{topic} stamp duty",
            f"how long does {topic} take",
            f"{topic} processing time BBMP",
        ],
        "risks_faqs": [
            f"{topic} problems issues",
            f"can i sell without {topic}",
            f"{topic} required for home loan",
            f"difference between {topic} and",
        ],
    }
    return queries


def _generate_queries_vault_scheme(topic: str) -> dict:
    """Generate SERP queries for a government scheme."""
    queries = {
        "core": [
            f"{topic} Bangalore",
            f"{topic} Karnataka",
            f"{topic} eligibility",
            f"{topic} how to apply",
        ],
        "process": [
            f"{topic} documents required",
            f"{topic} application form",
            f"{topic} status check",
            f"{topic} online apply",
        ],
        "faq": [
            f"{topic} who can apply",
            f"{topic} income limit",
            f"{topic} benefits",
            f"{topic} deadline 2026",
        ],
    }
    return queries
```

- [ ] **Step 4: Update `scout_trends()` entry point to route by content_domain**

Find the main `scout_trends()` function (or `run()` / entry point). At the top, add the routing logic:

```python
def scout_trends(topic: str, tenant_id: str = "alldoors", **kwargs):
    from config_loader import get_content_domain, get_serpapi_key
    
    content_domain = get_content_domain(tenant_id)
    serpapi_key = get_serpapi_key(tenant_id)
    
    if content_domain == "legal_services":
        classification = classify_topic_vault(topic)
        if "govt_scheme" in classification["categories"]:
            queries_by_group = _generate_queries_vault_scheme(topic)
        else:
            queries_by_group = _generate_queries_vault_legal(topic, classification)
    else:
        # Existing AllDoors real-estate path — unchanged
        classification = classify_topic(topic)
        queries_by_group = _generate_queries(topic, classification)  # existing function
    
    # ... rest of the function continues unchanged
```

> **Important:** Do not modify the existing `classify_topic()`, `_generate_queries()`, or any of the BANGALORE_LOCALITIES / BANGALORE_BUILDERS constants. Only add new code.

- [ ] **Step 5: Update `SERPAPI_KEY` module-level line (line 30) to accept tenant_id**

Line 30 is:
```python
SERPAPI_KEY = get_serpapi_key()
```

This is a module-level assignment that runs at import time with no tenant. Since `get_serpapi_key()` now has a fallback, this still works. But inside `scout_trends()`, use the per-tenant key from step 4 (`serpapi_key = get_serpapi_key(tenant_id)`) instead of the module-level `SERPAPI_KEY` variable.

- [ ] **Step 6: Update `orchestrator.py` to pass tenant_id to agents**

Find every `AgentClass(...)` constructor call. Add `tenant_id=tenant_id`. The `tenant_id` should be threaded from `start_pipeline_run()`:

```python
# In start_pipeline_run():
def start_pipeline_run(topic: str, tenant_id: str = "alldoors", ...):
    ...
    trend = TrendScout(tenant_id=tenant_id)
    ...
```

- [ ] **Step 7: Commit**

```bash
git add agents/trend_scout.py orchestrator.py
git commit -m "trend_scout: add Vault legal topic categories and query generators (additive)"
```

---

## Phase 5 — Link Engine Multi-Tenancy

### Task 5.1 — Make link_engine_integration.py tenant-aware

**Files:** Modify `link_engine_integration.py`

- [ ] **Step 1: List all public functions**

```powershell
Select-String -Path "link_engine_integration.py" -Pattern "^def " | Select-Object LineNumber, Line
```

- [ ] **Step 2: Add `tenant_id: str = "alldoors"` to every public function**

For each function, add the parameter and get the db_path inside:

```python
from config_loader import get_link_engine_db_path

def get_snapshot(tenant_id: str = "alldoors"):
    db_path = get_link_engine_db_path(tenant_id)
    # use db_path when creating session/engine
    ...
```

- [ ] **Step 3: Update app.py `/interlink/*` routes to pass tenant_id**

```python
@app.get("/interlink")
async def interlink_page(request: Request, user=Depends(require_user)):
    tenant_id = request.state.tenant_id
    snapshot = interlink_snapshot(tenant_id=tenant_id)
    return templates.TemplateResponse("_interlink.html", _template_ctx(request, snapshot=snapshot))
```

Apply the same pattern to: `/interlink/approve`, `/interlink/reject`, `/interlink/inject`, `/interlink/ingest`, `/interlink/articles`, `/interlink/runs`.

- [ ] **Step 4: Verify Vault db auto-creates on first use**

In the `get_engine` function created in Task 3.2, confirm `Base.metadata.create_all(engine)` is called. The first time any Vault link engine function runs, `data/link_engine_vault.db` is created with the correct schema.

- [ ] **Step 5: Commit**

```bash
git add link_engine_integration.py app.py
git commit -m "link_engine: add tenant_id to all integration functions, route interlink routes through tenant"
```

---

## Phase 6 — LAN Hosting

### Task 6.1 — Environment variables for per-tenant keys

**Files:** Modify `.env`

- [ ] **Step 1: Add per-tenant key variables**

Open `.env` and add:

```bash
# Shared fallback keys (used if tenant-specific key is empty)
ANTHROPIC_API_KEY=sk-ant-...your-existing-key...
SERPAPI_API_KEY=...your-existing-key...

# AllDoors — Prachi's company
ALLDOORS_ANTHROPIC_API_KEY=sk-ant-...
ALLDOORS_SERPAPI_API_KEY=...

# Vault Proptech — Meenakshi's company
VAULT_ANTHROPIC_API_KEY=sk-ant-...
VAULT_SERPAPI_API_KEY=...

# Session security — change this to a random string
SESSION_SECRET=change-this-to-a-long-random-string
```

> `.env` is in `.gitignore`. Never commit it. Confirm: `git status` should not show `.env`.

---

### Task 6.2 — Windows startup script

**Files:** Create `start_server.bat`

- [ ] **Step 1: Create `start_server.bat`**

```bat
@echo off
echo ============================================
echo   AllDoors / Vault Pipeline Server
echo ============================================
echo.
echo Other machines can connect at:
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4 Address" ^| findstr /v "127.0.0.1"') do (
    echo   http://%%a:8000
)
echo.
echo Starting server...
cd /d "%~dp0"
call venv\Scripts\activate.bat
uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```

- [ ] **Step 2: Open port 8000 in Windows Firewall (run as Administrator)**

```powershell
New-NetFirewallRule -DisplayName "AllDoors Pipeline Port 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

- [ ] **Step 3: Find your machine's local IP**

```powershell
(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch "^127" -and $_.PrefixOrigin -eq "Dhcp" }).IPAddress
```

Share this IP with Prachi and Meenakshi. They type `http://<this-ip>:8000` in their browser.

- [ ] **Step 4: Test from a second machine on the same WiFi**

Navigate to `http://<your-ip>:8000`. The login page should appear.

- [ ] **Step 5: Commit**

```bash
git add start_server.bat
git commit -m "hosting: add Windows LAN startup script"
```

---

## Final Verification Checklist

Run through this after all phases are complete:

- [ ] **AllDoors (Prachi):** logs in, sees AllDoors label in header, runs Trend Scout with a Bangalore real-estate topic (e.g. "HSR Layout 2BHK"), confirms it uses AllDoors SERP key, sees only AllDoors clusters
- [ ] **Vault (Meenakshi):** logs in, sees Vault Proptech label in header, inputs a legal topic (e.g. "ekhata transfer"), Trend Scout produces legal how-to queries not real-estate ones, pipeline runs against Vault brand voice
- [ ] **Admin (Shreyas):** logs in, sees AllDoors by default, switches to Vault via dropdown, sees Vault data; switches back to AllDoors
- [ ] **API key isolation:** temporarily blank out `VAULT_ANTHROPIC_API_KEY` — Vault pipeline fails with a clear key error, AllDoors pipeline succeeds
- [ ] **No cross-tenant data bleed:** create a cluster as Prachi (AllDoors), log in as Meenakshi — she cannot see it
- [ ] **Link engine isolation:** ingest 2 articles as Meenakshi; confirm they appear in `data/link_engine_vault.db`, not `data/link_engine.db`
- [ ] **LAN access:** from Prachi's or Meenakshi's laptop, navigate to `http://<server-ip>:8000`, log in, confirm full pipeline works

---

## Decisions Already Made

| Item | Decision |
|---|---|
| AllDoors base URL | `https://alldoors.in/blogs/` |
| Vault base URL | `https://www.vaultproptech.com/blogs/` |
| Vault content domain | Legal services (ekhata, bkhata, government processes) |
| Vault focus geography | Bangalore |
| Trend Scout for Vault | Additive new categories — no existing code removed |
| Admin user | username `shreyas`, role `admin` |
| Redis | Dead config — not implemented anywhere, leave as-is |
| API keys | Each company gets separate Anthropic + SerpAPI keys |
| Link engine isolation | Separate SQLite files (link_engine.db vs link_engine_vault.db) |
| Hosting | LAN via uvicorn `0.0.0.0:8000`, Windows Firewall rule, `start_server.bat` |
