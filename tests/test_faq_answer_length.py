# tests/test_faq_answer_length.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.faq_architect import _tighten_faq_answer


def test_short_answer_is_untouched():
    answer = "PG costs range from Rs 6,500 to Rs 18,000 per month."
    assert _tighten_faq_answer(answer) == answer


def test_long_answer_is_truncated_at_a_sentence_boundary():
    answer = (
        "PG costs in Marathahalli range from Rs 6,500 for basic shared rooms to Rs 18,000 "
        "for premium single-occupancy with AC, meals, and Wi-Fi. "
        "The most popular option among IT professionals is double-sharing PG at "
        "Rs 8,000 to Rs 12,000 per month, which balances affordability with comfort."
    )
    result = _tighten_faq_answer(answer, max_words=30)
    assert len(result.split()) <= 30
    assert result.endswith(".")
    assert result.startswith("PG costs in Marathahalli range from Rs 6,500")


def test_truncation_falls_back_to_hard_word_cut_when_first_sentence_alone_is_too_long():
    answer = "This single sentence just keeps going on and on with no period anywhere " * 3
    result = _tighten_faq_answer(answer.strip() + ".", max_words=15)
    assert len(result.split()) <= 16  # 15 words + trailing period token tolerance
