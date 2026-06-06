import pytest
from fastapi.testclient import TestClient
from app import app
from auth import require_user


def _mock_user():
    class U:
        username = "test"
        role = "admin"
        name = "Test"
    return U()


app.dependency_overrides[require_user] = _mock_user


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_output_viewer_page_loads(client):
    r = client.get("/output-viewer")
    assert r.status_code == 200
    assert "Output Viewer" in r.text
