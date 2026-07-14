# tests/test_faq_relevance_filter.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.faq_architect import _is_faq_relevant_to_article


def test_relevant_question_matching_title_words_passes():
    assert _is_faq_relevant_to_article(
        "What is the pincode for Marathahalli in Bangalore?",
        title="Marathahalli Location Guide: Pincode, Map, and Where It Sits in Bangalore",
        primary_kw="Marathahalli pincode",
        outline_headings="Where Exactly Is Marathahalli in Bangalore?, Marathahalli Pincode",
    ) is True


def test_off_topic_question_about_a_sibling_articles_subject_fails():
    assert _is_faq_relevant_to_article(
        "Where is Kauvery Hospital in Marathahalli?",
        title="Marathahalli Location Guide: Pincode, Map, and Where It Sits in Bangalore",
        primary_kw="Marathahalli pincode",
        outline_headings="Where Exactly Is Marathahalli in Bangalore?, Marathahalli Pincode",
    ) is False


def test_unrelated_lifestyle_question_fails():
    assert _is_faq_relevant_to_article(
        "Where to take a girl on a date near Marathahalli?",
        title="Marathahalli Location Guide: Pincode, Map, and Where It Sits in Bangalore",
        primary_kw="Marathahalli pincode",
        outline_headings="Where Exactly Is Marathahalli in Bangalore?, Marathahalli Pincode",
    ) is False
