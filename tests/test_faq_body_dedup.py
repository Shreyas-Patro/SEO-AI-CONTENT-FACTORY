# tests/test_faq_body_dedup.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import _drop_faqs_duplicating_body_headings

BODY = """# Marathahalli Location Guide

## Where Exactly Is Marathahalli in Bangalore?

Some text.

## What Is the Cost of PG in Marathahalli Bangalore?

PG costs range from Rs 6,500 to Rs 18,000 per month.

### Using the Correct Pincode for Addresses

More text.
"""

FAQS = [
    {"question": "What is the cost of PG in Marathahalli Bangalore?",
     "answer": "PG costs range from Rs 6,500 to Rs 18,000 per month."},
    {"question": "Where to take a girl on a date near Marathahalli?",
     "answer": "Try a rooftop restaurant on Outer Ring Road."},
    {"question": "What is the pincode for Marathahalli in Bangalore?",
     "answer": "The primary pincode is 560037."},
]


def test_drops_faq_matching_an_existing_h2_heading():
    result = _drop_faqs_duplicating_body_headings(BODY, FAQS)
    questions = [f["question"] for f in result]
    assert "What is the cost of PG in Marathahalli Bangalore?" not in questions


def test_keeps_faqs_that_dont_duplicate_a_heading():
    result = _drop_faqs_duplicating_body_headings(BODY, FAQS)
    questions = [f["question"] for f in result]
    assert "Where to take a girl on a date near Marathahalli?" in questions


def test_empty_faqs_returns_empty():
    assert _drop_faqs_duplicating_body_headings(BODY, []) == []


def test_no_headings_in_body_keeps_all_faqs():
    assert _drop_faqs_duplicating_body_headings("# Title\n\nNo headings here.", FAQS) == FAQS
