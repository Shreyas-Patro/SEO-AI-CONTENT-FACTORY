# Fix F3 — Populate articles.flagged_claims from the Verifier
**Priority:** P0  
**Audit Finding:** Issue E3, E4  
**Files Changed:** `db/sqlite_ops.py` (schema migration), `agents/fact_verifier.py` (already done in F2)  
**API Calls Made by Fix:** None  
**Estimated Time:** 20 minutes  
**Depends On:** F2 (the redesigned verifier already writes flagged_claims in its Step 5)

---

## Problem

The articles table has a `flagged_claims` column (defined in the schema already at `db/sqlite_ops.py:119`) but it has no value written to it. The current `fact_verifier.py` writes to `verification_queue` (a separate table) and updates `fact_check_score`, but never writes to `articles.flagged_claims`.

The result: the "⚠️ Issues" tab in `dashboard_components/article_review.py` always shows "No flagged claims" because `article.get("flagged_claims")` always returns `None` or `[]`.

**Why F3 is a separate fix from F2:**  
F2 adds the write to `flagged_claims` inside the redesigned verifier. But we also need to:
1. Confirm the column is declared in the schema with the right type (it is — TEXT)
2. Add a helper function in `sqlite_ops.py` for updating claims easily
3. Handle the case where old articles have `fact_check_score` but no `flagged_claims` (backfill approach)

---

## Changes

### Step 1 — Verify the `flagged_claims` column type in `db/sqlite_ops.py`

The column already exists in the schema at line 119:
```sql
faq_json TEXT DEFAULT '[]',
```

Check if `flagged_claims` is explicitly declared. If it is not in the current schema (it may have been added later as an ALTER), add it to the `CREATE TABLE IF NOT EXISTS articles` block and to the migration section.

**File:** `db/sqlite_ops.py`  
**Location:** Inside `init_db()`, the articles table DDL.

Find the articles table CREATE statement. Look for `flagged_claims`. If it is missing, add it:

```sql
            flagged_claims TEXT DEFAULT '[]',
            brand_flags TEXT DEFAULT '[]',
```

Add between `faq_json` and `created_at` lines.

Then add migration at the end of `init_db()` (alongside the F1 migrations):

```python
        # F3 migration — add flagged_claims if not present
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN flagged_claims TEXT DEFAULT '[]'")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN brand_flags TEXT DEFAULT '[]'")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN sourced_claims_count INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN unsourced_claims_count INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN conflicting_claims_count INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN total_claims_checked INTEGER DEFAULT 0")
        except Exception:
            pass
```

---

### Step 2 — Add `update_article_fact_claims()` helper to `db/sqlite_ops.py`

Add this function after `update_article()` (around line 363):

```python
def update_article_fact_claims(article_id: str, claims: list, sourced_pct: float):
    """
    Write the full claims list to articles.flagged_claims and update count columns.
    Called by the redesigned fact_verifier after per-claim verification.

    claims: list of {claim_text, status, kb_fact_id, kb_fact_text, reason, category, ...}
    sourced_pct: float 0.0-1.0 (sourced_count / total_count)
    """
    sourced = sum(1 for c in claims if c.get("status") == "sourced")
    unsourced = sum(1 for c in claims if c.get("status") == "unsourced")
    conflicting = sum(1 for c in claims if c.get("status") == "conflicting")
    total = len(claims)

    update_article(
        article_id,
        flagged_claims=json.dumps(claims),
        fact_check_score=round(sourced_pct, 4),
        sourced_claims_count=sourced,
        unsourced_claims_count=unsourced,
        conflicting_claims_count=conflicting,
        total_claims_checked=total,
    )
```

This function is then called from `fact_verifier.py` Step 5 instead of the inline `update_article()` call. Replace in `agents/fact_verifier.py`:

```python
# BEFORE (in F2 rewrite, Step 5):
update_article(
    article_id,
    fact_check_score=round(sourced_pct, 4),
    flagged_claims=json.dumps(all_results),
    current_stage="fact_verifier",
)

# AFTER:
from db.sqlite_ops import update_article_fact_claims
update_article_fact_claims(article_id, all_results, sourced_pct)
update_article(article_id, current_stage="fact_verifier")
```

---

### Step 3 — Update `dashboard_components/article_review.py` to read the new structure

The Issues tab currently reads:
```python
flagged = article.get("flagged_claims") or []
```

The new `flagged_claims` is a JSON list of dicts with keys: `claim_text`, `status`, `kb_fact_id`, `kb_fact_text`, `reason`, `category`, `numeric_value`, `location`.

The current render code in `_render_article_tabs()` (lines 153-165) is:
```python
with cf:
    st.markdown("**🔍 Flagged claims**")
    if flagged:
        for i, claim in enumerate(flagged[:20]):
            if isinstance(claim, dict):
                txt = claim.get("text") or claim.get("claim") or str(claim)
                reason = claim.get("reason") or claim.get("issue") or ""
            else:
                txt = str(claim); reason = ""
            st.markdown(f"`{i+1}.` {txt}")
            if reason:
                st.caption(f"   → {reason}")
    else:
        st.success("✓ No flagged claims")
```

Update the key names to match the new schema (the existing code already handles dicts gracefully, but the key names changed):

**BEFORE:**
```python
                txt = claim.get("text") or claim.get("claim") or str(claim)
                reason = claim.get("reason") or claim.get("issue") or ""
```

**AFTER:**
```python
                txt = claim.get("claim_text") or claim.get("text") or claim.get("claim") or str(claim)
                status = claim.get("status", "")
                reason = claim.get("reason") or claim.get("issue") or ""
                kb_match = claim.get("kb_fact_text") or ""
```

And expand the display to show status and KB match:

```python
            status_icon = {"sourced": "✅", "unsourced": "⚠️", "conflicting": "❌"}.get(status, "?")
            st.markdown(f"`{i+1}.` {status_icon} **[{status}]** {txt}")
            if reason:
                st.caption(f"   → {reason}")
            if kb_match and status == "conflicting":
                st.caption(f"   KB says: {kb_match[:200]}")
```

Also filter the display to show only non-sourced claims by default, with an option to show all:

```python
        show_all = st.checkbox("Show sourced claims too", value=False, key=f"show_all_{article_id}")
        display_claims = flagged if show_all else [c for c in flagged if c.get("status") != "sourced"]
        
        if display_claims:
            for i, claim in enumerate(display_claims[:30]):
                ...
        elif flagged:
            st.success(f"✓ All {len(flagged)} claims are sourced from research docs")
        else:
            st.info("Fact verifier has not run yet")
```

---

## Test to Run

Create `tests/test_fix_f3_flagged_claims.py`:

```python
"""
F3 test: Verify flagged_claims column exists and is written/read correctly.
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, db_conn, update_article, get_article

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS {label}")
        passed += 1
    else:
        print(f"  FAIL {label} {detail}")
        failed += 1

print("=== F3 Test: flagged_claims population ===\n")

# 1. Schema check
with db_conn() as conn:
    cols = [row[1] for row in conn.execute("PRAGMA table_info(articles)").fetchall()]

check("flagged_claims column exists", "flagged_claims" in cols)
check("sourced_claims_count column exists", "sourced_claims_count" in cols)
check("unsourced_claims_count column exists", "unsourced_claims_count" in cols)
check("conflicting_claims_count column exists", "conflicting_claims_count" in cols)
check("total_claims_checked column exists", "total_claims_checked" in cols)

# 2. update_article_fact_claims helper exists
try:
    from db.sqlite_ops import update_article_fact_claims
    check("update_article_fact_claims function exists", True)
except ImportError:
    check("update_article_fact_claims function exists", False,
          "function missing from sqlite_ops.py")

# 3. Get a real article ID to test with (use the first article in DB)
with db_conn() as conn:
    row = conn.execute("SELECT id FROM articles LIMIT 1").fetchone()
    test_article_id = row[0] if row else None

if test_article_id:
    sample_claims = [
        {"claim_text": "Rent is ₹28,000", "status": "sourced", "reason": "KB matches"},
        {"claim_text": "Price rose 22%", "status": "unsourced", "reason": "No KB fact found"},
        {"claim_text": "3 schools nearby", "status": "conflicting", "reason": "KB says 2 schools"},
    ]
    update_article_fact_claims(test_article_id, sample_claims, 0.333)
    article = get_article(test_article_id)
    stored = json.loads(article.get("flagged_claims") or "[]")
    check("flagged_claims written correctly", len(stored) == 3)
    check("fact_check_score is sourced_pct", abs(article.get("fact_check_score", -1) - 0.333) < 0.001)
    check("sourced_claims_count is 1", article.get("sourced_claims_count") == 1)
    check("unsourced_claims_count is 1", article.get("unsourced_claims_count") == 1)
    check("conflicting_claims_count is 1", article.get("conflicting_claims_count") == 1)
    check("total_claims_checked is 3", article.get("total_claims_checked") == 3)
else:
    print("  (No articles in DB yet — skipping write/read tests)")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F3 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F3 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f3_flagged_claims.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| articles.flagged_claims | Always empty / None | Full claims list with status per claim |
| articles.fact_check_score | LLM vibes average | sourced_pct |
| articles.sourced/unsourced/conflicting_count | Columns missing | Added, populated per run |
| Issues tab in article_review | Always "No flagged claims" | Shows unsourced + conflicting with icons |
| update_article_fact_claims() | Missing | New helper function |
| Old fact_check_score behavior | Preserved in schema | Changed meaning — now sourced_pct |
