from fastapi.testclient import TestClient

from studio.main import app

client = TestClient(app)


def test_liveness_returns_ok() -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_checks_postgres_and_redis() -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_unknown_route_returns_not_found() -> None:
    response = client.get("/not-a-route")

    assert response.status_code == 404
