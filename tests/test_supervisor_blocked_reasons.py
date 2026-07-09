# tests/test_supervisor_blocked_reasons.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch
from graph.supervisor_node import node_supervisor


def _base_state(article_id="art-1", iter_count=1):
    return {
        "current_article_id": article_id,
        "article_iteration": {article_id: iter_count},
        "article_scores": {},
        "last_fact_verifier_output": {"fact_check_score": 0.95, "verification": {"claims": []}},
        "last_brand_auditor_output": {
            "brand_score": 8.0,
            "readability": {"flesch_kincaid": 60},
            "flagged_passages": [],
            "seo_score": 0.9,
            "engagement_score": 8.0,
        },
    }


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_passing_article_is_unaffected_by_new_dimensions(mock_hist, mock_update):
    state = _base_state()
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "pass"
    mock_update.assert_not_called()


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_low_seo_score_triggers_rewrite_before_iteration_cap(mock_hist, mock_update):
    state = _base_state(iter_count=1)
    state["last_brand_auditor_output"]["seo_score"] = 0.2  # well below 0.7 threshold
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "rewrite"
    dims = [p["dimension"] for p in result["rewrite_brief"]["priorities"]]
    assert "seo" in dims


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_low_engagement_score_triggers_rewrite(mock_hist, mock_update):
    state = _base_state(iter_count=1)
    state["last_brand_auditor_output"]["engagement_score"] = 2.0  # well below 6.5 threshold
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "rewrite"
    dims = [p["dimension"] for p in result["rewrite_brief"]["priorities"]]
    assert "engagement" in dims


@patch("graph.supervisor_node.update_article")
@patch("graph.supervisor_node.add_article_history")
def test_exhaustion_writes_blocked_reasons_matching_failing_dimensions(mock_hist, mock_update):
    state = _base_state(iter_count=2)  # max_quality_loop_iterations default is 2
    state["last_brand_auditor_output"]["engagement_score"] = 2.0
    state["last_brand_auditor_output"]["seo_score"] = 0.9  # this one passes
    result = node_supervisor(state)
    assert result["supervisor_decision"] == "pass"
    assert mock_update.called
    _, kwargs = mock_update.call_args
    assert kwargs["status"] == "needs_human_review"
    import json
    reasons = json.loads(kwargs["blocked_reasons"])
    assert "engagement" in reasons
    assert "seo" not in reasons
