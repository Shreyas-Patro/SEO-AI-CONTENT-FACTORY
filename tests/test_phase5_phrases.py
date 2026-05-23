"""
Phase 5 test: Verify phrase extraction covers full article body and targets 12-20 phrases.
No API calls — inspects source code and cache key logic only.
"""
import sys, os, json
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

print("=== Phase 5 Test: Link Engine Phrase Extraction ===\n")

import inspect
import link_engine.stages.extract_phrases as ep_mod
from link_engine.stages.extract_phrases import SYSTEM_PROMPT, compute_extraction_cache_key

source = inspect.getsource(ep_mod)

# Test 1: SYSTEM_PROMPT requests 12-20 phrases
check("SYSTEM_PROMPT requests 12 to 20 phrases (not 5 to 10)",
      "12 to 20" in SYSTEM_PROMPT,
      f"-- found '5 to 10': {'5 to 10' in SYSTEM_PROMPT}")

check("SYSTEM_PROMPT does not still say '5 to 10'",
      "5 to 10" not in SYSTEM_PROMPT,
      f"-- old count still present")

# Test 2: SYSTEM_PROMPT includes full-article and location instructions
check("SYSTEM_PROMPT includes full-article coverage instruction",
      "FULL article" in SYSTEM_PROMPT or "all major sections" in SYSTEM_PROMPT,
      f"-- full-article instruction missing")

check("SYSTEM_PROMPT includes location-specific phrase instruction",
      "location" in SYSTEM_PROMPT.lower() or "named place" in SYSTEM_PROMPT,
      f"-- location instruction missing")

# Test 3: Cache key is v2
from hashlib import md5
key_returned = compute_extraction_cache_key("abc123hash", "claude-haiku")
key_v1 = md5(f"extract_v1:claude-haiku:abc123hash".encode()).hexdigest()
key_v2 = md5(f"extract_v2:claude-haiku:abc123hash".encode()).hexdigest()
check("Cache key uses v2 (old v1 caches will be regenerated)",
      key_returned == key_v2,
      f"-- returned={key_returned[:8]}, v2_expected={key_v2[:8]}")
check("Cache key v2 differs from v1",
      key_v2 != key_v1,
      f"-- v1 and v2 are identical (hash collision?)")

# Test 4: Body truncation is at 12000
check("body_sample uses [:12000]",
      "body[:12000]" in source or "12000" in source,
      f"-- 12000 not found in source")
check("body_sample does NOT use [:4000]",
      "body[:4000]" not in source,
      f"-- still has [:4000]")

# Test 5: max_tokens is 800
check("max_tokens is 800 (not 400)",
      "max_tokens=800" in source or "max_tokens = 800" in source,
      f"-- still 400? {'max_tokens=400' in source}")

# Test 6: User prompt updated to 12-20
check("User prompt asks for 12-20 phrases",
      "12-20" in source or "12 to 20" in source,
      f"-- user prompt count not updated")

# Test 7: Phrase validation still accepts 1-7 words
check("Phrase validation accepts 1-7 words (unchanged)",
      "1 <= len(words) <= 7" in source,
      f"-- word limit filter missing or changed")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 5 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 5 TEST PASSED -- safe to commit")
