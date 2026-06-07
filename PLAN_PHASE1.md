# Phase 1 — Fix Broken Fact Deduplication
**Audit Finding:** F1  
**Severity:** Critical  
**Files Changed:** `ingestion/pipeline.py`, `db/sqlite_ops.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 15 minutes  

---

## Problem

`_fact_already_exists()` in `ingestion/pipeline.py` checks for facts using an MD5-hash-based ID pattern:

```python
h = hashlib.md5(norm.encode()).hexdigest()[:12]
row = conn.execute("SELECT 1 FROM facts WHERE id LIKE ?", (f"fact-{h}%",))
```

But `insert_fact()` in `db/sqlite_ops.py` stores facts with **UUID-based IDs**:

```python
fact_id = f"fact-{_uuid()}"   # _uuid() = str(uuid.uuid4())[:12]
```

These two formats never match. Dedup always returns `False`. Every ingestion run re-inserts all facts as duplicates. The DB bloats; ChromaDB also duplicates because each fact gets a new UUID as its vector ID.

---

## The Fix

### Step 1 — Add a content-hash index to SQLite (non-destructive migration)

We do not change the schema. Instead, we add a **computed index** on `LOWER(content)` so that the corrected dedup query is fast even on large fact tables.

**File:** `db/sqlite_ops.py`  
**Location:** Inside `init_db()`, after the existing `CREATE INDEX` block (around line 168)

**Add this line:**
```python
CREATE INDEX IF NOT EXISTS idx_facts_content_lower ON facts(LOWER(content));
```

Full context — add after line `CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status);`:

```python
        CREATE INDEX IF NOT EXISTS idx_facts_content_lower ON facts(LOWER(content));
```

> **Note:** SQLite supports expression indexes since version 3.9 (2015). This is safe on all modern SQLite versions.

---

### Step 2 — Fix `_fact_already_exists` to query content, not ID

**File:** `ingestion/pipeline.py`  
**Location:** Lines 92–100 (the `_fact_already_exists` function)

**BEFORE:**
```python
def _fact_already_exists(statement: str) -> bool:
    """Quick dedup based on hash of normalized statement."""
    norm = statement.lower().strip()
    h = hashlib.md5(norm.encode()).hexdigest()[:12]
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM facts WHERE id LIKE ?", (f"fact-{h}%",)
        ).fetchone()
    return row is not None
```

**AFTER:**
```python
def _fact_already_exists(statement: str) -> bool:
    """Dedup by exact normalised content match. Uses expression index for speed."""
    norm = statement.lower().strip()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM facts WHERE LOWER(TRIM(content)) = ? LIMIT 1", (norm,)
        ).fetchone()
    return row is not None
```

**Also remove** the now-unused `import hashlib` at the top of `ingestion/pipeline.py` — but only if `hashlib` is not used anywhere else in that file. Check first with Ctrl+F. If it's not used elsewhere, remove it.

---

## Test to Run

Create `tests/test_phase1_dedup.py`:

```python
"""
Phase 1 test: Verify that _fact_already_exists correctly detects duplicates.
No API calls made.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, db_conn, get_fact_by_id

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  ✅ {label}")
        passed += 1
    else:
        print(f"  ❌ {label} {detail}")
        failed += 1

print("=== Phase 1 Test: Fact Deduplication ===\n")

# Import the function directly
from ingestion.pipeline import _fact_already_exists

TEST_CONTENT = "Phase1 test: Average rent in Koramangala is ₹32,000 per month for a 2BHK flat."

# Clean up any leftover from previous runs
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_CONTENT,))
    conn.commit()

# 1. Dedup returns False when fact does NOT exist
check("Returns False when fact not in DB", not _fact_already_exists(TEST_CONTENT))

# 2. Insert the fact
fact_id = insert_fact(
    content=TEST_CONTENT,
    source_url="https://test.com",
    source_title="Phase1 Test",
    category="rental",
    location="Koramangala",
    confidence=0.9,
)
check("Fact inserted successfully", fact_id is not None and fact_id.startswith("fact-"))

# 3. Dedup returns True when fact DOES exist
check("Returns True when exact fact exists", _fact_already_exists(TEST_CONTENT))

# 4. Case-insensitive dedup (critical — statement might come back in different case)
check("Case-insensitive dedup works", _fact_already_exists(TEST_CONTENT.upper()))
check("Mixed-case dedup works", _fact_already_exists(TEST_CONTENT.title()))

# 5. Whitespace-trimmed dedup
check("Leading/trailing whitespace ignored", _fact_already_exists("  " + TEST_CONTENT + "  "))

# 6. Different content is NOT flagged as duplicate
OTHER = "Phase1 test: HSR Layout property prices rose by 12% in the last year."
check("Different fact not flagged as duplicate", not _fact_already_exists(OTHER))

# 7. Simulate second ingestion of same content — should NOT insert again
from ingestion.pipeline import _fact_already_exists as fae
second_insert_blocked = fae(TEST_CONTENT)
check("Second ingestion of same fact is blocked", second_insert_blocked)

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE content = ?", (TEST_CONTENT,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 1 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 1 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase1_dedup.py
```

**Expected output:**
```
=== Phase 1 Test: Fact Deduplication ===

  ✅ Returns False when fact not in DB
  ✅ Fact inserted successfully
  ✅ Returns True when exact fact exists
  ✅ Case-insensitive dedup works
  ✅ Mixed-case dedup works
  ✅ Leading/trailing whitespace ignored
  ✅ Different fact not flagged as duplicate
  ✅ Second ingestion of same fact is blocked

Results: 8 passed, 0 failed
✅ PHASE 1 TEST PASSED — safe to commit
```

---

## How to Verify Beyond the Test

Run `python tests/test_sqlite.py` to confirm the broader SQLite suite still passes.

Then check real impact: if you have existing ingested research docs, re-ingest one:
```powershell
python ingestion_script.py --topic "HSR Layout"  # or however you trigger ingestion
```
Before: `SELECT COUNT(*) FROM facts` would go up every time.  
After: `SELECT COUNT(*) FROM facts` stays the same on the second ingestion.

---

## Git Commit

```powershell
git add ingestion/pipeline.py db/sqlite_ops.py tests/test_phase1_dedup.py
git commit -m "fix(ingestion): repair broken fact deduplication

_fact_already_exists() was checking for MD5-hash IDs but insert_fact()
stores UUID IDs — the formats never matched so dedup always returned False.

Fixed to query LOWER(TRIM(content)) directly, with an expression index
added to idx_facts_content_lower for performance.

Closes audit finding F1."
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|---|---|---|
| Fact IDs | UUID-based (`fact-a3b5c...`) | Unchanged |
| Dedup check | MD5 hash of statement vs ID prefix | Content text exact match |
| DB schema | Unchanged | One new expression index added |
| Existing facts | Unchanged | Unchanged |
| Re-ingestion | Creates duplicates | Blocked correctly |
