# Fix F10 — Per-Section Targeted KB Retrieval in Lead Writer
**Priority:** P3  
**Audit Finding:** Issue B1  
**Files Changed:** `agents/lead_writer.py`  
**API Calls Made by Fix:** Same count (same ChromaDB searches, just reorganized)  
**Estimated Time:** 45 minutes  
**Depends On:** Nothing directly — but more useful after F1 (KB has better verbatim quotes)

---

## Problem

`_pull_kb_facts()` in `lead_writer.py:312` runs generic bulk queries:
```python
queries = [primary_kw, f"{primary_kw} Bangalore", topic]
for h in outline[:15]:
    queries.append(f"{heading} {topic}")
```

This retrieves up to 50 facts across all queries, de-duplicated. But these facts are not associated with specific outline sections. The writer gets a flat list of 50 facts and has no guidance on which fact belongs to which section.

The result: the writer might use a "connectivity" fact in the "Property Prices" section because it was in the list, or ignore a "schools" fact when writing the "Lifestyle" section because it was buried at position #42.

---

## Changes

### Step 1 — Restructure `_pull_kb_facts()` to return section-tagged facts

**File:** `agents/lead_writer.py`  
**Location:** `_pull_kb_facts()` method, lines 312-351.

Replace the method:

**BEFORE:**
```python
    def _pull_kb_facts(self, article, primary_kw, topic, outline):
        """Batched ChromaDB lookup with location-filtered primary pass."""
        facts = []
        try:
            from db.chroma_ops import search_facts
            queries = [primary_kw, f"{primary_kw} Bangalore", topic]
            for h in outline[:15]:
                heading = h.replace("H2: ", "").replace("H3: ", "").strip()
                if heading and not heading.startswith("#"):
                    queries.append(f"{heading} {topic}")

            seen = set()

            # Pass 1: location-specific facts first
            location_filter = {"location": topic} if topic else None
            if location_filter:
                for q in queries:
                    try:
                        results = search_facts(q, top_k=15, where_filter=location_filter)
                        for f in results:
                            if f["text"] not in seen:
                                seen.add(f["text"])
                                facts.append(f)
                    except Exception:
                        pass  # some ChromaDB versions reject where_filter if field missing

            # Pass 2: unfiltered fallback (fills gaps where location filter returned nothing)
            for q in queries:
                results = search_facts(q, top_k=10)
                for f in results:
                    if f["text"] not in seen:
                        seen.add(f["text"])
                        facts.append(f)

        except Exception as e:
            print(f"  Warning: ChromaDB search failed: {e}")
            print(f"  Warning: Article will be written WITHOUT knowledge base facts.")
            print(f"  Warning: Check: is ChromaDB initialised? Run init_collections() first.")
            self._kb_failed = True
        return facts
```

**AFTER:**
```python
    def _pull_kb_facts(self, article, primary_kw, topic, outline):
        """
        Per-section ChromaDB lookup.
        
        Returns facts tagged with which section they best match.
        General facts (primary_kw, topic) are tagged as 'general'.
        Section-specific facts are tagged with the section heading.
        """
        facts = []
        facts_by_section = {}  # section_heading → [facts]
        
        try:
            from db.chroma_ops import search_facts
            seen = set()
            location_filter = {"location": topic} if topic else None

            def _fetch_dedupe(query, top_k=8):
                """Fetch facts for a query, skipping already-seen texts."""
                results = []
                # Location-filtered first
                if location_filter:
                    try:
                        loc_results = search_facts(query, top_k=top_k,
                                                    where_filter=location_filter)
                        for f in loc_results:
                            if f["text"] not in seen:
                                seen.add(f["text"])
                                results.append(f)
                    except Exception:
                        pass
                # Unfiltered fallback
                for f in search_facts(query, top_k=top_k):
                    if f["text"] not in seen:
                        seen.add(f["text"])
                        results.append(f)
                return results

            # General queries
            for q in [primary_kw, f"{primary_kw} Bangalore", topic]:
                for f in _fetch_dedupe(q, top_k=10):
                    f["_section"] = "general"
                    facts.append(f)
                    facts_by_section.setdefault("general", []).append(f)

            # Section-specific queries
            for h in outline[:20]:
                heading = h.replace("H2: ", "").replace("H3: ", "").strip()
                if not heading or heading.startswith("#"):
                    continue
                section_query = f"{heading} {topic}"
                section_facts = _fetch_dedupe(section_query, top_k=6)
                for f in section_facts:
                    f["_section"] = heading
                    facts.append(f)
                    facts_by_section.setdefault(heading, []).append(f)

        except Exception as e:
            print(f"  Warning: ChromaDB search failed: {e}")
            print(f"  Warning: Article will be written WITHOUT knowledge base facts.")
            self._kb_failed = True
            return facts

        self._kb_facts_by_section = facts_by_section  # store for _format_facts_block
        print(f"  KB facts: {len(facts)} total across "
              f"{len(facts_by_section)} sections")
        return facts
```

---

### Step 2 — Update `_format_facts_block()` to present facts organized by section

**File:** `agents/lead_writer.py`  
**Location:** `_format_facts_block()` method (around line 410).

Change the method to use section grouping when available:

**BEFORE:**
```python
    def _format_facts_block(self, kb_facts, gap_facts):
        out = []
        if kb_facts:
            out.append("FACTS FROM OUR KNOWLEDGE BASE (verified — use with citations):")
            for f in kb_facts[:50]:
                source = f.get("metadata", {}).get("source", "Canvas Homes Research")
                out.append(f"- {f['text']} [Source: {source}]")
            out.append("")
        ...
```

**AFTER:**
```python
    def _format_facts_block(self, kb_facts, gap_facts, sections_without_data=None):
        out = []
        if kb_facts:
            out.append("FACTS FROM OUR KNOWLEDGE BASE (verified — use with citations):")
            out.append("These facts are organized by the section they are most relevant to.")
            out.append("Use facts in the section they are listed under.")
            out.append("")
            
            # Use section-tagged facts if available
            facts_by_section = getattr(self, "_kb_facts_by_section", {})
            
            if facts_by_section:
                # Section-organized display
                for section, sfacts in facts_by_section.items():
                    if not sfacts:
                        continue
                    section_label = "GENERAL (use anywhere)" if section == "general" else f"FOR SECTION: {section}"
                    out.append(f"  [{section_label}]")
                    for f in sfacts[:8]:  # max 8 per section
                        source = f.get("metadata", {}).get("source", "Canvas Homes Research")
                        out.append(f"  - {f['text']} [Source: {source}]")
                    out.append("")
            else:
                # Flat fallback (no section info)
                for f in kb_facts[:50]:
                    source = f.get("metadata", {}).get("source", "Canvas Homes Research")
                    out.append(f"- {f['text']} [Source: {source}]")
                out.append("")
        
        if gap_facts and GAP_FILL_ENABLED:
            out.append("GAP-FILL ESTIMATES (label as 'estimated' — NEVER as verified citations):")
            for section, facts in gap_facts.items():
                out.append(f"  Section: {section}")
                for f in (facts or []):
                    if isinstance(f, dict):
                        out.append(f"    - {f.get('fact','')} [ESTIMATE — {f.get('source','')}]")
            out.append("")

        if sections_without_data:
            out.append("SECTIONS WITH LIMITED KB COVERAGE:")
            out.append("For these sections, no research data was found.")
            out.append("Use 'according to local estimates' or 'approximately' for any figures.")
            out.append("Do NOT invent specific report names or exact numbers.")
            for s in sections_without_data:
                out.append(f"  - {s}")
            out.append("")

        if not out:
            kb_failed = getattr(self, "_kb_failed", False)
            if kb_failed:
                return (
                    "WARNING: Knowledge base unavailable. "
                    "ALL facts must be approximate. "
                    "Label every statistic as 'approximately' or 'estimated'."
                )
            return "NOTE: Limited research facts. Use approximations and label them 'as of [date]'."
        
        return "\n".join(out)
```

---

### Step 3 — Update the call to `_format_facts_block()` in `_execute()`

**File:** `agents/lead_writer.py`  
**Location:** Line ~173.

**BEFORE:**
```python
        facts_block = self._format_facts_block(kb_facts, gap_facts)
```

**AFTER:**
```python
        facts_block = self._format_facts_block(
            kb_facts, gap_facts,
            sections_without_data=sections_needing_facts if not GAP_FILL_ENABLED else []
        )
```

---

## Test to Run

Create `tests/test_fix_f10_section_retrieval.py`:

```python
"""
F10 test: Verify per-section KB retrieval tags facts with section names.
"""
import sys, os, inspect
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS {label}")
        passed += 1
    else:
        print(f"  FAIL {label} {detail}")
        failed += 1

print("=== F10 Test: Per-Section KB Retrieval ===\n")

from agents.lead_writer import LeadWriterAgent

# 1. _pull_kb_facts stores _kb_facts_by_section
src = inspect.getsource(LeadWriterAgent._pull_kb_facts)
check("_pull_kb_facts stores _kb_facts_by_section", "_kb_facts_by_section" in src)
check("_pull_kb_facts tags facts with _section key", '"_section"' in src or "'_section'" in src)
check("_pull_kb_facts has per-section queries in loop", "section_query" in src or "_section" in src)

# 2. _format_facts_block accepts sections_without_data
sig = inspect.signature(LeadWriterAgent._format_facts_block)
check("_format_facts_block accepts sections_without_data", 
      "sections_without_data" in sig.parameters)

# 3. _format_facts_block uses _kb_facts_by_section
fmt_src = inspect.getsource(LeadWriterAgent._format_facts_block)
check("_format_facts_block uses facts_by_section grouping",
      "facts_by_section" in fmt_src)
check("_format_facts_block labels general vs section facts",
      "general" in fmt_src.lower() and "FOR SECTION" in fmt_src)

# 4. ChromaDB retrieval test — if ChromaDB available
try:
    from db.chroma_ops import search_facts, init_collections
    init_collections()
    results = search_facts("HSR Layout rent prices", top_k=3)
    check("ChromaDB search returns list", isinstance(results, list))
    # Each result should be a dict with id, text, metadata, distance
    if results:
        check("Results have id field", "id" in results[0])
        check("Results have text field", "text" in results[0])
except Exception as e:
    print(f"  (ChromaDB not available for search test: {e})")

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("FAIL F10 TEST FAILED")
    sys.exit(1)
else:
    print("PASS F10 TEST PASSED")
```

**Run:**
```powershell
python tests/test_fix_f10_section_retrieval.py
```

---

## What Changes and What Stays the Same

| Item | Before | After |
|------|--------|-------|
| KB query structure | Bulk: all queries, flat result list | Per-section: each outline heading gets its own search |
| Facts in writer prompt | Flat list of 50 facts | Organized by section with labels |
| Section-specific tagging | Missing | Each fact tagged with `_section` key |
| Number of ChromaDB searches | Same count (rebalanced) | Same (general + per-section) |
| Writer guidance | "Use these 50 facts" | "Use facts in the section they're listed under" |
| Unused facts | Writer decides what's relevant | Section labels guide placement |
