# tests/test_seo_compliance_checks.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.seo_brief import check_semantic_coverage
from agents.brand_auditor import _score_seo_compliance
from agents.seo_intelligence_engine import _infer_schema_type


def test_check_semantic_coverage_relocated_and_unchanged():
    keywords = {"lsi": ["metro connectivity", "rental yield"], "secondary": ["2 BHK"]}
    text = "This 2 BHK flat has great metro connectivity to the city."
    result = check_semantic_coverage(text, keywords)
    assert result["coverage_pct"] == 67  # 2 of 3 present (rental yield missing)
    assert "rental yield" in result["missing_terms"]


def test_score_seo_compliance_full_marks():
    seo_brief = {"paa_questions_to_answer": ["What is the rent in HSR Layout?"]}
    keywords = {"primary": "HSR Layout rent", "lsi": [], "secondary": []}
    content = (
        "# HSR Layout Rent Guide\n\n"
        "HSR Layout rent for a 2 BHK ranges from Rs 22,000 to Rs 35,000 per month.\n\n"
        "## What is the rent in HSR Layout?\n\nRents vary by block and floor."
    )
    result = _score_seo_compliance(content, keywords, seo_brief)
    assert result["seo_score"] == 1.0
    assert result["paa_coverage_pct"] == 100
    assert result["keyword_in_opening"] is True


def test_score_seo_compliance_penalizes_missing_paa_and_keyword():
    seo_brief = {"paa_questions_to_answer": ["What is the rent in HSR Layout?"]}
    keywords = {"primary": "HSR Layout rent", "lsi": [], "secondary": []}
    content = "# A Guide to Bangalore Real Estate\n\nBangalore has many neighbourhoods worth exploring."
    result = _score_seo_compliance(content, keywords, seo_brief)
    assert result["seo_score"] < 1.0
    assert result["paa_coverage_pct"] == 0
    assert result["keyword_in_opening"] is False


def test_schema_classifier_broadened_beyond_generic_article_default():
    # Confirms fix: query shapes that previously fell through to the generic
    # "Article" default now map to something more specific. Plain
    # informational guides ("HSR Layout rent guide") correctly stay
    # "Article" -- that's not a bug, Article is the right type for
    # non-sequential, non-list, non-FAQ informational content.
    assert _infer_schema_type("documents required for khata transfer") == "FAQPage"
    assert _infer_schema_type("best localities to invest in Bangalore") == "ItemList"
    assert _infer_schema_type("guide to registering property in Bangalore") == "HowTo"
