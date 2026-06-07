# Fix F1 — Store verbatim_quote in Fact Extraction
**Priority:** P0  
**Audit Finding:** Issue A2, A3  
**Files Changed:** `db/sqlite_ops.py`, `ingestion/pipeline.py`, `prompts/fact_extractor.md`, `db/chroma_ops.py`  
**API Calls Made by Fix:** None (schema + prompt change)  
**Estimated Time:** 45 minutes  
**Depends On:** Nothing — do this first

---

## Problem

The fact extractor prompt says "paraphrase to ~1 sentence." The original verbatim text from the research document is never stored. When the fact verifier (or a human) later needs to check what the researcher actually wrote, that information is gone forever. There is no `verbatim_quote` column in the `facts` table.

---

## Changes

### Step 1 — Add columns to `facts` table in `db/sqlite_ops.py`

**File:** `db/sqlite_ops.py`  
**Location:** Inside `init_db()`, in the `CREATE TABLE IF NOT EXISTS facts` block (around line 71).

**BEFORE** (the closing part of the facts table DDL):
```sql
            confidence REAL DEFAULT 1.0,
            verified INTEGER DEFAULT 0,
            used_in_articles TEXT DEFAULT '[]',
            embedding_id TEXT,
            FOREIGN KEY (source_id) REFERENCES sources(id)
        );
```

**AFTER:**
```sql
            confidence REAL DEFAULT 1.0,
            verified INTEGER DEFAULT 0,
            used_in_articles TEXT DEFAULT '[]',
            embedding_id TEXT,
            verbatim_quote TEXT DEFAULT '',
            chunk_index INTEGER DEFAULT 0,
            FOREIGN KEY (source_id) REFERENCES sources(id)
        );
```

Then add a migration block at the end of `init_db()`, just before the `conn.commit()` and after the existing `CREATE INDEX` statements:

```python
        # F1 migration — add verbatim_quote and chunk_index if they don't exist yet
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN verbatim_quote TEXT DEFAULT ''")
        except Exception:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE facts ADD COLUMN chunk_index INTEGER DEFAULT 0")
        except Exception:
            pass  # column already exists
```

---

### Step 2 — Update `insert_fact()` to accept and store the new fields

**File:** `db/sqlite_ops.py`  
**Location:** `insert_fact()` function, starting at line 205.

**BEFORE:**
```python
def insert_fact(content, source_url="", source_title="", source_date="",
                category="general", location="", confidence=1.0, source_id=None):
    fact_id = f"fact-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO facts (id, content, source_id, source_url, source_title, source_date,
                              ingestion_date, category, location, confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (fact_id, content, source_id, source_url, source_title, source_date,
              _now(), category, location, confidence))
        conn.commit()
    return fact_id
```

**AFTER:**
```python
def insert_fact(content, source_url="", source_title="", source_date="",
                category="general", location="", confidence=1.0, source_id=None,
                verbatim_quote="", chunk_index=0):
    fact_id = f"fact-{_uuid()}"
    with db_conn() as conn:
        conn.execute("""
            INSERT INTO facts (id, content, source_id, source_url, source_title, source_date,
                              ingestion_date, category, location, confidence,
                              verbatim_quote, chunk_index)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (fact_id, content, source_id, source_url, source_title, source_date,
              _now(), category, location, confidence, verbatim_quote, chunk_index))
        conn.commit()
    return fact_id
```

---

### Step 3 — Update `prompts/fact_extractor.md`

**File:** `prompts/fact_extractor.md`  
**Replace the entire file content with:**

```markdown
You are a fact extractor for a Bangalore real estate knowledge base.

Given a chunk of research text, extract individual factual claims. For each fact, output:
- statement: the fact as stated in the text. Preserve key numbers, dates, qualifiers, and units exactly as written. Do NOT paraphrase or summarise — if the text says "22% YoY in Q3 2025", keep that exact phrasing.
- verbatim_quote: copy the exact sentence or sentences from the chunk that contain this fact. Do not modify or shorten these. If a fact spans two sentences, include both.
- entities: any locations, prices, dates, organizations mentioned
- category: property | legal | finance | lifestyle | infrastructure | demographic | other
- confidence: 0.0-1.0 based on how specific and verifiable the fact is
- citation_hint: if the chunk mentions a source (URL, report, year), capture it
- numeric_values: any numbers in the fact (with units)

Extract ALL claims the researcher made. Do not drop a claim just because it lacks numbers.
Only drop: pure filler ("this is a great area"), obvious marketing adjectives with no content, or sentences that repeat an already-extracted fact verbatim.

Output ONLY a JSON object with shape:
{
  "facts": [
    {
      "statement": "The factual claim here, preserving exact numbers and dates.",
      "verbatim_quote": "The exact original sentence(s) from the chunk.",
      "entities": {"locations": ["HSR Layout"], "amounts": [], "orgs": []},
      "category": "property",
      "confidence": 0.85,
      "citation_hint": "Source mention if any",
      "numeric_values": [{"value": 28000, "unit": "INR/month"}]
    }
  ]
}

If the chunk has no extractable facts, return {"facts": []}.
```

---

### Step 4 — Update `ingestion/pipeline.py` to extract and store verbatim_quote

**File:** `ingestion/pipeline.py`  
**Location:** The fact extraction loop, around line 173. Find the block that processes each `fact` from `parsed.get("facts", [])`.

**BEFORE** (lines ~185–228, the inner fact processing loop):
```python
            for fact in facts:
                statement = fact.get("statement", "").strip()
                if not statement or len(statement) < 20:
                    continue
                if _fact_already_exists(statement):
                    duplicates += 1
                    continue

                category = fact.get("category", "general")
                entities = fact.get("entities", {})
                locations = entities.get("locations", [])
                location_str = locations[0] if locations else (topic if topic else "")

                fact_id = insert_fact(
                    content=statement,
                    source_id=source_id,
                    source_url=source_url,
                    source_title=p.name,
                    category=category,
                    location=location_str,
                    confidence=fact.get("confidence", 0.8),
                )

                # Embed in ChromaDB
                store_fact_embedding(
                    fact_id, statement,
                    metadata={
                        "category": category,
                        "location": location_str,
                        "source": p.name,
                    },
                )
```

**AFTER:**
```python
            for fact in facts:
                statement = fact.get("statement", "").strip()
                if not statement or len(statement) < 10:
                    continue
                if _fact_already_exists(statement):
                    duplicates += 1
                    continue

                category = fact.get("category", "general")
                entities = fact.get("entities", {})
                locations = entities.get("locations", [])
                location_str = locations[0] if locations else (topic if topic else "")
                verbatim = fact.get("verbatim_quote", "").strip()

                fact_id = insert_fact(
                    content=statement,
                    source_id=source_id,
                    source_url=source_url,
                    source_title=p.name,
                    category=category,
                    location=location_str,
                    confidence=fact.get("confidence", 0.8),
                    verbatim_quote=verbatim,
                    chunk_index=i,
                )

                # Embed in ChromaDB — include verbatim_quote in metadata for retrieval
                store_fact_embedding(
                    fact_id, statement,
                    metadata={
                        "category": category,
                        "location": location_str,
                        "source": p.name,
                        "verbatim_quote": verbatim[:500],  # ChromaDB metadata has size limits
                        "chunk_index": i,
                    },
                )
```

Note: the minimum statement length is reduced from 20 to 10 characters because non-numeric facts are now preserved and some may be shorter.

---

### Step 5 — Also update the inline `FACT_EXTRACTION_SYSTEM` in `ingestion/pipeline.py`

This inline fallback constant is used if the prompt file is missing. Update it to match the new prompt.

**File:** `ingestion/pipeline.py`  
**Location:** Lines 40–68, the `FACT_EXTRACTION_SYSTEM` string.

**BEFORE:**
```python
FACT_EXTRACTION_SYSTEM = """You are a fact extractor for a Bangalore real estate knowledge base.

Given a chunk of research text, extract individual factual claims. For each fact, output:
- statement: the fact, paraphrased to ~1 sentence
...
```

**AFTER:**
```python
FACT_EXTRACTION_SYSTEM = """You are a fact extractor for a Bangalore real estate knowledge base.

Given a chunk of research text, extract individual factual claims. For each fact, output:
- statement: the fact as stated in the text. Preserve exact numbers, dates, qualifiers. Do NOT paraphrase.
- verbatim_quote: the exact original sentence(s) from the chunk that state this fact.
- entities: any locations, prices, dates, organizations mentioned
- category: property | legal | finance | lifestyle | infrastructure | demographic | other
- confidence: 0.0-1.0 based on how specific and verifiable the fact is
- citation_hint: if the chunk mentions a source (URL, report, year), capture it
- numeric_values: any numbers in the fact (with units)

Extract ALL claims. Only drop pure filler or repeated claims.

Output ONLY a JSON object with shape:
{
  "facts": [
    {
      "statement": "...",
      "verbatim_quote": "The exact original sentence(s).",
      "entities": {"locations": [...], "amounts": [...], "orgs": [...]},
      "category": "property",
      "confidence": 0.85,
      "citation_hint": "optional source mention",
      "numeric_values": [{"value": 28000, "unit": "INR/month"}]
    }
  ]
}

If the chunk has no extractable facts, return {"facts": []}.
"""
```

---

## Test to Run

Create `tests/test_fix_f1_verbatim.py`:

```python
"""
F1 test: Verify that ingested facts store verbatim_quote.
Requires: database initialized, ChromaDB initialized.
No real LLM calls if ChromaDB skips on empty collection.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, db_conn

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

print("=== F1 Test: verbatim_quote storage ===\n")

# 1. Schema check — new columns exist
with db_conn() as conn:
    cols = [row[1] for row in conn.execute("PRAGMA table_info(facts)").fetchall()]
check("verbatim_quote column exists", "verbatim_quote" in cols)
check("chunk_index column exists", "chunk_index" in cols)

# 2. insert_fact accepts and stores verbatim_quote
test_verbatim = "The average 2BHK rent in HSR Layout was ₹28,000 per month as of Q3 2025."
test_statement = "HSR Layout 2BHK average rent is ₹28,000 per month (Q3 2025)."

fid = insert_fact(
    content=test_statement,
    source_url="https://test.com",
    source_title="test_doc.md",
    category="property",
    location="HSR Layout",
    confidence=0.9,
    verbatim_quote=test_verbatim,
    chunk_index=3,
)
check("insert_fact returns a fact_id", fid is not None and fid.startswith("fact-"))

# 3. Get the fact and verify the new fields
fact = get_fact_by_id(fid)
check("verbatim_quote is stored correctly", fact.get("verbatim_quote") == test_verbatim,
      f"got: {fact.get('verbatim_quote')!r}")
check("chunk_index is stored correctly", fact.get("chunk_index") == 3,
      f"got: {fact.get('chunk_index')!r}")
check("content is the statement (not verbatim)", fact.get("content") == test_statement)

# 4. Old calls without verbatim_quote still work (backwards compat)
fid2 = insert_fact(
    content="Test backwards compat fact — no verbatim.",
    source_url="",
    source_title="test_doc2.md",
)
fact2 = get_fact_by_id(fid2)
check("Old insert_fact call (no verbatim) still works", fid2 is not None)
check("verbatim_quote defaults to empty string", fact2.get("verbatim_quote") == "")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM facts WHERE id IN (?, ?)", (fid, fid2))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F1 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F1 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f1_verbatim.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| facts.content | paraphrase | statement (verbatim-preserved, no paraphrase) |
| facts.verbatim_quote | column missing | exact original sentence(s) from research doc |
| facts.chunk_index | column missing | which chunk (0-indexed) produced this fact |
| ChromaDB metadata | source, category, location | + verbatim_quote[:500], chunk_index |
| Existing facts | verbatim_quote = '' | unchanged (old rows get empty string via migration) |
| Dedup logic | unchanged | unchanged |
| insert_fact() signature | positional args | new keyword args with defaults (backwards compatible) |
