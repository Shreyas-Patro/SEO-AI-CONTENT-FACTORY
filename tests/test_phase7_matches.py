"""
Phase 7 test: Verify match limits are updated in config and match.py reads them.
No API calls. Inspects config values and match.py source.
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

print("=== Phase 7 Test: Match Quantity Limits ===\n")

# Test 1: Config values updated
import link_engine.config as le_cfg
le_cfg._config = None  # clear singleton cache to force reload
cfg = le_cfg.get_config()

check("max_links_per_article is 10 (was 6)",
      cfg.get("max_links_per_article") == 10,
      f"-- got {cfg.get('max_links_per_article')}")

check("top_n_matches is 15 (was 8)",
      cfg.get("top_n_matches") == 15,
      f"-- got {cfg.get('top_n_matches')}")

check("max_links_per_pair is 2 (new config key)",
      cfg.get("max_links_per_pair") == 2,
      f"-- got {cfg.get('max_links_per_pair')}")

# Test 2: match.py source uses per_pair_count (not seen_pairs set)
import inspect
from link_engine.stages import match as match_module
source = inspect.getsource(match_module.compute_matches)

check("compute_matches uses per_pair_count (not seen_pairs set)",
      "per_pair_count" in source,
      f"-- still uses 'seen_pairs'? {'seen_pairs' in source}")

check("seen_pairs = set() is removed from compute_matches",
      "seen_pairs = set()" not in source,
      f"-- seen_pairs = set() still present")

check("max_links_per_pair read in compute_matches",
      "max_links_per_pair" in source,
      f"-- max_links_per_pair not referenced in compute_matches")

# Test 3: Per-pair limit check uses per_pair_count.get()
check("Per-pair limit checked with per_pair_count.get(pair_key",
      "per_pair_count.get(pair_key" in source,
      f"-- pair limit check pattern not found")

# Test 4: per_pair_count is incremented (not just added to a set)
check("per_pair_count is incremented after each match",
      "per_pair_count[pair_key] = per_pair_count.get(pair_key, 0) + 1" in source,
      f"-- increment expression not found")

# Test 5: Both existing-match and new-match branches update per_pair_count
# Count how many times the increment expression appears (should be 2: existing + new)
increment_count = source.count("per_pair_count[pair_key] = per_pair_count.get(pair_key, 0) + 1")
check("per_pair_count incremented in both existing-match and new-match branches",
      increment_count >= 2,
      f"-- found {increment_count} increment(s), expected 2")

# Test 6: Default fallback values in code match config
check("max_links_per_article default in code is 10",
      "max_links_per_article', 10)" in source or "max_links_per_article\", 10)" in source,
      f"-- default not updated in get() call")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 7 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 7 TEST PASSED -- safe to commit")
