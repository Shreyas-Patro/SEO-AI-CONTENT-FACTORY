import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_focused_form_hidden_when_flag_off(monkeypatch, admin_client):
    """Sidebar must NOT contain focused form when flag is off (default)."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: False)
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/focused/new" not in resp.content

def test_focused_form_visible_when_flag_on(monkeypatch, admin_client):
    """Sidebar must contain focused form when flag is on."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/focused/new" in resp.content
    assert b"Single article" in resp.content

def test_cluster_form_always_present(admin_client):
    """The existing cluster start form must always be present regardless of flag."""
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"/runs/new" in resp.content
    assert b"Start new run" in resp.content

def test_focused_run_shows_focused_l2_button(monkeypatch, admin_client):
    """When run_mode=focused, the L2 button must point to /layer/focused-l2."""
    import config_loader
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run", lambda rid: {
        "id": "run-focused-test",
        "topic": "Why Prices Are Rising",
        "status": "running",
        "current_stage": "gate_approved",
        "gate_status": "approved",
        "cluster_id": None,
        "total_cost_usd": 0,
        "total_llm_calls": 0,
        "total_serp_calls": 0,
        "created_at": "2026-06-29T10:00:00",
        "updated_at": "2026-06-29T10:00:00",
        "submitted_by": "admin",
    })
    monkeypatch.setattr(artifacts, "load_artifact", lambda run_id, *a: (
        {"mode": "focused", "title": "Why Prices Are Rising", "brief": "test"}
        if a == ("_pipeline", "input") else None
    ))

    resp = admin_client.get("/?run_id=run-focused-test")
    assert resp.status_code == 200
    assert b"focused-l2" in resp.content
