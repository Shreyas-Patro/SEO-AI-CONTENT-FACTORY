import pytest
from fastapi.testclient import TestClient
from app import app
from auth import require_user


def _mock_user():
    return {"username": "test", "role": "admin", "name": "Test"}


app.dependency_overrides[require_user] = _mock_user


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_journey_page_404_on_bad_run(client):
    r = client.get("/runs/nonexistent-run-id/journey")
    assert r.status_code == 404


def test_journey_api_404_on_bad_run(client):
    r = client.get("/api/journey/nonexistent-run-id")
    assert r.status_code == 404


def test_journey_api_shape(client):
    from db.artifacts import list_pipeline_runs
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    r = client.get(f"/api/journey/{run_id}")
    assert r.status_code == 200
    data = r.json()
    assert "run" in data
    assert "articles" in data
    assert "trend" in data
    assert "keyword_groups" in data
    assert "serp" in data
    assert "brief_signals" in data
    assert "keyword_volumes" in data
    assert isinstance(data["articles"], list)
    assert isinstance(data["keyword_groups"], list)
    assert "paa_questions" in data["trend"]
    assert "related_searches" in data["trend"]
    assert "ownership_summary" in data["serp"]
    assert "serp_features_table" in data["serp"]
    assert "raw_results" in data["serp"]


def test_journey_article_brief_404_on_bad_article(client):
    from db.artifacts import list_pipeline_runs
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    r = client.get(f"/api/journey/{run_id}/article/nonexistent-article-id/brief")
    assert r.status_code == 404


def test_journey_article_brief_shape(client):
    from db.artifacts import list_pipeline_runs
    from db.sqlite_ops import db_conn
    runs = list_pipeline_runs(limit=1)
    if not runs:
        pytest.skip("No runs in DB")
    run_id = runs[0]["id"]
    run = runs[0]
    if not run.get("cluster_id"):
        pytest.skip("Run has no cluster_id")
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM articles WHERE cluster_id = ? LIMIT 1",
            (run["cluster_id"],)
        ).fetchone()
    if not row:
        pytest.skip("No articles for this run")
    article_id = row[0]
    r = client.get(f"/api/journey/{run_id}/article/{article_id}/brief")
    assert r.status_code == 200
    data = r.json()
    assert "article" in data
    assert "primary_keyword" in data
    assert "secondary_keywords" in data
    assert "keyword_volumes" in data
    assert "id" in data["article"]
    assert "word_count_target" in data["article"]
    assert "outline" in data["article"]
