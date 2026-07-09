# Review Companion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Run Review Companion" button to the existing Output Viewer that checks every claim in an article against the local KB and the live web, highlights the results inline on the existing rendered-preview pane (green/yellow/red), and lets the operator fix or confirm each flagged claim from a fixed docked sidebar — plus a capped (4) version-checkpoint system.

**Architecture:** Two new pure/standalone modules (`agents/claim_matcher.py` for locating a claim's literal text span, `agents/web_verifier.py` for SerpAPI + page-fetch + LLM judging) feed a new `POST /api/viewer/articles/{id}/review` endpoint in `app.py`, which combines their output with the existing KB claim status (`articles.flagged_claims`) into a single color per claim. Two new SQLite tables (`web_verifications`, `article_versions`) persist state. The frontend (`templates/output_viewer.html`) adds a toolbar button, a docked third-column sidebar, and highlight-overlay JS — no changes to the existing markdown editor / preview split.

**Tech Stack:** FastAPI + Jinja2 + vanilla JS (existing stack, no new frontend framework). Python stdlib `re`/`hashlib`/`difflib` + already-installed `httpx`, `google-search-results` (imported as `serpapi`). No new dependencies.

## Global Constraints

- No new Python dependencies — reuse `httpx` + regex HTML stripping (the exact pattern in `agents/competitor_spy.py::_fetch_competitor_content`), not `beautifulsoup4`.
- No changes to the pipeline graph, `agents/fact_verifier.py`, or claim extraction — this project only adds new on-demand, human-triggered code paths.
- New DB tables/columns via the existing inline try/except migration pattern in `db/sqlite_ops.py::init_db()` — never a separate Alembic-style migration tool.
- New app.py endpoints follow the existing local-import-inside-handler style (e.g. `from db.sqlite_ops import x` inside the function body, not at module top) — this is deliberate: it matches existing convention (see `viewer_article_content`, `fact_verifier.py`) and keeps the new code easy to monkeypatch in tests.
- Style/brand-voice checking is out of scope — do not touch `agents/brand_auditor.py`.
- Version cap is exactly 4 per article; hitting the cap on save returns `409` with the existing versions listed — never silently drops the oldest.
- Full design detail lives in `docs/superpowers/specs/2026-07-09-review-companion-design.md` — consult it for the "why" behind any of the above.

## Running Tests In This Repo — Read Before Any Test Step

**Never run bare `pytest tests/` or `pytest tests/ --ignore=<one file>`.** This repo mixes real pytest modules with ~30 legacy standalone scripts named `test_fix_*.py`, `test_phase*.py`, `test_local_kb_*.py`, etc. that call `sys.exit()` at module import time — pytest tries to collect every `test_*.py` file by default, and importing one of these crashes pytest itself with `INTERNALERROR` (not a normal test failure). Separately, `tests/test_auth.py` does `from conftest import ...` and only works if run with a different rootdir, so it also fails to collect from the repo root. Both are pre-existing conditions, not something this plan fixes.

**The baseline regression command** (verified before this plan's implementation started — 99 passed, 17 pre-existing failures unrelated to this feature, 3 skipped):

```bash
python -m pytest tests/test_admin.py tests/test_benchmark_judge.py tests/test_engagement_scorer.py tests/test_faq_architect_paa.py tests/test_focused_feature_flag.py tests/test_focused_graph.py tests/test_focused_orchestrator.py tests/test_focused_routes.py tests/test_focused_state.py tests/test_focused_ui.py tests/test_interlink.py tests/test_journey.py tests/test_layer3_queue_order.py tests/test_lead_writer_faq_survival.py tests/test_lead_writer_tldr_survival.py tests/test_meta_tagger_length_correction.py tests/test_outline_generator.py tests/test_output_viewer.py tests/test_report.py tests/test_research_prompt_generator.py tests/test_run_manager.py tests/test_seo_compliance_checks.py tests/test_seo_intel_density.py tests/test_supervisor_blocked_reasons.py tests/test_word_cap_with_faq.py -q
```

The 17 pre-existing failures are in `test_admin.py::test_queue_page_renders`, `test_focused_graph.py` (3 tests), `test_focused_orchestrator.py::test_run_focused_l2_raises_if_gate_not_approved`, `test_interlink.py` (5 tests), `test_research_prompt_generator.py` (4 tests), and `test_seo_intel_density.py` (3 tests) — none of these files are touched by this plan. **When any task's instructions say "run the full backend test suite," use this exact command and this exact baseline** — a task is only a regression if it changes this 99/17/3 split (fewer passes, or a failure in a file this plan *does* touch). When a task adds new test files (Tasks 1-3), append their paths to this command.

For any single task's own new/modified test file, just run that file directly (e.g. `pytest tests/test_claim_matcher.py -v`) — no need to invoke the baseline command for every step, only when a task's instructions explicitly ask for a fuller regression check.

---

### Task 1: `agents/claim_matcher.py` — markdown stripping + claim span location

**Files:**
- Create: `agents/claim_matcher.py`
- Test: `tests/test_claim_matcher.py`

**Interfaces:**
- Produces: `strip_markdown(md: str) -> str`, `strip_frontmatter(content_md: str) -> str`, `locate_claim_span(claim_text: str, body_md: str) -> str | None` — all pure functions, no I/O. `locate_claim_span` is consumed by the `/review` endpoint in Task 8.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_claim_matcher.py`:

```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.claim_matcher import strip_markdown, strip_frontmatter, locate_claim_span


def test_strip_markdown_removes_common_syntax():
    md = "## Heading\n\nThe **cost** is around $120,000 and see [this guide](https://example.com) for `details`."
    plain = strip_markdown(md)
    assert "**" not in plain
    assert "[" not in plain and "](" not in plain
    assert "`" not in plain
    assert "##" not in plain
    assert "cost" in plain
    assert "this guide" in plain


def test_locate_claim_span_finds_plain_sentence():
    body = "Granny flats can be built up to 90 square metres in most council areas without a full DA."
    claim = "can be built up to 90 square metres in most council areas without a full DA"
    matched = locate_claim_span(claim, body)
    assert matched == "can be built up to 90 square metres in most council areas without a full DA"


def test_locate_claim_span_returns_none_for_unmatchable_claim():
    body = "This article is about something completely unrelated to the claim below."
    claim = "the average rainfall in Antarctica exceeds two metres per year"
    assert locate_claim_span(claim, body) is None


def test_locate_claim_span_handles_comma_formatted_numbers():
    body = "The total build cost typically lands around 85,00,000 rupees for a standard flat."
    claim = "total build cost typically lands around 85,00,000 rupees"
    matched = locate_claim_span(claim, body)
    assert matched is not None
    assert "85,00,000" in matched


def test_locate_claim_span_rejects_span_crossing_markdown_syntax():
    body = "The cost is **$120,000** total for most builds."
    claim = "the cost is $120,000 total for most builds"
    assert locate_claim_span(claim, body) is None


def test_strip_frontmatter_removes_yaml_block():
    content = "---\ntitle: Test\nslug: /test\n---\n\n# Heading\n\nBody text."
    body = strip_frontmatter(content)
    assert "title:" not in body
    assert body.strip().startswith("# Heading")


def test_strip_frontmatter_leaves_content_unchanged_when_no_frontmatter():
    content = "# Heading\n\nBody text with no frontmatter block."
    assert strip_frontmatter(content) == content
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_claim_matcher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'agents.claim_matcher'` (or ImportError)

- [ ] **Step 3: Write the implementation**

Create `agents/claim_matcher.py`:

```python
"""
agents/claim_matcher.py

Locates a claim's exact text span inside an article body so the Review
Companion can highlight it inline and later replace it via a literal
find-and-replace. Never returns a paraphrase or character offsets — only
a substring guaranteed to exist verbatim in the raw markdown body, so the
same string can be found again in both the raw source (for a safe
find-and-replace) and the marked.js-rendered preview (for highlighting).
"""
import re

_MD_LINK   = re.compile(r'\[([^\]]+)\]\([^)]+\)')
_MD_HEADER = re.compile(r'^#{1,6}\s+', re.MULTILINE)
_MD_CODE   = re.compile(r'`([^`]+)`')
_MD_EMPH   = re.compile(r'(\*\*\*|\*\*|\*|___|__|_)(.+?)\1')
_FRONTMATTER = re.compile(r'^---\n.*?\n---\n', re.DOTALL)

# Letters as one token, or a number that may contain internal commas/decimals
# (Indian lakh/crore-style grouping and plain thousands separators both work).
_WORD = re.compile(r"[A-Za-z]+|\d[\d,]*(?:\.\d+)?")

MIN_OVERLAP_WORDS = 4
MIN_OVERLAP_RATIO = 0.5


def strip_frontmatter(content_md: str) -> str:
    """Remove the leading YAML frontmatter block, if present."""
    return _FRONTMATTER.sub('', content_md, count=1)


def strip_markdown(md: str) -> str:
    """Plain-text rendering of markdown, close to what marked.js displays."""
    text = _MD_LINK.sub(r'\1', md)
    text = _MD_HEADER.sub('', text)
    text = _MD_CODE.sub(r'\1', text)
    prev = None
    while prev != text:
        prev = text
        text = _MD_EMPH.sub(r'\2', text)
    return text


def _words_with_spans(text: str):
    return [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(text)]


def locate_claim_span(claim_text: str, body_md: str):
    """
    Find the best-matching contiguous substring of body_md whose words
    overlap claim_text's words, and return it verbatim. Returns None if no
    window clears the confidence threshold, or if the winning window isn't
    recoverable as a literal substring of body_md (e.g. it crossed markdown
    syntax like a **bold** marker) — in that case we refuse rather than
    guess, so callers can list it as unmatched instead of highlighting or
    replacing the wrong text.
    """
    claim_words = [w.lower() for w in _WORD.findall(claim_text)]
    if not claim_words:
        return None
    claim_word_set = set(claim_words)

    plain = strip_markdown(body_md)
    body_words = _words_with_spans(plain)
    if not body_words:
        return None

    window_len = max(3, min(len(claim_words), 40))
    if window_len > len(body_words):
        window_len = len(body_words)

    best_score = 0.0
    best_span = None

    for i in range(len(body_words) - window_len + 1):
        window = body_words[i:i + window_len]
        window_word_set = {w.lower() for w, _, _ in window}
        overlap = len(window_word_set & claim_word_set)
        if overlap < min(MIN_OVERLAP_WORDS, len(claim_words)):
            continue
        score = overlap / len(claim_words)
        if score > best_score:
            best_score = score
            best_span = (window[0][1], window[-1][2])

    if best_score < MIN_OVERLAP_RATIO or best_span is None:
        return None

    start, end = best_span
    matched = plain[start:end].strip(" \t\n*_#[]()`")
    if not matched or matched not in body_md:
        return None
    return matched
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_claim_matcher.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add agents/claim_matcher.py tests/test_claim_matcher.py
git commit -m "feat: add claim_matcher module for locating claim spans in article bodies"
```

---

### Task 2: `db/sqlite_ops.py` — new tables + claim/version CRUD helpers

**Files:**
- Modify: `db/sqlite_ops.py`

**Interfaces:**
- Consumes: nothing new (uses existing `db_conn()`, `_now()`, `_uuid()` helpers already in this file).
- Produces (consumed by Tasks 8–10):
  - `compute_claim_key(article_id: str, claim_text: str) -> str`
  - `upsert_web_verification(article_id, claim_text, status, source_url="", source_title="", matched_quote="", tenant_id="alldoors") -> None`
  - `get_web_verifications_for_article(article_id: str) -> dict` (keyed by `claim_text`)
  - `mark_claim_verified(article_id: str, claim_text: str, resolved_by: str = "human_viewer") -> None`
  - `is_claim_verified(article_id: str, claim_text: str) -> bool`
  - `MAX_ARTICLE_VERSIONS = 4`
  - `list_article_versions(article_id: str) -> list`
  - `save_article_version(article_id, content_md, version_label="", created_by="", tenant_id="alldoors") -> dict` (`{"ok": True, "id": ...}` or `{"ok": False, "versions": [...]}`)
  - `get_article_version(version_id: str) -> dict | None`
  - `delete_article_version(version_id: str) -> None`

- [ ] **Step 1: Add `import hashlib` to the top of `db/sqlite_ops.py`**

Find the existing import block (around line 14-20):
```python
import sqlite3
import json
import uuid
import os
```
Change to:
```python
import sqlite3
import json
import uuid
import os
import hashlib
```

- [ ] **Step 2: Add the two new tables to the migration section**

In `db/sqlite_ops.py`, find the F11 migration block (the one creating `fact_citations` with the comment `# F11 migration — add fact_citations table for traceability`, around line 250). Immediately after that block's two `try/except` statements (the `CREATE TABLE` and its index), insert:

```python
        # Review Companion migration — web_verifications + article_versions
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS web_verifications (
                    id            TEXT PRIMARY KEY,
                    article_id    TEXT NOT NULL,
                    claim_key     TEXT NOT NULL,
                    claim_text    TEXT,
                    status        TEXT,
                    source_url    TEXT,
                    source_title  TEXT,
                    matched_quote TEXT,
                    checked_at    TEXT,
                    tenant_id     TEXT NOT NULL DEFAULT 'alldoors',
                    UNIQUE(article_id, claim_key)
                )
            """)
        except Exception:
            pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_web_verifications_article "
                "ON web_verifications(article_id)"
            )
        except Exception:
            pass
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS article_versions (
                    id            TEXT PRIMARY KEY,
                    article_id    TEXT NOT NULL,
                    version_label TEXT,
                    content_md   TEXT NOT NULL,
                    created_at    TEXT,
                    created_by    TEXT,
                    tenant_id     TEXT NOT NULL DEFAULT 'alldoors'
                )
            """)
        except Exception:
            pass
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_article_versions_article "
                "ON article_versions(article_id)"
            )
        except Exception:
            pass
```

- [ ] **Step 3: Add the claim/version CRUD helpers**

At the end of `db/sqlite_ops.py` (after `get_articles_citing_fact`, before the `# ─── CACHE ───` section — search for `def cache_get`), insert:

```python
# ─── REVIEW COMPANION: WEB VERIFICATIONS ──────────────────────────────────

def compute_claim_key(article_id: str, claim_text: str) -> str:
    """Stable, one-way join key for a claim within an article."""
    raw = f"{article_id}:{claim_text}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def upsert_web_verification(article_id: str, claim_text: str, status: str,
                             source_url: str = "", source_title: str = "",
                             matched_quote: str = "", tenant_id: str = "alldoors") -> None:
    """Store the latest live-web verdict for a claim, overwriting any prior one."""
    claim_key = compute_claim_key(article_id, claim_text)
    with db_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM web_verifications WHERE article_id = ? AND claim_key = ?",
            (article_id, claim_key),
        ).fetchone()
        if existing:
            conn.execute("""
                UPDATE web_verifications
                SET claim_text=?, status=?, source_url=?, source_title=?, matched_quote=?, checked_at=?
                WHERE id=?
            """, (claim_text, status, source_url, source_title, matched_quote, _now(), existing[0]))
        else:
            conn.execute("""
                INSERT INTO web_verifications
                    (id, article_id, claim_key, claim_text, status,
                     source_url, source_title, matched_quote, checked_at, tenant_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (f"wv-{_uuid()}", article_id, claim_key, claim_text, status,
                  source_url, source_title, matched_quote, _now(), tenant_id))
        conn.commit()


def get_web_verifications_for_article(article_id: str) -> dict:
    """Return {claim_text: verification_row_dict} for the article's latest web checks."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM web_verifications WHERE article_id = ?", (article_id,)
        ).fetchall()
    return {r["claim_text"]: dict(r) for r in rows}


def mark_claim_verified(article_id: str, claim_text: str, resolved_by: str = "human_viewer") -> None:
    """
    Record a human 'this claim is fine as-is' decision. Reuses verification_queue
    (rather than a new table) so it's durable across future Review Companion
    runs — see the color rule in the Review Companion design spec.
    """
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM verification_queue WHERE article_id = ? AND claim_text = ?",
            (article_id, claim_text),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE verification_queue SET status='resolved', resolved_by=?, resolved_at=? WHERE id=?",
                (resolved_by, _now(), row[0]),
            )
        else:
            conn.execute("""
                INSERT INTO verification_queue
                    (id, article_id, claim_text, issue_type, status, resolved_by, resolved_at, created_at)
                VALUES (?, ?, ?, 'operator_confirmed', 'resolved', ?, ?, ?)
            """, (f"vq-{_uuid()}", article_id, claim_text, resolved_by, _now(), _now()))
        conn.commit()


def is_claim_verified(article_id: str, claim_text: str) -> bool:
    """True if a human has already confirmed this exact claim via mark_claim_verified()."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM verification_queue WHERE article_id = ? AND claim_text = ? AND status = 'resolved'",
            (article_id, claim_text),
        ).fetchone()
    return row is not None


# ─── REVIEW COMPANION: ARTICLE VERSIONS ───────────────────────────────────

MAX_ARTICLE_VERSIONS = 4


def list_article_versions(article_id: str) -> list:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, article_id, version_label, created_at, created_by "
            "FROM article_versions WHERE article_id = ? ORDER BY created_at ASC",
            (article_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_article_version(article_id: str, content_md: str, version_label: str = "",
                          created_by: str = "", tenant_id: str = "alldoors") -> dict:
    """
    Save a new checkpoint. Returns {"ok": True, "id": ...} on success, or
    {"ok": False, "versions": [...]} if already at MAX_ARTICLE_VERSIONS —
    caller must delete one before retrying.
    """
    existing = list_article_versions(article_id)
    if len(existing) >= MAX_ARTICLE_VERSIONS:
        return {"ok": False, "versions": existing}
    version_id = f"ver-{_uuid()}"
    label = version_label or f"v{len(existing) + 1}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO article_versions
                (id, article_id, version_label, content_md, created_at, created_by, tenant_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (version_id, article_id, label, content_md, _now(), created_by, tenant_id))
        conn.commit()
    return {"ok": True, "id": version_id}


def get_article_version(version_id: str):
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM article_versions WHERE id = ?", (version_id,)
        ).fetchone()
    return dict(row) if row else None


def delete_article_version(version_id: str) -> None:
    with db_conn() as conn:
        conn.execute("DELETE FROM article_versions WHERE id = ?", (version_id,))
        conn.commit()
```

- [ ] **Step 4: Write the failing tests**

Create `tests/test_review_companion_db.py`:

```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import (
    init_db, db_conn, create_cluster, create_article,
    compute_claim_key, upsert_web_verification, get_web_verifications_for_article,
    mark_claim_verified, is_claim_verified,
    MAX_ARTICLE_VERSIONS, list_article_versions, save_article_version,
    get_article_version, delete_article_version,
)

init_db()


def _make_test_article():
    cluster_id = create_cluster("Review Companion Test Cluster", "test-seed", tenant_id="alldoors")
    article_id = create_article(
        title="Test Article", slug=f"rc-test-{compute_claim_key(cluster_id, 'seed')}",
        cluster_id=cluster_id, article_type="spoke",
    )
    return article_id


def _cleanup(article_id):
    with db_conn() as conn:
        conn.execute("DELETE FROM web_verifications WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM article_versions WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM verification_queue WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        conn.commit()


def test_compute_claim_key_is_stable_and_article_scoped():
    k1 = compute_claim_key("art-1", "some claim")
    k2 = compute_claim_key("art-1", "some claim")
    k3 = compute_claim_key("art-2", "some claim")
    assert k1 == k2
    assert k1 != k3


def test_upsert_web_verification_inserts_then_updates():
    article_id = _make_test_article()
    try:
        upsert_web_verification(article_id, "claim A", "unclear", source_url="")
        rows = get_web_verifications_for_article(article_id)
        assert rows["claim A"]["status"] == "unclear"

        upsert_web_verification(article_id, "claim A", "confirmed",
                                 source_url="https://example.com", source_title="Example")
        rows = get_web_verifications_for_article(article_id)
        assert rows["claim A"]["status"] == "confirmed"
        assert rows["claim A"]["source_url"] == "https://example.com"

        with db_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM web_verifications WHERE article_id = ? AND claim_text = ?",
                (article_id, "claim A"),
            ).fetchone()[0]
        assert count == 1  # updated in place, not duplicated
    finally:
        _cleanup(article_id)


def test_mark_claim_verified_is_durable():
    article_id = _make_test_article()
    try:
        assert is_claim_verified(article_id, "claim B") is False
        mark_claim_verified(article_id, "claim B", resolved_by="tester")
        assert is_claim_verified(article_id, "claim B") is True
    finally:
        _cleanup(article_id)


def test_mark_claim_verified_works_for_a_claim_never_queued_before():
    """A claim that was never flagged by the KB pass (e.g. yellow only from an
    unclear web verdict) has no pre-existing verification_queue row."""
    article_id = _make_test_article()
    try:
        with db_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM verification_queue WHERE article_id = ?", (article_id,)
            ).fetchone()[0]
        assert count == 0
        mark_claim_verified(article_id, "never queued claim")
        assert is_claim_verified(article_id, "never queued claim") is True
    finally:
        _cleanup(article_id)


def test_save_article_version_caps_at_four():
    article_id = _make_test_article()
    try:
        for i in range(MAX_ARTICLE_VERSIONS):
            result = save_article_version(article_id, f"content v{i}", version_label=f"v{i}")
            assert result["ok"] is True

        blocked = save_article_version(article_id, "content v5", version_label="v5")
        assert blocked["ok"] is False
        assert len(blocked["versions"]) == MAX_ARTICLE_VERSIONS
    finally:
        _cleanup(article_id)


def test_get_and_delete_article_version():
    article_id = _make_test_article()
    try:
        result = save_article_version(article_id, "some content", version_label="v1")
        version = get_article_version(result["id"])
        assert version["content_md"] == "some content"

        delete_article_version(result["id"])
        assert get_article_version(result["id"]) is None
    finally:
        _cleanup(article_id)
```

- [ ] **Step 5: Run tests to verify they fail, then pass**

Run: `python -m pytest tests/test_review_companion_db.py -v`
Expected first run: FAIL with `ImportError` (functions don't exist yet) if Step 1-3 were skipped; since they're already written above, this should now PASS (6 tests). If any test fails, check that `init_db()` actually ran the new migration blocks (delete `data/alldoors.db-wal`/`-shm` stale files is not needed — `init_db()` is idempotent and additive).

- [ ] **Step 6: Commit**

```bash
git add db/sqlite_ops.py tests/test_review_companion_db.py
git commit -m "feat: add web_verifications + article_versions tables and CRUD helpers"
```

---

### Task 3: `agents/web_verifier.py` — SerpAPI search + page fetch + LLM judge

**Files:**
- Create: `agents/web_verifier.py`
- Create: `prompts/web_verifier_judge.md`
- Create: `prompts/correction_writer.md`
- Test: `tests/test_web_verifier.py`

**Interfaces:**
- Consumes: `config_loader.get_serpapi_key(tenant_id)`, `llm.call_llm_json(prompt, system=, model_role=, max_tokens=, cache_namespace=) -> {"parsed": dict, ...}` (both already exist).
- Produces (consumed by Task 8):
  - `verify_claims_on_web(claim_texts: list, tenant_id: str = "alldoors") -> list` — one dict per input claim, same order: `{"claim_text", "status": "confirmed"|"contradicted"|"unclear", "source_url", "source_title", "matched_quote"}`
  - `generate_correction(claim_text: str, matched_text: str, source_quote: str) -> str`

- [ ] **Step 1: Write the prompt files**

Create `prompts/web_verifier_judge.md`:

```markdown
You are a fact checker verifying ONE claim from an article against web search results. Use ONLY the sources given below — do not use your training knowledge to confirm or refute anything.

Classify the claim as:
- "confirmed": at least one source directly supports the claim's specific numbers/facts
- "contradicted": at least one source directly conflicts with the claim's specific numbers/facts (an actual disagreement, not just a different topic)
- "unclear": no source clearly confirms or contradicts the claim, or no sources were available

Rules:
- Do not mark "confirmed" just because the topic matches — the specific number, date, or assertion must actually be supported.
- Pick the single most relevant source and quote from it — don't average or blend multiple sources.

Return ONLY JSON:
{
  "status": "confirmed|contradicted|unclear",
  "source_index": 0,
  "matched_quote": "a short verbatim quote from that source supporting your classification"
}
"source_index" is the 0-based SOURCE number from the input, or null if status is "unclear" with no usable source.
```

Create `prompts/correction_writer.md`:

```markdown
You rewrite a single flagged phrase from an article so it matches a correct source quote, using as few changes as possible so it can be dropped back into the original sentence without breaking its grammar.

Rules:
- Keep the same grammatical role (if the flagged phrase was a noun phrase, keep it a noun phrase).
- Use the source quote's numbers/facts, not the original flagged phrase's.
- Do not add hedging language ("approximately", "it is reported that") unless the source quote itself uses it.
- Keep it roughly the same length as the flagged phrase — this is a phrase-level fix, not a full sentence rewrite.

Return ONLY JSON:
{"corrected_text": "the rewritten phrase"}
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_web_verifier.py`:

```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch
from agents.web_verifier import verify_claims_on_web, generate_correction


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_confirmed(mock_search, mock_fetch, mock_llm):
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "snippet text"}]
    mock_fetch.return_value = "Full page text confirming the claim in detail."
    mock_llm.return_value = {"parsed": {"status": "confirmed", "source_index": 0, "matched_quote": "confirming the claim"}}

    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")

    assert len(result) == 1
    assert result[0]["claim_text"] == "some claim"
    assert result[0]["status"] == "confirmed"
    assert result[0]["source_url"] == "https://example.com/a"
    assert result[0]["matched_quote"] == "confirming the claim"


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_falls_back_to_snippet_when_fetch_fails(mock_search, mock_fetch, mock_llm):
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "the actual snippet"}]
    mock_fetch.return_value = ""  # every fetch failed
    mock_llm.return_value = {"parsed": {"status": "unclear", "source_index": None, "matched_quote": ""}}

    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")

    assert result[0]["status"] == "unclear"
    call_args = mock_llm.call_args
    assert "the actual snippet" in call_args[0][0]


@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_returns_unclear_with_no_search_results(mock_search):
    mock_search.return_value = []
    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")
    assert result[0]["status"] == "unclear"
    assert result[0]["source_url"] == ""


def test_verify_claims_on_web_preserves_input_order_and_count():
    with patch("agents.web_verifier._search_web_for_claim", return_value=[]):
        result = verify_claims_on_web(["claim one", "claim two", "claim three"])
    assert [r["claim_text"] for r in result] == ["claim one", "claim two", "claim three"]


@patch("agents.web_verifier.call_llm_json")
def test_generate_correction_returns_corrected_text(mock_llm):
    mock_llm.return_value = {"parsed": {"corrected_text": "60 square metres under complying development"}}
    result = generate_correction("claim", "90 square metres", "60 square metres per the source")
    assert result == "60 square metres under complying development"


def test_generate_correction_returns_empty_without_source_quote():
    assert generate_correction("claim", "matched", "") == ""
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_web_verifier.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'agents.web_verifier'`

- [ ] **Step 4: Write the implementation**

Create `agents/web_verifier.py`:

```python
"""
agents/web_verifier.py

On-demand live-web fact verification for the Output Viewer's Review
Companion. Not a pipeline AgentBase stage — this is only ever invoked by a
human clicking "Run Review Companion" in the viewer, never during a
pipeline run. Always runs fresh (no cache short-circuit on the search or
fetch steps) so results reflect the current state of the web every time.
"""
import re
from config_loader import get_serpapi_key
from llm import call_llm_json

_MAX_RESULTS_PER_CLAIM = 3
_FETCH_TIMEOUT_SECONDS = 5
_FETCH_TEXT_TRUNCATE = 2000


def _search_web_for_claim(claim_text: str, tenant_id: str) -> list:
    """SerpAPI organic results for a claim. Returns [] on any failure."""
    try:
        from serpapi import GoogleSearch
        api_key = get_serpapi_key(tenant_id)
        params = {
            "q": claim_text,
            "api_key": api_key,
            "engine": "google",
            "num": 10,
            "gl": "in",
            "hl": "en",
        }
        result = GoogleSearch(params).get_dict()
        if result.get("error"):
            return []
        return (result.get("organic_results") or [])[:_MAX_RESULTS_PER_CLAIM]
    except Exception as e:
        print(f"  [web_verifier] search failed for {claim_text[:60]!r}: {e}")
        return []


def _fetch_page_text(url: str) -> str:
    """
    Fetch a URL and strip it to plain text. Same httpx + regex approach as
    agents/competitor_spy.py::_fetch_competitor_content — no BeautifulSoup
    dependency. Returns "" on any failure.
    """
    try:
        import httpx
        headers = {"User-Agent": "Mozilla/5.0 (compatible; review-companion-bot/1.0)"}
        resp = httpx.get(url, timeout=_FETCH_TIMEOUT_SECONDS, headers=headers, follow_redirects=True)
        if resp.status_code != 200:
            return ""
        html = resp.text
        html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:_FETCH_TEXT_TRUNCATE]
    except Exception as e:
        print(f"  [web_verifier] fetch failed for {url[:60]}: {e}")
        return ""


def _judge_claim(claim_text: str, evidence: list, judge_system: str) -> dict:
    """
    evidence: list of {"url", "title", "text"} — page text if fetched, else
    the SerpAPI snippet. One LLM call. Returns
    {"status", "source_index", "matched_quote"}.
    """
    if not evidence:
        return {"status": "unclear", "source_index": None, "matched_quote": ""}

    blocks = "\n\n".join(
        f"SOURCE {i}: {e['title']} ({e['url']})\n{e['text'][:_FETCH_TEXT_TRUNCATE]}"
        for i, e in enumerate(evidence)
    )
    prompt = f"CLAIM: {claim_text}\n\n{blocks}"
    result = call_llm_json(
        prompt, system=judge_system, model_role="bulk", max_tokens=500,
        cache_namespace=f"web_verify:{claim_text[:40]}",
    )
    parsed = result.get("parsed", {}) or {}
    return {
        "status": parsed.get("status", "unclear"),
        "source_index": parsed.get("source_index"),
        "matched_quote": parsed.get("matched_quote", ""),
    }


def verify_claims_on_web(claim_texts: list, tenant_id: str = "alldoors") -> list:
    """
    For each claim in claim_texts, search the web, fetch the top results,
    and have an LLM judge the claim against that evidence.

    Returns one dict per input claim (same order):
        {"claim_text", "status": "confirmed"|"contradicted"|"unclear",
         "source_url", "source_title", "matched_quote"}
    """
    try:
        judge_system = open("prompts/web_verifier_judge.md", encoding="utf-8").read()
    except FileNotFoundError:
        judge_system = (
            'Judge the claim against the sources only, not training knowledge. '
            'Return ONLY JSON: {"status": "confirmed|contradicted|unclear", '
            '"source_index": 0, "matched_quote": ""}'
        )

    out = []
    for claim_text in claim_texts:
        results = _search_web_for_claim(claim_text, tenant_id)
        evidence = []
        for r in results:
            url = r.get("link", "")
            title = r.get("title", "")
            text = _fetch_page_text(url) if url else ""
            if not text:
                text = r.get("snippet", "")
            if text:
                evidence.append({"url": url, "title": title, "text": text})

        verdict = _judge_claim(claim_text, evidence, judge_system)
        idx = verdict.get("source_index")
        source = evidence[idx] if isinstance(idx, int) and 0 <= idx < len(evidence) else None

        out.append({
            "claim_text": claim_text,
            "status": verdict.get("status", "unclear"),
            "source_url": source["url"] if source else "",
            "source_title": source["title"] if source else "",
            "matched_quote": verdict.get("matched_quote", ""),
        })
    return out


def generate_correction(claim_text: str, matched_text: str, source_quote: str) -> str:
    """
    Rewrite matched_text using source_quote's facts, sized to drop back into
    the original sentence. Returns "" if no source quote is available or the
    LLM call fails to give anything usable.
    """
    if not source_quote:
        return ""
    try:
        writer_system = open("prompts/correction_writer.md", encoding="utf-8").read()
    except FileNotFoundError:
        writer_system = (
            "Rewrite the flagged phrase using only the source quote's facts. "
            'Return ONLY JSON: {"corrected_text": "..."}'
        )
    prompt = (
        f"CLAIM: {claim_text}\n"
        f"FLAGGED PHRASE: {matched_text}\n"
        f"SOURCE QUOTE: {source_quote}"
    )
    result = call_llm_json(
        prompt, system=writer_system, model_role="bulk", max_tokens=300,
        cache_namespace=f"correction:{matched_text[:40]}",
    )
    parsed = result.get("parsed", {}) or {}
    return parsed.get("corrected_text", "") or ""
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_web_verifier.py -v`
Expected: PASS (6 tests)

- [ ] **Step 6: Commit**

```bash
git add agents/web_verifier.py prompts/web_verifier_judge.md prompts/correction_writer.md tests/test_web_verifier.py
git commit -m "feat: add web_verifier module for live-web claim checking"
```

---

### Task 4: `app.py` — refactor save path into shared helpers

Before adding the `/correct` endpoint (Task 6), factor the existing save logic out of `viewer_save_article` so both the manual Save button and Review Companion corrections share one disk-vs-DB write path, and add a matching read helper.

**Files:**
- Modify: `app.py:2731-2796` (the existing `viewer_save_article` endpoint)

**Interfaces:**
- Produces (consumed by Tasks 6, 7):
  - `_write_article_content(article_id: str, content: str) -> dict` — returns `{"success": True, "saved_to": "db"|"file", ...}`, raises `HTTPException(404)` if article not found.
  - `_read_current_article_content(article_id: str) -> str` — same disk-vs-DB precedence as `viewer_article_content`, raises `HTTPException(404)` if article not found.

- [ ] **Step 1: Add the two helper functions**

In `app.py`, immediately before the `@app.post("/api/viewer/articles/{article_id}/save")` line (around line 2731), insert:

```python
def _write_article_content(article_id: str, content: str) -> dict:
    """Shared disk-or-DB write path used by manual Save and Review Companion corrections."""
    with db_conn() as conn:
        cur = conn.execute("SELECT slug FROM articles WHERE id = ?", (article_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Article not found")
        slug = row[0] or ""

    file_path = None
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute("SELECT file_path FROM articles WHERE slug = ?", (slug,))
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                file_path = le_row[0]
        except Exception:
            pass

    if not file_path:
        wc = len(content.split())
        with db_conn() as conn:
            conn.execute(
                "UPDATE articles SET content_md=?, word_count=?, updated_at=datetime('now') WHERE id=?",
                (content, wc, article_id),
            )
            conn.commit()
        return {"success": True, "saved_to": "db"}

    fp = Path(file_path)
    if not fp.exists():
        wc = len(content.split())
        with db_conn() as conn:
            conn.execute(
                "UPDATE articles SET content_md=?, word_count=?, updated_at=datetime('now') WHERE id=?",
                (content, wc, article_id),
            )
            conn.commit()
        return {"success": True, "saved_to": "db", "note": "file missing on disk"}

    bak = fp.with_suffix(".md.bak")
    if not bak.exists():
        bak.write_text(fp.read_text(encoding="utf-8"), encoding="utf-8")
    fp.write_text(content, encoding="utf-8")
    return {"success": True, "saved_to": "file", "file_path": str(fp)}


def _read_current_article_content(article_id: str) -> str:
    """Same disk-vs-DB precedence as viewer_article_content, but content only."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT slug, content_md FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Article not found")
    slug, content_md = row[0] or "", row[1] or ""
    if slug and _LINK_ENGINE_DB.exists():
        try:
            le = _le_conn()
            cur = le.execute("SELECT file_path FROM articles WHERE slug = ?", (slug,))
            le_row = cur.fetchone()
            le.close()
            if le_row and le_row[0]:
                fp = Path(le_row[0])
                if fp.exists():
                    return fp.read_text(encoding="utf-8")
        except Exception:
            pass
    return content_md


```

- [ ] **Step 2: Rewrite `viewer_save_article` to use the new helper**

Find the existing `viewer_save_article` function body (from `async def viewer_save_article(` through its final `return JSONResponse(...)`, currently lines ~2732-2796). Replace the whole function with:

```python
@app.post("/api/viewer/articles/{article_id}/save")
async def viewer_save_article(
    article_id: str, request: Request, user=Depends(require_user)
):
    from starlette.requests import ClientDisconnect as _ClientDisconnect
    try:
        body = await request.json()
    except _ClientDisconnect:
        return JSONResponse({"ok": False, "error": "client_disconnected"}, status_code=499)
    content = body.get("content", "")
    result = _write_article_content(article_id, content)
    return JSONResponse(result)
```

- [ ] **Step 3: Run the existing test suite to confirm nothing broke**

Run `tests/test_output_viewer.py` (it covers the save endpoint you just refactored) plus the project's baseline regression command — see "Running Tests In This Repo" near the top of this plan for why a bare `pytest tests/` is unsafe here:

```bash
python -m pytest tests/test_output_viewer.py -v
```

Expected: all PASS (this file has no pre-existing failures) — this step is a pure refactor with no behavior change, so nothing here should differ from before your edit.

- [ ] **Step 4: Manual smoke check**

Run: `python -c "import app"` — Expected: no import errors (confirms no syntax mistakes in the refactor).

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "refactor: extract _write_article_content/_read_current_article_content from viewer_save_article"
```

---

### Task 5: `app.py` — `POST /api/viewer/articles/{id}/review` endpoint

**Files:**
- Modify: `app.py` (add new endpoint after `viewer_resolve_verification`, before `if __name__ == "__main__":`)
- Test: `tests/test_review_companion_api.py`

**Interfaces:**
- Consumes: `agents.claim_matcher.locate_claim_span`, `agents.claim_matcher.strip_frontmatter`, `agents.web_verifier.verify_claims_on_web`, `agents.web_verifier.generate_correction`, `db.sqlite_ops.compute_claim_key`, `db.sqlite_ops.upsert_web_verification`, `db.sqlite_ops.is_claim_verified` (all from Tasks 1-3).
- Produces: `POST /api/viewer/articles/{article_id}/review` — JSON contract exactly as documented in the design spec's "API Endpoints" section.

- [ ] **Step 1: Write the endpoint**

In `app.py`, immediately before `@app.post("/api/viewer/verification/{item_id}/resolve")` (or immediately after it, before `if __name__ == "__main__":` — either position is fine since there's no ordering dependency), insert:

```python
@app.post("/api/viewer/articles/{article_id}/review")
async def viewer_run_review(article_id: str, request: Request, user=Depends(require_user)):
    """Run the Review Companion: KB status + fresh live-web check for every claim."""
    from db.sqlite_ops import (
        compute_claim_key, upsert_web_verification, is_claim_verified,
    )
    from agents.claim_matcher import locate_claim_span, strip_frontmatter
    from agents.web_verifier import verify_claims_on_web, generate_correction

    with db_conn() as conn:
        row = conn.execute(
            "SELECT content_md, flagged_claims FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Article not found")
    content_md, flagged_json = row[0] or "", row[1] or "[]"

    try:
        flagged = json.loads(flagged_json)
    except Exception:
        flagged = []

    if not flagged:
        return JSONResponse({
            "claims": [], "unmatched_count": 0,
            "summary": {"verified": 0, "needs_check": 0, "flagged": 0},
        })

    tenant_id = getattr(request.state, "tenant_id", "alldoors")
    body_md = strip_frontmatter(content_md)

    claim_texts = [c.get("claim_text", "") for c in flagged if c.get("claim_text")]
    web_results = verify_claims_on_web(claim_texts, tenant_id=tenant_id)
    web_by_text = {r["claim_text"]: r for r in web_results}

    for r in web_results:
        upsert_web_verification(
            article_id, r["claim_text"], r["status"],
            source_url=r.get("source_url", ""), source_title=r.get("source_title", ""),
            matched_quote=r.get("matched_quote", ""), tenant_id=tenant_id,
        )

    out_claims = []
    unmatched = 0
    counts = {"verified": 0, "needs_check": 0, "flagged": 0}

    for c in flagged:
        claim_text = c.get("claim_text", "")
        if not claim_text:
            continue
        kb_status = c.get("status", "unsourced")
        web = web_by_text.get(claim_text, {})
        web_status = web.get("status", "unclear")

        if is_claim_verified(article_id, claim_text):
            color = "green"
        elif kb_status == "conflicting" or web_status == "contradicted":
            color = "red"
        elif kb_status == "unsourced" or web_status == "unclear":
            color = "yellow"
        else:
            color = "green"

        counts["flagged" if color == "red" else "needs_check" if color == "yellow" else "verified"] += 1

        matched_text = locate_claim_span(claim_text, body_md)
        if not matched_text:
            unmatched += 1

        source_quote = web.get("matched_quote") or c.get("kb_fact_text") or ""
        suggested_correction = ""
        if color in ("red", "yellow") and matched_text and source_quote:
            suggested_correction = generate_correction(claim_text, matched_text, source_quote)

        out_claims.append({
            "claim_key": compute_claim_key(article_id, claim_text),
            "claim_text": claim_text,
            "matched_text": matched_text,
            "kb_status": kb_status,
            "web_status": web_status,
            "color": color,
            "source_url": web.get("source_url", ""),
            "source_title": web.get("source_title", ""),
            "matched_quote": source_quote,
            "suggested_correction": suggested_correction,
        })

    return JSONResponse({
        "claims": out_claims,
        "unmatched_count": unmatched,
        "summary": counts,
    })
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_review_companion_api.py`:

```python
import json
from unittest.mock import patch


def _seed_article_with_claims(monkeypatch, flagged_claims, content_md="Body text here."):
    """
    Patches db_conn so the /review endpoint sees a fixed article row without
    touching the real database.
    """
    import app as app_module

    class _FakeCursor:
        def __init__(self, row):
            self._row = row
        def fetchone(self):
            return self._row

    class _FakeConn:
        def execute(self, sql, params=None):
            if "flagged_claims" in sql:
                return _FakeCursor((content_md, json.dumps(flagged_claims)))
            return _FakeCursor(None)
        def commit(self):
            pass

    class _FakeCtx:
        def __enter__(self):
            return _FakeConn()
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(app_module, "db_conn", lambda: _FakeCtx())


def test_review_endpoint_returns_empty_for_article_with_no_claims(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [])
    r = admin_client.post("/api/viewer/articles/fake-id/review")
    assert r.status_code == 200
    data = r.json()
    assert data["claims"] == []
    assert data["summary"] == {"verified": 0, "needs_check": 0, "flagged": 0}


def test_review_endpoint_colors_conflicting_claim_red(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "conflicting", "kb_fact_text": "the price is 60 lakhs"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "unclear", "source_url": "", "source_title": "", "matched_quote": ""},
    ]), patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=False), \
         patch("agents.web_verifier.generate_correction", return_value="the price is 60 lakhs"):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    data = r.json()
    assert len(data["claims"]) == 1
    assert data["claims"][0]["color"] == "red"
    assert data["claims"][0]["suggested_correction"] == "the price is 60 lakhs"
    assert data["summary"]["flagged"] == 1


def test_review_endpoint_forces_green_for_operator_verified_claim(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "conflicting"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "contradicted", "source_url": "", "source_title": "", "matched_quote": ""},
    ]), patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=True):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.json()["claims"][0]["color"] == "green"
```

- [ ] **Step 3: Run tests to verify they fail, then pass**

Run: `python -m pytest tests/test_review_companion_api.py -v`

If `test_review_endpoint_returns_empty_for_article_with_no_claims` fails with a 404 or 500 before the endpoint exists, that confirms the "fail" state. After Step 1's code is in place, run again.
Expected: PASS (3 tests)

If a test fails because `db_conn` is used as a context manager differently than the fake above expects, check the exact SQL string your endpoint uses — the fake's `if "flagged_claims" in sql` check must match a substring of the real query.

- [ ] **Step 4: Commit**

```bash
git add app.py tests/test_review_companion_api.py
git commit -m "feat: add POST /api/viewer/articles/{id}/review endpoint"
```

---

### Task 6: `app.py` — verify + correct endpoints

**Files:**
- Modify: `app.py` (add two endpoints near the `/review` endpoint from Task 5)
- Modify: `tests/test_review_companion_api.py`

**Interfaces:**
- Consumes: `_write_article_content`/`_read_current_article_content` (Task 4), `db.sqlite_ops.compute_claim_key`, `db.sqlite_ops.mark_claim_verified` (Task 2).
- Produces: `POST /api/viewer/articles/{id}/claims/{claim_key}/verify`, `POST /api/viewer/articles/{id}/claims/{claim_key}/correct`.

- [ ] **Step 1: Write the two endpoints**

In `app.py`, immediately after the `viewer_run_review` function from Task 5, insert:

```python
@app.post("/api/viewer/articles/{article_id}/claims/{claim_key}/verify")
async def viewer_verify_claim(article_id: str, claim_key: str, request: Request, user=Depends(require_user)):
    """Operator confirms a flagged claim is fine as-is — no text change."""
    from db.sqlite_ops import compute_claim_key, mark_claim_verified
    try:
        body = await request.json()
    except Exception:
        body = {}
    claim_text = body.get("claim_text", "")
    if not claim_text or compute_claim_key(article_id, claim_text) != claim_key:
        raise HTTPException(status_code=400, detail="claim_text does not match claim_key")
    mark_claim_verified(article_id, claim_text, resolved_by=user.get("username", "human_viewer"))
    return JSONResponse({"success": True})


@app.post("/api/viewer/articles/{article_id}/claims/{claim_key}/correct")
async def viewer_correct_claim(article_id: str, claim_key: str, request: Request, user=Depends(require_user)):
    """Rewrite a claim's matched span in place, verifying nothing drifted since /review."""
    from db.sqlite_ops import compute_claim_key
    try:
        body = await request.json()
    except Exception:
        body = {}
    claim_text     = body.get("claim_text", "")
    matched_text   = body.get("matched_text", "")
    corrected_text = body.get("corrected_text", "")
    if not claim_text or compute_claim_key(article_id, claim_text) != claim_key:
        raise HTTPException(status_code=400, detail="claim_text does not match claim_key")
    if not matched_text or not corrected_text:
        raise HTTPException(status_code=400, detail="matched_text and corrected_text are required")

    current_content = _read_current_article_content(article_id)
    if current_content.count(matched_text) != 1:
        raise HTTPException(
            status_code=409,
            detail="Article changed since last review — re-run Review Companion",
        )

    new_content = current_content.replace(matched_text, corrected_text, 1)
    _write_article_content(article_id, new_content)
    return JSONResponse({"success": True, "content": new_content})
```

- [ ] **Step 2: Add failing tests**

Append to `tests/test_review_companion_api.py`:

```python
def test_verify_endpoint_rejects_mismatched_claim_key(admin_client):
    r = admin_client.post(
        "/api/viewer/articles/fake-id/claims/wrong-key/verify",
        json={"claim_text": "some claim"},
    )
    assert r.status_code == 400


def test_verify_endpoint_marks_claim_verified(admin_client):
    from db.sqlite_ops import compute_claim_key
    with patch("db.sqlite_ops.mark_claim_verified") as mock_mark:
        key = compute_claim_key("fake-id", "some claim")
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/verify",
            json={"claim_text": "some claim"},
        )
    assert r.status_code == 200
    assert mock_mark.called


def test_correct_endpoint_returns_409_when_matched_text_not_found(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    with patch.object(app_module, "_read_current_article_content", return_value="totally different body text"):
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 409


def test_correct_endpoint_returns_409_when_matched_text_appears_twice(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    body = "The price is 90 lakhs here and again 90 lakhs elsewhere."
    with patch.object(app_module, "_read_current_article_content", return_value=body):
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 409


def test_correct_endpoint_replaces_matched_text_once(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    body = "The price is 90 lakhs for this flat."
    with patch.object(app_module, "_read_current_article_content", return_value=body), \
         patch.object(app_module, "_write_article_content") as mock_write:
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 200
    assert r.json()["content"] == "The price is 60 lakhs for this flat."
    mock_write.assert_called_once_with("fake-id", "The price is 60 lakhs for this flat.")
```

- [ ] **Step 3: Run tests to verify they fail, then pass**

Run: `python -m pytest tests/test_review_companion_api.py -v`
Expected: PASS (8 tests total in this file)

- [ ] **Step 4: Commit**

```bash
git add app.py tests/test_review_companion_api.py
git commit -m "feat: add claim verify/correct endpoints for Review Companion"
```

---

### Task 7: `app.py` — version checkpoint endpoints

**Files:**
- Modify: `app.py` (add five endpoints)
- Modify: `tests/test_review_companion_api.py`

**Interfaces:**
- Consumes: `db.sqlite_ops.list_article_versions`, `save_article_version`, `get_article_version`, `delete_article_version` (Task 2), `_read_current_article_content`/`_write_article_content` (Task 4).
- Produces: `GET .../versions`, `POST .../versions`, `POST .../versions/{id}/restore`, `GET .../versions/{id}/diff`, `DELETE .../versions/{id}`.

- [ ] **Step 1: Write the five endpoints**

In `app.py`, immediately after the `viewer_correct_claim` function from Task 6, insert:

```python
@app.get("/api/viewer/articles/{article_id}/versions")
async def viewer_list_versions(article_id: str, user=Depends(require_user)):
    from db.sqlite_ops import list_article_versions
    return JSONResponse({"versions": list_article_versions(article_id)})


@app.post("/api/viewer/articles/{article_id}/versions")
async def viewer_save_version(article_id: str, request: Request, user=Depends(require_user)):
    from db.sqlite_ops import save_article_version
    try:
        body = await request.json()
    except Exception:
        body = {}
    label = body.get("label", "")
    content = _read_current_article_content(article_id)
    result = save_article_version(
        article_id, content, version_label=label,
        created_by=user.get("username", ""),
        tenant_id=getattr(request.state, "tenant_id", "alldoors"),
    )
    if not result["ok"]:
        return JSONResponse({"versions": result["versions"]}, status_code=409)
    return JSONResponse({"success": True, "id": result["id"]})


@app.post("/api/viewer/articles/{article_id}/versions/{version_id}/restore")
async def viewer_restore_version(article_id: str, version_id: str, user=Depends(require_user)):
    from db.sqlite_ops import get_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    _write_article_content(article_id, version["content_md"])
    return JSONResponse({"success": True, "content": version["content_md"]})


@app.get("/api/viewer/articles/{article_id}/versions/{version_id}/diff")
async def viewer_version_diff(article_id: str, version_id: str, user=Depends(require_user)):
    import difflib
    from db.sqlite_ops import get_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    current = _read_current_article_content(article_id)
    diff_lines = difflib.unified_diff(
        version["content_md"].splitlines(keepends=True),
        current.splitlines(keepends=True),
        fromfile=version.get("version_label") or version_id,
        tofile="current",
    )
    return JSONResponse({"diff": "".join(diff_lines)})


@app.delete("/api/viewer/articles/{article_id}/versions/{version_id}")
async def viewer_delete_version(article_id: str, version_id: str, user=Depends(require_user)):
    from db.sqlite_ops import get_article_version, delete_article_version
    version = get_article_version(version_id)
    if not version or version["article_id"] != article_id:
        raise HTTPException(status_code=404, detail="Version not found")
    delete_article_version(version_id)
    return JSONResponse({"success": True})
```

- [ ] **Step 2: Write failing tests**

Append to `tests/test_review_companion_api.py`:

```python
def test_save_version_returns_409_when_capped(admin_client):
    import app as app_module
    with patch.object(app_module, "_read_current_article_content", return_value="content"), \
         patch("db.sqlite_ops.save_article_version", return_value={"ok": False, "versions": [{"id": "v1"}] * 4}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions", json={"label": "v5"})
    assert r.status_code == 409
    assert len(r.json()["versions"]) == 4


def test_save_version_succeeds_under_cap(admin_client):
    import app as app_module
    with patch.object(app_module, "_read_current_article_content", return_value="content"), \
         patch("db.sqlite_ops.save_article_version", return_value={"ok": True, "id": "ver-abc"}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions", json={"label": "v1"})
    assert r.status_code == 200
    assert r.json()["id"] == "ver-abc"


def test_restore_version_404_for_wrong_article(admin_client):
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "other-article", "content_md": "x"}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions/ver-abc/restore")
    assert r.status_code == 404


def test_restore_version_writes_content(admin_client):
    import app as app_module
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "fake-id", "content_md": "restored body"}), \
         patch.object(app_module, "_write_article_content") as mock_write:
        r = admin_client.post("/api/viewer/articles/fake-id/versions/ver-abc/restore")
    assert r.status_code == 200
    assert r.json()["content"] == "restored body"
    mock_write.assert_called_once_with("fake-id", "restored body")


def test_version_diff_returns_unified_diff(admin_client):
    import app as app_module
    with patch("db.sqlite_ops.get_article_version",
               return_value={"article_id": "fake-id", "content_md": "line one\nline two\n", "version_label": "v1"}), \
         patch.object(app_module, "_read_current_article_content", return_value="line one\nline TWO\n"):
        r = admin_client.get("/api/viewer/articles/fake-id/versions/ver-abc/diff")
    assert r.status_code == 200
    assert "line TWO" in r.json()["diff"]


def test_delete_version_removes_it(admin_client):
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "fake-id"}), \
         patch("db.sqlite_ops.delete_article_version") as mock_delete:
        r = admin_client.delete("/api/viewer/articles/fake-id/versions/ver-abc")
    assert r.status_code == 200
    mock_delete.assert_called_once_with("ver-abc")
```

- [ ] **Step 3: Run tests to verify they fail, then pass**

Run: `python -m pytest tests/test_review_companion_api.py -v`
Expected: PASS (14 tests total in this file)

- [ ] **Step 4: Run the full backend test suite**

Use the baseline regression command from "Running Tests In This Repo" near the top of this plan, with this task's new files appended:

```bash
python -m pytest tests/test_admin.py tests/test_benchmark_judge.py tests/test_engagement_scorer.py tests/test_faq_architect_paa.py tests/test_focused_feature_flag.py tests/test_focused_graph.py tests/test_focused_orchestrator.py tests/test_focused_routes.py tests/test_focused_state.py tests/test_focused_ui.py tests/test_interlink.py tests/test_journey.py tests/test_layer3_queue_order.py tests/test_lead_writer_faq_survival.py tests/test_lead_writer_tldr_survival.py tests/test_meta_tagger_length_correction.py tests/test_outline_generator.py tests/test_output_viewer.py tests/test_report.py tests/test_research_prompt_generator.py tests/test_run_manager.py tests/test_seo_compliance_checks.py tests/test_seo_intel_density.py tests/test_supervisor_blocked_reasons.py tests/test_word_cap_with_faq.py tests/test_claim_matcher.py tests/test_web_verifier.py tests/test_review_companion_db.py tests/test_review_companion_api.py -q
```

Expected: 99 pre-existing passes + all new tests from Tasks 1-7 pass, same 17 pre-existing failures as the documented baseline (all in files this plan doesn't touch) — no *new* failures.

- [ ] **Step 5: Commit**

```bash
git add app.py tests/test_review_companion_api.py
git commit -m "feat: add article version checkpoint endpoints (save/list/restore/diff/delete)"
```

---

### Task 8: Frontend — toolbar button + docked sidebar skeleton

**Files:**
- Modify: `templates/output_viewer.html`

**Interfaces:**
- Produces: `#vw-review` button, `#vw-versions` button, `#vw-review-sidebar` DOM node, `#versions-modal` DOM node — all consumed by the JS in Task 9.

- [ ] **Step 1: Add CSS for the new elements**

In `templates/output_viewer.html`, inside the `<style>` block, immediately after the existing `.btn-cms { ... }` rule (near the end of the style block, around line 152), add:

```css
  .btn-review   { background:#7c3aed; color:#e9d5ff; }
  .btn-versions { background:#1f2937; color:#9ca3af; }

  /* Docked review sidebar (third column) */
  #vw-review-sidebar {
    display: none; width: 300px; flex-shrink: 0; flex-direction: column;
    border-left: 1px solid #1f2937; background: #0d0f1a; overflow-y: auto;
  }
  .rc-sidebar-hdr {
    padding: 9px 14px; font-size: 10px; text-transform: uppercase; letter-spacing: .1em;
    color: #a78bfa; border-bottom: 1px solid #1f2937; display: flex; justify-content: space-between; align-items: center;
  }
  .rc-sidebar-close { background: none; border: none; color: #6b7280; cursor: pointer; font-size: 14px; }
  .rc-sidebar-body { padding: 14px; flex: 1; overflow-y: auto; }
  .rc-sidebar-footer { padding: 10px 14px; border-top: 1px solid #1f2937; font-size: 11px; color: #9ca3af; }
  .rc-btn {
    flex: 1; border: none; border-radius: 6px; padding: 7px 10px; font-size: 12px;
    cursor: pointer; font-weight: 500;
  }
  .rc-btn-apply     { background: #065f46; color: #6ee7b7; }
  .rc-btn-verify    { background: #1e3a5f; color: #93c5fd; }
  .rc-btn-secondary { background: #1f2937; color: #9ca3af; }
  .rc-btn-danger    { background: #450a0a; color: #fca5a5; }
  .rc-hl { cursor: pointer; }
```

- [ ] **Step 2: Add the toolbar buttons**

In `templates/output_viewer.html`, find the top-bar row (around line 166-169):
```html
      <button id="vw-cms"      class="vw-btn btn-cms"      disabled onclick="openCmsModal()">📋 CMS</button>
      <button id="vw-verify"   class="vw-btn btn-verify"   disabled onclick="openVerifyModal()">🔍 Verify</button>
      <button id="vw-save"     class="vw-btn btn-save"     disabled>💾 Save</button>
      <button id="vw-download" class="vw-btn btn-download" disabled>↓ Download .md</button>
```
Change to:
```html
      <button id="vw-cms"      class="vw-btn btn-cms"      disabled onclick="openCmsModal()">📋 CMS</button>
      <button id="vw-verify"   class="vw-btn btn-verify"   disabled onclick="openVerifyModal()">🔍 Verify</button>
      <button id="vw-review"   class="vw-btn btn-review"   disabled onclick="runReviewCompanion()">🔎 Run Review Companion</button>
      <button id="vw-versions" class="vw-btn btn-versions" disabled onclick="openVersionsModal()">🕘 Versions</button>
      <button id="vw-save"     class="vw-btn btn-save"     disabled>💾 Save</button>
      <button id="vw-download" class="vw-btn btn-download" disabled>↓ Download .md</button>
```

- [ ] **Step 3: Add the sidebar and versions modal markup**

Find the split-pane block (around line 202-213):
```html
  <!-- Split pane -->
  <div class="vw-split">
    <div class="vw-pane">
      <div class="vw-ph ph-editor"><span class="vw-dot dot-b"></span> Markdown Editor</div>
      <div id="vw-ed"></div>
    </div>
    <div class="vw-div"></div>
    <div class="vw-pane">
      <div class="vw-ph ph-preview"><span class="vw-dot dot-p"></span> Rendered Preview</div>
      <div id="vw-pv"><div class="vw-empty">Select a run and article to begin</div></div>
    </div>
  </div>
```
Change to (adding the sidebar as a third sibling inside `.vw-split`):
```html
  <!-- Split pane -->
  <div class="vw-split">
    <div class="vw-pane">
      <div class="vw-ph ph-editor"><span class="vw-dot dot-b"></span> Markdown Editor</div>
      <div id="vw-ed"></div>
    </div>
    <div class="vw-div"></div>
    <div class="vw-pane">
      <div class="vw-ph ph-preview"><span class="vw-dot dot-p"></span> Rendered Preview</div>
      <div id="vw-pv"><div class="vw-empty">Select a run and article to begin</div></div>
    </div>
    <div id="vw-review-sidebar">
      <div class="rc-sidebar-hdr">
        <span>Review Companion</span>
        <button class="rc-sidebar-close" onclick="closeReviewSidebar()">✕</button>
      </div>
      <div class="rc-sidebar-body" id="rc-sidebar-body">
        <div style="color:#6b7280;font-size:12px;text-align:center;padding-top:20px">Click a highlighted phrase to see details</div>
      </div>
      <div class="rc-sidebar-footer" id="rc-sidebar-footer"></div>
    </div>
  </div>
```

Then, immediately after the existing `<!-- Verify / Meta / KB modal -->` block's closing `</div>` (around line 277, right before `<script>` block that sets `window._VW`), add:

```html
<!-- Versions modal -->
<div class="vw-modal-bg" id="versions-modal" onclick="if(event.target===this)closeVersionsModal()">
  <div class="vw-modal" style="width:480px">
    <div class="vw-modal-hdr">
      <h3>🕘 Versions</h3>
      <button class="vw-modal-close" onclick="closeVersionsModal()">✕</button>
    </div>
    <div class="vw-modal-body" id="versions-body">
      <div style="color:#6b7280;font-size:12px;text-align:center;padding-top:30px">Loading…</div>
    </div>
  </div>
</div>
```

- [ ] **Step 4: Manual smoke check**

Start the server (`uvicorn app:app --host 0.0.0.0 --port 8000` or `start_server.bat`) and load `/output-viewer` in a browser. Confirm:
- Page still loads with no console errors.
- The new "🔎 Run Review Companion" and "🕘 Versions" buttons appear in the toolbar (disabled until an article is selected).
- No visible layout change to the editor/preview split (the sidebar `display:none` keeps it hidden).

- [ ] **Step 5: Commit**

```bash
git add templates/output_viewer.html
git commit -m "feat: add Review Companion toolbar buttons and docked sidebar markup"
```

---

### Task 9: Frontend — run review, highlight overlay, sidebar interaction

**Files:**
- Modify: `templates/output_viewer.html`

**Interfaces:**
- Consumes: `POST /api/viewer/articles/{id}/review`, `POST .../claims/{key}/verify`, `POST .../claims/{key}/correct` (Tasks 5-6); existing `syncPreview`, `syncFmBar`, `syncSerp`, `setEditorContent`, `setStatus`, `showToast`, `esc`, `el` helpers already in this file.

- [ ] **Step 1: Enable the new buttons when an article loads**

Find `loadArticle` (around line 454-489). In the block that enables buttons:
```javascript
  el('vw-save').disabled     = false;
  el('vw-download').disabled = false;
  el('vw-verify').disabled   = false;
  el('vw-cms').disabled      = false;
```
Change to:
```javascript
  el('vw-save').disabled     = false;
  el('vw-download').disabled = false;
  el('vw-verify').disabled   = false;
  el('vw-cms').disabled      = false;
  el('vw-review').disabled   = false;
  el('vw-versions').disabled = false;
  _reviewClaims = [];
  closeReviewSidebar();
```

- [ ] **Step 2: Add the "clear highlights on manual edit" hook to the editor listener**

Find the `EditorView.updateListener.of(u => { ... })` block (around line 411-419):
```javascript
    EditorView.updateListener.of(u => {
      if (!u.docChanged) return;
      const c = editor.state.doc.toString();
      syncPreview(c);
      syncFmBar(c);
      syncSerp(c);
      if (!isDirty) { isDirty = true; setStatus('unsaved'); }
      scheduleAutoSave();
    }),
```
Change to:
```javascript
    EditorView.updateListener.of(u => {
      if (!u.docChanged) return;
      const c = editor.state.doc.toString();
      syncPreview(c);
      syncFmBar(c);
      syncSerp(c);
      if (_pendingReapplyClaims) {
        applyHighlights(_pendingReapplyClaims);
        _pendingReapplyClaims = null;
      } else if (_reviewClaims.length) {
        _reviewClaims = [];
        closeReviewSidebar();
      }
      if (!isDirty) { isDirty = true; setStatus('unsaved'); }
      scheduleAutoSave();
    }),
```

- [ ] **Step 3: Add the Review Companion JS block**

Immediately before the `// ── Global data cache (for CMS modal) ──` comment (around line 724), insert:

```javascript
// ── Review Companion ────────────────────────────────────────────────────────
let _reviewClaims = [];
let _pendingReapplyClaims = null;

const RC_COLOR = { green: '#10b981', yellow: '#f59e0b', red: '#ef4444' };
const RC_LABEL = {
  green:  '✅ Verified',
  yellow: '⚠️ Needs manual check',
  red:    '❌ Flagged',
};

function findReviewClaim(claimKey) {
  return _reviewClaims.find(c => c.claim_key === claimKey);
}

window.runReviewCompanion = async function() {
  if (!currentArticleId) return;
  const btn = el('vw-review');
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = '🔎 Reviewing…';
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/review`, { method: 'POST' });
    if (!r.ok) { showToast(`Review failed (${r.status})`); return; }
    const data = await r.json();
    _reviewClaims = data.claims || [];
    clearHighlights();
    applyHighlights(_reviewClaims);
    renderReviewFooter(data.summary || {}, data.unmatched_count || 0);
    el('vw-review-sidebar').style.display = 'flex';
  } catch (err) {
    showToast('Review failed — ' + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = origLabel;
  }
};

function clearHighlights() {
  const pv = el('vw-pv');
  pv.querySelectorAll('.rc-hl').forEach(span => {
    span.replaceWith(document.createTextNode(span.textContent));
  });
}

function applyHighlights(claims) {
  const pv = el('vw-pv');
  claims.forEach(claim => {
    if (claim.matched_text) highlightTextInNode(pv, claim);
  });
}

function highlightTextInNode(root, claim) {
  const text = claim.matched_text;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const idx = node.nodeValue.indexOf(text);
    if (idx === -1) continue;
    const range = document.createRange();
    range.setStart(node, idx);
    range.setEnd(node, idx + text.length);
    const span = document.createElement('span');
    span.className = 'rc-hl';
    span.style.background     = RC_COLOR[claim.color] + '33';
    span.style.borderBottom   = `2px solid ${RC_COLOR[claim.color]}`;
    span.title = RC_LABEL[claim.color] + ' — click for details';
    span.onclick = () => openReviewSidebar(claim.claim_key);
    range.surroundContents(span);
    return;
  }
}

function renderReviewFooter(summary, unmatchedCount) {
  let html = `🟩 ${summary.verified||0} verified &nbsp; 🟨 ${summary.needs_check||0} needs check &nbsp; 🟥 ${summary.flagged||0} flagged`;
  if (unmatchedCount > 0) {
    html += `<div style="color:#f59e0b;margin-top:6px">⚠️ ${unmatchedCount} claim(s) flagged but not shown inline (couldn't locate their exact text) — see below.</div>`;
    _reviewClaims.filter(c => !c.matched_text).forEach(c => {
      html += `<div style="margin-top:6px;padding:6px 8px;background:#111827;border-radius:6px;cursor:pointer" onclick="openReviewSidebar('${c.claim_key}')">${esc(c.claim_text)}</div>`;
    });
  }
  el('rc-sidebar-footer').innerHTML = html;
}

window.closeReviewSidebar = function() {
  el('vw-review-sidebar').style.display = 'none';
};

window.openReviewSidebar = function(claimKey) {
  const claim = findReviewClaim(claimKey);
  if (!claim) return;
  let html = `<div style="font-size:11px;font-weight:600;color:${RC_COLOR[claim.color]};margin-bottom:6px">${RC_LABEL[claim.color]}</div>`;
  html += `<div style="font-size:12px;color:#e5e7eb;margin-bottom:10px">${esc(claim.claim_text)}</div>`;

  if (claim.source_title || claim.source_url || claim.matched_quote) {
    html += `<div style="font-size:10px;color:#6b7280;margin-bottom:2px">SOURCE</div>`;
    if (claim.source_url) {
      html += `<div style="font-size:11px;margin-bottom:2px"><a href="${esc(claim.source_url)}" target="_blank" style="color:#93c5fd">${esc(claim.source_title||claim.source_url)}</a></div>`;
    } else if (claim.source_title) {
      html += `<div style="font-size:11px;color:#93c5fd;margin-bottom:2px">${esc(claim.source_title)}</div>`;
    }
    if (claim.matched_quote) {
      html += `<div style="font-size:11px;color:#9ca3af;font-style:italic;margin-bottom:10px">"${esc(claim.matched_quote)}"</div>`;
    }
  }

  if (claim.suggested_correction) {
    html += `<div style="font-size:10px;color:#6b7280;margin-bottom:2px">SUGGESTED CORRECTION</div>`;
    html += `<div style="font-size:12px;color:#e5e7eb;background:#0d1f14;border:1px solid #10b98144;border-radius:6px;padding:8px;margin-bottom:10px">${esc(claim.suggested_correction)}</div>`;
  }

  html += `<div style="display:flex;gap:8px">`;
  if (claim.suggested_correction) {
    html += `<button class="rc-btn rc-btn-apply" onclick="applyCorrection('${claim.claim_key}')">✓ Apply correction</button>`;
  }
  html += `<button class="rc-btn rc-btn-verify" onclick="markClaimVerified('${claim.claim_key}')">Mark as verified</button>`;
  html += `</div>`;

  el('rc-sidebar-body').innerHTML = html;
  el('vw-review-sidebar').style.display = 'flex';
};

window.applyCorrection = async function(claimKey) {
  const claim = findReviewClaim(claimKey);
  if (!claim || !currentArticleId) return;
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/claims/${claimKey}/correct`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        claim_text: claim.claim_text,
        matched_text: claim.matched_text,
        corrected_text: claim.suggested_correction,
      }),
    });
    if (!r.ok) {
      showToast(r.status === 409
        ? 'Article changed since last review — re-run Review Companion'
        : 'Correction failed');
      return;
    }
    const data = await r.json();
    _reviewClaims = _reviewClaims.filter(c => c.claim_key !== claimKey);
    _pendingReapplyClaims = _reviewClaims;
    setEditorContent(data.content);
    setStatus('saved');
    renderReviewFooter(
      { verified: _reviewClaims.filter(c=>c.color==='green').length,
        needs_check: _reviewClaims.filter(c=>c.color==='yellow').length,
        flagged: _reviewClaims.filter(c=>c.color==='red').length },
      _reviewClaims.filter(c => !c.matched_text).length
    );
    closeReviewSidebar();
  } catch (err) {
    showToast('Correction failed — ' + err.message);
  }
};

window.markClaimVerified = async function(claimKey) {
  const claim = findReviewClaim(claimKey);
  if (!claim || !currentArticleId) return;
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/claims/${claimKey}/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ claim_text: claim.claim_text }),
    });
    if (!r.ok) { showToast('Mark-as-verified failed'); return; }
    claim.color = 'green';
    clearHighlights();
    applyHighlights(_reviewClaims);
    closeReviewSidebar();
  } catch (err) {
    showToast('Mark-as-verified failed — ' + err.message);
  }
};
```

- [ ] **Step 2: Manual verification in-browser**

With the dev server running and a real article loaded that has at least one KB-flagged claim (`flagged_claims` populated by the pipeline):
1. Click "🔎 Run Review Companion" — confirm the button shows "Reviewing…", then highlights appear in the preview pane and the sidebar opens with a run summary.
2. Click a highlighted span — confirm the sidebar fills with status/source/correction and action buttons.
3. Click "Mark as verified" on a yellow/red claim — confirm its highlight turns green and the sidebar closes.
4. Click "Apply correction" on a claim with a suggested correction — confirm the editor and preview both update with the corrected text, that claim's highlight disappears, and the other highlights remain.
5. Type a manual edit directly in the markdown editor — confirm ALL highlights clear and the sidebar closes (per the "any manual edit clears the overlay" rule).

- [ ] **Step 3: Commit**

```bash
git add templates/output_viewer.html
git commit -m "feat: wire up Review Companion run/highlight/sidebar interactions"
```

---

### Task 10: Frontend — versions modal

**Files:**
- Modify: `templates/output_viewer.html`

**Interfaces:**
- Consumes: `GET/POST .../versions`, `POST .../versions/{id}/restore`, `GET .../versions/{id}/diff`, `DELETE .../versions/{id}` (Task 7).

- [ ] **Step 1: Add the versions modal JS**

At the end of the `<script type="module">` block, immediately before the `// ── Boot ──` comment and `loadRuns();` call (around line 801-802), insert:

```javascript
// ── Versions ─────────────────────────────────────────────────────────────────
window.openVersionsModal = async function() {
  if (!currentArticleId) return;
  document.getElementById('versions-modal').classList.add('open');
  await loadVersions();
};
window.closeVersionsModal = function() {
  document.getElementById('versions-modal').classList.remove('open');
};

async function loadVersions() {
  el('versions-body').innerHTML = '<div style="color:#6b7280;font-size:12px;text-align:center;padding-top:20px">Loading…</div>';
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/versions`);
    const data = await r.json();
    renderVersions(data.versions || []);
  } catch (err) {
    el('versions-body').innerHTML = `<div style="color:#f87171;font-size:12px">Failed to load versions: ${esc(err.message)}</div>`;
  }
}

function renderVersions(versions) {
  let html = `<div style="display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border:1px solid #1d4ed855;border-radius:8px;background:#0d1a2e;margin-bottom:8px">
    <div>
      <div style="font-size:12px;color:#e5e7eb;font-weight:600">Current</div>
      <div style="font-size:11px;color:#6b7280">Unsaved as a version (${versions.length}/4 used)</div>
    </div>
    <button class="rc-btn rc-btn-verify" style="flex:none" onclick="saveVersion()">Save as version</button>
  </div>`;

  versions.forEach(v => {
    html += `<div style="display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border:1px solid #1f2937;border-radius:8px;background:#0f1520;margin-bottom:8px">
      <div>
        <div style="font-size:12px;color:#e5e7eb">${esc(v.version_label || v.id)}</div>
        <div style="font-size:11px;color:#6b7280">${esc((v.created_at||'').slice(0,16))} · ${esc(v.created_by||'')}</div>
      </div>
      <div style="display:flex;gap:6px">
        <button class="rc-btn rc-btn-secondary" style="flex:none" onclick="viewVersionDiff('${v.id}')">View diff</button>
        <button class="rc-btn rc-btn-secondary" style="flex:none" onclick="restoreVersion('${v.id}')">Restore</button>
        <button class="rc-btn rc-btn-danger" style="flex:none" onclick="deleteVersion('${v.id}')">Delete</button>
      </div>
    </div>`;
  });

  el('versions-body').innerHTML = html;
}

window.saveVersion = async function() {
  const label = window.prompt('Version label (optional):', '') || '';
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/versions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label }),
    });
    if (r.status === 409) {
      const data = await r.json();
      showToast('Version cap reached (4/4) — delete one first');
      renderVersions(data.versions || []);
      return;
    }
    if (!r.ok) { showToast('Save version failed'); return; }
    await loadVersions();
  } catch (err) {
    showToast('Save version failed — ' + err.message);
  }
};

window.restoreVersion = async function(versionId) {
  if (!window.confirm('Restore this version? Current unsaved content will be replaced.')) return;
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/versions/${versionId}/restore`, { method: 'POST' });
    if (!r.ok) { showToast('Restore failed'); return; }
    const data = await r.json();
    setEditorContent(data.content);
    syncPreview(data.content);
    syncFmBar(data.content);
    syncSerp(data.content);
    setStatus('saved');
    closeVersionsModal();
  } catch (err) {
    showToast('Restore failed — ' + err.message);
  }
};

window.viewVersionDiff = async function(versionId) {
  try {
    const r = await fetch(`/api/viewer/articles/${currentArticleId}/versions/${versionId}/diff`);
    const data = await r.json();
    el('versions-body').innerHTML = `
      <pre style="white-space:pre-wrap;font-size:11px;color:#cbd5e1;background:#0a0e13;border-radius:6px;padding:10px;max-height:400px;overflow:auto">${esc(data.diff || 'No differences')}</pre>
      <button class="rc-btn rc-btn-secondary" style="margin-top:10px;flex:none" onclick="loadVersions()">← Back</button>`;
  } catch (err) {
    showToast('Diff failed — ' + err.message);
  }
};

window.deleteVersion = async function(versionId) {
  if (!window.confirm('Delete this version? This cannot be undone.')) return;
  try {
    await fetch(`/api/viewer/articles/${currentArticleId}/versions/${versionId}`, { method: 'DELETE' });
    await loadVersions();
  } catch (err) {
    showToast('Delete failed — ' + err.message);
  }
};
```

- [ ] **Step 2: Manual verification in-browser**

1. Click "🕘 Versions" — confirm the modal opens showing "Current" with a "Save as version" button, and an empty list.
2. Click "Save as version" a few times (up to 4) — confirm each appears in the list.
3. Try saving a 5th — confirm you get the "cap reached" toast and the list still shows exactly 4.
4. Click "View diff" on one — confirm a unified diff renders; click "← Back" to return to the list.
5. Click "Delete" on one, confirm the prompt, confirm it disappears from the list — then confirm saving a new version now succeeds again.
6. Click "Restore" on a remaining version — confirm the editor and preview update to that version's content.

- [ ] **Step 3: Commit**

```bash
git add templates/output_viewer.html
git commit -m "feat: add versions modal (save/list/restore/diff/delete)"
```

---

### Task 11: Full regression pass

**Files:** none (verification only)

- [ ] **Step 1: Run the full automated test suite**

Same command as Task 7 Step 4 (baseline regression command + this plan's new test files — see "Running Tests In This Repo" near the top of this plan):

```bash
python -m pytest tests/test_admin.py tests/test_benchmark_judge.py tests/test_engagement_scorer.py tests/test_faq_architect_paa.py tests/test_focused_feature_flag.py tests/test_focused_graph.py tests/test_focused_orchestrator.py tests/test_focused_routes.py tests/test_focused_state.py tests/test_focused_ui.py tests/test_interlink.py tests/test_journey.py tests/test_layer3_queue_order.py tests/test_lead_writer_faq_survival.py tests/test_lead_writer_tldr_survival.py tests/test_meta_tagger_length_correction.py tests/test_outline_generator.py tests/test_output_viewer.py tests/test_report.py tests/test_research_prompt_generator.py tests/test_run_manager.py tests/test_seo_compliance_checks.py tests/test_seo_intel_density.py tests/test_supervisor_blocked_reasons.py tests/test_word_cap_with_faq.py tests/test_claim_matcher.py tests/test_web_verifier.py tests/test_review_companion_db.py tests/test_review_companion_api.py -q
```

Expected: 99 pre-existing passes + every test added in Tasks 1-7, same 17 pre-existing failures as the documented baseline, no new failures.

- [ ] **Step 2: Run the standalone legacy test scripts**

Run: `python tests/test_fix_f11_traceability.py`
Expected: exits 0, "PASS — F11 test passed" (confirms Task 4's refactor of the save path didn't break the older fact-citation traceability checks, which exercise adjacent `articles` table columns).

- [ ] **Step 3: End-to-end manual pass on a real article**

Using the running dev server:
1. Open the Output Viewer, pick a run and an article that has gone through `fact_verifier` (has `flagged_claims` populated).
2. Run Review Companion; confirm highlights, sidebar, and footer counts all render sensibly for real data (not just the mocked test fixtures).
3. Apply at least one correction and confirm the resulting markdown reads correctly (no broken sentence, no leftover source-quote artifacts).
4. Save a version, make another edit, save a second version, then restore the first — confirm the content actually reverts.
5. Reload the page (fresh `GET /api/viewer/articles/{id}`) and confirm the correction persisted (either to disk `.md` or `content_md`, per whichever path that article uses) and that versions saved earlier still list correctly.

- [ ] **Step 4: Final commit (if the manual pass surfaced any fixes)**

```bash
git add -A
git commit -m "fix: address issues found during Review Companion end-to-end pass"
```

(Skip this commit if Step 3 found nothing to fix.)
