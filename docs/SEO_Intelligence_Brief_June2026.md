# SEO Super Intelligence — Build Brief
### AllDoors AI Content Platform · June 2026
**Prepared by:** Shreyas Patro  
**Audience:** CEO, Marketing & Growth Lead

---



\i n
## The Short Version

We have upgraded our AI content pipeline from a system that *guesses* at search opportunity to one that *knows* exactly which keywords to target, which competitor answers are thin enough to beat, and what format and schema each article needs to win featured snippets and AI Overview citations on Google.

Every article we publish from this point forward is written with a specific competitive target in mind. We are no longer producing good content and hoping it ranks. We are producing content engineered to displace specific competitor pages.

---

## What Was the Problem

Our pipeline was already producing high-quality articles. But it was working blind in three critical ways:

**1. We were guessing at search volume.**
When deciding which topics to prioritise and how much to write, the system used rough proxy estimates ("how-to queries probably get around 1,500 searches a month"). These estimates had no connection to real Google data. We could have been over-investing in low-volume topics and under-investing in high-volume ones.

**2. We were not targeting featured snippets.**
On Google, the article at position 1 is not always the most valuable position. The *featured snippet* — the box at the very top of results — captures far more clicks than organic position 1. We had no visibility into which queries had featured snippets, who held them, or whether their answers were thin enough to beat.

**3. Our articles did not know who they were competing against.**
When our AI writer produced an article on "buying a flat in HSR Layout," it had no instruction about what MagicBricks or NoBroker had already published for that query — what their snippet said, how thin their answer was, or what we needed to do differently to outrank them.

---

## What We Built

We added a new intelligence layer to the pipeline called the **SEO Intelligence Engine**. It runs automatically every time we process a new topic, before a single word of the article is written.

The engine does six things:

### 1. SERP Feature Ownership Map
For every search query we are targeting, the system now maps who owns the featured snippet, whether a People Also Ask box exists, and whether any competitor has claimed the AI Overview citation. Queries with no current owner are flagged as immediate opportunities.

### 2. Featured Snippet Sniper
When a competitor holds a featured snippet, the system scores how easy it is to take over. A short, poorly-structured competitor answer scores high — meaning we can displace it by writing a better-structured response. The system provides a specific strategy per target: "format as numbered steps," "open with a direct definition under 25 words," "publish a comparison table."

### 3. Schema Vacuum Finder
Google grants rich results (FAQ boxes, HowTo steps, star ratings) to pages that use structured data markup. Many of the queries we target have zero competitors using schema. The system identifies these — publishing the same content with correct schema markup claims the rich result with no competition.

### 4. AEO Quick Wins
AEO (Answer Engine Optimisation) refers to being cited by Google's AI Overview, Perplexity, and other AI answer engines. The system scores every query on how easy it is to become the AI-cited source, and surfaces the top 25 opportunities where no strong answer currently exists.

### 5. Real Keyword Volumes
We have connected to Google's official Keyword Planner API. Instead of proxy estimates, every keyword group now carries a real monthly search volume (e.g., "1,000–10,000 searches/month"). This directly determines which articles we prioritise and how long they need to be. Volumes are cached for 30 days — so this costs us nothing after the first lookup per topic.

### 6. Content Brief Signals
All of the above feeds into a per-article brief that our AI writer receives before it writes a single word. The brief specifies:
- The exact snippet format to use (numbered steps / bulleted list / definition / comparison table)
- The schema type to implement (HowTo / FAQPage / Article / ItemList)
- The People Also Ask questions that must appear as dedicated sections
- The competitor URL to beat, their current snippet text, and a specific strategy to surpass it
- The estimated monthly search volume at stake

---

## Before and After: What Changes in the Articles

### Before this build

The AI writer received:
- Article title and outline
- A set of keywords
- Knowledge base facts
- Brand voice guidelines

It produced a good article. It had no idea whether it was competing against a MagicBricks hub article at position 1 or an unstructured NoBroker blog post at position 7 with a 90-character featured snippet that we could displace in a week.

### After this build

The AI writer receives all of the above, plus a **SEO Directives block** that looks like this (example for "how to buy a flat in HSR Layout"):

> **Schema type:** HowTo  
> **Snippet format:** numbered-steps  
> **Snippet strategy:** Open with a one-sentence summary of the process, then a numbered step list. Each step: one bold verb phrase as heading, 2-3 sentences of detail. Add HowTo structured data markup.  
> **Keyword volume:** 1,000–10,000/month  
> **PAA questions to answer as dedicated H2 sections:**  
>   — How long does buying a flat in HSR Layout take?  
>   — What documents are required to buy a flat in HSR Layout?  
>   — What is the average price per sqft in HSR Layout in 2026?  
> **Competitor target:** magicbricks.com at position 2 (takeover score 74/100).  
> Their current snippet: "HSR Layout is one of Bangalore's most sought-after areas for property buyers..." *(78 characters — thin)*  
> Write a materially better, more complete answer.

The writer is now a sniper, not a generalist.

---

## What This Means for Our Competitive Position

**MagicBricks, NoBroker, and 99acres have domain authority we cannot match overnight.** But domain authority is not the only path to ranking. Featured snippets and AI Overview citations are won by answer quality and structure, not domain size. A 12-month-old AllDoors article with HowTo schema and a tight, direct answer will consistently beat a 5-year-old MagicBricks page with a generic paragraph — because Google rewards the better-structured answer.

This is our route to punching above our weight. We target the queries where competitor answers are thin. We publish better-structured, schema-annotated content. We take their featured snippets and their AI citations one query at a time.

**Realistic 6-month expectation:** Based on the snippet sniper analysis run on our existing topics, we have identified dozens of queries where competitor snippets are under 120 characters and their content type is classified as "thin." Each of these is a featured snippet we can realistically own within 60–90 days of publishing. A featured snippet typically captures 20–35% of all clicks for a query, outperforming organic position 1.

---

## What Has Not Changed

- The human review gate between Layer 1 (intelligence) and Layer 2 (article planning) remains in place. No article is planned or written without a human seeing and approving the intelligence output.
- The fact verification pipeline, brand voice enforcement, and internal linking engine are unchanged.
- The cost structure is unchanged. The SEO Intelligence Engine uses data already collected by our existing SERP queries — it costs zero additional API calls.
- Keyword Planner volumes are cached for 30 days, so a topic cluster costs one Keyword Planner call total.

---

## Remaining Unlocks (Deferred — Available When Ready)

The following capabilities were scoped in the build plan but deferred to keep this release focused on article quality:

| Feature | What it unlocks | Estimated effort |
|---|---|---|
| **Google Search Console integration** | Real impressions and clicks for our existing pages — find queries where we rank on page 2 with zero clicks (fastest possible wins) | 2–3 days once GSC API credentials confirmed |
| **SERP Intelligence Dashboard** | Visual tab in the pipeline dashboard showing the ownership map, snippet sniper targets, and schema vacuums for each run | 3–4 days |
| **Topical Authority Scoring** | Score each competitor 0–10 on coverage depth per topic cluster — shows exactly where they are authoritative and where they are thin | 2 days |
| **Weekly Intelligence Digest** | Automated email every Monday: new competitor articles, new PAA boxes, coverage gap changes vs prior week | 3 days |
| **Answer Quality Scorer** | Fetch and score competitor pages on answer depth — feeds the snippet sniper with more signal | 2 days |

These are additive — they do not require changes to the core pipeline built this session.

---

## Summary

We went from a system that produced good articles to a system that produces targeted articles. The intelligence layer now tells every writer agent exactly which snippet to target, which competitor to beat, what format Google will reward, and what questions readers are actually asking. This is the difference between publishing content and publishing a competitive strategy.

---

*Document prepared: 9 June 2026 | Pipeline version: SEO Intelligence Engine v1 + Research Prompt Generator v7 + Lead Writer v7*
