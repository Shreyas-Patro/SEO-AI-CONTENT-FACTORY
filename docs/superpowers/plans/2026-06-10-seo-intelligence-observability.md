# SEO Intelligence Observability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Surface all SEO Intelligence Engine data in the dashboard through 4 additive phases — intelligence page extensions, per-article targeting panels, post-cluster report, and post-article feedback report.

**Architecture:** All data already exists in pipeline state. Every change is a route tweak or new template — zero agent/pipeline code is modified. Phase 1 ships tonight; each subsequent phase is independently deployable and non-breaking.

**Tech Stack:** FastAPI + Jinja2 templates, Chart.js 4.4 (CDN, already loaded), SQLite via `db/sqlite_ops.py`, pipeline state via `load_agent_output(run_id, agent_name)`.

---

## File Map

**Phase 1 (tonight):**
- Modify: `app.py:852-867` — add `intel_brief` to `intelligence_view` route
- Modify: `app.py` — add `/admin/kp-setup` GET route and `/admin/kp-status` GET JSON route
- Modify: `templates/_intelligence.html` — append sections 09, 10, 11 and chart JS
- Create: `templates/_kp_setup.html` — KP credential setup guide with live status panel

**Phase 2:**
- Modify: `app.py:897-926` — add `seo_briefs` lookup to `articles_partial` route
- Modify: `templates/_articles.html` — add collapsible SEO targeting panel per article card

**Phase 3:**
- Modify: `app.py` — add `/runs/{run_id}/cluster-report` route (view + `?download=1`)
- Modify: `templates/_header.html` — add "Cluster Report →" button when `l2_done`
- Create: `templates/_cluster_report.html` — 4-section cluster intelligence report

**Phase 4:**
- Modify: `app.py` — add `/runs/{run_id}/articles/{article_id}/report` route; add `get_article` + `get_verifications_for_article` to imports
- Modify: `templates/_articles.html` — add "Report →" link next to "Edit" button per article
- Create: `templates/_article_report.html` — 5-section per-article feedback report

---

## PHASE 1 — Intelligence Page Extensions + KP Setup (~1 hour)

---

### Task 1 — Add `intel_brief` to the intelligence view route

**Files:**
- Modify: `app.py:852-867`

- [ ] **Step 1: Edit the `intelligence_view` route in `app.py`**

Find this block (lines 852–867):
```python
@app.get("/runs/{run_id}/intelligence", response_class=HTMLResponse)
async def intelligence_view(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    run = get_pipeline_run(run_id)
    intel = load_agent_output(run_id, "competitor_spy") or {}
    trend = load_agent_output(run_id, "trend_scout") or {}
    return templates.TemplateResponse(request, "_intelligence.html", _ctx(user, request=request,
        run_id=run_id,
        run=run,
        intel=intel,
        trend=trend,
        active_page="pipeline",
    ))
```

Replace it with:
```python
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
```

- [ ] **Step 2: Verify the server still starts**

```bash
uvicorn app:app --reload --port 8000
```

Expected: no import errors, server starts.

- [ ] **Step 3: Check the intelligence page loads for an existing run**

Navigate to `/runs/<any-run-id>/intelligence`. Expected: page loads without error. No new sections visible yet (template not updated). `intel_brief` will silently be `{}` for old runs.

---

### Task 2 — Add Section 09 (Snippet Sniper) to `_intelligence.html`

**Files:**
- Modify: `templates/_intelligence.html`

- [ ] **Step 1: Add the Snippet Sniper HTML section**

In `templates/_intelligence.html`, find the line:
```html
  {% endif %} {# end if intel.topic #}
```

Insert the following immediately before that closing tag:

```html
  {# ── 09. Snippet Sniper ──────────────────────────────────────────── #}
  {% if intel_brief and intel_brief.snippet_sniper %}
  <div class="intel-section">
    <h2><span class="section-num">09</span> Snippet Sniper — Takeover Targets</h2>
    <div class="card mb-4">
      <div class="chart-wrap" id="sniperChartWrap">
        <canvas id="chartSniper"></canvas>
      </div>
    </div>
    <div class="card" style="overflow-x:auto; padding:0;">
      <table class="serp-grid">
        <thead>
          <tr>
            <th style="min-width:200px;">Query</th>
            <th>Competitor</th>
            <th>Pos</th>
            <th>Snippet</th>
            <th>Score</th>
            <th>Format</th>
            <th style="min-width:220px;">Strategy</th>
          </tr>
        </thead>
        <tbody>
          {% for s in intel_brief.snippet_sniper %}
          <tr class="sniper-row" style="cursor:pointer;">
            <td class="fs-sm">{{ s.query }}</td>
            <td class="mono fs-sm">{{ s.current_owner_domain or '—' }}</td>
            <td class="pos-cell">
              {% if s.current_owner_position %}
                <span class="{% if s.current_owner_position <= 3 %}pos-1-3{% elif s.current_owner_position <= 6 %}pos-4-6{% else %}pos-7-10{% endif %}">
                  #{{ s.current_owner_position }}
                </span>
              {% else %}—{% endif %}
            </td>
            <td class="mono fs-sm">{{ s.snippet_length or 0 }} ch</td>
            <td>
              {% set sc = s.sniper_score or 0 %}
              <span class="pill {% if sc >= 70 %}pill-bad{% elif sc >= 40 %}pill-warn{% endif %}"
                    style="font-family:var(--font-mono); font-weight:700; min-width:36px; text-align:center;">
                {{ sc }}
              </span>
            </td>
            <td><span class="pill fs-sm">{{ s.recommended_format or '—' }}</span></td>
            <td class="fs-sm">
              <span class="strategy-short">{{ (s.takeover_strategy or '')[:80] }}{% if (s.takeover_strategy or '')|length > 80 %}… <span class="muted fs-sm">(click)</span>{% endif %}</span>
              {% if (s.takeover_strategy or '')|length > 80 %}
                <span class="strategy-full" style="display:none;">{{ s.takeover_strategy }}</span>
              {% endif %}
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
    {% if not intel_brief.snippet_sniper %}
      <div class="card mt-3 muted" style="text-align:center; padding: var(--s-6);">
        No featured snippets found for this topic — all queries are open.
      </div>
    {% endif %}
  </div>
  {% endif %}
```

- [ ] **Step 2: Add the Sniper chart JS to the existing `<script>` block**

Find this line near the bottom of `_intelligence.html`:
```javascript
(function() {
  const intel = {{ intel | tojson }};
```

Change it to:
```javascript
(function() {
  const intel = {{ intel | tojson }};
  const intelBrief = {{ (intel_brief or {}) | tojson }};
```

Then find the closing `})();` of that IIFE and add the following before it:

```javascript
  // ── Section 09: Snippet Sniper horizontal bar chart ─────────────────
  const sniperData = intelBrief.snippet_sniper || [];
  if (sniperData.length && document.getElementById('chartSniper')) {
    const wrap = document.getElementById('sniperChartWrap');
    wrap.style.height = Math.max(200, sniperData.length * 38) + 'px';
    const labels = sniperData.map(s => s.query.length > 45 ? s.query.slice(0, 42) + '…' : s.query);
    const scores = sniperData.map(s => s.sniper_score || 0);
    const bg = scores.map(sc => sc >= 70 ? 'rgba(255,80,80,0.7)' : sc >= 40 ? 'rgba(255,200,50,0.7)' : 'rgba(120,120,120,0.4)');
    const border = scores.map(sc => sc >= 70 ? '#ff5050' : sc >= 40 ? '#ffc832' : '#666');
    new Chart(document.getElementById('chartSniper').getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [{ label: 'Sniper Score', data: scores, backgroundColor: bg, borderColor: border, borderWidth: 2, borderRadius: 4 }]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: ctx => ' Score: ' + ctx.raw + '/100' } }
        },
        scales: {
          x: { beginAtZero: true, max: 100, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#888' } },
          y: { grid: { display: false }, ticks: { color: '#aaa', font: { size: 11 } } }
        }
      }
    });
  }

  // Row click toggle for strategy text
  document.querySelectorAll('.sniper-row').forEach(row => {
    row.addEventListener('click', () => {
      const full = row.querySelector('.strategy-full');
      const short = row.querySelector('.strategy-short');
      if (full) { full.style.display = full.style.display === 'none' ? 'block' : 'none'; }
      if (short) { short.style.display = short.style.display === 'none' ? 'inline' : 'none'; }
    });
  });
```

- [ ] **Step 3: Reload the intelligence page for a run that has `seo_intelligence_engine` output**

Expected: Section 09 appears with a horizontal bar chart and the sniper table. Clicking a row expands the strategy text. If the run predates the SEO Intelligence Engine, the section is invisible (correct).

---

### Task 3 — Add Section 10 (Schema Vacuums) to `_intelligence.html`

**Files:**
- Modify: `templates/_intelligence.html`

- [ ] **Step 1: Add Section 10 HTML immediately after the Section 09 block**

Find the line you just added (the closing `{% endif %}` of the Snippet Sniper section) and insert after it:

```html
  {# ── 10. Schema Vacuums ──────────────────────────────────────────── #}
  {% if intel_brief and intel_brief.schema_vacuums %}
  <div class="intel-section">
    <h2><span class="section-num">10</span> Schema Vacuums — Unclaimed Rich Results</h2>
    <div class="card mb-3" style="background:rgba(100,220,100,0.05); border-color:var(--c-good);">
      <span class="strong">{{ intel_brief.schema_vacuums | length }}
      quer{{ 'y' if intel_brief.schema_vacuums | length == 1 else 'ies' }} with zero structured data</span>
      <span class="muted"> — publish with correct schema and own the rich result uncontested.</span>
    </div>
    <div class="card" style="overflow-x:auto; padding:0;">
      <table class="serp-grid">
        <thead>
          <tr>
            <th style="min-width:220px;">Query</th>
            <th>Schema</th>
            <th>AEO Score</th>
            <th>Opportunity</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {% for v in intel_brief.schema_vacuums %}
          <tr>
            <td class="fs-sm">{{ v.query }}</td>
            <td><span class="pill mono">{{ v.recommended_schema }}</span></td>
            <td>
              {% set score = v.aeo_score or 0 %}
              <div class="row gap-2">
                <span class="strong mono fs-sm">{{ score }}</span>
                <div class="aeo-score-bar">
                  <div class="aeo-score-fill" style="width:{{ score }}%;
                    background:{% if score >= 70 %}var(--c-good){% elif score >= 50 %}var(--c-warn){% else %}var(--c-bad){% endif %};"></div>
                </div>
              </div>
            </td>
            <td>
              {% if v.opportunity == 'high' %}<span class="pill pill-bad">HIGH</span>
              {% elif v.opportunity == 'medium' %}<span class="pill pill-warn">MED</span>
              {% else %}<span class="pill">LOW</span>{% endif %}
            </td>
            <td class="fs-sm muted">{{ v.action or '—' }}</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
  {% endif %}
```

- [ ] **Step 2: Reload the intelligence page and verify Section 10 appears**

Expected: Section 10 appears below Section 09. Green callout shows the vacuum count. Table rows list queries with schema type, AEO score bar, and opportunity badge.

---

### Task 4 — Add Section 11 (Keyword Volumes) to `_intelligence.html`

**Files:**
- Modify: `templates/_intelligence.html`

- [ ] **Step 1: Add Section 11 HTML immediately after the Section 10 block**

```html
  {# ── 11. Keyword Volumes ─────────────────────────────────────────── #}
  {% if intel_brief and intel_brief.keyword_volumes %}
  <div class="intel-section">
    <h2>
      <span class="section-num">11</span> Keyword Volumes
      {% if intel_brief.volume_source and 'proxy' not in intel_brief.volume_source %}
        <span class="pill pill-good fs-sm" style="margin-left:var(--s-2);">Google Keyword Planner ✓</span>
      {% endif %}
    </h2>

    {% if not intel_brief.volume_source or 'proxy' in (intel_brief.volume_source or '') %}
    <div class="card mb-3" style="background:rgba(255,200,50,0.08); border-color:var(--c-warn);">
      <span style="color:var(--c-warn);">⚠</span>
      <span class="fs-sm"> Volumes are enhanced proxy estimates based on search behaviour benchmarks.
        <a href="/admin/kp-setup" style="color:var(--accent);">Set up Google Keyword Planner →</a>
        to replace with real monthly data.
      </span>
    </div>
    {% endif %}

    <div class="card" style="overflow-x:auto; padding:0;">
      <table class="serp-grid">
        <thead>
          <tr>
            <th style="min-width:240px;">Primary Keyword</th>
            <th>Volume Range</th>
            <th>Avg Monthly</th>
            <th>Competition</th>
            <th>Source</th>
          </tr>
        </thead>
        <tbody>
          {% for kw, vol in intel_brief.keyword_volumes.items() %}
          <tr>
            <td class="mono fs-sm">{{ kw }}</td>
            <td><span class="pill mono">{{ vol.volume_range or '—' }}</span></td>
            <td class="strong mono">{{ "{:,}".format(vol.avg_monthly_searches or 0) }}</td>
            <td>
              {% if vol.competition == 'low' %}<span class="pill pill-good">low</span>
              {% elif vol.competition == 'high' %}<span class="pill pill-bad">high</span>
              {% elif vol.competition == 'medium' %}<span class="pill pill-warn">medium</span>
              {% else %}<span class="pill">{{ vol.competition or '—' }}</span>{% endif %}
            </td>
            <td>
              {% set src = vol.source or '' %}
              {% if 'proxy' in src %}<span class="pill" style="color:var(--c-warn);">proxy</span>
              {% else %}<span class="pill pill-good">{{ src or 'KP' }}</span>{% endif %}
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
  {% endif %}
```

- [ ] **Step 2: Reload the intelligence page and verify Section 11 appears**

Expected: Section 11 shows keyword volumes table. If `volume_source` contains "proxy", the amber warning banner links to `/admin/kp-setup` (which 404s for now — fine). If KP data is real, a green "Google Keyword Planner ✓" badge appears in the header.

---

### Task 5 — Add KP setup and status routes to `app.py`

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Add the two new routes**

Find the Articles section header comment in `app.py`:
```python
# ─── Articles ─────────────────────────────────────────────────────────────
```

Insert the following block immediately before it:

```python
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
        "GOOGLE_ADS_DEVELOPER_TOKEN",
        "GOOGLE_ADS_CLIENT_ID",
        "GOOGLE_ADS_CLIENT_SECRET",
        "GOOGLE_ADS_REFRESH_TOKEN",
        "GOOGLE_ADS_CUSTOMER_ID",
    ]
    var_status = {v: bool(os.environ.get(v)) for v in _VARS}
    try:
        import google.ads.googleads  # noqa
        library_installed = True
    except ImportError:
        library_installed = False
    all_set = all(var_status.values()) and library_installed
    return JSONResponse({"vars": var_status, "library_installed": library_installed, "all_set": all_set})
```

- [ ] **Step 2: Verify both routes respond**

Navigate to `/admin/kp-setup` — expect a 500 (template not yet created) or 404. That's fine — template comes next.
Navigate to `/admin/kp-status` — expect a JSON response like `{"vars": {...}, "library_installed": false, "all_set": false}`.

---

### Task 6 — Create `_kp_setup.html`

**Files:**
- Create: `templates/_kp_setup.html`

- [ ] **Step 1: Create the template**

```html
{% extends "base.html" %}
{% block title %}Keyword Planner Setup{% endblock %}

{% block head_extra %}
<style>
  .kp-step {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: var(--r-3);
    padding: var(--s-5);
    margin-bottom: var(--s-4);
    position: relative;
  }
  .kp-step-num {
    position: absolute;
    top: var(--s-3);
    right: var(--s-4);
    font-family: var(--font-mono);
    font-size: var(--fs-3xl);
    font-weight: 700;
    color: var(--border-strong);
    line-height: 1;
  }
  .kp-step h3 { font-size: var(--fs-md); margin: 0 0 var(--s-2) 0; }
  .kp-step p { color: var(--text-muted); font-size: var(--fs-sm); margin: 0 0 var(--s-2) 0; }
  .kp-step pre {
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: var(--r-2);
    padding: var(--s-3) var(--s-4);
    font-size: var(--fs-xs);
    overflow-x: auto;
    margin: var(--s-3) 0 0 0;
    white-space: pre-wrap;
  }
  .status-row {
    display: flex;
    align-items: center;
    gap: var(--s-3);
    padding: var(--s-2) 0;
    border-bottom: 1px solid var(--border);
    font-size: var(--fs-sm);
  }
  .status-row:last-child { border-bottom: none; }
  .status-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    flex-shrink: 0;
  }
  .dot-ok { background: var(--c-good); }
  .dot-missing { background: var(--c-bad); }
  .dot-unknown { background: var(--border-strong); }
</style>
{% endblock %}

{% block body %}
<div class="container" style="max-width:760px; padding-block: var(--s-8);">
  <a href="/" class="btn btn-sm btn-ghost mb-4">← Dashboard</a>
  <h1 style="margin:0 0 var(--s-2) 0;">Google Keyword Planner Setup</h1>
  <p class="muted fs-sm" style="margin-bottom: var(--s-6);">
    One-time setup. After this, every topic run gets real monthly search volumes cached for 30 days.
    The pipeline runs on proxy estimates until this is complete — no downtime.
  </p>

  {# Step 1 #}
  <div class="kp-step">
    <span class="kp-step-num">1</span>
    <h3>Google Ads Account</h3>
    <p>You need a Google Ads account. Zero ad spend is required — a new account at
      <a href="https://ads.google.com" target="_blank" rel="noopener">ads.google.com</a>
      is fine. If you have one, proceed to step 2.
    </p>
    <p>Note your <strong>Customer ID</strong> — it appears at the top right of Google Ads as
    a 10-digit number (e.g. <code>123-456-7890</code>). Remove the dashes for the env var.</p>
  </div>

  {# Step 2 #}
  <div class="kp-step">
    <span class="kp-step-num">2</span>
    <h3>Apply for a Developer Token</h3>
    <p>In Google Ads: <strong>Tools &amp; Settings → API Centre → Apply for Basic Access</strong>.
    Approval is typically instant for non-commercial internal use. Copy the token — this is
    <code>GOOGLE_ADS_DEVELOPER_TOKEN</code>.</p>
  </div>

  {# Step 3 #}
  <div class="kp-step">
    <span class="kp-step-num">3</span>
    <h3>OAuth 2.0 Credentials in Google Cloud Console</h3>
    <p>Go to <strong>console.cloud.google.com → APIs &amp; Services → Credentials → Create Credentials → OAuth 2.0 Client ID</strong>.
    Choose <strong>Desktop app</strong> as the application type. Download the JSON file.
    From it, copy <code>client_id</code> and <code>client_secret</code>.</p>
    <p>Make sure the <strong>Google Ads API</strong> is enabled in your Cloud project
    (APIs &amp; Services → Library → search "Google Ads API" → Enable).</p>
  </div>

  {# Step 4 #}
  <div class="kp-step">
    <span class="kp-step-num">4</span>
    <h3>Generate a Refresh Token (one-time)</h3>
    <p>Run the script below once. It opens a browser window for you to authorise the app.
    After authorising, it prints your <code>refresh_token</code> to the terminal. Save it.</p>
    <pre># pip install google-auth-oauthlib
# Save your downloaded JSON as client_secret.json in the same folder, then run:

from google_auth_oauthlib.flow import InstalledAppFlow

flow = InstalledAppFlow.from_client_secrets_file(
    'client_secret.json',
    scopes=['https://www.googleapis.com/auth/adwords']
)
creds = flow.run_local_server(port=8080)
print("REFRESH TOKEN:", creds.refresh_token)</pre>
  </div>

  {# Step 5 #}
  <div class="kp-step">
    <span class="kp-step-num">5</span>
    <h3>Set the 5 Environment Variables &amp; Restart</h3>
    <p>Add these to your <code>.env</code> file (or Windows environment variables), then restart the server:</p>
    <pre>GOOGLE_ADS_DEVELOPER_TOKEN=your_developer_token_here
GOOGLE_ADS_CLIENT_ID=your_client_id_here
GOOGLE_ADS_CLIENT_SECRET=your_client_secret_here
GOOGLE_ADS_REFRESH_TOKEN=your_refresh_token_here
GOOGLE_ADS_CUSTOMER_ID=1234567890</pre>
    <p style="margin-top:var(--s-3);">Also install the Python library if not done:</p>
    <pre>pip install google-ads</pre>
    <p style="margin-top:var(--s-3);">Then restart: <code>start_server.bat</code> (or <code>uvicorn app:app --reload</code>).</p>
  </div>

  {# Live Status Panel #}
  <div class="card mt-4">
    <h3 style="font-size:var(--fs-md); margin-bottom:var(--s-4);">Live Status</h3>
    <div id="kp-status-list">
      <div class="muted fs-sm">Checking…</div>
    </div>
  </div>
</div>

<script>
(async function() {
  const container = document.getElementById('kp-status-list');
  try {
    const res = await fetch('/admin/kp-status');
    const data = await res.json();

    const rows = [];
    for (const [name, ok] of Object.entries(data.vars || {})) {
      rows.push(`<div class="status-row">
        <span class="status-dot ${ok ? 'dot-ok' : 'dot-missing'}"></span>
        <span class="mono fs-sm">${name}</span>
        <span class="${ok ? '' : 'muted'} fs-sm">${ok ? '✓ set' : 'missing'}</span>
      </div>`);
    }
    rows.push(`<div class="status-row">
      <span class="status-dot ${data.library_installed ? 'dot-ok' : 'dot-missing'}"></span>
      <span class="mono fs-sm">google-ads library</span>
      <span class="fs-sm">${data.library_installed ? '✓ installed' : 'run: pip install google-ads'}</span>
    </div>`);

    container.innerHTML = rows.join('') +
      (data.all_set
        ? '<div class="card mt-3" style="background:rgba(100,220,100,0.1);border-color:var(--c-good);"><span class="strong" style="color:var(--c-good);">✓ All set — Keyword Planner is active.</span></div>'
        : '<div class="card mt-3" style="background:rgba(255,200,50,0.08);border-color:var(--c-warn);"><span class="muted fs-sm">Complete the missing steps above, then restart the server and refresh this page.</span></div>'
      );
  } catch (e) {
    container.innerHTML = '<span class="muted fs-sm">Could not fetch status.</span>';
  }
})();
</script>
{% endblock %}
```

- [ ] **Step 2: Verify `/admin/kp-setup` loads correctly**

Navigate to `/admin/kp-setup`. Expected: 5-step guide renders, Live Status panel shows green/red dots for each env var (all red if not set yet). The proxy-warning link on the intelligence page now navigates here correctly.

- [ ] **Step 3: Commit Phase 1**

```bash
git add app.py templates/_intelligence.html templates/_kp_setup.html
git commit -m "feat(phase1): SEO intelligence sections 09-11 + KP setup guide"
```

Expected output: `3 files changed`.

---

## PHASE 2 — Per-Article SEO Targeting Panel

---

### Task 7 — Add `seo_briefs` to the articles partial route

**Files:**
- Modify: `app.py:897-926`

- [ ] **Step 1: Edit the `articles_partial` route**

Find the existing route (lines 897–926):
```python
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

    return templates.TemplateResponse(request, "_articles.html", _ctx(user, request=request,
        run_id=run_id,
        articles=articles,
    ))
```

Replace with:
```python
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
```

- [ ] **Step 2: Verify articles page still loads (no crash)**

Navigate to `/runs/<run_id>/articles` (or view via the main pipeline page). Expected: articles list renders normally. `seo_briefs` will be `{}` for runs that predate the SEO Intelligence Engine — no change to existing display.

---

### Task 8 — Add SEO Targeting Panel to `_articles.html`

**Files:**
- Modify: `templates/_articles.html`

- [ ] **Step 1: Add the collapsible panel and "Report →" link**

Find this block in `_articles.html`:
```html
    <!-- Primary + secondary keywords (from target_keywords JSON) -->
    {% if a.target_keywords_parsed and a.target_keywords_parsed.primary %}
```

Insert the following immediately after the closing `{% endif %}` of that keywords block (after line `{% endif %}`):

```html
    <!-- SEO Targeting Panel -->
    {% set brief = seo_briefs.get(a.id) if seo_briefs else None %}
    <div style="margin-top:8px;">
      <button onclick="togglePanel('seo-{{ a.id }}')"
              style="background:none;border:1px solid #444;border-radius:4px;color:#888;font-size:11px;padding:2px 8px;cursor:pointer;">
        ▶ SEO Targeting
      </button>
    </div>
    <div id="seo-{{ a.id }}" style="display:none; margin-top:10px; padding:12px; background:#111; border:1px solid #333; border-radius:6px;">
      {% if brief %}
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; font-size:12px;">

          {# Target #}
          <div>
            <div style="color:#666; font-size:10px; text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px;">Target</div>
            <code style="color:#9f9; font-size:12px;">{{ brief.primary_keyword or '—' }}</code>
            {% set vol = brief.volume or {} %}
            {% if vol.volume_range %}
              <span style="margin-left:6px; background:{% if (vol.avg_monthly_searches or 0) >= 1000 %}rgba(100,220,100,0.15){% elif (vol.avg_monthly_searches or 0) >= 100 %}rgba(255,200,50,0.15){% else %}rgba(100,100,100,0.2){% endif %};
                color:{% if (vol.avg_monthly_searches or 0) >= 1000 %}#64dc64{% elif (vol.avg_monthly_searches or 0) >= 100 %}#ffc832{% else %}#888{% endif %};
                padding:1px 6px; border-radius:3px; font-size:10px; font-family:monospace;">
                {{ vol.volume_range }}
              </span>
              <span style="color:#555; font-size:10px; margin-left:4px;">{{ vol.source or 'proxy' }}</span>
            {% endif %}
          </div>

          {# Format #}
          <div>
            <div style="color:#666; font-size:10px; text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px;">Format</div>
            {% if brief.recommended_schema %}
              <span style="background:#1a0a3a; border:1px solid #609; color:#b07ef8; padding:1px 7px; border-radius:3px; font-size:11px; font-family:monospace;">
                {{ brief.recommended_schema }}
              </span>
            {% endif %}
            {% if brief.snippet_format %}
              <span style="background:#0a1a2a; border:1px solid #069; color:#5ba3f5; padding:1px 7px; border-radius:3px; font-size:11px; margin-left:4px;">
                {{ brief.snippet_format }}
              </span>
            {% endif %}
          </div>

          {# Competitor #}
          <div>
            <div style="color:#666; font-size:10px; text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px;">Competitor to Beat</div>
            {% set comp = brief.competitor_to_beat %}
            {% if comp %}
              <div style="color:#f88; font-family:monospace; font-size:11px;">{{ comp.domain or '—' }}</div>
              {% if comp.sniper_score %}
                <div style="margin-top:3px;">
                  <span style="font-size:10px; color:#888;">sniper score: </span>
                  <span style="font-weight:700; color:{% if comp.sniper_score >= 70 %}#ff5050{% elif comp.sniper_score >= 40 %}#ffc832{% else %}#888{% endif %};">
                    {{ comp.sniper_score }}/100
                  </span>
                </div>
              {% endif %}
              {% if comp.their_snippet %}
                <div style="color:#666; font-style:italic; font-size:11px; margin-top:3px;">
                  "{{ comp.their_snippet[:100] }}{% if comp.their_snippet|length > 100 %}…{% endif %}"
                </div>
              {% endif %}
            {% else %}
              <span style="color:#555;">No competitor found for this keyword</span>
            {% endif %}
          </div>

          {# PAA #}
          <div>
            <div style="color:#666; font-size:10px; text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px;">PAA Questions</div>
            {% set paa = brief.paa_questions_to_answer or [] %}
            {% if paa %}
              <span style="background:#1a1a0a; border:1px solid #660; color:#ffc832; padding:1px 7px; border-radius:3px; font-size:10px;">
                {{ paa|length }} questions
              </span>
              <div style="margin-top:4px; color:#888; font-size:11px;">
                {% for q in paa[:2] %}<div style="margin-bottom:2px;">• {{ q }}</div>{% endfor %}
                {% if paa|length > 2 %}
                  <div style="color:#555;">+{{ paa|length - 2 }} more</div>
                {% endif %}
              </div>
            {% else %}
              <span style="color:#555;">No PAA matched</span>
            {% endif %}
          </div>

        </div>
      {% else %}
        <div style="color:#555; font-size:12px; font-style:italic;">
          No SEO brief for this article. Rerun Layer 2 with the Intelligence Engine active to enrich.
        </div>
      {% endif %}
    </div>
```

- [ ] **Step 2: Add the JS toggle helper near the bottom of `_articles.html`**

Find the existing `<script>` block at the bottom of `_articles.html`:
```javascript
<script>
  async function deleteArticle(id) {
```

Add the `togglePanel` function inside that same `<script>` block, before `deleteArticle`:
```javascript
  function togglePanel(id) {
    const el = document.getElementById(id);
    if (!el) return;
    const btn = el.previousElementSibling.querySelector('button');
    if (el.style.display === 'none') {
      el.style.display = 'block';
      if (btn) btn.textContent = '▼ SEO Targeting';
    } else {
      el.style.display = 'none';
      if (btn) btn.textContent = '▶ SEO Targeting';
    }
  }
```

- [ ] **Step 3: Verify the articles list renders with the new panel**

Navigate to `/runs/<run_id>/articles` for a run where Layer 2 has completed with the Intelligence Engine active. Click "▶ SEO Targeting" on any article. Expected: panel expands showing Target, Format, Competitor, and PAA columns. For old articles without SEO briefs, the panel shows the "no brief" notice.

- [ ] **Step 4: Commit Phase 2**

```bash
git add app.py templates/_articles.html
git commit -m "feat(phase2): per-article SEO targeting panel in articles list"
```

---

## PHASE 3 — Post-Cluster Intelligence Report

---

### Task 9 — Add cluster report routes to `app.py`

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Add the cluster report route**

Find the comment `# ─── Admin: Keyword Planner setup` that you added in Task 5. Insert the following block immediately before it:

```python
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
```

- [ ] **Step 2: Verify the route responds (template not yet created)**

Navigate to `/runs/<run_id>/cluster-report`. Expected: 500 error ("template not found"). That's correct — template comes next.

---

### Task 10 — Create `_cluster_report.html`

**Files:**
- Create: `templates/_cluster_report.html`

- [ ] **Step 1: Create the template**

```html
{% extends "base.html" %}
{% block title %}Cluster Report — {{ run.topic if run else run_id }}{% endblock %}

{% block head_extra %}
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
  .report-section { margin-bottom: var(--s-10); }
  .report-section h2 {
    font-size: var(--fs-xl);
    font-weight: 700;
    border-bottom: 2px solid var(--accent);
    padding-bottom: var(--s-2);
    margin-bottom: var(--s-5);
    display: flex;
    align-items: center;
    gap: var(--s-3);
  }
  .report-section h2 .sec-label {
    font-size: var(--fs-xs);
    font-family: var(--font-mono);
    background: var(--accent-dim);
    color: var(--accent);
    padding: 2px 8px;
    border-radius: 3px;
    text-transform: uppercase;
    letter-spacing: .05em;
  }
  .article-cluster-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: var(--r-3);
    padding: var(--s-4);
  }
  .article-cluster-card.hub-card {
    border-color: var(--accent);
    background: var(--accent-dim);
  }
  .inference-block {
    background: var(--bg-elevated);
    border-left: 3px solid var(--accent);
    padding: var(--s-3) var(--s-4);
    border-radius: 0 var(--r-2) var(--r-2) 0;
    font-size: var(--fs-sm);
    margin-bottom: var(--s-3);
  }
  .chart-wrap-priority { position: relative; width: 100%; height: 300px; }
</style>
{% endblock %}

{% block body %}
<div class="container container-wide" style="padding-block: var(--s-6);">

  {# Header #}
  <div class="row row-between mb-6">
    <div>
      <a href="/?run_id={{ run_id }}" class="btn btn-sm btn-ghost mb-2">← Pipeline</a>
      <h1 style="margin:0;">Cluster Intelligence Report</h1>
      <div class="muted fs-sm mt-1">
        <span class="strong">{{ run.topic if run else '—' }}</span>
        · run <code>{{ run_id }}</code>
        {% if run and run.tenant_id %}
          · <span class="pill fs-sm">{{ run.tenant_id }}</span>
        {% endif %}
      </div>
    </div>
    <div class="row gap-2">
      <a href="/runs/{{ run_id }}/cluster-report?download=1" class="btn btn-sm btn-ghost">⬇ Download HTML</a>
    </div>
  </div>

  {# ── Section A: Intelligence Summary ─────────────────────────────── #}
  <div class="report-section">
    <h2><span class="sec-label">A</span> Intelligence Summary</h2>

    {% if intel_brief and intel_brief.summary %}
      <div class="summary-highlight mb-4">{{ intel_brief.summary }}</div>
    {% endif %}

    <div class="grid grid-4 mb-5">
      <div class="stat">
        <div class="stat-label">High-Priority Snippet Targets</div>
        <div class="stat-value" style="color:var(--c-bad);">
          {{ intel_brief.snippet_sniper | selectattr('sniper_score', 'ge', 70) | list | length if intel_brief and intel_brief.snippet_sniper else 0 }}
        </div>
      </div>
      <div class="stat">
        <div class="stat-label">Schema Vacuums</div>
        <div class="stat-value" style="color:var(--c-good);">
          {{ intel_brief.schema_vacuums | length if intel_brief and intel_brief.schema_vacuums else 0 }}
        </div>
      </div>
      <div class="stat">
        <div class="stat-label">AEO Quick Wins</div>
        <div class="stat-value" style="color:var(--accent);">
          {{ intel_brief.aeo_quick_wins | length if intel_brief and intel_brief.aeo_quick_wins else 0 }}
        </div>
      </div>
      <div class="stat">
        <div class="stat-label">Volume Source</div>
        <div class="stat-value" style="font-size:var(--fs-sm);">
          {% if intel_brief and intel_brief.volume_source and 'proxy' not in intel_brief.volume_source %}
            <span style="color:var(--c-good);">KP ✓</span>
          {% else %}
            <span style="color:var(--c-warn);">proxy</span>
          {% endif %}
        </div>
      </div>
    </div>

    {% if intel_brief and intel_brief.snippet_sniper %}
    <div class="card">
      <h3 style="font-size:var(--fs-md); margin-bottom:var(--s-3);">Top 3 Snippet Targets</h3>
      {% for s in intel_brief.snippet_sniper[:3] %}
      <div style="padding: var(--s-2) 0; border-bottom: 1px solid var(--border);">
        <div class="row gap-3">
          <span class="pill {% if s.sniper_score >= 70 %}pill-bad{% elif s.sniper_score >= 40 %}pill-warn{% endif %} mono" style="font-weight:700; min-width:36px; text-align:center;">{{ s.sniper_score }}</span>
          <span class="fs-sm strong">{{ s.query }}</span>
          <span class="mono fs-sm muted">{{ s.current_owner_domain or '' }}</span>
        </div>
      </div>
      {% endfor %}
    </div>
    {% endif %}
  </div>

  {# ── Section B: Keyword Priority Decisions ────────────────────────── #}
  <div class="report-section">
    <h2><span class="sec-label">B</span> Keyword Priority Decisions</h2>

    {% set signals = intel_brief.content_brief_signals if intel_brief else [] %}
    {% if signals %}
    <div class="card mb-4">
      <div class="chart-wrap-priority">
        <canvas id="chartPriority"></canvas>
      </div>
    </div>
    <div class="card" style="overflow-x:auto; padding:0;">
      <table class="serp-grid">
        <thead>
          <tr>
            <th>Keyword Group</th>
            <th>Priority</th>
            <th>Volume</th>
            <th>Intent</th>
            <th>Competition</th>
          </tr>
        </thead>
        <tbody>
          {% for s in signals %}
          <tr>
            <td>
              <div class="strong fs-sm">{{ s.keyword_group }}</div>
              <div class="muted fs-sm mono">{{ s.primary_keyword }}</div>
            </td>
            <td>
              {% set p = s.priority or 0 %}
              <div class="row gap-2">
                <span class="strong mono">{{ p }}</span>
                <div style="width:60px; height:6px; background:var(--bg-deep); border-radius:3px; overflow:hidden; align-self:center;">
                  <div style="width:{{ p }}%; height:100%; background:{% if p >= 80 %}var(--c-good){% elif p >= 60 %}var(--c-warn){% else %}var(--border-strong){% endif %}; border-radius:3px;"></div>
                </div>
              </div>
            </td>
            <td>
              {% set vol = s.volume or {} %}
              <span class="pill mono fs-sm">{{ vol.volume_range or '—' }}</span>
            </td>
            <td><span class="pill fs-sm">{{ s.intent or '—' }}</span></td>
            <td>
              {% if s.competition == 'low' %}<span class="pill pill-good">low</span>
              {% elif s.competition == 'high' %}<span class="pill pill-bad">high</span>
              {% else %}<span class="pill pill-warn">{{ s.competition or '—' }}</span>{% endif %}
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
    {% else %}
      <div class="card muted" style="text-align:center; padding:var(--s-6);">No SEO Intelligence Brief available for this run.</div>
    {% endif %}
  </div>

  {# ── Section C: Article Cluster Plan ─────────────────────────────── #}
  <div class="report-section">
    <h2><span class="sec-label">C</span> Article Cluster Plan</h2>

    {% set hub_articles = articles | selectattr('article_type', 'equalto', 'hub') | list %}
    {% set other_articles = articles | rejectattr('article_type', 'equalto', 'hub') | list %}

    {% for a in hub_articles %}
    <div class="article-cluster-card hub-card mb-4">
      <div class="row row-between mb-2">
        <div>
          <span class="pill" style="background:var(--accent); color:#000; font-weight:700;">HUB</span>
          <span class="strong" style="margin-left:var(--s-2);">{{ a.title or '(untitled)' }}</span>
        </div>
        <span class="muted mono fs-sm">{{ a.word_count or 0 }} words target</span>
      </div>
      {% set tkw = {} %}
      {% if a.target_keywords %}
        {% set tkw = a.target_keywords | fromjson %}
      {% endif %}
      {% if tkw and tkw.primary %}
        <div class="fs-sm mt-2">🔑 <code style="color:var(--accent);">{{ tkw.primary }}</code></div>
      {% endif %}
    </div>
    {% endfor %}

    <div class="grid grid-auto">
      {% for a in other_articles %}
      <div class="article-cluster-card">
        <div class="row row-between mb-2">
          <span class="pill type-{{ a.article_type or 'spoke' }}">{{ a.article_type or 'spoke' }}</span>
          <span class="muted mono fs-sm">{{ a.word_count or 0 }}w</span>
        </div>
        <div class="strong fs-sm">{{ a.title or '(untitled)' }}</div>
        {% set tkw2 = {} %}
        {% if a.target_keywords %}{% set tkw2 = a.target_keywords | fromjson %}{% endif %}
        {% if tkw2 and tkw2.primary %}
          <div class="muted mono fs-sm mt-1">{{ tkw2.primary }}</div>
        {% endif %}

        {% if seo_briefs is defined and a.id in seo_briefs %}
          {% set brief = seo_briefs[a.id] %}
          <div class="row gap-2 mt-2" style="flex-wrap:wrap;">
            {% if brief.recommended_schema %}
              <span class="pill mono fs-sm">{{ brief.recommended_schema }}</span>
            {% endif %}
            {% if brief.competitor_to_beat and brief.competitor_to_beat.sniper_score %}
              <span class="pill {% if brief.competitor_to_beat.sniper_score >= 70 %}pill-bad{% elif brief.competitor_to_beat.sniper_score >= 40 %}pill-warn{% endif %} fs-sm">
                sniper {{ brief.competitor_to_beat.sniper_score }}
              </span>
            {% endif %}
          </div>
        {% endif %}
      </div>
      {% endfor %}
    </div>
  </div>

  {# ── Section D: What We Inferred From Competitors ─────────────────── #}
  <div class="report-section">
    <h2><span class="sec-label">D</span> What We Inferred From Competitors</h2>

    {% set analysis = competitor_data.analysis if competitor_data else {} %}

    {% if analysis and analysis.coverage_gaps %}
    <h3 style="font-size:var(--fs-md); margin-bottom:var(--s-3);">Coverage Gaps Found</h3>
    {% for gap in analysis.coverage_gaps %}
    <div class="inference-block gap-priority-{{ gap.priority or 'medium' }}">
      <div class="row gap-2 mb-1">
        <span class="strong">{{ gap.gap }}</span>
        <span class="pill {% if gap.priority == 'high' %}pill-bad{% elif gap.priority == 'medium' %}pill-warn{% endif %}">
          {{ gap.priority or 'medium' | upper }}
        </span>
      </div>
      {% if gap.rationale %}
        <div class="muted fs-sm">{{ gap.rationale }}</div>
      {% endif %}
    </div>
    {% endfor %}
    {% endif %}

    {% if analysis and analysis.competitor_summary %}
    <h3 style="font-size:var(--fs-md); margin:var(--s-6) 0 var(--s-3) 0;">Competitor Profiles</h3>
    {% for comp in analysis.competitor_summary %}
    <div class="card mb-3">
      <div class="row row-between mb-2">
        <span class="strong mono">{{ comp.competitor }}</span>
        {% set ds = competitor_data.domain_stats.get(comp.competitor, {}) if competitor_data and competitor_data.domain_stats else {} %}
        {% if ds %}
          <span class="muted fs-sm">{{ ds.total_urls or 0 }} URLs · avg pos {{ ds.avg_position or '—' }} · ~{{ "{:,}".format(ds.total_estimated_impressions or 0) }} imp/mo</span>
        {% endif %}
      </div>
      <div class="fs-sm">
        {% if comp.strengths %}
          <span style="color:var(--c-bad);">Strengths: </span><span class="muted">{{ comp.strengths }}</span><br>
        {% endif %}
        {% if comp.weaknesses %}
          <span style="color:var(--c-good);">Weaknesses: </span><span class="muted">{{ comp.weaknesses }}</span>
        {% endif %}
      </div>
    </div>
    {% endfor %}
    {% endif %}

    {% if not analysis %}
      <div class="card muted" style="text-align:center; padding:var(--s-6);">No competitor analysis available for this run.</div>
    {% endif %}
  </div>

</div>

<script>
(function() {
  const signals = {{ ((intel_brief or {}).content_brief_signals or []) | tojson }};
  if (signals.length && document.getElementById('chartPriority')) {
    const labels = signals.map(s => s.keyword_group.length > 30 ? s.keyword_group.slice(0,27)+'…' : s.keyword_group);
    const scores = signals.map(s => s.priority || 0);
    const bg = scores.map(s => s >= 80 ? 'rgba(100,220,100,0.7)' : s >= 60 ? 'rgba(255,200,50,0.7)' : 'rgba(120,120,120,0.4)');
    const border = scores.map(s => s >= 80 ? '#64dc64' : s >= 60 ? '#ffc832' : '#666');
    new Chart(document.getElementById('chartPriority').getContext('2d'), {
      type: 'bar',
      data: {
        labels,
        datasets: [{ label: 'Priority Score', data: scores, backgroundColor: bg, borderColor: border, borderWidth: 2, borderRadius: 4 }]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: ctx => ' Priority: ' + ctx.raw + '/100' } } },
        scales: {
          x: { beginAtZero: true, max: 100, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#888' } },
          y: { grid: { display: false }, ticks: { color: '#aaa', font: { size: 11 } } }
        }
      }
    });
  }
})();
</script>
{% endblock %}
```

- [ ] **Step 2: Verify `/runs/<run_id>/cluster-report` renders**

Navigate to `/runs/<run_id>/cluster-report` for a run where Layer 2 completed. Expected: 4 sections render. Priority chart appears. `?download=1` triggers a file download.

---

### Task 11 — Add "Cluster Report →" button to `_header.html`

**Files:**
- Modify: `templates/_header.html`

- [ ] **Step 1: Add the button after the Layer 3 button**

Find this block in `_header.html`:
```html
    <form method="post" action="/runs/{{ run.id }}/layer/l3" style="display:inline">
      <button type="submit" class="btn-primary"
              {% if l3_running or not run.cluster_id or status == 'cancelled' %}disabled{% endif %}>
        {% if l3_running %}⏳ L3 running…{% elif status == 'completed' %}🔁 Re-run L3{% else %}▶ Layer 3{% endif %}
      </button>
    </form>
```

Add after the closing `</form>`:
```html
    {% if l2_done %}
    <a href="/runs/{{ run.id }}/cluster-report" class="btn btn-sm btn-ghost" style="display:inline-block;">
      📊 Cluster Report
    </a>
    {% endif %}
```

- [ ] **Step 2: Verify the button appears for runs past Layer 2**

Reload a run where Layer 2 has completed. Expected: "📊 Cluster Report" link appears in the action bar. Clicking it navigates to the cluster report page.

- [ ] **Step 3: Commit Phase 3**

```bash
git add app.py templates/_cluster_report.html templates/_header.html
git commit -m "feat(phase3): post-cluster intelligence report + download"
```

---

## PHASE 4 — Post-Article Feedback Report

---

### Task 12 — Add imports and article report route to `app.py`

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Update the sqlite_ops import**

Find the existing import:
```python
from db.sqlite_ops import init_db, get_articles_by_cluster
```

Replace it with:
```python
from db.sqlite_ops import init_db, get_articles_by_cluster, get_article, get_verifications_for_article
```

- [ ] **Step 2: Add the article report route**

Find the comment `# ─── Cluster Report` you added in Task 9. Insert the following block immediately before it:

```python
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
    if seo_brief:
        word_count_target = 0  # not in brief — pulled from cluster plan if needed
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
        seo_brief=seo_brief,
        rewrite_count=rewrite_count,
        target_kws=target_kws,
        verifications=verifications,
        word_count_target=word_count_target,
        active_page="pipeline",
    ))
```

- [ ] **Step 3: Verify the route responds (template not yet created)**

Navigate to `/runs/<run_id>/articles/<article_id>/report`. Expected: 500 error (template missing). That's correct.

---

### Task 13 — Create `_article_report.html`

**Files:**
- Create: `templates/_article_report.html`

- [ ] **Step 1: Create the template**

```html
{% extends "base.html" %}
{% block title %}Article Report — {{ article.title or article_id }}{% endblock %}

{% block head_extra %}
<style>
  .ar-section { margin-bottom: var(--s-8); }
  .ar-section h2 {
    font-size: var(--fs-lg);
    font-weight: 700;
    border-bottom: 1px solid var(--border);
    padding-bottom: var(--s-2);
    margin-bottom: var(--s-4);
    display: flex;
    align-items: center;
    gap: var(--s-2);
  }
  .ar-section h2 .sec-label {
    font-size: var(--fs-xs);
    font-family: var(--font-mono);
    background: var(--accent-dim);
    color: var(--accent);
    padding: 2px 7px;
    border-radius: 3px;
  }
  .directive-block {
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    border-radius: 0 var(--r-2) var(--r-2) 0;
    padding: var(--s-4);
    font-family: var(--font-mono);
    font-size: var(--fs-xs);
    white-space: pre-wrap;
    line-height: 1.6;
    overflow-x: auto;
  }
  .score-bar-wrap { display: flex; align-items: center; gap: var(--s-3); }
  .score-bar-track { width: 120px; height: 8px; background: var(--bg-deep); border-radius: 4px; overflow: hidden; }
  .score-bar-fill { height: 100%; border-radius: 4px; }
  .flag-row {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: var(--r-2);
    padding: var(--s-3) var(--s-4);
    margin-bottom: var(--s-2);
    display: flex;
    gap: var(--s-4);
    align-items: flex-start;
  }
  .flag-row.resolved { opacity: 0.5; }
</style>
{% endblock %}

{% block body %}
<div class="container" style="max-width: 800px; padding-block: var(--s-6);">

  {# Header #}
  <a href="/runs/{{ run_id }}/articles" class="btn btn-sm btn-ghost mb-3">← Articles</a>
  <h1 style="margin:0 0 var(--s-1) 0;">{{ article.title or '(untitled)' }}</h1>
  <div class="muted fs-sm mb-5">
    <span class="pill type-{{ article.article_type or 'spoke' }}">{{ article.article_type or 'spoke' }}</span>
    · run <code>{{ run_id }}</code>
    · <code>/{{ article.slug or '' }}</code>
  </div>

  {# ── Section A: Mission Brief ─────────────────────────────────────── #}
  <div class="ar-section">
    <h2><span class="sec-label">A</span> Mission Brief</h2>

    {% if seo_brief %}
    <div class="card">
      <div class="grid grid-4 mb-4">
        <div class="stat">
          <div class="stat-label">Monthly Searches</div>
          <div class="stat-value" style="font-size:var(--fs-xl);">
            {% if seo_brief.volume %}
              {{ seo_brief.volume.volume_range or '—' }}
            {% else %}—{% endif %}
          </div>
          <div class="muted fs-xs">
            {% if seo_brief.volume and seo_brief.volume.source %}
              via {{ seo_brief.volume.source }}
            {% endif %}
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">Schema Type</div>
          <div class="stat-value" style="font-size:var(--fs-lg); font-family:var(--font-mono);">
            {{ seo_brief.recommended_schema or '—' }}
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">Snippet Format</div>
          <div class="stat-value" style="font-size:var(--fs-sm); font-family:var(--font-mono);">
            {{ seo_brief.snippet_format or '—' }}
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">AEO Score</div>
          <div class="stat-value">{{ seo_brief.aeo_opportunity_score or 0 }}</div>
        </div>
      </div>

      {% set comp = seo_brief.competitor_to_beat %}
      {% if comp %}
      <div class="card" style="background:rgba(255,80,80,0.05); border-color: var(--c-bad);">
        <div class="row row-between mb-2">
          <span class="strong mono" style="color:var(--c-bad);">{{ comp.domain or '—' }}</span>
          {% if comp.sniper_score %}
            <span class="pill {% if comp.sniper_score >= 70 %}pill-bad{% elif comp.sniper_score >= 40 %}pill-warn{% endif %}">
              Sniper {{ comp.sniper_score }}/100
            </span>
          {% endif %}
        </div>
        {% if comp.their_snippet %}
          <div class="muted fs-sm" style="font-style:italic; margin-bottom:var(--s-2);">
            "{{ comp.their_snippet[:200] }}{% if comp.their_snippet|length > 200 %}…{% endif %}"
          </div>
        {% endif %}
        {% if comp.strategy %}
          <div class="fs-sm" style="color:var(--c-good);">Strategy: {{ comp.strategy }}</div>
        {% endif %}
      </div>
      {% endif %}
    </div>
    {% else %}
    <div class="card muted" style="text-align:center; padding:var(--s-6);">
      This article was written before the SEO Intelligence Engine was active. No targeting data available.
    </div>
    {% endif %}
  </div>

  {# ── Section B: Keywords Targeted ────────────────────────────────── #}
  <div class="ar-section">
    <h2><span class="sec-label">B</span> Keywords Targeted</h2>
    <div class="card">
      {% if target_kws and target_kws.primary %}
        <div class="mb-3">
          <div class="muted fs-xs mb-1">Primary</div>
          <span class="pill" style="background:var(--accent-dim); color:var(--accent); font-family:var(--font-mono); font-size:var(--fs-sm);">
            {{ target_kws.primary }}
          </span>
        </div>
        {% if target_kws.secondary %}
        <div>
          <div class="muted fs-xs mb-2">Supporting</div>
          <div class="row gap-2" style="flex-wrap:wrap;">
            {% for kw in target_kws.secondary %}
              <span class="pill mono fs-sm">{{ kw }}</span>
            {% endfor %}
          </div>
        </div>
        {% endif %}
      {% elif seo_brief and seo_brief.primary_keyword %}
        <span class="pill mono" style="background:var(--accent-dim); color:var(--accent);">{{ seo_brief.primary_keyword }}</span>
        {% if seo_brief.supporting_keywords %}
          <div class="row gap-2 mt-2" style="flex-wrap:wrap;">
            {% for kw in seo_brief.supporting_keywords %}
              <span class="pill mono fs-sm">{{ kw }}</span>
            {% endfor %}
          </div>
        {% endif %}
      {% else %}
        <span class="muted">No keyword data recorded.</span>
      {% endif %}
    </div>
  </div>

  {# ── Section C: SEO Directives Given to Writer ────────────────────── #}
  <div class="ar-section">
    <h2><span class="sec-label">C</span> SEO Directives Given to Writer</h2>

    {% if seo_brief and seo_brief.snippet_directive %}
    <div class="directive-block">{{ seo_brief.snippet_directive }}</div>

    {% if seo_brief.paa_questions_to_answer %}
    <div class="card mt-3">
      <div class="muted fs-xs mb-2">PAA questions the writer was told to answer as H2 sections:</div>
      <ol style="margin:0; padding-left:var(--s-5); color:var(--text); font-size:var(--fs-sm);">
        {% for q in seo_brief.paa_questions_to_answer %}
          <li style="margin-bottom:var(--s-1);">{{ q }}</li>
        {% endfor %}
      </ol>
    </div>
    {% endif %}

    {% else %}
    <div class="card muted" style="text-align:center; padding:var(--s-6);">
      No SEO directives recorded for this article.
    </div>
    {% endif %}
  </div>

  {# ── Section D: Quality Results ───────────────────────────────────── #}
  <div class="ar-section">
    <h2><span class="sec-label">D</span> Quality Results</h2>
    <div class="card">
      <div class="stack-4">

        {# Fact check score #}
        <div>
          <div class="row row-between mb-1">
            <span class="muted fs-sm">Fact Check Score <span class="fs-xs">(LLM confidence — real source tracing in next update)</span></span>
            <span class="strong mono">{{ "%.0f"|format((article.fact_check_score or 0) * 100) }}/100</span>
          </div>
          <div class="score-bar-wrap">
            <div class="score-bar-track">
              <div class="score-bar-fill" style="width:{{ "%.0f"|format((article.fact_check_score or 0) * 100) }}%;
                background:{% if (article.fact_check_score or 0) >= 0.8 %}var(--c-good){% elif (article.fact_check_score or 0) >= 0.6 %}var(--c-warn){% else %}var(--c-bad){% endif %};"></div>
            </div>
          </div>
        </div>

        {# Brand tone score #}
        {% if article.brand_tone_score is not none %}
        <div>
          <div class="row row-between mb-1">
            <span class="muted fs-sm">Brand Tone Score</span>
            <span class="strong mono">{{ "%.1f"|format(article.brand_tone_score or 0) }}/10</span>
          </div>
          <div class="score-bar-wrap">
            <div class="score-bar-track">
              <div class="score-bar-fill" style="width:{{ "%.0f"|format((article.brand_tone_score or 0) * 10) }}%;
                background:{% if (article.brand_tone_score or 0) >= 7 %}var(--c-good){% elif (article.brand_tone_score or 0) >= 5 %}var(--c-warn){% else %}var(--c-bad){% endif %};"></div>
            </div>
          </div>
        </div>
        {% endif %}

        {# Readability #}
        {% if article.readability_score is not none %}
        <div>
          <div class="row row-between mb-1">
            <span class="muted fs-sm">Readability (Flesch-Kincaid)</span>
            <span class="strong mono">{{ "%.0f"|format(article.readability_score or 0) }}</span>
          </div>
          <div class="score-bar-wrap">
            <div class="score-bar-track">
              <div class="score-bar-fill" style="width:{{ [article.readability_score or 0, 100] | min }}%;
                background:{% if (article.readability_score or 0) >= 60 %}var(--c-good){% elif (article.readability_score or 0) >= 40 %}var(--c-warn){% else %}var(--c-bad){% endif %};"></div>
            </div>
          </div>
        </div>
        {% endif %}

        {# Word count vs target #}
        <div class="row row-between">
          <span class="muted fs-sm">Word count</span>
          <span class="strong mono">
            {{ "{:,}".format(article.word_count or 0) }}
            {% if word_count_target %}
              <span class="muted"> / {{ "{:,}".format(word_count_target) }} target</span>
              {% set ratio = (article.word_count or 0) / word_count_target %}
              <span class="pill {% if ratio >= 0.9 and ratio <= 1.1 %}pill-good{% elif ratio >= 0.8 %}pill-warn{% else %}pill-bad{% endif %} fs-xs">
                {{ "%.0f"|format(ratio * 100) }}%
              </span>
            {% endif %}
          </span>
        </div>

        {# Rewrite iterations #}
        <div class="row row-between">
          <span class="muted fs-sm">Rewrite iterations</span>
          <span class="pill {% if rewrite_count == 0 %}pill-good{% elif rewrite_count <= 2 %}pill-warn{% else %}pill-bad{% endif %} mono">
            {{ rewrite_count }}
            {% if rewrite_count == 0 %} — passed first time{% elif rewrite_count == 3 %} — hit limit{% endif %}
          </span>
        </div>

      </div>
    </div>
  </div>

  {# ── Section E: Flagged Items ─────────────────────────────────────── #}
  <div class="ar-section">
    <h2><span class="sec-label">E</span> Flagged Items</h2>

    {% if verifications %}
    {% for v in verifications %}
    <div class="flag-row {% if v.status == 'resolved' %}resolved{% endif %}">
      <div style="flex:1;">
        <div class="row gap-2 mb-1">
          <span class="pill {% if v.issue_type == 'unverifiable' %}pill-bad{% else %}pill-warn{% endif %} fs-xs">
            {{ v.issue_type or 'flag' }}
          </span>
          {% if v.status == 'resolved' %}
            <span class="pill pill-good fs-xs">resolved</span>
          {% else %}
            <span class="pill pill-bad fs-xs">pending</span>
          {% endif %}
        </div>
        <div class="fs-sm" style="margin-bottom:var(--s-1);">{{ v.claim_text or '(no claim text)' }}</div>
        {% if v.suggested_correction %}
          <div class="muted fs-sm">Suggestion: {{ v.suggested_correction }}</div>
        {% endif %}
      </div>
      {% if v.status != 'resolved' %}
      <form method="post" action="/verifications/{{ v.id }}/resolve">
        <button type="submit" class="btn btn-sm btn-good">Mark resolved</button>
      </form>
      {% endif %}
    </div>
    {% endfor %}
    {% else %}
    <div class="card muted" style="text-align:center; padding:var(--s-6); font-size:var(--fs-sm);">
      No flagged claims. When the fact verifier redesign ships, per-claim source tracing will appear here.
    </div>
    {% endif %}
  </div>

</div>
{% endblock %}
```

- [ ] **Step 2: Verify `/runs/<run_id>/articles/<article_id>/report` renders**

Navigate to the route for a real article_id. Expected: all 5 sections render. Section A shows "no targeting data" notice for articles written before the Intelligence Engine. Section D shows quality scores. Section E shows "no flagged claims" if verification_queue is empty.

---

### Task 14 — Add "Report →" link to `_articles.html`

**Files:**
- Modify: `templates/_articles.html`

- [ ] **Step 1: Add the Report link next to the Edit button**

Find this button in `_articles.html`:
```html
        <a href="/runs/{{ run_id }}/articles/{{ a.id }}"
           class="btn-small" style="text-decoration:none">Edit</a>
```

Add immediately after it:
```html
        <a href="/runs/{{ run_id }}/articles/{{ a.id }}/report"
           class="btn-small" style="text-decoration:none; background:#0a1a2a; border-color:#069;"
           title="Article targeting + quality report">Report</a>
```

- [ ] **Step 2: Verify the link appears**

Reload the articles list. Expected: each article card now has "Edit | Report | ⬇ .md | 🔗 .md | Delete" buttons. Clicking "Report" navigates to the article report page.

- [ ] **Step 3: Commit Phase 4**

```bash
git add app.py templates/_article_report.html templates/_articles.html
git commit -m "feat(phase4): post-article feedback report (mission brief, keywords, directives, quality, flags)"
```

---

## Self-Review Checklist

**Spec coverage:**
- [x] Section 09 Snippet Sniper with bar chart → Task 2
- [x] Section 10 Schema Vacuums → Task 3
- [x] Section 11 Keyword Volumes with proxy banner + KP link → Task 4
- [x] `/admin/kp-setup` with 5 steps + live status → Tasks 5–6
- [x] Per-article SEO targeting panel (Target, Format, Competitor, PAA) → Tasks 7–8
- [x] `seo_briefs` lookup uses `article_id` string key (spec note confirmed) → Task 7
- [x] Post-cluster report sections A, B, C, D → Tasks 9–11
- [x] "Cluster Report →" button visible when `l2_done` → Task 11
- [x] `?download=1` triggers file download → Task 9
- [x] Post-article report sections A, B, C, D, E → Tasks 12–14
- [x] Rewrite count derived from `article.history` (stage == 'rewriter' count) → Task 12
- [x] Section E forward-compatible with hallucination fix → Task 13
- [x] "Report →" link on each article card → Task 14
- [x] All phases non-breaking — graceful empty states if data absent → throughout

**Placeholder scan:** None found. All code blocks complete.

**Type consistency:** `intel_brief`, `seo_briefs`, `seo_brief` (singular) used consistently. `load_agent_output(run_id, "seo_intelligence_engine")` used for intelligence brief in all 3 places it appears.
