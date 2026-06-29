import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from unittest.mock import patch, MagicMock


def test_start_focused_article_run_creates_run(monkeypatch, tmp_path):
    """start_focused_article_run must create a run and save input artifact with mode=focused."""
    import orchestrator

    created_runs = []
    saved_artifacts = []

    monkeypatch.setattr(orchestrator, "create_pipeline_run",
                        lambda title, notes="", submitted_by="": "run-focused-001")
    monkeypatch.setattr(orchestrator, "save_artifact",
                        lambda *a: saved_artifacts.append(a))

    # Mock PipelineState
    mock_state = MagicMock()
    monkeypatch.setattr("orchestrator.PipelineState.load", lambda rid: mock_state)

    run_id = orchestrator.start_focused_article_run(
        title="Why HSR Layout Prices Are Rising",
        brief="Focus on IT demand",
        submitted_by="shreyasadmin",
        tenant_id="alldoors",
    )

    assert run_id == "run-focused-001"

    # Verify the input artifact was saved with mode=focused
    artifact_call = next(
        (a for a in saved_artifacts if len(a) >= 3 and a[2] == "input"), None
    )
    assert artifact_call is not None
    payload = artifact_call[3]
    assert payload["mode"] == "focused"
    assert payload["title"] == "Why HSR Layout Prices Are Rising"
    assert payload["brief"] == "Focus on IT demand"
    assert payload["tenant_id"] == "alldoors"


def test_run_focused_l2_raises_if_gate_not_approved(monkeypatch):
    """run_focused_l2 must raise RuntimeError if gate_status != approved."""
    import orchestrator

    monkeypatch.setattr(orchestrator, "get_pipeline_run",
                        lambda rid: {"gate_status": "pending", "topic": "test"})
    monkeypatch.setattr(orchestrator, "load_artifact", lambda *a: {})

    with pytest.raises(RuntimeError, match="Gate not approved"):
        orchestrator.run_focused_l2("run-001")


def test_start_focused_article_run_sets_topic(monkeypatch):
    """state.topic must equal the title."""
    import orchestrator
    mock_state = MagicMock()
    monkeypatch.setattr(orchestrator, "create_pipeline_run",
                        lambda t, notes="", submitted_by="": "run-002")
    monkeypatch.setattr(orchestrator, "save_artifact", lambda *a: None)
    monkeypatch.setattr("orchestrator.PipelineState.load", lambda rid: mock_state)

    orchestrator.start_focused_article_run("My Article Title")

    assert mock_state.topic == "My Article Title"
    mock_state.save.assert_called_once()
