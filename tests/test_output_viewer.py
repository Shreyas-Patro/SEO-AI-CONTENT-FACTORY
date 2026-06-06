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


def test_output_viewer_page_loads(client):
    r = client.get("/output-viewer")
    assert r.status_code == 200
    assert "Output Viewer" in r.text
    assert "Admin" in r.text  # admin nav should render for admin user


def test_viewer_runs_returns_list(client):
    r = client.get("/api/viewer/runs")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    if not data:
        pytest.skip("No pipeline runs in DB")
    run = data[0]
    assert "run_id" in run
    assert "created_at" in run
    assert "topic" in run
    assert "article_count" in run
    assert "cluster_id" in run


def test_viewer_articles_for_run(client):
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    run_id = runs[0]["run_id"]
    r = client.get(f"/api/viewer/runs/{run_id}/articles")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    if data:
        a = data[0]
        assert "article_id" in a
        assert "slug" in a
        assert "title" in a
        assert "filename" in a
        assert "article_type" in a
        assert "word_count" in a


def test_viewer_articles_unknown_run_returns_empty(client):
    r = client.get("/api/viewer/runs/nonexistent-run-xyz/articles")
    assert r.status_code == 200
    assert r.json() == []


def test_viewer_article_content(client):
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    articles = client.get(f"/api/viewer/runs/{runs[0]['run_id']}/articles").json()
    if not articles:
        pytest.skip("No articles for first run")
    r = client.get(f"/api/viewer/articles/{articles[0]['article_id']}")
    assert r.status_code == 200
    data = r.json()
    assert "content" in data
    assert "slug" in data
    assert "article_id" in data
    assert "file_path" in data
    assert "meta_title" in data
    assert "meta_description" in data
    assert "article_type" in data
    assert "word_count" in data
    assert "injection_count" in data
    assert isinstance(data["content"], str)


def test_viewer_article_not_found(client):
    r = client.get("/api/viewer/articles/nonexistent-article-xyz")
    assert r.status_code == 404


def test_viewer_save_not_found(client):
    r = client.post(
        "/api/viewer/articles/nonexistent-article-xyz/save",
        json={"content": "# Test"},
    )
    assert r.status_code == 404


def test_viewer_save_returns_200_or_409(client):
    """200 if article has an injected file; 409 if no file path exists yet."""
    runs = client.get("/api/viewer/runs").json()
    if not runs:
        pytest.skip("No pipeline runs in DB")
    articles = client.get(f"/api/viewer/runs/{runs[0]['run_id']}/articles").json()
    if not articles:
        pytest.skip("No articles")
    r = client.post(
        f"/api/viewer/articles/{articles[0]['article_id']}/save",
        json={"content": "# Test save content"},
    )
    assert r.status_code in (200, 409)
    if r.status_code == 200:
        assert r.json()["success"] is True
        assert "file_path" in r.json()
