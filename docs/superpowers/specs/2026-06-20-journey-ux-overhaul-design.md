# Journey Page UX Overhaul — Design Spec

**Date:** 2026-06-20  
**Status:** Approved  
**Branch:** local-kb-and-seo-intel

---

## Problem Statement

The Pipeline Journey page (`/runs/{run_id}/journey`) has one critical bug and several UX deficiencies:

1. **Articles sidebar is completely non-functional** — `JSON.stringify()` wraps the article ID in double-quotes, which breaks the `onclick="..."` HTML attribute (same delimiter). The browser silently discards the handler. This causes Stages 4 and 5 to never load.
2. **Stage 1 (Trend)** wastes 4 available data sources — analysis text, AEO scores per query, SERP results summary, and AEO quick wins from `seo_intelligence_engine` — showing only PAA, related searches, and autocomplete.
3. **Stage 2 (Keywords)** shows `estimated_volume` (a text label like "high") instead of real `avg_monthly_searches` numbers from `keyword_volumes`. Column headers are unexplained jargon.
4. **Stage 3 (SERP)** has no explanation of where the data comes from or what AEO score and Opportunity mean.
5. **No tooltip system** — Competition, Opportunity Score, AEO, Intent, PAA, Schema Vacuum are all unexplained. First-time users cannot interpret any metric.
6. **Journey is only accessible via a chip in the sidebar run list** — it should also be a tab in the main run detail page.

---

## Scope

Three files change:

| File | Change type |
|---|---|
| `app.py` | Enrich `/api/journey/{run_id}` response with 6 new fields |
| `templates/_journey.html` | Full rewrite of all JS + CSS |
| `templates/index.html` | Add one Journey tab link |

---

## Global Constraints

- Vanilla JS only — no new frontend libraries
- Pure CSS tooltips — no JS tooltip library
- All agent output fields accessed via `load_agent_output` — no new DB queries
- Template extends `base.html` — no layout changes outside `_journey.html`
- `marked.js` CDN already loaded in the template — can use for markdown rendering

---

## Part 1 — Backend: Enrich `/api/journey/{run_id}`

### New fields added to response

```python
# From trend_scout:
"analysis": trend.get("analysis", {}),          # dict: topic, trend_direction, trend_summary, total_queries_discovered
"aeo_scores": raw_data.get("aeo_scores", []),   # list of {query, score, serp_features, has_featured_snippet, has_ai_overview, competitor_present}
"serp_results_summary": raw_data.get("serp_results_summary", []),  # list of {query, top_results: [{title, link, snippet, position, domain}]}

# From seo_intel:
"aeo_quick_wins": seo_intel.get("aeo_quick_wins", []),  # list of {type, query, opportunity_score, recommended_format, has_featured_snippet, has_ai_overview, competitor_present}
"snippet_sniper": seo_intel.get("snippet_sniper", []),   # list (may be empty)
"volume_source": seo_intel.get("volume_source", ""),     # string: "kp_proxy" | "estimated"
```

These join the existing response keys — no existing keys removed or renamed.

---

## Part 2 — Tooltip System

Pure CSS implementation using `data-tip` attribute:

```css
[data-tip] { position: relative; cursor: help; }
[data-tip]:hover::after {
  content: attr(data-tip);
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  background: #1e293b;
  border: 1px solid #334155;
  border-radius: 6px;
  padding: 7px 12px;
  font-size: 11px;
  color: #e2e8f0;
  white-space: normal;
  min-width: 200px;
  max-width: 320px;
  z-index: 100;
  line-height: 1.5;
  pointer-events: none;
}
```

Applied to: section headers, table column `<th>` elements, all badge instances of Competition / Intent / AEO / Opportunity. The `cursor: help` signals interactivity.

### Tooltip copy (canonical definitions)

| Term | Tooltip text |
|---|---|
| PAA | People Also Ask — the expandable question boxes Google shows under search results. Answering these directly can win a featured snippet position. |
| AEO Score | Answer Engine Optimization score (0–100). A high score means Google has no definitive answer yet for this query — no featured snippet, no AI overview. Writing a clear, direct answer gives you a real shot at winning that slot. |
| Competition | How many established websites are actively targeting this keyword in organic search. Low = fewer competitors, easier to rank. High = authoritative sites dominate; harder to break in without strong authority. |
| Opportunity Score | Composite 0–100 score. Higher is better. Factors: search volume (more searches = better), competition (lower = better), search intent (commercial/informational beats navigational), and SERP feature availability (open PAA boxes, featured snippet slots). |
| Intent | Why someone searches this. Informational = learning. Commercial = comparing options before deciding. Transactional = ready to take action. Navigational = looking for a specific website. |
| Monthly Searches | Average monthly searches from Google Keyword Planner — how many people type this exact phrase per month. Source shown as KP (Keyword Planner) or Est. (LLM estimate when KP is unavailable). |
| Schema Vacuum | A structured data markup type (e.g., FAQPage, HowTo) that competitors are NOT using. Adding it gives Google a clearer signal about your content and can earn rich results in search. |
| Snippet Format | The recommended content format to win a featured snippet. E.g., "Direct-answer paragraph ≤40 words at the top." Google tends to pull structured, scannable answers. |
| Domain Ownership | How many keyword queries in this cluster a domain currently ranks #1 for. High count = this site dominates the search landscape for your topic. |

---

## Part 3 — Stage 1: Trend (full layout)

**Data sources used:** `trend_scout.analysis`, `trend_scout.raw_data.trends`, `trend_scout.raw_data.paa_questions`, `trend_scout.raw_data.aeo_scores`, `seo_intel.aeo_quick_wins`, `trend_scout.raw_data.serp_results_summary`, `trend_scout.raw_data.related_searches`, `trend_scout.raw_data.autocomplete`

**Section order:**

1. **Hero row** — topic name + trend direction badge (▲ Trending up / ▼ Declining / → Stable) + avg interest + peak interest. Direction badge gets tooltip: "Based on Google Trends 12-month data. Trending up = growing search demand. Declining = cooling interest. Stable = consistent volume."

2. **Intelligence summary** — `analysis.trend_summary` rendered as a dark callout block. Labeled "AI Analysis". This is the LLM's interpretation of what the trend data means.

3. **AEO Quick Wins** — from `seo_intel.aeo_quick_wins`. Each win shown as a card: query text + AEO score badge + `recommended_format` text. Labeled "Google Answer Gaps" with tooltip: "Queries where Google has no definitive featured snippet or AI overview yet. Write a focused answer in the recommended format to compete for that position." Shown only if list is non-empty.

4. **People Also Ask** — current pill design, enhanced: each pill shows its AEO score (from `aeo_scores`) as a small badge. Pills with score ≥ 70 are highlighted green (high opportunity). Section tooltip on the header.

5. **What Google Shows Today** — `serp_results_summary`. For each query, show top 3 organic results as compact cards: position badge + title + domain + snippet excerpt. Labeled "Current SERP Landscape" with tooltip: "Top organic results from a live Google search for your topic. This is what your content will compete against."

6. **Related Searches** — current grouped design. Header tooltip: "Queries Google suggests when searching your topic. Shows how people extend or vary the search."

7. **Autocomplete** — current monospace list. Header tooltip: "Phrases Google autocompletes when someone starts typing your topic. Reveals related sub-topics and natural language patterns."

---

## Part 4 — Stage 2: Keywords (full layout)

**Data sources used:** `journeyData.keyword_groups`, `journeyData.keyword_volumes`, `journeyData.volume_source`

**Table columns with tooltips:**

| Column | Tooltip |
|---|---|
| Group | Keyword cluster name — all supporting keywords are variations or sub-topics of the primary keyword. Click to expand. |
| Primary Keyword | The main keyword this article should target. Supporting keywords are woven in naturally. |
| Intent | Why someone searches this. [full tooltip from table above] |
| Monthly Searches | [full tooltip from table above] |
| Range | The volume band from Google Keyword Planner: <100, 100–1K, 1K–10K, 10K–100K, 100K+. |
| Competition | [full tooltip from table above] |
| Opp. Score | [full tooltip from table above] |

**Volume joining logic (client-side):**
```javascript
function getVolume(primaryKeyword) {
  const key = primaryKeyword.toLowerCase();
  return journeyData.keyword_volumes[key] || null;
}
```
If a match exists: show `avg_monthly_searches` formatted as `1,200` with a volume range badge. If no match: show `—` with `Est.` badge.

**Volume source badge** — shown in section header: "Source: Google Keyword Planner" (when `volume_source === "kp_proxy"`) or "Source: LLM Estimate" (otherwise). Tooltip explains the difference.

---

## Part 5 — Stage 3: SERP (layout)

**Data sources used:** `journeyData.serp` (all existing), `journeyData.aeo_quick_wins`

**Additions:**

1. **Data source callout** at top — "This data comes from live Google searches (SerpAPI) run for each keyword cluster when Layer 1 executed. It shows who wins each query today and where content gaps exist."

2. **AEO Quick Wins section** (same component as Stage 1, Section 3) — shown here too for users who land directly on Stage 3.

3. All existing sections kept: Domain Ownership strip, SERP Features table (with row accordions).

**New column tooltips** on SERP features table: Query, Top Domains, Features (tooltip on each badge type — PAA, FS, AI), AEO, Opportunity.

---

## Part 6 — Stage 4: Brief (enhancements)

Once the click bug is fixed, Stage 4 renders. Additions:

- **Priority badge** — `brief.priority` score shown next to article type badge. Tooltip: "Internal priority score (0–100) assigned by the SEO engine. Higher priority articles should be written first."
- **SERP signals matched** — shown as a small stat: "X SERP signals matched." Tooltip: "How many Google SERP features (PAA boxes, snippet slots, etc.) were found for this keyword cluster. More signals = stronger data foundation for the brief."
- **Schema vacuum callout** — if `brief.has_schema_vacuum === true`, show a highlighted card: "Schema opportunity — no competitor currently uses [schema type] markup for this keyword." Tooltip on the term.
- **Beat this target** — `brief.competitor_max_word_count` shown as: "Competitor max: [N] words. Your target: [word_count_target] words." Tooltip: "The longest competitor article for this keyword. Exceeding it with better structure and more complete information generally improves ranking potential."

---

## Part 7 — Stage 5: Article (no changes)

Stage 5 is correct as designed. The only issue was the click bug preventing it from loading. No design changes needed.

---

## Part 8 — Journey tab in run detail page

In `templates/index.html`, in the tab nav div:

```html
<!-- current -->
<a class="tab" href="/runs/{{ run_id }}/interlink">Interlink</a>

<!-- add after -->
<a class="tab" href="/runs/{{ run_id }}/journey">🗺️ Journey</a>
```

Single line addition. Uses the same `<a class="tab">` pattern as Interlink (navigates away rather than lazy-loading inline).

---

## Part 9 — Click bug fix (technical)

**Root cause:** `onclick="selectArticle(${JSON.stringify(a.article_id)})"` produces double quotes inside a double-quoted HTML attribute, which the HTML parser terminates early.

**Fix — event delegation:**

```javascript
// In renderRail(), use data attribute instead of onclick:
`<div class="jny-art-item" data-article-id="${esc(a.article_id)}" id="rail-${esc(a.article_id)}">`

// One listener, set up once after DOMContentLoaded or after first renderRail call:
el('jny-art-list').addEventListener('click', e => {
  const item = e.target.closest('[data-article-id]');
  if (item) selectArticle(item.dataset.articleId);
});
```

**Additional robustness:** Wrap `selectArticle`'s `Promise.all` in try/catch. On failure, show an inline error in Stage 4 instead of silent no-op.

---

## Testing

- `pytest tests/test_journey.py -v` — all 5 existing tests must still pass (API shape didn't break)
- Manual smoke test: click an article → Stage 4 loads brief → Stage 5 loads article content
- Manual: hover every badge and column header → tooltip appears
- Manual: check Stage 1 shows AEO quick wins, analysis callout, SERP results
- Manual: check Stage 2 shows real `avg_monthly_searches` numbers
