# tests/test_faq_architect_outline_context.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.faq_architect import _format_outline_headings


def test_format_outline_headings_extracts_h2_text():
    outline = [
        "H2: Which Is the Best School in Marathahalli?",
        "  H3: Top-Rated CBSE Schools Near Marathahalli",
        "H2: International and IB Schools Within Reach of Marathahalli",
    ]
    result = _format_outline_headings(outline)
    assert "Which Is the Best School in Marathahalli?" in result
    assert "International and IB Schools Within Reach of Marathahalli" in result


def test_format_outline_headings_handles_empty_outline():
    assert _format_outline_headings([]) == ""
    assert _format_outline_headings(None) == ""
