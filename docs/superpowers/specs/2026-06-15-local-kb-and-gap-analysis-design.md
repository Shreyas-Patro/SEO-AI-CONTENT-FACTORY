# Local KB + Cluster Gap Analysis — Design Spec

**Date:** 2026-06-15
**Branch:** `local-kb-and-seo-intel`
**Status:** Approved, ready for implementation

---

## Problem

The lead writer pulls facts from a global, tenant-wide knowledge base via 23+ ChromaDB semantic search queries per article. Facts from all previous ingestions mix together, causing the writer to hallucinate when relevant facts are sparse or when unrelated facts crowd out the right ones. There is no way to constrain a run to a specific research document.

---

## Goal

When a research document is ingested against a specific run, the lead writer must be constrained to using only the facts from that document. Anything not covered by the document is filled in by a single batched Claude API call run once per cluster before writing begins. The global KB is completely bypassed during run-scoped writing.

---

## Design Overview

### 1. Data Architecture

**SQLite `facts` table** — one new nullable column:
```sql
ALTER TABLE facts ADD COLUMN run_id TEXT DEFAULT NULL;
CREATE INDEX idx_facts_run ON facts(run_id);
```
- Backward compatible: all existing facts have `run_id = NULL`
- Facts ingested during a run get both the global insert AND `run_id` tagged — same row, dual-access pattern
- Global KB queries: `WHERE tenant_id=?` (unchanged)
- Run-scoped queries: `WHERE run_id=? AND tenant_id=?`

**ChromaDB `facts` collection** — `run_id` added to metadata at embed time. Same collection, same query interface, new filterable field. No collection restructuring needed.

**Run state (`state.json`)** — two new keys:
- `INGESTED_FACT_IDS: [fact_id, ...]` — populated after doc ingestion, signals run-scoped mode to all downstream agents
- `SUPPLEMENTARY_FACTS: {article_slug: {section_heading: [fact_text, ...]}}` — populated by gap analysis, ephemeral to this run, never written to global KB

**Artifacts** — gap analysis output persisted to `/runs/{run_id}/gap_analysis/output.json` for full auditability.

---

### 2. Pipeline Flow

**Current:**
```
Layer 1 → [gate] → Layer 2 → Layer 3 (auto-starts)
```

**New:**
```
Layer 1 → [gate] → Layer 2 → [awaiting_research_doc] → [gap_analysis] → Layer 3
```

Layer 3 no longer auto-starts after Layer 2. The run pauses at `awaiting_research_doc` and waits for an explicit user action.

**New run status values:**

| Status | Meaning |
|---|---|
| `awaiting_research_doc` | Layer 2 complete; run paused waiting for doc ingestion |
| `research_doc_ingested` | Doc ingested successfully; gap analysis not yet run |
| `gap_analysis_running` | `ClusterGapAnalysisAgent` executing |
| `layer3_ready` | Gap analysis complete; user can start Layer 3 |

**Skip path:** If the user clicks "Skip / Use Global KB" from the `awaiting_research_doc` state, the run advances directly to `layer3_ready` with no `INGESTED_FACT_IDS` in state. The lead writer detects the absence of this key and falls back to existing behavior. Zero regression for current usage.

---

### 3. Ingestion Changes

**New route:** `POST /runs/{run_id}/ingest`
- Accepts multipart file upload (PDF / DOCX / MD / TXT) + optional source_url
- Calls `ingest_document(filepath, run_id=run_id, topic=run.topic, tenant_id=tenant_id)`
- The existing `ingest_document()` signature already accepts `run_id` — it just needs to use it

**Changes to `ingestion/pipeline.py`:**
- Pass `run_id` through to `insert_fact()` and `store_fact_embedding()`

**Changes to `db/sqlite_ops.py` — `insert_fact()`:**
- Add `run_id=None` parameter
- Include `run_id` in the `INSERT` statement

**Changes to `db/chroma_ops.py` — `store_fact_embedding()`:**
- Add `run_id` to the metadata dict before calling `collection.add()`

**After ingestion completes:**
- Update run state: `INGESTED_FACT_IDS = [list of new fact IDs]`
- Update run status to `research_doc_ingested`

---

### 4. ClusterGapAnalysisAgent

**New file:** `agents/cluster_gap_analysis.py`

**Trigger:** `POST /runs/{run_id}/analyze-gaps` — runs as a FastAPI background task.

**Input (from run state):**
- `CLUSTER_PLAN` — all article titles + section outlines
- `INGESTED_FACT_IDS` — run-scoped fact IDs
- `topic`, `tenant_id`

**Execution — three steps, one Claude call:**

**Step 1 — Build coverage map (local, no LLM)**
Pull all run-scoped facts from SQLite. For each article × each section heading, match facts by location field + category + keyword overlap with the heading. Produces a structured coverage map.

**Step 2 — Identify gaps (local)**
Flag sections where: fact count < 2, OR a critical info type is absent. Critical types: pricing, developer background, connectivity, possession timeline, amenities. These become the gap list.

**Step 3 — Single batched Claude API call**
Input: run topic + tenant brand voice + full coverage map with gaps marked + all known facts condensed.
Prompt instructs Claude to synthesize specific supplementary facts ONLY for flagged gaps. Strict JSON response schema enforced — deterministic parsing.

**Prompt (condensed):**
```
You are assisting a real estate content team writing about {topic} for {tenant}.
Below are known facts from the research document and the article outlines.
For each FLAGGED SECTION (marked [GAP]), provide 2-3 specific supplementary facts.
Only synthesize what is reasonably knowable about this topic. Do not invent statistics.
Return valid JSON matching the schema provided.
```

**Response schema:**
```json
{
  "article-slug": {
    "Section Heading": [
      "Specific supplementary fact text"
    ]
  }
}
```

**Output:**
- `SUPPLEMENTARY_FACTS` written to run state
- Full output JSON written to `/runs/{run_id}/gap_analysis/output.json`
- Run status updated to `layer3_ready`

**Cost:** 1 Claude API call per cluster regardless of article count.

---

### 5. Lead Writer Changes

**File:** `agents/lead_writer.py` — `_pull_kb_facts()` method

**New logic:**
```python
if state.get(StateKeys.INGESTED_FACT_IDS):
    # RUN-SCOPED MODE
    # 1. Single SQL query — all doc facts for this run
    facts = get_facts_by_run(run_id, tenant_id)

    # 2. Dict lookup — pre-computed supplementary facts
    supplementary = state[StateKeys.SUPPLEMENTARY_FACTS].get(article_slug, {})

    # 3. Local section matching — no embeddings, no API calls
    return _organize_facts_by_section(facts, supplementary, outline)
else:
    # LEGACY MODE — existing behavior, unchanged
    return _original_pull_kb_facts(...)
```

**`_organize_facts_by_section()` — pure local Python:**
For each section heading in the outline, score each fact by: exact location match + category match + keyword overlap with the heading. Top N facts per section selected. No LLM, no ChromaDB, no network.

**Efficiency comparison per article:**

| Step | Before | After (run-scoped) |
|---|---|---|
| ChromaDB queries | 23+ | 0 |
| SQL queries | 0 | 1 |
| External API calls | 0 | 0 |
| Total LLM calls for fact retrieval | 0 | 0 |

The gap analysis Claude call is paid once at the cluster level. The lead writer just reads from state.

---

### 6. UI & Routes

**New FastAPI routes:**
```
POST /runs/{run_id}/ingest           — upload + ingest doc scoped to this run
POST /runs/{run_id}/analyze-gaps     — trigger ClusterGapAnalysisAgent (background task)
GET  /runs/{run_id}/gap-analysis     — poll for gap analysis status + results
POST /runs/{run_id}/start-layer3     — explicit trigger for Layer 3
```

**Run detail page — new panel** (rendered only when status is one of the four new states):

```
┌─────────────────────────────────────────────────────┐
│  RESEARCH DOCUMENT                                  │
│                                                     │
│  [awaiting_research_doc]                            │
│  ┌──────────────────────────────────────────────┐  │
│  │  Drop PDF / DOCX / MD here or click to upload│  │
│  └──────────────────────────────────────────────┘  │
│  [ Ingest Document ]   [ Skip → Use Global KB ]     │
│                                                     │
│  [research_doc_ingested]                            │
│  ✓ 147 facts extracted  │  12 categories            │
│  Source: Sattva_Market_Report.pdf                   │
│  [ Analyze Gaps & Prepare Writing ]                 │
│                                                     │
│  [layer3_ready]                                     │
│  Gap Analysis Complete                              │
│  ├─ 89 facts from doc used across 6 articles        │
│  ├─ 23 supplementary facts synthesized              │
│  └─ 4 sections had no doc coverage (filled)         │
│  [ View Gap Report ]   [ Start Writing ]            │
└─────────────────────────────────────────────────────┘
```

**"View Gap Report"** renders `/runs/{run_id}/gap_analysis/output.json` as a table — article × section × synthesized facts. Fully inspectable before writing starts.

**What doesn't change:**
- Global ingest tab (`/ingestion`) — unchanged, still ingests to global KB
- All existing run detail sections (Layer 1 intel, Layer 2 plan, Layer 3 articles) — unchanged
- Any run that skips doc ingestion continues to behave exactly as today

---

## File Change Summary

| File | Change Type | What |
|---|---|---|
| `db/sqlite_ops.py` | Modify | Add `run_id` param to `insert_fact()`, schema migration |
| `db/chroma_ops.py` | Modify | Add `run_id` to metadata in `store_fact_embedding()` |
| `db/pipeline_state.py` | Modify | Register `INGESTED_FACT_IDS` and `SUPPLEMENTARY_FACTS` as real StateKeys |
| `ingestion/pipeline.py` | Modify | Thread `run_id` through to `insert_fact()` and `store_fact_embedding()` |
| `agents/cluster_gap_analysis.py` | New | `ClusterGapAnalysisAgent` — coverage map, gap detection, Claude call |
| `agents/lead_writer.py` | Modify | `_pull_kb_facts()` — run-scoped mode vs legacy mode, `_organize_facts_by_section()` |
| `orchestrator.py` | Modify | Layer 2→3 transition: insert `awaiting_research_doc` pause, remove auto-start |
| `graph/pipeline.py` | Modify | Add `cluster_gap_analysis` node, update edges |
| `app.py` | Modify | 4 new routes, run detail page new panel rendered by status |

---

## What This Does Not Change

- Global KB ingestion flow (`/ingestion` tab)
- Layer 1, Layer 2 agents — untouched
- Fact verifier, brand auditor, rewriter, meta tagger — untouched
- Multi-tenant scoping — `tenant_id` filtering is additive with `run_id` filtering
- Any run without a scoped doc continues to behave exactly as today
