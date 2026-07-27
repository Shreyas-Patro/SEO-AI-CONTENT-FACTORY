# Bugs To Fix

Living backlog of known issues in the BlogContent AI Agent Swarm pipeline.
Discovered during a Layer 1 + Layer 2 + orchestration audit on **2026-07-23**.

**Operational constraint:** the system is live behind a Cloudflare tunnel and people
are actively using it. Do **not** restart/kill the server or make changes that stop
the running app. Fix one item at a time, review each before moving on.

Status legend: `[ ]` open · `[~]` in progress · `[x]` done

---

## P0 — Correctness / Multi-tenant (highest impact)

### [ ] 1. content_architect ignores tenant_id
- **File:** `agents/content_architect.py:374` (`create_cluster(topic, topic)`) and `:384` (`create_article(...)`)
- **Problem:** Neither call passes `self.tenant_id`, so every **cluster-mode** run silently writes cluster + article rows under the default tenant `"alldoors"`, even for Vault Proptech runs.
- **Contrast:** `agents/outline_generator.py:160,168` (focused mode) passes `tenant_id=self.tenant_id` correctly.
- **Fix sketch:** thread `self.tenant_id` into both `create_cluster` and `create_article` calls.

### [ ] 2. trend_scout ignores its per-tenant SERP key
- **File:** `agents/trend_scout.py:30` (module-level `SERPAPI_KEY = get_serpapi_key()`), resolved-but-unused `_serpapi_key` at `~:1342`
- **Problem:** Per-tenant key is resolved inside `run_trend_scout`, but the actual `_search_serp_enhanced`, autocomplete, and Google Trends calls all use the **module-level** `SERPAPI_KEY` captured at import. Tenant override is effectively ignored.
- **Fix sketch:** pass the resolved per-tenant key down into the SERP helper functions instead of reading the module global.

### [ ] 3. Three divergent SerpAPI-key resolvers (no single source of truth)
- **Files:** `agents/trend_scout.py` (module-level `get_serpapi_key`), `agents/competitor_spy.py:102` (`_get_serpapi_key`), `agents/seo_intelligence_engine.py:406` (`_get_serpapi_key`)
- **Problem:** Three separate implementations with differing logic. This inconsistency is why #2 slips through.
- **Fix sketch:** consolidate to one tenant-aware resolver in `config_loader` and call it everywhere.

---

## P1 — Silent data loss

### [ ] 4. faq_architect relevance filter can zero out an article's FAQs
- **File:** `agents/faq_architect.py:120` (`_is_faq_relevant_to_article`), gap-fill at `:341`
- **Problem:** Word-overlap thresholds (>=2 / >=3 shared tokens) can drop all LLM-generated FAQs for an article. Gap-fill only re-prompts for **missing keys**, not emptied lists — so an article can end up with zero FAQs and no retry.
- **Fix sketch:** treat an emptied FAQ list the same as a missing key for gap-fill; or loosen/replace the overlap heuristic.

### [ ] 5. competitor_spy hardcodes real-estate portals
- **File:** `agents/competitor_spy.py:49` (`COMPETITOR_DOMAINS = ["magicbricks.com", "nobroker.in", "housing.com", "99acres.com"]`)
- **Problem:** Wrong competitor set for any non-real-estate topic or any non-focused run (focused mode overrides via planner, but cluster mode does not).
- **Fix sketch:** derive competitor domains per tenant/topic (config or planner-provided), fall back to the hardcoded list only for real-estate tenants.

---

## P2 — Fragility / validation gaps

### [ ] 6. keyword_mapper "≥5 groups" is unenforced
- **File:** `agents/keyword_mapper.py:43` (prompt demands ≥5 groups); validation only via `OUTPUT_NON_EMPTY`
- **Problem:** A 1-group LLM result passes validation despite the prompt contract. Downstream planning gets thin input silently.
- **Fix sketch:** add a min-count check to the validator (config-driven threshold).

### [ ] 7. seo_intelligence_engine "zero SERP calls" docstring is false + hardcoded geo
- **File:** `agents/seo_intelligence_engine.py:9` (docstring), `_fetch_keyword_volumes` at `:503`, geo constants at `:317-319,383-384`
- **Problem:** Docstring claims zero new SERP calls, but it calls Google Ads Keyword Planner + SerpAPI Google Ads. Geo/lang constants (`geoTargetConstants/2356` India, `languageConstants/1000` English) are hardcoded, not tenant/locale-configurable.
- **Fix sketch:** correct the docstring; move geo/lang to per-tenant config.

### [ ] 8. Hardcoded "Bangalore" baked into prompts (not parameterized)
- **Files:** `agents/content_architect.py:243,309`, `agents/research_prompt_generator.py:784`, plus `AUTHORITATIVE_SOURCES` at `research_prompt_generator.py:25`
- **Problem:** Location hardcoded, breaking correctness for non-Bangalore tenants/topics.
- **Fix sketch:** pull location + authoritative sources from tenant config.

---

## P3 — Dead code / cleanup (low risk, do when convenient)

### [ ] 9. Dead / unused code
- `agents/seo_intelligence_engine.py:294` `_call_keyword_planner_historical` — implemented, never called
- `agents/seo_intelligence_engine.py:461` `fill_missing_with_placeholders` — unused in module
- `agents/research_prompt_generator.py:306` `_match_article_to_signal` — "Kept for compatibility", superseded by `_match_articles_to_signals`
- `agents/research_prompt_generator.py:407-410` — no-op `elif ... : pass  # handled below`
- `agents/trend_scout.py:148` `BUILDER_CATEGORY` — comment says "merge into TOPIC_CATEGORIES", never used

### [ ] 10. Minor code-quality issues
- `agents/content_architect.py:62` `_validate_output` mutates `cluster_plan["total_articles"]` in place (side effect in a validator)
- `agents/keyword_mapper.py:88-93` diagnostic `print(trend_data.keys())` left in as production logging
- `agents/faq_architect.py:6-7` duplicate import (`import re` and `import re as _re_faq`)
- `agents/research_prompt_generator.py:257` `results = [{}] * len(articles)` — N references to the same dict (safe only by reassignment; fragile)
- `db/sqlite_ops.py:473` `_slug_exists` checks slug globally, but unique index is `(tenant_id, slug)` — dedupes across tenants unnecessarily
- `db/sqlite_ops.py:449,537` `update_cluster`/`update_article` build SQL with unquoted f-string column names from kwargs keys — safe only because callers pass trusted literal keys
- `agents/base.py:256` `MAX_VALIDATION_RETRIES = 2` actually allows 1 retry (2 attempts total) — misleading name

---

## Notes / not-yet-audited
- **Layer 3** (lead_writer, fact_verifier, brand_auditor, rewriter, meta_tagger, supervisor quality loop), **ingestion pipeline**, and the **link engine** have not been audited in this pass. The June 2026 audit (`AUDIT1.md`) flagged fact-grounding/verification issues that may still be open.
