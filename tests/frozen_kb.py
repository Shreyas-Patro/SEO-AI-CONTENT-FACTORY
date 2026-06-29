"""
tests/frozen_kb.py — one-time LLM-generated KB snapshot for sensitivity tests.

All 30 test configs patch LeadWriterAgent._pull_kb_facts to return this
frozen list, ensuring identical KB input across every comparison.

Generated once (~$0.10 at Sonnet / ~$0.02 at Haiku), then reused from
tests/_frozen_kb.json on every subsequent run.
"""
import json
import os
import sys
from pathlib import Path

FROZEN_KB_PATH = Path(__file__).parent / "_frozen_kb.json"

_SYSTEM = """You are a real estate research assistant populating a knowledge base for an AllDoors blog about HSR Layout, Bangalore.

Generate specific, factual data points a content writer can cite when writing about HSR Layout. Cover all major topic areas evenly.

Rules:
- British Indian English: "flat" not "apartment", "locality" not "neighbourhood"
- Each fact must contain at least one specific number, name, or date
- Source must be realistic: "HSR Layout BDA records 2024", "local market estimates Q1 2025", "Anarock Q4 2024 report", "JLL Bangalore Residential Report 2025"
- Use plausible ranges with qualifying language: "approximately", "around", "as of 2025"
- Category must be one of: prices, rental, connectivity, amenities, developers, investment, demographics, schools, healthcare

Return strict JSON:
{
  "facts": [
    {"text": "...", "source": "...", "category": "prices", "location": "HSR Layout"},
    ...
  ]
}"""

_PROMPT = """Generate 65 diverse facts about HSR Layout, Bangalore for a real estate blog knowledge base.

Cover these topics proportionally:
- Property prices (buy): 12 facts — sector-wise prices per sq ft, typical flat sizes, price ranges for 2BHK/3BHK
- Rental rates: 8 facts — monthly rentals by sector and flat type
- Metro and connectivity: 8 facts — metro stations, bus routes, road distances to key IT hubs
- Schools and education: 6 facts — specific school names, boards, proximity
- Healthcare: 5 facts — hospital names, specialties, distances
- Shopping and lifestyle: 5 facts — malls, markets, restaurants, parks
- Developer projects: 8 facts — specific project names, builders, pricing, possession dates
- Investment and appreciation: 8 facts — historical appreciation rates, rental yield, demand trends
- Demographics and infrastructure: 5 facts — population density, water supply, power, civic amenities

Every fact must be in British Indian English and contain specific data."""


def generate_frozen_kb() -> list:
    """
    Generate facts via Claude (one-time call). Returns the normalised fact list.
    Uses the configured 'bulk' model — run once before the 30 test configs.
    """
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from llm import call_llm_json

    print("[frozen_kb] Generating HSR Layout KB facts (one-time LLM call)...")
    result = call_llm_json(
        _PROMPT, system=_SYSTEM, model_role="bulk",
        max_tokens=8000,
        cache_system=True,
    )
    facts_raw = (result.get("parsed") or {}).get("facts", [])
    print(f"[frozen_kb] Raw facts received: {len(facts_raw)}")

    normalized = []
    for i, f in enumerate(facts_raw):
        text = (f.get("text") or "").strip()
        if not text:
            continue
        normalized.append({
            "id": f"frozen_{i:03d}",
            "text": text,
            "metadata": {
                "source":   f.get("source",   "AllDoors Research 2025"),
                "category": f.get("category", "general"),
                "location": f.get("location", "HSR Layout"),
            },
            "distance": 0,
        })
    return normalized


def save_frozen_kb(facts: list) -> None:
    FROZEN_KB_PATH.write_text(
        json.dumps(facts, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[frozen_kb] Saved {len(facts)} facts → {FROZEN_KB_PATH}")


def load_frozen_kb() -> list:
    if not FROZEN_KB_PATH.exists():
        return []
    return json.loads(FROZEN_KB_PATH.read_text(encoding="utf-8"))


def ensure_frozen_kb(regenerate: bool = False) -> list:
    """
    Return the frozen KB fact list.

    First call: generates via LLM and caches to tests/_frozen_kb.json.
    Subsequent calls: loads from the cached file instantly.

    Pass regenerate=True to discard the cache and regenerate.
    """
    if not regenerate and FROZEN_KB_PATH.exists():
        facts = load_frozen_kb()
        if facts:
            print(f"[frozen_kb] Loaded {len(facts)} cached facts from {FROZEN_KB_PATH}")
            return facts

    facts = generate_frozen_kb()
    save_frozen_kb(facts)
    return facts
