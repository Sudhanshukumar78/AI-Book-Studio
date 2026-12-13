"""P5 topic planning integration coverage; requires PostgreSQL, Redis, and migration 0005."""

from uuid import uuid4

from fastapi.testclient import TestClient

from studio.main import app
from studio.topics import ai
from studio.topics.models import (
    GeneratedHeadline,
    GeneratedNodeContent,
    GeneratedSubtopic,
    GeneratedSubtopicBranch,
    GeneratedTopic,
    GeneratedTopicOutline,
)

client = TestClient(app)


def _project() -> tuple[dict[str, str], str, str]:
    registered = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"topics-{uuid4()}@example.com",
            "password": "a-secure-test-password",
            "display_name": "Outline Writer",
        },
    )
    assert registered.status_code == 201, registered.text
    session = registered.json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    workspace_id = session["default_workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=headers,
        json={"name": "The Shape of Cities", "genre": "nonfiction", "language": "en"},
    )
    assert project.status_code == 201, project.text
    return headers, workspace_id, project.json()["id"]


def _headline(topic: int, subtopic: int, number: int) -> GeneratedHeadline:
    return GeneratedHeadline(
        title=f"Topic {topic}, subtopic {subtopic}, headline {number}",
        summary=f"A distinct useful idea numbered {number}.",
    )


def _outline() -> GeneratedTopicOutline:
    return GeneratedTopicOutline(
        title="The Shape of Cities",
        topics=[
            GeneratedTopic(
                title=f"Topic {topic}",
                summary=f"Topic summary {topic}.",
                subtopics=[
                    GeneratedSubtopic(
                        title=f"Subtopic {topic}-{subtopic}",
                        summary=f"Subtopic summary {topic}-{subtopic}.",
                        headlines=[_headline(topic, subtopic, item) for item in (1, 2)],
                    )
                    for subtopic in (1, 2)
                ],
            )
            for topic in (1, 2, 3)
        ],
    )


def test_topic_tree_versions_locking_scoped_regeneration_and_review(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics"
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (_outline(), "topic-generation-id"))
    created_response = client.post(
        f"{base}/plans",
        headers=headers,
        json={"brief": "Explain how urban form changes daily life and access.", "target_topics": 3,
              "target_subtopics": 2, "target_headlines": 2},
    )
    assert created_response.status_code == 201, created_response.text
    created = created_response.json()
    assert created["version"] == 1
    assert len(created["topics"]) == 3
    first_topic = created["topics"][0]
    first_subtopic = first_topic["children"][0]
    locked_headline = first_subtopic["children"][0]
    editable_headline = first_subtopic["children"][1]

    locked = client.post(
        f"{base}/plans/{created['id']}/nodes/{locked_headline['id']}/lock",
        headers=headers,
        json={"locked": True},
    )
    assert locked.status_code == 200, locked.text
    assert locked.json()["version"] == 2
    changed_tree = locked.json()["topics"]
    changed_tree[0]["children"][0]["children"][0]["title"] = "Attempted edit"
    rejected_edit = client.put(
        f"{base}/plans/{created['id']}",
        headers=headers,
        json={"title": created["title"], "brief": created["brief"], "topics": changed_tree},
    )
    assert rejected_edit.status_code == 409

    monkeypatch.setattr(
        ai,
        "regenerate_node",
        lambda _payload: (GeneratedNodeContent(title="A revised headline", summary="A focused replacement."),
                          "headline-regeneration-id"),
    )
    regenerated_headline = client.post(
        f"{base}/plans/{created['id']}/nodes/{editable_headline['id']}/regenerate",
        headers=headers,
        json={"scope": "node", "direction": "Make the headline more concrete."},
    )
    assert regenerated_headline.status_code == 200, regenerated_headline.text
    assert regenerated_headline.json()["version"] == 3
    sibling = regenerated_headline.json()["topics"][0]["children"][0]["children"][0]
    assert sibling["title"] == locked_headline["title"] and sibling["locked"] is True
    revised = regenerated_headline.json()["topics"][0]["children"][0]["children"][1]
    assert revised["title"] == "A revised headline"

    rejected_locked_branch = client.post(
        f"{base}/plans/{created['id']}/nodes/{first_subtopic['id']}/regenerate",
        headers=headers,
        json={"scope": "subtree", "target_headlines": 2},
    )
    assert rejected_locked_branch.status_code == 409

    other_subtopic = created["topics"][0]["children"][1]
    branch = GeneratedSubtopicBranch(
        title="Updated city mobility",
        summary="A reworked branch focused on movement.",
        headlines=[
            GeneratedHeadline(title="Walking networks", summary="How connected streets support walking."),
            GeneratedHeadline(title="Transit access", summary="How transit reach changes opportunity."),
        ],
    )
    monkeypatch.setattr(ai, "regenerate_node", lambda _payload: (branch, "branch-regeneration-id"))
    regenerated_branch = client.post(
        f"{base}/plans/{created['id']}/nodes/{other_subtopic['id']}/regenerate",
        headers=headers,
        json={"scope": "subtree", "target_headlines": 2},
    )
    assert regenerated_branch.status_code == 200, regenerated_branch.text
    assert regenerated_branch.json()["version"] == 4
    assert regenerated_branch.json()["topics"][0]["children"][1]["title"] == branch.title
    assert regenerated_branch.json()["topics"][1] == created["topics"][1]

    lock_topic = client.post(
        f"{base}/plans/{created['id']}/nodes/{first_topic['id']}/lock",
        headers=headers,
        json={"locked": True},
    )
    assert lock_topic.status_code == 200 and lock_topic.json()["version"] == 5
    provider_calls = 0

    def fail_if_called(_payload):
        nonlocal provider_calls
        provider_calls += 1
        raise AssertionError("locked branches must be rejected before the provider call")

    monkeypatch.setattr(ai, "regenerate_node", fail_if_called)
    rejected_locked_parent = client.post(
        f"{base}/plans/{created['id']}/nodes/{other_subtopic['id']}/regenerate",
        headers=headers,
        json={"scope": "node"},
    )
    assert rejected_locked_parent.status_code == 409 and provider_calls == 0

    versions = client.get(f"{base}/plans/{created['id']}/versions", headers=headers)
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [5, 4, 3, 2, 1]
    diff = client.get(
        f"{base}/plans/{created['id']}/diff?from_version=1&to_version=4", headers=headers
    )
    assert diff.status_code == 200 and "Updated city mobility" in diff.json()["unified_diff"]
    approved = client.post(
        f"{base}/plans/{created['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Outline ready for the next step."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["review_decision"] == "approved"


def test_topic_generation_requires_provider_configuration(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "")
    response = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics/plans",
        headers=headers,
        json={"brief": "Explain how urban form changes daily life and access."},
    )
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]
