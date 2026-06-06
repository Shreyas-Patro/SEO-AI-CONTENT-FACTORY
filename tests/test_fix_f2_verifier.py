"""
F2 test: Verify the redesigned fact_verifier structure.
No real LLM or API calls needed.
Run from project root: python tests/test_fix_f2_verifier.py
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

print("=== F2 Test: Redesigned Fact Verifier ===\n")

# 1. Prompt files exist and have correct content
check("claim_extractor.md exists", os.path.exists("prompts/claim_extractor.md"))
check("fact_verifier.md exists", os.path.exists("prompts/fact_verifier.md"))

if os.path.exists("prompts/fact_verifier.md"):
    fv_content = open("prompts/fact_verifier.md", encoding="utf-8").read()
    check("fact_verifier.md has no 'general knowledge' fallback",
          "general knowledge" not in fv_content)
    check("fact_verifier.md has sourced status",  "sourced" in fv_content)
    check("fact_verifier.md has conflicting status", "conflicting" in fv_content)
    check("fact_verifier.md has unsourced status", "unsourced" in fv_content)

if os.path.exists("prompts/claim_extractor.md"):
    ce_content = open("prompts/claim_extractor.md", encoding="utf-8").read()
    check("claim_extractor.md has claims JSON schema", '"claims"' in ce_content)

# 2. New module-level functions exist
try:
    from agents.fact_verifier import (
        FactVerifierAgent,
        _extract_claims,
        _search_kb_for_claim,
        _verify_batch,
        BATCH_SIZE,
    )
    check("FactVerifierAgent imports", True)
    check("_extract_claims function exists", True)
    check("_search_kb_for_claim function exists", True)
    check("_verify_batch function exists", True)
    check("BATCH_SIZE constant exists", True)
    check("BATCH_SIZE is 5", BATCH_SIZE == 5)
except ImportError as e:
    for label in ["FactVerifierAgent imports", "_extract_claims", "_search_kb_for_claim",
                  "_verify_batch", "BATCH_SIZE constant", "BATCH_SIZE is 5"]:
        check(label, False, str(e))

# 3. Old _chunk_article function is gone
try:
    from agents.fact_verifier import _chunk_article
    check("OLD _chunk_article removed", False, "still exists — should have been removed")
except ImportError:
    check("OLD _chunk_article removed", True)

# 4. _search_kb_for_claim handles empty/unavailable ChromaDB gracefully
try:
    results = _search_kb_for_claim("property prices in HSR Layout", top_k=5)
    check("_search_kb_for_claim returns list", isinstance(results, list))
except Exception as e:
    check("_search_kb_for_claim returns list", False, str(e))

# 5. FactVerifierAgent has correct NAME
check("FactVerifierAgent.NAME is fact_verifier",
      FactVerifierAgent.NAME == "fact_verifier")

# 6. _execute source has no 'general knowledge' or chunk-based approach
import inspect
src = inspect.getsource(FactVerifierAgent._execute)
check("_execute has no 'general knowledge' fallback", "general knowledge" not in src)
check("_execute uses per-claim ChromaDB search", "_search_kb_for_claim" in src)
check("_execute uses batch verification", "_verify_batch" in src)
check("_execute stores flagged_claims", "flagged_claims" in src)
check("_execute computes sourced_pct", "sourced_pct" in src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F2 test failed")
    sys.exit(1)
else:
    print("\nPASS — F2 test passed")
