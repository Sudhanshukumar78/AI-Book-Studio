from fastapi.testclient import TestClient

from studio.main import app

client = TestClient(app)


def test_schema_endpoint_publishes_versioned_contract() -> None:
    response = client.get("/api/v1/manuscripts/schema")

    assert response.status_code == 200
    schema = response.json()
    assert schema["title"] == "BookManifest"
    assert "nodes" in schema["properties"]
    assert "schema_version" in schema["properties"]


def test_validate_endpoint_round_trips_canonical_manifest() -> None:
    request = {
        "title": "Contract Test",
        "nodes": [
            {
                "kind": "chapter",
                "order_index": 0,
                "payload": {"title": "Start"},
            }
        ],
    }
    response = client.post("/api/v1/manuscripts/validate", json=request)

    assert response.status_code == 200
    result = response.json()
    assert result["valid"] is True
    assert result["schema_version"] == "1.0.0"
    assert result["manuscript"]["nodes"][0]["kind"] == "chapter"


def test_validate_endpoint_rejects_broken_hierarchy() -> None:
    response = client.post(
        "/api/v1/manuscripts/validate",
        json={
            "title": "Broken",
            "nodes": [
                {
                    "kind": "paragraph",
                    "order_index": 0,
                    "payload": {"text": "No chapter parent"},
                }
            ],
        },
    )

    assert response.status_code == 422
