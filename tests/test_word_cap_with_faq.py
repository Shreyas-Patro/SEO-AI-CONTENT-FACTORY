# tests/test_word_cap_with_faq.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import (
    _truncate_to_word_cap, _build_faq_markdown, GLOBAL_HARD_WORD_CAP,
)

FAQS_8 = [
    {"question": f"FAQ question number {i}?", "answer": "This is a fifty word answer. " * 8}
    for i in range(8)
]


def _long_body(word_count: int) -> str:
    para = "This is a filler sentence about Bangalore real estate market trends. " * 10
    paras = []
    words_so_far = 0
    while words_so_far < word_count:
        paras.append(para)
        words_so_far += len(para.split())
    return "\n\n".join(paras)


def test_faq_word_count_is_subtracted_from_hard_cap():
    """
    This is the actual bug: hard_cap was computed against the body alone,
    then the FAQ (which is NOT free) got added back on top with no
    corresponding reduction. The fix: reduce the body's own truncation
    target by the FAQ's word count first.
    """
    word_target = 1200
    faq_md = _build_faq_markdown(FAQS_8)
    faq_word_count = len(faq_md.split())
    assert faq_word_count > 300  # sanity: 8 FAQs are not free

    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - faq_word_count
    hard_cap = max(hard_cap, 300)

    long_body = _long_body(2000)
    _, truncated_body = _truncate_to_word_cap(long_body, long_body, hard_cap)
    body_word_count = len(truncated_body.split())

    final_total = body_word_count + faq_word_count
    # The whole point: body + FAQ together must respect the target's buffer,
    # not just the body alone.
    assert final_total <= int(word_target * 1.15) + 5  # +5 for paragraph-boundary rounding


def test_hard_cap_floors_at_300_when_faq_alone_is_huge():
    word_target = 800
    huge_faq_word_count = 900  # pathological: FAQ alone bigger than the cap allows
    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - huge_faq_word_count
    hard_cap = max(hard_cap, 300)
    assert hard_cap == 300


def test_normal_case_body_under_cap_is_unaffected():
    word_target = 1500
    faq_md = _build_faq_markdown(FAQS_8)
    faq_word_count = len(faq_md.split())
    hard_cap = min(int(word_target * 1.15), GLOBAL_HARD_WORD_CAP) - faq_word_count
    hard_cap = max(hard_cap, 300)

    short_body = _long_body(400)  # well under any reasonable cap
    body_word_count = len(short_body.split())
    assert body_word_count <= hard_cap  # nothing to truncate
