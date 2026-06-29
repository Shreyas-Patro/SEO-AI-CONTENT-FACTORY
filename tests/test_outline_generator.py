# tests/test_outline_generator.py
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

MOCK_KEYWORD_MAP = {
    "keyword_groups": [
        {"primary_keyword": "HSR Layout property prices 2026", "est_monthly_searches": 3000},
        {"primary_keyword": "HSR Layout real estate trends", "est_monthly_searches": 800},
    ]
}

MOCK_INTEL_BRIEF = {
    "content_brief_signals": [
        {
            "primary_keyword": "HSR Layout property prices 2026",
            "paa_questions": ["Is HSR Layout good for investment?", "What is average price in HSR Layout?"],
            "aeo_opportunity_score": 65,
        }
    ]
}

def test_slugify():
    from agents.outline_generator import _slugify
    assert _slugify("Why HSR Layout Prices Are Rising in 2026") == "why-hsr-layout-prices-are-rising-in-2026"
    assert _slugify("") == "article"
    assert _slugify("Hello World!") == "hello-world"

def test_build_prompt_contains_title():
    from agents.outline_generator import _build_prompt
    prompt = _build_prompt(
        "Why HSR Layout Prices Are Rising",
        "Focus on IT demand",
        MOCK_KEYWORD_MAP,
        MOCK_INTEL_BRIEF,
    )
    assert "Why HSR Layout Prices Are Rising" in prompt
    assert "Focus on IT demand" in prompt
    assert "HSR Layout property prices 2026" in prompt

def test_build_prompt_includes_paa():
    from agents.outline_generator import _build_prompt
    prompt = _build_prompt(
        "Title", "Brief", MOCK_KEYWORD_MAP, MOCK_INTEL_BRIEF
    )
    assert "Is HSR Layout good for investment?" in prompt

def test_word_count_target_high_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(15000) == 3000

def test_word_count_target_medium_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(3000) == 2500

def test_word_count_target_low_volume():
    from agents.outline_generator import _derive_word_count_target
    assert _derive_word_count_target(200) == 1800

def test_agent_validate_output_rejects_empty_outline():
    from agents.outline_generator import OutlineGeneratorAgent
    from unittest.mock import MagicMock
    agent = OutlineGeneratorAgent.__new__(OutlineGeneratorAgent)
    agent.run_id = "test"
    agent.cluster_id = None
    agent.article_id = None
    agent.tenant_id = "alldoors"
    problems = agent._validate_output({"cluster_id": "cl-1", "article_id": "art-1", "outline": []})
    assert any("outline" in p for p in problems)

def test_agent_validate_output_accepts_valid():
    from agents.outline_generator import OutlineGeneratorAgent
    agent = OutlineGeneratorAgent.__new__(OutlineGeneratorAgent)
    problems = agent._validate_output({
        "cluster_id": "cl-1",
        "article_id": "art-1",
        "outline": ["H2: Intro", "H2: Main", "H2: FAQ"],
        "word_count_target": 2000,
        "article_type": "guide",
    })
    assert problems == []
