# DOC 1: SEO Capabilities, Honest Assessment & Upgrade Roadmap
**Date:** 2026-06-11 | **Context:** Alldoors.in + Vault Proptech, Bangalore, targeting maximum organic traffic

---

## PART A — WHAT THE SYSTEM ACTUALLY DOES TODAY

### The Pipeline (What Runs End-to-End)

The system is a 12-agent LangGraph pipeline organized in 3 gated layers:

```
LAYER 1 — Intelligence (fully automated)
  TrendScout → CompetitorSpy → KeywordMapper → SeoIntelligenceEngine
  [HUMAN GATE: approve or reject before writing begins]

LAYER 2 — Architecture (fully automated)
  ContentArchitect → FAQArchitect → ResearchPromptGenerator
  [OUTPUT: master research prompt for Perplexity — MANUAL STEP]

LAYER 3 — Writing Loop (fully automated, per article)
  LeadWriter → FactVerifier → BrandAuditor → [Rewriter if needed] → MetaTagger
  [POST-HOOK: link_engine ingestion + semantic interlink suggestions]
```

### Real SEO Capabilities (Confirmed Working)

| Capability | What It Actually Does | Data Source |
|---|---|---|
| Bangalore SERP scraping | 15–25 geo-targeted queries per topic (`location: Bangalore, Karnataka, India`) | SerpAPI |
| Featured snippet detection | Captures snippet text + source URL per query | SerpAPI |
| AI Overview detection | Detects AI overview presence + 3 cited sources | SerpAPI |
| PAA scraping | Captures all People Also Ask questions + snippets | SerpAPI |
| Local pack detection | Flags queries triggering local map pack | SerpAPI |
| Google Trends | 12-month interest over time for Karnataka (IN-KA), rising queries | SerpAPI Trends |
| Autocomplete signals | 20+ autocomplete suggestions per seed query | SerpAPI Autocomplete |
| AEO scoring | Per-query 0–100 score: opportunity to get cited in AI overviews | Computed |
| Competitor URL inventory | Which competitor domains rank for each query, at what position | SerpAPI |
| Google Keyword Planner | Real avg_monthly_searches per keyword, competition, volume range | Google Ads API |
| Hub-spoke content architecture | LLM designs content cluster: 1 hub + 6–10 spokes + FAQs | Claude Sonnet |
| Per-article SEO briefs | Schema type, snippet format, PAA questions to answer, competitor to beat | Computed |
| FAQ generation | 5–8 schema-ready FAQs per article (featured snippet length: 40–60 words) | Claude Sonnet |
| Article writing | Full articles in British Indian English with SEO directives embedded | Claude Sonnet |
| Fact verification | Claims extracted + checked against knowledge base | Claude + ChromaDB |
| Brand tone scoring | Bangalore native scoring (BBMP/RERA/lakh/crore density) | Deterministic + LLM |
| Meta tag generation | meta_title, meta_description, OG tags, schema JSON-LD | Claude Sonnet |
| Semantic internal linking | Cross-article link suggestions via sentence-level embeddings | all-mpnet-base-v2 |

### What the Keyword Volume Metric Is

**You are correct.** The system uses `avg_monthly_searches` from Google Keyword Planner as the volume metric — not impressions, not clicks.

- The field is `avg_monthly_searches` in the `intelligence_brief.keyword_volumes` map
- It is populated for 1,056 keywords in the Indiranagar run with real GKP data
- The target for each article should be stated as: **"Target: X monthly searches"**
- No impression data exists anywhere in this system. Impression data requires Google Search Console and only shows for pages already ranking.

---

## PART B — HONEST ASSESSMENT: WHAT IT CLAIMS VS. WHAT IS REAL

### The 5 Biggest Gaps Between Expectation and Reality

**Gap 1: Search Volumes Are India-National, Not Bangalore**

The Google Keyword Planner API call uses `geoTargetConstants/2356` which is **India as a country**, not Bangalore city. When the system reports `indiranagar: 823,000 avg/mo`, that is national India search volume. The Bangalore-specific slice is likely 40–60% of that.

**Why this matters:** You are targeting Bangalore real estate buyers, not the entire country. A keyword with 5,000 national searches might have only 800 Bangalore searches — enough to be a strong local target. But another keyword with 2,000 national searches might be 90% Bangalore-origin (e.g., "BBMP khata transfer"). Without city-level granularity you cannot prioritize correctly.

**Fix:** Google Ads API supports location targeting at city level. Add `geoTargetConstants/1007802` (Bangalore) to the Keyword Planner calls. This gives you Bangalore-specific monthly search volumes.

---

**Gap 2: No Knowledge of Your Own Rankings**

The system knows what competitors rank for. It does not know what **alldoors.in** already ranks for, what pages already get traffic, or whether new articles improved rankings.

This means:
- No cannibalization detection (you could be writing articles that compete with existing pages)
- No feedback loop (you cannot tell if a published article actually ranked)
- No prioritization by "we rank #8 here, one push gets us to #1"

**Fix:** Google Search Console API integration. Completely free. Shows queries, positions, impressions, and CTR for every page on alldoors.in. This is the single highest-value addition possible.

---

**Gap 3: The Research Step Is Fully Manual**

After Layer 2, the pipeline outputs a 2,000–4,000 word research prompt but stops. A human must:
1. Copy the prompt into Perplexity
2. Read the output
3. Manually ingest it into ChromaDB

If this step is skipped, the knowledge base is empty. The FactVerifier then marks virtually every claim as "unsourced" (4,036 out of 4,044 verification queue items are currently unreviewed). The articles are written with "LIMITED KB COVERAGE" notes and invented specifics that are then flagged.

**Fix:** Automate Perplexity (or Tavily/Exa) API call. The research prompt already exists — it just needs to be sent to an API and the response ingested automatically.

---

**Gap 4: When SerpAPI Fails, the System Produces Fake-Looking Real Data**

When SerpAPI returns empty results (network issue, quota, or genuinely low-traffic locality), the system does not abort or warn. Instead:
- AEO scores default to 95/100 for all queries
- Keyword volumes switch to proxy buckets: `high = 3,000/mo`, `medium = 500/mo`, `low = 150/mo`
- The intelligence brief looks structurally identical to a real one

The result: you could review the intelligence gate for "SG Palaya", approve it, and spend 10+ LLM API calls writing articles — all based on zero actual SERP data.

**Fix:** Add an explicit data quality gate. If >50% of SERP queries return 0 results, the run should surface a `DATA_QUALITY: DEGRADED` warning at the intelligence gate with a count of empty queries before the human approves.

---

**Gap 5: Article SEO Briefs Don't Have Real Volume Numbers**

The `intelligence_brief.keyword_volumes` has real numbers (e.g., "indiranagar bangalore": 823,000/mo). But the per-article SEO briefs that the LeadWriter actually reads show `est_monthly_searches: 0` and `volume_source: "proxy"` for all articles.

The volume enrichment step in `research_prompt_generator.py` is not completing the write-back from the intelligence brief to the article briefs. So the writer is not told the actual search target. This is why the article report page shows inaccurate data — it's reading from the article brief, which has placeholder values, not the actual keyword volumes.

---

## PART C — THE RIGHT APPROACH FOR MAXIMUM BANGALORE TRAFFIC

### Your Actual Goal

You said your target is **not just to beat 4 competitors** but to **rank on top for every relevant query and get maximum traffic.** This requires a different mental model:

| Old Model | Right Model |
|---|---|
| Pick competitors, reverse-engineer their pages | Map the entire query universe for Bangalore real estate |
| Write articles for keywords you noticed | Write for every cluster of intent, including zero-competition queries |
| Measure success by publication | Measure success by ranking position + CTR |
| One-time intelligence per topic | Continuous monitoring — SERP features change weekly |

### The Complete SEO Data Stack You Need

**Tier 1 — You Have This (Keep)**
- SerpAPI: Bangalore SERP scraping ✓
- Google Keyword Planner: national volume as proxy ✓
- AEO scoring for AI overview opportunities ✓
- PAA question harvesting ✓

**Tier 2 — Add These (High Priority, Low Cost)**

1. **Google Search Console API** — Free. Shows your own query-level data (position, impressions, CTR). Critical for:
   - Knowing what you already rank for
   - Finding "position 5–15" keywords where one article update moves you to top 3
   - Cannibalization detection
   - Measuring whether new articles actually worked

2. **Google Keyword Planner with Bangalore city targeting** — Same API you already use, just change the geo constant. Gives you Bangalore-specific volumes instead of India-national.

3. **Automated research ingestion (Perplexity/Tavily API)** — Remove the manual bottleneck. ~$0.01 per query. The pipeline already generates the research prompt. Just needs an API call.

4. **Run status and data quality flags** — Internal plumbing. Surface when SERP data is degraded before the human approves the intelligence gate.

**Tier 3 — Add for Scale (Medium Priority)**

5. **Keyword rank tracking** — Once articles are published, track their positions weekly. SerpAPI can do this. Feeds back into which articles need updates vs. which are performing.

6. **Content cannibalization check** — Before writing a new cluster, compare planned keywords against existing alldoors.in pages. Uses GSC data + your own article DB.

7. **CMS publishing integration** — Currently articles are written but must be manually copied to WordPress/CMS. A REST API connection removes this last manual step.

8. **Schema validation** — Schema JSON-LD is LLM-generated. Run it through Google's Rich Results Test API before publishing. Prevents structured data errors from hurting rankings.

**Tier 4 — For Dominant Market Coverage (Longer Term)**

9. **Backlink intelligence (Ahrefs/Semrush API)** — Understand which competitor pages earn links and why. Informs which article types deserve link-building effort.

10. **Google My Business monitoring** — For local pack queries (which you already detect). GMB optimization for Bangalore office/showroom.

11. **Real Bangalore-local data scraping** — BBMP ward data, BDA approved layouts, RERA registered projects, kaveri.karnataka.gov.in sale deed data. These are facts your competitors don't have. Right now the pipeline asks Perplexity to find them but doesn't go direct.

### The Right Bangalore SEO Strategy

**The query universe is much larger than 4 competitors.**

Bangalore real estate has ~50,000 rankable queries across 4 categories:

| Category | Example Queries | Why They Matter |
|---|---|---|
| **Locality guides** | "SG Palaya property prices 2026", "Whitefield vs Sarjapur" | Buyer research — high intent, long session |
| **Legal/process** | "BBMP khata transfer process", "gift deed stamp duty Karnataka" | Zero-competition in most cases, high trust signals |
| **Project-specific** | "Prestige Lavender Fields review", "Brigade Orchards possession date" | Transactional, direct buyer intent |
| **Lifestyle/livability** | "best areas for families in Bangalore", "Indiranagar traffic conditions" | Top-of-funnel, brand building |

**Current system coverage:** Locality guides + some legal queries. Project-specific and full lifestyle coverage are not yet systematically approached.

**The missed opportunity:** Many legal and process queries (khata, RERA, BDA, BBMP) have very low competition and moderate Bangalore-specific search volumes. Your pipeline detects these as "schema vacuums" (no rich results, no competitor featured snippets) — these are the fastest path to ranking #1 and getting cited in AI overviews with zero competition.

---

## PART D — THE OPERATOR FLOW (HUMAN IN THE LOOP)

Currently the process is not documented. Here is what it should be:

### Step 1: Topic Input
- Enter topic in the UI
- Ensure SerpAPI connectivity before starting (add a ping test)
- Confirm Google Keyword Planner credentials are active

### Step 2: Intelligence Gate Review (after Layer 1)
**What to check before approving:**
- [ ] SERP data quality: Are there >0 top_results across most queries? (If all empty → investigate before approving)
- [ ] Keyword volumes: Are volumes from "Google Keyword Planner" or "proxy"? (Proxy = estimates only)
- [ ] AEO scores: Are they varied (30–90 range) or all 95? (All 95 = SERP data is likely empty)
- [ ] Competitor presence: Are named competitor URLs visible? (Empty = connectivity issue)
- [ ] Content brief signals: Do the top 5 priority signals have real PAA questions?
- [ ] Decide: Approve → Layer 2 starts. Reject → investigate connectivity, retry.

### Step 3: Perplexity Research (currently manual)
- Copy `master_research_prompt` from the run
- Run in Perplexity
- Ingest results using the ingestion UI
- **Target: automate this step**

### Step 4: Article Review (after Layer 3)
**For each article, check:**
- [ ] Word count vs. target (within 15%)
- [ ] SEO brief match: Does the article answer the PAA questions listed in the brief?
- [ ] Fact check score: >0.70 means most claims are sourced
- [ ] Brand tone score: >6.5 means passes Bangalore native voice check
- [ ] `est_monthly_searches`: Is this populated with a real number? (Currently often shows 0 — bug)
- [ ] Rewrite count: >2 rewrites may indicate a weak KB — check if Perplexity research was ingested

### Step 5: Interlink Review
- Review interlink suggestions in the UI
- Approve/reject each suggested anchor
- Publish approved links

### Step 6: Publish
- Currently manual: copy markdown + meta to CMS
- Target: automate via CMS API

### Step 7: Track (missing today)
- After 2–4 weeks: check GSC for ranking position
- Feed learnings back into next cluster planning

---

## Summary: Priority Order for Upgrades

| Priority | What | Why | Effort |
|---|---|---|---|
| P1 | Fix `est_monthly_searches` write-back in article briefs | Article report shows 0 — core metric broken | Low (1 day) |
| P1 | Add data quality gate at intelligence gate | Silent fake data is dangerous | Low (1 day) |
| P1 | Fix run status (never marked "complete") | Impossible to tell live vs. done runs | Low (0.5 day) |
| P2 | Google Search Console integration | Biggest data gap — your own rankings | Medium (3 days) |
| P2 | GKP city-level targeting (Bangalore) | Volumes are national, not local | Low (0.5 day) |
| P2 | Automate Perplexity research step | Largest manual bottleneck | Medium (2 days) |
| P3 | Rank tracking post-publish | Close the feedback loop | Medium (2 days) |
| P3 | Schema JSON-LD validation | Prevent rich result errors | Low (1 day) |
| P4 | CMS publishing integration | Remove last manual step | Medium (3 days) |
| P4 | Backlink intelligence | Competitive depth | High (5+ days) |
