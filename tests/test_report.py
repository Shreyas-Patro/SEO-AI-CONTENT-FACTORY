import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_report_generates():
    from tests import report_generator
    fake_results = [{
        "config_name": "baseline", "group": "model_variants", "status": "completed",
        "total_cost_usd": 0.12, "total_duration_seconds": 180, "total_llm_calls": 15,
        "total_tokens_in": 20000, "total_tokens_out": 5000, "total_serp_calls": 0,
        "agent_metrics": {},
        "writer_input_snapshot": {
            "seo_brief_present": True, "faq_count": 5, "competitor_signals_in_brief": True,
            "keyword_density_plan_present": True, "word_count_target": 1100,
            "outline_sections": 9, "paa_questions_in_brief": 5,
        },
        "article": {
            "word_count": 1087, "content_md": "# HSR Layout\n\nTest article.",
            "brand_tone_score": 82, "fact_check_score": 91, "readability_score": 78,
            "meta_title": "HSR Layout Guide", "meta_description": "...", "faq_count": 5,
        },
        "judge": {
            "total_score": 78,
            "article_quality": {"h2_structure": 8, "keyword_density": 7, "data_richness": 8,
                                "paa_coverage": 7, "tone_compliance": 8, "subtotal": 38},
            "input_utilisation": {"seo_brief_followed": True, "competitor_signals_used": True,
                                  "trend_data_used": True, "faq_data_incorporated": True,
                                  "research_prompt_followed": False, "subtotal": 40},
            "verdict": "Strong article with good keyword coverage.",
        },
    }]
    html = report_generator.generate_report(fake_results)
    assert "<title>Sensitivity Test Report" in html, "Missing <title>Sensitivity Test Report"
    assert "baseline" in html, "Config name 'baseline' not found in output"
    assert len(html) > 5000, f"HTML too short: {len(html)} chars"
    print(f"PASS: report generated ({len(html)} chars)")


def test_empty_results():
    from tests import report_generator
    html = report_generator.generate_report([])
    assert "No results yet" in html, "Empty-results fallback missing"
    print("PASS: empty results handled gracefully")


if __name__ == "__main__":
    test_report_generates()
    test_empty_results()
