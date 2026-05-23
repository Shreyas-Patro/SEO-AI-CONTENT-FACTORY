"""
Phase 6 test: Verify article representation includes headings + first + last chunk.
No API calls. Uses mock objects only.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  [PASS] {label}")
        passed += 1
    else:
        print(f"  [FAIL] {label} {detail}")
        failed += 1

print("=== Phase 6 Test: Article Representation ===\n")

import inspect
from link_engine.stages.embed import _build_representation_text, _compute_rep_hash

# Test 1: Source uses headings
source = inspect.getsource(_build_representation_text)
check("_build_representation_text uses chunk.heading",
      ".heading" in source,
      f"-- 'heading' not found in function source")

# Test 2: Source uses last chunk
check("_build_representation_text uses last chunk (sorted_chunks[-1])",
      "sorted_chunks[-1]" in source or "[-1]" in source,
      f"-- last chunk not referenced")

# Test 3: Rep hash uses v2 prefix
from hashlib import md5
hash_returned = _compute_rep_hash("test content", "all-mpnet-base-v2")
expected_v2 = md5(f"repv2:all-mpnet-base-v2::test content".encode()).hexdigest()
expected_v1 = md5(f"all-mpnet-base-v2::test content".encode()).hexdigest()
check("Rep hash uses v2 prefix (invalidates old embeddings)",
      hash_returned == expected_v2,
      f"-- returned={hash_returned[:8]}, expected_v2={expected_v2[:8]}")
check("Rep hash v2 differs from v1",
      expected_v2 != expected_v1,
      f"-- v1 and v2 are identical")

# Test 4: Mock article — representation includes headings, first, and last chunk
class MockChunk:
    def __init__(self, heading, text, position_index):
        self.heading = heading
        self.text = text
        self.position_index = position_index

class MockArticle:
    def __init__(self, title, chunks):
        self.title = title
        self.chunks = chunks

chunks = [
    MockChunk("Introduction", "This is the intro paragraph about HSR Layout overview.", 0),
    MockChunk("Property Prices", "Property prices in HSR Layout range from Rs 7,000 to Rs 10,000 per sq ft.", 1),
    MockChunk("Connectivity", "HSR Layout is well connected via Outer Ring Road and metro.", 2),
    MockChunk("Schools", "Top schools include National Public School and Cambridge.", 3),
    MockChunk("Conclusion", "HSR Layout is a prime locality for families and professionals.", 4),
]
article = MockArticle("HSR Layout Complete Guide", chunks)

rep_text = _build_representation_text(article)

check("Representation includes article title",
      "HSR Layout Complete Guide" in rep_text)
check("Representation includes heading names",
      "Property Prices" in rep_text and "Connectivity" in rep_text,
      f"-- headings not in rep_text")
check("Representation includes intro text (first chunk)",
      "intro paragraph" in rep_text,
      f"-- intro not in rep_text")
check("Representation includes conclusion text (last chunk)",
      "prime locality" in rep_text,
      f"-- last chunk not in rep_text")
check("Middle chunk body text is NOT in representation (only headings for those)",
      "Cambridge" not in rep_text,
      f"-- middle chunk body text leaked into rep")

# Test 5: Single-chunk article (no crash, no last-chunk duplication)
single_chunk = MockArticle("Solo Article", [MockChunk("Main", "Only chunk.", 0)])
rep_single = _build_representation_text(single_chunk)
check("Single-chunk article includes title and chunk text",
      "Solo Article" in rep_single and "Only chunk" in rep_single)
check("Single-chunk article does not duplicate content",
      rep_single.count("Only chunk.") == 1,
      f"-- text duplicated: {rep_single.count('Only chunk.')} times")

# Test 6: No-chunk article (no crash)
no_chunk = MockArticle("Empty Article", [])
rep_empty = _build_representation_text(no_chunk)
check("No-chunk article returns title only (no crash)",
      "Empty Article" in rep_empty and len(rep_empty.strip()) > 0)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 6 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 6 TEST PASSED -- safe to commit")
