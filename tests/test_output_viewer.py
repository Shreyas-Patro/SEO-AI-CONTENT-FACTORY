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
