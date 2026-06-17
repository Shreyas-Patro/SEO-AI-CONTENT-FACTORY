"""
Research Ingestion Pipeline.

Takes a research document (md/txt/pdf/docx) and turns it into:
- Facts in SQLite (with citations)
- Embeddings in ChromaDB
- Nodes/edges in the NetworkX graph
- Verification queue items for suspicious facts

USAGE (programmatic):
    from ingestion.pipeline import ingest_document
    result = ingest_document("/path/to/research.md", run_id="prun-...", topic="HSR Layout")

USAGE (dashboard): handled by dashboard_components/ingestion_view.py
"""
import os
os.environ["ANONYMIZED_TELEMETRY"] = "False"
os.environ["CHROMA_TELEMETRY_DISABLED"] = "1"
import json
import time
from pathlib import Path
from typing import Optional

from ingestion.extract import extract_text
from ingestion.chunk import chunk_text

from db.sqlite_ops import (
    insert_fact, insert_source, add_to_verification_queue, db_conn, _now,
)
from db.chroma_ops import store_fact_embedding
from db.graph_ops import (
    load_graph, save_graph,
    add_location, add_topic, add_fact_node, link_article_cites_fact,
    add_edge, add_node,
)
from db.artifacts import save_artifact
from llm import call_llm_json


FACT_EXTRACTION_SYSTEM = """You are a fact extractor for a Bangalore real estate knowledge base.

Given a chunk of research text, extract individual factual claims. For each fact, output:
- statement: the fact as stated in the text. Preserve exact numbers, dates, qualifiers. Do NOT paraphrase.
- verbatim_quote: the exact original sentence(s) from the chunk that state this fact.
- entities: any locations, prices, dates, organizations mentioned
- category: property | legal | finance | lifestyle | infrastructure | demographic | other
- confidence: 0.0-1.0 based on how specific and verifiable the fact is
- citation_hint: if the chunk mentions a source (URL, report, year), capture it
- numeric_values: any numbers in the fact (with units)

Extract ALL claims. Only drop pure filler or repeated claims.

ALWAYS extract (even without numeric values):
- Named schools, hospitals, malls, metro stations, tech parks nearby
- Travel times and connectivity descriptions
- Developer names and project names with locations
- Legal/regulatory facts and comparison statements

Category guide:
  - property: prices, floor areas, BHK sizes, appreciation rates, project names
  - legal: RERA registration, BDA/BBMP jurisdiction, zoning, FSI limits
  - finance: loan rates, stamp duty, registration charges
  - lifestyle: schools, hospitals, malls, restaurants, parks (name + context)
  - infrastructure: roads, metro lines, flyovers, utilities, travel times
  - demographic: population data, average age, tenant/owner ratios
  - other: anything that does not fit above but was written by the researcher

Output ONLY a JSON object with shape:
{
  "facts": [
    {
      "statement": "...",
      "verbatim_quote": "The exact original sentence(s).",
      "entities": {"locations": [...], "amounts": [...], "orgs": [...]},
      "category": "property",
      "confidence": 0.85,
      "citation_hint": "optional source mention",
      "numeric_values": [{"value": 28000, "unit": "INR/month"}]
    }
  ]
}

If the chunk has no extractable facts, return {"facts": []}.
"""


PLAUSIBILITY_SYSTEM = """You are a plausibility checker for Bangalore real estate facts.

You receive a numbered list of facts. For each, flag suspicious ones:
- Numbers out of range (e.g. rent of ₹500 in HSR Layout, appreciation of 500% in 1 year)
- Impossible or clearly future dates stated as current facts
- Internal contradictions
- Claims that are clearly hallucinated or nonsensical

Return ONLY JSON with one result per input fact in the same order:
{
  "results": [
    {
      "index": 1,
      "plausible": true,
      "confidence": 0.9,
      "issue": null,
      "suggested_correction": null
    }
  ]
}"""

PLAUSIBILITY_BATCH_SIZE = 10


def _preprocess_tables(text: str) -> str:
    """
    Convert markdown tables to sentence form before chunking.

    Problem: character-based chunking splits table rows from their headers.
    Fix: convert each data row to a natural-language sentence that includes
    the column name, so the fact is self-contained in one chunk.

    Example input:
        | Location    | 2BHK Rent | YoY Change |
        |-------------|-----------|------------|
        | HSR Layout  | ₹28,000   | +9%        |

    Example output:
        In HSR Layout: 2BHK Rent is ₹28,000, YoY Change is +9%.
    """
    import re

    lines = text.split("\n")
    result_lines = []
    table_headers = []
    in_table = False

    for line in lines:
        stripped = line.strip()

        if stripped.startswith("|") and not re.match(r"^\|[-| :]+\|$", stripped):
            cells = [c.strip() for c in stripped.split("|") if c.strip()]
            if not in_table:
                table_headers = cells
                in_table = True
            else:
                if len(cells) == len(table_headers) and table_headers:
                    parts = []
                    for i, (header, val) in enumerate(zip(table_headers, cells)):
                        if i == 0:
                            parts.append(f"In {val}:")
                        else:
                            parts.append(f"{header} is {val}")
                    result_lines.append(
                        " ".join(parts[:1]) + " " + ", ".join(parts[1:]) + "."
                    )
                elif cells:
                    pairs = [f"{h}: {v}" for h, v in zip(table_headers, cells)]
                    result_lines.append(" | ".join(pairs))
        elif re.match(r"^\|[-| :]+\|$", stripped):
            continue  # separator row — skip
        else:
            if in_table:
                in_table = False
                table_headers = []
            result_lines.append(line)

    return "\n".join(result_lines)


def _fact_already_exists(statement: str, tenant_id: str = "alldoors") -> bool:
    """Dedup by exact normalised content match within the same tenant."""
    norm = statement.lower().strip()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM facts WHERE LOWER(TRIM(content)) = ? AND tenant_id = ? LIMIT 1",
            (norm, tenant_id),
        ).fetchone()
    return row is not None


def ingest_document(
    filepath: str,
    run_id: Optional[str] = None,
    topic: str = "",
    source_url: str = "",
    chunk_size: int = 800,
    chunk_overlap: int = 100,
    progress_cb=None,
    tenant_id: str = "alldoors",
) -> dict:
    """
    Full ingestion. Returns a summary dict.

    progress_cb: optional callable(stage_name, percent_done) for UI updates.
    """
    p = Path(filepath)
    if not p.exists():
        raise FileNotFoundError(filepath)

    def _progress(stage, pct, **extra):
        if progress_cb:
            try:
                progress_cb(stage, pct, **extra)
            except Exception:
                pass

    summary = {
        "filepath": str(p),
        "topic": topic,
        "started_at": _now(),
        "stages": {},
    }

    # ─── Stage 1: Extract ─────────────────────────────────────────────────
    _progress("extract", 0)
    text = extract_text(str(p))
    summary["stages"]["extract"] = {
        "char_count": len(text),
        "word_count": len(text.split()),
    }
    _progress("extract", 100, chars=len(text), words=len(text.split()))

    # Register the source
    source_id = insert_source(
        url=source_url or f"file://{p.absolute()}",
        title=p.name,
        source_type="research_doc",
    )

    # ─── Stage 2: Chunk ───────────────────────────────────────────────────
    _progress("chunk", 0)
    # Pre-process tables: convert to sentence form so columns aren't split from headers
    text_processed = _preprocess_tables(text)
    if len(text_processed) != len(text):
        print(f"  Table preprocessing: {len(text)} → {len(text_processed)} chars")
    chunks = chunk_text(text_processed, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    summary["stages"]["chunk"] = {
        "chunk_count": len(chunks),
        "table_preprocessing": len(text_processed) != len(text),
    }
    _progress("chunk", 100, chunks_total=len(chunks))

    # ─── Stage 3: Fact extraction (one LLM call per chunk) ────────────────
    _progress("fact_extract", 0)
    G = load_graph()

    all_facts = []
    duplicates = 0
    extraction_cost = 0.0

    if topic:
        add_topic(G, topic)

    # Load prompt from file if available; fall back to inline constant
    _fact_system = FACT_EXTRACTION_SYSTEM
    try:
        _fact_system = open("prompts/fact_extractor.md", encoding="utf-8").read()
    except FileNotFoundError:
        pass

    for i, chunk in enumerate(chunks):
        try:
            result = call_llm_json(
                f"Extract facts from this chunk:\n\n{chunk}",
                system=_fact_system,
                model_role="bulk",
                max_tokens=2000,
            )
            extraction_cost += result.get("cost_usd", 0)
            parsed = result.get("parsed", {})
            facts = parsed.get("facts", [])

            for fact in facts:
                statement = fact.get("statement", "").strip()
                if not statement or len(statement) < 10:
                    continue
                if not run_id and _fact_already_exists(statement, tenant_id=tenant_id):
                    duplicates += 1
                    continue

                category = fact.get("category", "general")
                entities = fact.get("entities", {})
                if not isinstance(entities, dict):
                    entities = {}
                locations = entities.get("locations", [])
                location_str = locations[0] if locations else (topic if topic else "")
                verbatim = fact.get("verbatim_quote", "").strip()

                fact_id = insert_fact(
                    content=statement,
                    source_id=source_id,
                    source_url=source_url,
                    source_title=p.name,
                    category=category,
                    location=location_str,
                    confidence=fact.get("confidence", 0.8),
                    verbatim_quote=verbatim,
                    chunk_index=i,
                    tenant_id=tenant_id,
                    run_id=run_id,
                )

                # Embed in ChromaDB — run_id in metadata enables run-scoped vector search
                store_fact_embedding(
                    fact_id, statement,
                    metadata={
                        "category": category,
                        "location": location_str,
                        "source": p.name,
                        "verbatim_quote": verbatim[:500],
                        "chunk_index": i,
                        "tenant_id": tenant_id,
                    },
                    run_id=run_id,
                )

                # Add to graph
                add_fact_node(G, fact_id, statement)
                if topic:
                    add_edge(G, f"fact:{fact_id}", f"topic:{topic.lower().replace(' ', '-')}",
                             "RELATES_TO_TOPIC")
                for loc in locations:
                    add_location(G, loc)
                    add_edge(G, f"fact:{fact_id}", f"loc:{loc.lower().replace(' ', '-')}",
                             "MENTIONS_LOCATION")

                all_facts.append({"id": fact_id, **fact})

        except Exception as e:
            import traceback
            print(f"  ⚠️  Chunk {i+1} fact extraction failed: {e}")
            traceback.print_exc()
            continue

        _progress(
            "fact_extract",
            int((i + 1) / len(chunks) * 100),
            chunk=i + 1,
            chunks_total=len(chunks),
            facts=len(all_facts),
        )

    save_graph(G)

    summary["stages"]["fact_extract"] = {
        "facts_extracted": len(all_facts),
        "duplicates_skipped": duplicates,
        "cost_usd": round(extraction_cost, 4),
    }

    # ─── Stage 4: Plausibility check (all facts, batched 10 per call) ──────
    _progress("plausibility", 0)
    plausibility_cost = 0.0
    flagged = 0
    checked = 0

    for batch_start in range(0, len(all_facts), PLAUSIBILITY_BATCH_SIZE):
        batch = all_facts[batch_start: batch_start + PLAUSIBILITY_BATCH_SIZE]
        numbered = "\n".join(
            f"{i+1}. {f['statement']}" for i, f in enumerate(batch)
        )
        try:
            result = call_llm_json(
                f"Check plausibility of these Bangalore real estate facts:\n\n{numbered}",
                system=PLAUSIBILITY_SYSTEM,
                model_role="bulk",
                max_tokens=150 * len(batch),
            )
            plausibility_cost += result.get("cost_usd", 0)
            results = (result.get("parsed", {}) or {}).get("results", [])
            for item in results:
                idx = item.get("index", 1) - 1
                if 0 <= idx < len(batch):
                    fact = batch[idx]
                    if not item.get("plausible", True):
                        flagged += 1
                        add_to_verification_queue(
                            fact_id=fact["id"],
                            claim_text=fact["statement"],
                            issue_type="implausibility",
                            suggested_correction=item.get("suggested_correction", ""),
                        )
        except Exception as e:
            print(f"  ⚠️  Plausibility batch {batch_start//PLAUSIBILITY_BATCH_SIZE+1} failed: {e}")

        checked += len(batch)
        _progress(
            "plausibility",
            int(checked / len(all_facts) * 100) if all_facts else 100,
            checked=checked,
            total=len(all_facts),
            flagged=flagged,
        )

    summary["stages"]["plausibility"] = {
        "checked": checked,
        "flagged": flagged,
        "cost_usd": round(plausibility_cost, 4),
    }

    # ─── Done ─────────────────────────────────────────────────────────────
    summary["completed_at"] = _now()
    summary["total_facts"] = len(all_facts)
    summary["total_cost_usd"] = round(extraction_cost + plausibility_cost, 4)

    if run_id:
        save_artifact(run_id, "ingestion", "input",
                     {"filepath": str(p), "topic": topic, "source_url": source_url})
        save_artifact(run_id, "ingestion", "output", summary)
        save_artifact(run_id, "ingestion", "metadata", {
            "agent": "ingestion",
            "status": "completed",
            "llm_calls": len(chunks) + (len(all_facts) + PLAUSIBILITY_BATCH_SIZE - 1) // PLAUSIBILITY_BATCH_SIZE,
            "serp_calls": 0,
            "cost_usd": summary["total_cost_usd"],
        })

        # Update run state with ingested fact IDs for run-scoped KB mode
        try:
            from db.pipeline_state import PipelineState, StateKeys
            state = PipelineState.load(run_id)
            existing_ids = state.get(StateKeys.INGESTED_FACT_IDS) or []
            new_ids = [f["id"] for f in all_facts]
            state.set(StateKeys.INGESTED_FACT_IDS, existing_ids + new_ids)
        except Exception as e:
            print(f"  Warning: could not update run state with fact IDs: {e}")

    return summary