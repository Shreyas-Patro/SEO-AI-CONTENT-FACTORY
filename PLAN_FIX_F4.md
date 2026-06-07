# Fix F4 — Replace fact_check_score with sourced_pct + Count Columns
**Priority:** P1  
**Audit Finding:** Issue D1, D2, D3  
**Files Changed:** `db/sqlite_ops.py` (migration already covered in F3), `dashboard_components/output_viewer.py`, `dashboard_components/article_review.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 30 minutes  
**Depends On:** F2 (verifier computes sourced_pct), F3 (count columns added to schema)

---

## Problem

`fact_check_score` (stored as REAL 0.0-1.0 in the articles table) currently means "average LLM vibes score across 3 article chunks, defaulting to 0.7 on failure." After F2+F3, it now means "sourced_pct = sourced_claims / total_claims."

The remaining work in F4 is purely UI: update every place in the dashboard that displays `fact_check_score` to show it in a way that communicates sourcing coverage rather than a vague quality score.

---

## Changes

### Step 1 — Update `dashboard_components/output_viewer.py` score display

**File:** `dashboard_components/output_viewer.py`  
**Location:** `_render_article_card()`, around line 196-200.

**BEFORE:**
```python
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Brand", f"{article.get('brand_score') or 0:.1f}/10")
        fs = article.get("fact_score")
        c2.metric("Fact", f"{fs:.2f}" if fs is not None else "—")
        r = article.get("readability")
        c3.metric("Readability", f"{r:.0f}" if r is not None else "—")
        c4.metric("Iterations", article.get("iteration") or 0)
```

**AFTER:**
```python
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Brand", f"{article.get('brand_score') or 0:.1f}/10")
        
        fs = article.get("fact_check_score") or article.get("fact_score")
        sourced = article.get("sourced_claims_count")
        total = article.get("total_claims_checked")
        if fs is not None and total:
            fact_label = f"{fs:.0%} ({sourced}/{total} sourced)"
        elif fs is not None:
            fact_label = f"{fs:.0%} sourced"
        else:
            fact_label = "—"
        c2.metric("Facts sourced", fact_label)
        
        r = article.get("readability")
        c3.metric("Readability", f"{r:.0f}" if r is not None else "—")
        c4.metric("Iterations", article.get("iteration") or 0)
```

---

### Step 2 — Update `dashboard_components/article_review.py` score pills

**File:** `dashboard_components/article_review.py`  
**Location:** `_pill()` function (line 62) and its call for fact score (line 123).

The `_pill()` function already handles "1" scale (0.0-1.0) with green/yellow/red thresholds of 0.85/0.7. The thresholds change meaning:
- ≥ 80% sourced = green (good)
- 60–79% = yellow (needs review)
- < 60% = red (too many unsourced claims)

Update the thresholds in `_pill()`:

**BEFORE:**
```python
    if scale == "1":
        cls = "score-good" if v >= 0.85 else "score-warn" if v >= 0.7 else "score-bad"
```

**AFTER:**
```python
    if scale == "1":
        cls = "score-good" if v >= 0.80 else "score-warn" if v >= 0.60 else "score-bad"
```

And update the label display for fact score in `_render_article_tabs()` (around line 122):

**BEFORE:**
```python
        fs = article.get("fact_score")
        c[2].metric("Fact", f"{fs:.2f}" if fs is not None else "—")
```

**AFTER:**
```python
        fs = article.get("fact_check_score") or article.get("fact_score")
        sourced_n = article.get("sourced_claims_count")
        total_n = article.get("total_claims_checked")
        if fs is not None and total_n:
            fact_display = f"{fs:.0%} ({sourced_n}/{total_n})"
        elif fs is not None:
            fact_display = f"{fs:.0%}"
        else:
            fact_display = "—"
        c[2].metric("Facts sourced", fact_display)
```

---

### Step 3 — Add a sourcing summary banner to the Overview tab

In `_render_article_tabs()` in `article_review.py`, add a visual summary below the metrics in the `t_over` tab:

```python
    with t_over:
        # ... existing metrics ...
        
        # Sourcing summary banner
        fs = article.get("fact_check_score") or article.get("fact_score")
        unsourced_n = article.get("unsourced_claims_count", 0) or 0
        conflicting_n = article.get("conflicting_claims_count", 0) or 0
        total_n = article.get("total_claims_checked", 0) or 0
        
        if total_n > 0:
            st.divider()
            if conflicting_n > 0:
                st.error(f"⚠️ {conflicting_n} claim(s) conflict with the knowledge base — numbers differ from research docs.")
            if unsourced_n > 0:
                st.warning(f"🔍 {unsourced_n} claim(s) have no research-doc source. Review in the Issues tab.")
            if conflicting_n == 0 and unsourced_n == 0:
                st.success(f"✅ All {total_n} factual claims are sourced from research documents.")
```

---

### Step 4 — Update `_build_markdown()` in `output_viewer.py` to include sourcing metadata in the download

**File:** `dashboard_components/output_viewer.py`  
**Location:** `_build_markdown()` function, around line 112.

Add sourcing fields to the frontmatter:

```python
    if article.get("fact_check_score") is not None:
        fm.append(f"sourced_pct: {article['fact_check_score']:.2f}")
    if article.get("total_claims_checked"):
        fm.append(f"claims_checked: {article['total_claims_checked']}")
        fm.append(f"unsourced_claims: {article.get('unsourced_claims_count', 0)}")
```

---

## Test to Run

Create `tests/test_fix_f4_scoring.py`:

```python
"""
F4 test: Verify UI reads fact_check_score as sourced_pct correctly.
Checks column names and that article_review uses the right fields.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

print("=== F4 Test: Scoring Redesign ===\n")

# 1. Schema check for new count columns
from db.sqlite_ops import init_db, db_conn
init_db()
with db_conn() as conn:
    cols = [row[1] for row in conn.execute("PRAGMA table_info(articles)").fetchall()]

for col in ["sourced_claims_count", "unsourced_claims_count",
            "conflicting_claims_count", "total_claims_checked"]:
    check(f"Column {col} exists", col in cols)

# 2. Check pill threshold is updated (80% not 85%)
import inspect
from dashboard_components.article_review import _pill
source = inspect.getsource(_pill)
check("_pill threshold updated to 0.80", "0.80" in source or "0.8 " in source,
      "still using old 0.85 threshold")
check("_pill does NOT use old 0.85 threshold", "0.85" not in source,
      "old threshold still present")

# 3. Check output_viewer uses fact_check_score not fact_score
from dashboard_components import output_viewer
src = inspect.getsource(output_viewer._render_article_card)
check("output_viewer uses fact_check_score", "fact_check_score" in src)
check("output_viewer shows sourced/total", "sourced" in src.lower())

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F4 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F4 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f4_scoring.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| fact_check_score meaning | LLM vibes average (0.7 default) | sourced_claims / total_claims |
| Score display label | "Fact: 0.87" | "Facts sourced: 87% (22/25)" |
| Green threshold | ≥ 0.85 | ≥ 80% sourced |
| Yellow threshold | ≥ 0.70 | ≥ 60% sourced |
| Red threshold | < 0.70 | < 60% sourced |
| Overview tab banner | Missing | Shows conflict/unsourced warnings |
| Downloaded .md frontmatter | fact_score: 0.87 | sourced_pct: 0.87, claims_checked: 25 |
