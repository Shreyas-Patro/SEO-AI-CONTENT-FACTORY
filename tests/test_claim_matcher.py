import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.claim_matcher import strip_markdown, strip_frontmatter, locate_claim_span


def test_strip_markdown_removes_common_syntax():
    md = "## Heading\n\nThe **cost** is around $120,000 and see [this guide](https://example.com) for `details`."
    plain = strip_markdown(md)
    assert "**" not in plain
    assert "[" not in plain and "](" not in plain
    assert "`" not in plain
    assert "##" not in plain
    assert "cost" in plain
    assert "this guide" in plain


def test_locate_claim_span_finds_plain_sentence():
    body = "Granny flats can be built up to 90 square metres in most council areas without a full DA."
    claim = "can be built up to 90 square metres in most council areas without a full DA"
    matched = locate_claim_span(claim, body)
    assert matched == "can be built up to 90 square metres in most council areas without a full DA"


def test_locate_claim_span_returns_none_for_unmatchable_claim():
    body = "This article is about something completely unrelated to the claim below."
    claim = "the average rainfall in Antarctica exceeds two metres per year"
    assert locate_claim_span(claim, body) is None


def test_locate_claim_span_handles_comma_formatted_numbers():
    body = "The total build cost typically lands around 85,00,000 rupees for a standard flat."
    claim = "total build cost typically lands around 85,00,000 rupees"
    matched = locate_claim_span(claim, body)
    assert matched is not None
    assert "85,00,000" in matched


def test_locate_claim_span_rejects_span_crossing_markdown_syntax():
    body = "The cost is **$120,000** total for most builds."
    claim = "the cost is $120,000 total for most builds"
    assert locate_claim_span(claim, body) is None


def test_strip_frontmatter_removes_yaml_block():
    content = "---\ntitle: Test\nslug: /test\n---\n\n# Heading\n\nBody text."
    body = strip_frontmatter(content)
    assert "title:" not in body
    assert body.strip().startswith("# Heading")


def test_strip_frontmatter_leaves_content_unchanged_when_no_frontmatter():
    content = "# Heading\n\nBody text with no frontmatter block."
    assert strip_frontmatter(content) == content
