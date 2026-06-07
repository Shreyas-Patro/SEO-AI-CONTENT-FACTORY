# Fix F8 — Improve Chunk Size and Add Table-to-Sentence Preprocessing
**Priority:** P2  
**Audit Finding:** Issue A1, A5  
**Files Changed:** `ingestion/chunk.py`, `ingestion/pipeline.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 30 minutes  
**Depends On:** Nothing — fully independent

---

## Problem

Two separate problems:

**A1 — Chunk size is too small:** `chunk_text()` defaults to `chunk_size=500, chunk_overlap=50` (about 80-100 words). Real estate research docs have paragraphs of 150-200 words and tables spanning multiple lines. At 500 chars, facts lose their surrounding context.

**A5 — Tables are mangled:** Markdown tables split across chunks lose their column headers. A row like `| HSR Layout | ₹28,000 | +9% |` in chunk N+1 has no idea that those columns are "Location | 2BHK Rent | YoY Change" from chunk N. The LLM extractor cannot extract a useful fact from a headerless table row.

---

## Changes

### Step 1 — Fix default chunk size in `ingestion/chunk.py`

**File:** `ingestion/chunk.py`  
**Location:** `chunk_text()` function, line 8.

**BEFORE:**
```python
def chunk_text(text, chunk_size=500, chunk_overlap=50):
    """Split text into semantically meaningful chunks."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " "],
        length_function=len,
    )
    chunks = splitter.split_text(text)
    return chunks
```

**AFTER:**
```python
def chunk_text(text, chunk_size=1000, chunk_overlap=150):
    """Split text into semantically meaningful chunks.
    
    Default 1000 chars / 150 overlap — handles typical research doc paragraphs
    (150-200 words) without cutting facts mid-sentence.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " "],
        length_function=len,
    )
    chunks = splitter.split_text(text)
    return chunks
```

---

### Step 2 — Add table preprocessing to `ingestion/pipeline.py`

**File:** `ingestion/pipeline.py`  
**Location:** Add a new function at the top level (after the constants, before `_fact_already_exists()`), around line 90.

Add this function:

```python
def _preprocess_tables(text: str) -> str:
    """
    Convert markdown tables to sentence form before chunking.
    
    Problem: character-based chunking splits table rows from their headers.
    Fix: convert each data row to a natural-language sentence that includes
    the column name, so the fact is self-contained in one chunk.
    
    Example input:
        | Location    | 2BHK Rent | YoY Change |
        |-------------|-----------|------------|
        | HSR Layout  | ₹28,000   | +9%        |
        | Koramangala | ₹35,000   | +11%       |
    
    Example output:
        In HSR Layout: 2BHK Rent is ₹28,000, YoY Change is +9%.
        In Koramangala: 2BHK Rent is ₹35,000, YoY Change is +11%.
    """
    import re

    lines = text.split("\n")
    result_lines = []
    table_headers = []
    in_table = False

    for line in lines:
        stripped = line.strip()

        # Detect table header row (starts with |, not a separator row)
        if stripped.startswith("|") and not re.match(r"^\|[-| :]+\|$", stripped):
            cells = [c.strip() for c in stripped.split("|") if c.strip()]
            if not in_table:
                # This is the header row
                table_headers = cells
                in_table = True
            else:
                # This is a data row
                if len(cells) == len(table_headers) and table_headers:
                    # Build a sentence: "In {col0}: {col1} is {val1}, {col2} is {val2}."
                    parts = []
                    for i, (header, val) in enumerate(zip(table_headers, cells)):
                        if i == 0:
                            parts.append(f"In {val}:")
                        else:
                            parts.append(f"{header} is {val}")
                    result_lines.append(" ".join(parts[:1]) + " " + ", ".join(parts[1:]) + ".")
                elif cells:
                    # Fallback: join cells with their headers if count mismatch
                    pairs = [f"{h}: {v}" for h, v in zip(table_headers, cells)]
                    result_lines.append(" | ".join(pairs))
        elif re.match(r"^\|[-| :]+\|$", stripped):
            # This is the separator row (|---|---|) — skip it
            continue
        else:
            # Not a table line
            if in_table:
                in_table = False
                table_headers = []
            result_lines.append(line)

    return "\n".join(result_lines)
```

---

### Step 3 — Call `_preprocess_tables()` in `ingest_document()` before chunking

**File:** `ingestion/pipeline.py`  
**Location:** Stage 2 (Chunk), around line 149. Currently just `chunks = chunk_text(text, ...)`.

**BEFORE:**
```python
    # ─── Stage 2: Chunk ───────────────────────────────────────────────────
    _progress("chunk", 0)
    chunks = chunk_text(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    summary["stages"]["chunk"] = {"chunk_count": len(chunks)}
    _progress("chunk", 100)
```

**AFTER:**
```python
    # ─── Stage 2: Chunk ───────────────────────────────────────────────────
    _progress("chunk", 0)
    # Pre-process tables: convert to sentence form so columns aren't split from headers
    text_processed = _preprocess_tables(text)
    if len(text_processed) != len(text):
        print(f"  Table preprocessing: {len(text)} → {len(text_processed)} chars")
    chunks = chunk_text(text_processed, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    summary["stages"]["chunk"] = {
        "chunk_count": len(chunks),
        "table_preprocessing": len(text_processed) != len(text),
    }
    _progress("chunk", 100)
```

---

## Test to Run

Create `tests/test_fix_f8_chunking.py`:

```python
"""
F8 test: Verify chunk size defaults and table preprocessing.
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

print("=== F8 Test: Chunk Size and Table Preprocessing ===\n")

import inspect
from ingestion.chunk import chunk_text
from ingestion.pipeline import _preprocess_tables

# 1. Default chunk size is now 1000
sig = inspect.signature(chunk_text)
params = sig.parameters
check("chunk_text default chunk_size is 1000", 
      params["chunk_size"].default == 1000,
      f"got: {params['chunk_size'].default}")
check("chunk_text default chunk_overlap is 150",
      params["chunk_overlap"].default == 150,
      f"got: {params['chunk_overlap'].default}")

# 2. Table preprocessing exists
check("_preprocess_tables function exists", callable(_preprocess_tables))

# 3. Table preprocessing converts headers correctly
table_input = """Some text before.

| Location    | 2BHK Rent | YoY Change |
|-------------|-----------|------------|
| HSR Layout  | ₹28,000   | +9%        |
| Koramangala | ₹35,000   | +11%       |

Some text after."""

output = _preprocess_tables(table_input)

check("Output contains HSR Layout sentence", "HSR Layout" in output)
check("Output contains rent value", "₹28,000" in output or "28,000" in output)
check("Output contains column header", "2BHK Rent" in output)
check("Output contains YoY Change", "YoY Change" in output or "+9%" in output)
check("Separator row removed (no |---|)", "|---|" not in output and "|---" not in output)
check("Non-table text preserved", "Some text before." in output and "Some text after." in output)

# 4. No table in text passes through unchanged
plain = "Just a regular paragraph with some facts. Rent is ₹28,000."
check("Plain text passes through unchanged", _preprocess_tables(plain) == plain)

# 5. Chunking a typical paragraph stays in one chunk
typical_para = "A" * 900  # 900 chars should be in a single 1000-char chunk
chunks = chunk_text(typical_para)
check("900-char paragraph stays in one chunk", len(chunks) == 1,
      f"split into {len(chunks)} chunks")

# 6. Old 500-char default would have split this — verify the new behavior
chunks_old_size = chunk_text(typical_para, chunk_size=500, chunk_overlap=50)
check("Old 500-char size splits the same text", len(chunks_old_size) > 1,
      "(sanity check that we changed something meaningful)")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F8 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F8 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f8_chunking.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| Default chunk_size | 500 chars (~80 words) | 1000 chars (~160 words) |
| Default chunk_overlap | 50 chars | 150 chars |
| Markdown tables | Split across chunks, headers lost | Converted to sentences before chunking |
| Non-table text | Unchanged | Unchanged |
| Number of chunks per doc | More (smaller chunks) | Fewer (larger chunks) — means fewer LLM extraction calls |
| Extraction cost | Higher per doc | Lower (fewer chunks) |
| Fact quality for tables | Very poor | Each row is a self-contained sentence |
