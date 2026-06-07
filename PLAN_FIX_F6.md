# Fix F6 — Add Fact Check Tab to Output Viewer
**Priority:** P1  
**Audit Finding:** Issue D2, E1  
**Files Changed:** `dashboard_components/output_viewer.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 45 minutes  
**Depends On:** F3 (flagged_claims populated), F4 (sourced_pct score), F5 (resolve_verification wired)

---

## Problem

The output viewer (`dashboard_components/output_viewer.py`) shows article content, stage timeline, and meta — but no fact verification detail. A human reviewing an article sees "Fact: 0.87" as a metric but cannot drill down to see which claims passed or failed, or mark any of them as verified.

---

## Changes

### Step 1 — Add a "Fact Check" tab to `_render_article_card()`

**File:** `dashboard_components/output_viewer.py`  
**Location:** `_render_article_card()`, around line 235.

**BEFORE:**
```python
        t1, t2, t3 = st.tabs(["📄 Content", "🔁 Stages", "🏷️ Meta"])
```

**AFTER:**
```python
        t1, t2, t3, t4 = st.tabs(["📄 Content", "🔁 Stages", "🏷️ Meta", "🔍 Fact Check"])
```

---

### Step 2 — Add the Fact Check tab content

Add the following handler block after the `with t3:` block (the Meta tab handler). This goes at the end of `_render_article_card()`:

```python
        with t4:
            _render_fact_check_tab(article)
```

---

### Step 3 — Add `_render_fact_check_tab()` function

Add this new function in `output_viewer.py`, after the `_render_stage_timeline()` function and before `_render_article_card()`:

```python
def _render_fact_check_tab(article):
    """Render the per-claim fact check panel for one article."""
    import json as _json
    from db.sqlite_ops import resolve_verification, get_verifications_for_article

    article_id = article.get("id")
    
    # ── Summary header ──────────────────────────────────────────────────
    fs = article.get("fact_check_score")
    sourced_n = article.get("sourced_claims_count") or 0
    unsourced_n = article.get("unsourced_claims_count") or 0
    conflicting_n = article.get("conflicting_claims_count") or 0
    total_n = article.get("total_claims_checked") or 0

    if total_n == 0:
        st.info("Fact verifier has not run on this article yet. Run Layer 3 or re-run the fact_verifier agent.")
        return

    # Progress bar
    pct = fs if fs is not None else 0.0
    bar_color = "normal" if pct >= 0.8 else ("off" if pct < 0.6 else "normal")
    st.progress(pct, text=f"{pct:.0%} sourced from research docs ({sourced_n}/{total_n} claims)")

    # Quick stat pills
    mc1, mc2, mc3 = st.columns(3)
    mc1.metric("Sourced", sourced_n, help="Claims backed by research docs in the KB")
    mc2.metric("Unsourced", unsourced_n, delta=f"-{unsourced_n}" if unsourced_n else None,
               delta_color="inverse", help="Claims with no matching KB fact")
    mc3.metric("Conflicting", conflicting_n, delta=f"-{conflicting_n}" if conflicting_n else None,
               delta_color="inverse", help="Claims where KB fact has different numbers")

    if conflicting_n == 0 and unsourced_n == 0:
        st.success("All factual claims in this article are sourced from research documents.")

    st.divider()

    # ── Claim list ─────────────────────────────────────────────────────
    flagged_raw = article.get("flagged_claims")
    all_claims = []
    if flagged_raw:
        try:
            all_claims = _json.loads(flagged_raw)
        except Exception:
            all_claims = []

    if not all_claims:
        st.caption("No claim-level detail stored. Re-run the fact_verifier agent to populate.")
        return

    # Filter controls
    fc1, fc2 = st.columns([2, 1])
    with fc1:
        filter_status = st.selectbox(
            "Show claims with status",
            ["unsourced + conflicting only", "all claims"],
            key=f"fc_filter_{article_id}",
        )
    with fc2:
        st.caption(f"{len(all_claims)} total claims")

    if filter_status == "unsourced + conflicting only":
        display_claims = [c for c in all_claims if c.get("status") != "sourced"]
    else:
        display_claims = all_claims

    if not display_claims:
        st.success("No unsourced or conflicting claims to review.")
        return

    # ── Per-claim display ───────────────────────────────────────────────
    STATUS_ICON = {"sourced": "✅", "unsourced": "⚠️", "conflicting": "❌"}
    STATUS_HELP = {
        "sourced": "This claim is backed by a fact in the research knowledge base.",
        "unsourced": "No research-doc fact found for this claim. Verify externally or remove.",
        "conflicting": "A research-doc fact exists for this topic but the numbers differ.",
    }

    for i, claim in enumerate(display_claims):
        status = claim.get("status", "unsourced")
        icon = STATUS_ICON.get(status, "?")
        claim_text = claim.get("claim_text", "")
        reason = claim.get("reason", "")
        kb_text = claim.get("kb_fact_text", "")
        category = claim.get("category", "")
        numeric = claim.get("numeric_value", "")

        with st.expander(
            f"{icon} [{status.upper()}] {claim_text[:120]}{'...' if len(claim_text) > 120 else ''}",
            expanded=(status == "conflicting")
        ):
            st.markdown(f"**Full claim:** {claim_text}")
            if category:
                st.caption(f"Category: {category}" + (f" | Numeric value: {numeric}" if numeric else ""))
            if reason:
                st.caption(f"Reason: {reason}")

            if kb_text:
                if status == "conflicting":
                    st.error(f"**KB says:** {kb_text}")
                else:
                    st.info(f"**KB source:** {kb_text}")

            # Show KB verbatim quote if available
            kb_fact_id = claim.get("kb_fact_id")
            if kb_fact_id:
                try:
                    from db.sqlite_ops import get_fact_by_id
                    fact = get_fact_by_id(kb_fact_id)
                    if fact and fact.get("verbatim_quote"):
                        with st.expander("📄 View verbatim source quote", expanded=False):
                            st.markdown(f"*\"{fact['verbatim_quote']}\"*")
                            st.caption(f"Source: {fact.get('source_title', '?')} | "
                                       f"Chunk {fact.get('chunk_index', '?')}")
                except Exception:
                    pass

            # Human review actions
            if status in ("unsourced", "conflicting"):
                st.markdown("---")
                ac1, ac2 = st.columns(2)
                with ac1:
                    if st.button("✅ Mark as verified externally",
                                 key=f"verify_{article_id}_{i}",
                                 use_container_width=True):
                        # Find and resolve the matching verification queue entry
                        queue_items = get_verifications_for_article(article_id)
                        for qi in queue_items:
                            if qi.get("claim_text") == claim_text and qi.get("status") == "pending":
                                resolve_verification(qi["id"], resolved_by="human_viewer")
                                break
                        st.success("Marked as verified.")
                        st.rerun()
                with ac2:
                    st.caption("Marking as verified means you've confirmed this fact from another source.")

    # ── Queue summary at bottom ────────────────────────────────────────
    queue_items = get_verifications_for_article(article_id)
    pending_q = [q for q in queue_items if q.get("status") == "pending"]
    resolved_q = [q for q in queue_items if q.get("status") == "resolved"]
    if pending_q or resolved_q:
        st.divider()
        st.caption(f"Verification queue: {len(pending_q)} pending · {len(resolved_q)} resolved")
```

---

## Test to Run

Create `tests/test_fix_f6_fact_check_tab.py`:

```python
"""
F6 test: Verify the output_viewer has the Fact Check tab.
"""
import sys, os, inspect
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

print("=== F6 Test: Fact Check Tab ===\n")

from dashboard_components import output_viewer

# 1. _render_fact_check_tab function exists
check("_render_fact_check_tab function exists",
      hasattr(output_viewer, "_render_fact_check_tab"))

# 2. _render_article_card includes 4 tabs now
src = inspect.getsource(output_viewer._render_article_card)
check("_render_article_card has 4 tabs", "t1, t2, t3, t4" in src)
check("Fact Check tab is referenced", "Fact Check" in src or "t4" in src)

# 3. _render_fact_check_tab references resolve_verification
if hasattr(output_viewer, "_render_fact_check_tab"):
    ft_src = inspect.getsource(output_viewer._render_fact_check_tab)
    check("Fact Check tab calls resolve_verification", "resolve_verification" in ft_src)
    check("Fact Check tab shows progress bar", "progress" in ft_src)
    check("Fact Check tab has sourced/unsourced/conflicting", 
          "sourced" in ft_src and "unsourced" in ft_src and "conflicting" in ft_src)
    check("Fact Check tab shows verbatim_quote", "verbatim_quote" in ft_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F6 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F6 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f6_fact_check_tab.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Article card tabs | 3 (Content, Stages, Meta) | 4 (+ Fact Check) |
| Fact Check tab | Missing | Per-claim status list with sourced/unsourced/conflicting |
| Progress bar | Missing | Shows sourced_pct visually |
| Verbatim quote | Not accessible from UI | Shown in expandable section for each claim |
| Human review action | Not possible from output viewer | "Mark as verified" button per claim |
| Conflicting claims | Not highlighted | Shown expanded, with KB mismatch highlighted in red |
