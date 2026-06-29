# Pipeline Journey Page — Design Spec
**Date:** 2026-06-20
**Status:** Approved

## Problem

The existing SEO Intelligence page surfaces aggregate data but gives no way to trace the reasoning chain for a specific article: why was this brief generated, which PAA questions feed it, what does the SERP look like for its keywords, and how does that lead to the final article. Max observability requires one page that surfaces the full journey.

## Solution

A two-panel Journey page at `/runs/{run_id}/journey` with a fixed left rail (run info + article list) and a main panel with 5 sequential stage tabs. Stages 1–3 are run-level; stages 4–5 filter to the selected article.

---

## URL & Entry Point

- **Route:** `GET /runs/{run_id}/journey`
- **Template:** `templates/_journey.html`
- **Entry:** Add "Journey" button to the run card row (next to existing "Intelligence" button)
- **Deep-link:** `/runs/{run_id}/journey?article={article_id}` — opens directly to stage 4 for that article

---

## Layout

```
┌─────────────────────────────────────────────────────────────────┐
│  TOPBAR: [Run selector dropdown]              [← back to run]   │
├──────────────────┬──────────────────────────────────────────────┤
│  LEFT RAIL 240px │  MAIN PANEL                                  │
│                  │                                              │
│  Topic chip      │  Stage tabs (sticky):                        │
│  Date            │  [1·Trend] [2·Keywords] [3·SERP]            │
│  Agent cost      │  [4·Brief] [5·Article]                       │
│  ─────────────── │  ─────────────────────────────               │
│  ARTICLES        │  Stage content (scrollable)                  │
│  ─────────────── │                                              │
│  [article list   │                                              │
│   with primary   │                                              │
│   keyword +      │                                              │
│   opp score]     │                                              │
│                  │                                              │
│  Selected =      │                                              │
│  highlighted,    │                                              │
│  filters stage   │                                              │
│  4 + 5           │                                              │
└──────────────────┴──────────────────────────────────────────────┘
```

**Navigation rules:**
- Stages 1–3 show run-level data regardless of article selection
- Stages 4–5 show article-level data; if no article selected they show a "select an article" prompt
- Clicking an article in the left rail while on stage 1–3 does NOT auto-advance (user controls navigation)
- Clicking an article while already on stage 4 or 5 immediately re-filters that stage

---

## Data Sources

All data is read from disk artifacts under `runs/{run_id}/`.

| Stage | Agent dir | Key fields used |
|---|---|---|
| 1 · Trend | `trend_scout/output.json` | `raw_data.paa_questions`, `raw_data.related_searches`, `raw_data.autocomplete`, `raw_data.trends`, `raw_data.serp_results_summary` |
| 2 · Keywords | `keyword_mapper/output.json` | `keyword_groups[]` (group_name, primary_keyword, supporting_keywords, intent, estimated_volume, competition, opportunity_score) |
| 3 · SERP | `competitor_spy/output.json` + `seo_intelligence_engine/output.json` | `raw_results[]`, `serp_ownership[]`, `serp_ownership_map[]` (SERP features, AEO scores) |
| 4 · Brief | `seo_intelligence_engine/output.json` | `content_brief_signals[]` filtered by article's target keywords; `keyword_volumes{}` |
| 5 · Article | DB `articles` table | `content_md`, `outline`, `word_count`, `fact_check_score`, `internal_link_count`, `meta_title`, `meta_description` |

Article-to-brief matching: join on `content_brief_signals[].primary_keyword` matching the article's `target_keywords.primary`.

---

## Stage Panel Specs

### Stage 1 · Trend

- **Hero row:** Input keyword (topic) as large chip, trend direction badge (▲/▼/→), average interest score
- **PAA questions:** Pill grid. Each pill = one question. Clicking a pill expands a tooltip showing which article in this run has that PAA question in its brief (if any). Pill color: green = covered by an article brief, grey = uncovered
- **Related searches:** Tag cloud grouped by inferred theme (office/contact, price, reviews, comparisons). Themes derived from keyword prefix patterns
- **Autocomplete:** Monospace scrollable list, max 30 shown

### Stage 2 · Keywords

- **Keyword groups table:** Columns: Group name | Primary keyword | Intent badge | Est. volume | Competition | Opp. score bar
- Default sort: opportunity_score descending
- Expandable rows: click to show all supporting_keywords as chips
- **Summary callout** at top: the `summary` string from keyword_mapper output

### Stage 3 · SERP

- **Competitor ownership strip** at top: ranked list of domains and how many queries they own
- **SERP features table:** Columns: Query | Top domains (3) | Features (PAA/Snippet/AI badges) | AEO score | Opportunity
- **Raw results accordion:** Clicking any query row expands to show top-5 organic positions (position #, title, URL, snippet snippet)

### Stage 4 · Brief *(article-filtered)*

When article selected:
- **Article hero bar:** title, slug chip, type badge (hub/spoke/faq), word count target
- **Target keywords:** Primary keyword (large) + secondary keyword chips
- **Keyword volumes table:** Each keyword → avg monthly searches + volume_range badge + competition badge
- **PAA to answer:** Numbered list from `paa_questions_to_answer`
- **Brief signals:** Recommended schema, snippet format, opportunity score, AEO opportunity score, competitor to beat (if any)
- **Reasoning callout:** `seo_intelligence_engine.summary` text — explains why this keyword cluster was prioritized

When no article selected:
- Show all `content_brief_signals` as cards, one per keyword group

### Stage 5 · Article *(article-filtered)*

- Requires article selected
- **Stats bar:** word count actual vs target (progress bar), fact check score, internal link count
- **SERP preview:** meta title + meta description rendered as a Google SERP card
- **Two-column layout:** Outline tree (H2/H3) on left | Rendered markdown on right
- **"Open in viewer" button** → `/viewer?run={run_id}&article={article_id}`

---

## Backend API

Single new endpoint — all data assembled server-side:

```
GET /api/journey/{run_id}
```

Returns JSON:
```json
{
  "run": { "id", "topic", "created_at" },
  "articles": [ { "article_id", "title", "slug", "type", "primary_keyword", "opportunity_score" } ],
  "trend": { "paa_questions", "related_searches", "autocomplete", "trends", "serp_results_summary" },
  "keyword_groups": [ ... ],
  "serp": { "ownership_summary", "serp_features_table", "raw_results" },
  "brief_signals": [ ... ],
  "keyword_volumes": { ... }
}
```

Article content fetched separately via existing `/api/viewer/articles/{article_id}`.

Brief matching for a specific article:
```
GET /api/journey/{run_id}/article/{article_id}/brief
```
Returns the matching `content_brief_signals` entry + keyword volumes for that article's keywords.

---

## Implementation Notes

- Template: single `_journey.html` — pure HTML/JS, no framework. Tabs switch visibility of pre-rendered stage divs (no fetch per tab switch except stage 5 article content)
- The `/api/journey/{run_id}` endpoint loads all 4 agent output.json files once and returns everything; no per-stage fetches
- Stage 5 article markdown rendered client-side using the same marked.js already loaded in the output viewer
- Left rail article list populated from the `articles` array in the API response
- The existing `load_agent_output(run_id, agent)` helper in app.py is reused for all 4 agents
- Add "Journey" link to `_runs_list.html` run row (next to existing "Intelligence" `<a>` tag)

---

## Out of Scope

- Editing anything from this page (read-only observability)
- Fact verifier / brand auditor stages (not part of the keyword→brief→article chain)
- Cross-run comparison
