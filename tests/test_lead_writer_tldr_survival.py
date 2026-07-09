# tests/test_lead_writer_tldr_survival.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import _TLDR_HEADING_RE, _ensure_tldr


def test_tldr_heading_regex_matches_common_forms():
    for heading in ["**TL;DR**", "## TL;DR", "TL;DR:", "## Tl;dr"]:
        assert _TLDR_HEADING_RE.match(heading.strip()), f"did not match: {heading!r}"


def test_tldr_heading_regex_rejects_unrelated_heading():
    assert not _TLDR_HEADING_RE.match("## Overview")


def _fake_call_llm(bullets_text):
    def _fn(prompt, system="", **kwargs):
        return {"text": bullets_text, "tokens_in": 10, "tokens_out": 10, "cost_usd": 0.0}
    return _fn


def test_ensure_tldr_leaves_existing_tldr_under_h1_untouched():
    content = (
        "# HSR Layout Rent Guide\n\n"
        "**TL;DR**\n- Rents range widely.\n- Check RERA before signing.\n\n"
        "## Overview\n\nSome body text here.\n"
    )
    result = _ensure_tldr(content, _fake_call_llm("SHOULD NOT BE CALLED"), system="sys")
    assert result == content


def test_ensure_tldr_splices_in_missing_tldr_below_h1():
    content = "# HSR Layout Rent Guide\n\nAn intro paragraph.\n\n## Overview\n\nBody text.\n"
    bullets = "- Rents in HSR Layout range from Rs 22,000 to Rs 35,000 for a 2 BHK.\n- Check RERA listings before signing."
    result = _ensure_tldr(content, _fake_call_llm(bullets), system="sys")
    lines = result.split("\n")
    assert lines[0] == "# HSR Layout Rent Guide"
    assert "**TL;DR**" in result
    tldr_pos = result.index("**TL;DR**")
    overview_pos = result.index("## Overview")
    assert tldr_pos < overview_pos
    assert "Rents in HSR Layout" in result


def test_ensure_tldr_moves_misplaced_tldr_to_top():
    content = (
        "# HSR Layout Rent Guide\n\nAn intro paragraph.\n\n"
        "## Overview\n\nBody text.\n\n"
        "**TL;DR**\n- Rents range widely.\n"
    )
    result = _ensure_tldr(content, _fake_call_llm("SHOULD NOT BE CALLED"), system="sys")
    lines = result.split("\n")
    assert lines[0] == "# HSR Layout Rent Guide"
    tldr_pos = result.index("**TL;DR**")
    overview_pos = result.index("## Overview")
    assert tldr_pos < overview_pos
    assert result.count("**TL;DR**") == 1
