"""Unit tests for research_prompt_generator and lead_writer keyword plan integration."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.research_prompt_generator import _build_article_seo_brief


_ARTICLE = {
    "db_id": "art-001",
    "title": "Best Restaurants in HSR Layout",
    "type": "spoke",
}

_SIGNAL = {
    "primary_keyword": "best restaurants hsr layout",
    "supporting_keywords": ["hsr layout cafes"],
    "recommended_schema": "ItemList",
    "snippet_format": "bulleted-list",
    "volume": {"avg_monthly_searches": 6600, "volume_range": "1K-10K", "source": "serpapi"},
    "paa_questions_to_answer": ["Where to eat in HSR Layout?"],
    "has_schema_vacuum": True,
    "aeo_opportunity_score": 80,
    "competitor_to_beat": None,
    "keyword_group": "Dining & Entertainment",
}

_GROUP_PLAN = {
    "group_name": "Dining & Entertainment",
    "original_primary": "Best restaurants HSR Layout",
    "recommended_primary": "restaurants in hsr layout",
    "recommended_primary_volume": 33100,
    "primary_justification": "Switched to higher volume keyword (33,100/mo)",
    "secondary_keywords": [
        {"keyword": "best restaurants in hsr layout", "volume": 6600},
    ],
    "long_tail_keywords": [
        {"keyword": "good restaurants in hsr layout for dinner", "volume": 90},
    ],
    "density_targets": {
        "primary":   {"keyword": "restaurants in hsr layout", "target_count": 6, "per_1000_words": 3.0},
        "secondary": {"target_count": 3},
        "lsi":       {"target_count": 1},
        "word_target_assumed": 2000,
    },
}


def test_without_group_plan_keyword_density_plan_is_none():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [])
    assert brief["keyword_density_plan"] is None


def test_with_group_plan_keyword_density_plan_populated():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [], _GROUP_PLAN)
    kdp = brief["keyword_density_plan"]
    assert kdp is not None
    assert kdp["primary_keyword"] == "restaurants in hsr layout"
    assert kdp["primary_volume"] == 33100
    assert kdp["primary_target_count"] == 6
    assert len(kdp["secondary_keywords"]) == 1
    assert kdp["primary_justification"] == "Switched to higher volume keyword (33,100/mo)"


def test_existing_fields_unaffected_by_group_plan():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [], _GROUP_PLAN)
    assert brief["primary_keyword"] == "best restaurants hsr layout"
    assert brief["est_monthly_searches"] == 6600
    assert brief["has_schema_vacuum"] is True


# ── lead_writer._build_keyword_frequency_block ────────────────────────────────

from agents.lead_writer import LeadWriterAgent


def _make_writer():
    return LeadWriterAgent.__new__(LeadWriterAgent)


_KDP = {
    "primary_keyword":      "restaurants in hsr layout",
    "primary_volume":       33100,
    "primary_target_count": 6,
    "primary_justification": "Switched to higher volume (33,100/mo)",
    "secondary_keywords": [
        {"keyword": "best restaurants in hsr layout", "volume": 6600},
    ],
    "long_tail_keywords": [
        {"keyword": "good restaurants in hsr layout for dinner", "volume": 90},
    ],
    "density_targets": {
        "secondary": {"target_count": 3},
        "lsi":       {"target_count": 1},
    },
}

_SEO_BRIEF_WITH_KDP = {"keyword_density_plan": _KDP}
_SEO_BRIEF_WITHOUT  = {"est_monthly_searches": 6600}


def test_keyword_block_uses_kdp_primary_path():
    writer = _make_writer()
    result = writer._build_keyword_frequency_block({}, _SEO_BRIEF_WITH_KDP, 2000)
    assert "data-backed from SerpAPI" in result
    assert '"restaurants in hsr layout": use exactly 6 times' in result
    assert "33,100/mo" in result
    assert "Switched to higher volume" in result


def test_keyword_block_falls_back_when_no_kdp():
    writer = _make_writer()
    kws = {"primary": "hsr layout rent", "secondary": ["hsr layout 2bhk"]}
    result = writer._build_keyword_frequency_block(kws, _SEO_BRIEF_WITHOUT, 2000)
    assert "data-backed" not in result
    assert '"hsr layout rent"' in result


def test_keyword_block_includes_secondary_with_volumes():
    writer = _make_writer()
    result = writer._build_keyword_frequency_block({}, _SEO_BRIEF_WITH_KDP, 2000)
    assert "best restaurants in hsr layout" in result
    assert "6,600/mo" in result
