# tests/test_layer3_queue_order.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.pipeline_state import PipelineState, StateKeys
from graph.nodes import _order_by_cluster_plan


def _state_with_plan(articles):
    state = PipelineState(run_id="test-run")
    state.shared[StateKeys.CLUSTER_PLAN] = {"articles": articles}
    return state


def test_reorders_to_match_cluster_plan_priority(monkeypatch):
    plan = [
        {"db_id": "hub-1", "type": "hub"},
        {"db_id": "spoke-1", "type": "spoke"},
        {"db_id": "spoke-2", "type": "spoke"},
        {"db_id": "faq-1", "type": "faq"},
    ]
    monkeypatch.setattr(PipelineState, "load", classmethod(lambda cls, rid: _state_with_plan(plan)))

    # DB fetch order (article_type, created_at) sorts alphabetically: faq before hub before spoke
    db_order = ["faq-1", "hub-1", "spoke-1", "spoke-2"]
    result = _order_by_cluster_plan("test-run", db_order)

    assert result == ["hub-1", "spoke-1", "spoke-2", "faq-1"]


def test_articles_not_in_plan_keep_relative_order_at_end(monkeypatch):
    plan = [{"db_id": "hub-1", "type": "hub"}, {"db_id": "spoke-1", "type": "spoke"}]
    monkeypatch.setattr(PipelineState, "load", classmethod(lambda cls, rid: _state_with_plan(plan)))

    db_order = ["extra-2", "spoke-1", "extra-1", "hub-1"]
    result = _order_by_cluster_plan("test-run", db_order)

    assert result == ["hub-1", "spoke-1", "extra-2", "extra-1"]


def test_empty_cluster_plan_leaves_queue_unchanged(monkeypatch):
    monkeypatch.setattr(PipelineState, "load", classmethod(lambda cls, rid: _state_with_plan([])))

    db_order = ["faq-1", "hub-1", "spoke-1"]
    result = _order_by_cluster_plan("test-run", db_order)

    assert result == db_order
