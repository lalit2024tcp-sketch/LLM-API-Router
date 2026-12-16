import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.parametrize("path", ["/health"])
def test_health(path: str) -> None:
    with TestClient(app) as client:
        response = client.get(path)
    assert response.status_code == 200


def test_completion_returns_controlled_501() -> None:
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json={"model":"alias","messages":[{"role":"user","content":"Hi"}]})
        invalid = client.post("/v1/chat/completions", json={"model":"alias","messages":[],"stream":False})
    assert response.status_code == 501
    assert "not implemented" in response.json()["detail"].lower()
    assert invalid.status_code == 422
