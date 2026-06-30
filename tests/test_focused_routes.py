import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest


# --- Flag OFF tests ---
# Routes use Depends(require_user), so auth runs before the flag check.
# An unauthenticated request gets 401, not 404. Use admin_client so the
# request reaches the flag guard.

def test_focused_new_404_when_flag_off(monkeypatch, admin_client):
    """POST /focused/new must 404 when feature flag is off."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: False)
    resp = admin_client.post("/focused/new", data={"title": "Test Title", "brief": "Test brief"})
    assert resp.status_code == 404

def test_focused_l1_404_when_flag_off(monkeypatch, admin_client):
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: False)
    resp = admin_client.post("/runs/run-abc/layer/focused-l1")
    assert resp.status_code == 404

def test_focused_l2_404_when_flag_off(monkeypatch, admin_client):
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: False)
    resp = admin_client.post("/runs/run-abc/layer/focused-l2")
    assert resp.status_code == 404


# --- Flag ON tests ---

def test_focused_new_redirects_when_flag_on(monkeypatch, app, admin_client):
    """POST /focused/new must redirect to /?run_id=... when flag is on."""
    import config_loader
    import orchestrator

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(orchestrator, "start_focused_article_run",
                        lambda title, brief="", submitted_by="", tenant_id="alldoors": "run-focused-999")

    resp = admin_client.post("/focused/new", data={
        "title": "Why Prices Are Rising",
        "brief": "IT demand, metro impact",
    })
    assert resp.status_code == 303
    assert "run_id=run-focused-999" in resp.headers["location"]

def test_focused_new_requires_title(monkeypatch, admin_client):
    """POST /focused/new without title must return 422."""
    import config_loader
    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    resp = admin_client.post("/focused/new", data={"brief": "some brief"})
    assert resp.status_code == 422

def test_focused_l1_submits_job(monkeypatch, admin_client):
    """POST /runs/{run_id}/layer/focused-l1 must submit a background job."""
    import config_loader
    from jobs import job_manager

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)

    submitted_jobs = []
    monkeypatch.setattr(job_manager, "submit",
                        lambda jid, fn, *args: submitted_jobs.append((jid, fn.__name__)))

    resp = admin_client.post("/runs/run-abc123/layer/focused-l1")
    assert resp.status_code == 303
    assert any("fl1" in jid for jid, _ in submitted_jobs)
    assert any(fn == "run_focused_l1" for _, fn in submitted_jobs)

def test_focused_l2_submits_job(monkeypatch, admin_client):
    import config_loader
    from jobs import job_manager
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run",
                        lambda rid: {"gate_status": "approved", "topic": "test"})

    submitted_jobs = []
    monkeypatch.setattr(job_manager, "submit",
                        lambda jid, fn, *args: submitted_jobs.append((jid, fn.__name__)))

    resp = admin_client.post("/runs/run-abc123/layer/focused-l2")
    assert resp.status_code == 303
    assert any("fl2" in jid for jid, _ in submitted_jobs)

def test_focused_l2_rejects_unapproved_gate(monkeypatch, admin_client):
    import config_loader
    import db.artifacts as artifacts

    monkeypatch.setattr(config_loader, "is_feature_enabled", lambda name: True)
    monkeypatch.setattr(artifacts, "get_pipeline_run",
                        lambda rid: {"gate_status": "pending", "topic": "test"})

    resp = admin_client.post("/runs/run-abc123/layer/focused-l2")
    assert resp.status_code == 400
