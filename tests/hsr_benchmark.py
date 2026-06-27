"""
Frozen HSR Layout benchmark spec.
All values are derived from the benchmark document provided June 2026.
No imports — pure data.
"""

BENCHMARK = {
    "topic": "HSR Layout",
    "target_url_slug": "/hsr-layout-bangalore-guide",
    "word_count_range": (1500, 2000),
    "primary_keyword": "hsr layout",
    "primary_keyword_density_target": 0.012,  # 1.2%

    "required_h2_sections": [
        "What is HSR Layout",          # full form + history
        "HSR Layout Sectors",          # zone by zone
        "Metro",                       # connectivity 2025
        "Rent Prices",                 # tabular data
        "Property Rates",              # investment outlook
        "Schools",                     # amenities
        "Startup Hub",                 # co-working
        "Koramangala",                 # comparison
        "Final Verdict",               # CTA
    ],

    "paa_questions": [
        "What is the full form of HSR Layout?",
        "Is HSR Layout good for living in Bangalore?",
        "What is the average rent in HSR Layout?",
        "Is HSR Layout near metro station?",
        "What are the sectors in HSR Layout?",
        "Is HSR Layout expensive compared to Koramangala?",
    ],

    "autocomplete_signals": [
        "hsr layout bangalore",
        "hsr layout full form",
        "hsr layout property rates 2025",
        "hsr layout metro station",
        "startup offices hsr layout",
    ],

    "rising_queries": [
        "hsr layout metro 2025",
        "hsr layout property rates 2025",
        "hsr layout blue line metro",
        "flats for rent hsr layout 2bhk 2025",
    ],

    "keyword_density_targets": {
        "hsr layout":                  0.012,
        "hsr layout bangalore":        0.008,
        "flats for rent in hsr layout": 0.006,
        "hsr layout property rates":   0.004,
        "hsr layout metro station":    0.003,
        "hsr layout sectors":          0.003,
    },

    "tone_rules": [
        "third-person narration",
        "authoritative yet accessible",
        "no superlatives",
        "British Indian English (flat not apartment, lakh not million)",
        "no em-dashes",
    ],

    "data_requirements": [
        "rent price table by BHK type",
        "property rate per sqft range",
        "sector characterisation table",
        "metro station timeline",
        "HSR vs Koramangala comparison table",
    ],

    "on_page_checklist": [
        "primary keyword in first 100 words",
        "primary keyword in last paragraph",
        "at least one data table",
        "FAQ section with PAA-aligned questions",
        "word count 1500-2000",
    ],
}

# The full benchmark article text — used by judge as the gold-standard prose reference.
BENCHMARK_ARTICLE_EXCERPT = """
HSR Layout stands for Hosur–Sarjapur Road Layout — a name that directly describes
its geography. The Bangalore Development Authority (BDA) planned the area starting
in 1985. Today it has evolved into a premium mixed-use suburb with strong commercial
and co-living activity.

Sectors 1–7 are laid out in a grid of north-south mains and east-west crosses.
Sector 2 and Sector 1 command a premium for rentals and buying.

Rent: 1 BHK ₹15,000–30,000 | 2 BHK ₹28,000–55,000 | 3 BHK ₹45,000–1,30,000.
Property rates: ₹11,000–18,000 per sqft.

Blue Line metro station under construction within the layout, targeted mid-2026.
Yellow Line at Silk Board already operational.

Top schools: National Public School, Euro School HSR, JSS Public School.
Co-working: WeWork, Bhive, Innov8 all present.

HSR Layout vs Koramangala: HSR wins on rent-per-sqft and family friendliness;
Koramangala wins on nightlife and dining.
""".strip()
