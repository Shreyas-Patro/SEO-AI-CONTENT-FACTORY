"""
F8 test: Verify chunk size defaults and table preprocessing.
Run from project root: python tests/test_fix_f8_chunking.py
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

# 1. Default chunk size updated
sig = inspect.signature(chunk_text)
params = sig.parameters
check("chunk_text default chunk_size is 1000",
      params["chunk_size"].default == 1000,
      f"got: {params['chunk_size'].default}")
check("chunk_text default chunk_overlap is 150",
      params["chunk_overlap"].default == 150,
      f"got: {params['chunk_overlap'].default}")

# 2. _preprocess_tables is callable
check("_preprocess_tables function exists", callable(_preprocess_tables))

# 3. Table conversion — basic case
table_input = """Some text before.

| Location    | 2BHK Rent | YoY Change |
|-------------|-----------|------------|
| HSR Layout  | ₹28,000   | +9%        |
| Koramangala | ₹35,000   | +11%       |

Some text after."""

output = _preprocess_tables(table_input)

check("Output contains HSR Layout", "HSR Layout" in output)
check("Output contains rent value 28,000", "28,000" in output)
check("Output contains column header '2BHK Rent'", "2BHK Rent" in output)
check("Output contains YoY value +9%", "+9%" in output)
check("Output contains Koramangala sentence", "Koramangala" in output)
check("Separator row removed (no |---|)", "|---|" not in output and "|---" not in output)
check("Non-table text before preserved", "Some text before." in output)
check("Non-table text after preserved", "Some text after." in output)

# 4. Sentence structure — first column used as location prefix
lines = [l for l in output.split("\n") if "HSR Layout" in l]
check("HSR Layout row is a sentence (ends with .)", len(lines) > 0 and lines[0].endswith("."))

# 5. Plain text passes through unchanged
plain = "Just a regular paragraph with some facts. Rent is ₹28,000."
check("Plain text passes through unchanged", _preprocess_tables(plain) == plain)

# 6. Empty string is safe
check("Empty string is safe", _preprocess_tables("") == "")

# 7. Table with no data rows (header only) doesn't crash
header_only = "| Col A | Col B |\n|-------|-------|"
result = _preprocess_tables(header_only)
check("Header-only table doesn't crash", isinstance(result, str))

# 8. Chunking — ~900-char paragraph stays in one chunk with new 1000-char default
# Use real words so the splitter has valid split points
typical_para = "The average rent in HSR Layout is approximately Rs 28,000 per month. " * 13  # ~910 chars
chunks = chunk_text(typical_para)
check("~900-char paragraph stays in one chunk (size=1000)",
      len(chunks) == 1, f"split into {len(chunks)} chunks")

# 9. Old 500-char default splits the same text (confirms change is meaningful)
chunks_old = chunk_text(typical_para, chunk_size=500, chunk_overlap=50)
check("Old 500-char size splits the same ~900-char text (sanity check)",
      len(chunks_old) > 1, f"split into {len(chunks_old)} chunks")

# 10. pipeline.py calls _preprocess_tables before chunk_text
pipeline_src = open("ingestion/pipeline.py", encoding="utf-8").read()
check("pipeline.py calls _preprocess_tables", "_preprocess_tables" in pipeline_src)
check("pipeline.py passes text_processed to chunk_text",
      "chunk_text(text_processed" in pipeline_src)
check("pipeline.py records table_preprocessing in summary",
      "table_preprocessing" in pipeline_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F8 test failed")
    sys.exit(1)
else:
    print("\nPASS — F8 test passed")
