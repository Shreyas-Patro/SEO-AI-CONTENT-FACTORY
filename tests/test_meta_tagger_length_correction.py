# tests/test_meta_tagger_length_correction.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.meta_tagger import _truncate_at_word_boundary, _needs_correction


def test_truncate_at_word_boundary_never_cuts_mid_word():
    text = "This is a fairly long meta title about HSR Layout rental prices in Bangalore"
    result = _truncate_at_word_boundary(text, 40)
    assert len(result) <= 40
    # stronger check: result must be a prefix ending on a word boundary
    assert text.startswith(result.rstrip())
    assert result == "" or text[len(result)] == " " or len(result) == len(text)


def test_truncate_at_word_boundary_returns_unchanged_if_already_short():
    text = "Short title"
    assert _truncate_at_word_boundary(text, 60) == text


def test_needs_correction_flags_long_title():
    meta = {"meta_title": "A" * 70, "meta_description": "B" * 157}
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_long"] is True
    assert result["desc_too_long"] is False


def test_needs_correction_flags_short_title_and_missing_keyword():
    meta = {"meta_title": "Short", "meta_description": "B" * 157}
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_short"] is True
    assert result["keyword_missing_from_title"] is True


def test_needs_correction_passes_when_all_good():
    meta = {
        "meta_title": "HSR Layout Rent Guide 2026: Prices, Trends & Tips For You",
        "meta_description": "C" * 158,
    }
    result = _needs_correction(meta, "hsr layout rent")
    assert result["title_too_long"] is False
    assert result["title_too_short"] is False
    assert result["desc_too_long"] is False
    assert result["desc_too_short"] is False
    assert result["keyword_missing_from_title"] is False
