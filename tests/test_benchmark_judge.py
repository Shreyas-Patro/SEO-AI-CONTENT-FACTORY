import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_judge_output_schema():
    """Judge returns correct schema shape when llm is mocked."""
    import unittest.mock as mock

    fake_llm_result = {
        "text": json.dumps({
            "article_quality": {
                "h2_structure": 8, "keyword_density": 7, "data_richness": 9,
                "paa_coverage": 7, "tone_compliance": 9, "subtotal": 40
            },
            "input_utilisation": {
                "seo_brief_followed": True, "competitor_signals_used": False,
                "trend_data_used": True, "faq_data_incorporated": True,
                "research_prompt_followed": True, "subtotal": 40
            },
            "total_score": 80,
            "verdict": "Strong article with clear keyword placement."
        }),
        "tokens_in": 500, "tokens_out": 200, "cost_usd": 0.003, "cached": False,
    }

    # Patch llm.call_llm — the judge imports it via `from llm import call_llm`
    # inside the function body, so patching the module attribute is correct.
    with mock.patch("llm.call_llm", return_value=fake_llm_result):
        from tests.benchmark_judge import judge_article
        result = judge_article(
            content_md="# HSR Layout\n\nThis is the hsr layout bangalore guide...",
            writer_input_snapshot={
                "seo_brief_present": True, "faq_count": 5,
                "competitor_signals_in_brief": True,
                "keyword_density_plan_present": True,
                "word_count_target": 1100,
                "outline_sections": 9, "paa_questions_in_brief": 5,
            },
            config_name="test_config",
        )

    # Schema shape checks
    assert "article_quality" in result, "missing article_quality"
    assert "input_utilisation" in result, "missing input_utilisation"
    assert "total_score" in result, "missing total_score"
    assert "model_used" in result, "missing model_used"
    assert "tokens_in" in result, "missing tokens_in"
    assert "tokens_out" in result, "missing tokens_out"
    assert "cost_usd" in result, "missing cost_usd"
    assert "cached" in result, "missing cached"
    assert "verdict" in result, "missing verdict"

    # Subtotal arithmetic checks
    aq = result["article_quality"]
    iu = result["input_utilisation"]

    # article_quality: 8+7+9+7+9 = 40
    expected_aq_subtotal = (
        aq["h2_structure"] + aq["keyword_density"] + aq["data_richness"]
        + aq["paa_coverage"] + aq["tone_compliance"]
    )
    assert aq["subtotal"] == expected_aq_subtotal, (
        f"article_quality subtotal mismatch: got {aq['subtotal']}, expected {expected_aq_subtotal}"
    )

    # input_utilisation: True, False, True, True, True = 4 flags × 10 = 40
    expected_iu_subtotal = sum(
        10 for k in ("seo_brief_followed", "competitor_signals_used", "trend_data_used",
                     "faq_data_incorporated", "research_prompt_followed")
        if iu.get(k)
    )
    assert iu["subtotal"] == expected_iu_subtotal, (
        f"input_utilisation subtotal mismatch: got {iu['subtotal']}, expected {expected_iu_subtotal}"
    )

    # total_score = aq subtotal + iu subtotal
    assert result["total_score"] == aq["subtotal"] + iu["subtotal"], (
        f"total_score mismatch: got {result['total_score']}, "
        f"expected {aq['subtotal'] + iu['subtotal']}"
    )

    # Specific value assertions from the fake result
    assert result["total_score"] == 80, f"expected total_score=80, got {result['total_score']}"
    assert result["article_quality"]["subtotal"] == 40
    assert result["input_utilisation"]["subtotal"] == 40

    # model_used is always JUDGE_MODEL
    from tests.benchmark_judge import JUDGE_MODEL
    assert result["model_used"] == JUDGE_MODEL, (
        f"model_used should be {JUDGE_MODEL}, got {result['model_used']}"
    )

    print("PASS: judge output schema correct")


if __name__ == "__main__":
    test_judge_output_schema()
