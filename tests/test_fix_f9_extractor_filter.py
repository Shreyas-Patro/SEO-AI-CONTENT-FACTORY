"""
F9 test: Verify the extractor does not drop non-numeric facts.
Run from project root: python tests/test_fix_f9_extractor_filter.py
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


print("=== F9 Test: Softened Extractor Filter ===\n")

# 1. prompts/fact_extractor.md checks
prompt_path = "prompts/fact_extractor.md"
check("fact_extractor.md exists", os.path.exists(prompt_path))

if os.path.exists(prompt_path):
    content = open(prompt_path, encoding="utf-8").read()
    cl = content.lower()

    check("Prompt says 'ALWAYS extract'", "always extract" in cl)
    check("Prompt mentions schools as ALWAYS example", "school" in cl)
    check("Prompt mentions hospitals as ALWAYS example", "hospital" in cl)
    check("Prompt mentions connectivity/travel times", "travel time" in cl or "connectivity" in cl)

    # Drop clause must say "Only drop" (minimal), not old aggressive phrasing
    check("Prompt has minimal Drop clause ('Only drop')", "only drop" in cl)
    for bad in ["marketing language", "vague claims", "facts with no specifics",
                "paraphrased to ~1 sentence"]:
        check(f"Old aggressive drop phrase removed: '{bad}'", bad not in cl)

    # Prompt says "Do NOT paraphrase" — the word 'paraphrase' is present but as a prohibition
    check("Prompt prohibits paraphrasing ('do not paraphrase')", "do not paraphrase" in cl)

    # Category guide present in prompt file
    check("Prompt has Category guide", "category guide" in cl)
    check("Category guide covers lifestyle (schools/hospitals)", "lifestyle" in cl)
    check("Category guide covers infrastructure (metro/roads)", "infrastructure" in cl)

# 2. Minimum statement length is 10 in pipeline.py
pipeline_src = open("ingestion/pipeline.py", encoding="utf-8").read()
check("pipeline uses len(statement) < 10", "< 10" in pipeline_src)
check("pipeline does NOT use len(statement) < 20", "< 20" not in pipeline_src)

# 3. Inline FACT_EXTRACTION_SYSTEM has category guide and ALWAYS extract
check("Inline FACT_EXTRACTION_SYSTEM has ALWAYS extract", "ALWAYS extract" in pipeline_src)
check("Inline FACT_EXTRACTION_SYSTEM has Category guide", "Category guide" in pipeline_src)
check("Inline constant mentions lifestyle category", "lifestyle" in pipeline_src)
check("Inline constant mentions infrastructure category", "infrastructure" in pipeline_src)

# 4. Old aggressive drop phrases not in pipeline inline constant
for bad in ["Marketing language", "vague claims", "Facts with no specifics"]:
    check(f"Inline constant lacks old drop phrase '{bad}'", bad not in pipeline_src)

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("\nFAIL — F9 test failed")
    sys.exit(1)
else:
    print("\nPASS — F9 test passed")
