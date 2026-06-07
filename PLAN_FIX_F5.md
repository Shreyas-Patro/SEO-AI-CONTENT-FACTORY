# Fix F5 — Add "Mark as Verified" Button to Verification Queue UI
**Priority:** P1  
**Audit Finding:** Issue E1, E2  
**Files Changed:** `dashboard_components/ingestion_view.py`, `dashboard/views/articles.py`, `db/sqlite_ops.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 45 minutes  
**Depends On:** F3 (verification_queue entries now include article_id and are populated by the verifier)

---

## Problem

`resolve_verification()` in `db/sqlite_ops.py:469` exists but is **never called from any UI**. The verification queue view in `ingestion_view.py` shows pending items but only with `st.write()` — no buttons, no grouping by article, no resolve action.

This means once a claim is flagged, it stays pending forever. The human review loop never closes.

---

## Changes

### Step 1 — Update `db/sqlite_ops.py` to add a helper for fetching queue per article

**File:** `db/sqlite_ops.py`  
**Location:** After `resolve_verification()` (line ~469), add:

```python
def get_verifications_for_article(article_id: str, limit: int = 100) -> list:
    """Get all verification queue items for a specific article."""
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM verification_queue WHERE article_id = ? ORDER BY created_at DESC LIMIT ?",
            (article_id, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_verification_bulk(item_ids: list, resolved_by: str = "human"):
    """Resolve multiple verification queue items at once."""
    if not item_ids:
        return
    placeholders = ",".join("?" for _ in item_ids)
    with db_conn() as conn:
        conn.execute(
            f"UPDATE verification_queue SET status='resolved', resolved_by=?, resolved_at=? "
            f"WHERE id IN ({placeholders})",
            [resolved_by, _now()] + item_ids
        )
        conn.commit()


def get_verification_queue_summary() -> dict:
    """Quick counts for dashboard badges."""
    with db_conn() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) FROM verification_queue WHERE status='pending'"
        ).fetchone()[0]
        resolved = conn.execute(
            "SELECT COUNT(*) FROM verification_queue WHERE status='resolved'"
        ).fetchone()[0]
    return {"pending": pending, "resolved": resolved}
```

---

### Step 2 — Redesign the verification queue view in `dashboard_components/ingestion_view.py`

**File:** `dashboard_components/ingestion_view.py`  
**Location:** Lines 121-130, the verification queue section at the bottom of `render_ingestion_view()`.

Replace the existing verification queue display with the full interactive version:

**BEFORE:**
```python
    # ─── Verification queue ──────────────────────────────────────────────
    pending = get_pending_verifications(limit=10)
    if pending:
        st.markdown("---")
        st.markdown(f"#### ⚠️ Verification Queue ({len(pending)} pending)")
        for v in pending:
            with st.expander(f"[{v['issue_type']}] {v['claim_text'][:100]}..."):
                st.write(v["claim_text"])
                if v.get("suggested_correction"):
                    st.caption(f"Suggested: {v['suggested_correction']}")
```

**AFTER:**
```python
    # ─── Verification queue ──────────────────────────────────────────────
    from db.sqlite_ops import get_pending_verifications, resolve_verification, get_verification_queue_summary
    
    summary = get_verification_queue_summary()
    pending = get_pending_verifications(limit=100)
    
    if not pending and summary["resolved"] == 0:
        return  # nothing in queue at all
    
    st.markdown("---")
    
    badge_col, btn_col = st.columns([3, 1])
    with badge_col:
        st.markdown(f"#### ⚠️ Verification Queue")
        st.caption(f"{summary['pending']} pending · {summary['resolved']} resolved")
    with btn_col:
        if summary["pending"] > 0:
            if st.button("✅ Resolve all pending", key="vq_resolve_all"):
                all_ids = [v["id"] for v in pending]
                from db.sqlite_ops import resolve_verification_bulk
                resolve_verification_bulk(all_ids, resolved_by="human_bulk")
                st.success(f"Resolved {len(all_ids)} items.")
                st.rerun()

    if not pending:
        st.success("All verification queue items are resolved.")
        return

    # Group by article
    from collections import defaultdict
    by_article = defaultdict(list)
    no_article = []
    for v in pending:
        aid = v.get("article_id")
        if aid:
            by_article[aid].append(v)
        else:
            no_article.append(v)

    # Article-level groups
    if by_article:
        st.markdown("**Claims from articles:**")
        from db.sqlite_ops import get_article
        for article_id, items in by_article.items():
            article = get_article(article_id)
            article_title = article["title"] if article else article_id
            
            with st.expander(
                f"📄 **{article_title}** — {len(items)} pending claim(s)",
                expanded=False
            ):
                for v in items:
                    issue_icon = {"unsourced": "⚠️", "conflicting": "❌",
                                  "unverifiable": "❓", "implausibility": "🔴"}.get(
                        v.get("issue_type", ""), "?"
                    )
                    st.markdown(f"{issue_icon} **[{v.get('issue_type', '?')}]** {v['claim_text']}")
                    if v.get("suggested_correction"):
                        st.caption(f"   Note: {v['suggested_correction']}")
                    
                    c1, c2, c3 = st.columns([2, 2, 4])
                    with c1:
                        if st.button("✅ Mark verified", key=f"resolve_{v['id']}",
                                     use_container_width=True):
                            resolve_verification(v["id"], resolved_by="human")
                            st.success("Marked as verified.")
                            st.rerun()
                    with c2:
                        if st.button("🗑️ Dismiss", key=f"dismiss_{v['id']}",
                                     use_container_width=True):
                            resolve_verification(v["id"], resolved_by="human_dismissed")
                            st.rerun()
                    st.divider()

    # Ingestion-level (no article_id)
    if no_article:
        with st.expander(f"📥 **Ingestion flags** — {len(no_article)} items", expanded=False):
            for v in no_article:
                st.markdown(f"**[{v.get('issue_type','?')}]** {v['claim_text']}")
                if v.get("suggested_correction"):
                    st.caption(f"   Suggested: {v['suggested_correction']}")
                if st.button("✅ Mark resolved", key=f"res_ingest_{v['id']}"):
                    resolve_verification(v["id"], resolved_by="human")
                    st.rerun()
                st.divider()
```

---

### Step 3 — Add a per-article "Verification" sub-section to `dashboard/views/articles.py`

When an article is in the written articles view, add a verification tab alongside the existing "📖 Read / ✏️ Edit / 🗂️ Meta / 🕒 History / 🗑️ Delete" tabs.

**File:** `dashboard/views/articles.py`  
**Location:** `_render_written_article()`, around line 74.

**BEFORE:**
```python
        view_tabs = st.tabs(["📖 Read", "✏️ Edit", "🗂️ Meta", "🕒 History", "🗑️ Delete"])
```

**AFTER:**
```python
        view_tabs = st.tabs(["📖 Read", "✏️ Edit", "🗂️ Meta", "🕒 History", "⚠️ Claims", "🗑️ Delete"])
```

Then add a handler for the new tab (insert before the delete tab handler):

```python
        with view_tabs[4]:  # Claims
            from db.sqlite_ops import get_verifications_for_article, resolve_verification
            import json as _json
            
            # Show flagged_claims from article if available
            flagged = _json.loads(art.get("flagged_claims", "[]") or "[]")
            total = art.get("total_claims_checked", 0) or 0
            sourced_pct = art.get("fact_check_score")
            
            if sourced_pct is not None and total > 0:
                st.metric("Claims sourced", f"{sourced_pct:.0%} ({art.get('sourced_claims_count',0)}/{total})")
                
            unsourced = [c for c in flagged if c.get("status") in ("unsourced", "conflicting")]
            if unsourced:
                st.warning(f"{len(unsourced)} claim(s) need review")
                for c in unsourced[:20]:
                    icon = "❌" if c.get("status") == "conflicting" else "⚠️"
                    st.markdown(f"{icon} **{c.get('status','')}**: {c.get('claim_text','')}")
                    if c.get("reason"):
                        st.caption(f"  → {c['reason']}")
                    if c.get("kb_fact_text"):
                        st.caption(f"  KB says: {c['kb_fact_text'][:200]}")
            elif flagged:
                st.success("All factual claims are sourced from research documents.")
            else:
                st.info("Fact verifier has not run yet on this article.")
            
            # Show verification queue items for this article
            queue_items = get_verifications_for_article(art["id"])
            pending_queue = [q for q in queue_items if q.get("status") == "pending"]
            if pending_queue:
                st.markdown(f"---\n**{len(pending_queue)} item(s) pending human review:**")
                for item in pending_queue:
                    st.markdown(f"- [{item.get('issue_type','?')}] {item.get('claim_text','')[:150]}")
                    if st.button("✅ Mark verified", key=f"art_resolve_{item['id']}"):
                        resolve_verification(item["id"], resolved_by="human")
                        st.success("Resolved.")
                        st.rerun()

        with view_tabs[5]:  # Delete (was [4])
```

Note: the delete tab index shifts from 4 to 5 — update the button key references accordingly.

---

## Test to Run

Create `tests/test_fix_f5_queue_ui.py`:

```python
"""
F5 test: Verify new verification queue helper functions exist.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db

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

print("=== F5 Test: Verification Queue UI Helpers ===\n")

# 1. New functions exist
try:
    from db.sqlite_ops import (
        get_verifications_for_article,
        resolve_verification_bulk,
        get_verification_queue_summary,
    )
    check("get_verifications_for_article exists", True)
    check("resolve_verification_bulk exists", True)
    check("get_verification_queue_summary exists", True)
except ImportError as e:
    check("new queue functions exist", False, str(e))

# 2. Summary function returns correct shape
summary = get_verification_queue_summary()
check("summary has 'pending' key", "pending" in summary)
check("summary has 'resolved' key", "resolved" in summary)
check("pending count is int", isinstance(summary["pending"], int))

# 3. get_verifications_for_article returns list
result = get_verifications_for_article("nonexistent-article-id")
check("get_verifications_for_article returns list for unknown ID", isinstance(result, list))
check("returns empty list for unknown ID", len(result) == 0)

# 4. resolve_verification_bulk with empty list doesn't crash
try:
    resolve_verification_bulk([])
    check("resolve_verification_bulk handles empty list", True)
except Exception as e:
    check("resolve_verification_bulk handles empty list", False, str(e))

# 5. Check ingestion_view has resolve button
ingestion_src = open("dashboard_components/ingestion_view.py").read()
check("ingestion_view has Mark verified button", "Mark verified" in ingestion_src or
      "resolve_verification" in ingestion_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F5 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F5 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f5_queue_ui.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Verification queue UI | Read-only list, no actions | Interactive: resolve, dismiss, resolve-all |
| Grouping | Flat list | Grouped by article, then by ingestion |
| resolve_verification() | Called from nowhere | Called from multiple UI buttons |
| Article view tabs | 5 tabs (Read/Edit/Meta/History/Delete) | 6 tabs (+ Claims) |
| Queue summary | No count shown | Badge: "X pending · Y resolved" |
| Bulk resolve | Not possible | "Resolve all pending" button |
