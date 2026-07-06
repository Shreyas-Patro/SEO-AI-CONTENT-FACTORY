# tests/test_faq_architect_paa.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.faq_architect import _relevant_paa_for_article

RAW_PAA = [
    "Is Sobha a good builder in Bangalore?",
    "What is the average rent in HSR Layout?",
    "How to register a sale deed in Bangalore?",
]


def test_matches_paa_by_title_overlap():
    result = _relevant_paa_for_article(
        RAW_PAA, "Is Sobha a Good Builder? Complete Credibility Analysis", "is Sobha a good builder"
    )
    assert "Is Sobha a good builder in Bangalore?" in result


def test_matches_paa_by_keyword_overlap():
    result = _relevant_paa_for_article(RAW_PAA, "HSR Layout Rent Guide", "HSR Layout average rent")
    assert "What is the average rent in HSR Layout?" in result


def test_unrelated_article_gets_no_matches():
    result = _relevant_paa_for_article(RAW_PAA, "Unrelated Topic About Parking", "parking rates")
    assert result == []


def test_handles_dict_shaped_paa_entries():
    dict_paa = [{"question": "Is Sobha a good builder in Bangalore?"}]
    result = _relevant_paa_for_article(
        dict_paa, "Is Sobha a Good Builder? Complete Credibility Analysis", "is Sobha a good builder"
    )
    assert result == ["Is Sobha a good builder in Bangalore?"]


def test_caps_at_eight_results():
    many = [f"Is Bangalore metro station {i} well connected?" for i in range(20)]
    result = _relevant_paa_for_article(many, "Bangalore Metro Guide", "Bangalore metro stations")
    assert len(result) <= 8
    assert len(result) > 0
