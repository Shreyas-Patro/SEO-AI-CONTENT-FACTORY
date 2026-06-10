# SEO Intelligence Observability — Design Spec
**Date:** 2026-06-10  
**Branch:** multi-tenant-vault-customization  
**Author:** Shreyas Patro  
**Status:** Approved for implementation

---

## Problem

The SEO Intelligence Engine produces rich, actionable data (snippet sniper scores, schema vacuums, keyword volumes, content brief signals per article). None of this data is currently visible in the dashboard. Operators cannot see what each article is targeting before it is written, and there is no post-cluster or post-article report showing what the pipeline decided and why. Google Keyword Planner credentials are not yet configured.

---

## Scope

Four additive phases. Each phase is non-breaking — the pipeline continues to function at full capability throughout. Hallucination prevention (fact verifier redesign) is out of scope here and will be spec'd separately; Phase 4 includes a forward-compatible placeholder for it.

---

## Architecture Overview

All data already exists in the pipeline state database. No new agents are added. No existing agent is modified. All changes are:

- **Route handlers** — pass additional state keys to existing or new templates
- **Templates** — new HTML sections using Chart.js (already loaded via CDN)
- **New routes** — cluster report, article report, KP setup guide

Data flow that this spec surfaces (already produced, not yet displayed):

```
INTELLIGENCE_BRIEF  ──► intelligence page (new sections 09–11)
                    ──► cluster report (section A, B, C, D)
                    ──► articles list (SEO targeting panel)
                    ──► article report (section A, B, C)

RESEARCH_DATA       ──► articles list (article_seo_briefs lookup)
                    ──► article report (snippet_directive verbatim)

articles DB table   ──► article report (quality results)
verification_queue  ──► article report (flagged items)
```

---

## Phase 1 — Intelligence Page Extensions + Keyword Planner Setup

**Constraint:** Fully buildable and deployable in ~1 hour. Zero pipeline changes.

### 1.1 Route change — intelligence page

File: `orchestrator.py` (intelligence page route, currently passes `intel=competitor_data`)

Add: also fetch `INTELLIGENCE_BRIEF` from pipeline state for the same `run_id` and pass it as `intel_brief` to the template. If `INTELLIGENCE_BRIEF` is absent (older runs), pass `intel_brief=None` — template renders gracefully empty for new sections.

### 1.2 Template changes — `templates/_intelligence.html`

Append three new sections after Section 08 (Competitor Deep Dive).

---

**Section 09 — Snippet Sniper**

Render only if `intel_brief` and `intel_brief.snippet_sniper` is non-empty.

- **Chart:** Chart.js horizontal bar chart. Y-axis: query strings (truncated to 40 chars). X-axis: sniper score 0–100. Bar colours: score ≥70 → `var(--c-bad)` (red, high priority), 40–69 → `var(--c-warn)` (amber), <40 → `var(--border-strong)` (grey). Height: 30px per bar, min 200px.
- **Table below chart:** columns: Query | Competitor | Their Pos | Snippet length | Sniper score | Format | Strategy
  - Sniper score rendered as a coloured badge (same colour logic as chart)
  - Strategy column: first 80 chars + "…" — clicking the row expands inline to show full strategy text
  - Rows sorted by sniper_score descending (already sorted from engine)
- **Empty state:** "No featured snippets found for this topic — all queries are open."

---

**Section 10 — Schema Vacuums**

Render only if `intel_brief` and `intel_brief.schema_vacuums` is non-empty.

- **Callout stat card** at top: "N queries with zero structured data — publish with correct schema and own the rich result uncontested."
- **Table:** Query | Recommended Schema | AEO Score | Opportunity | Action
  - AEO score: rendered as mini bar (same `aeo-score-bar` CSS class already in the page)
  - Opportunity badge: high → `pill-bad`, medium → `pill-warn`, low → `pill`
  - Recommended Schema: monospace pill (HowTo / FAQPage / ItemList / Article)
- **Empty state:** "No schema vacuums found — competitors already use structured data on all tracked queries."

---

**Section 11 — Keyword Volumes**

Render only if `intel_brief` and `intel_brief.keyword_volumes` is non-empty.

- **Source banner** (rendered before table):
  - If `intel_brief.volume_source` contains "proxy" → amber banner: "Volumes are enhanced proxy estimates based on search behaviour benchmarks. Set up Google Keyword Planner credentials to get real monthly data. [Setup guide →]" (links to `/admin/kp-setup`)
  - If `intel_brief.volume_source` contains "Keyword Planner" → green badge inline with section header: "Google Keyword Planner ✓"
- **Table:** Keyword Group | Primary Keyword | Volume Range | Avg Monthly Searches | Competition | Source
  - Volume Range: monospace pill (e.g. `1K-10K`)
  - Avg Monthly Searches: formatted with commas
  - Competition: low → `pill-good`, medium → `pill-warn`, high → `pill-bad`
  - Source: `proxy` → amber `pill`, `Google Keyword Planner` → green `pill-good`, `Google Keyword Planner (cached)` → green `pill-good` with "(cached)" suffix

### 1.3 New route — `/admin/kp-setup`

New GET route in `orchestrator.py`. No auth required beyond the existing session check. Renders a new template `templates/_kp_setup.html`.

**Template content:**

Step-by-step guide with 5 numbered steps, each in a card:

1. **Google Ads Account** — confirm you have a Google Ads account (standard or MCC). Link to ads.google.com. Note: zero ad spend required.
2. **Apply for Developer Token** — in Google Ads → Tools → API Centre → apply for Basic Access. Approval is usually instant for internal/non-commercial use.
3. **OAuth 2.0 Credentials** — in Google Cloud Console, create an OAuth 2.0 Client ID (Desktop app type). Download the JSON. Note the `client_id` and `client_secret`.
4. **Generate Refresh Token** — paste and run the provided Python snippet (included verbatim in a `<pre>` block) which opens a browser OAuth flow and prints the `refresh_token`.
5. **Set env vars and restart** — add to `.env`:
   ```
   GOOGLE_ADS_DEVELOPER_TOKEN=...
   GOOGLE_ADS_CLIENT_ID=...
   GOOGLE_ADS_CLIENT_SECRET=...
   GOOGLE_ADS_REFRESH_TOKEN=...
   GOOGLE_ADS_CUSTOMER_ID=...
   ```
   Then `pip install google-ads` if not installed, restart the server.

**Live status panel** at bottom of page: calls `GET /admin/kp-status` (new JSON endpoint) which checks `os.environ.get()` for each of the 5 vars and whether `google.ads` is importable. Returns `{vars: {VAR_NAME: bool}, library_installed: bool}`. Page renders a green/red indicator per item.

---

## Phase 2 — Per-Article SEO Targeting Panel

**Constraint:** Pure template + route data additions. No pipeline code changes.

### 2.1 Route change — articles list

File: `orchestrator.py` (articles list route)

After fetching articles from DB, also fetch `RESEARCH_DATA` from pipeline state. Extract `article_seo_briefs` list. Build lookup dict: `seo_briefs = {brief["article_id"]: brief for brief in article_seo_briefs}`. Pass as `seo_briefs` to `_articles.html`.

Note: `brief["article_id"]` is the article's string DB id (e.g. `"art-xyz789"`), matching the `id` field on each article record — not an integer. Verify the join key matches before rendering.

If `RESEARCH_DATA` is absent or has no `article_seo_briefs`, pass `seo_briefs={}` — template degrades gracefully.

### 2.2 Template changes — `templates/_articles.html`

Below the existing keyword line in each article card, add a collapsible SEO Targeting section.

**Toggle button:**
```html
<button onclick="toggleSeoPanel('{{ a.id }}')" class="btn-small">
  ▶ SEO Targeting
</button>
```

**Panel (hidden by default, `display:none`):**

Four columns in a 2×2 grid:

**Target (top-left):**
- Primary keyword in monospace
- Volume range badge (e.g. `1K-10K`) — colour: green if ≥1K, amber if 100–999, grey if <100
- Source indicator: small "(proxy)" or "(KP)" suffix in muted text

**Format (top-right):**
- Schema type pill: HowTo / FAQPage / Article / ItemList
- Snippet format pill: numbered-steps / bulleted-list / definition-paragraph / comparison-table / paragraph

**Competitor (bottom-left):**
- Competitor domain in monospace (red text)
- Sniper score gauge: coloured 0–100
- Their snippet: truncated to 100 chars in italic muted text
- Position badge (#1–10)

**PAA Questions (bottom-right):**
- Count badge: "N PAA questions"
- First 2 questions listed as small text
- "+N more" if >2

**Degraded state:** if `a.id` not in `seo_briefs` → show grey notice: "No SEO brief for this article. Rerun Layer 2 with Intelligence Engine active to enrich."

---

## Phase 3 — Post-Cluster Intelligence Report

### 3.1 New route — `GET /runs/{run_id}/cluster-report`

File: `orchestrator.py`

Fetches from pipeline state: `INTELLIGENCE_BRIEF`, `KEYWORD_MAP`, `COMPETITOR_DATA`, `CLUSTER_PLAN` (Content Architect output).

Renders `templates/_cluster_report.html` with all four sections.

### 3.2 New route — `GET /runs/{run_id}/cluster-report/download`

Same data, renders the same template with `download=True` flag → template outputs a self-contained HTML file (all CSS inlined, Chart.js loaded from CDN — requires internet connection to view charts, but content is readable without it). Response header: `Content-Disposition: attachment; filename=cluster-report-{run_id[:8]}.html`.

### 3.3 New template — `templates/_cluster_report.html`

**Header:** Topic + run_id + date generated + tenant badge (AllDoors / Vault).

**Section A — Intelligence Summary**
- Pulls `INTELLIGENCE_BRIEF.summary` (the one-line summary already generated by the engine)
- 4 stat cards: high-priority snippet targets | schema vacuums | AEO quick wins | volume source
- Top 3 snippet sniper targets listed with scores

**Section B — Keyword Priority Decisions**
- Horizontal bar chart (Chart.js): one bar per keyword group, sorted by `content_brief_signals[n].priority`. Bar colour gradient from green (high priority) to grey (lower).
- Below chart: table showing for each group: Group Name | Priority Score | Volume Range | Intent | Competition | Why prioritised (opportunity_score + volume + AEO combined)

**Section C — Article Cluster Plan**
- One card per article (from `CLUSTER_PLAN.articles`): Title | Type badge | Primary keyword | Schema type | Competitor to beat (domain + sniper score) | Word count target
- Arranged in hub-first order (hub card full width, spoke cards in 2-col grid below)

**Section D — What We Inferred From Competitors**
- Pulls `COMPETITOR_DATA.analysis`: coverage_gaps, quick_wins, dominant_competitors
- Coverage gaps rendered as the existing gap cards (same CSS)
- One paragraph per dominant competitor: "We found [domain] ranking on [N] queries. Their average position is [X]. Their content type is predominantly [type]. Their weakest queries: [list]."

**Entry point:** "Cluster Report →" button added to the Layer 2 completion panel in the main pipeline view (`templates/index.html` or wherever the Layer 2 status is shown). Visible only when `CLUSTER_PLAN` exists in state.

---

## Phase 4 — Post-Article Feedback Report

### 4.1 New route — `GET /runs/{run_id}/articles/{article_id}/report`

File: `orchestrator.py`

Fetches:
- Article record from DB (all fields)
- `RESEARCH_DATA.article_seo_briefs` — finds entry matching `article_id`
- `verification_queue` rows for this article from DB (existing table)
- `INTELLIGENCE_BRIEF.keyword_volumes` for volume lookup

Renders `templates/_article_report.html`.

### 4.2 New template — `templates/_article_report.html`

**Header:** Article title + type badge + run link + "← Back to articles" link.

**Section A — Mission Brief**
What this article was designed to achieve. Reads from matched `article_seo_briefs` entry:
- Primary keyword (large, prominent)
- Volume range + estimated monthly searches + source badge
- Schema type + snippet format — displayed as "Write a [snippet_format] using [schema_type] schema"
- Competitor to beat: domain + position + sniper score + their snippet text verbatim in a quoted block
- AEO opportunity score

If no SEO brief matched: grey card — "This article was written before the SEO Intelligence Engine was active. No targeting data available."

**Section B — Keywords Targeted**
- Primary keyword pill (accent colour)
- Supporting keywords as grey pills
- Full keyword group name as header

**Section C — SEO Directives Given to Writer**
The `snippet_directive` field verbatim in a `<pre>` monospace block. PAA questions listed as a numbered list. This makes the writer's instructions fully auditable — visible evidence of what the LLM was told to do.

**Section D — Quality Results**
- Fact check score: rendered as a fraction (e.g. `0.72` → "72/100") with a colour-coded bar. Label: "LLM confidence score (real source tracing coming in next update)."
- Brand tone score: score out of 10 with bar
- Readability score (Flesch-Kincaid) with label
- Word count vs target: `1,842 / 2,000 words` — green if within 10%, amber if within 20%, red if off by >20%
- Rewrite iterations: badge (0 = passed first time, 1–2 = normal, 3 = hit limit). Derived by querying `article_history` for rows where `article_id` matches and `stage='rewriter'`, then counting rows. No stored field — count at render time.

**Section E — Flagged Items** *(forward-compatible)*
Renders rows from `verification_queue` where `article_id` matches. Each row: claim text | flag type | resolution status | resolve button (calls existing `resolve_verification()` in sqlite_ops).

If `verification_queue` is empty for this article: grey notice — "No flagged claims. When the fact verifier redesign ships, per-claim source tracing will appear here."

This section requires zero changes when the P0 fact verifier redesign ships — it will automatically populate once the redesign populates `verification_queue` per-claim.

**Entry point:** "Report →" link added next to the "Edit" button in each article card in `_articles.html`.

---

## Non-Goals (Explicitly Out of Scope)

- Cross-run aggregation / Intelligence Hub (Approach B — future work)
- Hallucination prevention / fact verifier redesign (separate spec)
- Google Search Console integration (deferred unlock)
- Weekly Intelligence Digest (deferred unlock)
- Topical Authority Scoring (deferred unlock)
- Any changes to pipeline agents or graph nodes

---

## Phased Delivery Summary

| Phase | Files changed | Est. effort | Ships |
|---|---|---|---|
| 1 | `orchestrator.py` (+2 routes), `_intelligence.html` (+3 sections), `_kp_setup.html` (new) | ~1 hour | Tonight |
| 2 | `orchestrator.py` (+1 data fetch), `_articles.html` (+panel) | 2–3 hours | Next session |
| 3 | `orchestrator.py` (+2 routes), `_cluster_report.html` (new) | 3–4 hours | Next session |
| 4 | `orchestrator.py` (+1 route), `_article_report.html` (new), `_articles.html` (+link) | 3–4 hours | Next session |

Each phase is independently deployable. Phases 3 and 4 can be parallelised if desired.

---

## Open Questions (Resolved)

- **KP credentials status:** Being set up as part of Phase 1 (setup guide built in Phase 1).
- **Approval gate for pre-article targeting:** Informational only — no gate.
- **Report format:** Both dashboard panels and downloadable HTML.
- **Chart complexity:** Rich interactive charts via Chart.js (already loaded, no new deps).
- **Hallucination prevention:** Separate spec. Phase 4 Section E is forward-compatible placeholder.
