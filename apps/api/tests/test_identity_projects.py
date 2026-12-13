"""P2 integration coverage; requires the configured PostgreSQL and Redis services."""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from studio.database import engine
from studio.main import app
from studio.security import token_digest

client = TestClient(app)


def register(email: str) -> dict[str, object]:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "a-secure-test-password", "display_name": "Test Writer"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def bearer(session: dict[str, object]) -> dict[str, str]:
    return {"Authorization": f"Bearer {session['access_token']}"}


def test_registration_login_logout_and_session_token_storage() -> None:
    email = f"writer-{uuid4()}@example.com"
    created = register(email.upper())
    headers = bearer(created)

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == email
    assert client.get("/api/v1/workspaces", headers=headers).json()[0]["role"] == "owner"
    assert client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "a-secure-test-password",
        "display_name": "Duplicate",
    }).status_code == 409

    with engine.connect() as connection:
        persisted = connection.execute(
            text(
                """SELECT s.token_sha256, u.password_hash
                   FROM user_sessions AS s JOIN users AS u ON u.id = s.user_id
                   WHERE s.user_id = :user_id"""
            ),
            {"user_id": created["user"]["id"]},
        ).mappings().one()
    assert persisted["token_sha256"] == token_digest(str(created["access_token"]))
    assert persisted["token_sha256"] != created["access_token"]
    assert persisted["password_hash"].startswith("$argon2id$")

    logged_in = client.post(
        "/api/v1/auth/login",
        json={"email": email.upper(), "password": "a-secure-test-password"},
    )
    assert logged_in.status_code == 200
    rejected = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "incorrect-password"},
    )
    assert rejected.status_code == 401
    assert client.post("/api/v1/auth/logout", headers=bearer(logged_in.json())).status_code == 204
    assert client.get("/api/v1/auth/me", headers=bearer(logged_in.json())).status_code == 401


def test_workspace_roles_project_lifecycle_and_audit() -> None:
    owner = register(f"owner-{uuid4()}@example.com")
    owner_headers = bearer(owner)
    workspace_id = owner["default_workspace_id"]
    outsider = register(f"outsider-{uuid4()}@example.com")

    project_response = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=owner_headers,
        json={"name": "A Book", "genre": "fiction", "language": "en"},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    assert project["manuscript_id"]
    assert client.get(
        f"/api/v1/workspaces/{workspace_id}/projects/{project['id']}",
        headers=bearer(outsider),
    ).status_code == 404

    viewer_email = f"viewer-{uuid4()}@example.com"
    viewer = register(viewer_email)
    added = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner_headers,
        json={"email": viewer_email, "role": "viewer"},
    )
    assert added.status_code == 201
    viewer_headers = bearer(viewer)
    assert client.get(
        f"/api/v1/workspaces/{workspace_id}/projects", headers=viewer_headers
    ).status_code == 200
    assert client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=viewer_headers,
        json={"name": "Should Not Work"},
    ).status_code == 403
    assert client.get(
        f"/api/v1/workspaces/{workspace_id}/audit", headers=viewer_headers
    ).status_code == 403

    updated = client.patch(
        f"/api/v1/workspaces/{workspace_id}/projects/{project['id']}",
        headers=owner_headers,
        json={"name": "Renamed Book", "description": None},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Renamed Book"
    assert updated.json()["description"] is None
    assert client.patch(
        f"/api/v1/workspaces/{workspace_id}/projects/{project['id']}",
        headers=owner_headers,
        json={"name": None},
    ).status_code == 422

    assert client.get(
        f"/api/v1/workspaces/{workspace_id}/audit", headers=owner_headers
    ).status_code == 200
    assert client.delete(
        f"/api/v1/workspaces/{workspace_id}/projects/{project['id']}", headers=owner_headers
    ).status_code == 204
    assert client.get(
        f"/api/v1/workspaces/{workspace_id}/projects/{project['id']}", headers=owner_headers
    ).status_code == 404
