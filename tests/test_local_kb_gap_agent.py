"""Test: ClusterGapAnalysisAgent coverage map and gap detection logic."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: ClusterGapAnalysisAgent ===\n")

try:
    from agents.cluster_gap_analysis import ClusterGapAnalysisAgent
    check("ClusterGapAnalysisAgent importable", True)
except ImportError as e:
    check("ClusterGapAnalysisAgent importable", False, str(e))
    sys.exit(1)

agent = ClusterGapAnalysisAgent.__new__(ClusterGapAnalysisAgent)

CLUSTER_PLAN = {
    "articles": [
        {
            "slug": "sattva-price-guide",
            "title": "Sattva Price Guide",
            "outline": ["H2: Price and Cost", "H2: Location Overview", "H2: Connectivity"],
        },
        {
            "slug": "sattva-amenities",
            "title": "Sattva Amenities",
            "outline": ["H2: Amenities", "H2: Developer Background"],
        },
    ]
}

FACTS = [
    {"id": "f1", "content": "Sattva Opus price is Rs 8500 per sqft"},
    {"id": "f2", "content": "Cost of 3BHK flat starts at Rs 1.2 crore"},
    {"id": "f3", "content": "Located in Hebbal, North Bangalore"},
    {"id": "f4", "content": "Metro station is 2km from the project"},
    {"id": "f5", "content": "Connectivity to airport takes 20 minutes"},
]

# Test _build_coverage_map
coverage = agent._build_coverage_map(CLUSTER_PLAN, FACTS)
check("_build_coverage_map returns dict keyed by slug",
      "sattva-price-guide" in coverage and "sattva-amenities" in coverage)
check("price facts map to 'Price and Cost' section",
      "f1" in coverage["sattva-price-guide"].get("Price and Cost", []) or
      "f2" in coverage["sattva-price-guide"].get("Price and Cost", []))
check("connectivity facts map to 'Connectivity' section",
      "f4" in coverage["sattva-price-guide"].get("Connectivity", []) or
      "f5" in coverage["sattva-price-guide"].get("Connectivity", []))

# Test _identify_gaps -- section with 0 facts = gap
coverage_sparse = {
    "sattva-price-guide": {
        "Price and Cost": [],         # no facts -> gap (critical type)
        "Location Overview": ["f3"],  # 1 non-critical fact -> gap (threshold=2)
        "Connectivity": ["f4", "f5"], # 2 facts -> NOT a gap
    },
    "sattva-amenities": {
        "Amenities": [],              # no facts -> gap (critical type)
        "Developer Background": [],   # no facts -> gap (critical type)
    },
}
gaps = agent._identify_gaps(coverage_sparse, CLUSTER_PLAN)
check("_identify_gaps flags article with no coverage",
      "sattva-amenities" in gaps, f"got: {list(gaps.keys())}")
check("_identify_gaps flags empty critical section",
      "Price and Cost" in gaps.get("sattva-price-guide", []))
check("_identify_gaps does NOT flag section with 2+ facts",
      "Connectivity" not in gaps.get("sattva-price-guide", []))

# Test _identify_gaps -- fully covered = empty gaps
coverage_full = {
    "sattva-price-guide": {
        "Price and Cost": ["f1", "f2"],
        "Location Overview": ["f3", "f3"],
        "Connectivity": ["f4", "f5"],
    },
    "sattva-amenities": {
        "Amenities": ["f1", "f2"],
        "Developer Background": ["f3", "f4"],
    },
}
gaps_full = agent._identify_gaps(coverage_full, CLUSTER_PLAN)
check("_identify_gaps returns empty when all sections covered", gaps_full == {})

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
