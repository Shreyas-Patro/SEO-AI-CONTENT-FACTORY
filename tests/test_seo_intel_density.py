"""Unit tests for _density_targets and _build_keyword_plan."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.seo_intelligence_engine import _density_targets, SeoIntelligenceEngine


# ── _density_targets ──────────────────────────────────────────────────────────

def test_high_volume_gives_more_mentions():
    result = _density_targets("restaurants in hsr layout", 33_100, 2000)
    assert result["primary"]["target_count"] >= 6
    assert result["primary"]["per_1000_words"] == 3.0


def test_low_volume_gives_minimum():
    result = _density_targets("why is hsr layout famous", 50, 2000)
    assert result["primary"]["target_count"] == 3
    assert result["primary"]["per_1000_words"] == 1.5


def test_secondary_is_half_primary():
    result = _density_targets("hsr layout rent", 720, 2000)
    primary = result["primary"]["target_count"]
    secondary = result["secondary"]["target_count"]
    assert secondary == max(2, primary // 2)


def test_word_target_recorded():
    result = _density_targets("hsr layout", 1000, 1800)
    assert result["word_target_assumed"] == 1800


# ── _build_keyword_plan ───────────────────────────────────────────────────────

def _make_agent():
    return SeoIntelligenceEngine.__new__(SeoIntelligenceEngine)


def test_build_keyword_plan_selects_highest_volume():
    agent = _make_agent()
    keyword_volumes = {
        "restaurants in hsr layout":   {"avg_monthly_searches": 33100, "volume_range": "10K-100K", "competition": "low"},
        "best restaurants hsr layout": {"avg_monthly_searches": 6600,  "volume_range": "1K-10K",  "competition": "low"},
        "hsr layout flat for sale":    {"avg_monthly_searches": 3600,  "volume_range": "1K-10K",  "competition": "high"},
    }
    keyword_groups = [
        {
            "group_name": "Dining & Entertainment",
            "primary_keyword": "Best restaurants HSR Layout",
            "supporting_keywords": ["HSR Layout cafes", "things to do in HSR Layout"],
        }
    ]
    plan = agent._build_keyword_plan(keyword_volumes, keyword_groups, "HSR Layout")

    assert len(plan["groups"]) == 1
    group = plan["groups"][0]
    assert group["recommended_primary"] == "restaurants in hsr layout"
    assert group["recommended_primary_volume"] == 33100
    assert "Switched from" in group["primary_justification"]


def test_build_keyword_plan_empty_volumes_returns_original():
    agent = _make_agent()
    keyword_groups = [
        {
            "group_name": "Overview",
            "primary_keyword": "Why is HSR Layout famous",
            "supporting_keywords": [],
        }
    ]
    plan = agent._build_keyword_plan({}, keyword_groups, "HSR Layout")
    assert plan["groups"][0]["recommended_primary"] == "Why is HSR Layout famous"
    assert plan["groups"][0]["recommended_primary_volume"] == 0


def test_build_keyword_plan_top_keywords_sorted():
    agent = _make_agent()
    keyword_volumes = {
        "kw_low":  {"avg_monthly_searches": 100,  "volume_range": "100-1K",  "competition": "low"},
        "kw_high": {"avg_monthly_searches": 5000, "volume_range": "1K-10K",  "competition": "high"},
        "kw_mid":  {"avg_monthly_searches": 1000, "volume_range": "1K-10K",  "competition": "medium"},
    }
    plan = agent._build_keyword_plan(keyword_volumes, [], "test")
    volumes = [kw["volume"] for kw in plan["top_keywords_by_volume"]]
    assert volumes == sorted(volumes, reverse=True)
