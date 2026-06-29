# SEO Intelligence System — Complete Technical Audit
**AllDoors + Vault Proptech AI Content Pipeline**
**Audit Date:** June 15, 2026
**Based on:** Deep code inspection + Gift Deed run (prun-f378a7c3-2fc) + Indiranagar run (prun-2ce0bed5-7d8)

---

## TABLE OF CONTENTS

1. [Layer 1 — Topic Classification](#1-layer-1--topic-classification)
2. [Trend Scout Agent](#2-trend-scout-agent)
3. [Competitor Spy Agent](#3-competitor-spy-agent)
4. [Intelligence Report](#4-intelligence-report)
5. [Coverage Gap Analysis](#5-coverage-gap-analysis)
6. [Keyword Mapper](#6-keyword-mapper)
7. [Mission Brief / Per-Article SEO Brief](#7-mission-brief--per-article-seo-brief)
8. [Complete Data Flow](#8-complete-data-flow)
9. [Gift Deed Run — Actual Data](#9-gift-deed-run--actual-data)
10. [Indiranagar Run — Actual Data](#10-indiranagar-run--actual-data)
11. [Fundamental Problems — Honest Diagnosis](#11-fundamental-problems--honest-diagnosis)
12. [Proposed UI Funnel Visualization](#12-proposed-ui-funnel-visualization)
13. [Post-Writing Verification — What's Needed](#13-post-writing-verification--whats-needed)

---

## 1. Layer 1 — Topic Classification

### How Input Topics Get Classified

There is a **hard tenant-level branch** at the very start. Entry point: `run_trend_scout()` in `agents/trend_scout.py`. Reads `get_content_domain(tenant_id)` from `config.yaml`:

- `alldoors` → `content_domain: "real_estate"` → calls `classify_topic(topic)`
- `vault_proptech` → `content_domain: "legal_services"` → calls `classify_topic_vault(topic)`

These are completely separate classification functions with different category sets, signal dictionaries, and query generators. Once classified, the entire pipeline routing diverges.

**AllDoors Classification (`classify_topic()`):**
1. Check `BANGALORE_BUILDERS` list (~40 builders) via substring match (lowercased) → adds `"builder"` + populates `detected_builders`
2. Check `BANGALORE_LOCALITIES` list (~200 localities) via substring match (lowercased) → adds `"locality"` + populates `detected_localities`
3. Iterate `TOPIC_CATEGORIES` dict signal keywords against topic string
4. Fallback: if 1–4 words with capital first letter → guess `"locality"`
5. Final fallback: assign `"market"`

**AllDoors taxonomy (8 categories):**

| Category | Signal Keywords |
|---|---|
| `locality` | ~200 Bangalore localities hardcoded |
| `builder` | ~40 Bangalore builders hardcoded |
| `property_type` | apartment, villa, 1bhk, 2bhk, studio, pg, commercial, warehouse |
| `legal` | rera, stamp duty, sale deed, khata, encumbrance, bbmp, tenant, eviction |
| `finance` | home loan, emi, interest rate, capital gains, tax benefit, investment |
| `lifestyle` | restaurants, schools, hospitals, parks, dog friendly, expat |
| `infrastructure` | metro, bmrcl, bmtc, airport, ring road, flyover, traffic |
| `process` | how to buy, guide, checklist, documents required, first time buyer, nri |
| `market` | price trend, forecast, new launch, resale, inventory, 2024/2025/2026 |

**Vault Proptech Classification (`classify_topic_vault()`):**
1. Check `VAULT_BANGALORE_SCHEMES` list → adds `"govt_scheme"`
2. Iterate `VAULT_LEGAL_TOPICS` dict signals
3. Fallback: defaults to `"legal_how_to"`
4. Always returns `is_locality: False`, `is_builder: False`

**Vault taxonomy (5 categories):**

| Category | Signal Keywords |
|---|---|
| `property_document` | ekhata, sale deed, gift deed, encumbrance certificate, mutation, OC |
| `govt_office_process` | bbmp, bda, kaveri, bhoomi, property tax, khata registration |
| `legal_how_to` | how to apply, documents required, step by step, fees, timeline |
| `legal_risk` | bkhata risk, illegal layout, forged documents, benami, power of attorney misuse |
| `govt_scheme` | pmay, bda sites, akrama sakrama, KHB, gruha jyoti |

A topic can match **multiple categories simultaneously** — `is_cross_cutting: True` when `len(categories) > 1`. Cross-cutting topics get query generation from both primary and secondary categories.

### What Happened With the Actual Runs

**"indiranagar" (AllDoors):**
- "indiranagar" is in `BANGALORE_LOCALITIES` → `primary_category = "locality"`, `is_locality = True`
- Query generator: `_generate_queries_locality()` with `loc = "Indiranagar"`
- 6 groups: `core`, `property`, `lifestyle`, `connectivity`, `practical`, `comparison`
- `LOCALITY_NEIGHBORS["indiranagar"]` = `["koramangala", "domlur", "cv raman nagar", "old airport road", "frazer town"]` → comparison queries for top 3
- Autocomplete seeds: `["indiranagar", "Indiranagar Bangalore", "rent in Indiranagar", "Indiranagar property"]`

**"gift deed" (Vault Proptech):**
- "gift deed" matches `property_document` signals → `primary_category = "property_document"`
- Query generator: `_generate_queries_vault_legal()`
- Appends "Bangalore" suffix since "bangalore" not in topic
- 5 groups: `core` (4), `how_to` (4), `official_portals` (3), `fees_timeline` (3), `risks_faqs` (3) = 17 total, capped at 15
- Autocomplete seeds: `["gift deed", "gift deed Bangalore", "gift deed 2026"]`

### All Topics We Can Build Articles For

**AllDoors can handle:**
- Any Bangalore locality (200+ hardcoded, fallback for proper nouns)
- Any Bangalore builder (~40 hardcoded, no fallback)
- Property types: apartment, villa, BHK variants, studio, PG, commercial, warehouse
- Legal: RERA, stamp duty, sale deed, khata, encumbrance, BBMP
- Finance: home loans, EMI, investment, capital gains, tax benefits
- Lifestyle: dining, schools, hospitals, parks, expat living
- Infrastructure: metro, roads, airport, traffic, connectivity
- Process guides: buying guides, checklists, NRI guides
- Market analysis: price trends, forecasts, new launches

**Vault Proptech can handle:**
- Property documents: e-khata, sale deed, gift deed, encumbrance certificate, mutation, OC/CC
- Government office processes: BBMP, BDA, Kaveri, Bhoomi, property tax registration
- Legal how-to guides: applications, document checklists, fees, timelines
- Legal risks: B-khata issues, illegal layouts, document fraud, benami property
- Government schemes: PMAY, BDA sites, Akrama Sakrama, KHB, Gruha Jyoti

**There is no allowlist gate.** Any string is accepted and the pipeline runs. It routes to the closest matching category or fallback.

### Fuzzy Search / Typo Handling

**None. Zero. Not implemented.**

All matching is exact Python `in` substring checks: `if signal in topic_lower`. No `difflib`, `thefuzz`, `fuzzywuzzy`, `Levenshtein`, or any spell-check library exists in the codebase.

The code does lowercase both sides for locality/builder matching, so `"indiranagar"` correctly matches `"Indiranagar"` in the list. But `"indirnagar"` (missing an 'a'), `"Whitfield"`, `"Koramangla"` — all fail silently, fall through to the capital-letter heuristic or `"market"` fallback, and the pipeline runs on wrong classification with no warning to the user.

**This is a real gap.** A user who misspells a locality name gets generic market queries instead of locality-specific content.

---

## 2. Trend Scout Agent

### What It Fetches from SERP and Why

Three distinct types of API calls via `serpapi` Python package (geotargeted: `location: "Bangalore, Karnataka, India"`, `gl: "in"`, `hl: "en"`):

**A. Standard SERP searches (`_search_serp_enhanced()`) — one per generated query:**

| Data Type | Source Field | Why We Fetch It |
|---|---|---|
| Organic results (top 10) | `organic_results` | Competitor presence tracking; who ranks for what |
| People Also Ask (PAA) | `related_questions` | Question-format queries for AEO targeting |
| Related searches | `related_searches` | Long-tail keyword discovery |
| Featured snippet | `answer_box` | AEO gap detection — is there already a definitive answer? |
| AI Overview | `ai_overviews` | AEO gap detection — is AI already answering this? |
| SERP features list | `serp_features` | Structural signals for AEO scoring |
| Knowledge panel, local pack | Various | Content type signals |
| Total results count | `search_information.total_results` | Search volume proxy |

**B. Autocomplete (`_get_autocomplete_enhanced()`) — up to 5 seeds:**
- Uses `engine: "google_autocomplete"` with `gl: "in"`
- Returns list of suggestion strings
- Reveals how users actually type queries — real partial searches in the wild

**C. Google Trends (`_get_google_trends()`) — 2 separate calls:**
- Interest over time: `date: "today 12-m"`, `geo: "IN-KA"` → 12 monthly data points
- Related queries: `data_type: "RELATED_QUERIES"`, `geo: "IN-KA"` → `rising` (up to 15) + `top` (up to 10)

**Total API calls per run:** 15 SERP + 4 autocomplete + 2 Trends = 21 API calls

### Where the Data Gets Stored

**Two storage layers:**

**1. SQLite `api_cache` table (TTL-based caching):**
- SERP results: key `serp_v2:{tenant_id}:{md5(query)}`, TTL 7 days
- Autocomplete: key `autocomplete_v2:{md5(seed)}`, TTL 1 day
- Trends: key `trends_serpapi:{md5(topic.lower())}`, TTL 1 day
- Keyword volumes: key `kp_volumes:{topic_lower_underscored}`, TTL 30 days

**2. Filesystem artifact (`runs/<run_id>/trend_scout/output.json`):**
```
output.topic
output.classification          ← full classification dict
output.raw_data.trends         ← Google Trends result
output.raw_data.paa_questions  ← deduplicated PAA question strings
output.raw_data.related_searches
output.raw_data.autocomplete
output.raw_data.serp_results_summary  ← query, top_results[3], serp_features
output.raw_data.aeo_scores     ← per-query AEO score 0-100
output.analysis                ← LLM analysis JSON
output.competitor_tracker      ← domain → count of SERP appearances
output.serp_calls_used
output.cost_usd
```

### How Trend Scout Data Is Actually Used Downstream

**1. Keyword Mapper** reads `trend_data["raw_data"]` and builds LLM prompt with:
- PAA questions (up to 25)
- Related searches (up to 25)
- Autocomplete suggestions (up to 20)
- AEO scores ≥60 (up to 15) — flagged as high-opportunity
- Intent clusters from LLM analysis (up to 20 queries)
- Content gaps from LLM analysis (up to 10)

**2. SEO Intelligence Engine** reads `trend_data["raw_data"]`:
- `aeo_scores` → builds `aeo_by_query` index; used for SERP ownership map, snippet sniper targets, schema vacuums, AEO quick wins
- `paa_questions` → word-overlap matcher (≥2 shared non-stopwords) assigns PAA to keyword groups; injected into `content_brief_signals`
- `serp_results_summary` → builds `serp_by_query` index for ownership mapping

**3. Content Architect** — only as a FALLBACK when `keyword_groups` is empty. Reads PAA (up to 8) and related searches (up to 8) to create 2 synthetic keyword groups. Degraded-mode path.

**What is NOT used downstream:**
- `competitor_tracker` dict — computed, stored, never read by any downstream agent
- `related_topics_to_explore` — follow-up topic suggestions, never surfaced anywhere

### Google Trends — Rising Queries

**Gift Deed:** Empty array (no rising queries captured)

**Indiranagar rising queries:** `mylari dosa bangalore`, `smash guys indiranagar`, `nothing store bangalore indiranagar`, `mai mai indiranagar`, `vesparo indiranagar`, `quarter peter`, `mezcalita bangalore`, `tropika brewing co` — almost entirely new F&B venues, signals the dining scene as the current high-velocity trend

**How rising queries are used:**
1. Included verbatim in the LLM analysis prompt — model factors them into `trend_direction` and content gap identification
2. Included in `total_queries_found` count
3. Stored in `output.raw_data.trends.rising_queries`

**What is NOT done with rising queries:**
- Not passed to Keyword Mapper separately
- Not added to autocomplete seeds
- Not used in AEO scoring
- A `declining_fast` topic runs identically to a `rising_fast` one in all downstream logic — the trend direction has zero programmatic effect on the pipeline

### Trend Scout LLM Analysis — Exact Prompts

**System Prompt (hardcoded as `ANALYSIS_SYSTEM_PROMPT` in `agents/trend_scout.py`):**
```
You are a search trend analyst for AllDoors, a Bangalore real estate platform
competing with MagicBricks and NoBroker.

Given search data for a topic, analyze and structure the findings into an
actionable intelligence report.

CRITICAL: Your entire response must be a single valid JSON object.

Your analysis must:
1. Identify the overall trend direction
2. Cluster queries by user intent (informational, transactional, navigational, comparative)
3. Identify content gaps — queries that return poor results, have no featured snippets,
   or lack AI overview answers
4. Identify AEO opportunities
5. Map queries to suggested content types (hub, spoke, sub-spoke, FAQ)
6. Flag any seasonal patterns
7. Identify the top 5 highest-priority queries to target first
```

> ⚠️ **Critical Bug:** This system prompt is hardcoded to say "AllDoors" even when running for Vault Proptech. The competitor context ("MagicBricks and NoBroker") is AllDoors-specific. Vault's competitors are `cleartax.in`, `bajajfinserv.in`, etc.

> ⚠️ **Dead Code:** `prompts/trend_scout.md` and `prompts/keyword_mapper.md` are NOT used at runtime. The runtime uses hardcoded constants inside the agent files. These `.md` files are outdated drafts.

**User prompt template (built at runtime):**
```
Analyze this search data for "{seed_topic}" in Bangalore.

TOPIC CLASSIFICATION: Primary type, all categories, detected localities
GOOGLE TRENDS SUMMARY + RAW DATA
PEOPLE ALSO ASK ({n} questions): up to 30
RELATED SEARCHES ({n}): up to 20
AUTOCOMPLETE SUGGESTIONS ({n}): up to 20
TOP AEO OPPORTUNITIES (top 10 by score 0-100)
COMPETITOR PRESENCE: domain → count
SERP FEATURE SUMMARY: feature counts
TOP SERP RESULTS: first 3 per query, top 5 queries
RISING QUERIES FROM GOOGLE TRENDS

Provide a comprehensive analysis. Focus on AEO opportunities and content gaps.
```

**Model:** `claude-haiku-4-5-20251001` (the "bulk" role). Max tokens: 4096.

### How PAA, Autocomplete, and Queries Are Intelligently Processed

**Programmatic processing (no LLM required):**

1. **Deduplication** — all PAA, related searches, autocomplete deduplicated during collection
2. **AEO scoring** per query (`_score_aeo_opportunity()`):
   - Base: 50
   - +15 if no featured snippet
   - +20 if no AI overview
   - +10 if no competitor in results
   - +10 if question-format query
   - +5 if PAA present in SERP features
   - Maximum: 100
3. **Trend proxy extraction** — when Google Trends fails, counts PAA occurrences + scans for "new", "latest", "upcoming", "2026" to estimate trend direction
4. **Query budget management** — `max_serp_calls` default 15, emitted in fixed priority order: `core → property → lifestyle → comparison → how_to → ...`
5. **PAA-to-group matching** — word-overlap (≥2 shared non-stopwords) assigns PAA to keyword groups in SEO Intelligence Engine
6. **Schema/format inference** — rule-based: "how to" → `HowTo`, "best/top" → `ItemList`, "vs" → comparison-table
7. **Snippet sniper scoring** — competitor at position 5+ holding snippet with thin content scores high
8. **Keyword volume enrichment** — Google Ads Keyword Planner API or hardcoded proxies: `high → 3,000/mo, medium → 500/mo, low → 150/mo`

### What Additional Data Would Improve SEO Optimization

Currently missing, high-value additions:
1. **Actual competitor content depth** — scrape competitor articles (Firecrawl/Jina): word count, heading structure, schema usage. Currently only 200-char SERP snippet used
2. **Domain authority / backlink data** — Ahrefs/Moz API to assess displacement difficulty
3. **Google Search Console data** — actual impressions, CTR, position for existing pages
4. **SERP volatility** — track position fluctuation; unstable SERPs are easier to enter
5. **Keyword difficulty scores** — not just volume and competition labels
6. **Content freshness signals** — how recently competitors updated their content
7. **Voice search optimization** — rising queries are often voice-search format ("what is the...")

---

## 3. Competitor Spy Agent

### What It Does With Trend Scout Data

Reads `TREND_DATA` and extracts:
1. `trend_data.get("classification", {})` — topic classification → drives which query template to use
2. `trend_data.get("raw_data", {}).get("paa_questions")` — up to 3 PAA questions → appended as `group: "faq_paa"` probe queries
3. Same PAA questions passed verbatim to LLM synthesis prompt (up to 15)

If no SerpAPI key: falls back to `trend_data.get("competitor_tracker", {})` — Trend Scout's domain appearance counts.

### How SERP Queries Are Formed — Exact Logic

Method: `_build_queries(topic, trend_data)` in `agents/competitor_spy.py` — hard-coded template switch on classification type:

**Locality topics** (7 queries + PAA):
- `{loc} property`, `{loc} apartments`, `{loc} 2bhk for sale`, `buy flat in {loc}`, `{loc} real estate review`, `living in {loc}`, `{loc} property prices {current_year}`

**Legal/Document topics** (10 queries + PAA):
- `{topic} Bangalore`, + registration/process/documents/fees/online/comparison/problems/validity variants

**Builder topics** (7 queries):
- `{builder} reviews`, `{builder} projects Bangalore`, construction quality, delays/complaints, vs Sobha, vs Prestige, is it a good builder

**Default fallback** (10 queries): generic Bangalore/guide/review/process/fees/online variants

**Gift Deed:** 10 legal queries + 3 PAA questions = 13 queries run
**Indiranagar:** 7 locality queries + 3 PAA questions = 10 queries run

### What Competitor Spy Fetches

For each probe query, fetches top-10 organic results via SerpAPI. Records per result:
- `position`, `title`, `link`, `snippet` (200 chars)
- Checks if any of the 4 **hardcoded** competitor domains appear: `magicbricks.com`, `nobroker.in`, `housing.com`, `99acres.com`

If competitor found → adds to `url_inventory`:
- `url`, `title`, `domain`, `position`, `query`, `group`, `snippet[:200]`
- `content_type` (inferred from URL patterns — frequently wrong)
- `estimated_monthly_impressions` (see below)

Queries where zero competitor domains appear → `uncovered_queries`

Then 1 LLM call to synthesize the structured intelligence report.

### Is This the Correct Approach? Honest Assessment

**What's good:**
- Using real SerpAPI results is legitimate competitive intelligence
- Geo-targeting (Bangalore, India) is correct
- Including PAA questions from Trend Scout is sensible for AEO

**What's wrong:**

1. **Competitor domain list is hardcoded** (`["magicbricks.com", "nobroker.in", "housing.com", "99acres.com"]`). These are AllDoors competitors. For Vault Proptech, competitors are `cleartax.in`, `bajajfinserv.in`, `legaldesk.in` — which were appearing in the Gift Deed SERPs but were INVISIBLE to competitor spy unless the tenant config correctly overrides this.

2. **No competitor content is actually read.** Zero URL fetching, zero scraping, zero content analysis. The "competitor strengths/weaknesses" the LLM generates is based purely on URL path patterns and 200-character SERP snippets. It cannot know if the competitor article is 500 words or 5,000 words, well-structured or thin.

3. **Query budget is limited.** 7-10 queries vs. Trend Scout's 15. Competitor Spy partially re-covers ground Trend Scout already covered.

4. **`content_type` classification is heuristic and unreliable.** Checks URL path keywords (`/guide/`, `/blog/`, etc.) — a MagicBricks listing page with "guide" in the URL would be classified as "hub."

**The correct approach would add:**
- Scrape actual competitor URL content (Firecrawl/Jina/Playwright) for word count, structure, schema markup
- Check competitor domain authority (Ahrefs/Moz API)
- Track competitor content freshness (last-modified date)
- Expand competitor domain list dynamically based on who actually appears in SERPs

---

## 4. Intelligence Report

### What Data It Contains

The intelligence report page renders from **two distinct agent outputs**:
- `intel` = competitor_spy output (Sections 01–07)
- `intel_brief` = seo_intelligence_engine output (Sections 08–11)

| Section | Source | Content |
|---|---|---|
| 01 Executive Summary | Competitor Spy LLM | 2-sentence overall summary + 4 stat tiles |
| 02 Monthly Impressions | Competitor Spy computed | Bar chart + table by competitor domain |
| 03 SERP Ownership Map | Competitor Spy LLM or SEO Intel Engine | Per-query winner + opportunity label |
| 04 Coverage Gap Analysis | Competitor Spy LLM | Doughnut chart of covered/uncovered topics |
| 05 Competitor Inventory | Competitor Spy | Per-domain URL table with position, type, impressions |
| 06 AEO Opportunity Matrix | Competitor Spy LLM | PAA questions scored 1–10 |
| 07 Strategic Brief | Competitor Spy LLM | Priority content, quick wins, our advantages, traffic gap |
| 08 Competitor Deep Dive | Competitor Spy LLM | Per-competitor strengths/weaknesses cards |
| 09 Snippet Sniper | SEO Intelligence Engine | Takeover targets with sniper scores |
| 10 Schema Vacuums | SEO Intelligence Engine | Queries with no competitor structured data |
| 11 Keyword Volumes | SEO Intelligence Engine | Volume + source (Keyword Planner / proxy) |

### "Impressions" — What It Actually Is

**This is NOT real traffic data.** It is a rough relative comparison proxy.

The exact calculation (`agents/competitor_spy.py` lines 59-63):
```python
def _estimate_impressions(position: int, query_group: str) -> int:
    ctr = _CTR.get(position, 0.01)   # Sistrix 2023 CTR study
    vol = _VOL.get(query_group, 500)  # HARDCODED FIXED NUMBERS
    return int(ctr * vol)
```

The hardcoded volume proxies (not derived from any data):
```python
_VOL = {
    "core": 2000, "how_to": 1500, "comparison": 600,
    "faq_paa": 800, "official_portals": 700, "fees_timeline": 600,
    "risks_faqs": 500, "long_tail": 300,
}
```

A competitor at position 2 for a `core` query gets: `0.148 × 2000 = 296 "impressions"`. All `core` queries are assumed to have 2,000 monthly searches regardless of actual keyword volume. The totals shown on the dashboard are relative comparison tools, not actual traffic figures.

### Executive Summary — Prompt and Input Data

The Executive Summary is **not a separate LLM call**. It is one field (`"overall_summary": "2 sentences"`) within the full JSON produced by the single synthesis LLM call in Competitor Spy Phase 2.

**Input data the LLM receives:**
- Topic + company name
- Domain hit counts (per domain, count of probe queries where it appeared)
- Domain stats (URLs found, avg position, estimated impressions, content types, best URL)
- Top 40 URLs from inventory (title, domain, position, query, content type, impressions)
- Up to 20 uncovered queries
- Up to 15 PAA questions from Trend Scout
- Total estimated competitor impressions

**How relevant is it?** Directionally useful but low-fidelity. The model has SERP snippet data and URL patterns, not actual content.

**Where is it used downstream?** Displayed on the intelligence report page ONLY. NOT passed to Content Architect, Research Prompt Generator, or Lead Writer. Purely a human-review aid.

### Competitor URL Visit Estimation

Per URL: `CTR(position) × query_volume_proxy(group)` as described above.

The CTR table is from the Sistrix 2023 study: pos 1=28.4%, 2=14.8%, 3=10.3%, etc. The volume proxies are static assumptions. Per-competitor totals = sum of all URL impression estimates for that domain. **Useful for relative comparison only, not absolute traffic.**

### Uncovered Queries — What They Mean and Are They Used?

Uncovered queries = probe queries where **none of the 4 hardcoded competitor domains** appeared in the top-10 organic results.

**Gift Deed uncovered:** "gift deed Bangalore" and "gift deed validity legal"
**Indiranagar uncovered:** "living in Indiranagar"

Displayed in the report as green pills. Business logic: if no major competitor ranks in the top 10, you can enter the SERP without displacing an entrenched incumbent.

**Are they used downstream?** They are passed into the LLM synthesis prompt but are NOT explicitly passed to Content Architect or Lead Writer. They influence the LLM's `priority_content` and `quick_wins` suggestions in the strategic brief (human-readable), but there is no programmatic path that says "write an article specifically targeting this uncovered query first."

### AEO Opportunity — Two Different Systems

There are **two separate AEO scoring systems** that are NOT comparable:

**System 1 — Algorithmic (Trend Scout, 0–100):**
- Base 50 + signals: no featured snippet (+15), no AI overview (+20), no competitor (+10), question-format (+10), PAA present (+5)
- Most reliable signal

**System 2 — LLM-generated (Competitor Spy, 1–10):**
- LLM reads PAA questions, URL inventory, uncovered queries and assigns a score
- No algorithmic basis
- SEO Intelligence Engine normalizes this to 0–100 by multiplying by 10

The AEO Opportunity Matrix in Section 06 shows the LLM-generated 1–10 scores. The AEO Quick Wins in Section 09 are the algorithmic Trend Scout scores. **These are different numbers computed differently and should not be compared.**

### SERP Ownership Map and Schema Vacuum

**SERP Ownership Map:** For each query, shows which competitor won (ranked), their position, and opportunity label (high/medium/low). LLM version assigns labels qualitatively; SEO Intelligence Engine version classifies programmatically: no AI overview + no featured snippet + no competitor = HIGH.

**Schema Vacuum** (`SeoIntelligenceEngine._find_schema_vacuums()`): A query where Trend Scout's SERP features data shows NONE of: `featured_snippet`, `ai_overview`, `faq_results`, `how_to_results`, `rich_snippet`, `knowledge_panel`. Publishing with correct schema.org markup gives an uncontested rich result.

- **Gift Deed:** 0 schema vacuums (all 15 queries had some structured feature)
- **Indiranagar:** 7 schema vacuums — best restaurants, schools near, hospitals near, 2BHK rent, new projects, rent, flat for sale — all recommended `ItemList` or `Article` schema

**How schema vacuums are used:** Flow through `content_brief_signals` → Research Prompt Generator → Lead Writer SEO brief. Lead Writer receives: "SCHEMA VACUUM: no competitor uses {schema} structured data for these queries. Adding correct schema markup is a zero-competition rich-result win." This signal DOES reach the article writing stage.

### The Four Opportunity Scoring Systems — Why They're Incoherent

| Score | Source | Scale | Method |
|---|---|---|---|
| `aeo_scores[].score` | Trend Scout | 0–100 | Algorithmic (5 rule-based signals) |
| `aeo_opportunities[].opportunity_score` | Competitor Spy LLM | 1–10 | Pure LLM inference |
| `keyword_groups[].opportunity_score` | Keyword Mapper LLM | 0–100 | LLM inference |
| `content_brief_signals[].priority` | SEO Intelligence Engine composite | 0–100+ | KW Mapper score + volume bonus + AEO bonus + schema vacuum bonus |
| `sniper_score` | SEO Intelligence Engine | 0–100 | Algorithmic (position + snippet + content type) |
| AEO Matrix X-axis | Opportunity Matrix viz | 0–100 | **Article type proxy — hub=80, spoke=55, NOT real volume** |

The scores visible in different report sections come from different computation paths and are not directly comparable. The most reliable downstream signal is `content_brief_signals[].priority` because it is the composite. The AEO Opportunity Matrix's X-axis ("Search Volume Score") is misleading — it shows all hub articles at X≈80 regardless of actual keyword volume.

### Are Intelligence Report Findings Actually Used in Article Generation?

**Yes, partially. The path:**

1. SEO Intelligence Engine writes `INTELLIGENCE_BRIEF` with `content_brief_signals` (per-keyword-group: schema type, snippet format, PAA questions, competitor to beat, volume, priority)

2. Research Prompt Generator reads `INTELLIGENCE_BRIEF`, builds `article_seo_briefs[]` deterministically (no LLM), stores in `RESEARCH_PROMPT`

3. Lead Writer reads `article_seo_briefs`, builds a `SEO DIRECTIVES` block injected into the writing prompt

**What reaches the Lead Writer:** schema type, snippet format, snippet strategy text (including competitor's current snippet to beat), PAA questions as mandatory H2 headings, schema vacuum instruction, competitor position/domain

**What does NOT reach the Lead Writer:** coverage gap chart, executive summary, competitor deep dive, domain impression charts, uncovered queries list, `our_advantages` list

### Competitor Inventory — Do We Scrape URLs?

**No.** Zero URL fetching anywhere in the codebase. The only data per competitor URL is: URL string + title + 200-char SERP snippet + position. The LLM's "strengths/weaknesses" is inference from URL paths and snippet length.

The `estimated_word_count` field seen in older prompt templates was "rough estimate based on snippet length and page type" — i.e., LLM hallucination presented as data.

### AEO Opportunity Matrix (the Visualization)

The 2-axis scatter chart in `viz/opportunity_matrix.py`:

- **X axis ("Search Volume Score"):** `hub=80, spoke=55, sub_spoke=35, faq=45` + ±10 jitter from `hash(primary_keyword) % 20` — **this is article type, not real search volume**
- **Y axis ("Ease Score"):** taken from Trend Scout `aeo_scores` dict, default 50 if not found
- **Quadrant labels:** top-right = GO NOW, top-left = Quick wins, bottom-right = Strategic, bottom-left = Skip

**The X-axis is misleading.** All hub articles cluster at X≈80 and all spokes at X≈55 regardless of actual keyword volume. A low-volume hub article appears to have "high search volume" simply because it's a hub. The matrix is useful for prioritizing by AEO ease, but the volume dimension is not trustworthy.

### Strategic Brief — All 4 Parts

All generated by the single LLM synthesis call in Competitor Spy:

| Part | Field | Input | Validity |
|---|---|---|---|
| Priority Content to Build | `strategic_brief.priority_content` | URL inventory, uncovered queries, PAA | Directionally valid — based on real SERP data |
| Quick Wins | `strategic_brief.quick_wins` | URL inventory entries with high positions | Directionally valid |
| Our Advantages | `analysis.our_advantages` | Company name + topic only | Unreliable — LLM knows nothing about actual company strengths |
| Est. Monthly Traffic Gap | `strategic_brief.estimated_monthly_traffic_gap` | LLM-hallucinated number | Not reliable — the CTR-proxy `total_competitor_impressions` is more trustworthy |

---

## 5. Coverage Gap Analysis

### Why We Do It

After Layer 2 builds a cluster plan and a research document is uploaded, some outline sections may have zero matching facts in the document. Gap analysis detects this before writing begins and synthesizes supplementary facts to pre-fill those gaps.

### How the Inference Is Generated — Exact Prompt

```
SYSTEM:
You are a research assistant for {tenant} (Bangalore real estate).
Given known facts from a research document and a list of article outline sections
that have insufficient fact coverage, synthesise supplementary facts for those sections.

Rules:
- Only synthesise facts reasonably knowable about this topic in Bangalore.
- Do NOT invent specific statistics, percentages, or report names.
- Use British Indian English: flat not apartment, lakh/crore not million.
- NEVER use em-dashes.
- Return STRICT JSON: {"supplementary_facts": {"article-slug": {"Section Heading": ["fact1", "fact2"]}}}

USER:
Topic: {topic}
KNOWN FACTS FROM RESEARCH DOCUMENT ({n} total, first 60 shown):
{facts_condensed}  ← category: content[:150]
ARTICLES WITH GAP SECTIONS:
{gap_list_json}
For each gap section, provide 2-3 specific, grounded supplementary facts.
```

### Coverage Threshold Logic

- "Critical" sections (headings containing "price", "cost", "rent", "connectivity", "metro", "invest", etc.) → need ≥1 fact
- All other sections → need ≥2 facts
- Matching is pure keyword overlap (words >3 chars from heading vs. fact text) — **no semantic search**

### How Gap Analysis Influences Article Generation

Does NOT influence SEO optimization — all SEO decisions were made in Layer 1.

Influences article generation by:
- Injecting `SUPPLEMENTARY_FACTS` into `PipelineState`
- Lead Writer merges these into `facts_by_section` with `metadata.source = "gap_analysis_synthesised"`
- These appear in the `FACTS FROM OUR KNOWLEDGE BASE` block of the writing prompt

### Current Weaknesses and How to Improve

| Problem | Fix |
|---|---|
| Keyword matching too crude ("metro" in "apply for metro card" matches "Metro Connectivity") | Replace with ChromaDB embedding similarity (already present in codebase) |
| 60-fact truncation — large documents have 340+ invisible facts | Send all facts in batches |
| Synthesized facts have no source tag in final article | Tag as "estimated — verify before publishing" |
| No confidence scoring on synthesized facts | Add plausibility check via separate LLM call |
| Gap detection ignores SEO priority | Weight gap-fill effort by article's AEO priority score |

### The Chart

**There is no chart** generated by `ClusterGapAnalysisAgent` itself. Any visualization is built by the dashboard reading the artifact. No chart-rendering code exists inside the agent.

---

## 6. Keyword Mapper

### What It Does

Takes all raw search signals from Trend Scout + Competitor Spy and calls the LLM **once** to organize everything into **4–10 keyword groups**. Each group becomes one piece of content.

**Input payload:**
- PAA questions (up to 25)
- Related searches (up to 25)
- Autocomplete suggestions (up to 20)
- High-AEO queries (score ≥60, up to 15)
- Intent clusters from Trend Scout LLM analysis (up to 20 queries)
- Content gaps from Trend Scout LLM analysis (up to 10)
- Competitor coverage counts and uncovered queries

**Output per keyword group:**
```json
{
  "primary_keyword": "string",
  "supporting_keywords": ["string", ...],
  "intent": "informational|transactional|navigational|comparison",
  "estimated_volume": "high|medium|low",
  "competition": "low|medium|high",
  "opportunity_score": 0-100
}
```

**System prompt (hardcoded in `agents/keyword_mapper.py`):**
```
You are a senior SEO strategist analyzing keyword data for Bangalore real estate content.

Your job: take raw search data (PAA questions, related searches, autocomplete suggestions,
competitor coverage) and organize it into 4-10 cohesive KEYWORD GROUPS that should each
become a distinct piece of content.

CRITICAL: You MUST produce at least 5 keyword groups. Do not return an empty array.
Return STRICT JSON only.
```

### How Keyword Mapper Differs From the Intelligence Report

| | Keyword Mapper | SEO Intelligence Engine |
|---|---|---|
| **LLM calls** | 1 (core function) | 0 (pure data analysis) |
| **Input** | Raw SERP signals | Keyword groups from Mapper |
| **Output** | Organized topic groups (WHAT to write) | Tactical per-group directives (HOW to write) |
| **Scores** | LLM-generated opportunity_score | Composite algorithmic priority |
| **Schema/format** | None | Schema vacuums, snippet format, schema type |
| **Competitor data** | Coverage counts only | Specific URL to beat with sniper score |
| **Volume** | high/medium/low labels | Actual numbers from Keyword Planner |

### Known Problems

1. **`prompts/keyword_mapper.md` is dead code.** Runtime uses hardcoded `SYSTEM_PROMPT` constant. The two define incompatible output schemas.
2. **Multi-path extraction fallbacks** indicate the Trend Scout output shape isn't formally contracted.
3. **Opportunity scores are LLM-generated** at this stage — not grounded in volume or AEO data until the SEO Intelligence Engine composite.
4. **Critical architectural gap:** SEO Intelligence Engine output is NOT fed back to Content Architect. Content Architect only reads the Keyword Mapper output. This means cluster design (article types, word counts, structure) is made without knowing which groups have the highest priority scores, schema vacuums, or snippet opportunities.

### How Keyword Mapper Output Flows Into Articles

1. `keyword_groups[]` → **Content Architect** (primary design input): full `kw_map` JSON embedded in prompt. LLM designs one article per group, assigns type (hub/spoke/sub_spoke/faq) and word count.
2. `keyword_groups[]` → **SEO Intelligence Engine**: cross-referenced with raw signals to produce per-group tactical directives
3. `keyword_groups[:5]` → **FAQ Architect**: context for generating FAQs
4. Per-article `target_keywords` (from group primary + supporting keywords) → **Lead Writer**: keyword density and semantic coverage targets

---

## 7. Mission Brief / Per-Article SEO Brief

### There Is No Single "Mission Brief" Entity

The concept exists across two documents:

1. **Cluster-level article spec** (from Content Architect): title, type, slug, target word count, H2/H3 outline, internal links — structural brief
2. **Per-article SEO brief** (from Research Prompt Generator `_build_article_seo_brief()`) — tactical writing instruction set, the closest thing to a "mission brief"

### All Fields in the Per-Article SEO Brief

```
article_id
title
article_type           (hub|spoke|sub_spoke|faq)
primary_keyword
supporting_keywords
recommended_schema     (HowTo|FAQPage|ItemList|Article)
snippet_format         (numbered-steps|bulleted-list|definition-paragraph|comparison-table|paragraph)
paa_questions_to_answer  (from SEO Intelligence Engine + first 3 FAQs)
has_schema_vacuum      (bool)
aeo_opportunity_score  (max AEO score for this keyword group, 0-100)
est_monthly_searches   (from Keyword Planner or proxy)
volume_range           (<100 | 100-1K | 1K-10K | 10K-100K | 100K+)
volume_source          (Google Keyword Planner | enhanced proxy)
competitor_to_beat     {domain, url, position, sniper_score, their_snippet, strategy}
snippet_directive      (plain-English writing instruction)
```

### This Is NOT LLM-Generated

The per-article SEO brief is built deterministically by `_build_article_seo_brief()` — pure Python assembling fields from the matched `content_brief_signal` and article record. No LLM is involved. The single LLM call in Research Prompt Generator produces the master Perplexity research prompt, not the per-article briefs.

**Matching logic:** `_match_article_to_signal()` finds the best-matching `content_brief_signal` by word-intersection count between the article title and signal's `primary_keyword + group_name`. Simple word overlap, not semantic matching.

---

## 8. Complete Data Flow

```
START: User inputs topic string
  ↓
LAYER 1 (fully automated):
  ↓
  Trend Scout
    15 SERP + 2 Trends + 5 autocomplete + 1 LLM (Haiku)
    → Writes TREND_DATA to PipelineState
    → Caches SERP results in SQLite api_cache (7-day TTL)
  ↓
  Competitor Spy
    7–13 SERP + 1 LLM (Sonnet/Opus "architect" role)
    → Writes COMPETITOR_DATA to PipelineState
  ↓
  Keyword Mapper
    0 SERP + 1 LLM call
    Reads: TREND_DATA + COMPETITOR_DATA
    → Writes KEYWORD_MAP to PipelineState
  ↓
  SEO Intelligence Engine
    0 SERP + 0 LLM (optional Keyword Planner API)
    Reads: TREND_DATA + COMPETITOR_DATA + KEYWORD_MAP
    Builds: SERP ownership map, snippet snipers, schema vacuums,
            AEO quick wins, keyword volumes, content_brief_signals
    → Writes INTELLIGENCE_BRIEF to PipelineState
  ↓
HUMAN GATE: Review intelligence report, approve to continue
  ↓
LAYER 2:
  ↓
  Content Architect
    1 LLM call
    Reads: KEYWORD_MAP (primary) + ChromaDB (top-10 KB facts) + NetworkX (existing articles)
    ⚠️ DOES NOT READ INTELLIGENCE_BRIEF
    → Creates cluster + articles in SQLite
    → Writes CLUSTER_PLAN to PipelineState
  ↓
  FAQ Architect
    1–2 LLM calls
    Reads: CLUSTER_PLAN + KEYWORD_MAP
    → Writes FAQs to SQLite + FAQ_PLAN to PipelineState
  ↓
  Research Prompt Generator
    1 LLM call (master Perplexity prompt)
    Reads: CLUSTER_PLAN + FAQ_PLAN + INTELLIGENCE_BRIEF
    Builds article_seo_briefs[] deterministically (no LLM)
    → Writes RESEARCH_PROMPT + article_seo_briefs to PipelineState
    → Stage → "awaiting_research_doc"
  ↓
MANUAL STEP: User runs master_research_prompt in Perplexity, uploads result document
  ↓
  Ingestion
    N LLM calls (per chunk) + batch plausibility checks
    → Chunks document → extracts facts → checks plausibility
    → Writes facts to SQLite + embeddings to ChromaDB + NetworkX graph
    → Writes INGESTED_FACT_IDS to PipelineState
  ↓
  Gap Analysis
    1 LLM call
    Reads: CLUSTER_PLAN from PipelineState
    Reads: facts WHERE run_id = ? from canvas.db
    → Detects outline sections with insufficient fact coverage
    → Synthesizes supplementary facts for gaps
    → Writes SUPPLEMENTARY_FACTS to PipelineState
  ↓
LAYER 3 (per article, quality loop):
  ↓
  Lead Writer
    1–2 LLM calls per article (+1 extension if too short)
    Reads: article spec + RESEARCH_PROMPT (article_seo_briefs) + INGESTED_FACT_IDS
    If INGESTED_FACT_IDS present: SQL get_facts_by_run() ← bypasses global ChromaDB entirely
    If not: ChromaDB vector search per outline section
    Merges SUPPLEMENTARY_FACTS into KB facts
    Injects SEO DIRECTIVES block (schema, snippet format, competitor to beat, PAA questions)
    → Produces article markdown with [Source: ...] citation tags
    → Strips citations → clean version
    → Writes clean + cited versions to SQLite
  ↓
  Fact Verifier
    1 LLM call
    Checks [Source: ...] claims against KB facts
    Scores: sourced / unsourced / conflicting
    Computes overall fact_check_score
  ↓
  Brand Auditor
    1 LLM call
    Scores brand alignment, readability, specific signals
    Decides needs_rewrite: true/false
  ↓
  Supervisor (no LLM)
    If scores below threshold → Rewriter
    Else → Meta Tagger
  ↓
  Rewriter (if needed)
    1 LLM call
    Applies brand + style fixes only (NOT fact fixes)
    → Loops back to Fact Verifier
  ↓
  Meta Tagger
    1 LLM call
    → Produces meta_title, meta_description, schema JSON-LD, focus keywords
  ↓
  → Next article OR END
  ↓
Post-L3: Export to data/published_articles/ + Link Engine interlinker
```

### Data That Is Collected But Never Used

| Data | Collected By | Never Used By |
|---|---|---|
| `OPPORTUNITY_MATRIX` StateKey | — (never written) | Any agent |
| `ARTICLE_BRIEFS` StateKey | — (never written) | Any agent |
| Trend Scout `competitor_tracker` dict | Trend Scout | Any downstream agent (Competitor Spy rebuilds its own) |
| Trend Scout `related_topics_to_explore` | Trend Scout LLM analysis | Any agent or UI |
| Competitor Spy `our_advantages` list | Competitor Spy LLM | Lead Writer, Content Architect |
| Content Architect `linking_matrix` | Content Architect | Any automated linking |
| Rising queries from Google Trends | Trend Scout | Any programmatic logic |
| Organic result snippets (beyond sniper target) | Competitor Spy | Any downstream agent |
| AEO Opportunity Matrix X-axis volume | Opportunity Matrix viz | Anything real — it's article type, not data |

### The Run-Scoped KB Gap

When `INGESTED_FACT_IDS` is present in state (i.e., a research document was uploaded), the Lead Writer uses `get_facts_by_run()` SQL and **bypasses ChromaDB entirely**. This means the global knowledge base (facts from all previous research documents across all runs) is invisible to the writer. If the research doc is thin on a topic but the global KB is rich from a prior similar run, those global facts are never consulted.

---

## 9. Gift Deed Run — Actual Data

**Run:** prun-f378a7c3-2fc | Topic: gift deed | Tenant: vault_proptech | Date: 2026-06-10
**Cost:** ~$0.09 total | **API calls:** 28 SERP + 5 autocomplete + 2 Trends + ~8 LLM calls

### Trend Scout Data

- **Google Trends:** Average interest 2.6 → recent 34.8 (13x spike), `rising_fast`, seasonal: yes
- **15 SERP queries run:** gift deed Bangalore, what is gift deed, gift deed meaning, gift deed Karnataka, how to apply/get/kaveri/bhoomi/bbmp, documents required, fees/stamp duty, how long it takes, problems/issues
- **37 PAA questions** (selected): disadvantages of gift deed, how to do in Bangalore, how much tax-free, which is more powerful gift deed or will, procedure/fee/charges in Karnataka, is e-khata mandatory, can parents take back gifted property, how to challenge in court, latest Supreme Court judgement on cancellation
- **41 autocomplete suggestions:** gift deed stamp duty, format, online bangalore, property bangalore, registration charges, kaveri online, bhoomi portal, BBMP, vs will
- **162 total queries discovered**
- **Rising queries:** empty array

### Competitor Spy Data

- **13 probe queries run** (10 legal + 3 PAA)
- **Competitors found:**
  - cleartax.in: 5 URLs, avg position 2.2, ~869 est. impressions/mo
  - nobroker.in: 3 URLs, avg position 5.7, ~170 est. impressions/mo
  - bajajfinserv.in: 2 URLs, avg position 5.0, ~253 est. impressions/mo
  - brigadegroup.com: 1 URL, position 1, ~170 est. impressions/mo (blog, not portal)
  - housing.com: 1 URL, position 7, ~16 est. impressions/mo
- **Uncovered queries:** "gift deed Bangalore" + "gift deed validity legal" — ZERO major competitor presence on these

### Intelligence Report

- **20 AEO quick wins identified**
- **0 schema vacuums** (all 15 queries had some structured SERP feature)
- All 15 queries have AI Overviews and PAA boxes but **zero featured snippets held by competitors**
- **Top AEO targets (algorithmic, 0-100):**
  1. "How to do gift deed in Bangalore?" — 90
  2. "What is the validity of a gift deed?" — 90
  3. "Which is more powerful, gift deed or will?" — 80
  4. "Can a property be sold after a gift deed?" — 80
  5. "Is a family tree required for gift deed in Karnataka?" — 70
- **Total estimated competitor impressions:** ~1,478/month

### Keyword Mapper — 9 Groups

| Group | Primary KW | Volume | Opp Score |
|---|---|---|---|
| Gift Deed in Bangalore | gift deed Bangalore | <100 | 82 |
| Gift Deed Costs & Stamp Duty | gift deed stamp duty | 3,600/mo | 80 |
| Gift Deed Process & Procedure | gift deed procedure | 140/mo | 79 |
| Gift Deed Fundamentals | what is gift deed | 880/mo | 78 |
| Gift Deed Online & Digital | gift deed online | low | 77 |
| Gift Deed Requirements | gift deed documents required | 110/mo | 76 |
| Gift Deed Format & Templates | gift deed format | 3,600/mo | 75 |
| Gift Deed vs Will | gift deed vs will | 210/mo | 74 |
| Gift Deed Disadvantages | disadvantages of gift deed | 30/mo | 73 |

### 12 Articles Planned

- **Hub:** "Gift Deed in Bangalore: Complete Guide to Property Transfer Process" (2,800 words)
- **7 Spokes:** What is Gift Deed (2,500w), Procedure step-by-step (1,800w), Stamp duty/charges (1,700w), Documents required (1,600w), Online Kaveri (1,650w), Format/template (1,550w), vs Will (1,750w)
- **2 Sub-spokes:** Eligibility/blood relatives (1,200w), Daughters/money transfer (1,100w)
- **1 FAQ megapage:** 50+ questions (2,000w)
- **72 FAQs generated** across all 12 articles
- Full internal linking matrix generated

### Article Quality — Critical Failure

**Only 1 of 12 articles went through the full quality pipeline:** art-f1c36e1a-db2 = "Gift Deed for Daughters and Money Transfer" (sub_spoke — the lowest priority article in the cluster).

**Fact Verifier Results:**
- Total claims: 24
- Sourced correctly: 8 **(33%)**
- Unsourced: 5 (21%)
- **Conflicting with KB: 11 (46%)**
- **Overall fact score: 0.333 — EXTREMELY POOR**

**Critical errors in the published article:**

| Claim in Article | Correct KB Fact |
|---|---|
| "1% stamp duty for family gifts in Karnataka" | FIXED amount ₹1,000–₹5,000 depending on local body — NOT a percentage |
| "Total registration ≈ 1% stamp duty plus ₹500–₹1,000 registration fee" | Total stamp duty + registration in Bangalore is 7.6% |
| "Registration takes 7–10 working days" | Kaveri 2.0 in-office registration: 30–60 minutes; registered copy within a few days |
| "₹100 for amounts up to ₹5 lakh stamp paper" | Karnataka family gift deed stamp duty is ₹1,000 fixed |
| "4-month deadline to register" | Unsourced — no KB backing |
| "Registration not mandatory below ₹50,000" | Unsourced — no KB backing |

**Brand Auditor:** Score 4.9/10, FAILED. Readability NEEDS_IMPROVEMENT (FK 38.0, Fog 9.9). Knowledgeable signal 2/10. Rewriter applied 13 brand/style fixes but zero fact fixes.

**The other 11 articles** (including the hub and 7 high-value spokes) exist as .md files but were **not written by the lead_writer in this pipeline run** and went through zero fact verification.

---

## 10. Indiranagar Run — Actual Data

**Run:** prun-2ce0bed5-7d8 | Topic: Indiranagar | Tenant: alldoors | Date: 2026-06-10

### Trend Scout Data

- **Google Trends:** Average interest 84.9/100, direction: `stable`, seasonal: no
- **Rising queries (new F&B venues):** Vesparo, Quarter Peter, Mezcalita, Mai Mai, Tropika Brewing Co, mylari dosa bangalore, smash guys indiranagar, nothing store bangalore indiranagar — signals dining scene as current high-velocity trend
- **Top queries by volume:** restaurants indiranagar, indiranagar metro station, cafes in indiranagar
- **36 PAA questions:** Is Indiranagar posh? expensive? good to live? Indiranagar vs Koramangala? What is cost of living? Why is Indiranagar famous? What is land price?
- **41 autocomplete suggestions:** restaurants, metro station, pincode, cafes, pubs, 100 feet road, rent 1bhk/2bhk, property rates/for sale
- **183 total queries discovered**

### Competitor Spy Data

- **10 probe queries run** (7 locality + 3 PAA)
- **Competitors found:**
  - 99acres.com: 11 URLs, avg position 4.0, ~2,644 est. impressions/mo
  - magicbricks.com: 9 URLs, avg position 3.0, ~1,527 est. impressions/mo
  - housing.com: 9 URLs, avg position 4.0, ~1,044 est. impressions/mo
  - nobroker.in: 7 URLs, avg position 3.8, ~1,008 est. impressions/mo
- **Uncovered query:** "living in Indiranagar" — only Reddit and PG coliving sites appear, no major portal owns it
- **Total estimated competitor impressions:** ~6,223/month (4x higher than Gift Deed)

### Intelligence Report

- **19 AEO quick wins identified**
- **7 schema vacuums:** best restaurants, schools near, hospitals near, 2BHK rent, new projects, rent, flat for sale — all recommended ItemList or Article schema
- **Top AEO targets (algorithmic, 0-100):**
  1. best restaurants Indiranagar — 100 (no AI overview, no competitor)
  2. schools near Indiranagar — 100
  3. hospitals near Indiranagar — 100
  4. Indiranagar Bangalore — 90
  5. 2BHK rent Indiranagar — 90
- **Key keyword volumes:** indiranagar bangalore (823,000/mo), restaurants in indiranagar (60,500), corner house in indiranagar (33,100), cafes in indiranagar (33,100), pg in indiranagar (6,600)

### Keyword Mapper — 9 Groups

| Group | Primary KW | Opp Score | Competition |
|---|---|---|---|
| Amenities & Essential Services | Schools near Indiranagar | 88 | low |
| Dining & Nightlife Venues | Restaurants in Indiranagar | 85 | low |
| Things to Do & Entertainment | Things to do in Indiranagar | 82 | low |
| Shopping & Retail | Shopping in Indiranagar | 80 | low |
| Living in Indiranagar | Living in Indiranagar Bangalore | 78 | medium |
| Area Overview & Location | Indiranagar Bangalore | 75 | high |
| Area Comparison | Indiranagar vs Koramangala | 75 | medium |
| Rental Properties & PG | Indiranagar rent | 72 | high |
| Property Purchase & Investment | Indiranagar property price | 70 | high |

### 12 Articles Planned

- **Hub:** "Indiranagar Bangalore Complete Guide" (2,800 words)
- **7 Spokes:** Living in Indiranagar (1,800w), Rent/PG (1,900w), Property prices/investment (1,750w), Restaurants/cafes/pubs (1,650w), Things to do (1,600w), Amenities/schools/hospitals/metro (1,700w), vs Koramangala (1,800w)
- **2 Sub-spokes:** Location/connectivity (1,200w), Shopping/retail (1,100w)
- **1 FAQ:** 50+ questions (1,500w)

### Article Quality — Critical Failure

**Only 1 of 12 articles written by lead_writer:** art-0d9ade8a-04e = "Indiranagar Startup Coworking Business Guide" (sub_spoke — again, the lowest priority article).

**Fact Verifier Results:**
- Total claims: 36
- Sourced correctly: 5 **(14%)**
- Unsourced: 26 (72%)
- **Conflicting: 5 (14%)**
- **Overall fact score: 0.139 — CATASTROPHICALLY POOR**

**Critical errors:**

| Claim in Article | Correct KB Fact |
|---|---|
| "15-20 min to Koramangala" | KB says 25-35 min off-peak |
| "45 min to Whitefield" | KB says 35-60 min depending on corridor |
| "200+ registered startups in Indiranagar" | No KB source |
| "10-15 networking events monthly" | No KB source |

**⚠️ Internal KB citation strings leaked into article text verbatim:** `[Source: tmpiy1uf3kc.md|fid:fact-7b4f77bf-3f9]` appears in the published article. The `[Source: ...]` stripping step failed.

**Brand Auditor:** Score 7.07/10, FAILED (below threshold). Broken citations in text. Knowledgeable signal 3/10.

---

## 11. Fundamental Problems — Honest Diagnosis

### 1. Only 1 Article Gets Quality-Checked Per Run

The lead_writer → fact_verifier → brand_auditor → rewriter pipeline only processes **one article per run**. In both runs, the one article written:
- Was the sub_spoke (lowest priority article in the cluster)
- Failed fact verification badly (0.333 and 0.139 scores)
- Failed brand audit
- In Indiranagar: had raw citation strings leaking into published text

The other 11 articles (including the hub and high-value spokes) go through zero fact verification.

### 2. Fact Accuracy Is the Critical Failure

The Gift Deed article contains a systematically wrong stamp duty figure (1% vs. the correct fixed ₹1,000–₹5,000) throughout multiple sections and FAQs. If published, this misinformation would be served to users making real legal/financial decisions. The fact verifier correctly flagged it as "conflicting" but the rewriter only fixed brand/style issues, not factual ones.

### 3. The SEO Intelligence Is Strong But Disconnected

The system correctly identifies excellent opportunities:
- Gift Deed: "gift deed Bangalore" and "gift deed validity legal" have zero competitor presence
- Indiranagar: "living in Indiranagar" is completely uncovered; restaurants/schools/hospitals score AEO 100

But Content Architect — which decides what to write — doesn't read the Intelligence Brief. The highest-priority SEO opportunities don't automatically determine which articles get written first.

### 4. Rising Queries Have No Programmatic Effect

The Indiranagar rising queries (new F&B venues: Vesparo, Quarter Peter, Mezcalita) were captured but the system treated the topic identically to a stable topic. There is a real opportunity to create timely dining content — the signal exists but nothing acts on it.

### 5. Scoring Is Fragmented and Confusing

4+ different opportunity scoring systems with different scales and methodologies displayed on the same page. Users cannot tell which score to trust or how they relate to each other.

### 6. The Trend Scout LLM Is Hardcoded for AllDoors

The `ANALYSIS_SYSTEM_PROMPT` mentions AllDoors and its competitors (MagicBricks, NoBroker) even for Vault Proptech runs. This is a live bug affecting all Vault analysis quality.

### 7. Run-Scoped KB Siloes Previous Knowledge

When a research document is uploaded, the global ChromaDB knowledge base is completely bypassed. Facts from previous Gift Deed or Indiranagar research documents are invisible to the current run's writer.

---

## 12. Proposed UI Funnel Visualization

What the UI should show for each article to explain why it is being written:

```
TOPIC: "Gift Deed" (Vault Proptech)
    │
    ├─ TREND SCOUT
    │   ├─ 162 queries discovered
    │   ├─ 37 PAA questions
    │   ├─ Trend: rising_fast (13x spike)
    │   └─ Top AEO: "How to do gift deed in Bangalore?" (score 90)
    │
    ├─ COMPETITOR SPY
    │   ├─ 13 probe queries, 12 competitor URLs mapped
    │   ├─ cleartax.in dominates stamp duty queries (pos 2.2 avg)
    │   ├─ "gift deed Bangalore" → UNCOVERED (zero major competitor)
    │   └─ "gift deed vs will" → brigadegroup.com at #1 (beatable)
    │
    ├─ KEYWORD MAPPER
    │   ├─ 9 keyword groups formed
    │   ├─ Highest volume: "gift deed stamp duty" (3,600/mo)
    │   └─ Highest opportunity: "gift deed Bangalore" (score 82, uncovered)
    │
    ├─ SEO INTELLIGENCE
    │   ├─ 20 AEO quick wins
    │   ├─ 0 schema vacuums
    │   └─ Priority 1 signal: gift deed Bangalore (uncovered + AEO 90)
    │
    └─ 12 ARTICLES PLANNED
           Each article box shows:
           ┌─────────────────────────────────────────────┐
           │ Article: "Gift Deed in Bangalore: Complete Guide"
           │ Type: HUB | Target: 2,800 words
           │ Primary KW: "gift deed Bangalore" (3,600/mo)
           │ Targets uncovered query: YES
           │ AEO score: 82 | Schema: Article
           │ Competitor to beat: brigadegroup.com (pos 1)
           │ PAA to answer: 5 questions
           │ Snippet directive: "Open with one-sentence definition..."
           └─────────────────────────────────────────────┘
```

This funnel view would make it immediately clear what signals drove each article and what it aims to rank for.

---

## 13. Post-Writing Verification — What's Needed

The current verification pipeline (fact_verifier → brand_auditor → rewriter) exists but has serious problems:

**Current Problems:**
1. Only runs on 1 article per pipeline run — other 11 are unverified
2. The Rewriter doesn't fix facts — only brand/style issues; conflicting facts survive to publication
3. Internal citation strings leak into article text (`[Source: tmp...]` stripping is failing)
4. 0.333 and 0.139 fact scores indicate either a thin KB or LLM hallucination outside it

**What Should Happen After Writing:**
1. Run fact verifier on ALL 12 articles, not just 1
2. Block publication of any article with `fact_score < 0.6` (configurable threshold)
3. For conflicting claims, surface them in the UI with the conflicting KB fact shown side-by-side
4. Human review queue for all "conflicting" and "unsourced" claims before publishing
5. After publishing, monitor Google Search Console for impressions/clicks on targeted keywords
6. A/B test between articles to measure which SEO approach is working
7. Periodic re-audit: re-run fact checker against updated KB facts (stamp duty changes annually in Karnataka budget)
8. Fix the citation stripping before any other work — raw `[Source: tmp...]` strings in published articles are a critical bug

---

**Summary:** The SEO intelligence collection in this system is genuinely good — the trend scout, competitor spy, and intelligence engine correctly identify real opportunities (uncovered queries, schema vacuums, AEO gaps). The gap is entirely in how that intelligence flows into article quality. The content that gets written is frequently factually wrong, the quality pipeline only covers 1 of 12 articles per run, and the scoring systems are fragmented and hard to interpret. The architecture is right; the execution quality needs major attention.
