# tests/test_lead_writer_no_duplicate_summary.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.lead_writer import _KEY_TAKEAWAYS_HEADING_RE, _dedupe_tldr_and_key_takeaways


def test_key_takeaways_heading_regex_matches_common_forms():
    for heading in ["## Key Takeaways", "**Key Takeaways**", "### key takeaways"]:
        assert _KEY_TAKEAWAYS_HEADING_RE.match(heading.strip()), f"did not match: {heading!r}"


def test_key_takeaways_heading_regex_rejects_unrelated_heading():
    assert not _KEY_TAKEAWAYS_HEADING_RE.match("## Overview")


def test_dedupe_drops_key_takeaways_when_tldr_already_present():
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "**TL;DR**\n- Diverse dining from street food to fine dining.\n- Meghana Foods for biryani.\n\n"
        "Marathahalli hosts a diverse dining ecosystem.\n\n"
        "## Key Takeaways\n\n"
        "- Marathahalli offers diverse dining across mid-to-premium categories.\n"
        "- Top picks include Meghana Foods for biryani.\n\n"
        "## What Kind of Food Is Marathahalli Known For?\n\nBody text.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert result.count("**TL;DR**") == 1
    assert "## What Kind of Food Is Marathahalli Known For?" in result
    # Deviation fix: the ENTIRE Key Takeaways section (heading + bullet
    # content) must be gone, not just the heading line. A naive
    # heading-only drop would leave these bullets orphaned in the article.
    assert "Marathahalli offers diverse dining across mid-to-premium categories." not in result
    assert "Top picks include Meghana Foods for biryani." not in result


def test_dedupe_renames_key_takeaways_to_tldr_when_no_tldr_present():
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "An intro paragraph.\n\n"
        "## Key Takeaways\n\n"
        "- Diverse dining from street food to fine dining.\n"
        "- Meghana Foods for biryani.\n\n"
        "## What Kind of Food Is Marathahalli Known For?\n\nBody text.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert "**TL;DR**" in result
    assert "Diverse dining from street food to fine dining." in result
    # Deviation fix: the bullet content must be carried over under the
    # renamed **TL;DR** heading, not dropped along with the old heading.
    assert "Meghana Foods for biryani." in result
    tldr_pos = result.index("**TL;DR**")
    bullet_pos = result.index("Diverse dining from street food to fine dining.")
    assert tldr_pos < bullet_pos


def test_dedupe_drop_removes_multi_paragraph_key_takeaways_section():
    # Key Takeaways content split across MULTIPLE paragraphs (blank line
    # inside the section) must all be removed, not just the first paragraph
    # immediately following the heading.
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "**TL;DR**\n- Diverse dining from street food to fine dining.\n\n"
        "## Key Takeaways\n\n"
        "- Marathahalli offers diverse dining across mid-to-premium categories.\n"
        "- Top picks include Meghana Foods for biryani.\n\n"
        "Marathahalli's dining scene continues to grow rapidly year over year.\n\n"
        "## What Kind of Food Is Marathahalli Known For?\n\nBody text.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert "Marathahalli offers diverse dining across mid-to-premium categories." not in result
    assert "Top picks include Meghana Foods for biryani." not in result
    assert "Marathahalli's dining scene continues to grow rapidly year over year." not in result
    assert "## What Kind of Food Is Marathahalli Known For?" in result


def test_dedupe_rename_preserves_multi_paragraph_key_takeaways_section():
    # Same multi-paragraph case, but in the rename branch (no TL;DR present):
    # all paragraphs of the section must be preserved under the renamed heading.
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "An intro paragraph.\n\n"
        "## Key Takeaways\n\n"
        "- Diverse dining from street food to fine dining.\n"
        "- Meghana Foods for biryani.\n\n"
        "Marathahalli's dining scene continues to grow rapidly year over year.\n\n"
        "## What Kind of Food Is Marathahalli Known For?\n\nBody text.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert result.count("**TL;DR**") == 1
    assert "Diverse dining from street food to fine dining." in result
    assert "Meghana Foods for biryani." in result
    assert "Marathahalli's dining scene continues to grow rapidly year over year." in result
    assert "## What Kind of Food Is Marathahalli Known For?" in result


def test_dedupe_drop_handles_key_takeaways_as_last_section_in_document():
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "**TL;DR**\n- Diverse dining from street food to fine dining.\n\n"
        "## Key Takeaways\n\n"
        "- Marathahalli offers diverse dining across mid-to-premium categories.\n"
        "- Top picks include Meghana Foods for biryani.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert "Marathahalli offers diverse dining across mid-to-premium categories." not in result
    assert "Top picks include Meghana Foods for biryani." not in result


def test_dedupe_drop_does_not_truncate_section_early_on_bold_body_text():
    # A content paragraph that merely *starts* with bold text (not a real
    # heading) must not be mistaken for "the next heading" and cause the
    # section scan to stop early, leaving trailing bullet content behind.
    content = (
        "# Best Restaurants in Marathahalli\n\n"
        "**TL;DR**\n- Diverse dining from street food to fine dining.\n\n"
        "## Key Takeaways\n\n"
        "- Marathahalli offers diverse dining across mid-to-premium categories.\n\n"
        "**Note:** this is emphasised body text, not a heading.\n\n"
        "- Top picks include Meghana Foods for biryani.\n\n"
        "## What Kind of Food Is Marathahalli Known For?\n\nBody text.\n"
    )
    result = _dedupe_tldr_and_key_takeaways(content)
    assert result.lower().count("key takeaways") == 0
    assert "Marathahalli offers diverse dining across mid-to-premium categories." not in result
    assert "this is emphasised body text, not a heading." not in result
    assert "Top picks include Meghana Foods for biryani." not in result
    assert "## What Kind of Food Is Marathahalli Known For?" in result


def test_dedupe_is_noop_when_neither_section_present():
    content = "# Title\n\nAn intro.\n\n## Overview\n\nBody text.\n"
    assert _dedupe_tldr_and_key_takeaways(content) == content


def test_dedupe_is_noop_when_only_tldr_present():
    content = "# Title\n\n**TL;DR**\n- A fact.\n\n## Overview\n\nBody text.\n"
    assert _dedupe_tldr_and_key_takeaways(content) == content
