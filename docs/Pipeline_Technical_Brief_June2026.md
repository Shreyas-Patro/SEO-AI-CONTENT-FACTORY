# How We Build Articles — Full Pipeline Technical Brief
### AllDoors / Vault Proptech · June 2026
**Prepared by:** Shreyas Patro  
**Audience:** CEO, Technical Stakeholders

---

## The One-Sentence Version

A human types a topic. The system runs 8 specialised AI agents across 3 automated layers, collects real Google search data, identifies which competitor snippets we can displace, then writes each article with an exact brief telling it what format Google will reward — before a single word is drafted.

---

## Overview: Input → Output

```
Human inputs a topic (e.g. "gift deed" or "HSR Layout apartments")
        │
        ▼
┌──────────────────────────────────────────┐
│  LAYER 1 — Intelligence (fully automated) │
│  trend_scout → competitor_spy →           │
│  keyword_mapper → seo_intelligence_engine │
└──────────────────┬───────────────────────┘
                   │
         Human reviews & approves
                   │
                   ▼
┌──────────────────────────────────────────┐
│  LAYER 2 — Architecture (fully automated) │
│  content_architect → faq_architect →      │
│  research_prompt_generator                │
└──────────────────┬───────────────────────┘
                   │
                   ▼
┌──────────────────────────────────────────┐
│  LAYER 3 — Writing (per article, looped)  │
│  lead_writer → fact_verifier →            │
│  brand_auditor → rewriter → meta_tagger   │
└──────────────────┬───────────────────────┘
                   │
                   ▼
        Finished articles in database
        + automatic internal link scoring
```

Every agent writes its output to a shared pipeline state database. Every subsequent agent reads from that database — nothing is passed manually between steps.

---

## Where Search Volume Data Comes From

This is a common question, so it is addressed first.

**Source 1 — SerpAPI (active in every run)**  
For every topic we run, we fire up to 15 targeted Google searches through SerpAPI. These return the actual organic results, featured snippet boxes, People Also Ask questions, and AI Overview presence for each query — exactly what a user searching that term on Google right now would see. This costs roughly $0.01–$0.02 per topic. Data is cached for 7 days so identical queries in the next week cost nothing.

**Source 2 — Google Ads Keyword Planner (pending credentials)**  
Keyword Planner is Google's official tool for monthly search volume. When credentials are configured, the SEO Intelligence Engine calls it once per topic and gets back exact monthly volume ranges (e.g. "1,000–10,000 searches/month") for every keyword group. Results are cached for 30 days so a topic cluster costs one call total. Credentials are being obtained — the system is built and the fallback below runs until then.

**Fallback — Enhanced proxy (active now)**  
While Keyword Planner credentials are being set up, the system reads the keyword mapper's volume signal (`high/medium/low`) and converts it to a numeric range using a table calibrated to Indian real estate search behaviour. This is transparent — every output shows a `volume_source` field so it is always clear whether a number is real Keyword Planner data or a proxy estimate.

---

## Layer 1 — Intelligence

Layer 1 runs four agents in sequence. No article planning happens here. The sole purpose of Layer 1 is to answer: *what do people search for, who is currently winning, and where are the gaps?*

---

### Agent 1 — Trend Scout

**What it does**

Trend Scout is the first agent to run. It receives the raw topic string from the human and conducts all primary Google research. It classifies the topic (locality / property type / legal document / government process / builder / finance), generates up to 15 targeted search queries tailored to that classification, fetches those queries through SerpAPI, and collects all People Also Ask questions, related searches, and autocomplete suggestions. It also attempts a Google Trends lookup for directional trend signal.

For Vault Proptech topics (gift deed, khata, encumbrance certificate, etc.) the agent generates legal-domain queries — stamp duty, registration process, document requirements, validity — rather than real estate lifestyle queries. This routing happens automatically based on topic classification.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `topic` | Human input | The raw topic string typed by the user |
| `tenant_id` | Pipeline config | `"alldoors"` or `"vault"` — determines query style and competitor list |

**OUTPUT stored to pipeline state**

| Field | Type | Description |
|---|---|---|
| `classification` | dict | Topic type, detected localities/builders/categories, `is_locality`, `is_builder` flags |
| `raw_data.paa_questions` | list | All People Also Ask questions found across all 15 queries |
| `raw_data.related_searches` | list | All related search strings found |
| `raw_data.autocomplete` | list | Google autocomplete suggestions for the 5 seed terms |
| `raw_data.serp_results_summary` | list | Top 3 organic results per query with title, URL, snippet, position |
| `serp_features_seen` | list | Which SERP features appeared (featured_snippet, ai_overview, local_pack, etc.) |
| `aeo_opportunities` | list | Queries with AEO score ≥70 — weak AI answers we can target |
| `competitor_coverage` | dict | How often each competitor domain appeared across all queries |

**Cost:** ~$0.01–$0.02 in SerpAPI credits. 1 LLM call for final analysis.

---

### Agent 2 — Competitor Spy

**What it does**

Competitor Spy receives the trend scout output and runs a second, targeted round of SERP searches designed to map competitor content in detail. It builds 10 probe queries based on the topic classification — for legal document topics these are registration/fees/validity queries; for locality topics these are property/apartment/price queries; for builder topics these are reviews/projects/complaints queries. For every organic result returned, it records the URL, title, snippet, position, and whether a competitor domain appeared. It then calls the LLM to analyse coverage gaps — queries where no strong competitor has a dedicated answer.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `TREND_DATA` | Trend Scout output | Classification and SERP results for context |
| `topic` | Human input | Topic string |
| `tenant_id` | Pipeline config | Determines which competitor domains to track |

**OUTPUT stored to pipeline state**

| Field | Type | Description |
|---|---|---|
| `competitor_coverage` | dict | `{domain: hit_count}` — how many queries each competitor appeared in |
| `raw_results` | list | Every URL found across all 10 probe queries with position, title, snippet |
| `url_inventory` | list | Deduplicated competitor URLs for deeper analysis |
| `uncovered_queries` | list | Queries where none of our tracked competitors ranked |
| `analysis.coverage_gaps` | list | Topics competitors have not written about well |
| `analysis.quick_wins` | list | Queries where competitors rank poorly (position 5+) |
| `analysis.dominant_competitors` | list | The 2–3 competitors with highest hit counts |

**Cost:** ~$0.01–$0.02 in SerpAPI credits. 1 LLM call for gap analysis.

---

### Agent 3 — Keyword Mapper

**What it does**

Keyword Mapper takes the raw search signal from both previous agents — PAA questions, related searches, autocomplete, uncovered queries, competitor coverage — deduplicates and combines them, then calls the LLM to organise everything into 4–10 thematic keyword groups. Each group represents one article's keyword territory: a primary head term, 3–7 supporting long-tail variants, a declared search intent, and an opportunity score. This is the agent that decides which keyword clusters are worth writing about.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `TREND_DATA` | Trend Scout output | PAA, related, autocomplete, classification |
| `COMPETITOR_DATA` | Competitor Spy output | Coverage gaps, uncovered queries |

**OUTPUT stored to pipeline state**

```
{
  "topic": "gift deed",
  "keyword_groups": [
    {
      "group_name": "Gift Deed Registration Process",
      "primary_keyword": "how to register gift deed Bangalore",
      "supporting_keywords": [
        "gift deed stamp duty Karnataka",
        "gift deed documents required",
        "gift deed registration fees",
        "gift deed kaveri online",
        "gift deed process step by step"
      ],
      "intent": "informational",
      "estimated_volume": "medium",
      "competition": "low",
      "opportunity_score": 82
    },
    ...
  ],
  "summary": "6 keyword groups identified covering registration, stamp duty, ..."
}
```

**Cost:** 1 LLM call.

---

### Agent 4 — SEO Intelligence Engine *(new)*

**What it does**

This is the new agent added in this build. It makes zero additional API calls — it processes all the data already collected by the three previous agents. It runs five analytical functions:

**Function 1 — SERP Ownership Map**  
For every search query in the trend scout output, it records who holds the featured snippet (if any), whether an AI Overview exists, what the top 3 organic domains are, and what the AEO opportunity score is. This tells us the exact competitive landscape for every query before we write a word.

**Function 2 — Snippet Sniper**  
When a competitor holds a featured snippet, the sniper scores how easy it is to take from them (0–100). The scoring rewards: short competitor snippets (under 80 chars = +30 points), snippets classified as "thin content" (+15), and the competitor being in position 5 or lower (+20). A score above 60 means we can realistically win the snippet within 60–90 days. Each entry includes the exact strategy: what format to use, what schema to add.

**Function 3 — Schema Vacuum Finder**  
Queries where zero competitors in the top results use structured data markup (HowTo, FAQPage, ItemList, Article). Google awards rich results to the first quality page with the right schema. If nobody has it, we publish with schema and claim the rich result with no competition.

**Function 4 — AEO Quick Wins**  
Queries where no strong AI answer currently exists, scored by how likely we are to become the cited source. Top 25 are surfaced. These are the queries where a well-structured AllDoors or Vault answer has the best chance of appearing in Google's AI Overview.

**Function 5 — Content Brief Signals**  
All of the above is synthesised into one `content_brief_signals` list — one entry per keyword group. Each entry specifies: the schema type to use, the snippet format to write in, PAA questions that must become dedicated H2 sections, which competitor URL to target, whether a schema vacuum exists, and the search volume. This is the output that flows into every article brief.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `TREND_DATA` | Trend Scout output | All SERP results, PAA, AEO scores |
| `COMPETITOR_DATA` | Competitor Spy output | Competitor URLs, gap analysis |
| `KEYWORD_MAP` | Keyword Mapper output | Keyword groups and opportunity scores |

**OUTPUT stored to pipeline state (key fields)**

```
{
  "serp_ownership_map": [
    {
      "query": "how to register gift deed Bangalore",
      "has_featured_snippet": true,
      "snippet_owner_domain": "magicbricks.com",
      "snippet_owner_url": "https://magicbricks.com/...",
      "has_ai_overview": false,
      "aeo_score": 74,
      "opportunity": "high",
      "recommended_schema": "HowTo"
    }, ...
  ],

  "snippet_sniper": [
    {
      "query": "how to register gift deed Bangalore",
      "sniper_score": 74,
      "current_owner_domain": "magicbricks.com",
      "their_snippet_text": "Gift deed registration in Bangalore requires...",
      "snippet_length": 94,
      "recommended_format": "numbered-steps",
      "recommended_schema": "HowTo",
      "takeover_strategy": "Open with one-sentence summary, then 5 numbered steps with bold verb headings. Add HowTo schema markup. Their 94-char snippet is thin — we displace with a structured, complete answer."
    }, ...
  ],

  "schema_vacuums": [
    {
      "query": "gift deed stamp duty Karnataka 2026",
      "recommended_schema": "FAQPage",
      "opportunity": "high",
      "action": "Publish FAQPage schema — no competitor has structured data on this query"
    }, ...
  ],

  "keyword_volumes": {
    "how to register gift deed Bangalore": {
      "avg_monthly_searches": 1000,
      "volume_range": "1K-10K",
      "competition": "low",
      "source": "proxy"
    }
  },

  "content_brief_signals": [
    {
      "keyword_group": "Gift Deed Registration Process",
      "primary_keyword": "how to register gift deed Bangalore",
      "priority": 87,
      "volume": {"avg_monthly_searches": 1000, "volume_range": "1K-10K"},
      "recommended_schema": "HowTo",
      "snippet_format": "numbered-steps",
      "paa_questions_to_answer": [
        "How long does gift deed registration take in Bangalore?",
        "What documents are required for gift deed in Karnataka?",
        "What is stamp duty on gift deed in Bangalore?"
      ],
      "competitor_to_beat": {
        "domain": "magicbricks.com",
        "url": "https://...",
        "sniper_score": 74,
        "their_snippet": "Gift deed registration in Bangalore requires...",
        "strategy": "Numbered-steps format, HowTo schema, direct 25-word opening answer"
      },
      "has_schema_vacuum": false,
      "aeo_opportunity_score": 74
    }, ...
  ]
}
```

**Cost:** Zero API calls. Processing only. 1 LLM call for summary.

---

### Layer 1 Gate — Human Review

After the four agents complete, the pipeline pauses. A human reviews the intelligence output in the dashboard:

- Which keyword groups did the system identify?
- Who are we competing against?
- Which snippets can we realistically take?
- Are the volume estimates reasonable?

The human approves or rejects. On approval, Layer 2 begins. On rejection, the human can edit any agent's output and rerun from that point.

---

## Layer 2 — Architecture

Layer 2 takes the intelligence output and designs the full article cluster. Three agents run in sequence.

---

### Agent 5 — Content Architect

**What it does**

Content Architect reads the keyword map and designs a complete hub-and-spoke article cluster. One hub article covers the full topic at high level. Spoke articles go deep on each sub-topic (one per keyword group). Sub-spoke and FAQ articles handle long-tail queries. Every article is written to the database immediately with its title, slug, word count target, H2/H3 outline, target keywords, and internal link targets. The LLM is also given up to 10 facts from our knowledge base and 15 existing article titles so it doesn't duplicate content we have already published.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `KEYWORD_MAP` | Keyword Mapper output | Groups, intents, opportunity scores |
| ChromaDB knowledge graph | Internal DB | Up to 10 relevant facts for the topic |
| SQLite article database | Internal DB | Existing titles to avoid duplication |

**OUTPUT stored to pipeline state + database**

```
{
  "cluster_id": "clus-abc123",
  "cluster_plan": {
    "articles": [
      {
        "title": "Gift Deed in Bangalore: Complete Guide to Registration",
        "slug": "gift-deed-bangalore-guide",
        "type": "hub",
        "target_keywords": {
          "primary": "gift deed Bangalore",
          "supporting": ["gift deed registration", "gift deed Karnataka"]
        },
        "word_count_target": 2800,
        "outline": [
          "H2: What is a Gift Deed?",
          "H2: Step-by-Step Registration Process",
          "H2: Stamp Duty and Fees",
          "H2: Documents Required",
          "H2: Gift Deed vs Sale Deed",
          "H2: Common Problems and How to Avoid Them"
        ],
        "internal_links": ["spoke-stamp-duty", "spoke-documents"],
        "faq_count": 6,
        "db_id": "art-xyz789"
      },
      ... (5-12 articles total)
    ]
  },
  "articles_created": 8,
  "articles_failed": 0
}
```

**Cost:** 1 LLM call (Sonnet model — more complex reasoning required).

---

### Agent 6 — FAQ Architect

**What it does**

FAQ Architect reads every article just created by Content Architect and generates 5–8 FAQs per article. Each FAQ is written to a specific length (40–60 words) that is optimal for featured snippet capture — short enough to display in full in the snippet box, long enough to be a complete answer. Each FAQ targets a unique long-tail keyword variant not already covered by the article's main body. FAQs are written directly to the article record in the database. If any articles are missed in the first LLM pass, a targeted gap-fill call runs for those IDs only.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `KEYWORD_MAP` | Keyword Mapper output | For long-tail keyword context |
| `CLUSTER_PLAN` | Content Architect output | Article list with IDs, titles, target keywords |
| Article records | SQLite database | Article titles and outlines fetched by cluster_id |

**OUTPUT stored to pipeline state + database**

```
{
  "faqs_by_article": {
    "art-xyz789": [
      {
        "question": "How long does gift deed registration take in Bangalore?",
        "answer": "Gift deed registration in Bangalore typically takes 2–5 working days after submission of all documents to the Sub-Registrar's office. If using the Kaveri Online portal, you can book your appointment in advance, which speeds up the process significantly.",
        "target_keyword": "gift deed registration time Bangalore"
      },
      ... (5-8 per article)
    ]
  },
  "total_faqs": 52,
  "total_articles": 8,
  "coverage_pct": 100.0
}
```

**Cost:** 1–2 LLM calls (gap fill only runs if needed).

---

### Agent 7 — Research Prompt Generator *(upgraded)*

**What it does**

This is the agent that was most significantly upgraded in this build. It now does two things:

**Part A — SEO Brief Assembly**  
For each article in the cluster, it matches the article's keywords against the SEO Intelligence Engine's `content_brief_signals` using keyword overlap scoring. The match finds the most relevant signal for that article and assembles a per-article SEO brief containing: the exact snippet format to write in, the schema type to implement, which PAA questions must become H2 sections, which competitor URL to beat and their exact snippet text, the monthly search volume at stake, and a plain-English writing directive for the lead writer.

**Part B — Perplexity Research Prompt**  
It calls the LLM to write a master research prompt — a 2,000–4,000 word document designed to be pasted into Perplexity AI to gather all the current facts, statistics, legal updates, and source citations needed to write the full cluster. The prompt specifies which questions each article needs answered, what data to find (current stamp duty rates, process steps, office addresses, timelines), and which source types to prioritise (government portals, legal databases, news from the last 18 months).

The two outputs travel together — the Perplexity prompt goes to the human researcher, and the `article_seo_briefs` list goes directly to the lead writer in Layer 3.

**INPUT**

| Field | Source | Description |
|---|---|---|
| `CLUSTER_PLAN` | Content Architect output | Article list, outlines, word counts |
| `FAQ_PLAN` | FAQ Architect output | FAQ questions per article |
| `INTELLIGENCE_BRIEF` | SEO Intelligence Engine output | `content_brief_signals` for matching |

**OUTPUT stored to pipeline state**

```
{
  "master_research_prompt": "You are a researcher for Vault Proptech...\n[2,000-4,000 words of structured research questions organised by article]",

  "research_questions": [
    {
      "section": "Gift Deed Registration Process",
      "questions": [
        "What are the current Kaveri Online portal steps for gift deed booking?",
        "What is the exact stamp duty rate for gift deed between blood relatives in Karnataka 2026?",
        ...
      ]
    }
  ],

  "source_priority": [
    "igr.karnataka.gov.in",
    "kaveri.karnataka.gov.in",
    "bbmp.gov.in",
    "cleartax.in",
    "taxguru.in"
  ],

  "article_seo_briefs": [
    {
      "article_id": "art-xyz789",
      "title": "Gift Deed in Bangalore: Complete Guide to Registration",
      "article_type": "hub",
      "primary_keyword": "gift deed Bangalore",
      "recommended_schema": "HowTo",
      "snippet_format": "numbered-steps",
      "paa_questions_to_answer": [
        "How long does gift deed registration take in Bangalore?",
        "What documents are required for gift deed in Karnataka?",
        "What is stamp duty on gift deed in Bangalore?"
      ],
      "has_schema_vacuum": false,
      "aeo_opportunity_score": 74,
      "est_monthly_searches": 1000,
      "volume_range": "1K-10K",
      "volume_source": "proxy",
      "competitor_to_beat": {
        "domain": "magicbricks.com",
        "sniper_score": 74,
        "their_snippet": "Gift deed registration in Bangalore requires...",
        "strategy": "Numbered-steps format, HowTo schema, direct 25-word opening answer"
      },
      "snippet_directive": "Structure your opening as: one direct sentence answering the question in under 25 words, followed by a numbered step list. Each step: bold verb phrase as heading, 2-3 sentences of detail. Implement HowTo structured data markup. Competitor's current snippet is 94 characters and unstructured — a well-formed numbered response will displace it."
    },
    ... (one per article)
  ],

  "seo_enriched": true,
  "volume_source": "proxy"
}
```

**Cost:** 1 LLM call (Sonnet model).

---

## Layer 3 — Writing

Layer 3 processes each article individually, in a quality loop. The loop runs per article: write → verify facts → audit brand voice → rewrite if needed → tag metadata.

---

### Agent 8 — Lead Writer

**What it does, exactly**

The lead writer receives three things the old system did not have in combination:

1. **The article spec** — title, outline, word count target, target keywords (from Content Architect)
2. **The research data** — facts, statistics, citations gathered via Perplexity (from the human researcher step)
3. **The SEO brief** — the `article_seo_briefs` entry for this specific article (from Research Prompt Generator)

The SEO brief is injected into the writing prompt as a dedicated **SEO DIRECTIVES** block. The writer sees:

```
── SEO DIRECTIVES ────────────────────────────────
Schema type:     HowTo
Snippet format:  numbered-steps
Volume:          ~1,000–10,000 searches/month

Snippet strategy:
  Structure your opening as: one direct sentence answering the question
  in under 25 words, followed by a numbered step list. Each step: bold
  verb phrase as heading, 2-3 sentences of detail. Implement HowTo
  structured data markup. Competitor's current snippet is 94 characters
  and unstructured — a well-formed numbered response will displace it.

PAA questions — must appear as dedicated H2 sections:
  • How long does gift deed registration take in Bangalore?
  • What documents are required for gift deed in Karnataka?
  • What is stamp duty on gift deed in Bangalore?

Competitor to beat:
  magicbricks.com · Position 2 · Sniper score: 74/100
  Their snippet: "Gift deed registration in Bangalore requires..."
  Write a materially better, more complete, better-structured answer.

Schema vacuum: No (competitors have schema on this query)
AEO opportunity score: 74/100
──────────────────────────────────────────────────
```

The writer is explicitly told: what format Google will reward, which questions it must answer, whose snippet it is targeting, and what that snippet says. This is the difference between a writer that produces good content and a writer that produces content engineered for a specific search outcome.

---

### Quality Loop (Agents 9–11)

After the lead writer produces a draft:

**Fact Verifier** — Extracts every factual claim, stamps duty rate, timeline, legal reference, and process step. Checks each against the Perplexity research data. Flags unverifiable claims and assigns a fact check score (0–1).

**Brand Auditor** — Checks the article against the tenant's brand voice guidelines (AllDoors: warm, local, practical; Vault: professional, legally precise, trustworthy). Flags off-brand passages and computes a Flesch-Kincaid readability score.

**Rewriter** — If either score is below threshold, the rewriter receives a consolidated brief of all flagged issues and rewrites only the failing sections. The article then loops back through fact verifier and brand auditor. The loop runs a maximum of 3 times.

**Meta Tagger** — Once the article passes both checks, it receives SEO meta title (under 60 characters), meta description (under 155 characters), and canonical slug. These are written to the article database record.

---

## End-to-End Example: "Gift Deed" for Vault Proptech

| Step | Agent | What happens |
|---|---|---|
| 0 | Human | Types "gift deed", selects tenant = Vault |
| 1 | Trend Scout | Classifies as `property_document`, fires 15 legal-domain SERP queries, finds 0 PAA (normal for legal docs in India), collects organic results |
| 2 | Competitor Spy | Fires 10 targeted probes (registration/fees/validity), finds ClearTax and BajajFinserv in top results for stamp duty queries |
| 3 | Keyword Mapper | Organises results into 6 groups: registration process, stamp duty, documents, Kaveri portal, gift vs sale deed, risks |
| 4 | SEO Intelligence Engine | Scores sniper opportunities, finds 2 schema vacuums (stamp duty query, risks query), assigns HowTo schema and numbered-steps format to the registration article |
| 5 | Human | Reviews in dashboard, approves |
| 6 | Content Architect | Designs 7-article cluster: 1 hub + 5 spokes + 1 FAQ page. Writes all to DB. |
| 7 | FAQ Architect | Generates 6 FAQs per article = 42 total. All at 40–60 word length. |
| 8 | Research Prompt Generator | Matches each article to its SEO brief, generates master Perplexity prompt. Human pastes into Perplexity, gets back current data. |
| 9 | Lead Writer (×7) | Writes each article with SEO directives block. Hub article opens with 22-word direct answer, uses numbered step format, targets MagicBricks snippet. |
| 10 | Fact Verifier (×7) | Checks stamp duty rates, timeline claims, Kaveri portal steps against research data. |
| 11 | Brand Auditor (×7) | Checks legal tone, professional register, Vault brand voice. |
| 12 | Meta Tagger (×7) | Tags all 7 articles with SEO meta data. |
| 13 | Auto | Articles exported, internal link engine scores cross-links. |

Total runtime: approximately 35–50 minutes. Total cost: approximately $1.50–$2.50 in API credits for the full 7-article cluster.

---

## What is Different Versus the Old System

| Dimension | Old system | New system |
|---|---|---|
| Keyword volumes | Rough proxy guesses, no data | Proxy calibrated to search behaviour; Keyword Planner ready to activate |
| Competitor knowledge | Agent knew competitors existed but had no data on what they'd written | Agent sees exact competitor snippet text, position, and URL for every target query |
| Article format | LLM chose format based on article type | Format specified per article based on what Google rewards for that exact query |
| Schema | Not mentioned in writing prompt | Schema type specified (HowTo / FAQPage / Article) per article |
| PAA coverage | H2 sections based on outline only | PAA questions from real Google data injected as required H2 sections |
| Competitor targeting | Generic "write better than competitors" | Named competitor, their exact snippet, a specific displacement strategy |
| Vault routing | All agents defaulted to AllDoors config | tenant_id threaded through every agent — Vault topics get legal queries, Vault competitors, Vault brand voice |

---

*Document prepared: 9 June 2026 | Pipeline version: SEO Intelligence Engine v1 + Research Prompt Generator v7 + Lead Writer v7*
