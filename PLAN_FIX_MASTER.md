# Master Fix Plan — Fact Grounding & Verification Redesign
**Generated:** 2026-06-06  
**Source:** AUDIT1.md (June 2026 audit)  
**Principle:** One issue per fix. Each fix has its own plan file with exact code changes and a runnable test.

---

## All 11 Fixes

| Fix | File | Title | Priority | Depends On |
|-----|------|--------|----------|-----------|
| [F1](PLAN_FIX_F1.md) | ingestion + DB schema | Store verbatim_quote in fact extraction | P0 | — |
| [F2](PLAN_FIX_F2.md) | fact_verifier agent | Redesign verifier: per-claim KB matching, no general knowledge | P0 | F1 |
| [F3](PLAN_FIX_F3.md) | fact_verifier + DB | Populate articles.flagged_claims from verifier | P0 | F2 |
| [F4](PLAN_FIX_F4.md) | DB schema + verifier | Replace fact_check_score with sourced_pct + count columns | P1 | F2, F3 |
| [F5](PLAN_FIX_F5.md) | dashboard UI | Add "Mark as verified" button to verification queue | P1 | F3 |
| [F6](PLAN_FIX_F6.md) | output viewer | Add Fact Check tab with per-claim status and human approve | P1 | F3, F4, F5 |
| [F7](PLAN_FIX_F7.md) | lead_writer | Disable/quarantine gap-fill hallucination | P2 | — |
| [F8](PLAN_FIX_F8.md) | ingestion pipeline | Improve chunk size + add table-to-sentence preprocessing | P2 | — |
| [F9](PLAN_FIX_F9.md) | prompts | Soften extractor filter — capture all researcher facts | P2 | — |
| [F10](PLAN_FIX_F10.md) | lead_writer | Per-section targeted KB retrieval (not bulk) | P3 | — |
| [F11](PLAN_FIX_F11.md) | lead_writer + verifier | Per-sentence fact_id tracking for full traceability | P3 | F1, F2 |

---

## Dependency Graph

```
F1 (verbatim_quote schema)
    ├── F2 (verifier redesign)
    │       ├── F3 (populate flagged_claims) ──► F5 (queue UI)
    │       │                                 └► F6 (fact check tab)
    │       └── F4 (scoring redesign) ──────────► F6
    └── F11 (per-sentence tracking)

F7 (gap-fill quarantine)     — independent, do any time
F8 (chunk improvements)      — independent, do any time
F9 (extractor filter)        — independent, do any time
F10 (per-section retrieval)  — independent, do any time
```

**Recommended execution order:**
1. F1 → F2 → F3 → F4 (the core data pipeline, do in sequence)
2. F5 → F6 (UI fixes, do after F3/F4)
3. F7, F8, F9, F10 (independent, can be done in any order or in parallel)
4. F11 (last — most complex, builds on F1+F2)

---

## What Does NOT Change

- The overall pipeline stages (Layer 1 → Gate → Layer 2 → Layer 3)
- The SQLite schema for clusters, articles (except new columns)
- ChromaDB collections structure
- The lead_writer's KB retrieval approach (until F10)
- The brand_auditor, rewriter, meta_tagger agents
- The link engine
- The dashboard navigation / tab structure
- Authentication / session state
