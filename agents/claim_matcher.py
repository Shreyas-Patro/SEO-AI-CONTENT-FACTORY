"""
agents/claim_matcher.py

Locates a claim's exact text span inside an article body so the Review
Companion can highlight it inline and later replace it via a literal
find-and-replace. Never returns a paraphrase or character offsets — only
a substring guaranteed to exist verbatim in the raw markdown body, so the
same string can be found again in both the raw source (for a safe
find-and-replace) and the marked.js-rendered preview (for highlighting).
"""
import re

_MD_LINK   = re.compile(r'\[([^\]]+)\]\([^)]+\)')
_MD_HEADER = re.compile(r'^#{1,6}\s+', re.MULTILINE)
_MD_CODE   = re.compile(r'`([^`]+)`')
_MD_EMPH   = re.compile(r'(\*\*\*|\*\*|\*|___|__|_)(.+?)\1')
_FRONTMATTER = re.compile(r'^---\n.*?\n---\n', re.DOTALL)

# Letters as one token, or a number that may contain internal commas/decimals
# (Indian lakh/crore-style grouping and plain thousands separators both work).
_WORD = re.compile(r"[A-Za-z]+|\d[\d,]*(?:\.\d+)?")

MIN_OVERLAP_WORDS = 4
MIN_OVERLAP_RATIO = 0.5


def strip_frontmatter(content_md: str) -> str:
    """Remove the leading YAML frontmatter block, if present."""
    return _FRONTMATTER.sub('', content_md, count=1)


def strip_markdown(md: str) -> str:
    """Plain-text rendering of markdown, close to what marked.js displays."""
    text = _MD_LINK.sub(r'\1', md)
    text = _MD_HEADER.sub('', text)
    text = _MD_CODE.sub(r'\1', text)
    prev = None
    while prev != text:
        prev = text
        text = _MD_EMPH.sub(r'\2', text)
    return text


def _words_with_spans(text: str):
    return [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(text)]


def locate_claim_span(claim_text: str, body_md: str):
    """
    Find the best-matching contiguous substring of body_md whose words
    overlap claim_text's words, and return it verbatim. Returns None if no
    window clears the confidence threshold, or if the winning window isn't
    recoverable as a literal substring of body_md (e.g. it crossed markdown
    syntax like a **bold** marker) — in that case we refuse rather than
    guess, so callers can list it as unmatched instead of highlighting or
    replacing the wrong text.
    """
    claim_words = [w.lower() for w in _WORD.findall(claim_text)]
    if not claim_words:
        return None
    claim_word_set = set(claim_words)

    plain = strip_markdown(body_md)
    body_words = _words_with_spans(plain)
    if not body_words:
        return None

    window_len = max(3, min(len(claim_words), 40))
    if window_len > len(body_words):
        window_len = len(body_words)

    best_score = 0.0
    best_span = None

    for i in range(len(body_words) - window_len + 1):
        window = body_words[i:i + window_len]
        window_word_set = {w.lower() for w, _, _ in window}
        overlap = len(window_word_set & claim_word_set)
        if overlap < min(MIN_OVERLAP_WORDS, len(claim_words)):
            continue
        score = overlap / len(claim_words)
        if score > best_score:
            best_score = score
            best_span = (window[0][1], window[-1][2])

    if best_score < MIN_OVERLAP_RATIO or best_span is None:
        return None

    start, end = best_span
    matched = plain[start:end].strip(" \t\n*_#[]()`")
    if not matched or matched not in body_md:
        return None
    return matched
