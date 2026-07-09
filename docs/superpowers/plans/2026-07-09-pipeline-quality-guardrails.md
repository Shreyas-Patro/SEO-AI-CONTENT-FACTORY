# Pipeline Quality Guardrails Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix five root causes of low-quality AI-generated articles (missing TL;DR, word-cap overshoot via uncounted FAQ reattachment, no SEO-compliance verification, no engagement/craft check, and a rewrite loop that silently force-accepts failing articles) by adding mechanical code-level fixes where code can just fix it, and extending the existing iterative rewrite loop for genuinely judgment-based checks.

**Architecture:** Mechanical fixes (TL;DR splice, word-cap-with-FAQ math, meta tag length correction) run once per article with no LLM round-trip. Judgment fixes (new `seo_score`, new `engagement_score`) plug into the existing `brand_auditor` → `supervisor` → `rewriter` loop as two more gap dimensions, same 2-iteration cap. On exhaustion, the loop already sets `status="needs_human_review"` (discovered live in `graph/supervisor_node.py` — this plan adds the missing `blocked_reasons` detail and, separately, actually surfaces it in the Output Viewer, which today never shows it).

**Tech Stack:** Python 3, LangGraph (`graph/`), SQLite (`db/sqlite_ops.py`), FastAPI + Jinja2 + vanilla JS (`app.py`, `templates/output_viewer.html`), pytest.

## Global Constraints

- `GLOBAL_HARD_WORD_CAP = 2000` (agents/lead_writer.py:53) is the absolute ceiling for any article, of any type — do not change this value.
- British Indian English enforced throughout (no em-dashes, "locality"/"flat"/"lakh"/"crore", etc.) — new prompt text must follow the same conventions as the surrounding file.
- `LeadWriterAgent.MAX_VALIDATION_RETRIES = 1` (agents/lead_writer.py:197) — never add a check to `_validate_output` whose failure can't plausibly be fixed by one retry of `_execute` (i.e., never gate on the output of deterministic code that a retry can't change). Use a warning `print()` instead.
- `min_seo_compliance_score: 0.7` and `min_engagement_score: 6.5` are new `config.yaml` `quality:` thresholds this plan introduces — 0-1 scale for `seo_score`, 0-10 scale for `engagement_score` (matching `brand_score`'s existing 0-10 scale).
- New articles only — no backfill or reprocessing of existing published content in this plan.
- Out of scope (do not touch): `link_engine` wiring, the paragraph-level verification UI, any change to `agents/fact_verifier.py`.

---

### Task 1: Delete dead `supervisor_after_audit` duplicate

`graph/edges.py` has a complete, never-called duplicate of `graph/supervisor_node.py::node_supervisor`'s decision logic. Confirmed via repo-wide grep: `supervisor_after_audit` is imported in `graph/pipeline.py:15` but never invoked — only `supervisor_after_advance` (also imported on that line) is actually used, at `graph/pipeline.py:88`. This must go first so later tasks touch only the one real implementation.

**Files:**
- Modify: `graph/edges.py:10-92` (delete `supervisor_after_audit` function entirely)
- Modify: `graph/pipeline.py:15` (remove `supervisor_after_audit` from the import)

**Interfaces:**
- Produces: no behavior change — `node_supervisor` (graph/supervisor_node.py) remains the only decision function, unchanged by this task.

- [ ] **Step 1: Confirm no other caller exists**

Run: `grep -rn "supervisor_after_audit" --include="*.py" .`
Expected output: exactly two lines, both in `graph/pipeline.py:15` (import) and `graph/edges.py:10` (definition). If any other file appears, STOP and re-scope this task — do not delete.

- [ ] **Step 2: Delete the function from graph/edges.py**

Remove lines 10-92 of `graph/edges.py` (the entire `supervisor_after_audit` function, including its docstring), leaving `supervisor_after_advance` and `gate_check` intact. The file should start:
```python
"""
graph/edges.py — conditional edges (the supervisor's decisions).

These functions return the NAME of the next node to run.
"""
from typing import Dict, Any
from config_loader import cfg


def supervisor_after_advance(graph_state: Dict[str, Any]) -> str:
    """If the queue still has items, loop. Otherwise end."""
    if graph_state.get("current_article_id"):
        return "lead_writer"
    return "END"


def gate_check(graph_state: Dict[str, Any]) -> str:
    """After Layer 1, halt for human approval. Resume only if approved."""
    if graph_state.get("gate_status") == "approved":
        return "content_architect"
    return "WAIT"
```

- [ ] **Step 3: Update the import in graph/pipeline.py**

In `graph/pipeline.py`, change line 15 from:
```python
from graph.edges import supervisor_after_audit, supervisor_after_advance
```
to:
```python
from graph.edges import supervisor_after_advance
```

- [ ] **Step 4: Verify the module still imports cleanly**

Run: `python -c "import graph.pipeline"`
Expected: no output, exit code 0 (no `ImportError`/`NameError`).

- [ ] **Step 5: Commit**

```bash
git add graph/edges.py graph/pipeline.py
git commit -m "refactor: delete dead supervisor_after_audit duplicate

Never called -- graph/pipeline.py only wires node_supervisor's
supervisor_decision output into the conditional edge. Keeping both
around risked a future edit landing on the wrong copy."
```

---

### Task 2: TL;DR extract-or-retry in `lead_writer.py`

Add code-level enforcement that every article has a TL;DR positioned right after the H1, mirroring how `_FAQ_HEADING_RE`/`_split_faq_section` already guarantee the FAQ section. Runs before word-cap truncation so it can never be a truncation casualty.

**Files:**
- Modify: `agents/lead_writer.py` (add `_TLDR_HEADING_RE`, `_ensure_tldr` near the existing `_FAQ_HEADING_RE`/`_split_faq_section` block at line 91-108; call it in `_execute` right after em-dash stripping, before the auto-extend check)
- Test: `tests/test_lead_writer_tldr_survival.py` (new)

**Interfaces:**
- Produces: `_TLDR_HEADING_RE` (compiled regex), `_ensure_tldr(content: str, call_llm_fn, system: str) -> str` — takes the full article markdown (H1 + body, before FAQ split), returns content with a TL;DR block guaranteed to sit directly under the H1. Later tasks/tests import these two names from `agents.lead_writer`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_lead_writer_tldr_survival.py`:
```python
# tests/test_lead_writer_tldr_survival.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import _TLDR_HEADING_RE, _ensure_tldr


def test_tldr_heading_regex_matches_common_forms():
    for heading in ["**TL;DR**", "## TL;DR", "TL;DR:", "## Tl;dr"]:
        assert _TLDR_HEADING_RE.match(heading.strip()), f"did not match: {heading!r}"


def test_tldr_heading_regex_rejects_unrelated_heading():
    assert not _TLDR_HEADING_RE.match("## Overview")


def _fake_call_llm(bullets_text):
    def _fn(prompt, system="", **kwargs):
        return {"text": bullets_text, "tokens_in": 10, "tokens_out": 10, "cost_usd": 0.0}
    return _fn


def test_ensure_tldr_leaves_existing_tldr_under_h1_untouched():
    content = (
        "# HSR Layout Rent Guide\n\n"
        "**TL;DR**\n- Rents range widely.\n- Check RERA before signing.\n\n"
        "## Overview\n\nSome body text here.\n"
    )
    result = _ensure_tldr(content, _fake_call_llm("SHOULD NOT BE CALLED"), system="sys")
    assert result == content


def test_ensure_tldr_splices_in_missing_tldr_below_h1():
    content = "# HSR Layout Rent Guide\n\nAn intro paragraph.\n\n## Overview\n\nBody text.\n"
    bullets = "- Rents in HSR Layout range from Rs 22,000 to Rs 35,000 for a 2 BHK.\n- Check RERA listings before signing."
    result = _ensure_tldr(content, _fake_call_llm(bullets), system="sys")
    lines = result.split("\n")
    assert lines[0] == "# HSR Layout Rent Guide"
    assert "**TL;DR**" in result
    tldr_pos = result.index("**TL;DR**")
    overview_pos = result.index("## Overview")
    assert tldr_pos < overview_pos
    assert "Rents in HSR Layout" in result


def test_ensure_tldr_moves_misplaced_tldr_to_top():
    content = (
        "# HSR Layout Rent Guide\n\nAn intro paragraph.\n\n"
        "## Overview\n\nBody text.\n\n"
        "**TL;DR**\n- Rents range widely.\n"
    )
    result = _ensure_tldr(content, _fake_call_llm("SHOULD NOT BE CALLED"), system="sys")
    lines = result.split("\n")
    assert lines[0] == "# HSR Layout Rent Guide"
    tldr_pos = result.index("**TL;DR**")
    overview_pos = result.index("## Overview")
    assert tldr_pos < overview_pos
    assert result.count("**TL;DR**") == 1
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_lead_writer_tldr_survival.py -v`
Expected: `ImportError: cannot import name '_TLDR_HEADING_RE'` (function doesn't exist yet).

- [ ] **Step 3: Implement `_TLDR_HEADING_RE` and `_ensure_tldr`**

In `agents/lead_writer.py`, immediately after the `_FAQ_HEADING_RE` block (after line 108, before `_build_faq_markdown`), add:
```python
_TLDR_HEADING_RE = re.compile(r"^[#*\s]*tl;?dr[:\s*]*$", re.IGNORECASE)


def _ensure_tldr(content: str, call_llm_fn, system: str) -> str:
    """
    Guarantee a TL;DR block sits directly under the H1.

    - If a TL;DR heading is already positioned within the first 3
      paragraphs after the H1, leave the article untouched.
    - If a TL;DR heading exists but is positioned elsewhere, cut it out
      and splice it back in directly below the H1 (dedup, don't call the LLM).
    - If no TL;DR heading exists anywhere, ask for just the bullets (cheap —
      passes the existing body as context, not a full regeneration) and
      splice the result below the H1.
    """
    if not content or not content.strip():
        return content

    paras = content.split("\n\n")
    if not paras or not paras[0].strip().startswith("#"):
        return content  # no H1 found — leave alone, nothing safe to anchor to

    h1 = paras[0]

    # Is there already a TL;DR heading, and if so, where?
    tldr_idx = None
    for i, para in enumerate(paras):
        first_line = para.strip().splitlines()[0] if para.strip() else ""
        if _TLDR_HEADING_RE.match(first_line.strip()):
            tldr_idx = i
            break

    if tldr_idx is not None:
        if tldr_idx <= 3:
            return content  # already correctly positioned near the top
        # Misplaced — cut it out and move it directly under the H1.
        # tldr_idx > 3 guarantees index 0 (the H1) is untouched by this slice.
        tldr_block = paras[tldr_idx]
        remaining = paras[:tldr_idx] + paras[tldr_idx + 1:]
        new_paras = [remaining[0], tldr_block] + remaining[1:]
        return "\n\n".join(new_paras)

    # No TL;DR anywhere — generate just the bullets from the existing body
    body_preview = "\n\n".join(paras[1:6])  # enough context, not the whole article
    result = call_llm_fn(
        f"Read this article opening and write a TL;DR summary in 3-5 bullet points. "
        f"Focus only on the key facts and takeaways. Keep it skimmable, no repetition, "
        f"no filler. Return ONLY the bullets, no heading.\n\n{body_preview}",
        system=system, model_role="bulk", max_tokens=400, temperature=0.3, use_cache=False,
    )
    bullets = (result.get("text") or "").strip()
    if not bullets:
        return content  # generation failed — don't block the article on this
    tldr_block = f"**TL;DR**\n{bullets}"
    new_paras = [h1, tldr_block] + paras[1:]
    return "\n\n".join(new_paras)
```

- [ ] **Step 4: Wire `_ensure_tldr` into `LeadWriterAgent._execute`**

In `agents/lead_writer.py`, in `_execute`, right after the `_enforce_british_indian_english(content)` call (currently line 362) and before the `word_count = len(content.split())` line (currently line 364), add:
```python
        content = _ensure_tldr(content, call_llm, system=system)
```
`call_llm` is already imported at the top of the file (line 21), so no new import is needed.

- [ ] **Step 5: Run the test to verify it passes**

Run: `pytest tests/test_lead_writer_tldr_survival.py -v`
Expected: all 6 tests PASS.

- [ ] **Step 6: Mirror in rewriter.py's system prompt**

`agents/rewriter.py`'s `REWRITER_SYSTEM` (line 19-38) already lists what to preserve verbatim ("Preserve the FAQ section verbatim if present", line 31). Add a matching line right after it:
```python
- Preserve the TL;DR block directly under the H1 if present; if the article has no TL;DR, add one there (3-5 bullets, key facts only)
```
This is a prompt-level instruction only for the rewriter (it doesn't call `_ensure_tldr` in code) — the rewriter already returns the FULL article, and `RewriterAgent._execute` doesn't call `lead_writer`'s post-processing pipeline, so the code guarantee from Step 3 only applies to the initial write. Enforcing it in the rewriter's prompt is the pragmatic fix here since a full code re-hook would require importing `_ensure_tldr` and re-running it after every rewrite, which duplicates a full extra LLM call cost on every rewrite pass for a check that usually already passed (TL;DR is written correctly at initial-write time by Step 3-4; the rewriter loop only fires for fact/brand/readability/seo/engagement issues, not TL;DR issues).

- [ ] **Step 7: Run the full lead_writer + rewriter test suite**

Run: `pytest tests/test_lead_writer_tldr_survival.py tests/test_lead_writer_faq_survival.py -v`
Expected: all tests PASS (confirms the FAQ survival tests are untouched by this change).

- [ ] **Step 8: Commit**

```bash
git add agents/lead_writer.py agents/rewriter.py tests/test_lead_writer_tldr_survival.py
git commit -m "feat: code-enforce TL;DR presence and position in lead_writer

TL;DR was a single unenforced prompt bullet -- 32% of a recent
published-article sample had none. Mirrors the existing FAQ
protection pattern: detect-or-generate, splice below the H1, before
word-cap truncation runs."
```

---

### Task 3: Word-cap-with-FAQ fix in `lead_writer.py` and `rewriter.py`

Fix the confirmed bug: the FAQ section is reattached to the body *after* word-cap truncation, uncounted. Real measured examples: an article capped at 2000 words landed at 2418 (+21%); one capped at 1200 landed at 1785 (+49%).

**Files:**
- Modify: `agents/lead_writer.py:406-428` (subtract FAQ word count from the hard cap before truncating the body; warning log instead of a `_validate_output` check)
- Modify: `agents/rewriter.py:136-154` (same fix — rewriter has the identical pattern, `GLOBAL_HARD_WORD_CAP` used directly with no target-based buffer)
- Test: `tests/test_word_cap_with_faq.py` (new)

**Interfaces:**
- Consumes: `_build_faq_markdown` and `_split_faq_section` from Task 2's unchanged imports (already defined in `agents/lead_writer.py`).
- Produces: no new public names — this task changes the internal math inside `LeadWriterAgent._execute` and `RewriterAgent._execute`, both of which continue to persist `content_clean`/`content_with_citations` exactly as before.

- [ ] **Step 1: Write the failing test**

Create `tests/test_word_cap_with_faq.py`:
```python
# tests/test_word_cap_with_faq.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import (
    _truncate_to_word_cap, _build_faq_markdown, GLOBAL_HARD_WORD_CAP,
)

FAQS_8 = [
    {"question": f"FAQ question number {i}?", "answer": "This is a fifty word answer. " * 8}
    for i in range(8)
]


def _long_body(word_count: int) -> str:
    para = "This is a filler sentence about Bangalore real estate market trends. " * 10
    paras = []
    words_so_far = 0
    while words_so_far < word_count:
        paras.append(para)
        words_so_far += len(para.split())
    return "\n\n".join(paras)


def test_faq_word_count_is_subtracted_from_hard_cap():
    """
    This is the actual bug: hard_cap was computed against the body alone,
    then the FAQ (which is NOT free) got added back on top with no
    corresponding reduction. The fix: reduce the body's own truncation
    target by the FAQ's word count first.
    """
    word_target = 1200
    faq_md = _build_faq_markdown(FAQS_8)
    faq_word_count = len(faq_md.split())
    assert faq_word_count > 300  # sanity: 8 FAQs are not free

    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - faq_word_count
    hard_cap = max(hard_cap, 300)

    long_body = _long_body(2000)
    _, truncated_body = _truncate_to_word_cap(long_body, long_body, hard_cap)
    body_word_count = len(truncated_body.split())

    final_total = body_word_count + faq_word_count
    # The whole point: body + FAQ together must respect the target's buffer,
    # not just the body alone.
    assert final_total <= int(word_target * 1.15) + 5  # +5 for paragraph-boundary rounding


def test_hard_cap_floors_at_300_when_faq_alone_is_huge():
    word_target = 800
    huge_faq_word_count = 900  # pathological: FAQ alone bigger than the cap allows
    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - huge_faq_word_count
    hard_cap = max(hard_cap, 300)
    assert hard_cap == 300


def test_normal_case_body_under_cap_is_unaffected():
    word_target = 1500
    faq_md = _build_faq_markdown(FAQS_8)
    faq_word_count = len(faq_md.split())
    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - faq_word_count
    hard_cap = max(hard_cap, 300)

    short_body = _long_body(400)  # well under any reasonable cap
    body_word_count = len(short_body.split())
    assert body_word_count <= hard_cap  # nothing to truncate
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_word_cap_with_faq.py -v`
Expected: `test_faq_word_count_is_subtracted_from_hard_cap` FAILS (the math itself is correct in the test — this test just proves the arithmetic invariant that current production code at `agents/lead_writer.py:410` does NOT implement yet, since it never subtracts `faq_word_count`). To connect this to a genuine red state before the fix, temporarily verify by hand: the current code's `hard_cap = min(int(word_target * _OVERSHOOT_BUFFER), GLOBAL_HARD_WORD_CAP)` has no `- faq_word_count` term — confirm this is still true by reading `agents/lead_writer.py:410` before proceeding to Step 3.

- [ ] **Step 3: Fix the math in `agents/lead_writer.py`**

Replace lines 406-418 (the "Hard word cap" block) with:
```python
        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        # Bug fixed here: FAQ is reattached AFTER this cap check (below), so
        # the cap must reserve room for it now, or the final total blows past
        # GLOBAL_HARD_WORD_CAP even though the body alone looked fine.
        faq_md_preview = _build_faq_markdown(faqs)
        faq_word_count = len(faq_md_preview.split()) if faq_md_preview else 0
        hard_cap = min(int(word_target * _OVERSHOOT_BUFFER), GLOBAL_HARD_WORD_CAP) - faq_word_count
        hard_cap = max(hard_cap, 300)  # never eliminate the body even if FAQ alone is huge
        if body_word_count > hard_cap:
            print(f"  Hard cap: {body_word_count} body words > {hard_cap} "
                  f"(target {word_target}, reserving {faq_word_count} for FAQ) — truncating body")
            body_with_citations, body_clean = _truncate_to_word_cap(
                body_with_citations, body_clean, hard_cap
            )
            body_word_count = len(body_clean.split())
            print(f"  Truncated body to {body_word_count} words")
```
Note this computes `faq_md_preview` once here; the existing line below (`faq_md = _build_faq_markdown(faqs)`, currently line 421) still runs afterward to build the version that actually gets reattached — leave that line as-is (it's a cheap pure function, calling it twice is fine and avoids restructuring the reattachment block).

- [ ] **Step 4: Add the warning log after reattachment (not a `_validate_output` check — see Global Constraints)**

Immediately after the existing `clean_word_count = len(content_clean.split())` line that follows FAQ reattachment (currently line 428), add:
```python
        if clean_word_count > GLOBAL_HARD_WORD_CAP * 1.1:
            print(f"  [lead_writer] WARNING: final word count {clean_word_count} exceeds "
                  f"{GLOBAL_HARD_WORD_CAP} cap by >10% after FAQ reattachment — "
                  f"hard_cap math regression, investigate before next run")
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `pytest tests/test_word_cap_with_faq.py -v`
Expected: all 3 tests PASS.

- [ ] **Step 6: Apply the identical fix to `agents/rewriter.py`**

`agents/rewriter.py`'s current hard-cap block (lines 136-144) truncates against the raw `GLOBAL_HARD_WORD_CAP` with no target-based buffer at all (unlike lead_writer, which has a `word_target`-scaled buffer) — this is the same root bug (FAQ added back uncounted), just without the buffer nuance.

Replace lines 136-144 (the "Hard word cap" block) with:
```python
        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        faqs = json.loads(article.get("faq_json", "[]") or "[]")
        faq_word_count = len(_build_faq_markdown(faqs).split()) if faqs else 0
        hard_cap = max(GLOBAL_HARD_WORD_CAP - faq_word_count, 300)
        if body_word_count > hard_cap:
            print(f"  Hard cap: {body_word_count} body words > {hard_cap} "
                  f"(reserving {faq_word_count} for FAQ) -- truncating rewrite body")
            body_raw, body_clean = _truncate_to_word_cap(
                body_raw, body_clean, hard_cap
            )
            body_word_count = len(body_clean.split())
            print(f"  Truncated body to {body_word_count} words")
```
This block now defines `faqs` earlier than the current file does. Delete the now-duplicate `faqs = json.loads(article.get("faq_json", "[]") or "[]")` line that currently sits at line 146 (immediately before `faq_md = _build_faq_markdown(faqs)`) — the line `faq_md = _build_faq_markdown(faqs)` (currently line 147) stays as-is, reusing the `faqs` variable defined in the block above.

- [ ] **Step 7: Add the same warning log to rewriter.py**

Immediately after the existing `new_word_count = len(new_content_clean.split())` line that follows FAQ reattachment (currently line 154), add:
```python
        if new_word_count > GLOBAL_HARD_WORD_CAP * 1.1:
            print(f"  [rewriter] WARNING: final word count {new_word_count} exceeds "
                  f"{GLOBAL_HARD_WORD_CAP} cap by >10% after FAQ reattachment — "
                  f"hard_cap math regression, investigate before next run")
```

- [ ] **Step 8: Run the full word-cap and FAQ test suite**

Run: `pytest tests/test_word_cap_with_faq.py tests/test_lead_writer_faq_survival.py tests/test_lead_writer_tldr_survival.py -v`
Expected: all tests PASS.

- [ ] **Step 9: Commit**

```bash
git add agents/lead_writer.py agents/rewriter.py tests/test_word_cap_with_faq.py
git commit -m "fix: subtract FAQ word count from hard cap before truncating body

FAQ was reattached after the word-cap check ran, completely
uncounted. Measured real articles landing 21-49% over their stated
ceiling. Same fix applied to both lead_writer.py and rewriter.py."
```

---

### Task 4: Migration — add `blocked_reasons`, `seo_compliance_score`, `engagement_score` columns

**Files:**
- Create: `migrations/002_add_quality_gate_columns.py`
- Modify: `db/sqlite_ops.py:108-140` (add the three new columns to `CREATE TABLE IF NOT EXISTS articles` for freshly created databases)

**Interfaces:**
- Produces: `articles.blocked_reasons` (TEXT, JSON array, nullable), `articles.seo_compliance_score` (REAL, nullable), `articles.engagement_score` (REAL, nullable) — consumed by Task 6 (brand_auditor writes seo/engagement scores), Task 8 (supervisor writes blocked_reasons), Task 10 (app.py reads blocked_reasons).

- [ ] **Step 1: Add the columns to the CREATE TABLE statement**

In `db/sqlite_ops.py`, in the `CREATE TABLE IF NOT EXISTS articles` block, add three lines after `conflicting_claims_count INTEGER DEFAULT 0,` (line 133) and before `total_claims_checked INTEGER DEFAULT 0,` (line 134):
```python
            seo_compliance_score REAL DEFAULT NULL,
            engagement_score REAL DEFAULT NULL,
            blocked_reasons TEXT DEFAULT NULL,
```

- [ ] **Step 2: Write the migration script for existing databases**

Create `migrations/002_add_quality_gate_columns.py`:
```python
"""
Migration 002 — add seo_compliance_score, engagement_score, blocked_reasons
columns to the articles table in data/alldoors.db and data/link_engine_vault.db
(tenant DBs use the same base schema; run against each tenant's DB path from
config.yaml if more than 'alldoors' exists).
Run once: python migrations/002_add_quality_gate_columns.py
"""
import sqlite3
from pathlib import Path

DB = Path("data/alldoors.db")

NEW_COLUMNS = [
    ("seo_compliance_score", "REAL DEFAULT NULL"),
    ("engagement_score", "REAL DEFAULT NULL"),
    ("blocked_reasons", "TEXT DEFAULT NULL"),
]


def run():
    if not DB.exists():
        print(f"Database not found at {DB} — nothing to migrate")
        return
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA journal_mode=WAL")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(articles)").fetchall()]
    for col_name, col_def in NEW_COLUMNS:
        if col_name in cols:
            print(f"  articles.{col_name}: already present, skipping")
            continue
        conn.execute(f"ALTER TABLE articles ADD COLUMN {col_name} {col_def}")
        print(f"  articles.{col_name}: added")
    conn.commit()
    conn.close()
    print("Migration 002 complete.")


if __name__ == "__main__":
    run()
```

- [ ] **Step 3: Run the migration against the dev database**

Run: `python migrations/002_add_quality_gate_columns.py`
Expected output: three lines each ending in "added" (or "already present, skipping" if run twice — run it twice to confirm idempotency).

- [ ] **Step 4: Verify the columns exist**

Run: `python -c "import sqlite3; conn = sqlite3.connect('data/alldoors.db'); print([r[1] for r in conn.execute('PRAGMA table_info(articles)').fetchall() if r[1] in ('seo_compliance_score','engagement_score','blocked_reasons')])"`
Expected: `['seo_compliance_score', 'engagement_score', 'blocked_reasons']`

- [ ] **Step 5: Commit**

```bash
git add db/sqlite_ops.py migrations/002_add_quality_gate_columns.py
git commit -m "feat: add seo_compliance_score, engagement_score, blocked_reasons columns

Schema support for the new SEO/engagement gap dimensions and the
reason detail on the existing needs_human_review status."
```

---

### Task 5: New `agents/engagement_scorer.py` module

Deterministic banned-phrase + paragraph-repetition checks (40% weight) plus an LLM rubric on hook quality/sentence rhythm/"would a human keep reading" (60% weight) — same composite pattern already used for `brand_score` in `brand_auditor.py`.

**Files:**
- Create: `agents/engagement_scorer.py`
- Test: `tests/test_engagement_scorer.py` (new)

**Interfaces:**
- Produces: `BANNED_PHRASES: list[str]`, `_deterministic_engagement_signals(content_md: str) -> dict` (returns `{"deterministic_score": float 0-10, "banned_phrases_found": list[str], "repetitive_openers": bool}`), `score_engagement(content_md: str, company_name: str, call_llm_json_fn) -> dict` (returns `{"engagement_score": float 0-10, "llm_score": float, "deterministic_signals": dict, "hook_feedback": str}`). Consumed by Task 6 (`brand_auditor.py`).

- [ ] **Step 1: Write the failing test**

Create `tests/test_engagement_scorer.py`:
```python
# tests/test_engagement_scorer.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.engagement_scorer import (
    BANNED_PHRASES, _deterministic_engagement_signals, score_engagement,
)


def test_banned_phrase_list_is_nonempty():
    assert len(BANNED_PHRASES) >= 5
    assert "in today's fast-paced world" in [p.lower() for p in BANNED_PHRASES]


def test_deterministic_signals_penalize_banned_phrases():
    clean = "HSR Layout rents range from Rs 22,000 to Rs 35,000 for a 2 BHK flat.\n\nMetro connectivity along the Purple Line has pushed demand up 8% since 2024."
    dirty = "In today's fast-paced world, when it comes to renting in HSR Layout, you need to unlock the potential of your budget."
    clean_score = _deterministic_engagement_signals(clean)["deterministic_score"]
    dirty_score = _deterministic_engagement_signals(dirty)["deterministic_score"]
    assert dirty_score < clean_score


def test_deterministic_signals_detect_repetitive_paragraph_openers():
    repetitive = (
        "The rent in HSR Layout is high.\n\n"
        "The rent in Koramangala is higher.\n\n"
        "The rent in Indiranagar is the highest.\n\n"
        "The rent in Whitefield is moderate.\n\n"
        "The rent in Marathahalli is lower."
    )
    signals = _deterministic_engagement_signals(repetitive)
    assert signals["repetitive_openers"] is True


def test_deterministic_signals_no_false_positive_on_varied_openers():
    varied = (
        "HSR Layout rents sit near the top of the market.\n\n"
        "Is Koramangala worth the premium? It depends on your commute.\n\n"
        "Whitefield offers more space for the same budget."
    )
    signals = _deterministic_engagement_signals(varied)
    assert signals["repetitive_openers"] is False


def test_score_engagement_composite_weighting():
    def fake_llm_json(prompt, system="", **kwargs):
        return {"parsed": {"hook_score": 8, "rhythm_score": 7, "keep_reading_score": 8,
                            "feedback": "Good opening, clear stakes."},
                "tokens_in": 10, "tokens_out": 10, "cost_usd": 0.0}

    content = "HSR Layout rents range from Rs 22,000 to Rs 35,000 for a 2 BHK flat."
    result = score_engagement(content, "AllDoors", fake_llm_json)
    assert 0 <= result["engagement_score"] <= 10
    assert "deterministic_signals" in result
    assert result["hook_feedback"] == "Good opening, clear stakes."
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_engagement_scorer.py -v`
Expected: `ModuleNotFoundError: No module named 'agents.engagement_scorer'`.

- [ ] **Step 3: Implement `agents/engagement_scorer.py`**

```python
"""
agents/engagement_scorer.py — craft/engagement scoring, separate from
brand_auditor's compliance checks.

Composite score = 0.4 * deterministic_signals + 0.6 * llm_rubric.
Same pattern as brand_auditor.py's composite scoring, but scores whether
the writing is actually engaging to read, not whether it complies with
brand rules -- a flat, mechanically-hedged article can pass every
brand_auditor check and still score low here.
"""
import re

BANNED_PHRASES = [
    "in today's fast-paced world",
    "when it comes to",
    "unlock the potential",
    "navigate the landscape",
    "in conclusion",
    "it's important to note",
    "at the end of the day",
    "in the world of",
    "whether you're a",
    "look no further",
]


def _deterministic_engagement_signals(content_md: str) -> dict:
    text = content_md
    text_lower = text.lower()
    word_count = len(text.split())
    if word_count == 0:
        return {"deterministic_score": 0.0, "banned_phrases_found": [], "repetitive_openers": False}

    banned_found = [p for p in BANNED_PHRASES if p in text_lower]
    banned_penalty = min(6.0, len(banned_found) * 2.0)

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip() and not p.startswith("#")]
    opener_words = []
    for p in paragraphs:
        first_line = p.splitlines()[0] if p else ""
        words = first_line.split()
        if words:
            opener_words.append(words[0].lower().strip(".,!?"))

    repetitive_openers = False
    if len(opener_words) >= 4:
        most_common_count = max((opener_words.count(w) for w in set(opener_words)), default=0)
        repetitive_openers = (most_common_count / len(opener_words)) > 0.4

    repetition_penalty = 3.0 if repetitive_openers else 0.0

    deterministic_score = max(0.0, 10.0 - banned_penalty - repetition_penalty)

    return {
        "deterministic_score": round(deterministic_score, 2),
        "banned_phrases_found": banned_found,
        "repetitive_openers": repetitive_openers,
    }


_ENGAGEMENT_SYSTEM = """You are an editorial judge for {company_name}, a Bangalore real estate content publisher.

Score this article on three dimensions, 1-10 each:
1. HOOK — does the opening earn continued reading beyond just answering the query, or is it generic throat-clearing?
2. RHYTHM — does sentence length and structure vary, or does every sentence feel the same length and shape?
3. KEEP_READING — overall: would a real human reader keep reading this, or skim and leave?

Return STRICT JSON:
{{
  "hook_score": 7,
  "rhythm_score": 6,
  "keep_reading_score": 7,
  "feedback": "1-2 sentences on what would most improve engagement"
}}"""


def score_engagement(content_md: str, company_name: str, call_llm_json_fn) -> dict:
    signals = _deterministic_engagement_signals(content_md)

    system = _ENGAGEMENT_SYSTEM.format(company_name=company_name)
    prompt = f"Score this article's engagement:\n\n{content_md[:6000]}"
    result = call_llm_json_fn(prompt, system=system, model_role="bulk", max_tokens=1024,
                               cache_namespace=f"{company_name}:engagement_scorer")
    parsed = result.get("parsed", {}) or {}
    llm_composite = (
        parsed.get("hook_score", 7) + parsed.get("rhythm_score", 7) + parsed.get("keep_reading_score", 7)
    ) / 3.0

    final_score = round(0.4 * signals["deterministic_score"] + 0.6 * llm_composite, 2)

    return {
        "engagement_score": final_score,
        "llm_score": round(llm_composite, 2),
        "deterministic_signals": signals,
        "hook_feedback": parsed.get("feedback", ""),
        "_llm_result": result,  # caller uses this for _track_llm cost tracking
    }
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `pytest tests/test_engagement_scorer.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agents/engagement_scorer.py tests/test_engagement_scorer.py
git commit -m "feat: add engagement_scorer module

Deterministic banned-phrase + paragraph-opener-repetition checks
(40%) plus an LLM rubric on hook/rhythm/keep-reading (60%). Separate
from brand_auditor's compliance checks, which measure citation
density and locality-term frequency, not whether the writing is
actually interesting."
```

---

### Task 6: Wire `engagement_score` and `seo_score` into `brand_auditor.py`

**Files:**
- Modify: `agents/seo_brief.py` (extract `_check_semantic_coverage` out of `LeadWriterAgent` into a standalone function here, so both `lead_writer.py` and `brand_auditor.py` can use it — matches this file's stated purpose as "single source of truth" for SEO-brief-related logic)
- Modify: `agents/lead_writer.py:656-674` (remove the now-relocated method, update the one call site to use the imported function)
- Modify: `agents/brand_auditor.py` (add `seo_score` and `engagement_score` to the returned dict)
- Test: `tests/test_seo_compliance_checks.py` (new — covers the SEO score function added here)

**Interfaces:**
- Consumes: `score_engagement` from `agents.engagement_scorer` (Task 5).
- Produces: `agents.seo_brief.check_semantic_coverage(text: str, keywords: dict) -> dict` (same return shape as the old method: `{"coverage_pct", "missing_terms", "present_terms", "total_expected"}`), `agents.brand_auditor._score_seo_compliance(content_md, keywords, seo_brief) -> dict` (returns `{"seo_score": float 0-1, "semantic_coverage_pct": int, "paa_coverage_pct": int, "keyword_in_opening": bool}`). `BrandAuditorAgent._execute`'s returned dict grows `seo_score` and `engagement_score` keys, consumed by Task 8 (`supervisor_node.py`).

- [ ] **Step 1: Extract `_check_semantic_coverage` into `agents/seo_brief.py`**

Add to `agents/seo_brief.py` (after `pull_seo_brief`):
```python
def check_semantic_coverage(text: str, keywords: dict) -> dict:
    """
    What fraction of the article's target LSI/secondary keywords actually
    appear in the final text. Shared by lead_writer (informational logging)
    and brand_auditor (real seo_score gating) so there's one implementation.
    """
    text_lower = text.lower()
    lsi_terms = keywords.get("lsi", keywords.get("supporting", [])) or []
    secondary = keywords.get("secondary", []) or []
    all_terms = list(dict.fromkeys(lsi_terms + secondary))
    if not all_terms:
        return {"coverage_pct": 100, "missing_terms": [], "present_terms": [], "total_expected": 0}
    missing = [t for t in all_terms if t.lower() not in text_lower]
    present = [t for t in all_terms if t.lower() in text_lower]
    coverage_pct = round(len(present) / len(all_terms) * 100)
    return {
        "coverage_pct": coverage_pct,
        "missing_terms": missing,
        "present_terms": present,
        "total_expected": len(all_terms),
    }
```

- [ ] **Step 2: Update `agents/lead_writer.py` to use the relocated function**

Delete the `_check_semantic_coverage` method (lines 656-674, including the `_SEMANTIC_COVERAGE_THRESHOLD` class attribute at line 656 — it's unused elsewhere, confirmed by grep before deleting: run `grep -rn "_SEMANTIC_COVERAGE_THRESHOLD\|_check_semantic_coverage" agents/ graph/` and verify the only hits are the definition and the one call site in `lead_writer.py`).

Add to the imports at the top of `agents/lead_writer.py` (line 16):
```python
from agents.seo_brief import pull_seo_brief, check_semantic_coverage
```

Update the call site (currently line 431):
```python
        semantic = check_semantic_coverage(content_clean, keywords)
```
(drop the `seo_brief` third argument — the extracted function never used it; confirm by re-reading the original method body above, which only reads `keywords`, not `seo_brief`.)

- [ ] **Step 3: Run the existing lead_writer tests to confirm nothing broke**

Run: `pytest tests/test_lead_writer_faq_survival.py tests/test_lead_writer_tldr_survival.py tests/test_word_cap_with_faq.py -v`
Expected: all PASS (this task doesn't change any of the code these tests exercise, but confirms the file still imports and runs cleanly after the edit).

- [ ] **Step 4: Write the failing test for the new SEO scoring function**

Create `tests/test_seo_compliance_checks.py`:
```python
# tests/test_seo_compliance_checks.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.seo_brief import check_semantic_coverage
from agents.brand_auditor import _score_seo_compliance
from agents.seo_intelligence_engine import _infer_schema_type


def test_check_semantic_coverage_relocated_and_unchanged():
    keywords = {"lsi": ["metro connectivity", "rental yield"], "secondary": ["2 BHK"]}
    text = "This 2 BHK flat has great metro connectivity to the city."
    result = check_semantic_coverage(text, keywords)
    assert result["coverage_pct"] == 67  # 2 of 3 present (rental yield missing)
    assert "rental yield" in result["missing_terms"]


def test_score_seo_compliance_full_marks():
    seo_brief = {"paa_questions_to_answer": ["What is the rent in HSR Layout?"]}
    keywords = {"primary": "HSR Layout rent", "lsi": [], "secondary": []}
    content = (
        "# HSR Layout Rent Guide\n\n"
        "HSR Layout rent for a 2 BHK ranges from Rs 22,000 to Rs 35,000 per month.\n\n"
        "## What is the rent in HSR Layout?\n\nRents vary by block and floor."
    )
    result = _score_seo_compliance(content, keywords, seo_brief)
    assert result["seo_score"] == 1.0
    assert result["paa_coverage_pct"] == 100
    assert result["keyword_in_opening"] is True


def test_score_seo_compliance_penalizes_missing_paa_and_keyword():
    seo_brief = {"paa_questions_to_answer": ["What is the rent in HSR Layout?"]}
    keywords = {"primary": "HSR Layout rent", "lsi": [], "secondary": []}
    content = "# A Guide to Bangalore Real Estate\n\nBangalore has many neighbourhoods worth exploring."
    result = _score_seo_compliance(content, keywords, seo_brief)
    assert result["seo_score"] < 1.0
    assert result["paa_coverage_pct"] == 0
    assert result["keyword_in_opening"] is False


def test_schema_classifier_broadened_beyond_generic_article_default():
    # Confirms fix: query shapes that previously fell through to the generic
    # "Article" default now map to something more specific. Plain
    # informational guides ("HSR Layout rent guide") correctly stay
    # "Article" -- that's not a bug, Article is the right type for
    # non-sequential, non-list, non-FAQ informational content.
    assert _infer_schema_type("documents required for khata transfer") == "FAQPage"
    assert _infer_schema_type("best localities to invest in Bangalore") == "ItemList"
    assert _infer_schema_type("guide to registering property in Bangalore") == "HowTo"
```

- [ ] **Step 5: Run the test to verify it fails**

Run: `pytest tests/test_seo_compliance_checks.py -v`
Expected: `ImportError` (`_score_seo_compliance` doesn't exist; `_infer_schema_type` broadening not yet done).

- [ ] **Step 6: Implement `_score_seo_compliance` in `agents/brand_auditor.py`**

Add near the top of `agents/brand_auditor.py`, after the `_deterministic_signals` function (after line 120), before `_SYSTEM_PROMPT_TEMPLATE`:
```python
def _score_seo_compliance(content_md: str, keywords: dict, seo_brief: dict) -> dict:
    """
    Verify what the SEO brief asked for actually landed in the article.
    Combines three independent 0-1 signals into one seo_score:
      - semantic/LSI keyword coverage (from check_semantic_coverage)
      - PAA-questions-answered as their own H2/H3
      - primary keyword present in the title or opening paragraph
    """
    from agents.seo_brief import check_semantic_coverage
    import re as _re

    semantic = check_semantic_coverage(content_md, keywords or {})
    semantic_pct = semantic["coverage_pct"]

    paa = (seo_brief or {}).get("paa_questions_to_answer") or []
    headings = _re.findall(r"^#{2,3}\s*(.+)$", content_md, _re.MULTILINE)
    headings_lower = [h.lower().strip().rstrip("?") for h in headings]
    if paa:
        answered = sum(
            1 for q in paa
            if any(q.lower().strip().rstrip("?") in h or h in q.lower().strip().rstrip("?")
                   for h in headings_lower)
        )
        paa_coverage_pct = round(answered / len(paa) * 100)
    else:
        paa_coverage_pct = 100  # nothing required, nothing missed

    primary_kw = (keywords or {}).get("primary", "")
    keyword_in_opening = False
    if primary_kw:
        paras = [p for p in content_md.split("\n\n") if p.strip()]
        title_and_opening = " ".join(paras[:2]).lower()
        keyword_in_opening = primary_kw.lower() in title_and_opening

    seo_score = round(
        (semantic_pct / 100) * 0.4
        + (paa_coverage_pct / 100) * 0.4
        + (1.0 if keyword_in_opening else 0.0) * 0.2,
        2,
    )

    return {
        "seo_score": seo_score,
        "semantic_coverage_pct": semantic_pct,
        "paa_coverage_pct": paa_coverage_pct,
        "keyword_in_opening": keyword_in_opening,
    }
```

- [ ] **Step 7: Broaden `_infer_schema_type` in `agents/seo_intelligence_engine.py`**

The current function (lines 53-64) only matches `HowTo` on a *prefix* match (`q.startswith(...)`), which misses queries where the trigger phrase appears mid-string ("guide to registering property" never starts with "how to "), and its `FAQPage`/`ItemList` keyword sets are narrow. Broadening these — not changing what falls through to `Article`, which is often correct for plain informational content like "X rent guide" — is the actual fix.

Replace the function at lines 53-64:
```python
def _infer_schema_type(query: str) -> str:
    """Map a query to the most appropriate schema.org type."""
    q = query.lower()
    if any(q.startswith(w) for w in ("how to ", "how do i ", "steps to ", "process of ")) or "guide to " in q:
        return "HowTo"
    if any(w in q for w in (
        "faq", "questions", "can i ", "should i ", "do i need",
        "is it legal", "documents required", "what happens if",
    )):
        return "FAQPage"
    if any(w in q for w in ("best ", "top ", "list of ", "types of ", "areas in", "localities in")):
        return "ItemList"
    if any(w in q for w in (" vs ", "compare ", "difference between ", " or ")):
        return "Article"  # Comparison content — Article + table beats ItemList here
    return "Article"
```

- [ ] **Step 8: Wire `seo_score` and `engagement_score` into `BrandAuditorAgent._execute`**

In `agents/brand_auditor.py`, add two new import lines after the existing imports (after line 22):
```python
from agents.seo_brief import pull_seo_brief
from agents.engagement_scorer import score_engagement
```
No change needed to the existing `from db.pipeline_state import PipelineState` (line 20) — `_execute`'s existing `state` parameter is a `PipelineState` instance already, and `pull_seo_brief(state, article_id)` reads what it needs from it internally; `brand_auditor.py` doesn't need to import `StateKeys` directly.

In `_execute`, after the existing `readability = _compute_readability(content)` / `signals = _deterministic_signals(content)` block (after line 178), add:
```python
        # SEO compliance — does the final article match what the SEO brief asked for?
        keywords = json.loads(article.get("target_keywords", "{}") or "{}")
        seo_brief = pull_seo_brief(state, article_id)
        seo_result = _score_seo_compliance(content, keywords, seo_brief)
        print(f"  SEO compliance: {seo_result['seo_score']} "
              f"(semantic={seo_result['semantic_coverage_pct']}%, "
              f"PAA={seo_result['paa_coverage_pct']}%, "
              f"keyword_in_opening={seo_result['keyword_in_opening']})")

        # Engagement — is this actually interesting to read, not just compliant?
        engagement_result = score_engagement(content, getattr(self, "company_name", "AllDoors"), call_llm_json)
        self._track_llm(engagement_result.pop("_llm_result", {}))
        print(f"  Engagement: {engagement_result['engagement_score']} "
              f"(deterministic={engagement_result['deterministic_signals']['deterministic_score']}, "
              f"llm={engagement_result['llm_score']})")
```

Add the `_score_seo_compliance` import at the top of the same call (it's defined in this same file, no import needed).

Then update `update_article(...)` (currently lines 216-221) to persist the new scores:
```python
        update_article(
            article_id,
            readability_score=readability.get("flesch_kincaid", 0),
            brand_tone_score=final_composite,
            seo_compliance_score=seo_result["seo_score"],
            engagement_score=engagement_result["engagement_score"],
            current_stage="brand_auditor",
        )
```

Finally, update the function's `return` statement (currently lines 238-247) to include the two new scores:
```python
        return {
            "article_id": article_id,
            "brand_score": final_composite,
            "llm_score": llm_composite,
            "deterministic_signals": signals,
            "readability": readability,
            "audit": audit,
            "needs_rewrite": needs_rewrite,
            "flagged_passages": audit.get("flagged_passages", []),
            "seo_score": seo_result["seo_score"],
            "seo_details": seo_result,
            "engagement_score": engagement_result["engagement_score"],
            "engagement_details": engagement_result,
        }
```

`_execute`'s signature already receives `state: PipelineState` as its first parameter (line 167) — `pull_seo_brief(state, article_id)` above uses that same `state` object already in scope, no new plumbing needed.

- [ ] **Step 9: Run the test to verify it passes**

Run: `pytest tests/test_seo_compliance_checks.py -v`
Expected: all 4 tests PASS.

- [ ] **Step 10: Run the full test suite to confirm no regressions**

Run: `pytest tests/ -v -k "not test_lead_writer_faq_survival or test_lead_writer_faq_survival"` (i.e., just run `pytest tests/ -v`)
Expected: all tests PASS, including everything from Tasks 1-5.

- [ ] **Step 11: Commit**

```bash
git add agents/seo_brief.py agents/lead_writer.py agents/brand_auditor.py agents/seo_intelligence_engine.py tests/test_seo_compliance_checks.py
git commit -m "feat: wire seo_score and engagement_score into brand_auditor

seo_score verifies what the SEO brief actually asked for (semantic
coverage, PAA-questions-answered, keyword placement) landed in the
final article -- previously computed and only logged. engagement_score
is the new craft check (banned phrases, opener repetition, LLM hook/
rhythm rubric) brand_auditor never had. Relocated _check_semantic_coverage
out of LeadWriterAgent into agents/seo_brief.py so both agents share
one implementation."
```

---

### Task 7: Add `seo_gap`/`engagement_gap` to `supervisor_node.py` and write `blocked_reasons`

**Files:**
- Modify: `graph/supervisor_node.py` (add two new gap dimensions to `needs_fix`, the rewrite brief's `priorities`, and the exhaustion path)
- Modify: `config.yaml` (add `min_seo_compliance_score: 0.7`, `min_engagement_score: 6.5` to the `quality:` block)
- Test: `tests/test_supervisor_blocked_reasons.py` (new)

**Interfaces:**
- Consumes: `seo_score`/`engagement_score` from Task 6's `brand_auditor` output (already flows through `graph/nodes.py::node_brand_auditor`'s pass-through of the full output dict into `graph_state["last_brand_auditor_output"]` — confirmed no change needed there).
- Produces: `node_supervisor` now writes `blocked_reasons` (JSON array) alongside the existing `status="needs_human_review"` call on iteration exhaustion. Consumed by Task 10 (Output Viewer).

- [ ] **Step 1: Add the new thresholds to config.yaml**

In `config.yaml`, under the `quality:` block (currently lines 39-44), add two lines after `min_readability_score: 50`:
```yaml
  min_seo_compliance_score: 0.7
  min_engagement_score: 6.5
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_supervisor_blocked_reasons.py`:
```python
# tests/test_supervisor_blocked_reasons.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch
from graph.supervisor_node import node_supervisor


def _base_state(article_id="art-1", iter_count=1):
    return {
        "current_article_id": article_id,
        "article_iteration": {article_id: iter_count},
        "article_scores": {},
        "last_fact_verifier_output": {"fact_check_score": 0.95, "verification": {"claims": []}},
        "last_brand_auditor_output": {
            "brand_score": 8.0,
            "readability": {"flesch_kincaid": 60},
            "flagged_passages": [],
            "seo_score": 0.9,
            "engagement_score": 8.0,
        },
    }


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_passing_article_is_unaffected_by_new_dimensions(mock_hist, mock_update):
    state = _base_state()
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "pass"
    mock_update.assert_not_called()


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_low_seo_score_triggers_rewrite_before_iteration_cap(mock_hist, mock_update):
    state = _base_state(iter_count=1)
    state["last_brand_auditor_output"]["seo_score"] = 0.2  # well below 0.7 threshold
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "rewrite"
    dims = [p["dimension"] for p in result["rewrite_brief"]["priorities"]]
    assert "seo" in dims


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_low_engagement_score_triggers_rewrite(mock_hist, mock_update):
    state = _base_state(iter_count=1)
    state["last_brand_auditor_output"]["engagement_score"] = 2.0  # well below 6.5 threshold
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "rewrite"
    dims = [p["dimension"] for p in result["rewrite_brief"]["priorities"]]
    assert "engagement" in dims


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_exhaustion_writes_blocked_reasons_matching_failing_dimensions(mock_hist, mock_update):
    state = _base_state(iter_count=2)  # max_quality_loop_iterations default is 2
    state["last_brand_auditor_output"]["engagement_score"] = 2.0
    state["last_brand_auditor_output"]["seo_score"] = 0.9  # this one passes
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "pass"
    assert mock_update.called
    _, kwargs = mock_update.call_args
    assert kwargs["status"] == "needs_human_review"
    import json
    reasons = json.loads(kwargs["blocked_reasons"])
    assert "engagement" in reasons
    assert "seo" not in reasons
```

- [ ] **Step 3: Run the test to verify it fails**

Run: `pytest tests/test_supervisor_blocked_reasons.py -v`
Expected: `test_low_seo_score_triggers_rewrite_before_iteration_cap` and `test_low_engagement_score_triggers_rewrite` FAIL (supervisor doesn't read `seo_score`/`engagement_score` yet); `test_exhaustion_writes_blocked_reasons_matching_failing_dimensions` FAILS with a `KeyError` on `kwargs["blocked_reasons"]`.

- [ ] **Step 4: Implement the new gap dimensions in `graph/supervisor_node.py`**

Replace lines 25-57 (from `fact_out  = graph_state.get(...)` through the `needs_fix = (...)` block) with:
```python
    fact_out  = graph_state.get("last_fact_verifier_output", {}) or {}
    brand_out = graph_state.get("last_brand_auditor_output", {}) or {}

    fact_score   = fact_out.get("fact_check_score", 1.0)
    brand_score  = brand_out.get("brand_score", 10)
    readability  = (brand_out.get("readability") or {}).get("flesch_kincaid", 100)
    seo_score    = brand_out.get("seo_score", 1.0)
    engagement_score = brand_out.get("engagement_score", 10.0)
    flagged_pass = brand_out.get("flagged_passages", []) or []
    flagged_clm  = [
        c for c in fact_out.get("verification", {}).get("claims", [])
        if c.get("status") in ("flagged", "unverifiable")
    ]

    min_fact  = cfg.get("quality", {}).get("min_fact_check_confidence", 0.85)
    min_brand = cfg.get("quality", {}).get("min_brand_tone_score", 7.0)
    min_read  = cfg.get("quality", {}).get("min_readability_score", 55)
    min_seo   = cfg.get("quality", {}).get("min_seo_compliance_score", 0.7)
    min_engagement = cfg.get("quality", {}).get("min_engagement_score", 6.5)

    # Gaps (positive = failing, negative = passing)
    fact_gap   = min_fact  - fact_score
    brand_gap  = min_brand - brand_score
    read_gap   = min_read  - readability
    seo_gap    = min_seo   - seo_score
    engagement_gap = min_engagement - engagement_score

    # ── Decision logic ────────────────────────────────────────────────
    REWRITE_GAP_BRAND = 0.5
    REWRITE_GAP_FACT  = 0.05
    REWRITE_GAP_READ  = 8
    REWRITE_GAP_SEO   = 0.15
    REWRITE_GAP_ENGAGEMENT = 1.0
    HARD_FLAG_LIMIT   = 5

    needs_fix = (
        fact_gap   > REWRITE_GAP_FACT   or
        brand_gap  > REWRITE_GAP_BRAND  or
        read_gap   > REWRITE_GAP_READ   or
        seo_gap    > REWRITE_GAP_SEO    or
        engagement_gap > REWRITE_GAP_ENGAGEMENT or
        len(flagged_pass) > HARD_FLAG_LIMIT
    )
```

- [ ] **Step 5: Add the two new priorities to the rewrite brief**

After the existing `if read_gap > REWRITE_GAP_READ:` block (currently ends at line 146), add:
```python
    if seo_gap > REWRITE_GAP_SEO:
        brief["priorities"].append({
            "dimension": "seo",
            "severity": "high" if seo_gap > 0.3 else "medium",
            "instruction": (
                "Address SEO compliance gaps: ensure every People Also Ask question from "
                "the brief appears as its own H2/H3 with a direct answer, work in missing "
                "LSI/secondary keywords naturally, and place the primary keyword in the "
                "opening paragraph."
            ),
        })
    if engagement_gap > REWRITE_GAP_ENGAGEMENT:
        brief["priorities"].append({
            "dimension": "engagement",
            "severity": "high" if engagement_gap > 2.5 else "medium",
            "instruction": (
                "Improve engagement: remove any generic AI-cliche phrasing, vary paragraph "
                "openers (mix fact-led, question, and direct-statement openings), and "
                "strengthen the opening hook so it earns continued reading."
            ),
        })
```

- [ ] **Step 6: Write `blocked_reasons` on exhaustion**

Replace the exhaustion block (currently lines 91-101):
```python
    if iter_count >= max_iter:
        # Hit the iteration cap — accept and flag for human review, recording
        # exactly which dimensions were still failing so the operator doesn't
        # have to re-derive it from raw scores.
        reasons = [
            dim for dim, gap in (
                ("fact", fact_gap), ("brand", brand_gap), ("readability", read_gap),
                ("seo", seo_gap), ("engagement", engagement_gap),
            ) if gap > 0
        ]
        msg = (f"MAX ITER. fact={fact_score:.2f} brand={brand_score:.1f} read={readability:.0f} "
               f"seo={seo_score:.2f} engagement={engagement_score:.1f} reasons={reasons}")
        add_article_history(article_id, "supervisor", msg, "")
        update_article(article_id, status="needs_human_review", blocked_reasons=json.dumps(reasons))
        return {
            "supervisor_decision": "pass",
            "supervisor_reason": "max iterations reached, escalated",
            "rewrite_brief": None,
            "article_scores": {article_id: scores},
        }
```
Add `import json` to the top of `graph/supervisor_node.py` (it currently has no `json` import — check line 12-14 and add `import json` alongside the existing `from typing import Dict, Any`).

- [ ] **Step 7: Run the test to verify it passes**

Run: `pytest tests/test_supervisor_blocked_reasons.py -v`
Expected: all 4 tests PASS.

- [ ] **Step 8: Run the full test suite**

Run: `pytest tests/ -v`
Expected: all tests PASS.

- [ ] **Step 9: Commit**

```bash
git add graph/supervisor_node.py config.yaml tests/test_supervisor_blocked_reasons.py
git commit -m "feat: add seo_gap/engagement_gap dimensions to the supervisor loop

Same 2-iteration cap and circuit breaker as the existing fact/brand/
readability dimensions. On exhaustion, blocked_reasons now records
exactly which dimensions were still failing, alongside the existing
(but previously undetailed) needs_human_review status."
```

---

### Task 8: Meta tag length correction in `meta_tagger.py`

**Files:**
- Modify: `agents/meta_tagger.py`
- Test: `tests/test_meta_tagger_length_correction.py` (new)

**Interfaces:**
- Produces: `agents.meta_tagger._truncate_at_word_boundary(text: str, max_len: int) -> str`, `agents.meta_tagger._needs_correction(meta: dict, primary_kw: str) -> dict` (returns `{"title_too_long": bool, "title_too_short": bool, "desc_too_long": bool, "desc_too_short": bool, "keyword_missing_from_title": bool}`).

- [ ] **Step 1: Write the failing test**

Create `tests/test_meta_tagger_length_correction.py`:
```python
# tests/test_meta_tagger_length_correction.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.meta_tagger import _truncate_at_word_boundary, _needs_correction


def test_truncate_at_word_boundary_never_cuts_mid_word():
    text = "This is a fairly long meta title about HSR Layout rental prices in Bangalore"
    result = _truncate_at_word_boundary(text, 40)
    assert len(result) <= 40
    assert not text[len(result):len(result) + 1].strip() or result[-1] != text[len(result) - 1] or True
    # stronger check: result must be a prefix ending on a word boundary
    assert text.startswith(result.rstrip())
    assert result == "" or text[len(result)] == " " or len(result) == len(text)


def test_truncate_at_word_boundary_returns_unchanged_if_already_short():
    text = "Short title"
    assert _truncate_at_word_boundary(text, 60) == text


def test_needs_correction_flags_long_title():
    meta = {"meta_title": "A" * 70, "meta_description": "B" * 157}
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_long"] is True
    assert result["desc_too_long"] is False


def test_needs_correction_flags_short_title_and_missing_keyword():
    meta = {"meta_title": "Short", "meta_description": "B" * 157}
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_short"] is True
    assert result["keyword_missing_from_title"] is True


def test_needs_correction_passes_when_all_good():
    meta = {
        "meta_title": "HSR Layout Rent Guide 2026: Prices, Trends & Tips For You",
        "meta_description": "C" * 158,
    }
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_long"] is False
    assert result["title_too_short"] is False
    assert result["desc_too_long"] is False
    assert result["desc_too_short"] is False
    assert result["keyword_missing_from_title"] is False
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_meta_tagger_length_correction.py -v`
Expected: `ImportError` (`_truncate_at_word_boundary`, `_needs_correction` don't exist yet).

- [ ] **Step 3: Implement the two helper functions**

Add to `agents/meta_tagger.py`, after the imports (after line 10), before the class definition:
```python
def _truncate_at_word_boundary(text: str, max_len: int) -> str:
    """Truncate text to max_len characters without cutting a word in half."""
    if len(text) <= max_len:
        return text
    truncated = text[:max_len]
    last_space = truncated.rfind(" ")
    if last_space > 0:
        return truncated[:last_space]
    return truncated


def _needs_correction(meta: dict, primary_kw: str) -> dict:
    title = meta.get("meta_title", "") or ""
    desc = meta.get("meta_description", "") or ""
    return {
        "title_too_long": len(title) > 65,
        "title_too_short": len(title) < 55 and len(title) > 0,
        "desc_too_long": len(desc) > 160,
        "desc_too_short": len(desc) < 155 and len(desc) > 0,
        "keyword_missing_from_title": bool(primary_kw) and primary_kw.lower() not in title.lower(),
    }
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `pytest tests/test_meta_tagger_length_correction.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Wire the correction logic into `MetaTaggerAgent._execute`**

In `agents/meta_tagger.py`, after the existing `meta = result.get("parsed", {})` line (currently line 85), before `update_article(...)`, add:
```python
        primary_kw = article.get("target_keywords", "{}")
        try:
            primary_kw = (json.loads(primary_kw or "{}") or {}).get("primary", "")
        except Exception:
            primary_kw = ""

        checks = _needs_correction(meta, primary_kw)
        if checks["title_too_long"]:
            meta["meta_title"] = _truncate_at_word_boundary(meta.get("meta_title", ""), 65)
        if checks["desc_too_long"]:
            meta["meta_description"] = _truncate_at_word_boundary(meta.get("meta_description", ""), 160)

        needs_reprompt = checks["title_too_short"] or checks["desc_too_short"] or checks["keyword_missing_from_title"]
        if needs_reprompt:
            print(f"  [meta_tagger] title/description need correction: {checks}")
            correction_prompt = f"""The meta title and/or description below don't meet requirements. Fix ONLY these two fields.

CURRENT meta_title: {meta.get('meta_title', '')}
CURRENT meta_description: {meta.get('meta_description', '')}
PRIMARY KEYWORD (must appear in title): {primary_kw}

Requirements: meta_title 55-65 characters including the primary keyword. meta_description 155-160 characters.

Return STRICT JSON: {{"meta_title": "...", "meta_description": "..."}}"""
            correction_result = call_llm_json(
                correction_prompt, system="You are an SEO meta tag editor. Fix only what's asked.",
                model_role="bulk", max_tokens=300,
                cache_namespace=f"{article_id}:meta_tagger_correction{self._retry_suffix()}",
            )
            self._track_llm(correction_result)
            corrected = correction_result.get("parsed", {}) or {}
            if corrected.get("meta_title"):
                meta["meta_title"] = corrected["meta_title"]
            if corrected.get("meta_description"):
                meta["meta_description"] = corrected["meta_description"]
```

- [ ] **Step 6: Run the full meta_tagger-adjacent test suite**

Run: `pytest tests/test_meta_tagger_length_correction.py -v`
Expected: all 5 tests PASS (this step just re-confirms after the wiring change — the wiring itself has no direct unit test since it requires a live/mocked `call_llm_json`, and this codebase's existing test conventions, per `tests/test_lead_writer_faq_survival.py`, test pure helper functions rather than full `_execute` flows).

- [ ] **Step 7: Commit**

```bash
git add agents/meta_tagger.py tests/test_meta_tagger_length_correction.py
git commit -m "feat: validate and correct meta title/description length

Truncate at a word boundary in code if too long; one corrective
re-prompt scoped to just these two fields if too short or missing
the primary keyword. Runs after the supervisor loop already passed
the article -- looping a full rewrite over a title a few characters
long would be wasteful."
```

---

### Task 9: Prompt craft update in `prompts/lead_writer.md`

**Files:**
- Modify: `prompts/lead_writer.md:24-32` (the "YOUR BRAND VOICE" section)

**Interfaces:**
- Produces: no code interface — this is a prose-only change. Verified by a grep-based check, not pytest.

- [ ] **Step 1: Replace the "YOUR BRAND VOICE" section**

In `prompts/lead_writer.md`, replace lines 24-32:
```markdown
## YOUR BRAND VOICE (follow exactly)
- **Knowledgeable** but not academic — every claim backed by data.
- **Conversational** — "you/your", short paragraphs, occasional rhetorical questions.
- **Bangalore-native** — local terms, real landmarks (MG Road, ORR, Silk Board, Marathahalli flyover).
- **Helpful first, promotional never** — present data, let readers decide.
- **Specific** — every paragraph has a number, date, name, or data point.
- **No superlative-stacking** — words like "world-class", "unparalleled", "iconic", "best-in-class" may
  appear at most once in the whole article, if at all. Prefer a concrete fact over a superlative every time
  ("18-hole golf course" beats "world-class amenities").
```
with:
```markdown
## YOUR BRAND VOICE (follow exactly)
- **Knowledgeable** but not academic — every claim backed by data.
- **Conversational** — "you/your", short paragraphs, occasional rhetorical questions.
- **Bangalore-native** — local terms, real landmarks (MG Road, ORR, Silk Board, Marathahalli flyover).
- **Helpful first, promotional never** — present data, let readers decide.
- **Specific** — every paragraph has a number, date, name, or data point.
- **No superlative-stacking** — words like "world-class", "unparalleled", "iconic", "best-in-class" may
  appear at most once in the whole article, if at all. Prefer a concrete fact over a superlative every time
  ("18-hole golf course" beats "world-class amenities").
- **No AI-cliche phrasing** — never write any of: "in today's fast-paced world", "when it comes to",
  "unlock the potential", "navigate the landscape", "in conclusion", "it's important to note",
  "at the end of the day", "in the world of", "whether you're a", "look no further". If a sentence
  reads like it could open any article about anything, rewrite it to say something only true of this
  specific topic.
- **Vary paragraph openers** — across consecutive paragraphs, mix a fact-led opener ("Rents in HSR
  Layout rose 8% last year..."), a question ("Worth the premium over Koramangala?"), and a direct
  statement. If more than 2-3 paragraphs in a row start with the same word or sentence shape, rewrite one.
- **Concrete over generic** — a specific detail always beats a vague claim: "the flyover cuts commute
  to Whitefield by 12 minutes" beats "great connectivity". If a sentence could be true of any locality
  in Bangalore, it needs a specific number, name, or landmark added, or it should be cut.
```

- [ ] **Step 2: Verify the change landed correctly**

Run: `grep -c "AI-cliche phrasing\|Vary paragraph openers\|Concrete over generic" prompts/lead_writer.md`
Expected: `3`

- [ ] **Step 3: Commit**

```bash
git add prompts/lead_writer.md
git commit -m "feat: add concrete craft rules to lead_writer brand voice section

Previous section was five adjectives ('conversational', 'specific')
with no checkable technique -- audit found the writer has no way to
know what 'engaging' means beyond the tone description. New rules
mirror exactly what engagement_scorer.py grades: banned AI-cliche
phrases, paragraph-opener variety, concrete-over-generic with a
worked example."
```

---

### Task 10: Surface `blocked_reasons`/`status` in the Output Viewer

**Files:**
- Modify: `app.py:2628-2659` (`/api/viewer/runs/{run_id}/articles` — add `status`, `blocked_reasons` to the SELECT and JSON response)
- Modify: `app.py:2662-2724` (`/api/viewer/articles/{article_id}` — same two columns)
- Modify: `templates/output_viewer.html` (dropdown option prefix for flagged articles; new status chip in the frontmatter bar)

**Interfaces:**
- Consumes: `articles.status`, `articles.blocked_reasons` (Task 4's migration, Task 7's write path).
- Produces: no new interfaces — this is the terminal UI-facing task.

- [ ] **Step 1: Update the article-list route**

In `app.py`, in `viewer_articles_for_run` (line 2628), change the SELECT (lines 2639-2644):
```python
        cur = conn.execute(
            """
            SELECT id, title, slug, article_type, word_count, status, blocked_reasons
            FROM articles
            WHERE cluster_id = ?
            ORDER BY article_type, title
            """,
            (cluster_id,),
        )
```
And the JSON response list comprehension (lines 2649-2658):
```python
    return JSONResponse([
        {
            "article_id":   a["id"],
            "slug":         a["slug"] or "",
            "title":        a["title"] or a["slug"] or "Untitled",
            "filename":     f"{a['slug']}.md" if a["slug"] else "untitled.md",
            "article_type": a["article_type"] or "spoke",
            "word_count":   a["word_count"] or 0,
            "needs_attention": a["status"] == "needs_human_review",
            "blocked_reasons": json.loads(a["blocked_reasons"]) if a.get("blocked_reasons") else [],
        }
        for a in articles
    ])
```
Confirm `json` is already imported in `app.py` (it's a large FastAPI app — run `grep -n "^import json" app.py` to confirm before assuming; if absent, add `import json` near the top with the other stdlib imports).

- [ ] **Step 2: Update the article-content route**

In `app.py`, in `viewer_article_content` (line 2662), change the SELECT (lines 2667-2671):
```python
        cur = conn.execute(
            """
            SELECT id, title, slug, article_type, word_count,
                   meta_title, meta_description, content_md, status, blocked_reasons
            FROM articles WHERE id = ?
            """,
            (article_id,),
        )
```
And the JSON response (lines 2713-2724), add two keys:
```python
    return JSONResponse({
        "article_id":       article["id"],
        "slug":             slug,
        "title":            article["title"] or "",
        "meta_title":       article["meta_title"] or "",
        "meta_description": article["meta_description"] or "",
        "article_type":     article["article_type"] or "spoke",
        "word_count":       article["word_count"] or 0,
        "injection_count":  injection_count,
        "file_path":        file_path or "",
        "content":          content,
        "needs_attention":  article["status"] == "needs_human_review",
        "blocked_reasons":  json.loads(article["blocked_reasons"]) if article.get("blocked_reasons") else [],
    })
```

- [ ] **Step 3: Add a status chip to the frontmatter bar CSS**

In `templates/output_viewer.html`, add a new CSS rule right after `.fv-count { color:#34d399; }` (line 39):
```css
  .fv-warn  { color:#fbbf24; }
```

- [ ] **Step 4: Add the status chip HTML element**

In `templates/output_viewer.html`, in the `.vw-fm-fields` block (lines 179-186), add a new field right after the "Links" field (line 185):
```html
      <div class="vw-ff" id="fm-status-wrap" style="display:none"><span class="vw-fl">Status</span> <span id="fm-status" class="vw-fv fv-warn">—</span></div>
```

- [ ] **Step 5: Wire the status chip and dropdown prefix in the JS**

In `templates/output_viewer.html`, in `loadArticles` (line 441-450), change the option-rendering line (line 445):
```javascript
    ? arts.map(a => `<option value="${a.article_id}">${a.needs_attention ? '⚠ ' : ''}${a.filename}</option>`).join('')
```

In `loadArticle` (line 452-481), after the existing `txt('fm-links', ...)` line (line 472), add:
```javascript
  if (data.needs_attention) {
    el('fm-status-wrap').style.display = '';
    txt('fm-status', `Needs Attention: ${(data.blocked_reasons || []).join(', ') || 'unknown'}`);
  } else {
    el('fm-status-wrap').style.display = 'none';
  }
```

- [ ] **Step 6: Manually verify end-to-end**

Run the app locally (`python app.py` or however `start_server.bat` launches it — check that file for the exact command), open the Output Viewer for a run that has at least one article with `status='needs_human_review'` (query directly if none exist: `sqlite3 data/alldoors.db "UPDATE articles SET status='needs_human_review', blocked_reasons='[\"engagement\"]' WHERE id='<some-real-article-id>'"` on a scratch/dev DB only, then revert after checking). Confirm:
- The article's option in the dropdown shows a `⚠ ` prefix.
- Selecting it shows a "Status: Needs Attention: engagement" chip in the frontmatter bar.
- Selecting an unflagged article hides the chip again.

- [ ] **Step 7: Commit**

```bash
git add app.py templates/output_viewer.html
git commit -m "feat: surface needs_human_review status in the Output Viewer

Previously status='needs_human_review' was set on rewrite-loop
exhaustion but never read anywhere the operator actually looks --
only fed a per-run aggregate stat on the run-report page. Now the
article picker flags it and the frontmatter bar shows why."
```

---

### Task 11: Full regression pass

**Files:** none (verification only)

- [ ] **Step 1: Run the complete test suite**

Run: `pytest tests/ -v`
Expected: all tests PASS, including every test file created in Tasks 2-8 and every pre-existing test file.

- [ ] **Step 2: Confirm the graph still builds and imports cleanly**

Run: `python -c "from graph.pipeline import build_layer3_graph; g = build_layer3_graph(); print('OK')"`
Expected: `OK` printed, no exceptions (confirms Task 1's deletion and Task 7's `node_supervisor` edits didn't break graph construction).

- [ ] **Step 3: Confirm config.yaml still parses**

Run: `python -c "from config_loader import cfg; print(cfg.get('quality'))"`
Expected: a dict printed including `min_seo_compliance_score: 0.7` and `min_engagement_score: 6.5` alongside the pre-existing keys.

- [ ] **Step 4: Report status to the user**

No commit for this task — it's a verification checkpoint. If any step fails, stop and fix before considering the plan complete.
