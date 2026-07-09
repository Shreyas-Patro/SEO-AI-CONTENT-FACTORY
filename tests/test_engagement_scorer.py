# tests/test_engagement_scorer.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.engagement_scorer import (
    BANNED_PHRASES, _deterministic_engagement_signals, score_engagement,
)


def test_banned_phrase_list_is_nonempty():
    assert len(BANNED_PHRASES) >= 5
    assert "in today's fast-paced world" in [p.lower() for p in BANNED_PHRASES]


def test_deterministic_signals_penalize_banned_phrases():
    clean = "HSR Layout rents range from Rs 22,000 to Rs 35,000 for a 2 BHK flat.\n\nMetro connectivity along the Purple Line has pushed demand up 8% since 2024."
    dirty = "In today's fast-paced world, when it comes to renting in HSR Layout, you need to unlock the potential of your budget."
    clean_score = _deterministic_engagement_signals(clean)["deterministic_score"]
    dirty_score = _deterministic_engagement_signals(dirty)["deterministic_score"]
    assert dirty_score < clean_score


def test_deterministic_signals_detect_repetitive_paragraph_openers():
    repetitive = (
        "The rent in HSR Layout is high.\n\n"
        "The rent in Koramangala is higher.\n\n"
        "The rent in Indiranagar is the highest.\n\n"
        "The rent in Whitefield is moderate.\n\n"
        "The rent in Marathahalli is lower."
    )
    signals = _deterministic_engagement_signals(repetitive)
    assert signals["repetitive_openers"] is True


def test_deterministic_signals_no_false_positive_on_varied_openers():
    varied = (
        "HSR Layout rents sit near the top of the market.\n\n"
        "Is Koramangala worth the premium? It depends on your commute.\n\n"
        "Whitefield offers more space for the same budget."
    )
    signals = _deterministic_engagement_signals(varied)
    assert signals["repetitive_openers"] is False


def test_score_engagement_composite_weighting():
    def fake_llm_json(prompt, system="", **kwargs):
        return {"parsed": {"hook_score": 8, "rhythm_score": 7, "keep_reading_score": 8,
                            "feedback": "Good opening, clear stakes."},
                "tokens_in": 10, "tokens_out": 10, "cost_usd": 0.0}

    content = "HSR Layout rents range from Rs 22,000 to Rs 35,000 for a 2 BHK flat."
    result = score_engagement(content, "AllDoors", fake_llm_json)
    assert 0 <= result["engagement_score"] <= 10
    assert "deterministic_signals" in result
    assert result["hook_feedback"] == "Good opening, clear stakes."
