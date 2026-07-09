# tests/test_lead_writer_faq_survival.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import (
    _truncate_to_word_cap, _split_faq_section, _build_faq_markdown,
)

FAQS = [
    {"question": "What is the average rent in HSR Layout?", "answer": "Rents range from Rs 22,000 to Rs 35,000 per month for a 2 BHK flat."},
    {"question": "Is HSR Layout expensive?", "answer": "It is moderately priced compared to Koramangala, roughly 10-20% cheaper."},
]


def _long_body(word_count: int) -> str:
    para = "This is a filler sentence about Bangalore real estate market trends. " * 10
    paras = []
    words_so_far = 0
    while words_so_far < word_count:
        paras.append(para)
        words_so_far += len(para.split())
    return "\n\n".join(paras)


def test_split_faq_section_finds_heading():
    body = "## Intro\n\nSome text.\n\n## Frequently Asked Questions\n\n### Q1?\n\nA1."
    remaining, faq = _split_faq_section(body)
    assert "Frequently Asked Questions" not in remaining
    assert faq.startswith("## Frequently Asked Questions")


def test_split_faq_section_no_heading_returns_original():
    body = "## Intro\n\nSome text with no FAQ."
    remaining, faq = _split_faq_section(body)
    assert remaining == body
    assert faq == ""


def test_build_faq_markdown_renders_all_questions():
    md = _build_faq_markdown(FAQS)
    assert md.startswith("## Frequently Asked Questions")
    for f in FAQS:
        assert f["question"] in md
        assert f["answer"] in md


def test_build_faq_markdown_empty_list_returns_empty_string():
    assert _build_faq_markdown([]) == ""


def test_faq_survives_body_truncation():
    """
    Regression test: previously, truncating the whole article (body + FAQ)
    to the word cap would chop off the FAQ section entirely because it sits
    last in the content. The fix caps the body only and reattaches a FAQ
    section built from the trusted faqs data afterward.
    """
    long_body = _long_body(2500)
    faq_md = _build_faq_markdown(FAQS)
    full_content = long_body + "\n\n" + faq_md

    body_only, extracted_faq = _split_faq_section(full_content)
    assert extracted_faq  # sanity: heading was found

    # Simulate the old bug: truncate the FULL content (body + FAQ) to a cap
    # well below the body's own length -- the FAQ section would be dropped.
    _, old_style_truncated = _truncate_to_word_cap(full_content, full_content, 1200)
    assert "Frequently Asked Questions" not in old_style_truncated

    # New behaviour: truncate the body only, then reattach FAQs unconditionally.
    _, truncated_body = _truncate_to_word_cap(body_only, body_only, 1200)
    rebuilt = truncated_body.rstrip() + "\n\n" + _build_faq_markdown(FAQS)
    assert "## Frequently Asked Questions" in rebuilt
    for f in FAQS:
        assert f["question"] in rebuilt
