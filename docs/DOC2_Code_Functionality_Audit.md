# DOC 2: Code Functionality Audit — What Works, What's Broken
**Date:** 2026-06-11 | **Based on:** 4 most recent runs + full DB analysis

---

## SECTION 1 — STATUS SUMMARY

| Component | Status | Confidence |
|---|---|---|
| Layer 1: TrendScout | Working (when SerpAPI connects) | High |
| Layer 1: CompetitorSpy | Working (when SerpAPI connects) | High |
| Layer 1: KeywordMapper | Working | High |
| Layer 1: SeoIntelligenceEngine | Partially broken — volume write-back fails | Medium |
| Layer 2: ContentArchitect | Working | High |
| Layer 2: FAQArchitect | Working | High |
| Layer 2: ResearchPromptGenerator | Broken — est_monthly_searches always 0 | High |
| Layer 3: LeadWriter | Working (when KB populated) | Medium |
| Layer 3: FactVerifier | Working — but KB is almost always empty | Medium |
| Layer 3: BrandAuditor | Working | High |
| Layer 3: Rewriter | Working | High |
| Layer 3: MetaTagger | Working | High |
| Post-L3: Link Engine Ingestion | Working (ingest + embed) | High |
| Post-L3: Interlink Suggestions | Broken — finds 0 candidates on new runs | High |
| Run Status Tracking | Broken — never marks "complete" | High |
| Data Quality Guard | Missing — does not exist | —  |
| Mission Brief Page | Partially broken — shows 0 for all volume fields | High |
| Article Report Page | Partially broken — SEO data fields empty | High |

---

## SECTION 2 — WHAT IS WORKING (Evidence from Runs)

### TrendScout — WORKING
**Evidence (prun-2ce0bed5-7d8, Indiranagar):**
- Produced `trend_available: true`, `average_interest: 84.9`, `peak_interest: 100`
- 37 real PAA questions scraped (e.g., "Is Indiranagar a posh area in Bangalore?")
- Rising queries with real venue names: "mylari dosa bangalore", "beige bangalore", "smash guys indiranagar"
- Google Trends geo targeting IN-KA confirmed working

**Evidence (prun-f378a7c3-2fc, gift deed):**
- `trend_direction: "rising_fast"`, `is_seasonal: true`
- 37 PAA questions captured
- AEO scores varied meaningfully (not all 95)

### CompetitorSpy — WORKING
**Evidence (Indiranagar run):**
- 28 real competitor URLs found with positions and snippets
- Named real URLs: 99acres.com, MagicBricks, NoBroker with actual positions
- Domain stats, coverage gaps, strategic brief all populated

**Evidence (gift deed run):**
- cleartax.in at position 1 for "how to get gift deed"
- brigadegroup.com at position 1 for "gift deed vs sale deed"
- Estimated impressions: ~1,478/mo (labeled as estimate, based on CTR model)

### Google Keyword Planner — WORKING (when configured)
**Evidence (Indiranagar run):**
- `volume_source: "Google Keyword Planner"` (not cached, live)
- Real volumes: `indiranagar = 823,000/mo`, `restaurants in indiranagar = 60,500/mo`, `indiranagar metro = 6,600/mo`
- 1,045/1,056 keywords returned non-zero volumes
- `volume_source: "Google Keyword Planner (cached)"` confirmed in gift deed run (30-day cache working)

### ContentArchitect — WORKING
**Evidence (gift deed run):**
- Produced 12 articles with hub/spoke/sub-spoke structure
- All articles got UUIDs, titles, slugs, outlines, word count targets

### FAQArchitect — WORKING
**Evidence:**
- 72 FAQs across 12 articles in gift deed run (6 per article average)
- 95/95 articles in DB have `faq_json` populated
- Questions start with who/what/where/when/why/how as designed

### Layer 3 Writing Pipeline — WORKING (when KB populated)
**Evidence (Indiranagar run — the only complete run):**
- 12 articles written, fact-verified, brand-audited, rewritten where needed, meta-tagged
- 60/95 articles in DB have meta_title, meta_description, schema_json
- fact_check_score, readability_score, brand_tone_score populated for 60 articles
- Quality loop triggered rewrites on some articles (rewrite_count > 0 visible in run)

### Link Engine Ingestion + Embedding — WORKING
**Evidence (link_engine.db):**
- 62 articles ingested across runs
- 1,693 chunks created from those articles
- 1,693/1,693 chunks embedded (100% embedding coverage, model: all-mpnet-base-v2)
- 0 embedding errors

---

## SECTION 3 — WHAT IS BROKEN (Specific Bugs with Evidence)

---

### BUG 1: `est_monthly_searches` Always Shows 0 in Article SEO Briefs
**Severity: HIGH** — This is the root cause of the "inaccurate article report page" you identified.

**Evidence:**
In `prun-2ce0bed5-7d8` (Indiranagar), the `intelligence_brief.keyword_volumes` contains:
```json
"indiranagar bangalore": { "avg_monthly_searches": 823000, "volume_range": "100K-1M", ... }
```

But in `research_prompt.article_seo_briefs[*]` for all 12 articles:
```json
"est_monthly_searches": 0,
"volume_source": "proxy"
```

**Root cause:** `research_prompt_generator.py` generates `article_seo_briefs` by matching articles to `content_brief_signals`. The `content_brief_signals` in `SeoIntelligenceEngine` stores volume in a nested structure, and the `_match_article_to_signal()` function in `ResearchPromptGenerator` does not complete the lookup from `intelligence_brief.keyword_volumes` back to `article_seo_briefs`. Volume enrichment is supposed to happen but doesn't write back.

**Where to fix:** `agents/research_prompt_generator.py` — the `_build_article_seo_brief()` method (approx. lines 225–260). The `keyword_volumes` dict from `INTELLIGENCE_BRIEF` is available in the agent's state but isn't being read when building per-article briefs.

**Fix plan:**
```python
# In _build_article_seo_brief(), after primary_keyword is set:
kv = intelligence_brief.get("keyword_volumes", {})
volume_entry = kv.get(primary_keyword) or kv.get(primary_keyword.lower())
if volume_entry:
    seo_brief["est_monthly_searches"] = volume_entry.get("avg_monthly_searches", 0)
    seo_brief["volume_range"] = volume_entry.get("volume_range", "unknown")
    seo_brief["volume_source"] = "Google Keyword Planner"
```

---

### BUG 2: Run Status Never Updated to "Complete"
**Severity: HIGH** — Makes it impossible to distinguish running vs. completed vs. crashed runs from the UI.

**Evidence:**
- All 17 runs in `data/alldoors.db` `pipeline_runs` table have `status: "running"`
- Only 1 of 17 is marked `completed`
- `prun-2ce0bed5-7d8` (Indiranagar) ran all 11 agents successfully but `run.json` still shows `status: "running"`
- Run 3 (sg palaya) was killed with KeyboardInterrupt — also shows `status: "running"`

**Root cause:** The `orchestrator.py` pipeline does not have a terminal state update. The LangGraph END node does not call back to update `pipeline_runs.status = "completed"`. Crashes obviously can't update status, but even successful completions don't.

**Fix plan:** In `orchestrator.py`, wrap the graph invocation in a try/finally block:
```python
try:
    result = graph.invoke(initial_state)
    update_run_status(run_id, "completed")
except Exception as e:
    update_run_status(run_id, "failed", error=str(e))
finally:
    # cleanup
```

---

### BUG 3: Silent Fake Data When SerpAPI Returns Empty Results
**Severity: CRITICAL** — The system looks healthy but is producing fiction.

**Evidence (prun-f36c0b1d-51b, SG Palaya):**
- All 15 SERP queries returned: `"top_results": [], "serp_features": [], "competitor_presence": []`
- All 7 competitor_spy queries returned `"results": []`
- Result: Every query got `aeo_score: 95`, opportunity: "high"
- `keyword_volumes` shows every "high" keyword at exactly `3,000/mo` and every "medium" at `500/mo`
- Intelligence brief text says "completely underserved locality" — potentially accurate but indistinguishable from a failed fetch

**Root cause:** `SeoIntelligenceEngine` and `TrendScout` have no threshold check for empty result rate. When SerpAPI returns empty, the system uses proxy defaults without surfacing a warning in the output JSON.

**Fix plan:** Add a data quality check in `seo_intelligence_engine.py`:
```python
empty_query_count = sum(1 for q in serp_results if len(q.get("top_results", [])) == 0)
empty_rate = empty_query_count / max(len(serp_results), 1)

data_quality = {
    "empty_query_rate": round(empty_rate, 2),
    "empty_query_count": empty_query_count,
    "total_queries": len(serp_results),
    "is_degraded": empty_rate > 0.5,
    "warning": "SERP data missing for >50% of queries — volumes are proxy estimates only" if empty_rate > 0.5 else None
}
# Include in INTELLIGENCE_BRIEF output
```
Surface `is_degraded: true` as a visible warning at the intelligence gate in the UI.

---

### BUG 4: Interlink Engine Finds 0 Candidates on New Runs
**Severity: HIGH** — Core feature of the pipeline produces no output.

**Evidence (prun-2ce0bed5-7d8, Indiranagar):**
- 12 articles written, 12 exported to `runs/.../interlink/cluster/`
- Link engine ran post-L3 hook
- Result: `0 candidates found`, 12 articles unchanged, 0 errors
- `.bak` backup files exist for 4 articles, suggesting re-ingest occurred

**Root cause (from recent commits):** The issue was a UNIQUE constraint collision on `chunk_hash` when the same article was re-ingested. Recent commits (9be7cc5: "include position_index in chunk_hash", 80803ea: "use savepoint in chunk_chunk_article to survive UNIQUE constraint") addressed the re-ingest crash but the interlink match itself may be finding no candidates because:
1. The new articles haven't been embedded yet at match time (timing issue)
2. The similarity threshold (0.55) is too high for the Indiranagar cluster (very similar content between spokes)
3. The cross-article match query may be excluding same-cluster articles

**Fix plan:** Debug by checking if embeddings exist for the new articles immediately after ingest completes (before match runs). If embeddings exist, lower the similarity threshold from 0.55 to 0.45 for same-cluster matches.

---

### BUG 5: `internal_link_count` Never Populated in `alldoors.db`
**Severity: MEDIUM** — Article report page shows wrong data.

**Evidence:**
- `alldoors.db` articles table: `internal_link_count = 0` for all 95 articles
- `link_engine.db` shows 67 successful injections across 62 articles
- The two databases are not syncing

**Root cause:** After link_engine injects links, it does not call back to `alldoors.db` to update `internal_link_count`. These are two separate databases with no cross-update logic.

**Fix plan:** In `link_engine_integration.py` or the post-injection hook, after each successful injection:
```python
alldoors_conn.execute(
    "UPDATE articles SET internal_link_count = internal_link_count + 1 WHERE slug = ?",
    (slug,)
)
```

---

### BUG 6: GKP Volumes Are India-National, Not Bangalore
**Severity: HIGH** — Core metric is wrong geo.

**Evidence:** `agents/seo_intelligence_engine.py` — the Google Ads API call uses:
```python
"geoTargetConstants": ["geoTargetConstants/2356"]  # India
```
India-national volume for "indiranagar" = 823,000/mo. Real Bangalore-origin volume is likely ~350,000–450,000/mo. For niche queries like "khata transfer BBMP" the national vs. Bangalore split is more extreme.

**Fix plan:**
- Change `2356` to `1007802` (Bangalore city) in the GKP API call
- Cache both national and city-level volumes
- Show the user both: "Bangalore: 35,000/mo | India: 823,000/mo"

---

### BUG 7: `volume: {}` Empty Dict in content_brief_signals for Some Keyword Groups
**Severity: MEDIUM** — Some keyword groups have no volume data flowing downstream.

**Evidence (prun-f378a7c3-2fc, gift deed):**
- "Gift Deed in Bangalore" group: `"volume": {}`
- "Gift Deed Online & Digital" group: `"volume": {}`
- Other groups have proper `volume` objects with `avg_monthly_searches`

**Root cause:** The keyword matching in `SeoIntelligenceEngine._build_content_brief_signals()` fails to match these specific group names to their GKP volume entries. Likely a string normalization mismatch (case, spacing, or punctuation in the keyword group label vs. GKP lookup key).

---

## SECTION 4 — ANALYSIS FROM THE 4 MOST RECENT RUNS

### Run Scorecard

| Run ID | Date | Topic | Real SERP Data | Real GKP Volumes | Articles Written | Fatal Issue |
|---|---|---|---|---|---|---|
| prun-2ce0bed5-7d8 | Jun 11 | Indiranagar | YES | YES (live) | 12 | Interlink = 0 candidates |
| prun-f378a7c3-2fc | Jun 10 | Gift Deed | YES | YES (cached) | 0 — stopped at Layer 2 | Abandoned, not failed |
| prun-f36c0b1d-51b | Jun 10 | SG Palaya | NO (all empty) | NO (proxy buckets) | 0 — killed | SerpAPI returned empty + KeyboardInterrupt |
| prun-25a1374f-7ba | Jun 9 | Gift Deed | NO (timeouts) | No | 0 | SerpAPI ConnectTimeout × repeated |

### Key Pattern: Two Classes of Failure

**Class A — SerpAPI connectivity failure (Runs 3 and 4)**
- Manifests as: all `top_results: []` or ConnectTimeoutError
- System behavior: silently produces proxy data, continues pipeline
- Impact: entire intelligence brief is fabricated
- Frequency: 2 of 4 recent runs (50%)

**Class B — Pipeline abandonment (Run 2)**
- Manifests as: Layer 2 completes but Layer 3 never starts
- System behavior: status stays "running", nothing is written
- Impact: 10+ LLM API calls spent with no output
- Cause: manual Perplexity step was not completed, or user manually stopped

### The Only Complete Run

`prun-2ce0bed5-7d8` (Indiranagar) is the only run to complete all 11 agents. It has the best data quality (live GKP, live SerpAPI, 12 articles written). Even this run has:
- `est_monthly_searches: 0` in all article briefs (Bug 1)
- `status: "running"` not updated to "complete" (Bug 2)
- Interlink found 0 candidates (Bug 4)
- 4,036/4,044 verification queue items unreviewed (chronic backlog)

---

## SECTION 5 — DATABASE AUDIT FINDINGS

### Database Inventory

| Database | Location | Size | Status | Purpose |
|---|---|---|---|---|
| `data/alldoors.db` | `data/` | 18 MB | Active — 95 articles | Main pipeline DB |
| `link_engine.db` | Root | 9.8 MB | Active — 62 articles | Internal linking |
| `pipeline.db` | Root | 0 bytes | Empty stub | Not in use |
| `artifacts.db` | Root | 0 bytes | Empty stub | Not in use |
| `canvas.db` | Root | 0 bytes | Empty stub | Not in use |

### `data/alldoors.db` — Data Quality by Field

| Field | Populated | Missing | Notes |
|---|---|---|---|
| target_keywords | 95/95 | 0 | Complete |
| outline | 95/95 | 0 | Complete |
| faq_json | 95/95 | 0 | Complete |
| meta_title | 60/95 | 35 | Missing on unwritten articles |
| meta_description | 60/95 | 35 | Same gap |
| schema_json | 60/95 | 35 | Same gap |
| word_count | 62/95 | 33 | 33 are "planned" (0 words) |
| fact_check_score | 58/95 | 37 | Unscored = unverified |
| brand_tone_score | 60/95 | 35 | Matches unwritten count |
| **internal_link_count** | **0/95** | **95** | **BUG: never populated** |

### `link_engine.db` — Health

| Metric | Value | Assessment |
|---|---|---|
| Articles ingested | 62 | Healthy |
| Chunks created | 1,693 | Healthy |
| Chunks embedded | 1,693 / 1,693 | 100% — good |
| Matches found | 227 | Low — may reflect threshold issue |
| Anchors generated | 143 | Low (0.63 per article) |
| Injections completed | 67 | 43% failure rate on injection |
| Injection errors | 52 | 24 inside_existing_link + 27 file_changed |
| Anchors approved | 0 | Human review not yet done |

### Verification Queue — Chronic Backlog

| Status | Count |
|---|---|
| pending | 4,036 |
| resolved | 8 |
| unverifiable | 1,926 |
| missing_citation | 1,090 |

**Root cause of backlog:** The KB (ChromaDB) is not being populated (manual Perplexity step skipped). Without KB facts, the FactVerifier marks every claim as "unsourced" or "unverifiable". These pile up in the verification queue with no way to auto-resolve them.

**Resolution:** Automating the Perplexity research step (see Doc 1) would dramatically reduce new unverifiable claims. Existing backlog may need a one-time bulk dismissal for the "unverifiable" category.

---

## SECTION 6 — THE MISSION BRIEF / ARTICLE REPORT PAGE — ROOT CAUSE

You said: *"the mission brief page / article report page is inaccurate."*

Here is exactly why:

### Article Report Page — What It Shows vs. What It Should Show

| Field Shown | Current Value | Why It's Wrong | Fix |
|---|---|---|---|
| `est_monthly_searches` | 0 | Bug 1 — write-back fails | Fix in `research_prompt_generator.py` |
| `volume_source` | "proxy" | Same bug | Same fix |
| `volume_range` | None | Same bug | Same fix |
| `internal_link_count` | 0 | Bug 5 — DB not synced | Fix in `link_engine_integration.py` |
| `competitor_to_beat` | Often empty | Matching logic fails for some articles | Fix keyword matching |
| `fact_check_score` | N/A for unwritten | Expected — these are planned articles | Not a bug |

### "Mission Brief" — It Doesn't Exist as a Page

There is no page in the codebase specifically called "mission brief." The equivalent is split across:

1. **Intelligence Gate** (`/runs/{run_id}/intelligence`) — shows SERP data, competitor data, keyword volumes from Layer 1. This data IS correct (it comes from the raw state.json, not the article briefs).

2. **Article Report** (`/runs/{run_id}/articles/{article_id}/report`) — shows per-article SEO brief. This is BROKEN because it reads from `article_seo_briefs` which has the write-back bug.

3. **Cluster Report** (`/runs/{run_id}/cluster`) — shows the full article cluster plan.

**Recommendation:** Create a dedicated "Mission Brief" page per cluster that shows:
- Cluster topic + date
- Top 5 target keywords with real `avg_monthly_searches` (Bangalore-specific, once Bug 6 is fixed)
- Data quality indicator (SERP data status: live/degraded)
- Per-article SEO target: title + primary keyword + search volume target + current status
- Human gate: approve/reject with checklist

---

## SECTION 7 — PLAN TO FIX (Priority Order)

### Immediate Fixes (0.5–1 day each, no architecture changes)

**Fix 1 (Bug 1):** Patch `research_prompt_generator.py` `_build_article_seo_brief()` to read `keyword_volumes` from `INTELLIGENCE_BRIEF` and write actual numbers to `est_monthly_searches`. ~20 lines of Python.

**Fix 2 (Bug 2):** Add `try/finally` in `orchestrator.py` to update `pipeline_runs.status`. ~10 lines.

**Fix 3 (Bug 7):** Normalize keyword group names before GKP lookup (lowercase, strip punctuation). ~5 lines in `seo_intelligence_engine.py`.

### Short-Term Fixes (1–2 days each)

**Fix 4 (Bug 3):** Add `data_quality` block to `INTELLIGENCE_BRIEF` output with `is_degraded` flag. Surface as warning in the intelligence gate UI template. ~50 lines Python + template change.

**Fix 5 (Bug 4):** Debug interlink 0-candidates issue by checking embedding timing. Instrument with explicit log: "embeddings exist for N articles at match time." If threshold issue, make it configurable in `config.yaml`.

**Fix 6 (Bug 5):** In `link_engine_integration.py`, after successful injection, update `internal_link_count` in `alldoors.db`. ~15 lines.

### Upgrades (3–5 days each)

**Upgrade 1 (Bug 6):** Change GKP API call to use Bangalore city geo target. Add both national and city volumes to `keyword_volumes` output. Update article report page to show both.

**Upgrade 2:** Add GSC (Google Search Console) integration. Show alldoors.in current rankings alongside target keyword volumes. This enables the "gap analysis" view: "We target 35,000 searches/mo, we currently rank #12."

**Upgrade 3:** Automate Perplexity/Tavily research call. After `ResearchPromptGenerator` completes, auto-send `master_research_prompt` to research API, ingest results into ChromaDB, then automatically trigger Layer 3 (or present to human for confirmation).

**Upgrade 4:** Build proper "Mission Brief" view. A single page per cluster showing all key targets, data quality flags, and per-article status with real volume targets.
