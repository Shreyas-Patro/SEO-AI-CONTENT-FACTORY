import json
from unittest.mock import patch


def _seed_article_with_claims(monkeypatch, flagged_claims, content_md="Body text here."):
    """
    Patches db_conn (for flagged_claims) and _read_current_article_content
    (for the article body) so the /review endpoint sees fixed data without
    touching the real database or disk. /review reads its body via
    _read_current_article_content — the same disk-first path the preview
    pane and /correct use — rather than the raw DB content_md column, so
    matched_text stays valid against what actually gets highlighted/edited.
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
                return _FakeCursor((json.dumps(flagged_claims),))
            return _FakeCursor(None)
        def commit(self):
            pass

    class _FakeCtx:
        def __enter__(self):
            return _FakeConn()
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(app_module, "db_conn", lambda: _FakeCtx())
    monkeypatch.setattr(app_module, "_read_current_article_content", lambda article_id: content_md)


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


def test_review_endpoint_locates_claims_against_disk_content_not_db_content_md(admin_client, monkeypatch):
    """
    Regression test: for a file-backed (injected) article, the DB's
    content_md column can go stale relative to the on-disk file — the same
    disk-first content the preview pane renders and /correct edits.
    /review must locate matched_text against that disk content, not the
    stale DB column, or highlights/corrections silently break for exactly
    the articles this feature targets.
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
                return _FakeCursor((json.dumps([
                    {"claim_text": "the price is 90 lakhs", "status": "unsourced"},
                ]),))
            return _FakeCursor(None)
        def commit(self):
            pass

    class _FakeCtx:
        def __enter__(self):
            return _FakeConn()
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(app_module, "db_conn", lambda: _FakeCtx())
    # DB content_md is stale ("60 lakhs"); disk content (what /correct and the
    # preview actually use) has been updated to "90 lakhs" — the claim only
    # matches the disk version.
    monkeypatch.setattr(
        app_module, "_read_current_article_content",
        lambda article_id: "Body says the price is 90 lakhs for this flat.",
    )

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "unclear", "source_url": "", "source_title": "", "matched_quote": ""},
    ]), patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=False):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    data = r.json()
    assert data["unmatched_count"] == 0
    assert data["claims"][0]["matched_text"] == "the price is 90 lakhs"


def test_review_endpoint_skips_web_check_for_kb_sourced_claims(admin_client, monkeypatch):
    """A KB-sourced claim shouldn't cost a SerpAPI search or LLM call — it renders
    green on the KB citation alone, with no web check attempted."""
    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 60 lakhs", "status": "sourced", "kb_fact_text": "the price is 60 lakhs"},
    ], content_md="Body says the price is 60 lakhs for this flat.")

    with patch("agents.web_verifier.verify_claims_on_web") as mock_verify, \
         patch("db.sqlite_ops.is_claim_verified", return_value=False):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    data = r.json()
    mock_verify.assert_not_called()
    assert data["claims"][0]["color"] == "green"
    assert data["claims"][0]["web_status"] is None
    assert data["summary"]["verified"] == 1


def test_review_endpoint_reuses_fresh_cached_web_verification(admin_client, monkeypatch):
    """A claim already checked within the freshness window shouldn't be re-searched."""
    from datetime import datetime

    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "unsourced"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    cached_row = {
        "claim_text": "the price is 90 lakhs",
        "status": "confirmed",
        "source_url": "https://example.com/cached",
        "source_title": "Cached Source",
        "matched_quote": "cached quote",
        "checked_at": datetime.utcnow().isoformat(),
    }

    with patch("agents.web_verifier.verify_claims_on_web") as mock_verify, \
         patch("agents.web_verifier.generate_correction", return_value="a correction"), \
         patch("db.sqlite_ops.get_web_verifications_for_article", return_value={
             "the price is 90 lakhs": cached_row,
         }), \
         patch("db.sqlite_ops.is_claim_verified", return_value=False):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    data = r.json()
    mock_verify.assert_not_called()
    # kb_status "unsourced" alone still keeps this yellow (unchanged color rule) —
    # what this test actually verifies is that the cached web result was reused.
    assert data["claims"][0]["color"] == "yellow"
    assert data["claims"][0]["web_status"] == "confirmed"
    assert data["claims"][0]["source_url"] == "https://example.com/cached"


def test_review_endpoint_re_verifies_stale_cached_web_verification(admin_client, monkeypatch):
    """A claim last checked beyond the freshness window must be re-searched, not reused."""
    from datetime import datetime, timedelta

    _seed_article_with_claims(monkeypatch, [
        {"claim_text": "the price is 90 lakhs", "status": "unsourced"},
    ], content_md="Body says the price is 90 lakhs for this flat.")

    stale_row = {
        "claim_text": "the price is 90 lakhs",
        "status": "confirmed",
        "source_url": "https://example.com/stale",
        "source_title": "Stale Source",
        "matched_quote": "stale quote",
        "checked_at": (datetime.utcnow() - timedelta(hours=48)).isoformat(),
    }

    with patch("agents.web_verifier.verify_claims_on_web", return_value=[
        {"claim_text": "the price is 90 lakhs", "status": "unclear", "source_url": "", "source_title": "", "matched_quote": ""},
    ]) as mock_verify, \
         patch("db.sqlite_ops.get_web_verifications_for_article", return_value={
             "the price is 90 lakhs": stale_row,
         }), \
         patch("db.sqlite_ops.upsert_web_verification"), \
         patch("db.sqlite_ops.is_claim_verified", return_value=False):
        r = admin_client.post("/api/viewer/articles/fake-id/review")

    assert r.status_code == 200
    mock_verify.assert_called_once_with(["the price is 90 lakhs"], tenant_id="alldoors")


def test_verify_endpoint_rejects_mismatched_claim_key(admin_client):
    r = admin_client.post(
        "/api/viewer/articles/fake-id/claims/wrong-key/verify",
        json={"claim_text": "some claim"},
    )
    assert r.status_code == 400


def test_verify_endpoint_marks_claim_verified(admin_client):
    from db.sqlite_ops import compute_claim_key
    with patch("db.sqlite_ops.mark_claim_verified") as mock_mark:
        key = compute_claim_key("fake-id", "some claim")
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/verify",
            json={"claim_text": "some claim"},
        )
    assert r.status_code == 200
    assert mock_mark.called


def test_correct_endpoint_returns_409_when_matched_text_not_found(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    with patch.object(app_module, "_read_current_article_content", return_value="totally different body text"):
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 409


def test_correct_endpoint_returns_409_when_matched_text_appears_twice(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    body = "The price is 90 lakhs here and again 90 lakhs elsewhere."
    with patch.object(app_module, "_read_current_article_content", return_value=body):
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 409


def test_correct_endpoint_replaces_matched_text_once(admin_client):
    from db.sqlite_ops import compute_claim_key
    import app as app_module
    key = compute_claim_key("fake-id", "some claim")
    body = "The price is 90 lakhs for this flat."
    with patch.object(app_module, "_read_current_article_content", return_value=body), \
         patch.object(app_module, "_write_article_content") as mock_write:
        r = admin_client.post(
            f"/api/viewer/articles/fake-id/claims/{key}/correct",
            json={"claim_text": "some claim", "matched_text": "90 lakhs", "corrected_text": "60 lakhs"},
        )
    assert r.status_code == 200
    assert r.json()["content"] == "The price is 60 lakhs for this flat."
    mock_write.assert_called_once_with("fake-id", "The price is 60 lakhs for this flat.")


def test_save_version_returns_409_when_capped(admin_client):
    import app as app_module
    with patch.object(app_module, "_read_current_article_content", return_value="content"), \
         patch("db.sqlite_ops.save_article_version", return_value={"ok": False, "versions": [{"id": "v1"}] * 4}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions", json={"label": "v5"})
    assert r.status_code == 409
    assert len(r.json()["versions"]) == 4


def test_save_version_succeeds_under_cap(admin_client):
    import app as app_module
    with patch.object(app_module, "_read_current_article_content", return_value="content"), \
         patch("db.sqlite_ops.save_article_version", return_value={"ok": True, "id": "ver-abc"}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions", json={"label": "v1"})
    assert r.status_code == 200
    assert r.json()["id"] == "ver-abc"


def test_restore_version_404_for_wrong_article(admin_client):
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "other-article", "content_md": "x"}):
        r = admin_client.post("/api/viewer/articles/fake-id/versions/ver-abc/restore")
    assert r.status_code == 404


def test_restore_version_writes_content(admin_client):
    import app as app_module
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "fake-id", "content_md": "restored body"}), \
         patch.object(app_module, "_write_article_content") as mock_write:
        r = admin_client.post("/api/viewer/articles/fake-id/versions/ver-abc/restore")
    assert r.status_code == 200
    assert r.json()["content"] == "restored body"
    mock_write.assert_called_once_with("fake-id", "restored body")


def test_version_diff_returns_unified_diff(admin_client):
    import app as app_module
    with patch("db.sqlite_ops.get_article_version",
               return_value={"article_id": "fake-id", "content_md": "line one\nline two\n", "version_label": "v1"}), \
         patch.object(app_module, "_read_current_article_content", return_value="line one\nline TWO\n"):
        r = admin_client.get("/api/viewer/articles/fake-id/versions/ver-abc/diff")
    assert r.status_code == 200
    assert "line TWO" in r.json()["diff"]


def test_delete_version_removes_it(admin_client):
    with patch("db.sqlite_ops.get_article_version", return_value={"article_id": "fake-id"}), \
         patch("db.sqlite_ops.delete_article_version") as mock_delete:
        r = admin_client.delete("/api/viewer/articles/fake-id/versions/ver-abc")
    assert r.status_code == 200
    mock_delete.assert_called_once_with("ver-abc")
