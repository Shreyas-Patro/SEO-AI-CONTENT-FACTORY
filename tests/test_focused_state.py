import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def test_focused_fields_are_optional():
    """PipelineGraphState must accept focused_title and focused_brief without error."""
    from graph.state import PipelineGraphState
    # TypedDict with total=False: constructing with any subset of keys is valid
    state: PipelineGraphState = {
        "run_id": "test-run",
        "topic": "Test Topic",
        "focused_title": "Why Prices Are Rising in 2026",
        "focused_brief": "Focus on IT demand and metro impact",
    }
    assert state["focused_title"] == "Why Prices Are Rising in 2026"
    assert state["focused_brief"] == "Focus on IT demand and metro impact"

def test_existing_state_unchanged():
    """Existing state construction must still work with no focused fields."""
    from graph.state import PipelineGraphState
    state: PipelineGraphState = {
        "run_id": "run-123",
        "topic": "HSR Layout",
        "current_stage": "init",
    }
    assert state["topic"] == "HSR Layout"
    # focused_title absent — must not raise
    assert state.get("focused_title") is None
