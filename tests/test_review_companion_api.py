import json
from unittest.mock import patch


def _seed_article_with_claims(monkeypatch, flagged_claims, content_md="Body text here."):
    """
    Patches db_conn so the /review endpoint sees a fixed article row without
    touching the real database.
    """
    import app as app_module

    class _FakeCursor:
        def __init__(self, row):
            self._row = row
        def fetchone(self):
            return self._row

    class _FakeConn:
        def execute(self, sql, params=None):
            if "flagged_claims" in sql:
                return _FakeCursor((content_md, json.dumps(flagged_claims)))
            return _FakeCursor(None)
        def commit(self):
            pass

    class _FakeCtx:
        def __enter__(self):
            return _FakeConn()
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(app_module, "db_conn", lambda: _FakeCtx())


def test_review_endpoint_returns_empty_for_article_with_no_claims(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [])
    r = admin_client.post("/api/viewer/articles/fake-id/review")
    assert r.status_code == 200
    data = r.json()
    assert data["claims"] == []
    assert data["summary"] == {"verified": 0, "needs_check": 0, "flagged": 0}


def test_review_endpoint_colors_conflicting_claim_red(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "conflicting", "kb_fact_text": "the price is 60 lakhs"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "unclear", "source_url": "", "source_title": "", "matched_quote": ""},
    ]), patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=False), \
         patch("agents.web_verifier.generate_correction", return_value="the price is 60 lakhs"):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    data = r.json()
    assert len(data["claims"]) == 1
    assert data["claims"][0]["color"] == "red"
    assert data["claims"][0]["suggested_correction"] == "the price is 60 lakhs"
    assert data["summary"]["flagged"] == 1


def test_review_endpoint_forces_green_for_operator_verified_claim(admin_client, monkeypatch):
    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "conflicting"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "contradicted", "source_url": "", "source_title": "", "matched_quote": ""},
    ]), patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=True):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.json()["claims"][0]["color"] == "green"
