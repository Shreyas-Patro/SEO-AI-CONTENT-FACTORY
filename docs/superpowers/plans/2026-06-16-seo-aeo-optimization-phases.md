# SEO & AEO Optimization — Phased Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transform the pipeline from "generates articles with good SEO metadata" to "generates articles that actually rank on Google and get cited in AI overviews," by fixing the broken intelligence-to-content feedback loop, eliminating factual errors, and enforcing AEO content structure.

**Architecture:** Six phases ordered by SEO impact × implementation speed. Phases 1–2 fix critical breakage. Phases 3–4 plug real data into every scoring system. Phases 5–6 optimize for AEO and long-term authority. Each phase produces measurable improvement without requiring the next phase to be complete.

**Tech Stack:** Python, FastAPI, SQLite (canvas.db + link_engine.db), ChromaDB, SerpAPI, Claude API, Google Ads API (Keyword Planner), optional Firecrawl/Jina for competitor scraping.

---

## STRATEGIC RATIONALE (Read Before Implementing)

### Why the current pipeline underperforms on rankings

The system collects genuinely good SEO intelligence. Trend Scout correctly identified "gift deed Bangalore" as an uncovered query (zero major competitor presence) — that is a first-page ranking opportunity on a plate. But Content Architect, which decides *what to write*, never reads the Intelligence Brief. It designs the cluster from keyword groups with proxy volumes and LLM-generated opportunity scores. The highest-priority SEO target gets no special treatment.

This is the root cause. Everything else cascades from it.

**Signal → Decision disconnects (ordered by ranking impact):**

| Signal Captured | Decision It Should Drive | Currently Drives |
|---|---|---|
| Uncovered queries (zero competitor) | Article priority #1, write first | Nothing programmatic |
| Schema vacuums (zero rich results) | Schema markup type + article ordering | Lead Writer hint only |
| AEO score 80–100 | Answer-first structure, FAQ depth, direct definitions | PAA as H2 headings only |
| Real keyword volumes (823k "Indiranagar Bangalore") | Word count target, hub/spoke tier | Not used — proxies only |
| Competitor word count / depth | Our word count floor | Not fetched at all |
| Rising queries (new F&B venues) | Timely spoke articles | Zero programmatic effect |
| Competitor domain authority | Difficulty rating per keyword group | Not fetched at all |

### Why fact accuracy is an SEO problem, not just a quality problem

The Gift Deed article states stamp duty is "1% for family gifts." The correct figure is ₹1,000–₹5,000 fixed. If this article ranks, Google's helpful content algorithm will eventually penalize it when users bounce (wrong info → back button → competitor). More critically, Karnataka's RERA and property buyer forums will cite or debunk it, creating negative brand signals. Wrong legal/financial content is how sites get delisted from Google Discover and News.

Current fact score: 0.333 (Gift Deed) and 0.139 (Indiranagar). Publication threshold should be 0.75+.

### Why AEO is different from SEO and needs separate handling

SEO = rank in the blue links. AEO = get cited in the AI Overview box / Gemini / ChatGPT answers.

For AEO, Google needs to:
1. Find your answer quickly (answer in first 2–3 sentences, not buried in intro)
2. Verify it with your schema markup
3. Trust your site (fact accuracy, E-E-A-T signals)

The current Lead Writer prompt includes PAA questions as H2 headings and a schema type, but there's no enforcement that the answer *immediately follows* the heading, that the answer is under 50 words (the AI overview window), or that the FAQ schema is generated with the correct question→answer pairs from the article.

---

## PHASE 1 — Critical Bug Fixes
**Goal:** Stop publishing broken content. No new features, only fixes.
**Timeline:** 2–3 days
**Why first:** Citation strings in published articles, wrong competitor context for Vault, and a rewriter that doesn't fix facts are actively making output worse. Fix these before any new work builds on top of them.

---

### Task 1.1: Fix Citation String Leaking Into Article Text

**Files:**
- Modify: `agents/lead_writer.py` — find the citation stripping logic
- Modify: `orchestrator.py` — add post-write validation step
- Test: run against `prun-2ce0bed5-7d8` Indiranagar article

The Indiranagar article contains `[Source: tmpiy1uf3kc.md|fid:fact-7b4f77bf-3f9]` verbatim in published text. The `[Source: ...]` stripping step is failing.

- [ ] **Step 1: Find the stripping regex in lead_writer.py**

Search for the citation strip pattern:
```bash
grep -n "Source:" agents/lead_writer.py
grep -n "citation" agents/lead_writer.py
grep -n "strip" agents/lead_writer.py
```

- [ ] **Step 2: Identify why stripping fails**

The pattern likely strips `[Source: url]` format but the actual tag is `[Source: tmpfile|fid:fact-...]`. Read the exact format the LLM emits vs. what the regex expects.

- [ ] **Step 3: Fix the regex to cover all citation formats**

Replace the existing strip logic with a comprehensive pattern:

```python
import re

def strip_citations(text: str) -> str:
    # Remove [Source: anything] tags in all formats
    text = re.sub(r'\[Source:[^\]]+\]', '', text)
    # Remove (Source: anything) variants
    text = re.sub(r'\(Source:[^\)]+\)', '', text)
    # Remove orphaned pipes from failed strips
    text = re.sub(r'\s*\|\s*fid:[a-z0-9\-]+', '', text)
    # Collapse double spaces created by removal
    text = re.sub(r'  +', ' ', text)
    return text.strip()
```

- [ ] **Step 4: Add a post-write assertion that fails loud**

In `orchestrator.py`, after Lead Writer completes, before writing to DB:

```python
def _validate_no_citations_leaked(content: str, article_id: str) -> None:
    if re.search(r'\[Source:', content):
        raise ValueError(f"Citation strings leaked into article {article_id} — stripping failed")
    if re.search(r'fid:fact-', content):
        raise ValueError(f"Fact ID leaked into article {article_id}")
```

- [ ] **Step 5: Run against Indiranagar article to verify**

```bash
python -c "
from agents.lead_writer import strip_citations
text = 'The coworking space has 15 desks [Source: tmpiy1uf3kc.md|fid:fact-7b4f77bf-3f9] and good wifi.'
result = strip_citations(text)
assert '[Source:' not in result
assert 'fid:' not in result
print('PASS:', repr(result))
"
```

Expected: `PASS: 'The coworking space has 15 desks  and good wifi.'`

- [ ] **Step 6: Commit**

```bash
git add agents/lead_writer.py orchestrator.py
git commit -m "fix: strip all citation format variants from article text, add post-write assertion"
```

---

### Task 1.2: Fix Trend Scout System Prompt Hardcoded to AllDoors

**Files:**
- Modify: `agents/trend_scout.py` — `ANALYSIS_SYSTEM_PROMPT` constant

The Vault Proptech system prompt says "You are a search trend analyst for AllDoors, a Bangalore real estate platform competing with MagicBricks and NoBroker." Vault's competitors are `cleartax.in`, `bajajfinserv.in`, `legaldesk.in`.

- [ ] **Step 1: Find the hardcoded prompt**

```bash
grep -n "AllDoors\|MagicBricks\|ANALYSIS_SYSTEM_PROMPT" agents/trend_scout.py
```

- [ ] **Step 2: Replace with tenant-aware prompt builder**

Replace the hardcoded constant with a function:

```python
def _build_analysis_system_prompt(tenant_id: str, config: dict) -> str:
    tenant_cfg = config.get("tenants", {}).get(tenant_id, {})
    company_name = tenant_cfg.get("company_name", "AllDoors")
    competitors_str = ", ".join(tenant_cfg.get("primary_competitors", ["MagicBricks", "NoBroker"]))
    domain = tenant_cfg.get("content_domain", "real estate")
    
    return f"""You are a search trend analyst for {company_name}, a Bangalore {domain} platform
competing with {competitors_str}.

Given search data for a topic, analyze and structure the findings into an
actionable intelligence report.

CRITICAL: Your entire response must be a single valid JSON object.

Your analysis must:
1. Identify the overall trend direction
2. Cluster queries by user intent (informational, transactional, navigational, comparative)
3. Identify content gaps — queries that return poor results, have no featured snippets,
   or lack AI overview answers
4. Identify AEO opportunities
5. Map queries to suggested content types (hub, spoke, sub-spoke, FAQ)
6. Flag any seasonal patterns
7. Identify the top 5 highest-priority queries to target first
"""
```

- [ ] **Step 3: Check config.yaml has the tenant competitor fields**

Verify `config.yaml` has:
```yaml
tenants:
  alldoors:
    company_name: "AllDoors"
    primary_competitors: ["MagicBricks", "NoBroker", "99acres", "housing.com"]
    content_domain: "real estate"
  vault_proptech:
    company_name: "Vault Proptech"
    primary_competitors: ["ClearTax", "BajajFinserv", "LegalDesk"]
    content_domain: "legal services"
```

If not present, add these fields.

- [ ] **Step 4: Pass config to trend_scout call sites**

In `orchestrator.py`, wherever `run_trend_scout()` is called, verify the config object is passed through so `_build_analysis_system_prompt(tenant_id, config)` can be called.

- [ ] **Step 5: Commit**

```bash
git add agents/trend_scout.py config.yaml orchestrator.py
git commit -m "fix: tenant-aware trend scout prompt — Vault gets correct competitor context"
```

---

### Task 1.3: Fix Competitor Spy Hardcoded Domain List for Vault

**Files:**
- Modify: `agents/competitor_spy.py` — hardcoded `["magicbricks.com", "nobroker.in", "housing.com", "99acres.com"]`

- [ ] **Step 1: Find the hardcoded list**

```bash
grep -n "magicbricks\|competitor_domains\|COMPETITORS" agents/competitor_spy.py
```

- [ ] **Step 2: Replace with tenant-config-driven list**

```python
def _get_competitor_domains(tenant_id: str, config: dict) -> list[str]:
    tenant_cfg = config.get("tenants", {}).get(tenant_id, {})
    domains = tenant_cfg.get("competitor_domains", [])
    if not domains:
        # fallback defaults
        if tenant_id == "vault_proptech":
            return ["cleartax.in", "bajajfinserv.in", "legaldesk.in", "nobroker.in"]
        return ["magicbricks.com", "nobroker.in", "housing.com", "99acres.com"]
    return domains
```

Add to `config.yaml` under each tenant:
```yaml
tenants:
  alldoors:
    competitor_domains: ["magicbricks.com", "nobroker.in", "housing.com", "99acres.com", "commonfloor.com"]
  vault_proptech:
    competitor_domains: ["cleartax.in", "bajajfinserv.in", "legaldesk.in", "nobroker.in", "squareyards.com"]
```

- [ ] **Step 3: Commit**

```bash
git add agents/competitor_spy.py config.yaml
git commit -m "fix: tenant-aware competitor domain list — Vault gets legal-services competitors"
```

---

### Task 1.4: Run Quality Pipeline on ALL Articles (Not Just 1)

**Files:**
- Modify: `orchestrator.py` — find where Layer 3 loop exits after 1 article

Currently, Layer 3 processes only one article per run. This is likely a guard condition or missing loop.

- [ ] **Step 1: Find the loop structure**

```bash
grep -n "lead_writer\|layer_3\|for article\|article_ids" orchestrator.py | head -40
```

- [ ] **Step 2: Identify the exit condition**

Look for any `break`, early `return`, or single-index access like `articles[0]` that stops after 1 article.

- [ ] **Step 3: Wrap in a proper loop**

The correct structure should be:

```python
async def run_layer_3(run_id: str, state: PipelineState, config: dict):
    article_ids = state.get("CLUSTER_PLAN", {}).get("article_ids", [])
    
    # Sort by SEO priority (Phase 2 will inject this; for now, hub first)
    articles_sorted = _sort_articles_by_priority(article_ids, state)
    
    results = []
    for article_id in articles_sorted:
        result = await _process_single_article(run_id, article_id, state, config)
        results.append(result)
        
        # Update state so subsequent articles can cross-reference
        state = _update_state_after_article(state, result)
    
    return results
```

- [ ] **Step 4: Add fact_score gate before publication**

```python
MINIMUM_FACT_SCORE = 0.60  # configurable in config.yaml

def _should_publish(article: dict) -> tuple[bool, str]:
    fact_score = article.get("fact_check_score", 0)
    if fact_score < MINIMUM_FACT_SCORE:
        return False, f"fact_score {fact_score:.2f} below threshold {MINIMUM_FACT_SCORE}"
    return True, "ok"
```

- [ ] **Step 5: Test with a 2-article cluster first**

Run a test pipeline on a small cluster (2 articles) to confirm both get quality-checked.

- [ ] **Step 6: Commit**

```bash
git add orchestrator.py
git commit -m "fix: run quality pipeline on all articles in cluster, add fact_score publication gate"
```

---

### Task 1.5: Fix Rewriter to Address Conflicting Facts

**Files:**
- Modify: `agents/rewriter.py` (or wherever the rewriter prompt is built)

Currently: Rewriter only receives brand/style flags. Conflicting facts survive to publication.

- [ ] **Step 1: Find rewriter prompt construction**

```bash
grep -n "rewriter\|brand_flags\|rewrite_prompt" agents/rewriter.py orchestrator.py
```

- [ ] **Step 2: Pass conflicting facts to rewriter prompt**

The `fact_verifier` output contains `flagged_claims` with `issue: "conflicting"` entries and the KB fact it conflicts with. Extract these and inject into the rewriter prompt:

```python
def _build_rewrite_prompt(article: dict) -> str:
    # Extract conflicting claims
    conflicting = [
        c for c in article.get("flagged_claims", [])
        if c.get("issue") == "conflicting"
    ]
    
    conflict_block = ""
    if conflicting:
        conflict_block = "\n\nCRITICAL FACT CORRECTIONS REQUIRED:\n"
        for claim in conflicting:
            conflict_block += f"- WRONG in article: \"{claim['claim']}\"\n"
            conflict_block += f"  CORRECT KB fact: \"{claim.get('kb_fact', 'see KB')}\"\n"
            conflict_block += f"  You MUST replace the wrong claim with the correct KB fact.\n\n"
    
    brand_block = "\n".join(article.get("brand_flags", []))
    
    return f"""Rewrite the following article to fix BOTH factual errors AND brand/style issues.

{conflict_block}

BRAND/STYLE ISSUES TO FIX:
{brand_block}

ARTICLE:
{article['content_md']}

Rules:
- Fix ALL fact corrections listed above — this is mandatory, not optional
- Fix brand/style issues listed above
- Do NOT change correct facts
- Maintain word count within 10% of original
- Return the complete rewritten article only, no commentary
"""
```

- [ ] **Step 3: After rewrite, re-run fact verifier**

The quality loop already does this. Verify the loop continues until `fact_score >= threshold` or `max_iterations` is hit.

- [ ] **Step 4: Commit**

```bash
git add agents/rewriter.py
git commit -m "fix: rewriter now receives and must fix conflicting facts from fact_verifier"
```

---

## PHASE 2 — Connect SEO Intelligence to Content Decisions
**Goal:** The highest-priority SEO opportunities drive which articles get written first, how long they are, and what structure they use.
**Timeline:** 3–5 days
**Why second:** This is the biggest impact change — it makes the existing intelligence work actually influence rankings. No new data collection needed; just wiring already-collected signals to decisions that currently ignore them.

---

### Task 2.1: Feed Intelligence Brief Into Content Architect

**Files:**
- Modify: `agents/content_architect.py` — add `intelligence_brief` to prompt construction
- Modify: `orchestrator.py` — pass `INTELLIGENCE_BRIEF` to Content Architect call

Currently Content Architect reads `KEYWORD_MAP` but not `INTELLIGENCE_BRIEF`. It doesn't know:
- Which keyword groups have uncovered queries
- Which have schema vacuums (free rich results)
- Which have AEO scores ≥80 (fastest path to AI overviews)
- Which have real high search volumes vs. proxies

- [ ] **Step 1: Find Content Architect's prompt builder**

```bash
grep -n "def.*prompt\|SYSTEM_PROMPT\|build.*prompt" agents/content_architect.py
```

- [ ] **Step 2: Add intelligence brief summary to prompt**

Add this section to the Content Architect's user prompt, after the keyword groups:

```python
def _build_intelligence_summary(intel_brief: dict) -> str:
    signals = intel_brief.get("content_brief_signals", [])
    if not signals:
        return ""
    
    # Sort by priority descending
    sorted_signals = sorted(signals, key=lambda s: s.get("priority", 0), reverse=True)
    
    lines = ["SEO INTELLIGENCE SUMMARY (use to prioritize and size articles):"]
    for sig in sorted_signals[:10]:
        kw = sig.get("primary_keyword", "")
        priority = sig.get("priority", 0)
        vol = sig.get("est_monthly_searches", "unknown")
        has_vacuum = sig.get("has_schema_vacuum", False)
        aeo = sig.get("aeo_opportunity_score", 0)
        comp = sig.get("competitor_to_beat", {})
        comp_str = f"{comp.get('domain', '')} pos {comp.get('position', '?')}" if comp else "UNCOVERED"
        
        flags = []
        if has_vacuum: flags.append("SCHEMA VACUUM - free rich result")
        if aeo >= 80: flags.append(f"AEO {aeo} - AI overview target")
        if not comp.get("domain"): flags.append("UNCOVERED QUERY - zero competitor")
        
        lines.append(f"- \"{kw}\" | Volume: {vol}/mo | Priority: {priority} | Competitor: {comp_str}")
        if flags:
            lines.append(f"  ⚡ {' | '.join(flags)}")
    
    lines.append("\nPRIORITIZATION RULES:")
    lines.append("1. Articles targeting UNCOVERED QUERY should be written first (lowest competition)")
    lines.append("2. Articles with SCHEMA VACUUM should get correct schema type assigned")
    lines.append("3. Articles with AEO ≥80 should have comprehensive FAQ sections (≥10 Q&A pairs)")
    lines.append("4. Word count target = max(base_target, estimate_competitor_depth)")
    lines.append("5. High-volume keywords (>10k/mo) justify hub-level word counts (3000+)")
    
    return "\n".join(lines)
```

- [ ] **Step 3: Update Content Architect's article-ordering output**

Instruct Content Architect to output articles sorted by SEO priority, not by content type:

Add to Content Architect system prompt:
```
CRITICAL: Order articles in your output by SEO priority, not by type.
The first article in your list should have the highest combined priority:
- uncovered queries > schema vacuums > high AEO scores > high volume
This ordering will be used to determine which article gets written first.
```

- [ ] **Step 4: Commit**

```bash
git add agents/content_architect.py orchestrator.py
git commit -m "feat: content architect reads intelligence brief — articles ordered by SEO priority"
```

---

### Task 2.2: Set Word Count Targets Based on Competition Level

**Files:**
- Modify: `agents/content_architect.py` — word count logic

SEO rule: to displace a competitor, you need to be more comprehensive than them. If the #1 result is 3,000 words, a 1,800-word article won't beat it on comprehensiveness alone.

Current word counts (hardcoded in Content Architect): Hub=2800, Spoke=1600-1900, Sub-spoke=1100-1200. These are independent of competition level.

- [ ] **Step 1: Find word count assignment logic in content_architect.py**

```bash
grep -n "word_count\|2800\|1800\|1600" agents/content_architect.py
```

- [ ] **Step 2: Add competition-based multiplier**

```python
BASE_WORD_COUNTS = {
    "hub": 2800,
    "spoke": 1700,
    "sub_spoke": 1200,
    "faq": 2000,
}

COMPETITION_MULTIPLIER = {
    "high": 1.4,    # 40% longer than base — beat competitors on depth
    "medium": 1.15, # 15% longer — modest depth advantage
    "low": 1.0,     # base — no need to over-invest on easy wins
}

def _target_word_count(article_type: str, competition: str, 
                        has_schema_vacuum: bool, aeo_score: int) -> int:
    base = BASE_WORD_COUNTS.get(article_type, 1500)
    multiplier = COMPETITION_MULTIPLIER.get(competition, 1.0)
    target = int(base * multiplier)
    
    # Schema vacuum articles don't need to be longer — they need correct schema
    # AEO articles need depth for FAQ coverage, not just length
    if aeo_score >= 80:
        target = max(target, 2000)  # ensure enough room for 10+ FAQs
    
    return target
```

- [ ] **Step 3: Wire this into Content Architect's article spec generation**

When Content Architect generates each article spec, look up the matching intelligence signal and pass competition level + AEO score to `_target_word_count()`.

- [ ] **Step 4: Commit**

```bash
git add agents/content_architect.py
git commit -m "feat: word count targets scale with competition level — high competition = 40% longer"
```

---

### Task 2.3: Surface Uncovered Queries in Research Prompt

**Files:**
- Modify: `agents/research_prompt_generator.py`

Uncovered queries (zero major competitor presence) are the easiest ranking opportunities. The research prompt should explicitly tell Perplexity to gather authoritative information for these queries because they're high-priority targets.

- [ ] **Step 1: Find where research_prompt_generator reads intelligence_brief**

```bash
grep -n "intel\|uncovered\|content_brief_signals" agents/research_prompt_generator.py
```

- [ ] **Step 2: Add uncovered query callouts to master research prompt**

In the master research prompt builder, add a priority section:

```python
def _build_priority_research_block(intel_brief: dict) -> str:
    signals = intel_brief.get("content_brief_signals", [])
    uncovered = [s for s in signals if not s.get("competitor_to_beat", {}).get("domain")]
    vacuum = [s for s in signals if s.get("has_schema_vacuum")]
    
    if not uncovered and not vacuum:
        return ""
    
    lines = ["\n## HIGHEST PRIORITY RESEARCH TARGETS\n"]
    lines.append("These queries have ZERO strong competitor content. First authoritative article wins the SERP:\n")
    
    for sig in uncovered[:5]:
        kw = sig.get("primary_keyword", "")
        paa = sig.get("paa_questions_to_answer", [])
        lines.append(f"### \"{kw}\" — UNCOVERED QUERY")
        lines.append("Research needed: comprehensive factual coverage, all angles, current 2026 data")
        if paa:
            lines.append(f"Specific questions to answer: {'; '.join(paa[:3])}")
        lines.append("")
    
    return "\n".join(lines)
```

- [ ] **Step 3: Commit**

```bash
git add agents/research_prompt_generator.py
git commit -m "feat: research prompt highlights uncovered queries as highest-priority research targets"
```

---

### Task 2.4: Unify Scoring — Single Composite Priority Score

**Files:**
- Modify: `agents/seo_intelligence_engine.py` — consolidate 4 scoring systems into 1
- Modify: `viz/opportunity_matrix.py` — use real composite score for X-axis

Currently 4+ incomparable scoring systems (Trend Scout 0-100, Competitor Spy LLM 1-10, Keyword Mapper LLM 0-100, SEO Intelligence composite). The AEO Matrix X-axis is article type, not volume.

- [ ] **Step 1: Define the canonical composite formula**

In `seo_intelligence_engine.py`, the `content_brief_signals[].priority` is already a composite. Extend it to be the single authoritative score:

```python
def _compute_composite_priority(
    kw_group: dict,
    aeo_score: int,
    has_schema_vacuum: bool,
    has_uncovered_query: bool,
    est_monthly_searches: int,
    sniper_score: int
) -> int:
    """
    Composite SEO priority score 0-200 (allows >100 for extraordinary opportunities).
    Components:
      - Volume score: log10(max(volume, 10)) * 15 → 0-75 pts
      - AEO score: 0-100 → 0-40 pts (scaled ÷2.5)
      - Schema vacuum bonus: +20 pts (free rich result)
      - Uncovered query bonus: +30 pts (zero competition)
      - Sniper score: 0-100 → 0-20 pts (scaled ÷5)
      - KW opportunity: 0-100 → 0-15 pts (scaled ÷6.7)
    """
    import math
    volume_pts = math.log10(max(est_monthly_searches, 10)) * 15
    aeo_pts = aeo_score / 2.5
    vacuum_pts = 20 if has_schema_vacuum else 0
    uncovered_pts = 30 if has_uncovered_query else 0
    sniper_pts = sniper_score / 5
    kw_pts = kw_group.get("opportunity_score", 50) / 6.7
    
    total = volume_pts + aeo_pts + vacuum_pts + uncovered_pts + sniper_pts + kw_pts
    return min(200, int(total))
```

- [ ] **Step 2: Fix AEO Matrix X-axis to use real volume**

In `viz/opportunity_matrix.py`, replace:
```python
# BEFORE (wrong — uses article type as proxy)
x_score = {"hub": 80, "spoke": 55, "sub_spoke": 35, "faq": 45}.get(article_type, 50)
```

With:
```python
# AFTER (uses actual search volume from SEO Intelligence Engine)
import math
est_searches = signal.get("est_monthly_searches", 500)
x_score = min(100, int(math.log10(max(est_searches, 10)) * 20))
```

- [ ] **Step 3: Update matrix axis labels**

Change X-axis label from "Search Volume Score" to "Estimated Monthly Searches (log scale)" so it's honest.

- [ ] **Step 4: Commit**

```bash
git add agents/seo_intelligence_engine.py viz/opportunity_matrix.py
git commit -m "feat: unified composite priority score, fix AEO matrix X-axis to real volume (log scale)"
```

---

## PHASE 3 — Real Keyword Volume Data
**Goal:** Replace all proxy volumes with real search volumes from Google Keyword Planner or a fallback that's actually data-driven.
**Timeline:** 2–3 days
**Why third:** Every priority decision downstream is only as good as the volume data feeding it. Proxies (hard=3000, medium=500, low=150) are wrong by orders of magnitude for many keywords.

---

### Task 3.1: Configure Google Keyword Planner Integration

**Files:**
- Modify: `agents/seo_intelligence_engine.py` — `_get_keyword_volumes()` method
- Modify: `.env` — add required env vars

The Keyword Planner integration already exists in `seo_intelligence_engine.py` but requires 6 env vars that aren't configured. Alternatively, SerpAPI's Google Ads keyword tool endpoint returns volume data for each query already fetched.

- [ ] **Step 1: Check if SerpAPI returns volume data in existing calls**

```bash
grep -n "search_volume\|keyword_planner\|google_ads" agents/trend_scout.py agents/seo_intelligence_engine.py
```

SerpAPI's `engine: "google_ads_keywords"` endpoint returns `avg_monthly_searches` per keyword. We're already making 15+ SerpAPI calls per run. Adding a batch keyword volume call costs ~1 additional SerpAPI credit.

- [ ] **Step 2: Add SerpAPI keyword volume lookup as primary source**

In `seo_intelligence_engine.py`, add a SerpAPI-based volume lookup that triggers before the Keyword Planner fallback:

```python
def _get_volumes_via_serpapi(keywords: list[str], serpapi_key: str) -> dict[str, int]:
    """Batch keyword volume lookup via SerpAPI Google Ads endpoint."""
    from serpapi import GoogleSearch
    
    # SerpAPI supports up to 10 keywords per call
    volumes = {}
    for batch in [keywords[i:i+10] for i in range(0, len(keywords), 10)]:
        params = {
            "engine": "google_ads_keywords",
            "api_key": serpapi_key,
            "keywords": ",".join(batch),
            "location": "India",
            "gl": "in",
            "hl": "en",
        }
        try:
            results = GoogleSearch(params).get_dict()
            for kw_result in results.get("keywords_results", []):
                kw = kw_result.get("keyword", "")
                vol = kw_result.get("monthly_searches", {}).get("average", 0)
                if kw and vol:
                    volumes[kw.lower()] = vol
        except Exception as e:
            logger.warning(f"SerpAPI keyword volume lookup failed: {e}")
    
    return volumes
```

- [ ] **Step 3: Fall through to hardcoded proxies only if SerpAPI also fails**

Order: (1) Google Keyword Planner → (2) SerpAPI Ads Keywords → (3) enhanced proxy

- [ ] **Step 4: Cache volume results for 30 days in SQLite api_cache**

```python
cache_key = f"kp_volumes_v2:{md5(','.join(sorted(keywords)))}"
# TTL: 2592000 seconds = 30 days
```

- [ ] **Step 5: Commit**

```bash
git add agents/seo_intelligence_engine.py
git commit -m "feat: SerpAPI keyword volume lookup as primary source — replaces hardcoded proxies"
```

---

### Task 3.2: Use Real Volumes in Keyword Mapper

**Files:**
- Modify: `agents/keyword_mapper.py` — inject real volumes into the LLM prompt

Currently Keyword Mapper asks the LLM to estimate volumes ("high/medium/low"). After Phase 3.1, we have real volume numbers from SerpAPI. Pass them to the Keyword Mapper prompt so the LLM uses them as ground truth instead of guessing.

- [ ] **Step 1: Find Keyword Mapper's prompt construction**

```bash
grep -n "estimated_volume\|volume\|monthly" agents/keyword_mapper.py
```

- [ ] **Step 2: Add volume enrichment step before LLM call**

```python
async def enrich_with_volumes(kw_groups: list[dict], intel_brief: dict) -> list[dict]:
    """Replace LLM-guessed volume labels with real data from SEO Intel Engine."""
    volume_map = {
        sig["primary_keyword"].lower(): sig.get("est_monthly_searches", 0)
        for sig in intel_brief.get("content_brief_signals", [])
    }
    
    for group in kw_groups:
        pk = group.get("primary_keyword", "").lower()
        real_vol = volume_map.get(pk)
        if real_vol:
            group["est_monthly_searches"] = real_vol
            if real_vol >= 10000:
                group["estimated_volume"] = "high"
            elif real_vol >= 500:
                group["estimated_volume"] = "medium"
            else:
                group["estimated_volume"] = "low"
    
    return kw_groups
```

Note: This runs *after* Layer 1 completes and SEO Intelligence Engine has real volumes. It enriches the KEYWORD_MAP state before Content Architect reads it.

- [ ] **Step 3: Commit**

```bash
git add agents/keyword_mapper.py orchestrator.py
git commit -m "feat: keyword groups enriched with real volume data before content architect reads them"
```

---

## PHASE 4 — Competitor Content Depth Intelligence
**Goal:** Know how deep the top-ranking content is so our word count targets are calibrated to actually displace them.
**Timeline:** 3–4 days
**Why fourth:** Currently we set word counts based on article type (hub=2800, spoke=1700). But if ClearTax has a 5,000-word gift deed guide, our 2,800-word hub won't beat it on depth. We need to know competitor content depth to set the right floor.

---

### Task 4.1: Scrape Top-3 Competitor URLs Per Keyword Group

**Files:**
- Modify: `agents/competitor_spy.py` — add content fetching step
- New optional dependency: `firecrawl-py` or `httpx` + `BeautifulSoup4`

- [ ] **Step 1: Add Firecrawl/Jina URL fetch to competitor spy**

For each keyword group's top competitor URL, fetch the full page content:

```python
import httpx
from bs4 import BeautifulSoup

def _fetch_competitor_content(url: str, timeout: int = 10) -> dict:
    """Fetch competitor page and extract structural signals."""
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; research-bot; +https://canvas-homes.com)"
        }
        resp = httpx.get(url, timeout=timeout, headers=headers, follow_redirects=True)
        if resp.status_code != 200:
            return {}
        
        soup = BeautifulSoup(resp.text, "html.parser")
        
        # Remove nav, footer, sidebars
        for tag in soup.select("nav, footer, aside, .sidebar, script, style"):
            tag.decompose()
        
        main_content = soup.find("article") or soup.find("main") or soup.find("body")
        text = main_content.get_text(separator=" ", strip=True) if main_content else ""
        word_count = len(text.split())
        
        h2s = [h.get_text(strip=True) for h in soup.find_all("h2")]
        h3s = [h.get_text(strip=True) for h in soup.find_all("h3")]
        has_faq_schema = '"FAQPage"' in resp.text or '"faqPage"' in resp.text.lower()
        has_howto_schema = '"HowTo"' in resp.text
        
        return {
            "url": url,
            "word_count": word_count,
            "h2_headings": h2s[:10],
            "h3_count": len(h3s),
            "has_faq_schema": has_faq_schema,
            "has_howto_schema": has_howto_schema,
        }
    except Exception as e:
        return {"url": url, "error": str(e)}
```

- [ ] **Step 2: Fetch top 3 URLs for the top 5 keyword groups only**

Limit: 15 URL fetches max per run to avoid rate-limiting and slow downs. Cache with 3-day TTL in api_cache.

```python
cache_key = f"competitor_content:{md5(url)}"
```

- [ ] **Step 3: Add competitor_depth to content_brief_signals**

In SEO Intelligence Engine, add:
```python
signal["competitor_avg_word_count"] = (
    sum(r.get("word_count", 0) for r in competitor_content_results) 
    / max(len(competitor_content_results), 1)
)
signal["competitor_max_word_count"] = max(
    (r.get("word_count", 0) for r in competitor_content_results), default=0
)
```

- [ ] **Step 4: Use competitor depth to set word count floor in Content Architect**

In `_target_word_count()` from Task 2.2:
```python
competitor_max = signal.get("competitor_max_word_count", 0)
# Beat the longest competitor by 20%
depth_floor = int(competitor_max * 1.2) if competitor_max > 1000 else 0
target = max(target, depth_floor)
```

- [ ] **Step 5: Display competitor word counts in intelligence report**

Add "Competitor Depth" column to the competitor inventory table showing word count fetched.

- [ ] **Step 6: Commit**

```bash
git add agents/competitor_spy.py agents/seo_intelligence_engine.py agents/content_architect.py app.py
git commit -m "feat: scrape competitor content depth — word count targets now beat competitor floor by 20%"
```

---

### Task 4.2: Rising Query Content Briefs

**Files:**
- Modify: `agents/trend_scout.py` — detect and classify rising queries
- Modify: `agents/content_architect.py` — include rising-query spokes in cluster plan
- Modify: `orchestrator.py` — pass rising queries to Content Architect

Rising queries from Google Trends are currently collected but have zero programmatic effect.

For Indiranagar: "Vesparo Indiranagar", "Quarter Peter", "Mezcalita", "Mai Mai" are new F&B venues with near-zero competition. A "New Restaurants in Indiranagar 2026" article targeting these would rank immediately.

- [ ] **Step 1: Classify rising queries by topic fit**

In `trend_scout.py`, after collecting rising queries, categorize them:

```python
def _classify_rising_queries(rising: list[str], topic_classification: dict) -> dict:
    """Group rising queries by whether they fit existing article slots or need new spokes."""
    primary_cat = topic_classification.get("primary_category", "")
    
    timely_spokes = []  # high-velocity, would make standalone article
    section_inserts = []  # better as a section in an existing planned article
    
    for query in rising:
        # Simple heuristic: if query is a named entity (venue, person, place), it's a timely spoke
        words = query.split()
        has_named_entity = any(w[0].isupper() for w in words if len(w) > 3)
        
        if has_named_entity:
            timely_spokes.append({"query": query, "type": "timely_spoke", "category": primary_cat})
        else:
            section_inserts.append({"query": query, "type": "section_insert"})
    
    return {"timely_spokes": timely_spokes, "section_inserts": section_inserts}
```

- [ ] **Step 2: Pass rising query classification to Content Architect**

Add to Content Architect prompt when rising queries exist:

```
RISING QUERY OPPORTUNITY (high-velocity, low competition):
The following queries are trending sharply upward. Consider adding a time-sensitive
spoke article targeting these if they fit the cluster:
{rising_query_list}

If added, these articles should:
- Be written FIRST (freshness signal advantage)
- Include publication date in meta (signals recency to Google)
- Target conversational/question keywords natural to these queries
```

- [ ] **Step 3: Commit**

```bash
git add agents/trend_scout.py agents/content_architect.py orchestrator.py
git commit -m "feat: rising queries classified and surfaced to content architect as timely spoke candidates"
```

---

## PHASE 5 — AEO (AI Engine Optimization) Structural Enforcement
**Goal:** Articles targeting AEO score ≥70 are structurally formatted to be cited in AI overviews — direct answers, comprehensive FAQs, correct schema.
**Timeline:** 3–4 days
**Why fifth:** AEO is a distinct optimization from SEO. An article can rank #3 in blue links but never get cited in the AI overview because the answer is buried in paragraph 4. AEO-optimized articles capture a second position in the SERP (the AI box) without needing to rank higher.

---

### Task 5.1: Answer-First Structure for High-AEO Articles

**Files:**
- Modify: `agents/lead_writer.py` — AEO-specific writing guidelines

- [ ] **Step 1: Add AEO writing directive to Lead Writer**

When `article_seo_brief.aeo_opportunity_score >= 70`, inject into the Lead Writer prompt:

```python
def _build_aeo_directive(seo_brief: dict) -> str:
    aeo_score = seo_brief.get("aeo_opportunity_score", 0)
    if aeo_score < 70:
        return ""
    
    paa = seo_brief.get("paa_questions_to_answer", [])
    snippet_format = seo_brief.get("snippet_format", "paragraph")
    
    return f"""
AEO OPTIMIZATION REQUIRED (score: {aeo_score}/100)
This article has a high probability of being cited in AI Overviews. Follow these rules:

1. ANSWER-FIRST OPENING: The first paragraph after the intro must directly answer
   "{seo_brief.get('primary_keyword', 'the main question')}" in 2-3 sentences (≤60 words).
   Do NOT bury the answer. Start with the answer, then explain.

2. H2 HEADINGS AS QUESTIONS: Rephrase at least 3 H2 headings as questions:
   ❌ "Stamp Duty for Gift Deeds"
   ✓ "What is the Stamp Duty for a Gift Deed in Bangalore?"

3. DIRECT QUESTION ANSWERS: Each question-format H2 must be answered within the
   first 2 sentences immediately below the heading (≤50 words answer).

4. FAQ SECTION (mandatory): Include a FAQ section with ≥10 questions.
   Format each as:
   **Q: [question text]**
   A: [answer in ≤75 words]
   
   Use EXACTLY these questions: {'; '.join(paa[:8])}
   Add 2-3 additional questions covering edge cases.

5. KEY TAKEAWAYS BLOCK: Include a "Key Takeaways" bulleted list near the top
   (after intro, before first H2). List 4-6 facts as short bullets (≤15 words each).
   These are extracted directly by AI overview summaries.

6. SNIPPET FORMAT: {snippet_format.upper()} — format the primary answer as {snippet_format}.
"""
```

- [ ] **Step 2: Validate AEO structure post-generation**

After Lead Writer generates content, check:

```python
def _validate_aeo_structure(content: str, seo_brief: dict) -> list[str]:
    """Returns list of AEO structure violations."""
    violations = []
    aeo_score = seo_brief.get("aeo_opportunity_score", 0)
    
    if aeo_score < 70:
        return []
    
    # Check for FAQ section
    if "## Frequently Asked Questions" not in content and "## FAQ" not in content:
        violations.append("Missing FAQ section (required for AEO articles)")
    
    # Check for Key Takeaways block
    if "Key Takeaways" not in content and "key takeaways" not in content.lower():
        violations.append("Missing Key Takeaways block")
    
    # Check at least 3 question-format H2s
    import re
    h2s = re.findall(r'^## (.+)$', content, re.MULTILINE)
    question_h2s = [h for h in h2s if h.endswith("?")]
    if len(question_h2s) < 3:
        violations.append(f"Only {len(question_h2s)} question-format H2s, need ≥3")
    
    return violations
```

If violations exist, log them as warnings. If `len(violations) >= 2`, trigger a targeted rewrite prompt focused on AEO structure fixes only.

- [ ] **Step 3: Commit**

```bash
git add agents/lead_writer.py
git commit -m "feat: AEO directive enforces answer-first structure, FAQ, key takeaways for high-score articles"
```

---

### Task 5.2: Schema Markup Validation Before Export

**Files:**
- Modify: `agents/meta_tagger.py` — add schema validation step
- Modify: `app.py` — validate schema before download

Generated JSON-LD schema is stored in `schema_json` but never validated. Invalid schema = no rich results.

- [ ] **Step 1: Add schema validation after meta_tagger generates output**

```python
import json
from typing import Optional

def _validate_schema_json_ld(schema_json: str) -> tuple[bool, list[str]]:
    """Basic structural validation of JSON-LD schema."""
    issues = []
    try:
        schemas = json.loads(schema_json) if isinstance(schema_json, str) else schema_json
        if not isinstance(schemas, list):
            schemas = [schemas]
        
        for schema in schemas:
            schema_type = schema.get("@type", "")
            
            if schema_type == "Article":
                for field in ["headline", "datePublished", "author", "description"]:
                    if not schema.get(field):
                        issues.append(f"Article schema missing required field: {field}")
                if schema.get("headline") and len(schema["headline"]) > 110:
                    issues.append(f"Article headline too long: {len(schema['headline'])} chars (max 110)")
            
            elif schema_type == "FAQPage":
                entities = schema.get("mainEntity", [])
                if not entities:
                    issues.append("FAQPage schema has no mainEntity questions")
                for entity in entities:
                    if not entity.get("name"):
                        issues.append("FAQPage entity missing 'name' (question text)")
                    answer = entity.get("acceptedAnswer", {})
                    if not answer.get("text"):
                        issues.append("FAQPage entity missing 'acceptedAnswer.text'")
            
            elif schema_type == "HowTo":
                if not schema.get("step"):
                    issues.append("HowTo schema missing 'step' array")
        
        return len(issues) == 0, issues
    
    except json.JSONDecodeError as e:
        return False, [f"Invalid JSON in schema: {e}"]
```

- [ ] **Step 2: Log schema issues as article flags (not blocking)**

After meta_tagger, run `_validate_schema_json_ld(article.schema_json)`. If issues found, append to `article.brand_flags` with prefix `[SCHEMA]`.

- [ ] **Step 3: Show schema validation status in article report page**

In `app.py` article report route, parse `brand_flags` for `[SCHEMA]` prefix and display separately.

- [ ] **Step 4: Commit**

```bash
git add agents/meta_tagger.py app.py
git commit -m "feat: schema JSON-LD validation — flags structural issues before export"
```

---

### Task 5.3: Fix KB Gap Detection With Semantic Matching

**Files:**
- Modify: `agents/cluster_gap_analysis.py` (or wherever gap detection runs)

Current gap detection: keyword overlap between outline heading and fact text. "metro" in "apply for metro card" matches "Metro Connectivity" section — false positive.

ChromaDB is already in the codebase for KB storage. Use it for gap detection.

- [ ] **Step 1: Find gap detection logic**

```bash
grep -rn "gap\|coverage_threshold\|critical_section" agents/ --include="*.py" | grep -v ".pyc"
```

- [ ] **Step 2: Replace keyword matching with ChromaDB similarity**

```python
async def _has_sufficient_coverage(
    heading: str, 
    facts: list[dict],
    chroma_collection,
    threshold: float = 0.65,
    min_facts: int = 2,
) -> bool:
    """Check if KB has sufficient facts for this section using semantic similarity."""
    # Query ChromaDB for facts semantically similar to this heading
    results = chroma_collection.query(
        query_texts=[heading],
        n_results=10,
        where={"run_id": current_run_id},  # run-scoped
    )
    
    # Count facts above similarity threshold
    distances = results.get("distances", [[]])[0]
    # ChromaDB uses L2 distance; convert to similarity: sim = 1 - dist/2
    similarities = [1 - (d / 2) for d in distances]
    facts_above_threshold = sum(1 for s in similarities if s >= threshold)
    
    return facts_above_threshold >= min_facts
```

- [ ] **Step 3: Also query global KB when run-scoped facts are insufficient**

```python
# First check run-scoped KB
if not await _has_sufficient_coverage(heading, run_facts, chroma_run_collection):
    # Fall back to global KB
    if not await _has_sufficient_coverage(heading, global_facts, chroma_global_collection):
        return True  # genuine gap — add to gap list
```

This also fixes the run-scoped KB silo problem (Task 2.1 in original audit) for gap detection specifically.

- [ ] **Step 4: Commit**

```bash
git add agents/cluster_gap_analysis.py
git commit -m "feat: semantic ChromaDB gap detection replaces crude keyword matching in coverage analysis"
```

---

## PHASE 6 — Topical Authority & Feedback Loop
**Goal:** Build topical authority through cross-cluster coverage tracking and close the feedback loop with Google Search Console.
**Timeline:** 1–2 weeks
**Why last:** This is strategic infrastructure, not a quick win. But without it, every cluster is planned in isolation without knowing whether the site is already strong or weak on a given subtopic.

---

### Task 6.1: Cross-Cluster Topical Coverage Map

**Files:**
- New: `agents/topical_authority_tracker.py`
- Modify: `app.py` — new `/authority-map` route

- [ ] **Step 1: Build topic taxonomy from all published articles**

```python
def build_coverage_map(db_conn, tenant_id: str) -> dict:
    """Map all published articles to topic categories with coverage %, gap flags."""
    # Group articles by primary_category (from their cluster's classification)
    # Count articles per subcategory
    # Flag: subcategories with <3 articles as "thin coverage"
    # Flag: subcategories with no hub article as "missing hub"
    pass
```

- [ ] **Step 2: Surface gaps as next cluster recommendations**

When user starts a new run, show: "You have thin coverage on [legal_risk] (2 articles) and [infrastructure] (1 article). Consider these topics for your next cluster."

- [ ] **Step 3: Commit**

```bash
git add agents/topical_authority_tracker.py app.py
git commit -m "feat: topical authority map shows coverage gaps across all published clusters"
```

---

### Task 6.2: Internal Linking Authority Flow

**Files:**
- Modify: `link_engine_integration.py` — bias anchor scoring toward hub-spoke hierarchy

Current link engine finds semantic matches but doesn't enforce the SEO-critical rule: **hub pages should get the most inbound internal links.**

- [ ] **Step 1: Add hub preference to link scoring**

```python
def _apply_hub_bias(matches: list[dict], articles: dict) -> list[dict]:
    """Boost match scores when the target article is a hub."""
    for match in matches:
        target_id = match.get("target_article_id")
        target = articles.get(target_id, {})
        if target.get("article_type") == "hub":
            match["similarity_score"] = min(1.0, match["similarity_score"] * 1.25)
            match["hub_boosted"] = True
    return matches
```

- [ ] **Step 2: Enforce minimum hub inbound links**

After interlinking a cluster, check: hub article should have ≥3 approved inbound internal links from spokes. If not, flag in UI: "Hub article needs more internal links — currently has {n}, recommend ≥3."

- [ ] **Step 3: Primary keyword anchor text guidance**

When LLM generates anchor text for a link to a page, inject: "The target page's primary keyword is '{primary_keyword}' — prefer this as the anchor text or a natural variant."

- [ ] **Step 4: Commit**

```bash
git add link_engine_integration.py app.py
git commit -m "feat: link engine biases toward hub articles and uses primary keyword for anchor text"
```

---

### Task 6.3: Search Console Integration (Optional but High-Value)

**Files:**
- New: `agents/search_console_importer.py`
- Modify: `app.py` — new `/gsc-import` route

This is optional but transforms the pipeline from "fire and forget" to a feedback loop. Without it, we never know if "gift deed Bangalore" actually ranked after we published.

- [ ] **Step 1: Add Google Search Console API integration**

```python
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

def fetch_gsc_data(site_url: str, start_date: str, end_date: str, credentials) -> list[dict]:
    """Fetch query performance data from Search Console."""
    service = build("searchconsole", "v1", credentials=credentials)
    
    response = service.searchanalytics().query(
        siteUrl=site_url,
        body={
            "startDate": start_date,
            "endDate": end_date,
            "dimensions": ["query", "page"],
            "rowLimit": 1000,
        }
    ).execute()
    
    return response.get("rows", [])
```

- [ ] **Step 2: Match GSC queries to articles and update performance scores**

For each GSC row: match query → article by primary_keyword or target_keywords. Update article with real impression/click data.

- [ ] **Step 3: Surface underperforming articles for republishing**

Articles published >90 days with <100 impressions on their target keyword = flag for "SEO Refresh" — could need better title, meta description, or internal links.

- [ ] **Step 4: Commit**

```bash
git add agents/search_console_importer.py app.py
git commit -m "feat: Search Console import — closes feedback loop between publishing and ranking performance"
```

---

## SUMMARY: Phase Priorities and Expected Impact

| Phase | What It Fixes | Expected SEO Impact |
|---|---|---|
| **1** — Critical Bugs | Citation leaks, hardcoded prompts, 1/12 articles verified, facts not fixed | Eliminates active content quality damage |
| **2** — Intelligence → Content | Content Architect reads intel brief, articles ordered by opportunity, word counts by competition | Highest-priority ranking opportunities written first with correct depth |
| **3** — Real Volume Data | Replace proxy volumes, use Keyword Planner/SerpAPI for real numbers | Accurate prioritization; stop over-investing in low-volume keywords |
| **4** — Competitor Depth | Scrape competitor word counts, rising query content plans | Word count targets calibrated to beat actual competition |
| **5** — AEO Structure | Answer-first headings, FAQ schema validation, semantic gap detection | AI overview citations; rich results in SERP |
| **6** — Authority & Loop | Hub inbound link enforcement, topical coverage map, GSC feedback | Compound authority growth over time |

**Implementation order is strict for Phases 1-2.** Phases 3-5 can run in parallel after Phase 2 is complete. Phase 6 is long-term infrastructure.

**Start with Phase 1 Task 1.1 (citation leak fix)** — it's a 30-minute fix that removes the most visible content quality bug.
