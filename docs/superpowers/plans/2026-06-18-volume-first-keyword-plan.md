# Volume-First Keyword Plan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace blind PAA-based keyword selection with real SerpAPI volume data flowing end-to-end from the SEO Intelligence Engine through to the lead writer brief and the article report UI.

**Architecture:** `seo_intelligence_engine` already fetches real volumes via SerpAPI but the volume→keyword-group mapping fails silently (exact-string lookup never matches PAA-form primary keywords). Fix is three-layered: (1) smart best-volume match in the engine, (2) new `keyword_plan` output with per-group density targets passed through `research_prompt_generator` into each article's `keyword_density_plan` field, (3) lead_writer reads the plan directly and the article report UI renders it as a full table.

**Tech Stack:** Python 3.11, FastAPI + Jinja2 (`fastapi.templating.Jinja2Templates`), SerpAPI (already integrated), existing `StateKeys.INTELLIGENCE_BRIEF` pipeline state key.

---

## File Map

| File | Change |
|---|---|
| `agents/seo_intelligence_engine.py` | Fix volume lookup; add `_density_targets()` module function; add `_build_keyword_plan()` method; add `keyword_plan` to `_execute` return |
| `agents/research_prompt_generator.py` | Read `keyword_plan` from intel brief; pass `group_plan` to `_build_article_seo_brief`; add `keyword_density_plan` field to each article SEO brief |
| `agents/lead_writer.py` | Use `keyword_density_plan` as primary path in `_build_keyword_frequency_block` |
| `templates/_article_report.html` | Fix Section A monthly-searches stat to show integer; add Section F full keyword plan table |

---

## Task 1: Fix volume lookup in `seo_intelligence_engine._build_content_brief_signals`

**Files:**
- Modify: `agents/seo_intelligence_engine.py:804-820`

The current word-overlap fallback maximises *overlap count*, not *volume*. A group whose primary keyword is `"Why is HSR Layout famous"` never matches `"restaurants in hsr layout"` (wrong words) so `volume_data` ends up `{}` and every downstream field is 0. The fix: also normalise the first two lookups to lowercase, and in the fallback loop rank by `(overlap ≥ 1, volume DESC)` so the highest-traffic matching keyword wins.

- [ ] **Step 1: Replace the volume lookup block (lines 804-820)**

Replace this block in `agents/seo_intelligence_engine.py`:

```python
            volume_data = keyword_volumes.get(primary_kw, {})
            if not volume_data:
                for kw in supporting:
                    if kw in keyword_volumes:
                        volume_data = keyword_volumes[kw]
                        break
            if not volume_data and keyword_volumes:
                # KP returns idea keywords (not the original inputs), so do a
                # word-overlap match to find the best proxy volume
                group_words = set((primary_kw + " " + " ".join(supporting)).lower().split())
                best_kp_key, best_overlap = None, 0
                for kp_kw in keyword_volumes:
                    overlap = len(group_words & set(kp_kw.lower().split()))
                    if overlap > best_overlap:
                        best_overlap, best_kp_key = overlap, kp_kw
                if best_kp_key and best_overlap >= 1:
                    volume_data = {**keyword_volumes[best_kp_key], "source": "kp_proxy"}
```

With this replacement:

```python
            # 1. Exact match (case-insensitive)
            volume_data = (
                keyword_volumes.get(primary_kw)
                or keyword_volumes.get(primary_kw.lower())
                or {}
            )
            # 2. Supporting keyword exact match
            if not volume_data:
                for kw in supporting:
                    vol = keyword_volumes.get(kw) or keyword_volumes.get(kw.lower())
                    if vol:
                        volume_data = vol
                        break
            # 3. Best-volume word-overlap match across entire keyword_volumes dict
            #    Ranks by (has_overlap, volume DESC) so highest-traffic keyword wins.
            if not volume_data and keyword_volumes:
                group_text = (primary_kw + " " + " ".join(supporting)).lower()
                group_words = {
                    w for w in group_text.split()
                    if len(w) > 3 and w not in _STOPWORDS
                }
                best_vol, best_kp_key = 0, None
                for kp_kw, kp_data in keyword_volumes.items():
                    kp_words = {
                        w for w in kp_kw.lower().split()
                        if len(w) > 3 and w not in _STOPWORDS
                    }
                    if len(group_words & kp_words) >= 1:
                        vol = kp_data.get("avg_monthly_searches", 0)
                        if vol > best_vol:
                            best_vol, best_kp_key = vol, kp_kw
                if best_kp_key:
                    volume_data = {
                        **keyword_volumes[best_kp_key],
                        "matched_from": best_kp_key,
                        "source": "kp_best_volume",
                    }
```

- [ ] **Step 2: Add `best_volume_keyword` to the brief_signals dict**

Inside the same `for group in keyword_groups:` loop, the `best_kp_key` variable goes out of scope before `brief_signals.append`. We need to capture it. Add one line after the volume lookup block and before the SERP signals block (around line 822):

```python
            _best_volume_kw = best_kp_key if "best_kp_key" in dir() else None
```

Wait — `best_kp_key` is only defined when path 3 runs. Use this instead — change the volume lookup so it always tracks the best keyword:

In the volume lookup replacement above, change path 3's final two lines to:

```python
                if best_kp_key:
                    volume_data = {
                        **keyword_volumes[best_kp_key],
                        "matched_from": best_kp_key,
                        "source": "kp_best_volume",
                    }
            _suggested_primary = volume_data.get("matched_from", "")
```

Then in `brief_signals.append({...})` (around line 878), add one field after `"volume": volume_data,`:

```python
                "suggested_primary_keyword": _suggested_primary,
```

- [ ] **Step 3: Commit**

```
git add agents/seo_intelligence_engine.py
git commit -m "fix: volume lookup in content_brief_signals uses highest-volume match, not highest-overlap"
```

---

## Task 2: Add `_density_targets()` module-level function to `seo_intelligence_engine.py`

**Files:**
- Modify: `agents/seo_intelligence_engine.py` — add after the `_classify_opportunity` function (end of file, ~line 931)

`_density_targets` is a pure function (no class state needed) that computes exact keyword frequency targets from volume and word count. Placing it at module level keeps it importable and testable without instantiating the agent.

- [ ] **Step 1: Add the function**

Append to the end of `agents/seo_intelligence_engine.py`, after the `_classify_opportunity` function:

```python
def _density_targets(primary_kw: str, avg_volume: int, word_target: int) -> dict:
    """
    Compute keyword frequency targets based on monthly search volume and word count.

    Returns a dict with target counts for primary, secondary, and LSI tiers.
    The per-1000-words rate scales with volume so high-traffic pages carry
    the keyword more often while staying within natural density bounds.
    """
    if avg_volume > 10_000:
        per_1000 = 3.0
    elif avg_volume > 2_000:
        per_1000 = 2.5
    elif avg_volume > 500:
        per_1000 = 2.0
    else:
        per_1000 = 1.5

    primary_count   = max(3, min(15, round(per_1000 * word_target / 1000)))
    secondary_count = max(2, primary_count // 2)
    lsi_count       = max(1, primary_count // 4)

    return {
        "primary":   {"keyword": primary_kw, "target_count": primary_count, "per_1000_words": per_1000},
        "secondary": {"target_count": secondary_count},
        "lsi":       {"target_count": lsi_count},
        "word_target_assumed": word_target,
    }
```

- [ ] **Step 2: Write a quick unit test**

Create `tests/test_seo_intel_density.py`:

```python
"""Unit tests for _density_targets helper."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.seo_intelligence_engine import _density_targets


def test_high_volume_gives_more_mentions():
    result = _density_targets("restaurants in hsr layout", 33_100, 2000)
    assert result["primary"]["target_count"] >= 6
    assert result["primary"]["per_1000_words"] == 3.0


def test_low_volume_gives_minimum():
    result = _density_targets("why is hsr layout famous", 50, 2000)
    assert result["primary"]["target_count"] == 3
    assert result["primary"]["per_1000_words"] == 1.5


def test_secondary_is_half_primary():
    result = _density_targets("hsr layout rent", 720, 2000)
    primary = result["primary"]["target_count"]
    secondary = result["secondary"]["target_count"]
    assert secondary == max(2, primary // 2)


def test_word_target_recorded():
    result = _density_targets("hsr layout", 1000, 1800)
    assert result["word_target_assumed"] == 1800
```

- [ ] **Step 3: Run the test — expect PASS**

```
cd C:\Users\Shrey\OneDrive\Desktop\BlogContent-AI-Agent-Swarm
python -m pytest tests/test_seo_intel_density.py -v
```

Expected output: 4 passed.

- [ ] **Step 4: Commit**

```
git add agents/seo_intelligence_engine.py tests/test_seo_intel_density.py
git commit -m "feat: add _density_targets() module function for data-backed keyword frequency targets"
```

---

## Task 3: Add `_build_keyword_plan()` method to `SeoIntelligenceEngine`

**Files:**
- Modify: `agents/seo_intelligence_engine.py` — new method inside `SeoIntelligenceEngine` class, before `_build_content_brief_signals`

This is the core of the feature. For each keyword group from `keyword_mapper`, it finds every keyword in the SerpAPI volume dict that shares at least one meaningful word, sorts them by volume, and produces:
- `recommended_primary`: the highest-traffic keyword for that group
- `secondary_keywords`: next 5 by volume (≥100/mo)
- `long_tail_keywords`: next 5 below 100/mo
- `density_targets`: exact usage counts from `_density_targets()`
- `primary_justification`: human-readable reasoning string

- [ ] **Step 1: Add the method inside `SeoIntelligenceEngine` class**

Add this method to `SeoIntelligenceEngine` immediately before `_build_content_brief_signals` (around line 762):

```python
    def _build_keyword_plan(
        self,
        keyword_volumes: dict,
        keyword_groups: list,
        topic: str,
        default_word_target: int = 2000,
    ) -> dict:
        """
        Produce a data-backed keyword plan from real SerpAPI volumes.

        For each keyword group from keyword_mapper:
          - Finds all keywords in keyword_volumes sharing ≥1 meaningful word
          - Selects highest-volume keyword as the recommended primary
          - Classifies secondary (≥100/mo) and long-tail (<100/mo) keywords
          - Computes density targets via _density_targets()
          - Emits a human-readable justification string

        Returns a dict stored in INTELLIGENCE_BRIEF['keyword_plan'].
        """
        if not keyword_volumes:
            return {
                "groups": [],
                "top_keywords_by_volume": [],
                "total_keywords_analyzed": 0,
                "volume_source": "none",
            }

        # Global top-30 keywords by volume for the UI overview table
        sorted_all = sorted(
            [(kw, d) for kw, d in keyword_volumes.items()
             if d.get("avg_monthly_searches", 0) > 0],
            key=lambda x: x[1]["avg_monthly_searches"],
            reverse=True,
        )
        top_keywords = [
            {
                "keyword":      kw,
                "volume":       d["avg_monthly_searches"],
                "volume_range": d.get("volume_range", ""),
                "competition":  d.get("competition", "medium"),
            }
            for kw, d in sorted_all[:30]
        ]

        group_plans = []
        for group in keyword_groups:
            if not isinstance(group, dict):
                continue

            original_primary = group.get("primary_keyword", "")
            supporting       = group.get("supporting_keywords", []) or []
            group_name       = group.get("group_name", original_primary)

            # Build search vocabulary for this group (deduplicated, stopwords removed)
            group_text = (original_primary + " " + group_name + " " + " ".join(supporting)).lower()
            group_words = {
                w for w in group_text.split()
                if len(w) > 3 and w not in _STOPWORDS
            }

            # Find every SerpAPI keyword that overlaps with this group
            matching: list[dict] = []
            for kp_kw, kp_data in keyword_volumes.items():
                kp_words = {
                    w for w in kp_kw.lower().split()
                    if len(w) > 3 and w not in _STOPWORDS
                }
                if len(group_words & kp_words) >= 1 and kp_data.get("avg_monthly_searches", 0) > 0:
                    matching.append({
                        "keyword":      kp_kw,
                        "volume":       kp_data["avg_monthly_searches"],
                        "volume_range": kp_data.get("volume_range", ""),
                        "competition":  kp_data.get("competition", "medium"),
                        "overlap":      len(group_words & kp_words),
                    })

            if not matching:
                group_plans.append({
                    "group_name":                group_name,
                    "original_primary":          original_primary,
                    "recommended_primary":       original_primary,
                    "recommended_primary_volume": 0,
                    "primary_justification":     "No SerpAPI volume data found for this group",
                    "secondary_keywords":        [],
                    "long_tail_keywords":        [],
                    "density_targets":           _density_targets(original_primary, 0, default_word_target),
                })
                continue

            # Sort: highest volume first, then overlap as tiebreaker
            matching.sort(key=lambda x: (x["volume"], x["overlap"]), reverse=True)

            recommended = matching[0]
            secondary   = [kw for kw in matching[1:11] if kw["volume"] >= 100][:5]
            long_tail   = [kw for kw in matching[1:16] if kw["volume"] < 100][:5]

            # Human-readable justification
            original_lower = original_primary.lower()
            rec_lower      = recommended["keyword"].lower()
            if original_lower == rec_lower or original_lower in rec_lower:
                justification = (
                    f"{recommended['volume']:,}/mo via SerpAPI "
                    f"({recommended['volume_range']}, {recommended['competition']} competition)"
                )
            else:
                orig_vol = next(
                    (kw["volume"] for kw in matching if kw["keyword"].lower() == original_lower),
                    0,
                )
                orig_str = f"{orig_vol:,}/mo" if orig_vol else "no volume data"
                justification = (
                    f"Switched from '{original_primary}' ({orig_str}) to "
                    f"'{recommended['keyword']}' ({recommended['volume']:,}/mo, "
                    f"{recommended['volume_range']}, {recommended['competition']} competition) "
                    f"— higher search volume"
                )

            group_plans.append({
                "group_name":                group_name,
                "original_primary":          original_primary,
                "recommended_primary":       recommended["keyword"],
                "recommended_primary_volume": recommended["volume"],
                "primary_justification":     justification,
                "secondary_keywords":        secondary,
                "long_tail_keywords":        long_tail,
                "density_targets":           _density_targets(
                    recommended["keyword"],
                    recommended["volume"],
                    default_word_target,
                ),
            })

        print(
            f"  Keyword plan: {len(group_plans)} groups | "
            f"top keyword: {top_keywords[0]['keyword'] if top_keywords else '—'} "
            f"({top_keywords[0]['volume']:,}/mo)" if top_keywords else ""
        )
        return {
            "groups":                  group_plans,
            "top_keywords_by_volume":  top_keywords,
            "total_keywords_analyzed": len(keyword_volumes),
            "volume_source":           "SerpAPI",
        }
```

- [ ] **Step 2: Write a unit test**

Append to `tests/test_seo_intel_density.py`:

```python
from agents.seo_intelligence_engine import SeoIntelligenceEngine


def _make_agent():
    """Create a minimal agent instance for testing."""
    return SeoIntelligenceEngine.__new__(SeoIntelligenceEngine)


def test_build_keyword_plan_selects_highest_volume():
    agent = _make_agent()
    keyword_volumes = {
        "restaurants in hsr layout":      {"avg_monthly_searches": 33100, "volume_range": "10K-100K", "competition": "low"},
        "best restaurants hsr layout":    {"avg_monthly_searches": 6600,  "volume_range": "1K-10K",  "competition": "low"},
        "hsr layout flat for sale":       {"avg_monthly_searches": 3600,  "volume_range": "1K-10K",  "competition": "high"},
    }
    keyword_groups = [
        {
            "group_name": "Dining & Entertainment",
            "primary_keyword": "Best restaurants HSR Layout",
            "supporting_keywords": ["HSR Layout cafes", "things to do in HSR Layout"],
        }
    ]
    plan = agent._build_keyword_plan(keyword_volumes, keyword_groups, "HSR Layout")

    assert len(plan["groups"]) == 1
    group = plan["groups"][0]
    # Should pick "restaurants in hsr layout" (33,100/mo) over "best restaurants hsr layout" (6,600/mo)
    assert group["recommended_primary"] == "restaurants in hsr layout"
    assert group["recommended_primary_volume"] == 33100
    assert "Switched from" in group["primary_justification"]


def test_build_keyword_plan_empty_volumes_returns_original():
    agent = _make_agent()
    keyword_groups = [
        {
            "group_name": "Overview",
            "primary_keyword": "Why is HSR Layout famous",
            "supporting_keywords": [],
        }
    ]
    plan = agent._build_keyword_plan({}, keyword_groups, "HSR Layout")
    assert plan["groups"][0]["recommended_primary"] == "Why is HSR Layout famous"
    assert plan["groups"][0]["recommended_primary_volume"] == 0


def test_build_keyword_plan_top_keywords_sorted():
    agent = _make_agent()
    keyword_volumes = {
        "kw_low":  {"avg_monthly_searches": 100,  "volume_range": "100-1K",  "competition": "low"},
        "kw_high": {"avg_monthly_searches": 5000, "volume_range": "1K-10K",  "competition": "high"},
        "kw_mid":  {"avg_monthly_searches": 1000, "volume_range": "1K-10K",  "competition": "medium"},
    }
    plan = agent._build_keyword_plan(keyword_volumes, [], "test")
    volumes = [kw["volume"] for kw in plan["top_keywords_by_volume"]]
    assert volumes == sorted(volumes, reverse=True)
```

- [ ] **Step 3: Run tests — expect PASS**

```
python -m pytest tests/test_seo_intel_density.py -v
```

Expected: 7 passed.

- [ ] **Step 4: Commit**

```
git add agents/seo_intelligence_engine.py tests/test_seo_intel_density.py
git commit -m "feat: add _build_keyword_plan() to SeoIntelligenceEngine — volume-ranked keyword groups with density targets"
```

---

## Task 4: Add `keyword_plan` to `seo_intelligence_engine._execute` output

**Files:**
- Modify: `agents/seo_intelligence_engine.py:480-512` (the `_execute` method)

- [ ] **Step 1: Call `_build_keyword_plan` in `_execute`**

In `_execute`, after the `_build_content_brief_signals` call (around line 486) and before the summary block, add:

```python
        # ── 7. Keyword Plan (volume-ranked per-group plan with density targets) ──
        keyword_plan = self._build_keyword_plan(
            keyword_volumes, keyword_groups, topic
        )
```

- [ ] **Step 2: Add `keyword_plan` to the return dict**

The current `return {` block (around line 502) ends with `"content_brief_signals": content_brief_signals`. Add the new field:

```python
        return {
            "topic":                topic,
            "serp_ownership_map":   serp_ownership_map,
            "snippet_sniper":       snippet_sniper,
            "schema_vacuums":       schema_vacuums,
            "aeo_quick_wins":       aeo_quick_wins,
            "keyword_volumes":      keyword_volumes,
            "volume_source":        volume_source,
            "content_brief_signals": content_brief_signals,
            "keyword_plan":         keyword_plan,   # NEW
            "summary":              summary,
        }
```

- [ ] **Step 3: Update the summary print line to show top keyword**

Replace the `summary` variable construction (around line 494) so it mentions the top keyword:

```python
        top_kw_str = ""
        if keyword_plan.get("top_keywords_by_volume"):
            top = keyword_plan["top_keywords_by_volume"][0]
            top_kw_str = f" | top keyword: {top['keyword']} ({top['volume']:,}/mo)"

        summary = (
            f"{topic!r}: "
            f"{n_sniper_high} high-priority snippet targets | "
            f"{n_vacuums} schema vacuums | "
            f"{n_aeo_wins} AEO quick wins | "
            f"volumes via {volume_source}"
            f"{top_kw_str}"
        )
```

- [ ] **Step 4: Commit**

```
git add agents/seo_intelligence_engine.py
git commit -m "feat: seo_intelligence_engine emits keyword_plan with volume-ranked groups"
```

---

## Task 5: Update `research_prompt_generator` to include `keyword_density_plan` in each article SEO brief

**Files:**
- Modify: `agents/research_prompt_generator.py:144-184` (`_build_article_seo_brief` function)
- Modify: `agents/research_prompt_generator.py:336-470` (`_execute` method)

- [ ] **Step 1: Update `_build_article_seo_brief` signature and body**

The function currently takes `(article, signal, article_faqs)`. Add `group_plan=None` parameter and a `keyword_density_plan` field in the return dict.

Replace the entire `_build_article_seo_brief` function (lines 144-184):

```python
def _build_article_seo_brief(
    article: dict,
    signal: dict,
    article_faqs: list,
    group_plan: dict | None = None,
) -> dict:
    """
    Assemble the per-article SEO brief that lead_writer receives.
    Merges article metadata with matched intelligence signals and,
    when available, the volume-ranked keyword plan from seo_intelligence_engine.
    """
    volume    = signal.get("volume", {})
    competitor = signal.get("competitor_to_beat")

    # Build keyword_density_plan from group_plan when available
    keyword_density_plan = None
    if group_plan and group_plan.get("recommended_primary"):
        dt = group_plan.get("density_targets") or {}
        keyword_density_plan = {
            "primary_keyword":    group_plan["recommended_primary"],
            "primary_volume":     group_plan.get("recommended_primary_volume", 0),
            "primary_target_count": (dt.get("primary") or {}).get("target_count", 0),
            "secondary_keywords": group_plan.get("secondary_keywords", []),
            "long_tail_keywords": group_plan.get("long_tail_keywords", []),
            "density_targets":    dt,
            "primary_justification": group_plan.get("primary_justification", ""),
        }

    return {
        # Article identity
        "article_id":   article.get("db_id"),
        "title":        article.get("title", ""),
        "article_type": article.get("type", "spoke"),

        # SEO targets
        "primary_keyword":      signal.get("primary_keyword") or article.get("title", ""),
        "supporting_keywords":  signal.get("supporting_keywords", []),
        "recommended_schema":   signal.get("recommended_schema", "Article"),
        "snippet_format":       signal.get("snippet_format", "paragraph"),

        # Directives for the writer
        "paa_questions_to_answer": signal.get("paa_questions_to_answer", [])
                                   + [f.get("question", "") for f in article_faqs][:3],
        "has_schema_vacuum":       signal.get("has_schema_vacuum", False),
        "aeo_opportunity_score":   signal.get("aeo_opportunity_score", 0),

        # Volume
        "est_monthly_searches": volume.get("avg_monthly_searches", 0),
        "volume_range":         volume.get("volume_range", "unknown"),
        "volume_source":        volume.get("source", "proxy"),

        # Competitor context
        "competitor_to_beat": competitor,

        # Snippet strategy — plain language directive for the writer
        "snippet_directive": _build_snippet_directive(
            signal.get("snippet_format", "paragraph"),
            signal.get("recommended_schema", "Article"),
            competitor,
        ),

        # Volume-backed keyword density plan (None when seo_intel ran without volumes)
        "keyword_density_plan": keyword_density_plan,
    }
```

- [ ] **Step 2: Build `group_plans_by_name` in `_execute` and pass it through**

In `_execute`, after reading `content_brief_signals` (around line 355), add:

```python
        keyword_plan       = intelligence_brief.get("keyword_plan") or {}
        group_plans_by_name = {
            g["group_name"]: g
            for g in (keyword_plan.get("groups") or [])
            if isinstance(g, dict) and g.get("group_name")
        }
```

- [ ] **Step 3: Pass `group_plan` when calling `_build_article_seo_brief`**

In the article loop (around line 371), the call is currently:

```python
            seo_brief = _build_article_seo_brief(article, signal, article_faqs)
```

Replace with:

```python
            group_plan = group_plans_by_name.get(signal.get("keyword_group", ""))
            seo_brief  = _build_article_seo_brief(article, signal, article_faqs, group_plan)
```

- [ ] **Step 4: Update the diagnostic print at the end of `_execute`**

Replace the current `print(...)` block (around lines 462-468) with:

```python
        n_with_signals  = sum(1 for b in article_seo_briefs if b.get("competitor_to_beat"))
        n_with_paa      = sum(1 for b in article_seo_briefs if b.get("paa_questions_to_answer"))
        n_with_kdp      = sum(1 for b in article_seo_briefs if b.get("keyword_density_plan"))
        print(
            f"  Articles: {len(articles)} | "
            f"SEO-matched: {sum(1 for b in article_seo_briefs if b.get('est_monthly_searches', 0) > 0)} | "
            f"With competitor target: {n_with_signals} | "
            f"With PAA questions: {n_with_paa} | "
            f"With keyword density plan: {n_with_kdp}"
        )
```

- [ ] **Step 5: Write a unit test**

Create `tests/test_research_prompt_generator.py`:

```python
"""Unit tests for research_prompt_generator._build_article_seo_brief."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.research_prompt_generator import _build_article_seo_brief


_ARTICLE = {
    "db_id": "art-001",
    "title": "Best Restaurants in HSR Layout",
    "type": "spoke",
}

_SIGNAL = {
    "primary_keyword": "best restaurants hsr layout",
    "supporting_keywords": ["hsr layout cafes"],
    "recommended_schema": "ItemList",
    "snippet_format": "bulleted-list",
    "volume": {"avg_monthly_searches": 6600, "volume_range": "1K-10K", "source": "serpapi"},
    "paa_questions_to_answer": ["Where to eat in HSR Layout?"],
    "has_schema_vacuum": True,
    "aeo_opportunity_score": 80,
    "competitor_to_beat": None,
    "keyword_group": "Dining & Entertainment",
}

_GROUP_PLAN = {
    "group_name": "Dining & Entertainment",
    "original_primary": "Best restaurants HSR Layout",
    "recommended_primary": "restaurants in hsr layout",
    "recommended_primary_volume": 33100,
    "primary_justification": "Switched to higher volume keyword (33,100/mo)",
    "secondary_keywords": [
        {"keyword": "best restaurants in hsr layout", "volume": 6600},
    ],
    "long_tail_keywords": [
        {"keyword": "good restaurants in hsr layout for dinner", "volume": 90},
    ],
    "density_targets": {
        "primary":   {"keyword": "restaurants in hsr layout", "target_count": 6, "per_1000_words": 3.0},
        "secondary": {"target_count": 3},
        "lsi":       {"target_count": 1},
        "word_target_assumed": 2000,
    },
}


def test_without_group_plan_keyword_density_plan_is_none():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [])
    assert brief["keyword_density_plan"] is None


def test_with_group_plan_keyword_density_plan_populated():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [], _GROUP_PLAN)
    kdp = brief["keyword_density_plan"]
    assert kdp is not None
    assert kdp["primary_keyword"] == "restaurants in hsr layout"
    assert kdp["primary_volume"] == 33100
    assert kdp["primary_target_count"] == 6
    assert len(kdp["secondary_keywords"]) == 1
    assert kdp["primary_justification"] == "Switched to higher volume keyword (33,100/mo)"


def test_existing_fields_unaffected_by_group_plan():
    brief = _build_article_seo_brief(_ARTICLE, _SIGNAL, [], _GROUP_PLAN)
    assert brief["primary_keyword"] == "best restaurants hsr layout"  # signal primary unchanged
    assert brief["est_monthly_searches"] == 6600
    assert brief["has_schema_vacuum"] is True
```

- [ ] **Step 6: Run tests — expect PASS**

```
python -m pytest tests/test_research_prompt_generator.py -v
```

Expected: 3 passed.

- [ ] **Step 7: Commit**

```
git add agents/research_prompt_generator.py tests/test_research_prompt_generator.py
git commit -m "feat: article_seo_briefs now include keyword_density_plan from volume-ranked keyword_plan"
```

---

## Task 6: Update `lead_writer._build_keyword_frequency_block` to use `keyword_density_plan`

**Files:**
- Modify: `agents/lead_writer.py:466-511`

When a `keyword_density_plan` is present the writer is given exact counts with volume numbers and justification. The existing logic (volume-inferred counts from `est_monthly_searches`) becomes the fallback for old runs or when the plan is absent.

- [ ] **Step 1: Replace `_build_keyword_frequency_block`**

Replace the entire method (lines 466-511) with:

```python
    def _build_keyword_frequency_block(
        self, target_keywords: dict, seo_brief: dict, word_target: int
    ) -> str:
        """
        Emit a keyword usage directive.

        Primary path: uses keyword_density_plan from the SEO brief (data-backed,
        from seo_intelligence_engine real volumes via SerpAPI).

        Fallback: infers counts from est_monthly_searches (proxy volumes).
        """
        # ── Primary path: use pre-computed keyword density plan ──────────────
        kdp = (seo_brief or {}).get("keyword_density_plan") if seo_brief else None
        if kdp and kdp.get("primary_keyword") and kdp.get("primary_target_count"):
            primary_kw    = kdp["primary_keyword"]
            vol           = kdp.get("primary_volume", 0)
            primary_freq  = kdp["primary_target_count"]
            dt            = kdp.get("density_targets") or {}
            secondary_freq = (dt.get("secondary") or {}).get("target_count", max(2, primary_freq // 2))
            lsi_freq       = (dt.get("lsi") or {}).get("target_count", max(1, primary_freq // 4))
            justification  = kdp.get("primary_justification", "")
            vol_str        = f"{vol:,}/mo" if vol else "unknown volume"

            lines = [
                f"KEYWORD USAGE TARGETS (data-backed from SerpAPI: {vol_str}, "
                f"{word_target}-word article):"
            ]
            if justification:
                lines.append(f"Rationale: {justification}")
            lines.append(f'- Primary "{primary_kw}": use exactly {primary_freq} times')
            lines.append("  Place in: H1, first paragraph, 2-3 H2 headings, conclusion.")

            secondary_kws = kdp.get("secondary_keywords") or []
            if secondary_kws:
                lines.append(f"- Secondary keywords — use each {secondary_freq} times:")
                for kw_obj in secondary_kws[:5]:
                    kw  = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    v   = kw_obj.get("volume", 0) if isinstance(kw_obj, dict) else 0
                    tag = f" ({v:,}/mo)" if v else ""
                    lines.append(f'    "{kw}"{tag}')

            long_tail_kws = kdp.get("long_tail_keywords") or []
            if long_tail_kws:
                lines.append(
                    f"- Long-tail / LSI keywords — use each {lsi_freq}-{lsi_freq + 1} times "
                    f"(natural placement only):"
                )
                for kw_obj in long_tail_kws[:5]:
                    kw  = kw_obj["keyword"] if isinstance(kw_obj, dict) else str(kw_obj)
                    v   = kw_obj.get("volume", 0) if isinstance(kw_obj, dict) else 0
                    tag = f" ({v:,}/mo)" if v else ""
                    lines.append(f'    "{kw}"{tag}')

            lines.append("Do NOT stuff keywords — every use must read naturally in context.")
            return "\n".join(lines)

        # ── Fallback: infer from est_monthly_searches (proxy volumes) ────────
        if not target_keywords or not isinstance(target_keywords, dict):
            return ""

        vol = int(seo_brief.get("est_monthly_searches", 0) if seo_brief else 0)

        if vol > 10_000:
            base_per_1000 = 3.0
        elif vol > 2_000:
            base_per_1000 = 2.5
        elif vol > 500:
            base_per_1000 = 2.0
        else:
            base_per_1000 = 1.5

        primary_freq   = max(3, min(15, round(base_per_1000 * word_target / 1000)))
        secondary_freq = max(2, primary_freq // 2)
        lsi_freq       = max(1, primary_freq // 4)

        primary_kw     = target_keywords.get("primary", "")
        secondary_kws  = target_keywords.get("secondary", []) or []
        lsi_kws        = target_keywords.get("lsi", target_keywords.get("supporting", [])) or []

        if not primary_kw:
            return ""

        vol_str = f"{vol:,}/mo" if vol else "unknown volume"
        lines = [f"KEYWORD USAGE TARGETS ({vol_str} — {word_target} word article):"]
        lines.append(f'- Primary "{primary_kw}": use exactly {primary_freq} times')
        lines.append("  Place in: H1, first paragraph, 2-3 H2 headings, conclusion.")
        if secondary_kws:
            lines.append(f"- Secondary keywords: use each {secondary_freq} times")
            for kw in secondary_kws[:5]:
                lines.append(f'    "{kw}"')
        if lsi_kws:
            lines.append(
                f"- LSI/supporting keywords: use each {lsi_freq}-{lsi_freq + 1} times "
                f"(natural placement only)"
            )
            for kw in lsi_kws[:5]:
                lines.append(f'    "{kw}"')
        lines.append("Do NOT stuff keywords — every use must read naturally in context.")
        return "\n".join(lines)
```

- [ ] **Step 2: Write a unit test**

Append to `tests/test_research_prompt_generator.py`:

```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.lead_writer import LeadWriterAgent


def _make_writer():
    return LeadWriterAgent.__new__(LeadWriterAgent)


_KDP = {
    "primary_keyword":    "restaurants in hsr layout",
    "primary_volume":     33100,
    "primary_target_count": 6,
    "primary_justification": "Switched to higher volume (33,100/mo)",
    "secondary_keywords": [
        {"keyword": "best restaurants in hsr layout", "volume": 6600},
    ],
    "long_tail_keywords": [
        {"keyword": "good restaurants in hsr layout for dinner", "volume": 90},
    ],
    "density_targets": {
        "secondary": {"target_count": 3},
        "lsi":       {"target_count": 1},
    },
}

_SEO_BRIEF_WITH_KDP = {"keyword_density_plan": _KDP}
_SEO_BRIEF_WITHOUT  = {"est_monthly_searches": 6600}


def test_keyword_block_uses_kdp_primary_path():
    writer = _make_writer()
    result = writer._build_keyword_frequency_block({}, _SEO_BRIEF_WITH_KDP, 2000)
    assert "data-backed from SerpAPI" in result
    assert '"restaurants in hsr layout": use exactly 6 times' in result
    assert "33,100/mo" in result
    assert "Switched to higher volume" in result


def test_keyword_block_falls_back_when_no_kdp():
    writer = _make_writer()
    kws = {"primary": "hsr layout rent", "secondary": ["hsr layout 2bhk"]}
    result = writer._build_keyword_frequency_block(kws, _SEO_BRIEF_WITHOUT, 2000)
    assert "data-backed" not in result
    assert '"hsr layout rent"' in result


def test_keyword_block_includes_secondary_with_volumes():
    writer = _make_writer()
    result = writer._build_keyword_frequency_block({}, _SEO_BRIEF_WITH_KDP, 2000)
    assert "best restaurants in hsr layout" in result
    assert "6,600/mo" in result
```

- [ ] **Step 3: Run tests — expect PASS**

```
python -m pytest tests/test_research_prompt_generator.py -v
```

Expected: 6 passed.

- [ ] **Step 4: Commit**

```
git add agents/lead_writer.py tests/test_research_prompt_generator.py
git commit -m "feat: lead_writer uses data-backed keyword_density_plan when available, falls back to proxy"
```

---

## Task 7: Update `_article_report.html` — fix Section A and add Section F

**Files:**
- Modify: `templates/_article_report.html`

Two changes:
1. Section A "Monthly Searches" stat: show `keyword_density_plan.primary_volume` as an integer (e.g. `33,100`) instead of the range string `"1K-10K"`.
2. New Section F "Full Keyword Plan": a table showing primary keyword with volume, secondary keywords with volumes and target counts, long-tail keywords, and the justification reasoning.

- [ ] **Step 1: Fix the "Monthly Searches" stat in Section A**

In `templates/_article_report.html`, find and replace the stat block inside Section A (lines 72-82):

Replace:
```html
        <div class="stat">
          <div class="stat-label">Monthly Searches</div>
          <div class="stat-value" style="font-size:var(--fs-xl);">
            {% set vol = seo_brief.get('volume', {}) or {} %}
            {{ vol.volume_range or seo_brief.volume_range or '—' }}
          </div>
          <div class="muted fs-xs">
            {% set vol_src = vol.source or seo_brief.volume_source or '' %}
            {% if vol_src %}via {{ vol_src }}{% endif %}
          </div>
        </div>
```

With:
```html
        <div class="stat">
          <div class="stat-label">Monthly Searches</div>
          <div class="stat-value" style="font-size:var(--fs-xl);">
            {% set kdp = seo_brief.keyword_density_plan if seo_brief else none %}
            {% if kdp and kdp.primary_volume %}
              {{ '{:,}'.format(kdp.primary_volume) }}
            {% else %}
              {% set vol = seo_brief.get('volume', {}) or {} %}
              {{ vol.volume_range or seo_brief.volume_range or '—' }}
            {% endif %}
          </div>
          <div class="muted fs-xs">
            {% if kdp and kdp.primary_volume %}
              /mo via SerpAPI
            {% else %}
              {% set vol = seo_brief.get('volume', {}) or {} %}
              {% set vol_src = vol.source or seo_brief.volume_source or '' %}
              {% if vol_src %}via {{ vol_src }}{% endif %}
            {% endif %}
          </div>
        </div>
```

- [ ] **Step 2: Add Section F after Section E**

In `templates/_article_report.html`, before the closing `</div>` of the container (line 303), add:

```html
  {# ── Section F: Full Keyword Plan ────────────────────────────────────── #}
  {% if seo_brief and seo_brief.keyword_density_plan %}
  {% set kdp = seo_brief.keyword_density_plan %}
  <div class="ar-section">
    <h2><span class="sec-label">F</span> Full Keyword Plan — Writer Brief</h2>

    {# Primary keyword hero card #}
    <div class="card" style="margin-bottom:var(--s-3);">
      <div class="muted fs-xs" style="margin-bottom:var(--s-2);">Primary Keyword (data-backed)</div>
      <div style="display:flex; align-items:baseline; gap:var(--s-3); flex-wrap:wrap; margin-bottom:var(--s-2);">
        <span class="pill" style="background:var(--accent-dim); color:var(--accent); font-family:var(--font-mono); font-size:var(--fs-md); padding:var(--s-1) var(--s-3);">
          {{ kdp.primary_keyword }}
        </span>
        {% if kdp.primary_volume %}
          <span class="strong mono" style="font-size:var(--fs-lg); color:var(--accent);">
            {{ '{:,}'.format(kdp.primary_volume) }}/mo
          </span>
        {% endif %}
        {% if kdp.primary_target_count %}
          <span class="muted fs-sm">→ writer told to use <strong>{{ kdp.primary_target_count }}×</strong> in this article</span>
        {% endif %}
      </div>
      {% if kdp.primary_justification %}
        <div class="muted fs-xs" style="font-style:italic;">
          Rationale: {{ kdp.primary_justification }}
        </div>
      {% endif %}
    </div>

    {# Full keyword table #}
    {% set dt = kdp.density_targets or {} %}
    {% set secondary_target = (dt.secondary or {}).get('target_count', '—') %}
    {% set lsi_target = (dt.lsi or {}).get('target_count', '—') %}

    <div class="card" style="padding:0; overflow:hidden;">
      <table style="width:100%; border-collapse:collapse; font-size:var(--fs-sm);">
        <thead>
          <tr style="background:var(--bg-deep);">
            <th style="text-align:left; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); font-size:var(--fs-xs); font-weight:600; border-bottom:1px solid var(--border);">Tier</th>
            <th style="text-align:left; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); font-size:var(--fs-xs); font-weight:600; border-bottom:1px solid var(--border);">Keyword</th>
            <th style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); font-size:var(--fs-xs); font-weight:600; border-bottom:1px solid var(--border);">Volume/mo</th>
            <th style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); font-size:var(--fs-xs); font-weight:600; border-bottom:1px solid var(--border);">Target&nbsp;Uses</th>
          </tr>
        </thead>
        <tbody>
          {# Primary row #}
          <tr>
            <td style="padding:var(--s-2) var(--s-3); border-bottom:1px solid var(--border);">
              <span class="pill" style="background:var(--accent-dim); color:var(--accent); font-size:var(--fs-xs);">Primary</span>
            </td>
            <td style="padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border);">
              <strong>{{ kdp.primary_keyword }}</strong>
            </td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--accent);">
              {{ '{:,}'.format(kdp.primary_volume) if kdp.primary_volume else '—' }}
            </td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--accent); font-weight:700;">
              {{ kdp.primary_target_count }}×
            </td>
          </tr>
          {# Secondary rows #}
          {% for kw in (kdp.secondary_keywords or [])[:5] %}
          {% set kw_name = kw.keyword if kw is mapping else kw %}
          {% set kw_vol  = kw.volume  if kw is mapping else 0 %}
          <tr>
            <td style="padding:var(--s-2) var(--s-3); border-bottom:1px solid var(--border);">
              <span class="pill mono fs-xs" style="background:rgba(80,160,255,0.12); color:#5ba3f5;">Secondary</span>
            </td>
            <td style="padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border);">{{ kw_name }}</td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--text-faint);">
              {{ '{:,}'.format(kw_vol) if kw_vol else '—' }}
            </td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--text-faint);">
              {{ secondary_target }}×
            </td>
          </tr>
          {% endfor %}
          {# Long-tail rows #}
          {% for kw in (kdp.long_tail_keywords or [])[:5] %}
          {% set kw_name = kw.keyword if kw is mapping else kw %}
          {% set kw_vol  = kw.volume  if kw is mapping else 0 %}
          <tr>
            <td style="padding:var(--s-2) var(--s-3); border-bottom:1px solid var(--border);">
              <span class="pill mono fs-xs" style="background:var(--bg-elevated); color:var(--text-faint);">Long-tail</span>
            </td>
            <td style="padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border);">{{ kw_name }}</td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--text-faint);">
              {{ '{:,}'.format(kw_vol) if kw_vol else '—' }}
            </td>
            <td style="text-align:right; padding:var(--s-2) var(--s-3); font-family:var(--font-mono); border-bottom:1px solid var(--border); color:var(--text-faint);">
              {{ lsi_target }}-{{ (lsi_target | int + 1) if lsi_target != '—' else '—' }}×
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>

    {% if dt and dt.primary %}
    <div class="muted fs-xs" style="margin-top:var(--s-2);">
      Density basis: {{ dt.primary.per_1000_words }} uses per 1,000 words at this volume tier
      · word target assumed: {{ dt.word_target_assumed or '—' }}
    </div>
    {% endif %}
  </div>
  {% endif %}
```

- [ ] **Step 3: Verify the template renders without errors**

Start the app and visit any article report URL. Check that:
- Section A shows an integer like `33,100` instead of `10K-100K` for high-volume articles
- Section F appears with the keyword table when `keyword_density_plan` is present
- Old articles without `keyword_density_plan` show Section A with the range string and no Section F

```
# Start app (adjust command to your local setup)
python app.py
# Visit: http://localhost:8000/runs/<run_id>/articles/<article_id>/report
```

- [ ] **Step 4: Commit**

```
git add templates/_article_report.html
git commit -m "feat: article report shows exact keyword volumes and full data-backed keyword plan table"
```

---

## Task 8: End-to-end smoke test on a real run

**Files:** Read-only — verifying existing run outputs.

- [ ] **Step 1: Check the HSR Layout run's seo_intelligence_engine output**

```
python -c "
import json
data = json.load(open('runs/prun-09048a9a-3f6/seo_intelligence_engine/output.json'))
kp = data.get('keyword_plan')
if kp:
    print('Top 5 keywords by volume:')
    for kw in kp['top_keywords_by_volume'][:5]:
        print(f\"  {kw['keyword']}: {kw['volume']:,}/mo\")
    print()
    print('Group plans:')
    for g in kp['groups'][:3]:
        print(f\"  {g['group_name']}: recommended='{g['recommended_primary']}' ({g['recommended_primary_volume']:,}/mo)\")
else:
    print('keyword_plan not yet in output — need to rerun seo_intelligence_engine')
"
```

Since this run was from before the fix, `keyword_plan` won't be in the output yet. That is expected. The test confirms the new output structure exists in NEW runs.

- [ ] **Step 2: Run the seo_intelligence_engine tests**

```
python -m pytest tests/test_seo_intel_density.py tests/test_research_prompt_generator.py -v
```

Expected: all tests pass.

- [ ] **Step 3: Confirm the writer prompt block uses the right path**

```
python -c "
import json
from agents.lead_writer import LeadWriterAgent

writer = LeadWriterAgent.__new__(LeadWriterAgent)

# Simulate what a new brief looks like
seo_brief = {
    'keyword_density_plan': {
        'primary_keyword': 'restaurants in hsr layout',
        'primary_volume': 33100,
        'primary_target_count': 6,
        'primary_justification': 'Switched from Best restaurants HSR Layout (6,600/mo) — higher volume',
        'secondary_keywords': [{'keyword': 'best restaurants in hsr layout', 'volume': 6600}],
        'long_tail_keywords': [{'keyword': 'best veg restaurants in hsr layout', 'volume': 480}],
        'density_targets': {'secondary': {'target_count': 3}, 'lsi': {'target_count': 1}},
    }
}
block = writer._build_keyword_frequency_block({}, seo_brief, 2000)
print(block)
"
```

Expected output should start with `KEYWORD USAGE TARGETS (data-backed from SerpAPI: 33,100/mo, 2000-word article):` and list all tiers with volumes.

- [ ] **Step 4: Final commit — update memory**

```
git add .
git commit -m "feat: volume-first keyword plan complete — seo_intel, research_prompt, lead_writer, UI"
```

---

## Self-Review

**Spec coverage check:**
1. "Find out the searches" → Task 1+3: real SerpAPI volumes surface in `keyword_plan.top_keywords_by_volume` and all downstream briefs. ✓
2. "Do competitor research" → not changed (competitor_spy already works). ✓
3. "Keyword research and keyword planning with volumes" → Task 3: `_build_keyword_plan` groups by semantic overlap, selects highest-volume primary, classifies secondary/long-tail, generates density targets. ✓
4. "SEO-optimised instructions with keyword density" → Task 5+6: `keyword_density_plan` in every article SEO brief; `lead_writer` uses it directly with exact counts per tier. ✓
5. "Show the full brief in the article report" → Task 7: Section F table shows every keyword with volume and target count; Section A shows integer not range. ✓

**Placeholder scan:** None found — every step contains complete code.

**Type consistency:** `keyword_density_plan` dict shape is defined once in `_build_article_seo_brief` and consumed identically in `lead_writer._build_keyword_frequency_block` and `_article_report.html`. All field names match across all tasks.
