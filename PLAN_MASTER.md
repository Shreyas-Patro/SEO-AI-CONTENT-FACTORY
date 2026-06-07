# Master Fix Plan — BlogContent AI Agent Swarm
**Generated:** 2026-05-23  
**Source:** AUDIT1.md  
**Principle:** One issue per phase. Each phase ends with a git commit and a passing test.

---

## Quick Reference — All 9 Phases

| Phase | Title | Audit Finding | Severity | Est. Risk |
|---|---|---|---|---|
| [Phase 1](PLAN_PHASE1.md) | Fix Broken Fact Deduplication | F1 | Critical | Low |
| [Phase 2](PLAN_PHASE2.md) | Increase KB Fact Retrieval Volume | F6 | Critical | Low |
| [Phase 3](PLAN_PHASE3.md) | Fix Outline Coverage + Location Filtering | F7, F8 | High | Low |
| [Phase 4](PLAN_PHASE4.md) | Fix Gap-Fill Hallucination | F9, F11 | High | Medium |
| [Phase 5](PLAN_PHASE5.md) | Link Engine: Full-Article Phrase Extraction | F12, F13 | High | Low |
| [Phase 6](PLAN_PHASE6.md) | Link Engine: Better Article Representation | F14 | High | Low |
| [Phase 7](PLAN_PHASE7.md) | Link Engine: Increase Match Quantity | F15, F16 | High | Medium |
| [Phase 8](PLAN_PHASE8.md) | Link Engine: Write Injections Back to DB | F19, F21 | High | Medium |
| [Phase 9](PLAN_PHASE9.md) | Cleanup: Dead Code, Duplicate Imports, Prompt Wire-Up | F3, F20 | Low | Low |

---

## Dependency Order

Phases 1–4 are independent of Phases 5–8. You can do them in parallel if needed, but doing them in numbered order is safest.

```
Phase 1 (dedup)
    ↓
Phase 2 (retrieval volume) ← can do before Phase 1, but 1 first is cleaner
    ↓
Phase 3 (outline + location filter) ← depends on Phase 2 being in place
    ↓
Phase 4 (gap-fill) ← depends on Phase 3
    ↓
Phase 5 (link phrases)
    ↓
Phase 6 (link representation) ← can be done in parallel with Phase 5
    ↓
Phase 7 (link match quantity) ← depends on Phases 5 and 6
    ↓
Phase 8 (link write-back) ← independent, but most valuable after Phase 7
    ↓
Phase 9 (cleanup) ← always last, no dependencies
```

---

## How to Execute Each Phase

1. Read the phase plan file fully before touching any code.
2. Make the described changes (one file at a time).
3. Run the test command listed in the plan.
4. Confirm the test passes.
5. `git add` only the files listed in the plan's "Files Changed" section.
6. `git commit` using the message from the plan.
7. Move to the next phase.

**Do NOT squash phases into a single commit.** Each commit is a rollback point.

---

## Testing Quick Commands

All tests run from the project root. No server needed for phases 1–7.

```powershell
# Phase 1 - dedup test (no API calls)
python tests/test_phase1_dedup.py

# Phase 2 - retrieval volume (no API calls, needs ChromaDB with some facts)
python tests/test_phase2_retrieval.py

# Phase 3 - outline + filter (no API calls)
python tests/test_phase3_facts.py

# Phase 4 - gap-fill behaviour (no API calls)
python tests/test_phase4_gapfill.py

# Phases 5-7 - link engine (no API calls, uses local sentence-transformers)
python tests/test_phase5_phrases.py
python tests/test_phase6_representation.py
python tests/test_phase7_matches.py

# Phase 8 - write-back (needs at least 2 articles with content in DB)
python tests/test_phase8_writeback.py

# Phase 9 - static checks, no API calls
python tests/test_phase9_cleanup.py
```

---

## What "Done" Looks Like Per System

### Research Ingestion
- Re-ingesting the same document twice does **not** increase `SELECT COUNT(*) FROM facts`
- Facts in DB grow only when genuinely new documents are ingested

### Lead Writer
- Writer prompt shows `FACTS FROM OUR KNOWLEDGE BASE` block with **25+ facts** for topics that have been ingested
- The facts block covers **all outline sections** (not just the first 8)
- Facts have the correct location in their source attribution

### Link Engine
- After running on a 10-article cluster: each article has **4–8 injected links** (not 1–2)
- Link injection is reflected in the SQLite `content_md` column, not just in temp files
- Re-running the pipeline on the same content does not re-inject already-present links

---

## Rollback Strategy

Each phase is a single commit. To roll back phase N:

```powershell
git revert HEAD  # if phase N was the last commit
# or
git log --oneline -10  # find the commit hash before phase N
git revert <hash>
```

Since no phase changes the DB schema (except Phase 1 which adds an index non-destructively), rolling back a phase never requires a DB migration reversal.
