# Local KB + Cluster Gap Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a research doc is ingested against a run, constrain the lead writer to that doc's facts and fill gaps with a single batched Claude API call per cluster.

**Architecture:** Facts are tagged with `run_id` in SQLite + ChromaDB. After Layer 2 completes, the run pauses at `awaiting_research_doc`. The user ingests a doc from the run page, triggering `ClusterGapAnalysisAgent` (one Claude call for all gaps across all articles). The lead writer detects `INGESTED_FACT_IDS` in state and switches to run-scoped mode — bypassing 23+ ChromaDB queries in favour of one SQL SELECT + a dict lookup into the pre-computed supplementary facts.

**Tech Stack:** FastAPI, SQLite (`db/sqlite_ops.py`), ChromaDB (`db/chroma_ops.py`), LangGraph, Anthropic Claude API (`llm.call_llm_json`), Jinja2 templates, HTMX.

**Spec:** `docs/superpowers/specs/2026-06-15-local-kb-and-gap-analysis-design.md`

---

## Task 1: SQLite — add `run_id` column + `get_facts_by_run()` + update `insert_fact()`

**Files:**
- Modify: `db/sqlite_ops.py`
- Create: `tests/test_local_kb_sqlite.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_local_kb_sqlite.py`:

```python
"""Test: run_id column on facts table and run-scoped retrieval."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, get_facts_by_run

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: Local KB SQLite ===\n")
init_db()

# 1. insert_fact accepts run_id without crashing
try:
    fid = insert_fact(
        content="Sattva test fact for run scoping",
        run_id="prun-testlocal",
        tenant_id="alldoors",
    )
    check("insert_fact accepts run_id kwarg", fid is not None)
except TypeError as e:
    check("insert_fact accepts run_id kwarg", False, str(e))
    import sys; sys.exit(1)

# 2. run_id is persisted
fact = get_fact_by_id(fid)
check("run_id is stored in facts table", fact["run_id"] == "prun-testlocal",
      f"got: {fact.get('run_id')}")

# 3. insert_fact without run_id stays None (backward compat)
fid2 = insert_fact(content="Global fact no run", tenant_id="alldoors")
fact2 = get_fact_by_id(fid2)
check("insert_fact without run_id gives run_id=None", fact2["run_id"] is None,
      f"got: {fact2.get('run_id')}")

# 4. get_facts_by_run returns only run-scoped facts
fid3 = insert_fact(content="Another Sattva fact", run_id="prun-testlocal", tenant_id="alldoors")
results = get_facts_by_run("prun-testlocal", "alldoors")
result_ids = [f["id"] for f in results]
check("get_facts_by_run returns run-scoped facts", fid in result_ids and fid3 in result_ids)
check("get_facts_by_run excludes global facts", fid2 not in result_ids)

# 5. get_facts_by_run returns empty for unknown run
empty = get_facts_by_run("prun-doesnotexist", "alldoors")
check("get_facts_by_run returns [] for unknown run_id", empty == [])

# 6. get_facts_by_run respects tenant_id
fid_other = insert_fact("Vault fact", run_id="prun-testlocal", tenant_id="vault_proptech")
vault_results = get_facts_by_run("prun-testlocal", "vault_proptech")
alldoors_results = get_facts_by_run("prun-testlocal", "alldoors")
check("get_facts_by_run respects tenant_id isolation",
      fid_other in [f["id"] for f in vault_results] and
      fid_other not in [f["id"] for f in alldoors_results])

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
```

- [ ] **Step 2: Run test to verify it fails**

```
python tests/test_local_kb_sqlite.py
```

Expected: FAIL — `insert_fact accepts run_id kwarg` (TypeError: unexpected keyword argument 'run_id') and `get_facts_by_run` not defined.

- [ ] **Step 3: Add `run_id` migration in `init_db()` in `db/sqlite_ops.py`**

In `init_db()`, after the existing F11 migration block (around line 261), add:

```python
        # Local KB migration — add run_id to facts for run-scoped retrieval
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN run_id TEXT DEFAULT NULL")
        except Exception:
            pass  # column already exists
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_run ON facts(run_id)")
        except Exception:
            pass
```

- [ ] **Step 4: Update `insert_fact()` signature in `db/sqlite_ops.py`**

Replace the existing `insert_fact` function (lines 297–310) with:

```python
def insert_fact(content, source_url="", source_title="", source_date="",
                category="general", location="", confidence=1.0, source_id=None,
                verbatim_quote="", chunk_index=0, tenant_id="alldoors", run_id=None):
    fact_id = f"fact-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO facts (id, content, source_id, source_url, source_title, source_date,
                              ingestion_date, category, location, confidence,
                              verbatim_quote, chunk_index, tenant_id, run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (fact_id, content, source_id, source_url, source_title, source_date,
              _now(), category, location, confidence, verbatim_quote, chunk_index,
              tenant_id, run_id))
        conn.commit()
    return fact_id
```

- [ ] **Step 5: Add `get_facts_by_run()` to `db/sqlite_ops.py`**

Add after the `update_fact()` function (around line 342):

```python
def get_facts_by_run(run_id: str, tenant_id: str = "alldoors") -> list:
    """Retrieve all facts tagged to a specific pipeline run."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM facts WHERE run_id = ? AND tenant_id = ?",
            (run_id, tenant_id)
        ).fetchall()
    return [dict(r) for r in rows]
```

- [ ] **Step 6: Run test to verify it passes**

```
python tests/test_local_kb_sqlite.py
```

Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add db/sqlite_ops.py tests/test_local_kb_sqlite.py
git commit -m "feat: add run_id column to facts table + get_facts_by_run()"
```

---

## Task 2: ChromaDB — thread `run_id` through `store_fact_embedding()`

**Files:**
- Modify: `db/chroma_ops.py`

- [ ] **Step 1: Update `store_fact_embedding()` in `db/chroma_ops.py`**

Replace the existing function signature and metadata construction (lines 49–61):

```python
def store_fact_embedding(fact_id, fact_text, metadata=None, run_id=None):
    """Store a fact in the vector DB for semantic retrieval."""
    client = get_client()
    collection = client.get_or_create_collection("facts", embedding_function=ef)
    meta = metadata or {}
    if run_id is not None:
        meta["run_id"] = run_id
    # ChromaDB metadata values must be str, int, float, or bool
    clean_meta = {k: str(v) if not isinstance(v, (int, float, bool)) else v
                  for k, v in meta.items()}
    collection.upsert(
        ids=[fact_id],
        documents=[fact_text],
        metadatas=[clean_meta]
    )
```

- [ ] **Step 2: Commit**

```bash
git add db/chroma_ops.py
git commit -m "feat: store run_id in ChromaDB fact metadata"
```

---

## Task 3: StateKeys — activate `INGESTED_FACT_IDS`, add `SUPPLEMENTARY_FACTS`

**Files:**
- Modify: `db/pipeline_state.py`

- [ ] **Step 1: Update StateKeys in `db/pipeline_state.py`**

Replace the `# Layer 3 (future)` block (lines 113–115) with:

```python
    # Layer 3 — run-scoped KB mode
    RESEARCH_DOC = "research_doc"
    INGESTED_FACT_IDS = "ingested_fact_ids"     # list[str] — fact IDs from run-scoped ingestion
    SUPPLEMENTARY_FACTS = "supplementary_facts"  # dict — {article_slug: {heading: [fact_str, ...]}}
    DRAFTS = "drafts"                            # writer agent outputs
```

- [ ] **Step 2: Commit**

```bash
git add db/pipeline_state.py
git commit -m "feat: activate INGESTED_FACT_IDS and add SUPPLEMENTARY_FACTS StateKeys"
```

---

## Task 4: Ingestion pipeline — thread `run_id` to DB + update run state

**Files:**
- Modify: `ingestion/pipeline.py`
- Create: `tests/test_local_kb_ingestion.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_local_kb_ingestion.py`:

```python
"""Test: ingest_document tags facts with run_id and updates state."""
import sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import inspect
from ingestion.pipeline import ingest_document
from db.sqlite_ops import init_db, get_facts_by_run

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: Local KB Ingestion Pipeline ===\n")
init_db()

# 1. ingest_document passes run_id down to insert_fact (source inspection)
src = inspect.getsource(ingest_document)
check("ingest_document passes run_id to insert_fact", "run_id=run_id" in src or "run_id=" in src)
check("ingest_document passes run_id to store_fact_embedding", "run_id=run_id" in src)

# 2. After ingestion with run_id, facts are retrievable via get_facts_by_run
test_doc = tempfile.NamedTemporaryFile(suffix=".md", delete=False, mode="w")
test_doc.write("# Sattva Opus Test\n\nSattva Opus is located in North Bangalore near Hebbal flyover.\n")
test_doc.write("The project has 3BHK flats starting at Rs 1.2 crore.\n")
test_doc.flush()
test_doc.close()

RUN_ID = "prun-ingesttest01"

try:
    summary = ingest_document(
        test_doc.name,
        run_id=RUN_ID,
        topic="Sattva Opus",
        tenant_id="alldoors",
    )
    facts_extracted = summary.get("total_facts", 0)
    check("ingest_document returns total_facts > 0", facts_extracted > 0,
          f"got: {facts_extracted}")

    run_facts = get_facts_by_run(RUN_ID, "alldoors")
    check("run-scoped facts appear in get_facts_by_run",
          len(run_facts) > 0, f"got {len(run_facts)} facts")
    check("all returned facts have correct run_id",
          all(f["run_id"] == RUN_ID for f in run_facts),
          f"mismatched run_ids: {set(f['run_id'] for f in run_facts)}")
except Exception as e:
    check("ingest_document with run_id completes", False, str(e))
    import traceback; traceback.print_exc()
finally:
    os.unlink(test_doc.name)

# 3. INGESTED_FACT_IDS in state is populated after ingestion
try:
    from db.pipeline_state import PipelineState, StateKeys
    from db.artifacts import create_pipeline_run
    state = PipelineState.load(RUN_ID)
    fact_ids = state.get(StateKeys.INGESTED_FACT_IDS)
    check("INGESTED_FACT_IDS set in state after ingestion",
          fact_ids is not None and len(fact_ids) > 0,
          f"got: {fact_ids}")
except Exception as e:
    check("INGESTED_FACT_IDS set in state after ingestion", False, str(e))

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
```

- [ ] **Step 2: Run test to verify it fails**

```
python tests/test_local_kb_ingestion.py
```

Expected: fails on `run_id=run_id` not found in source and no run-scoped facts.

- [ ] **Step 3: Update `ingestion/pipeline.py` — pass `run_id` to `insert_fact` and `store_fact_embedding`**

In the fact-insertion loop (around line 286), replace the `insert_fact(...)` call with:

```python
                fact_id = insert_fact(
                    content=statement,
                    source_id=source_id,
                    source_url=source_url,
                    source_title=p.name,
                    category=category,
                    location=location_str,
                    confidence=fact.get("confidence", 0.8),
                    verbatim_quote=verbatim,
                    chunk_index=i,
                    tenant_id=tenant_id,
                    run_id=run_id,
                )
```

And replace the `store_fact_embedding(...)` call (around line 300) with:

```python
                # Embed in ChromaDB — run_id in metadata enables run-scoped vector search
                store_fact_embedding(
                    fact_id, statement,
                    metadata={
                        "category": category,
                        "location": location_str,
                        "source": p.name,
                        "verbatim_quote": verbatim[:500],
                        "chunk_index": i,
                        "tenant_id": tenant_id,
                    },
                    run_id=run_id,
                )
```

- [ ] **Step 4: Update `ingestion/pipeline.py` — write `INGESTED_FACT_IDS` to run state**

In the `if run_id:` block at the end of `ingest_document()` (around line 389), after the existing `save_artifact(...)` calls, add:

```python
        # Update run state with ingested fact IDs for run-scoped KB mode
        try:
            from db.pipeline_state import PipelineState, StateKeys
            state = PipelineState.load(run_id)
            existing_ids = state.get(StateKeys.INGESTED_FACT_IDS) or []
            new_ids = [f["id"] for f in all_facts]
            state.set(StateKeys.INGESTED_FACT_IDS, existing_ids + new_ids)
        except Exception as e:
            print(f"  Warning: could not update run state with fact IDs: {e}")
```

- [ ] **Step 5: Run test to verify it passes**

```
python tests/test_local_kb_ingestion.py
```

Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add ingestion/pipeline.py tests/test_local_kb_ingestion.py
git commit -m "feat: thread run_id through ingestion pipeline + write INGESTED_FACT_IDS to state"
```

---

## Task 5: `ClusterGapAnalysisAgent` — new file

**Files:**
- Create: `agents/cluster_gap_analysis.py`
- Create: `tests/test_local_kb_gap_agent.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_local_kb_gap_agent.py`:

```python
"""Test: ClusterGapAnalysisAgent coverage map and gap detection logic."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: ClusterGapAnalysisAgent ===\n")

try:
    from agents.cluster_gap_analysis import ClusterGapAnalysisAgent
    check("ClusterGapAnalysisAgent importable", True)
except ImportError as e:
    check("ClusterGapAnalysisAgent importable", False, str(e))
    sys.exit(1)

agent = ClusterGapAnalysisAgent.__new__(ClusterGapAnalysisAgent)

CLUSTER_PLAN = {
    "articles": [
        {
            "slug": "sattva-price-guide",
            "title": "Sattva Price Guide",
            "outline": ["H2: Price and Cost", "H2: Location Overview", "H2: Connectivity"],
        },
        {
            "slug": "sattva-amenities",
            "title": "Sattva Amenities",
            "outline": ["H2: Amenities", "H2: Developer Background"],
        },
    ]
}

FACTS = [
    {"id": "f1", "content": "Sattva Opus price is Rs 8500 per sqft"},
    {"id": "f2", "content": "Cost of 3BHK flat starts at Rs 1.2 crore"},
    {"id": "f3", "content": "Located in Hebbal, North Bangalore"},
    {"id": "f4", "content": "Metro station is 2km from the project"},
    {"id": "f5", "content": "Connectivity to airport takes 20 minutes"},
]

# Test _build_coverage_map
coverage = agent._build_coverage_map(CLUSTER_PLAN, FACTS)
check("_build_coverage_map returns dict keyed by slug",
      "sattva-price-guide" in coverage and "sattva-amenities" in coverage)
check("price facts map to 'Price and Cost' section",
      "f1" in coverage["sattva-price-guide"].get("Price and Cost", []) or
      "f2" in coverage["sattva-price-guide"].get("Price and Cost", []))
check("connectivity facts map to 'Connectivity' section",
      "f4" in coverage["sattva-price-guide"].get("Connectivity", []) or
      "f5" in coverage["sattva-price-guide"].get("Connectivity", []))

# Test _identify_gaps — section with 0 facts = gap
coverage_sparse = {
    "sattva-price-guide": {
        "Price and Cost": [],         # no facts → gap (critical type)
        "Location Overview": ["f3"],  # 1 non-critical fact → gap (threshold=2)
        "Connectivity": ["f4", "f5"], # 2 facts → NOT a gap
    },
    "sattva-amenities": {
        "Amenities": [],              # no facts → gap (critical type)
        "Developer Background": [],   # no facts → gap (critical type)
    },
}
gaps = agent._identify_gaps(coverage_sparse, CLUSTER_PLAN)
check("_identify_gaps flags article with no coverage",
      "sattva-amenities" in gaps, f"got: {list(gaps.keys())}")
check("_identify_gaps flags empty critical section",
      "Price and Cost" in gaps.get("sattva-price-guide", []))
check("_identify_gaps does NOT flag section with 2+ facts",
      "Connectivity" not in gaps.get("sattva-price-guide", []))

# Test _identify_gaps — fully covered = empty gaps
coverage_full = {
    "sattva-price-guide": {
        "Price and Cost": ["f1", "f2"],
        "Location Overview": ["f3", "f3"],
        "Connectivity": ["f4", "f5"],
    },
    "sattva-amenities": {
        "Amenities": ["f1", "f2"],
        "Developer Background": ["f3", "f4"],
    },
}
gaps_full = agent._identify_gaps(coverage_full, CLUSTER_PLAN)
check("_identify_gaps returns empty when all sections covered", gaps_full == {})

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
```

- [ ] **Step 2: Run test to verify it fails**

```
python tests/test_local_kb_gap_agent.py
```

Expected: FAIL — `ClusterGapAnalysisAgent importable` fails.

- [ ] **Step 3: Create `agents/cluster_gap_analysis.py`**

```python
"""
agents/cluster_gap_analysis.py — ClusterGapAnalysisAgent

Runs once per cluster, BEFORE Layer 3 begins, after a research doc has been
ingested against the run. Makes ONE batched Claude API call for all gap
sections across all articles, stores results in run state as SUPPLEMENTARY_FACTS.
"""
import json
from agents.base import AgentBase
from db.pipeline_state import PipelineState, StateKeys
from db.artifacts import save_artifact


class ClusterGapAnalysisAgent(AgentBase):
    NAME = "cluster_gap_analysis"
    READS_STATE = [StateKeys.CLUSTER_PLAN, StateKeys.INGESTED_FACT_IDS]

    # Section keyword fragments that indicate a critical, high-value section.
    # Critical sections get a lower fact threshold (1 vs 2) for gap detection.
    CRITICAL_TYPES = [
        "price", "cost", "rent", "developer", "connectivity", "metro",
        "possession", "amenities", "bhk", "floor", "size", "invest",
    ]

    def _execute(self, state: PipelineState, agent_input: dict) -> dict:
        from llm import call_llm_json
        from db.sqlite_ops import get_facts_by_run

        topic = agent_input.get("topic") or state.topic
        cluster_plan = state.require(StateKeys.CLUSTER_PLAN)
        tenant_id = getattr(self, "tenant_id", "alldoors")

        # 1. Load all run-scoped facts (single SQL query)
        facts = get_facts_by_run(self.run_id, tenant_id)
        print(f"[gap_analysis] {len(facts)} run-scoped facts loaded for run {self.run_id}")

        if not facts:
            print("[gap_analysis] No run-scoped facts found — skipping gap fill")
            state.set(StateKeys.SUPPLEMENTARY_FACTS, {})
            result = {
                "supplementary_facts": {}, "gaps_found": 0,
                "facts_from_doc": 0, "supplementary_facts_count": 0,
                "sections_gap_filled": 0,
            }
            save_artifact(self.run_id, "gap_analysis", "output", result)
            return result

        # 2. Build coverage map (local keyword matching, no API)
        coverage = self._build_coverage_map(cluster_plan, facts)

        # 3. Identify gaps (local, no API)
        gaps = self._identify_gaps(coverage, cluster_plan)
        total_gaps = sum(len(v) for v in gaps.values())
        print(f"[gap_analysis] {total_gaps} gap sections across {len(gaps)} articles")

        if not gaps:
            state.set(StateKeys.SUPPLEMENTARY_FACTS, {})
            result = {
                "supplementary_facts": {}, "gaps_found": 0,
                "facts_from_doc": len(facts), "supplementary_facts_count": 0,
                "sections_gap_filled": 0,
            }
            save_artifact(self.run_id, "gap_analysis", "output", result)
            return result

        # 4. ONE batched Claude call for all gaps across the whole cluster
        supplementary = self._batched_gap_fill(topic, facts, gaps, cluster_plan)

        # 5. Persist to state and to disk
        state.set(StateKeys.SUPPLEMENTARY_FACTS, supplementary)

        supp_count = sum(
            len(headings)
            for headings in supplementary.values()
        )
        sections_filled = sum(
            sum(1 for facts_list in headings.values() if facts_list)
            for headings in supplementary.values()
        )

        result = {
            "supplementary_facts": supplementary,
            "gaps_found": total_gaps,
            "facts_from_doc": len(facts),
            "supplementary_facts_count": supp_count,
            "sections_gap_filled": sections_filled,
        }
        save_artifact(self.run_id, "gap_analysis", "output", result)
        print(f"[gap_analysis] Done: {sections_filled} sections filled, {supp_count} headings synthesised")
        return result

    # ── Local helpers (no LLM, no network) ──────────────────────────────

    def _build_coverage_map(self, cluster_plan: dict, facts: list) -> dict:
        """
        For each article × section heading, collect fact IDs whose content
        contains at least one keyword from the heading (words > 3 chars).
        Returns {slug: {heading: [fact_id, ...]}}
        """
        facts_lower = [(f["id"], f["content"].lower()) for f in facts]
        coverage = {}
        for article in cluster_plan.get("articles", []):
            slug = article.get("slug", "")
            outline = article.get("outline", []) or []
            coverage[slug] = {}
            for heading_raw in outline:
                heading = heading_raw.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading:
                    continue
                kws = [w.lower() for w in heading.split() if len(w) > 3]
                matched = [
                    fid for fid, ftxt in facts_lower
                    if any(kw in ftxt for kw in kws)
                ]
                coverage[slug][heading] = matched
        return coverage

    def _identify_gaps(self, coverage: dict, cluster_plan: dict) -> dict:
        """
        Flag sections with insufficient fact coverage.
        Threshold: critical sections need ≥ 1 fact; others need ≥ 2.
        Returns {slug: [heading, ...]} for slugs that have at least one gap.
        """
        gaps = {}
        for article in cluster_plan.get("articles", []):
            slug = article.get("slug", "")
            outline = article.get("outline", []) or []
            article_gaps = []
            for heading_raw in outline:
                heading = heading_raw.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading:
                    continue
                fact_ids = coverage.get(slug, {}).get(heading, [])
                is_critical = any(ct in heading.lower() for ct in self.CRITICAL_TYPES)
                threshold = 1 if is_critical else 2
                if len(fact_ids) < threshold:
                    article_gaps.append(heading)
            if article_gaps:
                gaps[slug] = article_gaps
        return gaps

    # ── Single batched Claude call ───────────────────────────────────────

    def _batched_gap_fill(
        self, topic: str, facts: list, gaps: dict, cluster_plan: dict
    ) -> dict:
        from llm import call_llm_json

        tenant = getattr(self, "company_name", "AllDoors")

        # Condense facts for context — first 60, truncated to 150 chars each
        facts_condensed = [
            f"{f.get('category', 'general')}: {f['content'][:150]}"
            for f in facts[:60]
        ]

        # Build gap list with article title context
        articles_by_slug = {
            a.get("slug", ""): a for a in cluster_plan.get("articles", [])
        }
        gap_list = []
        for slug, headings in gaps.items():
            article = articles_by_slug.get(slug, {})
            gap_list.append({
                "article_title": article.get("title", slug),
                "article_slug": slug,
                "gap_sections": headings,
            })

        system = f"""You are a research assistant for {tenant} (Bangalore real estate).
Given known facts from a research document and a list of article outline sections
that have insufficient fact coverage, synthesise supplementary facts for those sections.

Rules:
- Only synthesise facts reasonably knowable about this topic in Bangalore.
- Do NOT invent specific statistics, percentages, or report names.
- Use British Indian English: "flat" not "apartment", "lakh/crore" not "million".
- NEVER use em-dashes (—).
- Return STRICT JSON matching this schema exactly:

{{
  "supplementary_facts": {{
    "article-slug": {{
      "Section Heading": ["fact sentence 1", "fact sentence 2"]
    }}
  }}
}}"""

        prompt = f"""Topic: {topic}

KNOWN FACTS FROM RESEARCH DOCUMENT ({len(facts)} total, first 60 shown):
{chr(10).join(facts_condensed)}

ARTICLES WITH GAP SECTIONS (sections marked for supplementary fact synthesis):
{json.dumps(gap_list, indent=2)}

For each gap section, provide 2-3 specific, grounded supplementary facts about
{topic} in Bangalore. Return strict JSON only."""

        result = call_llm_json(
            prompt,
            system=system,
            model_role="bulk",
            max_tokens=4000,
        )
        self._track_llm(result)
        parsed = result.get("parsed", {}) or {}
        return parsed.get("supplementary_facts", {})
```

- [ ] **Step 4: Run test to verify it passes**

```
python tests/test_local_kb_gap_agent.py
```

Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add agents/cluster_gap_analysis.py tests/test_local_kb_gap_agent.py
git commit -m "feat: add ClusterGapAnalysisAgent with coverage map and batched gap fill"
```

---

## Task 6: Orchestrator — Layer 2 ends at `awaiting_research_doc`, add `run_gap_analysis()`

**Files:**
- Modify: `orchestrator.py`

- [ ] **Step 1: Update `run_layer2()` to set `awaiting_research_doc` stage**

At the end of `run_layer2()` in `orchestrator.py` (after the `for event in graph.stream(...)` loop, before `return final_state`), add one line:

```python
    # Pause for research doc ingestion before Layer 3 begins
    update_pipeline_run(run_id, current_stage="awaiting_research_doc")
    return final_state
```

The existing `return final_state` at line 122 becomes redundant — replace it.

- [ ] **Step 2: Add `run_gap_analysis()` function to `orchestrator.py`**

Add after the `run_layer3()` function (before `_post_layer3_hook`):

```python
def run_gap_analysis(run_id):
    """
    Triggered by POST /runs/{run_id}/analyze-gaps after a research doc is ingested.
    Runs ClusterGapAnalysisAgent (one Claude call for the whole cluster),
    then sets run stage to 'layer3_ready'.
    """
    from agents.cluster_gap_analysis import ClusterGapAnalysisAgent

    run = get_pipeline_run(run_id)
    if not run:
        raise ValueError(f"Run {run_id} not found")

    try:
        _input = load_artifact(run_id, "_pipeline", "input") or {}
    except Exception:
        _input = {}
    tenant_id = _input.get("tenant_id", "alldoors")

    update_pipeline_run(run_id, current_stage="gap_analysis_running")

    agent = ClusterGapAnalysisAgent(
        run_id,
        cluster_id=run.get("cluster_id"),
        tenant_id=tenant_id,
    )
    state = PipelineState.load(run_id)
    result = agent.run({"topic": run["topic"]})

    update_pipeline_run(run_id, current_stage="layer3_ready")
    print(f"[gap_analysis] Run {run_id} → layer3_ready")
    return result
```

Also add `run_gap_analysis` to the public API comment at the top of `orchestrator.py`:

Replace line 8:
```
- run_layer1(run_id) → executes the layer1 graph
```
with no change needed — just add to the existing list in the docstring:
```
- run_gap_analysis(run_id) → runs ClusterGapAnalysisAgent, sets stage to layer3_ready
```

- [ ] **Step 3: Commit**

```bash
git add orchestrator.py
git commit -m "feat: orchestrator sets awaiting_research_doc after L2, adds run_gap_analysis()"
```

---

## Task 7: Lead writer — run-scoped `_pull_kb_facts()`

**Files:**
- Modify: `agents/lead_writer.py`
- Create: `tests/test_local_kb_lead_writer.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_local_kb_lead_writer.py`:

```python
"""Test: Lead writer switches to run-scoped mode when INGESTED_FACT_IDS in state."""
import sys, os, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: Lead Writer Run-Scoped Mode ===\n")

from agents.lead_writer import LeadWriterAgent

src = inspect.getsource(LeadWriterAgent._pull_kb_facts)

# 1. _pull_kb_facts checks for INGESTED_FACT_IDS in state
check("_pull_kb_facts checks StateKeys.INGESTED_FACT_IDS",
      "INGESTED_FACT_IDS" in src)

# 2. _pull_kb_facts routes to run-scoped helper when present
check("_pull_kb_facts calls _pull_run_scoped_facts when flag set",
      "_pull_run_scoped_facts" in src)

# 3. _pull_kb_facts falls back to global KB when flag absent
check("_pull_kb_facts calls _pull_global_kb_facts as fallback",
      "_pull_global_kb_facts" in src)

# 4. _pull_run_scoped_facts exists
check("_pull_run_scoped_facts method exists",
      hasattr(LeadWriterAgent, "_pull_run_scoped_facts"))

# 5. _pull_global_kb_facts exists (renamed original)
check("_pull_global_kb_facts method exists",
      hasattr(LeadWriterAgent, "_pull_global_kb_facts"))

# 6. _organize_facts_by_section exists
check("_organize_facts_by_section method exists",
      hasattr(LeadWriterAgent, "_organize_facts_by_section"))

# 7. _pull_run_scoped_facts uses get_facts_by_run (SQL, not ChromaDB)
run_src = inspect.getsource(LeadWriterAgent._pull_run_scoped_facts)
check("_pull_run_scoped_facts uses get_facts_by_run", "get_facts_by_run" in run_src)
check("_pull_run_scoped_facts does NOT call search_facts (ChromaDB)",
      "search_facts" not in run_src)

# 8. _organize_facts_by_section does keyword matching (no ChromaDB calls)
org_src = inspect.getsource(LeadWriterAgent._organize_facts_by_section)
check("_organize_facts_by_section does not call search_facts",
      "search_facts" not in org_src)

# 9. Functional: _organize_facts_by_section assigns facts to sections
agent = LeadWriterAgent.__new__(LeadWriterAgent)
facts_raw = [
    {"id": "f1", "content": "Price of 3BHK is Rs 1.2 crore", "category": "property",
     "location": "Sattva", "source_title": "doc.pdf"},
    {"id": "f2", "content": "Metro connectivity is excellent", "category": "infrastructure",
     "location": "Sattva", "source_title": "doc.pdf"},
    {"id": "f3", "content": "Developer has 80 projects in Bangalore", "category": "other",
     "location": "Sattva", "source_title": "doc.pdf"},
]
outline = ["H2: Price and Cost", "H2: Connectivity", "H2: Developer Background"]
result = agent._organize_facts_by_section(facts_raw, outline)
check("_organize_facts_by_section returns dict with 'general' key", "general" in result)
check("price fact assigned to price section",
      any(f["id"] == "f1" for f in result.get("Price and Cost", [])))
check("connectivity fact assigned to connectivity section",
      any(f["id"] == "f2" for f in result.get("Connectivity", [])))

# 10. _pull_kb_facts signature accepts state parameter
sig = inspect.signature(LeadWriterAgent._pull_kb_facts)
check("_pull_kb_facts accepts state parameter", "state" in sig.parameters)

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
```

- [ ] **Step 2: Run test to verify it fails**

```
python tests/test_local_kb_lead_writer.py
```

Expected: multiple FAILs — `_pull_run_scoped_facts` not found, `state` parameter missing.

- [ ] **Step 3: Refactor `_pull_kb_facts()` in `agents/lead_writer.py`**

Replace the existing `_pull_kb_facts` method (lines 417–475) with:

```python
    def _pull_kb_facts(self, article, primary_kw, topic, outline, state=None):
        """
        Dispatcher: uses run-scoped mode if INGESTED_FACT_IDS is in state,
        otherwise falls back to global ChromaDB KB (legacy mode).
        """
        if state is None:
            from db.pipeline_state import PipelineState
            state = PipelineState.load(self.run_id)

        from db.pipeline_state import StateKeys
        if state.get(StateKeys.INGESTED_FACT_IDS):
            return self._pull_run_scoped_facts(article, outline, state)
        return self._pull_global_kb_facts(article, primary_kw, topic, outline)

    def _pull_run_scoped_facts(self, article, outline, state):
        """
        Run-scoped mode: one SQL query for doc facts + dict lookup for
        supplementary facts pre-computed by ClusterGapAnalysisAgent.
        No ChromaDB queries.
        """
        from db.sqlite_ops import get_facts_by_run
        from db.pipeline_state import StateKeys

        tenant_id = getattr(self, "tenant_id", "alldoors")
        facts_raw = get_facts_by_run(self.run_id, tenant_id)

        # Supplementary facts from ClusterGapAnalysisAgent (may be absent on skip)
        supplementary = state.get(StateKeys.SUPPLEMENTARY_FACTS) or {}
        article_supp = supplementary.get(article.get("slug", ""), {})

        # Section-based assignment
        facts_by_section = self._organize_facts_by_section(facts_raw, outline)

        # Merge supplementary facts into the section map
        for heading, supp_list in article_supp.items():
            section_facts = facts_by_section.setdefault(heading, [])
            for text in supp_list:
                section_facts.append({
                    "id": "",
                    "text": text,
                    "metadata": {"source": "gap_analysis_synthesised"},
                    "distance": 0,
                    "_section": heading,
                })

        # Flatten for downstream consumers + mark sections
        result = []
        seen = set()
        for section, sfacts in facts_by_section.items():
            for f in sfacts:
                txt = f.get("text", "")
                if txt and txt not in seen:
                    seen.add(txt)
                    f["_section"] = section
                    result.append(f)

        self._kb_facts_by_section = facts_by_section
        doc_count = len(facts_raw)
        supp_count = sum(len(v) for v in article_supp.values())
        print(f"  [run-scoped] {len(result)} facts — {doc_count} from doc, {supp_count} supplementary")
        return result

    def _organize_facts_by_section(self, facts_raw: list, outline: list) -> dict:
        """
        Assign each fact to the first outline section whose heading keywords
        appear in the fact content. Facts matching no heading go to 'general'.
        Pure local string matching — no embeddings, no API calls.
        """
        headings = [
            h.replace("H2: ", "").replace("H3: ", "").strip()
            for h in outline
        ]
        facts_by_section = {"general": []}

        for f in facts_raw:
            text_lower = f["content"].lower()
            assigned = False
            for heading in headings:
                if not heading:
                    continue
                kws = [w.lower() for w in heading.split() if len(w) > 3]
                if any(kw in text_lower for kw in kws):
                    entry = {
                        "id": f["id"],
                        "text": f["content"],
                        "metadata": {
                            "source": f.get("source_title", ""),
                            "category": f.get("category", ""),
                            "location": f.get("location", ""),
                        },
                        "distance": 0,
                    }
                    facts_by_section.setdefault(heading, []).append(entry)
                    assigned = True
                    break

            if not assigned:
                facts_by_section["general"].append({
                    "id": f["id"],
                    "text": f["content"],
                    "metadata": {
                        "source": f.get("source_title", ""),
                        "category": f.get("category", ""),
                        "location": f.get("location", ""),
                    },
                    "distance": 0,
                })

        return facts_by_section

    def _pull_global_kb_facts(self, article, primary_kw, topic, outline):
        """
        Legacy mode: per-section ChromaDB semantic search against the global KB.
        Used when no research doc has been ingested for this run.
        """
        facts = []
        facts_by_section = {}

        try:
            from db.chroma_ops import search_facts
            seen = set()
            location_filter = {"location": topic} if topic else None

            def _fetch_dedupe(query, top_k=8):
                results = []
                if location_filter:
                    try:
                        for f in search_facts(query, top_k=top_k,
                                              where_filter=location_filter):
                            if f["text"] not in seen:
                                seen.add(f["text"])
                                results.append(f)
                    except Exception:
                        pass
                for f in search_facts(query, top_k=top_k):
                    if f["text"] not in seen:
                        seen.add(f["text"])
                        results.append(f)
                return results

            # General queries
            for q in [primary_kw, f"{primary_kw} Bangalore", topic]:
                for f in _fetch_dedupe(q, top_k=10):
                    f["_section"] = "general"
                    facts.append(f)
                    facts_by_section.setdefault("general", []).append(f)

            # Per-section queries
            for h in outline[:20]:
                heading = h.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading or heading.startswith("#"):
                    continue
                for f in _fetch_dedupe(f"{heading} {topic}", top_k=6):
                    f["_section"] = heading
                    facts.append(f)
                    facts_by_section.setdefault(heading, []).append(f)

        except Exception as e:
            print(f"  Warning: ChromaDB search failed: {e}")
            print(f"  Warning: Article will be written WITHOUT knowledge base facts.")
            self._kb_failed = True
            return facts

        self._kb_facts_by_section = facts_by_section
        print(f"  KB facts: {len(facts)} total across {len(facts_by_section)} sections")
        return facts
```

- [ ] **Step 4: Update the call site in `_execute()` to pass `state`**

In `_execute()`, find the line (around line 158):

```python
        kb_facts = self._pull_kb_facts(article, primary_kw, topic, outline)
```

Replace with:

```python
        kb_facts = self._pull_kb_facts(article, primary_kw, topic, outline, state)
```

- [ ] **Step 5: Run test to verify it passes**

```
python tests/test_local_kb_lead_writer.py
```

Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add agents/lead_writer.py tests/test_local_kb_lead_writer.py
git commit -m "feat: lead writer run-scoped mode bypasses global KB when INGESTED_FACT_IDS present"
```

---

## Task 8: App routes — ingest, analyze-gaps, skip-doc, gap-analysis report

**Files:**
- Modify: `app.py`

- [ ] **Step 1: Add `run_gap_analysis` to imports in `app.py`**

Find the orchestrator import block (around line 77):

```python
from orchestrator import (
    approve_gate,
    reject_gate,
```

Add `run_gap_analysis` to the import list:

```python
from orchestrator import (
    approve_gate,
    reject_gate,
    run_layer1,
    run_layer2,
    run_layer3,
    run_gap_analysis,
    ...
)
```

(Add it to the existing import — do not duplicate the full import block.)

- [ ] **Step 2: Update `_job_state_for_run()` in `app.py` to include gap job**

Find `_job_state_for_run()` (around line 277). Replace with:

```python
def _job_state_for_run(run_id: str) -> dict:
    return {
        "l1": job_manager.is_active(f"{run_id}:l1"),
        "l2": job_manager.is_active(f"{run_id}:l2"),
        "l3": job_manager.is_active(f"{run_id}:l3"),
        "gap": job_manager.is_active(f"{run_id}:gap"),
        "errors": {
            "l1": job_manager.get_error(f"{run_id}:l1"),
            "l2": job_manager.get_error(f"{run_id}:l2"),
            "l3": job_manager.get_error(f"{run_id}:l3"),
            "gap": job_manager.get_error(f"{run_id}:gap"),
        },
    }
```

- [ ] **Step 3: Update `header_partial` route to pass panel context**

Find `async def header_partial(...)` (around line 745). Replace with:

```python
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
    return templates.TemplateResponse(request, "_header.html", _ctx(user, request=request,
        run=run,
        run_id=run_id,
        job_state=_job_state_for_run(run_id),
        ingestion_summary=ingestion_summary,
        gap_analysis_result=gap_analysis_result,
        cluster_size=cluster_size,
    ))
```

- [ ] **Step 4: Add the four new routes after the existing `/ingestion/upload` route (around line 1666)**

```python
# ─── Run-scoped research doc ingestion ─────────────────────────────────────

@app.post("/runs/{run_id}/ingest")
async def run_ingest_doc(
    request: Request,
    run_id: str,
    user: dict = Depends(require_user),
):
    """Ingest a research doc scoped to a specific run. Sets run stage to research_doc_ingested."""
    from fastapi import UploadFile
    import tempfile
    from ingestion.pipeline import ingest_document

    run = get_pipeline_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found")

    form = await request.form()
    upload: UploadFile = form.get("file")
    source_url = (form.get("source_url") or "").strip()

    if not upload:
        raise HTTPException(400, "No file uploaded")

    suffix = Path(upload.filename or "").suffix.lower() or ".txt"
    if suffix not in (".md", ".txt", ".pdf", ".docx"):
        raise HTTPException(400, f"Unsupported file type: {suffix}")

    tenant_id = getattr(request.state, "tenant_id", "alldoors") or "alldoors"

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await upload.read()
        tmp.write(content)
        tmp_path = tmp.name

    try:
        summary = ingest_document(
            tmp_path,
            run_id=run_id,
            topic=run.get("topic", ""),
            source_url=source_url,
            tenant_id=tenant_id,
        )
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    update_pipeline_run(run_id, current_stage="research_doc_ingested")
    save_artifact(run_id, "ingestion_doc", "summary", {
        "source_name": upload.filename,
        "total_facts": summary.get("total_facts", 0),
        "stages": summary.get("stages", {}),
    })
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/analyze-gaps")
async def analyze_gaps_route(run_id: str, user: dict = Depends(require_user)):
    """Trigger ClusterGapAnalysisAgent as a background job."""
    update_pipeline_run(run_id, current_stage="gap_analysis_running")
    job_manager.submit(f"{run_id}:gap", run_gap_analysis, run_id)
    return RedirectResponse(f"/?run_id={run_id}", status_code=303)


@app.post("/runs/{run_id}/skip-doc")
async def skip_research_doc(run_id: str, user: dict = Depends(require_user)):
    """Skip doc ingestion — Layer 3 will use global KB (legacy mode)."""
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
```

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "feat: add run-scoped ingest, analyze-gaps, skip-doc, gap-analysis routes"
```

---

## Task 9: Templates — `_header.html` + new `_research_doc_panel.html` + `_gap_analysis_report.html`

**Files:**
- Modify: `templates/_header.html`
- Create: `templates/_research_doc_panel.html`
- Create: `templates/_gap_analysis_report.html`

- [ ] **Step 1: Create `templates/_research_doc_panel.html`**

```html
{% set rdoc_stage = run.current_stage or '' %}
{% set rdoc_stages = ['awaiting_research_doc', 'research_doc_ingested', 'gap_analysis_running', 'layer3_ready'] %}
{% if rdoc_stage in rdoc_stages %}
<div class="card" style="margin-top:1rem;padding:1rem 1.25rem;border-left:3px solid #6366f1;">
  <h4 style="margin:0 0 0.75rem;font-size:0.95rem;color:#6366f1;">Research Document</h4>

  {% if rdoc_stage == 'awaiting_research_doc' %}
    <p style="margin:0 0 0.75rem;font-size:0.85rem;color:#6b7280;">
      Upload a research document to constrain article writing to its extracted facts.
      Facts from this document will be used exclusively during Layer 3 writing.
    </p>
    <form method="post" action="/runs/{{ run.id }}/ingest" enctype="multipart/form-data"
          style="display:flex;flex-direction:column;gap:0.5rem;">
      <input type="file" name="file" accept=".pdf,.docx,.md,.txt" required
             style="font-size:0.85rem;">
      <input type="text" name="source_url" placeholder="Source URL (optional)"
             style="font-size:0.85rem;padding:0.35rem 0.5rem;border:1px solid #d1d5db;border-radius:4px;">
      <div style="display:flex;gap:0.5rem;margin-top:0.25rem;">
        <button type="submit" class="btn-primary" style="font-size:0.85rem;">
          Ingest Document
        </button>
      </div>
    </form>
    <form method="post" action="/runs/{{ run.id }}/skip-doc" style="margin-top:0.5rem;">
      <button type="submit" style="background:none;border:none;color:#9ca3af;cursor:pointer;font-size:0.8rem;text-decoration:underline;padding:0;">
        Skip → Use Global KB instead
      </button>
    </form>

  {% elif rdoc_stage == 'research_doc_ingested' %}
    {% set ing = ingestion_summary or {} %}
    <p style="margin:0 0 0.75rem;font-size:0.85rem;">
      ✓ <strong>{{ ing.get('source_name', 'Document') }}</strong> —
      {{ ing.get('total_facts', 0) }} facts extracted
    </p>
    <form method="post" action="/runs/{{ run.id }}/analyze-gaps">
      <button type="submit" class="btn-primary" style="font-size:0.85rem;"
              {% if (job_state or {}).get('gap') %}disabled{% endif %}>
        {% if (job_state or {}).get('gap') %}
          ⏳ Analysing gaps…
        {% else %}
          Analyse Gaps &amp; Prepare Writing
        {% endif %}
      </button>
    </form>

  {% elif rdoc_stage == 'gap_analysis_running' %}
    <p style="margin:0;font-size:0.85rem;color:#6b7280;">
      ⏳ Analysing gaps across {{ cluster_size or '?' }} articles…
    </p>
    {% set gap_err = ((job_state or {}).get('errors') or {}).get('gap') %}
    {% if gap_err %}
    <div style="margin-top:0.5rem;padding:0.5rem;background:#fef2f2;border-radius:4px;font-size:0.8rem;color:#dc2626;">
      ❌ Gap analysis failed: {{ gap_err.get('error', 'unknown error') }}
    </div>
    {% endif %}

  {% elif rdoc_stage == 'layer3_ready' %}
    {% set gr = gap_analysis_result or {} %}
    <p style="margin:0 0 0.5rem;font-size:0.85rem;">✅ Gap Analysis Complete</p>
    <ul style="margin:0 0 0.75rem;padding-left:1.25rem;font-size:0.82rem;color:#374151;">
      <li>{{ gr.get('facts_from_doc', 0) }} facts from research document</li>
      <li>{{ gr.get('sections_gap_filled', 0) }} sections gap-filled by Claude</li>
      <li>{{ gr.get('gaps_found', 0) }} total gap sections identified</li>
    </ul>
    <a href="/runs/{{ run.id }}/gap-analysis"
       style="font-size:0.82rem;color:#6366f1;text-decoration:underline;">
      View Gap Report →
    </a>
  {% endif %}
</div>
{% endif %}
```

- [ ] **Step 2: Update `templates/_header.html` — include panel + update L3 button logic**

At line 13, extend `l2_done` to include the new stages:

```html
    {% set l2_done = stage in ['layer2_done', 'awaiting_research_doc', 'research_doc_ingested', 'gap_analysis_running', 'layer3_ready', 'layer3_writing', 'done', 'interlink_ready', 'interlink_export_failed', 'interlink_ingest_failed'] %}
```

At line 17, add a new variable `l3_ready`:

```html
    {% set l3_ready = stage in ['layer3_ready', 'layer2_done'] or status == 'completed' %}
```

Replace the L3 button form (lines 53–58):

```html
    <form method="post" action="/runs/{{ run.id }}/layer/l3" style="display:inline">
      <button type="submit" class="btn-primary"
              {% if l3_running or not run.cluster_id or status == 'cancelled' or not l3_ready %}disabled{% endif %}>
        {% if l3_running %}⏳ L3 running…
        {% elif status == 'completed' %}🔁 Re-run L3
        {% elif not l3_ready %}⏸ Awaiting doc
        {% else %}▶ Layer 3
        {% endif %}
      </button>
    </form>
```

At the very end of `_header.html`, before the closing `</div>`, add:

```html
  {% include "_research_doc_panel.html" %}
```

- [ ] **Step 3: Create `templates/_gap_analysis_report.html`**

```html
{% extends "base.html" %}
{% block content %}
<div style="max-width:860px;margin:2rem auto;padding:0 1rem;">
  <h2>Gap Analysis Report</h2>
  <p><a href="/?run_id={{ run_id }}">← Back to run</a></p>

  {% if not result %}
    <p style="color:#6b7280;">No gap analysis data found for this run.</p>
  {% else %}
    <div style="display:flex;gap:2rem;margin-bottom:1.5rem;flex-wrap:wrap;">
      <div class="stat-box">
        <div style="font-size:1.5rem;font-weight:700;">{{ result.get('facts_from_doc', 0) }}</div>
        <div style="font-size:0.8rem;color:#6b7280;">Facts from Doc</div>
      </div>
      <div class="stat-box">
        <div style="font-size:1.5rem;font-weight:700;">{{ result.get('gaps_found', 0) }}</div>
        <div style="font-size:0.8rem;color:#6b7280;">Gap Sections Found</div>
      </div>
      <div class="stat-box">
        <div style="font-size:1.5rem;font-weight:700;">{{ result.get('sections_gap_filled', 0) }}</div>
        <div style="font-size:0.8rem;color:#6b7280;">Sections Gap-Filled</div>
      </div>
    </div>

    {% set supp = result.get('supplementary_facts', {}) %}
    {% if supp %}
      <h3>Supplementary Facts by Article</h3>
      {% for slug, sections in supp.items() %}
        <details style="margin-bottom:1rem;border:1px solid #e5e7eb;border-radius:6px;">
          <summary style="padding:0.75rem 1rem;cursor:pointer;font-weight:600;">
            {{ slug }}
          </summary>
          <div style="padding:0.75rem 1rem;">
            {% for heading, facts in sections.items() %}
              <p style="font-weight:600;margin:0.75rem 0 0.25rem;color:#374151;">{{ heading }}</p>
              <ul style="margin:0;padding-left:1.25rem;">
                {% for fact in facts %}
                  <li style="font-size:0.875rem;margin-bottom:0.25rem;">{{ fact }}</li>
                {% endfor %}
              </ul>
            {% endfor %}
          </div>
        </details>
      {% endfor %}
    {% else %}
      <p style="color:#6b7280;">No supplementary facts were needed — research document had full coverage.</p>
    {% endif %}
  {% endif %}
</div>
{% endblock %}
```

- [ ] **Step 4: Commit**

```bash
git add templates/_research_doc_panel.html templates/_header.html templates/_gap_analysis_report.html
git commit -m "feat: add research doc panel to run header + gap analysis report page"
```

---

## Self-Review Checklist

- [x] **Spec coverage:** All 9 spec sections implemented across 8 tasks
- [x] **Schema migration:** `init_db()` migration pattern matches existing (try/except, runs safely on old DBs)
- [x] **Backward compat:** `insert_fact()` `run_id=None` default; lead writer falls back to global KB when no `INGESTED_FACT_IDS`; L3 button also enables on `layer2_done` for old runs
- [x] **Type consistency:** `get_facts_by_run()` returns `list[dict]` matching `get_facts()` return type; `_organize_facts_by_section()` returns dicts with `id`/`text`/`metadata`/`distance` matching ChromaDB results format used by `_format_facts_block()`
- [x] **No placeholders:** Every step has actual code
- [x] **Orchestrator import:** `run_gap_analysis` added to orchestrator and imported in `app.py`
- [x] **State key collision:** `SUPPLEMENTARY_FACTS` is a new key — no collision with `INGESTED_FACT_IDS`
