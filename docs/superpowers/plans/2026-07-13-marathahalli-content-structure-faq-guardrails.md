# Content Structure & FAQ Guardrails Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix four confirmed structural/content defects found by auditing the Marathahalli cluster (`cl-052ba852-573`, 12 articles, `data/alldoors.db`, generated 2026-07-11): duplicate TL;DR/Key Takeaways summary blocks, body sections that restate FAQ questions (and vice versa), FAQ questions unrelated to the specific article's topic, and FAQ answers that run 2-3 sentences instead of being snippet-direct.

**Architecture:** All four fixes are mechanical/deterministic — every defect is detectable in code from the final generated text (a duplicate heading, a word-overlap match, an off-topic question, a word count) with no LLM judgment required. This follows the same "mechanical fixes run once per article, no LLM round-trip" pattern already established in `docs/superpowers/plans/2026-07-09-pipeline-quality-guardrails.md` (see `_ensure_tldr`, the FAQ-word-cap fix) rather than adding new dimensions to the `brand_auditor` → `supervisor` → `rewriter` judgment loop. Each fix is prompt-level (stop asking for the bad thing) **and** code-level (defense in depth — strip/filter it even if the LLM ignores the prompt), matching how `_ensure_tldr`/`_FAQ_HEADING_RE` already work.

**Tech Stack:** Python 3, SQLite (`data/alldoors.db`, table `articles`), pytest.

## Root Cause Summary (audit findings)

Confirmed by reading actual generated content in `data/alldoors.db` for cluster `cl-052ba852-573` (12 articles, all from the same run):

1. **Duplicate TL;DR / Key Takeaways (5 of 12 articles).** `prompts/lead_writer.md:62-63` unconditionally instructs the writer to add a `**TL;DR**` block below the H1 ("Focus only on the key insights, takeaways, and conclusions"). Independently, `agents/lead_writer.py` has **two** separate AEO-triggered instructions (fired whenever `aeo_score >= AEO_SCORE_THRESHOLD` i.e. 70) that ask for a *second*, structurally distinct `## Key Takeaways` block "immediately after the intro" with 4-6 bullets: the `aeo_rule` string (`agents/lead_writer.py:344-350`) and `_build_seo_block`'s "AEO STRUCTURE REQUIRED" block (`agents/lead_writer.py:618-628`). Both land in the same prompt (`{aeo_rule}` and `{seo_block}` are both interpolated, `agents/lead_writer.py:374,399`). The model dutifully writes both. Real example (`best-restaurants-marathahalli`): `**TL;DR**` bullet 1 is "Marathahalli offers diverse dining from street food to fine dining, catering to all budgets and cuisines"; three lines later, `## Key Takeaways` bullet 1 is "Marathahalli offers diverse dining across mid-to-premium categories and all major cuisines" — same fact, reworded. `_ensure_tldr` (`agents/lead_writer.py:133-…`, wired in at line 421) only recognizes `TL;DR` headings (`_TLDR_HEADING_RE`); it has no idea `## Key Takeaways` exists, so it leaves the duplicate untouched.

2. **Body sections and FAQ entries restate each other.** `agents/faq_architect.py:121` loads each article's `outline` from the DB but never includes it in the prompt sent to the LLM (`article_lines.append(...)` at line 124 uses only title/type/primary keyword) — FAQ planning (Layer 2) is architecturally blind to what the article body will cover. Separately, `lead_writer` (Layer 3) is free to add H2 sections beyond the planned outline (AEO rule: "All H2s as questions"), with nothing checking those new sections against the FAQ list already attached to the article. Real example (`marathahalli-location-overview`): body has `## What Is the Cost of PG in Marathahalli Bangalore?` (full paragraph answer) *and* the FAQ section has `### What is the cost of PG in Marathahalli Bangalore?` with a near-identical answer. Same pattern for `## What Is the Difference Between Marathahalli and Whitefield in Terms of Location?`. Real example (`schools-near-marathahalli`): the planned outline (`H2: Which Is the Best School in Marathahalli?`) got an *unplanned* near-duplicate H2 added during writing (`## Which Are the Best Schools Near Marathahalli in Bangalore?`), which also happens to match an FAQ question verbatim.

3. **FAQs unrelated to the specific article.** `_relevant_paa_for_article` (`agents/faq_architect.py:12-30`) filters *real* PAA questions for topical relevance to each article, but `FAQ_SYSTEM` (`agents/faq_architect.py:33-61`) tells the LLM to *invent* extra questions with no relevance check at all beyond "not a near-duplicate of the real ones" — and the whole cluster's 12 articles are named in a single batched prompt (`agents/faq_architect.py:142-151`), so invented questions bleed across sibling articles' topics. Real example (`marathahalli-location-overview`, an article about pincode/distance/administrative zone): its FAQ list includes "Where to take a girl on a date near Marathahalli?" and "Where to eat in Marathahalli for the best local food?" and "Where is Kauvery Hospital in Marathahalli?" — dating, restaurants, and hospitals belong to *other* articles in this same cluster (`best-restaurants-marathahalli`, `hospitals-near-marathahalli`), not this one.

4. **FAQ answers are 2-3 sentences, not snippet-direct.** Three separate places pin the target at 40-60 words: `prompts/faq_architect.md:9`, `FAQ_SYSTEM` in `agents/faq_architect.py:45`, and the AEO branch of `agents/lead_writer.py:348` ("≤50-word direct answers") / `:626` ("Each answer must be ≤50 words"). 40-60 words reliably produces 2-3 sentences (confirmed in every FAQ example above), not the "1-2 lines, very direct" the user wants.

## Global Constraints

- `GLOBAL_HARD_WORD_CAP = 2000` (`agents/lead_writer.py:53`) — do not change.
- `LeadWriterAgent.MAX_VALIDATION_RETRIES = 1` — never gate `_validate_output` on something a retry can't fix (deterministic code bugs can't be fixed by re-running the same LLM call). Use a `print()` warning instead, matching the existing hard-cap-overshoot warning pattern (`agents/lead_writer.py:491-494`).
- British Indian English conventions apply to any new prompt text.
- New articles only — no backfill of the 12 already-generated Marathahalli articles in this plan (matches the rollout policy in `docs/superpowers/plans/2026-07-09-pipeline-quality-guardrails.md`). A separate backfill/repair pass for the existing cluster is an explicit non-goal here — see Non-Goals.
- Out of scope: `fact_verifier.py`, `brand_auditor.py`'s existing scored dimensions, the rewrite-loop iteration cap, `link_engine`.

## Non-Goals

- Regenerating or hand-fixing the 12 existing Marathahalli articles. This plan only stops the defects in *future* runs. Ask the user whether a follow-up backfill pass is wanted once these fixes are verified on a fresh test run.
- Any new LLM-judged scoring dimension (e.g. a "structure_score"). All four defects are deterministically detectable from the final text — no judgment call needed.

---

### Task 1: Stop asking for a redundant "Key Takeaways" block; drop it in code if it slips through

**Files:**
- Modify: `agents/lead_writer.py:344-350` (the `aeo_rule` string)
- Modify: `agents/lead_writer.py:618-628` (`_build_seo_block`'s "AEO STRUCTURE REQUIRED" block)
- Modify: `agents/lead_writer.py` (add `_KEY_TAKEAWAYS_HEADING_RE` + `_dedupe_tldr_and_key_takeaways` near the existing `_TLDR_HEADING_RE`/`_ensure_tldr` block; call it in `_execute` immediately before the existing `_ensure_tldr` call)
- Test: `tests/test_lead_writer_no_duplicate_summary.py` (new)

**Interfaces:**
- Produces: `_KEY_TAKEAWAYS_HEADING_RE` (compiled regex), `_dedupe_tldr_and_key_takeaways(content: str) -> str`. No other task depends on these names.

- [ ] **Step 1: Write the failing test**

Create `tests/test_lead_writer_no_duplicate_summary.py`:
```python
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


def test_dedupe_is_noop_when_neither_section_present():
    content = "# Title\n\nAn intro.\n\n## Overview\n\nBody text.\n"
    assert _dedupe_tldr_and_key_takeaways(content) == content


def test_dedupe_is_noop_when_only_tldr_present():
    content = "# Title\n\n**TL;DR**\n- A fact.\n\n## Overview\n\nBody text.\n"
    assert _dedupe_tldr_and_key_takeaways(content) == content
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_lead_writer_no_duplicate_summary.py -v`
Expected: `ImportError: cannot import name '_KEY_TAKEAWAYS_HEADING_RE'`.

- [ ] **Step 3: Implement `_KEY_TAKEAWAYS_HEADING_RE` and `_dedupe_tldr_and_key_takeaways`**

In `agents/lead_writer.py`, immediately after the `_TLDR_HEADING_RE` definition (after line 133's block, before `_enforce_british_indian_english`), add:
```python
_KEY_TAKEAWAYS_HEADING_RE = re.compile(r"^[#*\s]*key\s*takeaways[:\s*]*$", re.IGNORECASE)


def _dedupe_tldr_and_key_takeaways(content: str) -> str:
    """
    Runs BEFORE _ensure_tldr. The AEO-triggered instructions (aeo_rule and
    _build_seo_block, both firing when aeo_score >= AEO_SCORE_THRESHOLD)
    separately ask for a '## Key Takeaways' block, while the unconditional
    system prompt separately asks for a '**TL;DR**' block -- both can fire
    on the same generation, producing two back-to-back bullet summaries
    that restate the same facts.

    - Both present: drop Key Takeaways (TL;DR already is the summary).
    - Only Key Takeaways present: rename its heading to '**TL;DR**' so
      _ensure_tldr recognizes it and doesn't inject a third block.
    - Neither, or only TL;DR: no-op.
    """
    if not content or "key takeaways" not in content.lower():
        return content

    paras = content.split("\n\n")
    has_tldr = any(
        _TLDR_HEADING_RE.match(p.strip().splitlines()[0].strip())
        for p in paras if p.strip()
    )

    result = []
    renamed = False
    for para in paras:
        stripped = para.strip()
        first_line = stripped.splitlines()[0] if stripped else ""
        if _KEY_TAKEAWAYS_HEADING_RE.match(first_line.strip()):
            if has_tldr:
                continue  # drop -- TL;DR already covers this
            if not renamed:
                rest = "\n".join(stripped.splitlines()[1:])
                result.append(f"**TL;DR**\n{rest}" if rest else "**TL;DR**")
                renamed = True
                continue
        result.append(para)
    return "\n\n".join(result)
```

- [ ] **Step 4: Wire the dedupe call into `_execute`, before `_ensure_tldr`**

In `agents/lead_writer.py`, change (currently lines 420-421):
```python
        content = _enforce_british_indian_english(content)
        content = _ensure_tldr(content, call_llm, system=system)
```
to:
```python
        content = _enforce_british_indian_english(content)
        content = _dedupe_tldr_and_key_takeaways(content)
        content = _ensure_tldr(content, call_llm, system=system)
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `pytest tests/test_lead_writer_no_duplicate_summary.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 6: Stop asking for the second block — fix the two prompt injection points**

In `agents/lead_writer.py`, replace the `aeo_rule` string (currently lines 344-350):
```python
        # same threshold as _build_seo_block
        aeo_rule = (
            f"11. AEO (score {aeo_score}/100 — HIGH): ANSWER-FIRST opening (≤50 words answering the title question). "
            f"'## Key Takeaways' block after intro (4-6 bullets, each ≤20 words). "
            f"All H2s as questions. ≥10 FAQs with ≤50-word direct answers. "
            f"Google AI Overview clips the most direct paragraph — make every answer clip-worthy."
            if aeo_score >= AEO_SCORE_THRESHOLD
            else "11. AEO-friendly: include question H2s. The opening paragraph (2-4 sentences) must be a "
                 "complete, standalone answer to the title's question, written so it could be lifted "
                 "directly into a search snippet — this applies regardless of AEO score."
        )
```
with:
```python
        # same threshold as _build_seo_block
        aeo_rule = (
            f"11. AEO (score {aeo_score}/100 — HIGH): ANSWER-FIRST opening (≤50 words answering the title question). "
            f"The TL;DR block required above IS the key-takeaways summary — do not add a second, "
            f"separate 'Key Takeaways' section. Keep the TL;DR to 4-6 bullets, each ≤20 words. "
            f"All H2s as questions. ≥10 FAQs with ≤50-word direct answers. "
            f"Google AI Overview clips the most direct paragraph — make every answer clip-worthy."
            if aeo_score >= AEO_SCORE_THRESHOLD
            else "11. AEO-friendly: include question H2s. The opening paragraph (2-4 sentences) must be a "
                 "complete, standalone answer to the title's question, written so it could be lifted "
                 "directly into a search snippet — this applies regardless of AEO score."
        )
```

Then replace the `_build_seo_block` AEO lines (currently lines 618-628):
```python
        aeo = int(seo_brief.get("aeo_opportunity_score", 0))
        if aeo >= AEO_SCORE_THRESHOLD:
            lines.append(f"\nAEO STRUCTURE REQUIRED (score {aeo}/100 — Google AI Overview target):")
            lines.append("- ANSWER-FIRST OPENING: The first paragraph (≤50 words) must directly answer")
            lines.append("  the primary question implied by the article title. No preamble.")
            lines.append("- KEY TAKEAWAYS BLOCK: Add a '## Key Takeaways' section immediately after")
            lines.append("  the intro. 4-6 bullet points, each ≤20 words, each a complete standalone fact.")
            lines.append("- QUESTION-FORMAT H2s: Every H2 heading must be phrased as a question")
            lines.append("  (e.g. '## What is the average rent in Whitefield?').")
            lines.append("- FAQ SECTION: At least 10 FAQ pairs under '## Frequently Asked Questions'.")
            lines.append("  Each answer must be ≤50 words and answer the question directly in sentence 1.")
            lines.append("- Direct answers beat context. Write each answer as if Google will clip just")
            lines.append("  that paragraph for an AI Overview snippet.")
```
with:
```python
        aeo = int(seo_brief.get("aeo_opportunity_score", 0))
        if aeo >= AEO_SCORE_THRESHOLD:
            lines.append(f"\nAEO STRUCTURE REQUIRED (score {aeo}/100 — Google AI Overview target):")
            lines.append("- ANSWER-FIRST OPENING: The first paragraph (≤50 words) must directly answer")
            lines.append("  the primary question implied by the article title. No preamble.")
            lines.append("- TL;DR IS THE TAKEAWAYS BLOCK: the TL;DR you write below the H1 (4-6 bullets,")
            lines.append("  each ≤20 words) already serves this purpose. Do NOT add a second, separate")
            lines.append("  'Key Takeaways' section restating the same facts.")
            lines.append("- QUESTION-FORMAT H2s: Every H2 heading must be phrased as a question")
            lines.append("  (e.g. '## What is the average rent in Whitefield?').")
            lines.append("- FAQ SECTION: At least 10 FAQ pairs under '## Frequently Asked Questions'.")
            lines.append("  Each answer must be ≤50 words and answer the question directly in sentence 1.")
            lines.append("- Direct answers beat context. Write each answer as if Google will clip just")
            lines.append("  that paragraph for an AI Overview snippet.")
```

- [ ] **Step 7: Run the full lead_writer test suite to confirm no regressions**

Run: `pytest tests/test_lead_writer_no_duplicate_summary.py tests/test_lead_writer_tldr_survival.py tests/test_lead_writer_faq_survival.py tests/test_word_cap_with_faq.py -v`
Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add agents/lead_writer.py tests/test_lead_writer_no_duplicate_summary.py
git commit -m "fix: stop generating duplicate TL;DR + Key Takeaways blocks

Two separate AEO-triggered prompt instructions (aeo_rule and
_build_seo_block) both asked for a '## Key Takeaways' section on top of
the unconditional TL;DR instruction, producing two near-identical bullet
summaries on every high-AEO article. Confirmed in 5/12 articles from the
Marathahalli cluster. Fixed the prompts to stop asking for both, and
added _dedupe_tldr_and_key_takeaways as a code-level backstop."
```

---

### Task 2: Give FAQ planning visibility into the article outline

**Files:**
- Modify: `agents/faq_architect.py:118-131` (include each article's outline headings in the prompt)
- Test: `tests/test_faq_architect_outline_context.py` (new)

**Interfaces:**
- Consumes: nothing new — `outline` is already loaded per-article at `agents/faq_architect.py:121`, just unused downstream.
- Produces: no new public names — this task only changes what text goes into the LLM prompt. Task 3's code-level dedupe (which runs later, against the *final* body) is the real backstop; this task is the cheap first line of defense that reduces how often Task 3 has to drop something.

- [ ] **Step 1: Write the failing test**

Create `tests/test_faq_architect_outline_context.py`:
```python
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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_faq_architect_outline_context.py -v`
Expected: `ImportError: cannot import name '_format_outline_headings'`.

- [ ] **Step 3: Implement `_format_outline_headings` and wire it into the article block**

In `agents/faq_architect.py`, add this function right after `_relevant_paa_for_article` (after line 30):
```python
def _format_outline_headings(outline: list) -> str:
    """
    Render an article's planned H2/H3 headings as a short comma-joined
    string for the FAQ prompt, so FAQ generation knows what the body will
    already cover and doesn't invent a question the body already answers.
    """
    if not outline:
        return ""
    headings = []
    for line in outline:
        text = line.strip()
        if text.upper().startswith("H2:") or text.upper().startswith("H3:"):
            text = text.split(":", 1)[1].strip()
        if text:
            headings.append(text)
    return ", ".join(headings)
```

Then update the article-block loop (currently lines 118-129):
```python
        # Build article list with IDs prominently displayed
        article_lines = []
        for art in articles:
            outline = json.loads(art.get("outline", "[]") or "[]")
            keywords = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = keywords.get("primary", art["title"]) if isinstance(keywords, dict) else art["title"]
            line = f'  - ID: "{art["id"]}" | Title: "{art["title"]}" | Type: {art["article_type"]} | Primary KW: "{pk}"'
            if raw_paa:
                relevant_paa = _relevant_paa_for_article(raw_paa, art["title"], pk)
                if relevant_paa:
                    line += f" | Real PAA: {json.dumps(relevant_paa)}"
            article_lines.append(line)
```
to:
```python
        # Build article list with IDs prominently displayed
        article_lines = []
        for art in articles:
            outline = json.loads(art.get("outline", "[]") or "[]")
            keywords = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = keywords.get("primary", art["title"]) if isinstance(keywords, dict) else art["title"]
            line = f'  - ID: "{art["id"]}" | Title: "{art["title"]}" | Type: {art["article_type"]} | Primary KW: "{pk}"'
            outline_headings = _format_outline_headings(outline)
            if outline_headings:
                line += f" | Body will already cover: {outline_headings}"
            if raw_paa:
                relevant_paa = _relevant_paa_for_article(raw_paa, art["title"], pk)
                if relevant_paa:
                    line += f" | Real PAA: {json.dumps(relevant_paa)}"
            article_lines.append(line)
```

- [ ] **Step 4: Add an instruction telling the LLM to use that context**

In `agents/faq_architect.py`, in `FAQ_SYSTEM` (currently lines 43-47), change:
```python
Each FAQ must:
- Be a real question people search for (start with who/what/where/when/why/how)
- Have a factual answer of 40-60 words (featured snippet sweet spot)
- Include at least one specific data point where possible
- Target a unique long-tail keyword
```
to:
```python
Each FAQ must:
- Be a real question people search for (start with who/what/where/when/why/how)
- Have a factual, direct answer (see length rule below)
- Include at least one specific data point where possible
- Target a unique long-tail keyword
- NOT duplicate a topic already listed as something "Body will already cover" for that
  article -- if a topic is already a planned section, don't also make it an FAQ
- NOT belong to a different article's topic (e.g. don't ask about restaurants, hospitals,
  or schools in an article about pincode/location -- that's a different article's job)
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `pytest tests/test_faq_architect_outline_context.py -v`
Expected: both tests PASS.

- [ ] **Step 6: Commit**

```bash
git add agents/faq_architect.py tests/test_faq_architect_outline_context.py
git commit -m "feat: give FAQ planning visibility into the article's planned outline

faq_architect loaded each article's outline from the DB but never
included it in the prompt, so FAQ planning (Layer 2, before the body
exists) had no way to avoid proposing a question the body would already
answer as a full section. Also tightened FAQ_SYSTEM against cross-article
topic bleed inside the same batched cluster prompt."
```

---

### Task 3: Code-level guard — drop FAQ entries that duplicate a body heading

**Files:**
- Modify: `agents/lead_writer.py` (add `_heading_words`/`_drop_faqs_duplicating_body_headings` near `_build_faq_markdown`; call it in `_execute` right after `body_word_count` is computed, before the FAQ word-count/hard-cap math; persist the deduped list to `faq_json`)
- Modify: `agents/rewriter.py` (same fix, same call site relative to its own body/FAQ split)
- Test: `tests/test_faq_body_dedup.py` (new)

**Interfaces:**
- Produces: `_drop_faqs_duplicating_body_headings(content_clean: str, faqs: list) -> list` in `agents/lead_writer.py`. Imported by `agents/rewriter.py` alongside its existing imports of `_split_faq_section`/`_build_faq_markdown` from `agents.lead_writer`.

This is the real backstop for defect #2 — Task 2's prompt fix helps at planning time (Layer 2, before the body exists), but `lead_writer` can still add unplanned H2s while writing the body (Layer 3), so only a check against the *final* body catches everything.

- [ ] **Step 1: Write the failing test**

Create `tests/test_faq_body_dedup.py`:
```python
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
```

Note: `test_keeps_faqs_that_dont_duplicate_a_heading` asserts the *dating* question survives this function — it's off-topic, but that's Task 4's job (relevance filtering), not this task's (body-duplication filtering). Keeping the assertion narrow avoids the two tasks' tests overlapping in what they claim to guarantee.

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_faq_body_dedup.py -v`
Expected: `ImportError: cannot import name '_drop_faqs_duplicating_body_headings'`.

- [ ] **Step 3: Implement the heading-overlap matcher**

In `agents/lead_writer.py`, add this immediately after `_build_faq_markdown` (after its closing, before `_TLDR_HEADING_RE`):
```python
_HEADING_STOPWORDS = {
    "the", "a", "an", "is", "are", "in", "near", "of", "to", "for", "and",
    "what", "which", "who", "where", "when", "why", "how", "best", "top",
    "does", "do", "you", "your", "on", "at", "with", "about",
}


def _heading_words(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _HEADING_STOPWORDS and len(w) > 2}


def _drop_faqs_duplicating_body_headings(content_clean: str, faqs: list) -> list:
    """
    faq_architect plans FAQs in Layer 2 before the body exists; lead_writer
    can independently add unplanned question-form H2/H3s while writing the
    body in Layer 3 (AEO rule: "All H2s as questions"). Neither process
    sees the other's final output, so the same question sometimes gets
    answered twice: once as a body section, once as an FAQ entry restating
    it. Drop any FAQ whose question shares most of its meaningful words
    with an existing H2/H3 -- the body already answers it.
    """
    if not faqs:
        return faqs
    headings = re.findall(r"^#{2,3}\s*(.+)$", content_clean, re.MULTILINE)
    heading_word_sets = [_heading_words(h) for h in headings]

    kept = []
    for faq in faqs:
        q_words = _heading_words(faq.get("question", ""))
        if not q_words:
            kept.append(faq)
            continue
        is_dup = any(
            len(q_words & hw) / len(q_words) >= 0.7
            for hw in heading_word_sets if hw
        )
        if is_dup:
            print(f"  [lead_writer] Dropping FAQ duplicating a body heading: {faq.get('question')!r}")
            continue
        kept.append(faq)
    return kept
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `pytest tests/test_faq_body_dedup.py -v`
Expected: all 4 tests PASS.

- [ ] **Step 5: Wire the filter into `LeadWriterAgent._execute`, before the FAQ word-count/hard-cap math**

In `agents/lead_writer.py`, change (currently lines 461-465):
```python
        body_with_citations, _ = _split_faq_section(content_with_citations)
        body_clean, _ = _split_faq_section(content_clean)
        body_word_count = len(body_clean.split())

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
```
to:
```python
        body_with_citations, _ = _split_faq_section(content_with_citations)
        body_clean, _ = _split_faq_section(content_clean)
        body_word_count = len(body_clean.split())

        # -- Drop FAQs that just restate a body section, before they count
        # toward the FAQ word budget below --
        faqs = _drop_faqs_duplicating_body_headings(body_clean, faqs)

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
```
(`faqs` is already in scope from `faqs = self._pull_faqs(state, article_id, article)` at line 297; reassigning it here means both `faq_md_preview` at line 469 and the final `faq_md = _build_faq_markdown(faqs)` at line 483 use the deduped list.)

- [ ] **Step 6: Persist the deduped FAQ list back to the DB**

The article's `faq_json` column was written earlier by `faq_architect` and would otherwise disagree with what's actually rendered in `content_md`. In `agents/lead_writer.py`, update the `update_article(...)` call (currently lines 504-511):
```python
        update_article(
            article_id,
            content_md=content_clean,                       # clean, for everyone else
            content_md_with_citations=content_with_citations,  # audit trail, for fact_verifier
            word_count=clean_word_count,
            status="written",
            current_stage="lead_writer",
        )
```
to:
```python
        update_article(
            article_id,
            content_md=content_clean,                       # clean, for everyone else
            content_md_with_citations=content_with_citations,  # audit trail, for fact_verifier
            word_count=clean_word_count,
            faq_json=json.dumps(faqs),                       # keep in sync with what's rendered
            status="written",
            current_stage="lead_writer",
        )
```

- [ ] **Step 7: Apply the identical fix to `agents/rewriter.py`**

In `agents/rewriter.py`, add the import (currently lines 10-13):
```python
from agents.lead_writer import (
    GLOBAL_HARD_WORD_CAP, _truncate_to_word_cap,
    _split_faq_section, _build_faq_markdown, _drop_faqs_duplicating_body_headings,
)
```

Then change (currently lines 133-140):
```python
        body_raw, _ = _split_faq_section(new_content_raw)
        body_clean, _ = _split_faq_section(new_content_clean)
        body_word_count = len(body_clean.split())

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        faqs = json.loads(article.get("faq_json", "[]") or "[]")
        faq_word_count = len(_build_faq_markdown(faqs).split()) if faqs else 0
```
to:
```python
        body_raw, _ = _split_faq_section(new_content_raw)
        body_clean, _ = _split_faq_section(new_content_clean)
        body_word_count = len(body_clean.split())

        # -- Drop FAQs that just restate a body section, before they count
        # toward the FAQ word budget below --
        faqs = json.loads(article.get("faq_json", "[]") or "[]")
        faqs = _drop_faqs_duplicating_body_headings(body_clean, faqs)

        # -- Hard word cap: code-enforced, accounting for the FAQ section --
        faq_word_count = len(_build_faq_markdown(faqs).split()) if faqs else 0
```

Then update the persisted `update_article(...)` call in `agents/rewriter.py` (currently lines 163-169) to also write `faq_json=json.dumps(faqs)`, same reasoning as Step 6:
```python
        update_article(
            article_id,
            content_md=new_content_clean,
            content_md_with_citations=new_content_raw,
            word_count=new_word_count,
            faq_json=json.dumps(faqs),
            current_stage="rewriter",
        )
```

- [ ] **Step 8: Run the full FAQ/word-cap test suite to confirm no regressions**

Run: `pytest tests/test_faq_body_dedup.py tests/test_lead_writer_faq_survival.py tests/test_word_cap_with_faq.py tests/test_lead_writer_no_duplicate_summary.py -v`
Expected: all PASS.

- [ ] **Step 9: Commit**

```bash
git add agents/lead_writer.py agents/rewriter.py tests/test_faq_body_dedup.py
git commit -m "fix: drop FAQ entries that duplicate an existing body heading

faq_architect plans FAQs before the body exists, and lead_writer can add
unplanned H2/H3 sections while writing it -- nothing reconciled the two,
so the same question sometimes got a full body section AND a near-
identical FAQ entry. Confirmed in the Marathahalli cluster (PG cost,
Marathahalli-vs-Whitefield both duplicated body-vs-FAQ). Filter runs
against the article's FINAL body, after lead_writer's own auto-added
sections, so it catches what the outline-context fix (prior commit)
can't. Same fix applied to rewriter.py."
```

---

### Task 4: Code-level guard — filter FAQs that aren't topically relevant to the article

**Files:**
- Modify: `agents/faq_architect.py` (add `_is_faq_relevant_to_article`, apply it to every FAQ — not just the real-PAA ones already filtered by `_relevant_paa_for_article` — right before persisting `faq_json`)
- Test: `tests/test_faq_relevance_filter.py` (new)

**Interfaces:**
- Produces: `_is_faq_relevant_to_article(question: str, title: str, primary_kw: str, outline_headings: str) -> bool` in `agents/faq_architect.py`.
- Consumes: reuses the same word-overlap approach `_relevant_paa_for_article` (already in this file) uses, so the two functions agree on what "relevant" means.

- [ ] **Step 1: Write the failing test**

Create `tests/test_faq_relevance_filter.py`:
```python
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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_faq_relevance_filter.py -v`
Expected: `ImportError: cannot import name '_is_faq_relevant_to_article'`.

- [ ] **Step 3: Implement the relevance check**

In `agents/faq_architect.py`, add this right after `_format_outline_headings` (from Task 2):
```python
def _is_faq_relevant_to_article(question: str, title: str, primary_kw: str, outline_headings: str) -> bool:
    """
    Same word-overlap approach as _relevant_paa_for_article, but applied to
    EVERY FAQ (real-PAA-derived and invented alike) as a final gate. Real
    PAA questions are already pre-filtered before reaching the LLM, so
    they'll almost always pass this too -- this exists to catch invented
    questions that drifted onto a sibling article's topic (e.g. a
    restaurant or hospital question landing in a location/pincode guide).
    """
    if not question:
        return False
    q_words = set(question.lower().split())
    title_words = set(title.lower().split())
    kw_words = set(primary_kw.lower().split()) if primary_kw else set()
    outline_words = set(outline_headings.lower().split()) if outline_headings else set()

    if len(title_words & q_words) >= 2:
        return True
    if kw_words and len(kw_words & q_words) >= 2:
        return True
    if outline_words and len(outline_words & q_words) >= 3:
        return True
    return False
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `pytest tests/test_faq_relevance_filter.py -v`
Expected: all 3 tests PASS.

- [ ] **Step 5: Apply the filter to both the primary and gap-fill FAQ results before persisting**

In `agents/faq_architect.py`, in `_execute`, change the persistence loop (currently lines 165-173):
```python
        # Persist FAQs on each article in DB
        total_faqs = 0
        for art_id, faqs in faqs_by_article.items():
            if isinstance(faqs, list):
                total_faqs += len(faqs)
                try:
                    update_article(art_id, faq_json=json.dumps(faqs))
                except Exception as e:
                    print(f"  Warning: Could not save FAQs for {art_id}: {e}")
```
to:
```python
        # Build a lookup so the relevance filter has title/keyword/outline context per article
        articles_by_id = {a["id"]: a for a in articles}

        def _filter_relevant(art_id: str, faqs: list) -> list:
            art = articles_by_id.get(art_id)
            if not art:
                return faqs
            kw = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = kw.get("primary", art["title"]) if isinstance(kw, dict) else art["title"]
            outline_headings = _format_outline_headings(json.loads(art.get("outline", "[]") or "[]"))
            kept = []
            for faq in faqs:
                if _is_faq_relevant_to_article(faq.get("question", ""), art["title"], pk, outline_headings):
                    kept.append(faq)
                else:
                    print(f"  [faq_architect] Dropping off-topic FAQ for {art_id}: {faq.get('question')!r}")
            return kept

        # Persist FAQs on each article in DB
        total_faqs = 0
        for art_id, faqs in faqs_by_article.items():
            if isinstance(faqs, list):
                faqs = _filter_relevant(art_id, faqs)
                faqs_by_article[art_id] = faqs
                total_faqs += len(faqs)
                try:
                    update_article(art_id, faq_json=json.dumps(faqs))
                except Exception as e:
                    print(f"  Warning: Could not save FAQs for {art_id}: {e}")
```

Then apply the same filter to the gap-fill loop (currently lines 203-210):
```python
            for art_id, faqs in gap_faqs.items():
                if isinstance(faqs, list) and faqs:
                    faqs_by_article[art_id] = faqs
                    total_faqs += len(faqs)
                    try:
                        update_article(art_id, faq_json=json.dumps(faqs))
                    except Exception:
                        pass
```
to:
```python
            for art_id, faqs in gap_faqs.items():
                if isinstance(faqs, list) and faqs:
                    faqs = _filter_relevant(art_id, faqs)
                    faqs_by_article[art_id] = faqs
                    total_faqs += len(faqs)
                    try:
                        update_article(art_id, faq_json=json.dumps(faqs))
                    except Exception:
                        pass
```

- [ ] **Step 6: Run the full faq_architect test suite to confirm no regressions**

Run: `pytest tests/test_faq_relevance_filter.py tests/test_faq_architect_outline_context.py -v`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add agents/faq_architect.py tests/test_faq_relevance_filter.py
git commit -m "fix: filter FAQs that aren't topically relevant to their article

_relevant_paa_for_article only filtered real PAA questions before they
reached the LLM; invented questions had no relevance check at all, and
the whole cluster's articles are named in one batched prompt, so
off-topic questions (a restaurant question in a location guide, a
'dating spots' question with no real-estate relevance at all) leaked
through. Confirmed in marathahalli-location-overview's FAQ list. Applies
the same word-overlap test to every FAQ, real or invented, right before
it's persisted."
```

---

### Task 5: Shorten FAQ answers to 1-2 direct sentences

**Files:**
- Modify: `prompts/faq_architect.md:8-9`
- Modify: `agents/faq_architect.py:43-47` (`FAQ_SYSTEM`)
- Modify: `agents/lead_writer.py:344-350,618-628` (the two AEO instruction blocks — same locations touched in Task 1, so do this task after Task 1 lands to avoid conflicting edits to the same lines)
- Modify: `agents/faq_architect.py` (add `_tighten_faq_answer` — mechanical truncation backstop, same "correction in code, not another LLM round-trip" pattern as the meta-tag length fix in the July 9 plan)
- Test: `tests/test_faq_answer_length.py` (new)

**Interfaces:**
- Produces: `_tighten_faq_answer(answer: str, max_words: int = 30) -> str` in `agents/faq_architect.py`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_faq_answer_length.py`:
```python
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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_faq_answer_length.py -v`
Expected: `ImportError: cannot import name '_tighten_faq_answer'`.

- [ ] **Step 3: Implement `_tighten_faq_answer`**

In `agents/faq_architect.py`, add near the top of the file, after the imports:
```python
import re as _re_faq


def _tighten_faq_answer(answer: str, max_words: int = 30) -> str:
    """
    Mechanical backstop for FAQ answer length -- same pattern as the
    meta-tag length correction: fix in code rather than an LLM round-trip,
    since the fix (cut at a sentence boundary) is deterministic. Prefers
    keeping whole sentences; only hard-cuts mid-sentence if the first
    sentence alone already exceeds the limit.
    """
    if not answer:
        return answer
    words = answer.split()
    if len(words) <= max_words:
        return answer

    sentences = _re_faq.split(r"(?<=[.!?])\s+", answer.strip())
    kept = []
    word_count = 0
    for sentence in sentences:
        sentence_words = len(sentence.split())
        if word_count + sentence_words > max_words and kept:
            break
        kept.append(sentence)
        word_count += sentence_words
        if word_count >= max_words:
            break

    if kept:
        return " ".join(kept)

    # First sentence alone is already over the limit -- hard-cut it.
    return " ".join(words[:max_words]).rstrip(",;:") + "."
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `pytest tests/test_faq_answer_length.py -v`
Expected: all 3 tests PASS.

- [ ] **Step 5: Apply the tightening function to every FAQ answer before persisting**

In `agents/faq_architect.py`, inside the `_filter_relevant` helper added in Task 4 Step 5, tighten answers before returning:
```python
        def _filter_relevant(art_id: str, faqs: list) -> list:
            art = articles_by_id.get(art_id)
            if not art:
                return faqs
            kw = json.loads(art.get("target_keywords", "{}") or "{}")
            pk = kw.get("primary", art["title"]) if isinstance(kw, dict) else art["title"]
            outline_headings = _format_outline_headings(json.loads(art.get("outline", "[]") or "[]"))
            kept = []
            for faq in faqs:
                if not _is_faq_relevant_to_article(faq.get("question", ""), art["title"], pk, outline_headings):
                    print(f"  [faq_architect] Dropping off-topic FAQ for {art_id}: {faq.get('question')!r}")
                    continue
                faq["answer"] = _tighten_faq_answer(faq.get("answer", ""))
                kept.append(faq)
            return kept
```

- [ ] **Step 6: Lower the word-count target in both prompts**

In `prompts/faq_architect.md`, change (currently lines 8-9):
```markdown
Each FAQ answer should be:
- 40-60 words (optimal for featured snippets)
```
to:
```markdown
Each FAQ answer should be:
- 1-2 short sentences, 15-25 words maximum. Answer the question in the first clause --
  no throat-clearing, no "it depends", no multi-part explanation. If a number answers
  it, lead with the number.
```

In `agents/faq_architect.py`, in `FAQ_SYSTEM` (touched again after Task 2's Step 4 edit — final state should read):
```python
Each FAQ must:
- Be a real question people search for (start with who/what/where/when/why/how)
- Have a direct answer in 1-2 short sentences, 15-25 words maximum -- lead with the
  number or fact that answers the question, no throat-clearing
- Include at least one specific data point where possible
- Target a unique long-tail keyword
- NOT duplicate a topic already listed as something "Body will already cover" for that
  article -- if a topic is already a planned section, don't also make it an FAQ
- NOT belong to a different article's topic (e.g. don't ask about restaurants, hospitals,
  or schools in an article about pincode/location -- that's a different article's job)
```

- [ ] **Step 7: Lower the word-count target in the two AEO instruction blocks in `agents/lead_writer.py`**

These are the same two blocks Task 1 Step 6 already edited. Starting from Task 1's output, change `aeo_rule`'s `"≥10 FAQs with ≤50-word direct answers."` to `"≥10 FAQs with 1-2 sentence, ≤25-word direct answers."`, and change `_build_seo_block`'s `"Each answer must be ≤50 words and answer the question directly in sentence 1."` to `"Each answer must be 1-2 sentences, ≤25 words, and answer the question directly in sentence 1."`.

- [ ] **Step 8: Run the full faq_architect test suite to confirm no regressions**

Run: `pytest tests/test_faq_answer_length.py tests/test_faq_relevance_filter.py tests/test_faq_architect_outline_context.py -v`
Expected: all PASS.

- [ ] **Step 9: Commit**

```bash
git add prompts/faq_architect.md agents/faq_architect.py agents/lead_writer.py tests/test_faq_answer_length.py
git commit -m "fix: shorten FAQ answers from 40-60 words to 1-2 direct sentences

40-60 words reliably produced 2-3 sentence answers (confirmed across
every FAQ in the Marathahalli cluster), not the direct, skimmable
answers AEO/featured-snippet placement actually rewards. Lowered the
target to 15-25 words in both prompts touching FAQ generation, and
added a mechanical sentence-boundary truncation backstop so answers
that still overshoot get cut in code, not via another LLM round-trip."
```

---

## Testing Summary

- `tests/test_lead_writer_no_duplicate_summary.py` — Key Takeaways heading detection, dedupe-vs-rename behavior, no-op cases.
- `tests/test_faq_architect_outline_context.py` — outline headings correctly extracted and formatted for the FAQ prompt.
- `tests/test_faq_body_dedup.py` — FAQs matching an existing body H2/H3 get dropped; non-matching FAQs survive.
- `tests/test_faq_relevance_filter.py` — on-topic questions pass, off-topic (sibling-article-topic and generic-lifestyle) questions fail.
- `tests/test_faq_answer_length.py` — short answers untouched, long answers cut at a sentence boundary, pathological no-period answers hard-cut without exceeding the word cap.

## Rollout

New articles only. Once this lands, run one fresh single-cluster generation (any small locality, 3-4 articles) and manually re-audit it the same way this plan's root-cause investigation did — confirm no duplicate summary blocks, no FAQ/body overlap, no off-topic FAQs, and FAQ answers reading as 1-2 direct sentences — before considering whether the 12 existing Marathahalli articles need a separate backfill pass (explicitly out of scope here; ask the user first).
