from fastapi.testclient import TestClient

from src.api import create_app


def test_user_endpoint_requires_authentication():
    client = TestClient(create_app())
    assert client.get("/users/u-1").status_code == 401
    response = client.get(
        "/users/u-1",
        headers={"Authorization": "Bearer demo-token"},
    )
    assert response.status_code == 200
    assert response.json() == {"id": "u-1", "name": "Demo User"}


def test_user_endpoint_returns_not_found_for_unknown_user():
    client = TestClient(create_app())
    response = client.get(
        "/users/missing",
        headers={"Authorization": "Bearer demo-token"},
    )
    assert response.status_code == 404
