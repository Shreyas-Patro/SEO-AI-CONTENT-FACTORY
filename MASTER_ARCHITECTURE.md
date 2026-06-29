# MASTER ARCHITECTURE ANALYSIS — BlogContent AI Agent Swarm

---

## SECTION 1: GRAPH TOPOLOGY

### Three Independent LangGraph Subgraphs

The system is NOT one monolithic graph. Three separate `StateGraph` objects are compiled independently, each with its own `MemorySaver()` checkpointer. They are invoked sequentially by `orchestrator.py`.

---

**LAYER 1 GRAPH** — `build_layer1_graph()` in `graph/pipeline.py`

```
START → node_trend_scout → node_competitor_spy → node_keyword_mapper → node_seo_intelligence_engine → END
```

- All edges are **unconditional** (linear chain).
- Thread ID: `{run_id}-l1`
- Triggers: `POST /runs/{run_id}/layer/l1` or initial `POST /runs/new`

---

**LAYER 2 GRAPH** — `build_layer2_graph()` in `graph/pipeline.py`

```
START → node_content_architect → node_faq_architect → node_research_prompt → END
```

- All edges are **unconditional** (linear chain).
- Thread ID: `{run_id}-l2`
- Requires: `gate_status == "approved"` checked in `orchestrator.py` before invocation (not a graph edge)
- Triggers: `POST /runs/{run_id}/gate/approve` → `POST /runs/{run_id}/layer/l2`

---

**LAYER 3 GRAPH** — `build_layer3_graph()` in `graph/pipeline.py`

```
START → node_layer3_init
             │
             └─(gate_status == "approved")
                                                              ▼
                                                    node_lead_writer
                                                          │
                                                          ▼
                                                 node_fact_verifier
                                                          │
                                                          ▼
                                                 node_brand_auditor
                                                          │
                                                          ▼
                                                  node_supervisor
                                               │               │
              (supervisor_after_audit:"rewriter")              │ ("meta_tagger")
                         │                                     │
                         ▼                                     ▼
                   node_rewriter                      node_meta_tagger
                         │                                     │
                         └─────────────────────────────────────┘
                                                               │
                                                               ▼
                                                    node_advance_queue
                                                     │              │
        (supervisor_after_advance:"lead_writer")     │              │ ("END")
                         │                                          │
                         ▼                                          ▼
                 node_lead_writer                                  END
                 (next article loop)
```

- Thread ID: `{run_id}-l3`
- `recursion_limit: 200`
- **Quality loop**: `lead_writer → fact_verifier → brand_auditor → supervisor → rewriter → fact_verifier` (can cycle multiple times per article until thresholds met or circuit breaker fires)
- Triggers: `POST /runs/{run_id}/layer/l3`

---

**BETWEEN-LAYER STEPS** (NOT in any graph):
1. After Layer 1: human gate review via dashboard → `POST /runs/{run_id}/gate/approve`
2. After Layer 2: research doc upload → `POST /runs/{run_id}/ingest`
3. After ingestion: gap analysis → `POST /runs/{run_id}/analyze-gaps` → `ClusterGapAnalysisAgent.run()` (standalone)
4. After Layer 3: `_post_layer3_hook()` auto-fires → exports articles → runs link engine ingest

---

### Graph Compilation

Each graph is built with:
```python
StateGraph(PipelineGraphState)
graph.add_node(...)
graph.add_edge(...)
graph.add_conditional_edges(...)
graph.set_entry_point("...")
compiled = graph.compile(checkpointer=MemorySaver())
```

---

## SECTION 2: STATE SCHEMA

### 2A. LangGraph State — `PipelineGraphState` (`graph/state.py`)

This TypedDict flows through all LangGraph nodes. Annotated fields use custom reducers.

| Field | Type | Reducer | Description |
|---|---|---|---|
| `run_id` | `str` | replace | Unique run identifier |
| `topic` | `str` | replace | The seed topic string |
| `cluster_id` | `Optional[str]` | replace | SQLite cluster ID (set by content_architect) |
| `tenant_id` | `str` | replace | "alldoors" or "vault" |
| `current_stage` | `str` | replace | Stage tracking string |
| `layer1_done` | `bool` | replace | True after Layer 1 completes |
| `layer2_done` | `bool` | replace | True after Layer 2 completes |
| `gate_status` | `str` | replace | "pending" / "approved" / "rejected" |
| `articles_queue` | `List[str]` | replace | Article IDs still to be written |
| `current_article_id` | `Optional[str]` | replace | Currently processing article |
| `completed_articles` | `List[str]` | `_extend_list` (append-only) | Article IDs that finished Layer 3 |
| `failed_articles` | `List[Dict]` | `_extend_list` (append-only) | {article_id, error} pairs |
| `article_iteration` | `Dict[str, int]` | `_merge_dict` (key-wise update) | Rewrite iteration count per article |
| `article_scores` | `Dict[str, Dict[str, float]]` | `_merge_dict` (key-wise update) | Quality scores per article per iteration |
| `last_fact_verifier_output` | `Dict[str, Any]` | replace | Output of most recent fact_verifier run |
| `last_brand_auditor_output` | `Dict[str, Any]` | replace | Output of most recent brand_auditor run |
| `total_cost_usd` | `float` | replace | Cumulative LLM + SERP cost |
| `total_llm_calls` | `int` | replace | Cumulative LLM call count |
| `total_serp_calls` | `int` | replace | Cumulative SERP API call count |
| `errors` | `List[Dict]` | `_extend_list` (append-only) | Error records |

**Implicit fields set by supervisor_node.py at runtime:**
- `supervisor_decision`: `"PASS"` / `"REWRITE"` / `"ESCALATE"`
- `supervisor_reason`: string explaining decision
- `rewrite_brief`: structured dict with ordered priorities for rewriter

---

### 2B. PipelineState — On-Disk Artifact Store (`db/pipeline_state.py`)

This is the **second state system** — a JSON-persisted flat dictionary stored in `runs/{run_id}/state.json`. All agents read from and write to this.

```
PipelineState {
    run_id: str
    topic: str
    stage: str              # "init" | agent names | "done"
    cluster_id: Optional[str]
    agents_completed: list  # ["trend_scout", "competitor_spy", ...]
    agents_failed: list     # [{"agent": name, "error": str}, ...]
    shared: dict            # all agent outputs keyed by StateKeys
}
```

**StateKeys enum** (from `db/pipeline_state.py`) — keys used in `shared` dict:

| Key | String Value | Set by | Read by |
|---|---|---|---|
| `TREND_DATA` | `"trend_data"` | trend_scout | competitor_spy, keyword_mapper, seo_intel, content_architect, lead_writer |
| `COMPETITOR_DATA` | `"competitor_data"` | competitor_spy | keyword_mapper, seo_intel |
| `KEYWORD_MAP` | `"keyword_map"` | keyword_mapper | seo_intel, content_architect, faq_architect |
| `INTELLIGENCE_BRIEF` | `"intelligence_brief"` | seo_intelligence_engine | content_architect, research_prompt_generator |
| `CLUSTER_PLAN` | `"cluster_plan"` | content_architect | faq_architect, research_prompt_generator, lead_writer |
| `ARTICLE_BRIEFS` | `"article_briefs"` | content_architect | lead_writer |
| `FAQ_PLAN` | `"faq_plan"` | faq_architect | research_prompt_generator |
| `RESEARCH_PROMPT` | `"research_prompt"` | research_prompt_generator | lead_writer |
| `RESEARCH_DOC` | `"research_doc"` | ingestion pipeline | lead_writer |
| `INGESTED_FACT_IDS` | `"ingested_fact_ids"` | ingestion pipeline | cluster_gap_analysis, lead_writer |
| `SUPPLEMENTARY_FACTS` | `"supplementary_facts"` | cluster_gap_analysis | lead_writer |
| `DRAFTS` | `"drafts"` | lead_writer | fact_verifier |
| `CLUSTER_ID` | `"cluster_id"` | content_architect | all Layer 3 agents |
| `OPPORTUNITY_MATRIX` | `"opportunity_matrix"` | seo_intel | (viz) |

---

### 2C. Artifact Store — File System (`runs/{run_id}/`)

Each agent writes four JSON files:
- `runs/{run_id}/{agent_name}/input.json` — what the agent received
- `runs/{run_id}/{agent_name}/output.json` — what the agent returned
- `runs/{run_id}/{agent_name}/metadata.json` — cost_usd, duration_seconds, llm_calls, serp_calls, validation_problems, attempts, status
- `runs/{run_id}/{agent_name}/console.log` — captured stdout/stderr

Special files:
- `runs/{run_id}/_live.log` — live streaming log (SSE source)
- `runs/{run_id}/.paused` — pause flag file (exists = paused)
- `runs/{run_id}/_pipeline/input.json` — topic, notes, submitted_by, tenant_id
- `runs/{run_id}/ingestion_doc/summary.json` — research doc ingestion stats
- `runs/{run_id}/gap_analysis/output.json` — cluster gap analysis results
- `runs/{run_id}/state.json` — PipelineState snapshot

---

## SECTION 3: AGENT REGISTRY

### Agent 0: trend_scout (Layer 1, standalone function)

**File**: `agents/trend_scout.py`
**Type**: Standalone function `run_trend_scout()` — NOT an AgentBase subclass
**Node**: `node_trend_scout` in `graph/nodes.py`

**Inputs**:
- `seed_topic: str`
- `cluster_id: str`
- `max_serp_calls: int = 15`
- `tenant_id: str = "alldoors"`

**Internal Steps**:
1. `classify_topic()` → one of: locality / property_type / legal / finance / lifestyle / infrastructure / process / market / builder
2. Vault variant: `classify_topic_vault()` for legal_services domain
3. Generate 5 probe queries from classification
4. Google Trends via SerpAPI (1 call)
5. SERP searches — up to 15 calls; extracts PAA questions, related searches
6. Google Autocomplete — up to 5 seeds (1 SERP call each)
7. `_score_aeo_opportunity()` — 0–100 per SERP result (checks: featured snippet presence, PAA presence, AI Overview signals, low word count of results, question format)
8. LLM analysis call → produces `analysis` dict

**LLM**: `call_llm_json`, `model_role="bulk"`, `max_tokens=4096`

**Outputs** (written to `TREND_DATA`):
```json
{
  "topic": "",
  "classification": "",
  "raw_data": {
    "trends": {},
    "paa_questions": [],
    "related_searches": [],
    "autocomplete": [],
    "serp_results_summary": [],
    "aeo_scores": {}
  },
  "analysis": {
    "intent_clusters": [],
    "content_gaps": [],
    "aeo_targets": [],
    "competitor_insights": [],
    "top_5_priority_queries": []
  },
  "competitor_tracker": {},
  "serp_calls_used": 0,
  "cost_usd": 0.0
}
```

---

### Agent 1: competitor_spy (Layer 1, CompetitorSpyAgent)

**File**: `agents/competitor_spy.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[TREND_DATA]`
**WRITES_STATE**: `[COMPETITOR_DATA]`
**Model**: `model_role="architect"`, `max_tokens=6000`

**Internal Steps**:
1. **Phase 1 — SERP collection**:
   - Runs probe queries from TREND_DATA
   - Classifies each URL by `content_type` (hub/spoke/faq/news/listing)
   - Estimates impressions using CTR model (position 1=28%, 2=15%, 3=11%...)
2. **Phase 2 — Content fetching**:
   - `httpx.get()` for top-3-ranked competitor URLs (up to 8 total)
   - Extracts `word_count`, `h2_count`, `has_faq_schema`
3. **Phase 3 — LLM synthesis**

**Default competitors** (alldoors): `magicbricks.com, nobroker.in, housing.com, 99acres.com`
Per-tenant competitor list via `config_loader.get_competitors(tenant_id)`

**Outputs** (written to `COMPETITOR_DATA`):
```json
{
  "topic": "",
  "competitor_coverage": {"domain": "hit_count"},
  "raw_results": [],
  "url_inventory": [{"url": "", "domain": "", "position": 0, "content_type": "", "est_impressions": 0, "word_count": 0}],
  "domain_stats": {},
  "analysis": {
    "competitor_summary": "",
    "serp_ownership": {},
    "aeo_opportunities": [],
    "coverage_gaps": [],
    "strategic_brief": ""
  },
  "uncovered_queries": []
}
```

---

### Agent 2: keyword_mapper (Layer 1, KeywordMapperAgent)

**File**: `agents/keyword_mapper.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[TREND_DATA, COMPETITOR_DATA]`
**WRITES_STATE**: `[KEYWORD_MAP]`
**Model**: `model_role="bulk"`, `max_tokens=4096`

**Internal Steps**:
- Pure LLM call — builds payload from PAA questions + related searches + autocomplete + content gaps
- No external API calls

**Outputs** (written to `KEYWORD_MAP`):
```json
{
  "topic": "",
  "keyword_groups": [{
    "group_name": "",
    "primary_keyword": "",
    "supporting_keywords": [],
    "intent": "",
    "estimated_volume": 0,
    "competition": "",
    "opportunity_score": 0
  }],
  "summary": ""
}
```

---

### Agent 3: seo_intelligence_engine (Layer 1, SeoIntelligenceEngine)

**File**: `agents/seo_intelligence_engine.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[TREND_DATA, COMPETITOR_DATA, KEYWORD_MAP]`
**WRITES_STATE**: `[INTELLIGENCE_BRIEF]`
**Model**: **NO LLM CALLS** — pure algorithmic processing

**Internal Steps**:
1. SERP ownership map — which domains own which keyword groups
2. Snippet sniper — takeover scores 0–100 per snippet opportunity
3. Schema vacuums — missing JSON-LD schema types per keyword cluster
4. AEO quick wins — question-format keywords with low snippet saturation
5. Keyword volumes — tries: (a) Google Ads Keyword Planner (6 env vars needed), (b) SerpAPI `google_ads` endpoint, (c) proxy fallback from estimated_volume in KEYWORD_MAP
6. Content brief signals per keyword group
7. `_density_targets()` — computes keyword frequency targets: `target = ceil(word_count / 200 * (log(volume+1)/log(10)) * (1/competition_score))`

**External APIs used**:
- `google.ads.googleads` library (optional, needs 6 env vars)
- SerpAPI `google_ads` endpoint (fallback)

**Outputs** (written to `INTELLIGENCE_BRIEF`):
```json
{
  "serp_ownership_map": {},
  "snippet_snipers": [{"keyword": "", "url": "", "takeover_score": 0, "schema_type": ""}],
  "schema_vacuums": [],
  "aeo_quick_wins": [],
  "keyword_volumes": {"keyword": {"volume": 0, "competition": "", "cpc": 0}},
  "content_brief_signals": {"group_name": {}},
  "keyword_density_plan": {"keyword": {"target_count": 0, "per_1000_words": 0}}
}
```

---

### Agent 4: content_architect (Layer 2, ContentArchitectAgent)

**File**: `agents/content_architect.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[KEYWORD_MAP, INTELLIGENCE_BRIEF]`
**WRITES_STATE**: `[CLUSTER_PLAN]`
**Model**: `model_role="architect"`, `max_tokens=16000`
**System prompt**: reads `prompts/content_architect.md`

**Internal Steps**:
1. Queries ChromaDB for relevant facts (contextual enrichment)
2. Queries NetworkX knowledge graph for existing articles
3. Reads competitor depth floor from INTELLIGENCE_BRIEF (beat by 20%, cap 2500w)
4. Classifies each planned article: timely vs evergreen (rising queries block)
5. LLM call → full cluster plan with hub/spoke/sub-spoke/FAQ hierarchy
6. Creates cluster in SQLite via `create_cluster()`
7. Creates each article via `create_article()` — status="planned"

**Outputs** (written to `CLUSTER_PLAN`):
```json
{
  "cluster_id": "",
  "cluster_plan": {
    "articles": [{
      "title": "",
      "slug": "",
      "type": "hub|spoke|sub-spoke|faq",
      "target_keywords": [],
      "word_count_target": 0,
      "outline": [],
      "internal_links": [],
      "faq_count": 0,
      "notes": ""
    }]
  },
  "articles_created": 0
}
```

---

### Agent 5: faq_architect (Layer 2, FAQArchitectAgent)

**File**: `agents/faq_architect.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[KEYWORD_MAP, CLUSTER_PLAN]`
**WRITES_STATE**: `[FAQ_PLAN]`
**Model**: `model_role="architect"`, `max_tokens=16000`

**Internal Steps**:
1. Fetches all articles from SQLite by cluster_id
2. Single LLM call → 5–8 FAQs per article for ALL articles simultaneously
3. Gap-fill pass: if any articles missing FAQs, re-prompts LLM for those specifically
4. Persists each article's FAQs to `articles.faq_json` via `update_article()`
5. Custom `_validate_output()` — fails if fewer than 3 articles have FAQs

**Outputs** (written to `FAQ_PLAN`):
```json
{
  "faqs_by_article": {"article_id": [{"question": "", "answer": "", "target_keyword": ""}]},
  "total_faqs": 0,
  "total_articles": 0,
  "expected_articles": 0,
  "coverage_pct": 0.0,
  "summary": ""
}
```

---

### Agent 6: research_prompt_generator (Layer 2, ResearchPromptGeneratorAgent)

**File**: `agents/research_prompt_generator.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[CLUSTER_PLAN, FAQ_PLAN]` + optional `INTELLIGENCE_BRIEF`
**WRITES_STATE**: `[RESEARCH_PROMPT]`
**Model**: `model_role="architect"`, `max_tokens=16000`

**Internal Steps**:
1. `_build_article_seo_brief()` for each article — assembles per-article SEO targeting packet:
   - primary_keyword, supporting_keywords, recommended_schema, snippet_format
   - paa_questions_to_answer, keyword_density_plan, competitor_to_beat
   - snippet_directive (plain-English writing instruction), est_monthly_searches
2. `_build_snippet_directive()` — maps snippet_format to writing directives:
   - `numbered-steps` → "Write as a numbered list of exact steps..."
   - `bulleted-list` → "Write as scannable bullet points..."
   - `definition-paragraph` → "Open with a concise 40-60 word definition..."
   - `comparison-table` → "Structure as a comparison table with headers..."
   - `paragraph` → "Write as dense authoritative prose..."
3. Priority research block — surfaces uncovered queries + schema vacuums
4. LLM call → master research prompt (1200–1800 words) for Perplexity

**Outputs** (written to `RESEARCH_PROMPT`):
```json
{
  "master_research_prompt": "",
  "research_questions": [],
  "article_seo_briefs": [{
    "article_id": "",
    "primary_keyword": "",
    "supporting_keywords": [],
    "recommended_schema": "",
    "snippet_format": "",
    "snippet_directive": "",
    "paa_questions_to_answer": [],
    "keyword_density_plan": {},
    "competitor_to_beat": "",
    "est_monthly_searches": 0
  }],
  "freshness_requirements": {},
  "source_priority": []
}
```

---

### Agent 7: cluster_gap_analysis (Pre-Layer-3, ClusterGapAnalysisAgent)

**File**: `agents/cluster_gap_analysis.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[CLUSTER_PLAN, INGESTED_FACT_IDS]`
**WRITES_STATE**: `[SUPPLEMENTARY_FACTS]`
**Model**: `model_role="bulk"`, `max_tokens=4000`
**Triggered**: Standalone via `run_gap_analysis(run_id)` in `orchestrator.py` — NOT in any LangGraph graph

**Internal Steps**:
1. For each article × outline section: checks if any run-scoped fact IDs contain section keywords (local coverage mapping)
2. Gap detection rules:
   - Critical sections (price/cost/rent/developer/builder/project): need ≥1 fact
   - Non-critical sections: need ≥2 facts
3. ONE batched LLM call for ALL gap sections across ALL articles simultaneously
4. Writes `SUPPLEMENTARY_FACTS` keyed by article_slug → section_heading → [fact_str, ...]

**Outputs** (written to `SUPPLEMENTARY_FACTS`):
```json
{
  "supplementary_facts": {"slug": {"heading": ["fact_str"]}},
  "gaps_found": 0,
  "facts_from_doc": 0,
  "supplementary_facts_count": 0,
  "sections_gap_filled": 0
}
```

---

### Agent 8: lead_writer (Layer 3, LeadWriterAgent)

**File**: `agents/lead_writer.py`
**Inherits**: `AgentBase`
**READS_STATE**: `[CLUSTER_PLAN, TREND_DATA]` + reads `RESEARCH_PROMPT` for SEO brief
**WRITES_STATE**: none (writes directly to SQLite)
**Model**: `call_llm()` (not JSON), `model_role="writer"`, `temperature=0.3`, `max_tokens=12000`, `use_cache=False`
**System prompt**: reads `prompts/lead_writer.md` + `prompts/brand_voice.md`

**Internal Steps**:
1. Reads article from SQLite, finds spec in cluster_plan
2. `_pull_seo_brief()` — finds per-article SEO brief from `RESEARCH_PROMPT.article_seo_briefs`
3. Fact retrieval — two modes:
   - Run-scoped: `INGESTED_FACT_IDS` in state → SQL query for those specific fact IDs
   - Global: ChromaDB similarity search
4. `_build_keyword_frequency_block()` — uses `keyword_density_plan` from SEO brief (primary) or proxy volumes (fallback)
5. Supplementary facts injection from `SUPPLEMENTARY_FACTS` state
6. First LLM call → full article draft
7. Auto-extend pass: if `word_count < 85% of target` → second LLM call to expand
8. Semantic gap fill: checks LSI term coverage; if below 60% threshold → adds paragraphs
9. Citation stripping: stores `content_md` (clean) and `content_md_with_citations` (preserves `[Source:|fid:xxx]` tags)
10. `store_article_embedding()` → ChromaDB vector store

**Outputs**:
```json
{"article_id": "", "word_count": 0, "semantic_coverage_pct": 0.0}
```

---

### Agent 9: fact_verifier (Layer 3, FactVerifierAgent)

**File**: `agents/fact_verifier.py`
**Inherits**: `AgentBase`
**Model**: `model_role="bulk"`, `max_tokens=3000` (extraction) + `max_tokens=2000` per batch
**System prompts**: `prompts/claim_extractor.md`, `prompts/fact_verifier.md`

**Internal Steps** (three-step):
1. **Extract claims** — LLM call on `content_md_with_citations` → list of factual claims
2. **Per-claim ChromaDB search** — finds supporting/conflicting facts in KB
3. **Batch verify** — groups of 5 claims per LLM call; each claim gets status: `sourced` / `unsourced` / `conflicting`

**Persistence**:
- `articles.flagged_claims` — JSON array of problematic claims
- `articles.fact_check_score` — `sourced_count / total_claims` (0.0–1.0)
- `articles.sourced_claims_count`, `unsourced_claims_count`, `conflicting_claims_count`, `total_claims_checked`
- `verification_queue` table — unsourced/conflicting items for human review
- `fact_citations` table — all claim-to-fact mappings

**Outputs** (written to `last_fact_verifier_output`):
```json
{
  "article_id": "",
  "fact_check_score": 0.0,
  "verification": {
    "total_claims": 0,
    "sourced": 0,
    "unsourced": 0,
    "conflicting": 0,
    "claims": [{"claim_text": "", "status": "", "supporting_fact_id": "", "issue": ""}]
  },
  "needs_rewrite": false
}
```

---

### Agent 10: brand_auditor (Layer 3, BrandAuditorAgent)

**File**: `agents/brand_auditor.py`
**Inherits**: `AgentBase`
**Model**: `model_role="bulk"`, `max_tokens=4096`, `cache_system=True`

**Scoring**: Two-part composite
- **40% deterministic signals** (textstat library):
  - Flesch-Kincaid readability
  - you/your density (0.3–0.8% target)
  - Citation density (footnote-style references per 1000 words)
  - Bangalore local term frequency (locality names, landmarks)
  - Number density (specific numbers/percentages per paragraph)
  - Em-dash penalty (em-dashes considered too formal)
  - Heading hierarchy (H2→H3→H4 progression)
- **60% LLM rubric** — 5 dimensions scored 1–10:
  - `knowledgeable` — technical depth
  - `conversational` — natural tone
  - `bangalore_native` — local market fluency
  - `helpful` — actionable advice
  - `specific` — concrete examples vs generalities

`brand_score = 0.4 × deterministic + 0.6 × llm_score`

**Rewrite triggers**: `brand_score < 7.0` OR `flesch < 55` OR `em_dashes > 0` OR `flagged_passages > 3`

**Outputs** (written to `last_brand_auditor_output`):
```json
{
  "article_id": "",
  "brand_score": 0.0,
  "readability": {"flesch_kincaid": 0.0, "gunning_fog": 0.0, "word_count": 0},
  "flagged_passages": [{"original_text": "", "dimension": "", "score": 0, "issue": "", "suggested_rewrite": ""}],
  "deterministic_signals": {},
  "needs_rewrite": false
}
```

---

### Agent 11: supervisor (Layer 3, supervisor_node — NOT an AgentBase subclass)

**File**: `graph/supervisor_node.py`
**Type**: Pure rule-based function — NO LLM CALLS
**Called by**: `node_supervisor` in `graph/nodes.py`

**Decision logic**:
1. Read `last_fact_verifier_output` and `last_brand_auditor_output` from LangGraph state
2. Read quality thresholds from `config.yaml`: `min_fact_check_confidence`, `min_brand_tone_score`, `min_readability_score`
3. Check `article_iteration[article_id]` — if >= `max_iterations` → ESCALATE→PASS (sets `status="needs_human_review"`)
4. **Circuit breaker**: if `brand_score_delta < 0.3 AND fact_score_delta < 0.03` between last two iterations → stops retrying (no progress)
5. If all thresholds met → **PASS**
6. If any threshold failed → **REWRITE** (builds `rewrite_brief` with ordered priorities)

**Rewrite brief structure**:
```json
{
  "priorities": [
    {"type": "fact_issues", "claims": [{"claim": "", "issue": ""}]},
    {"type": "brand_issues", "passages": [{"original": "", "issue": "", "suggested_rewrite": ""}]},
    {"type": "readability", "directive": "Simplify passages with Gunning Fog > 12..."}
  ],
  "target_fact_score": 0.0,
  "target_brand_score": 0.0
}
```

**Sets on LangGraph state**: `supervisor_decision`, `supervisor_reason`, `rewrite_brief`
**Writes to SQLite**: `add_article_history()` with stage, decision, scores

**Conditional Edge `supervisor_after_audit(state)`** — in `graph/edges.py`:
- Reads `supervisor_decision` from state
- Returns `"rewriter"` or `"meta_tagger"`

---

### Agent 12: rewriter (Layer 3, RewriterAgent)

**File**: `agents/rewriter.py`
**Inherits**: `AgentBase`
**Model**: `call_llm()`, `model_role="writer"`, `temperature=0.3`, `max_tokens=12000`, `use_cache=False`

**Internal Steps**:
1. Reads current `content_md` from SQLite
2. Reads `rewrite_brief` from LangGraph state (set by supervisor)
3. Processes priorities in order: fact_issues → brand_issues → readability
4. Surgical edits — not full rewrite; targets specific flagged passages
5. Dual-save: clean `content_md` + `content_md_with_citations`

**Outputs**:
```json
{"article_id": "", "fixes_applied": [{"type": "", "original": "", "replacement": ""}], "new_word_count": 0}
```

---

### Agent 13: meta_tagger (Layer 3, MetaTaggerAgent)

**File**: `agents/meta_tagger.py`
**Inherits**: `AgentBase`
**Model**: `model_role="bulk"`, `max_tokens=4096`
**System prompt**: `prompts/meta_tagger.md`

**Produces**:
```json
{
  "meta_title": "",
  "meta_description": "",
  "og_title": "",
  "og_description": "",
  "focus_keyword": "",
  "keywords": [],
  "semantic_keywords": [],
  "tags": [],
  "category": "",
  "target_audience": "",
  "content_intent": "",
  "schema_article": {},
  "schema_faq": {},
  "schema_breadcrumb": {},
  "image_alt_suggestions": [],
  "key_takeaways": [],
  "seo_excerpt": ""
}
```

**Persists to SQLite**: `articles.meta_title`, `articles.meta_description`, `articles.schema_json`

---

## SECTION 4: TOOL REGISTRY

### 4A. LLM — `llm.py`

**`call_llm(prompt, system, model_role, max_tokens, temperature, use_cache, cache_ttl, prefill, cache_namespace, cache_system)`**
- Routes to Anthropic Claude via `anthropic.Anthropic` client
- Local SQLite cache keyed by `MD5(model:system:prompt:prefill:cache_namespace)`
- Server-side prompt caching: if `cache_system=True` AND `len(system) > 1500 chars` → sends system as ephemeral cache block
- Retries: 3 attempts with exponential backoff (RateLimitError: 2^n × 5s; APIError: 2^n × 2s)
- Returns: `{text, tokens_in, tokens_out, cache_read_tokens, cache_write_tokens, cost_usd, model, cached}`

**`call_llm_json(prompt, system, model_role, max_tokens, cache_namespace, cache_system)`**
- Wraps `call_llm`, auto-parses JSON
- Retry chain: attempt 1 (temperature=0.1, cached) → parse → if fail: repair prompt (temperature=0, uncached)
- `_safe_json_parse()`: tries raw → strip fences → regex extract → heuristic repair → bracket-counting extraction
- Returns result with `parsed` and `parse_success` keys

**Model roles** → actual model IDs (from `config.yaml`):
- `"bulk"` → `claude-haiku-4-5-20251001` ($0.80/$4 per M tokens)
- `"architect"` → `claude-sonnet-4-6` ($3/$15 per M tokens)
- `"writer"` → `claude-sonnet-4-6` ($3/$15 per M tokens)

**Cache billing**: reads = 10% input rate; writes = 125% input rate

---

### 4B. SerpAPI Tools

All SerpAPI calls go through `serpapi` Python library or direct HTTP to `serpapi.com`.

| Engine | Used by | Purpose |
|---|---|---|
| `google` | trend_scout, competitor_spy | Standard SERP results + PAA + related |
| `google_trends` | trend_scout | Trending queries over time |
| `google_autocomplete` | trend_scout | Autocomplete suggestions |
| `google_ads` | seo_intelligence_engine | Keyword volumes (fallback) |

**Cache**: Results cached in SQLite `api_cache` table via `cache_get()/cache_set()` with TTL.

---

### 4C. ChromaDB (`db/chroma_ops.py`)

**Collection**: `content_facts` (all-MiniLM-L6-v2 embedding model, 384 dimensions)
**Operations**:
- `query_facts(query_text, n_results, tenant_id)` — similarity search; returns fact IDs + content
- `store_article_embedding(article_id, content)` — indexes completed articles
- Separate collections per tenant (namespace by tenant_id prefix)

**Used by**: content_architect (context), lead_writer (fact retrieval), fact_verifier (claim verification)

---

### 4D. SQLite (`db/sqlite_ops.py`) — `canvas.db`

**Tables**:

| Table | Key Columns | Used for |
|---|---|---|
| `pipeline_runs` | id, topic, status, gate_status, current_stage, cluster_id, submitted_by, tenant_id, total_cost_usd, total_llm_calls, total_serp_calls, total_tokens_in/out | Run lifecycle tracking |
| `articles` | id, cluster_id, title, slug, article_type, status, content_md, content_md_with_citations, meta_title, meta_description, schema_json, faq_json, target_keywords, outline, word_count, brand_tone_score, fact_check_score, readability_score, flagged_claims, sourced/unsourced/conflicting_claims_count, total_claims_checked, history, current_stage | Full article lifecycle |
| `clusters` | id, topic, hub_article_ids, spoke_article_ids, tenant_id | Content cluster grouping |
| `facts` | id, content, category, location, verbatim_quote, source_title, confidence, verified, tenant_id | Knowledge base facts |
| `verification_queue` | id, article_id, claim_text, issue_type, suggested_correction, status | Unsourced/conflicting claims |
| `fact_citations` | id, article_id, claim_text, fact_id, source_title, verbatim_quote, status | Claim-to-fact audit trail |
| `agent_runs` | id, run_id, agent_name, status, start_time, end_time, cost_usd, llm_calls, serp_calls | Agent execution tracking |
| `api_cache` | cache_key, response_json, created_at, ttl_days | LLM + SERP response cache |
| `topic_queue` | id, topic, submitted_by, tenant_id, status | Batch topic queue |

---

### 4E. NetworkX Knowledge Graph (`db/graph_ops.py`)

- Node types: article, entity (person/company/location), fact, cluster
- Edges: LINKS_TO, MENTIONS, SUPPORTS, CONTRADICTS
- Used by: content_architect (checks existing articles for overlap), viz/graph_viewer.py (vis.js export)

---

### 4F. Document Ingestion Pipeline (`ingestion/pipeline.py`)

**`ingest_document(tmp_path, run_id, topic, source_url, progress_cb, tenant_id)`**
- Stages with progress callbacks:
  1. `extract` (0–10%): PDF/DOCX/MD/TXT parsing
  2. `chunk` (10–20%): text chunking
  3. `fact_extract` (20–85%): per-chunk LLM fact extraction
  4. `plausibility` (85–100%): plausibility scoring of extracted facts
- Stores facts in SQLite `facts` table with `run_id` association (for run-scoped KB mode)
- Sets `INGESTED_FACT_IDS` in PipelineState

**Supported formats**: `.md`, `.txt`, `.pdf`, `.docx`

---

### 4G. Link Engine Integration

**`link_engine_integration.py`** + **`link_engine_bridge.py`** — separate SQLite database `link_engine.db`

Operations:
- `get_snapshot(tenant_id)` — pending/approved/rejected anchor candidates
- `approve_anchor(anchor_id, tenant_id)` — approve an internal link suggestion
- `reject_anchor(anchor_id, tenant_id)` — reject
- `edit_anchor_text(anchor_id, anchor_text, tenant_id)` — change anchor text
- `inject_all_approved(dry_run, tenant_id)` — inject approved links into article files on disk
- `ingest_single_article()`, `ingest_bulk_files()`, `ingest_bulk_paste()` — add articles to link engine corpus
- `reprocess_corpus()` — re-run phrase extraction + embedding + confidence scoring
- `cluster_pass(cluster_id, run_id)` — find internal links within a cluster
- `global_pass(cluster_id, run_id)` — find links from cluster to existing corpus

**Post-L3 hook** (`_post_layer3_hook` in `orchestrator.py`):
1. Exports cluster to `data/published_articles/{cluster_id}/`
2. Runs `link_engine.stages.article_ops.process_directory()` in-process
3. Sets run stage to `"interlink_ready"`

---

### 4H. Other Tools

| Tool | Used by | Purpose |
|---|---|---|
| `httpx` (sync HTTP) | competitor_spy | Fetches competitor page HTML for word count / schema detection |
| `textstat` | brand_auditor | Flesch-Kincaid, Gunning Fog readability scores |
| `pypdf` / `python-docx` | ingestion pipeline | Document parsing |
| `citation_stripper.py` | lead_writer, rewriter, export | Strips `[Source:|fid:xxx]` markers before publishing |
| `export_for_link_engine.py` | post-L3 hook, download endpoints | Converts articles to link-engine-ready Markdown with frontmatter |
| `scheduler.py` | startup | Background scheduler for topic queue processing |
| `jobs.py` (JobManager) | app.py | Thread-pool for background layer runs |
| `auth.py` | app.py | Session cookie auth, USERS dict, role-based access |

---

## SECTION 5: HTML UI ANALYSIS

### Technology Stack

- **Backend**: FastAPI + Jinja2 templates (directory: `templates/`)
- **Frontend**: HTMX (no React/Vue — all HTML-over-the-wire)
- **CSS**: TailwindCSS (CDN), custom dark theme
- **JS**: minimal vanilla JS + HTMX attrs
- **Live log**: Server-Sent Events (`/runs/{run_id}/log/stream`)

---

### Pages and Templates

| Route | Template | Description |
|---|---|---|
| `/` | `index.html` | Main dashboard — run list + pipeline control |
| `/landing` | `landing.html` | Public marketing page (anonymous users) |
| `/about` | `about.html` | About page |
| `/how-to-use` | `how_to_use.html` | Documentation page |
| `/login` | `login.html` | Login form |
| `/admin` | `_admin.html` | Admin panel (admin role only) |
| `/queue` | `_queue.html` | Topic batch queue |
| `/ingestion` | `_ingestion.html` | Global KB ingestion view + fact browser |
| `/graph` | `_graph.html` | NetworkX knowledge graph (vis.js) |
| `/output-viewer` | `output_viewer.html` | Dual-pane article content + SEO viewer |
| `/runs/{id}/intelligence` | `_intelligence.html` | SERP intelligence + competitor data view |
| `/runs/{id}/interlink` | `_interlink.html` | Internal linking review (tabs: pending/injected/corpus/runs) |
| `/runs/{id}/cluster-report` | `_cluster_report.html` | Full cluster SEO report |
| `/runs/{id}/report` | `_report.html` | Run summary report |
| `/runs/{id}/articles/{aid}/report` | `_article_report.html` | Per-article quality report |
| `/runs/{id}/articles/{aid}` | `_article_inspector.html` | Raw article content inspector |

---

### HTMX Partial Templates (polled by dashboard)

| Template | Endpoint | Notes |
|---|---|---|
| `_runs_list.html` | `/runs/list` | On demand |
| `_agents_grid.html` | `/runs/{id}/agents` | Every 3s while job active |
| `_header.html` | `/runs/{id}/header` | Every 3s while job active |
| `_research_doc_panel.html` | `/runs/{id}/rdoc-panel` | After ingestion upload |
| `_live_log.html` | `/runs/{id}/log` | Polling fallback |
| `_agent_detail.html` | `/runs/{id}/agent/{name}/detail` | On click |
| `_articles.html` | `/runs/{id}/articles` | On demand |
| `_gap_analysis_report.html` | `/runs/{id}/gap-analysis` | On demand |
| `_interlink_all_articles.html` | `/interlink/articles` | Tab switch |
| `_interlink_injected.html` | `/interlink/injected` | Tab switch |
| `_interlink_runs.html` | `/interlink/runs` | Tab switch |

---

### Key Dashboard Interactions

1. **New Run**: Form `POST /runs/new` (topic field) → creates run, redirects to `/?run_id={id}`
2. **Run Layer 1**: Button → `POST /runs/{id}/layer/l1` → `job_manager.submit()` → background thread
3. **Gate Approve/Reject**: Buttons → `POST /runs/{id}/gate/approve` or `/reject`
4. **Upload Research Doc**: Form `POST /runs/{id}/ingest` → returns `{job_id}` → polls `/ingestion/status/{job_id}` every 2s
5. **Analyze Gaps**: Button → `POST /runs/{id}/analyze-gaps` → `job_manager.submit(gap, run_gap_analysis)`
6. **Skip Doc**: Button → `POST /runs/{id}/skip-doc` → sets stage to `layer3_ready`
7. **Run Layer 2/3**: Buttons → `POST /runs/{id}/layer/l2` or `/l3`
8. **Agent Rerun**: Button → `POST /runs/{id}/agent/{name}/rerun` → job_manager
9. **Agent Save Edit**: Form → `POST /runs/{id}/agent/{name}/save` with JSON body
10. **Article Edit**: Textarea → `POST /articles/{id}/edit`
11. **Article Download**: Link → `GET /articles/{id}/download` (single .md) or `/runs/{id}/articles/download` (zip)
12. **Pause/Resume**: Buttons → `POST /runs/{id}/pause` or `/resume` → creates/deletes `.paused` flag file
13. **Interlink Approve**: `POST /interlink/anchor/{id}/approve`
14. **Interlink Inject**: `POST /runs/{id}/interlink/inject`
15. **Tenant Switch**: Form → `POST /switch-tenant` → sets `active_tenant` cookie

---

### Live Log Streaming

`GET /runs/{run_id}/log/stream` → SSE endpoint
- Reads `runs/{run_id}/_live.log` file
- Streams new lines every 1.5 seconds via `asyncio`
- HTMX `hx-sse` attr on log panel subscribes to this

---

## SECTION 6: BACKEND API ENDPOINTS

### Auth Endpoints (PUBLIC)
| Method | Path | Description |
|---|---|---|
| GET | `/login` | Login page |
| POST | `/login` | Submit credentials → sets session + active_tenant cookies |
| POST | `/logout` | Clear cookies → redirect to /login |
| POST | `/switch-tenant` | Set active_tenant cookie |

### Page Endpoints (require_user)
| Method | Path | Description |
|---|---|---|
| GET | `/` | Dashboard (anonymous → /landing) |
| GET | `/landing` | Marketing landing page |
| GET | `/about` | About page |
| GET | `/how-to-use` | How-to page |
| GET | `/output-viewer` | Output viewer SPA |
| GET | `/queue` | Topic queue page |
| GET | `/ingestion` | Ingestion + fact browser |
| GET | `/graph` | Knowledge graph vis.js page |
| GET | `/admin` | Admin panel (require_admin) |

### Run Management
| Method | Path | Description |
|---|---|---|
| POST | `/runs/new` | Create run from topic form |
| POST | `/runs/{id}/pause` | Create .paused flag file |
| POST | `/runs/{id}/resume` | Delete .paused flag file |
| POST | `/runs/{id}/reset_l3` | Reset run to layer2_done stage |
| POST | `/runs/{id}/gate/approve` | Approve human gate |
| POST | `/runs/{id}/gate/reject` | Reject human gate |
| POST | `/runs/{id}/layer/l1/rerun` | Rerun Layer 1 from scratch |
| POST | `/runs/{id}/layer/l2/rerun` | Rerun Layer 2 (clears L2 artifacts + state keys) |
| POST | `/runs/{id}/layer/{l1\|l2\|l3}` | Run a layer |

### HTMX Partials (polling)
| Method | Path | Partial Template |
|---|---|---|
| GET | `/runs/list` | `_runs_list.html` |
| GET | `/runs/{id}/agents` | `_agents_grid.html` |
| GET | `/runs/{id}/header` | `_header.html` |
| GET | `/runs/{id}/rdoc-panel` | `_research_doc_panel.html` |
| GET | `/runs/{id}/log` | `_live_log.html` |
| GET | `/runs/{id}/log/stream` | SSE stream (text/event-stream) |
| GET | `/runs/{id}/agent/{name}/detail` | `_agent_detail.html` |
| GET | `/runs/{id}/agent/{name}/view` | `_agent_detail.html` (competitor_spy → /intelligence) |
| GET | `/runs/{id}/articles` | `_articles.html` |
| GET | `/runs/{id}/intelligence` | `_intelligence.html` |
| GET | `/runs/{id}/gap-analysis` | `_gap_analysis_report.html` |
| GET | `/runs/{id}/artifacts` | Raw JSON artifact browser |
| GET | `/runs/{id}/report` | `_report.html` |
| GET | `/runs/{id}/cluster-report` | `_cluster_report.html` |
| GET | `/runs/{id}/articles/{aid}/report` | `_article_report.html` |
| GET | `/runs/{id}/articles/{aid}` | `_article_inspector.html` |

### Agent Controls
| Method | Path | Description |
|---|---|---|
| POST | `/runs/{id}/agent/{name}/rerun` | Rerun single agent as background job |
| POST | `/runs/{id}/agent/{name}/save` | Save edited agent output JSON |

### Article Management
| Method | Path | Description |
|---|---|---|
| POST | `/articles/{id}/save` | Save content_md (status unchanged) |
| POST | `/articles/{id}/edit` | Save content_md (status="edited", adds history) |
| POST | `/articles/{id}/delete` | Hard delete from SQLite |
| POST | `/articles/bulk-delete` | Delete multiple articles (JSON body: article_ids[]) |
| POST | `/articles/{id}/faq/{idx}/delete` | Delete FAQ by index |
| GET | `/articles/{id}/download` | Download single article as .md |
| GET | `/runs/{id}/articles/download` | Download all cluster articles as .zip |
| GET | `/runs/{id}/articles/download_for_link_engine` | Download link-engine-ready .zip |
| GET | `/articles/{id}/download_for_link_engine` | Download single link-engine-ready .md |

### Research Doc Ingestion
| Method | Path | Description |
|---|---|---|
| GET | `/ingestion/status/{job_id}` | Poll ingestion job (no auth, UUID-gated) |
| POST | `/ingestion/upload` | Global KB ingestion upload |
| POST | `/runs/{id}/ingest` | Run-scoped research doc upload → returns {job_id} |
| POST | `/runs/{id}/analyze-gaps` | Trigger ClusterGapAnalysisAgent |
| POST | `/runs/{id}/skip-doc` | Skip doc ingestion, use global KB |

### Internal Linking
| Method | Path | Description |
|---|---|---|
| GET | `/runs/{id}/interlink` | Interlink review page |
| POST | `/runs/{id}/interlink/reingest` | Re-export + re-ingest for link engine |
| POST | `/runs/{id}/interlink/cluster` | Run cluster-pass link detection |
| POST | `/runs/{id}/interlink/global` | Run global-pass link detection |
| POST | `/runs/{id}/interlink/inject` | Inject all approved anchors to disk |
| POST | `/interlink/anchor/{id}/approve` | Approve anchor |
| POST | `/interlink/anchor/{id}/reject` | Reject anchor |
| POST | `/interlink/anchor/{id}/edit` | Edit anchor text |
| POST | `/interlink/bulk/approve_all` | Approve all pending anchors |
| POST | `/interlink/bulk/reject_all` | Reject all pending anchors |
| POST | `/interlink/articles/add` | Add single article to link corpus |
| POST | `/interlink/articles/bulk_upload` | Upload .md files to link corpus |
| POST | `/interlink/articles/bulk_paste` | Paste markdown to link corpus |
| POST | `/interlink/reprocess` | Reprocess corpus (phrases/embeddings/confidence) |
| POST | `/interlink/articles/{id}/delete` | Remove article from link corpus |
| POST | `/interlink/articles/{id}/restore` | Restore from backup |
| GET | `/interlink/articles` | Article corpus list partial |
| GET | `/interlink/injected` | Injected articles partial |
| GET | `/interlink/runs` | Link engine run history partial |

### Admin
| Method | Path | Description |
|---|---|---|
| GET | `/admin` | Admin dashboard (require_admin) |
| POST | `/admin/runs/delete` | Bulk delete runs + files |
| POST | `/admin/api-keys` | Update API keys at runtime + persist to .env |
| GET | `/admin/kp-setup` | Google Keyword Planner setup page |
| GET | `/admin/kp-status` | Check KP env vars + library status |

### Graph / KB
| Method | Path | Description |
|---|---|---|
| GET | `/graph` | Full graph page |
| GET | `/graph/iframe` | Just the vis.js HTML for iframe embedding |
| GET | `/api/graph/facts` | Search KB facts by location/category (JSON) |

### Output Viewer API
| Method | Path | Description |
|---|---|---|
| GET | `/api/viewer/runs` | All runs with article counts |
| GET | `/api/viewer/runs/{id}/articles` | Articles for a run |
| GET | `/api/viewer/articles/{id}` | Article content (prefers link_engine.db file path) |
| POST | `/api/viewer/articles/{id}/save` | Save to disk file (link engine path) |
| GET | `/api/viewer/articles/{id}/facts` | Fact check + meta/SEO + verification data |
| POST | `/api/viewer/verification/{id}/resolve` | Resolve verification queue item |

---

## SECTION 7: END-TO-END DATA FLOW TRACE

### Complete pipeline trace for topic "Sobha Apartments Bangalore":

```
USER → POST /runs/new (topic="Sobha Apartments Bangalore")
  │
  └─ start_pipeline_run()
       ├─ create_pipeline_run() → SQLite pipeline_runs (id=prun-xxx)
       ├─ save_artifact(run_id, "_pipeline", "input", {topic, tenant_id="alldoors"})
       └─ PipelineState.load(run_id) → state.topic = topic → state.save()

USER → POST /runs/prun-xxx/layer/l1
  │
  └─ job_manager.submit("prun-xxx:l1", run_layer1, "prun-xxx")
       └─ [BACKGROUND THREAD]
            run_layer1("prun-xxx")
              ├─ build_layer1_graph() → compiled LangGraph
              ├─ init_state = {run_id, topic, tenant_id="alldoors", ...}
              │
              ├─ graph.stream(init_state, config={thread_id: "prun-xxx-l1"})
              │
              ├─ NODE: node_trend_scout
              │    ├─ run_trend_scout("Sobha Apartments Bangalore", tenant_id="alldoors")
              │    ├─ classify_topic() → "builder"
              │    ├─ SerpAPI google_trends → trends data
              │    ├─ SerpAPI google ×10-15 → SERP pages, PAA questions
              │    ├─ SerpAPI google_autocomplete ×5 → autocomplete suggestions
              │    ├─ _score_aeo_opportunity() per result
              │    ├─ call_llm_json() → analysis dict
              │    └─ PipelineState.set("trend_data", result)
              │       save_artifact(run_id, "trend_scout", "output", result)
              │
              ├─ NODE: node_competitor_spy
              │    ├─ agent.run({topic, trend_data})
              │    ├─ SerpAPI ×8-12 → SERP for probe queries
              │    ├─ httpx.get() ×3-8 → competitor HTML pages
              │    ├─ call_llm_json(model="architect") → competitive analysis
              │    └─ PipelineState.set("competitor_data", result)
              │
              ├─ NODE: node_keyword_mapper
              │    ├─ call_llm_json(model="bulk") → keyword groups with volumes
              │    └─ PipelineState.set("keyword_map", result)
              │
              ├─ NODE: node_seo_intelligence_engine
              │    ├─ NO LLM — processes trend+competitor+keyword data
              │    ├─ SerpAPI google_ads → real keyword volumes (or google-ads KP)
              │    ├─ computes snippet_snipers, schema_vacuums, density_targets
              │    └─ PipelineState.set("intelligence_brief", result)
              │
              └─ update_pipeline_run(current_stage="gate_pending")

DASHBOARD → polls /runs/prun-xxx/header every 3s → shows gate UI

USER → POST /runs/prun-xxx/gate/approve
  └─ update_pipeline_run(gate_status="approved")

USER → POST /runs/prun-xxx/layer/l2
  │
  └─ job_manager.submit("prun-xxx:l2", run_layer2, "prun-xxx")
       └─ [BACKGROUND THREAD]
            run_layer2("prun-xxx")
              ├─ check gate_status == "approved"
              ├─ build_layer2_graph()
              │
              ├─ NODE: node_content_architect
              │    ├─ ChromaDB query → relevant facts
              │    ├─ NetworkX → existing articles
              │    ├─ call_llm_json(model="architect", max_tokens=16000) → cluster plan
              │    ├─ create_cluster() → SQLite clusters table
              │    ├─ create_article() ×N → SQLite articles table (status="planned")
              │    └─ PipelineState.set("cluster_plan", result)
              │       update_pipeline_run(cluster_id=cluster_id)
              │
              ├─ NODE: node_faq_architect
              │    ├─ get_articles_by_cluster() → all planned articles
              │    ├─ call_llm_json(model="architect", max_tokens=16000) → FAQs for ALL articles
              │    ├─ [gap_fill pass if articles missing]
              │    ├─ update_article(art_id, faq_json=...) × N
              │    └─ PipelineState.set("faq_plan", result)
              │
              ├─ NODE: node_research_prompt_generator
              │    ├─ _build_article_seo_brief() × N (per article)
              │    ├─ call_llm_json(model="architect", max_tokens=16000) → master research prompt
              │    └─ PipelineState.set("research_prompt", result)
              │
              └─ update_pipeline_run(current_stage="awaiting_research_doc")

USER → uploads research doc (PDF/DOCX/MD)
   POST /runs/prun-xxx/ingest
  │
  └─ [BACKGROUND THREAD]
       ingest_document(tmp_path, run_id, topic, source_url, progress_cb, tenant_id)
         ├─ extract: parse PDF → raw text
         ├─ chunk: split to paragraphs/sections
         ├─ fact_extract: per-chunk LLM call → facts[] with confidence
         ├─ plausibility: score each fact
         └─ save facts to SQLite facts table with run_id
            PipelineState.set("ingested_fact_ids", [fid1, fid2, ...])
            update_pipeline_run(current_stage="research_doc_ingested")

USER → POST /runs/prun-xxx/analyze-gaps
  │
  └─ job_manager.submit("prun-xxx:gap", run_gap_analysis, "prun-xxx")
       └─ ClusterGapAnalysisAgent.run({topic})
            ├─ for each article × outline section: SQL query for facts by fid
            ├─ identify gap sections (missing critical/non-critical coverage)
            ├─ call_llm_json(model="bulk") → supplementary facts for ALL gaps
            └─ PipelineState.set("supplementary_facts", {slug: {heading: [facts]}})
               update_pipeline_run(current_stage="layer3_ready")

USER → POST /runs/prun-xxx/layer/l3
  │
  └─ job_manager.submit("prun-xxx:l3", run_layer3, "prun-xxx")
       └─ [BACKGROUND THREAD]
            run_layer3("prun-xxx")
              ├─ build_layer3_graph()
              │
              ├─ NODE: node_layer3_init
              │    ├─ get_articles_by_cluster() → all articles (status=planned/draft)
              │    ├─ sets articles_queue = [art_id_1, art_id_2, ...]
              │    └─ sets current_article_id = articles_queue[0]
              │
              ├─ [LOOP per article]
              │
              ├─ NODE: node_lead_writer (for current_article_id)
              │    ├─ get_article(article_id) from SQLite
              │    ├─ _pull_seo_brief() from RESEARCH_PROMPT.article_seo_briefs
              │    ├─ SQL: SELECT * FROM facts WHERE id IN (ingested_fact_ids)
              │    ├─ _build_keyword_frequency_block() from keyword_density_plan
              │    ├─ inject supplementary_facts for this article
              │    ├─ call_llm(model="writer", temp=0.3) → article draft
              │    ├─ [auto-extend if word_count < 85% target]
              │    ├─ [semantic gap fill if LSI coverage < 60%]
              │    ├─ store content_md (clean) and content_md_with_citations
              │    ├─ store_article_embedding() → ChromaDB
              │    └─ update_article(status="draft")
              │
              ├─ NODE: node_fact_verifier
              │    ├─ read content_md_with_citations from SQLite
              │    ├─ LLM: extract factual claims
              │    ├─ ChromaDB: per-claim similarity search
              │    ├─ LLM: batch verify in groups of 5
              │    ├─ update articles.fact_check_score
              │    ├─ insert to verification_queue (unsourced/conflicting)
              │    └─ sets last_fact_verifier_output in LangGraph state
              │
              ├─ NODE: node_brand_auditor
              │    ├─ textstat: readability scores
              │    ├─ deterministic signal analysis (em-dash, you/your density, etc.)
              │    ├─ LLM: 5-dimension rubric scoring (cache_system=True)
              │    ├─ composite score = 0.4×det + 0.6×llm
              │    └─ sets last_brand_auditor_output in LangGraph state
              │
              ├─ NODE: node_supervisor (PURE RULE-BASED, NO LLM)
              │    ├─ check all quality thresholds from config.yaml
              │    ├─ circuit breaker: check delta from previous iteration
              │    ├─ if PASS → supervisor_decision = "PASS"
              │    ├─ if REWRITE → supervisor_decision = "REWRITE" + builds rewrite_brief
              │    └─ if max_iterations → supervisor_decision = "ESCALATE"
              │
              ├─ CONDITIONAL EDGE: supervisor_after_audit
              │    ├─ "PASS"/"ESCALATE" → go to meta_tagger
              │    └─ "REWRITE" → go to rewriter
              │
              ├─ [IF REWRITE]
              │  ├─ NODE: node_rewriter
              │  │    ├─ read content_md from SQLite
              │  │    ├─ process rewrite_brief priorities in order
              │  │    ├─ LLM: surgical edit pass (model="writer", temp=0.3)
              │  │    ├─ store new content_md + content_md_with_citations
              │  │    └─ increment article_iteration counter
              │  └─ → back to node_fact_verifier (quality loop)
              │
              ├─ NODE: node_meta_tagger
              │    ├─ LLM: generate full SEO meta package
              │    ├─ update articles: meta_title, meta_description, schema_json
              │    └─ update article status = "written"
              │
              ├─ NODE: node_advance_queue
              │    ├─ pops current_article_id from articles_queue
              │    └─ sets next current_article_id (or None if queue empty)
              │
              ├─ CONDITIONAL EDGE: supervisor_after_advance
              │    ├─ current_article_id is not None → go to node_lead_writer (next article)
              │    └─ current_article_id is None → END
              │
              └─ [END OF LAYER 3]
                 update_pipeline_run(status="completed", current_stage="done")

POST-L3 HOOK: _post_layer3_hook(run_id) [auto-fires]
  ├─ export_cluster_to_dir(cluster_id, "data/published_articles/{cluster_id}/")
  ├─ link_engine.stages.article_ops.process_directory(export_root, session)
  └─ update_pipeline_run(current_stage="interlink_ready")

USER → Reviews /runs/prun-xxx/interlink
  ├─ Approves/rejects individual link anchors
  └─ POST /runs/prun-xxx/interlink/inject → injects approved links to disk files
```

---

## SECTION 8: EXTERNAL INTEGRATIONS

### 8A. APIs

| Service | Python Client | Auth | Used by | Purpose |
|---|---|---|---|---|
| **Anthropic Claude** | `anthropic` library | `ANTHROPIC_API_KEY` | `llm.py` | All LLM calls; models: haiku-4-5 + sonnet-4-6 |
| **SerpAPI** | `serpapi` library + HTTP | `SERPAPI_API_KEY` | trend_scout, competitor_spy, seo_intel | Google SERP, Trends, Autocomplete, Ads |
| **Perplexity AI** | HTTP (`PERPLEXITY_API_KEY`) | `PERPLEXITY_API_KEY` | UI only (research prompt displayed) | Research prompt sent manually by user |
| **Google Ads Keyword Planner** | `google.ads.googleads` | 6 env vars | seo_intel | Real monthly search volumes |

**Google Ads env vars**:
- `GOOGLE_DEVELOPER_TOKEN`
- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REFRESH_TOKEN`
- `GOOGLE_LOGIN_CUSTOMER_ID`
- `GOOGLE_CUSTOMER_IDS`

---

### 8B. Databases

| Database | File | Technology | Purpose |
|---|---|---|---|
| Main DB | `canvas.db` | SQLite | Articles, clusters, facts, pipeline_runs, verification_queue, fact_citations, api_cache, agent_runs, topic_queue |
| Artifact Store | `runs/` filesystem | JSON files | Pipeline run artifacts per agent |
| Vector DB | ChromaDB (embedded) | ChromaDB | Fact embeddings + article embeddings (all-MiniLM-L6-v2, 384d) |
| Knowledge Graph | NetworkX + pickle | In-memory + file | Article relationship graph |
| Link Engine DB | `link_engine.db` | SQLite | Internal linking anchors, corpus articles, run history |

---

### 8C. Environment Variables

| Variable | Required | Used by |
|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | `llm.py` via `config_loader.py` |
| `SERPAPI_API_KEY` | Yes | All SERP calls |
| `PERPLEXITY_API_KEY` | No | Research prompt UI copy |
| `GOOGLE_DEVELOPER_TOKEN` | No (KP only) | seo_intelligence_engine |
| `GOOGLE_CLIENT_ID` | No (KP only) | seo_intelligence_engine |
| `GOOGLE_CLIENT_SECRET` | No (KP only) | seo_intelligence_engine |
| `GOOGLE_REFRESH_TOKEN` | No (KP only) | seo_intelligence_engine |
| `GOOGLE_LOGIN_CUSTOMER_ID` | No (KP only) | seo_intelligence_engine |
| `GOOGLE_CUSTOMER_IDS` | No (KP only) | seo_intelligence_engine |

All env vars can also be set per-tenant in `config.yaml` under `tenants.{id}.anthropic_api_key` / `serpapi_api_key`.

---

### 8D. Config Files

| File | Format | Purpose |
|---|---|---|
| `config.yaml` | YAML with `${ENV_VAR}` interpolation | Master config: API keys, model roles, quality thresholds, tenant definitions, paths |
| `.env` | dotenv | Local env var overrides (loaded via `python-dotenv`) |
| `prompts/content_architect.md` | Markdown | System prompt for content_architect |
| `prompts/lead_writer.md` | Markdown | System prompt for lead_writer |
| `prompts/brand_voice.md` | Markdown | Base brand voice instructions |
| `prompts/brand_voice_alldoors.md` | Markdown | AllDoors-specific brand voice |
| `prompts/brand_voice_vault.md` | Markdown | Vault Proptech brand voice |
| `prompts/claim_extractor.md` | Markdown | System prompt for fact_verifier claim extraction |
| `prompts/fact_verifier.md` | Markdown | System prompt for fact_verifier verification |
| `prompts/meta_tagger.md` | Markdown | System prompt for meta_tagger |

---

### 8E. Quality Thresholds (from `config.yaml`)

| Threshold | Default | Checked by |
|---|---|---|
| `min_fact_check_confidence` | ~0.7 | supervisor_node |
| `min_brand_tone_score` | ~7.0 | supervisor_node, brand_auditor |
| `min_readability_score` | ~55 (Flesch) | supervisor_node |
| `max_rewrite_iterations` | ~3 | supervisor_node |
| `circuit_breaker_brand_delta` | 0.3 | supervisor_node |
| `circuit_breaker_fact_delta` | 0.03 | supervisor_node |

---

## SECTION 9: DRAW.IO DIAGRAM HINTS

### Recommended Layout

Use **left-to-right (LR) layout** with three horizontal swim lanes.

---

### Top-Level Structure

```
┌──────────────────────────────────────────────────────────────────────────┐
│                        EXTERNAL SERVICES (top strip)                     │
│  [Anthropic Claude API]  [SerpAPI]  [ChromaDB]  [SQLite canvas.db]       │
│  [Google Ads KP]         [Link Engine DB]        [NetworkX Graph]         │
└──────────────────────────────────────────────────────────────────────────┘

┌──────────────┐   ┌──────────────┐   ┌──────────────────────────────────────────────┐
│   FASTAPI    │   │  JOB MGR     │   │              PIPELINE (center)               │
│   (app.py)   │──▶│ (jobs.py)    │──▶│                                              │
│              │   │  Thread Pool │   │  [start_pipeline_run]                        │
│  Auth        │   └──────────────┘   │         │                                    │
│  HTMX UI     │                      │         ▼                                    │
│  REST API    │                      │  ┌── LAYER 1 GRAPH ────────────────────┐     │
└──────────────┘                      │  │ trend_scout → competitor_spy →      │     │
                                      │  │ keyword_mapper → seo_intelligence   │     │
                                      │  └────────────────────────────────────┘     │
                                      │         │                                    │
                                      │  [HUMAN GATE — approve/reject]              │
                                      │         │                                    │
                                      │  ┌── LAYER 2 GRAPH ────────────────────┐    │
                                      │  │ content_architect → faq_architect → │    │
                                      │  │ research_prompt_generator           │    │
                                      │  └────────────────────────────────────┘    │
                                      │         │                                    │
                                      │  [DOC INGEST] → [GAP ANALYSIS]             │
                                      │         │                                    │
                                      │  ┌── LAYER 3 GRAPH ───────────────────────┐ │
                                      │  │ init → lead_writer → fact_verifier     │ │
                                      │  │      → brand_auditor → supervisor      │ │
                                      │  │               │ "REWRITE"              │ │
                                      │  │               ▼                        │ │
                                      │  │           rewriter → [back to verifier]│ │
                                      │  │               │ "PASS"                 │ │
                                      │  │               ▼                        │ │
                                      │  │         meta_tagger → advance_queue   │ │
                                      │  │         ▲ (next article loop)         │ │
                                      │  └────────────────────────────────────────┘ │
                                      │         │                                    │
                                      │  [POST-L3 HOOK: link engine ingest]         │
                                      └──────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────────┐
│                      STATE SYSTEMS (bottom strip)                         │
│  [PipelineGraphState TypedDict]     [PipelineState JSON on disk]          │
│  [LangGraph MemorySaver]            [runs/{id}/ artifact files]           │
└──────────────────────────────────────────────────────────────────────────┘
```

---

### Color Coding Recommendations

| Color | Use for |
|---|---|
| **Blue** | Layer 1 agents (market intelligence) |
| **Purple** | Layer 2 agents (architecture) |
| **Green** | Layer 3 writing agents (lead_writer, meta_tagger) |
| **Orange** | Layer 3 quality agents (fact_verifier, brand_auditor, supervisor) |
| **Red** | Rewriter (indicates rework path) |
| **Gray** | Infrastructure (state, DB, LLM utility, advance_queue) |
| **Yellow** | Human gates + manual actions |
| **Teal** | External APIs |
| **Dark Green** | Link engine / post-L3 |

---

### Key Shapes

- **Parallelogram**: LangGraph conditional edge (decision point)
- **Diamond**: supervisor_after_audit / supervisor_after_advance routing
- **Rounded rectangle**: Agent boxes
- **Cylinder**: Databases (SQLite, ChromaDB)
- **Cloud**: External APIs
- **Document**: Artifact files in `runs/`
- **Thick border**: LangGraph subgraph boundary
- **Dashed border**: Optional / conditional path (circuit breaker)

---

### Quality Loop Notation (Layer 3)

```
[lead_writer] ──▶ [fact_verifier] ──▶ [brand_auditor] ──▶ [supervisor]
                                                                │
                              ┌─────────── "REWRITE" ──────────┘
                              ▼                         "PASS"  │
                         [rewriter]                             │
                              │                                 ▼
                              └──▶ [fact_verifier]      [meta_tagger]
                                   (loop back up)
```

Label the rewrite loop back-arrow:
`"REWRITE (max 3 iters; circuit breaker: Δbrand < 0.3 AND Δfact < 0.03)"`

---

### Node Count Reference

| Subgraph | Node count | Nodes |
|---|---|---|
| Layer 1 | 4 | trend_scout, competitor_spy, keyword_mapper, seo_intelligence_engine |
| Layer 2 | 3 | content_architect, faq_architect, research_prompt_generator |
| Layer 3 | 8 | layer3_init, lead_writer, fact_verifier, brand_auditor, supervisor, rewriter, meta_tagger, advance_queue |
| Standalone | 2 | cluster_gap_analysis, _post_layer3_hook |
| **Total** | **17** | |

---

### Data Flow Arrows — State Key Labels

Label arrows between agents with these state key names:

```
trend_scout          ──[TREND_DATA]──────────────▶ competitor_spy
competitor_spy       ──[COMPETITOR_DATA]──────────▶ keyword_mapper
keyword_mapper       ──[KEYWORD_MAP]──────────────▶ seo_intelligence_engine
seo_intel            ──[INTELLIGENCE_BRIEF]────────▶ content_architect
content_architect    ──[CLUSTER_PLAN]─────────────▶ faq_architect
faq_architect        ──[FAQ_PLAN]─────────────────▶ research_prompt_generator
research_prompt_gen  ──[RESEARCH_PROMPT]───────────▶ lead_writer
ingestion            ──[INGESTED_FACT_IDS]──────────▶ cluster_gap_analysis
cluster_gap_analysis ──[SUPPLEMENTARY_FACTS]────────▶ lead_writer
lead_writer          ──[content_md_with_citations]──▶ fact_verifier
fact_verifier        ──[last_fact_verifier_output]──▶ supervisor
brand_auditor        ──[last_brand_auditor_output]──▶ supervisor
supervisor           ──[rewrite_brief]───────────────▶ rewriter
meta_tagger          ──[schema_json, meta_title]─────▶ SQLite articles
```

---

*Generated: 2026-06-19 | Source: full codebase analysis of BlogContent-AI-Agent-Swarm*
