"""P5 topic planning integration coverage; requires PostgreSQL, Redis, and migration 0005."""

import hashlib
import json
from copy import deepcopy
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from studio.database import engine
from studio.main import app
from studio.topics import ai
from studio.topics.models import (
    GeneratedHeadline,
    GeneratedNodeContent,
    GeneratedSubtopic,
    GeneratedSubtopicBranch,
    GeneratedTopic,
    GeneratedTopicOutline,
    TopicTreeNode,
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
    canonical_tree = [
        TopicTreeNode.model_validate(node).model_dump(mode="json") for node in created["topics"]
    ]
    canonical_json = json.dumps(canonical_tree, ensure_ascii=False, separators=(",", ":"))
    with engine.connect() as connection:
        metadata = connection.execute(
            text(
                """SELECT tree_sha256, model, provider_response_id FROM topic_plan_versions
                   WHERE plan_id = :plan_id AND version = 1"""
            ),
            {"plan_id": created["id"]},
        ).mappings().one()
        generated_audit = connection.execute(
            text(
                """SELECT count(*) FROM audit_events
                   WHERE event_type = 'topics.plan.generated' AND entity_id = :plan_id"""
            ),
            {"plan_id": created["id"]},
        ).scalar_one()
    assert metadata["tree_sha256"] == hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
    assert metadata["model"] == ai.OPENAI_MODEL
    assert metadata["provider_response_id"] == "topic-generation-id"
    assert generated_audit == 1
    first_topic = created["topics"][0]
    first_subtopic = first_topic["children"][0]
    locked_headline = first_subtopic["children"][0]
    editable_headline = first_subtopic["children"][1]

    locked = client.post(
        f"{base}/plans/{created['id']}/nodes/{locked_headline['id']}/lock",
        headers=headers,
        json={"expected_version": 1, "locked": True},
    )
    assert locked.status_code == 200, locked.text
    assert locked.json()["version"] == 2
    changed_tree = locked.json()["topics"]
    malformed_tree = [dict(item) for item in changed_tree]
    malformed_tree[0] = {**malformed_tree[0], "children": []}
    invalid_tree = client.put(
        f"{base}/plans/{created['id']}",
        headers=headers,
        json={"expected_version": 2, "title": created["title"], "brief": created["brief"],
              "topics": malformed_tree},
    )
    assert invalid_tree.status_code == 422

    changed_tree[0]["children"][0]["children"][0]["title"] = "Attempted edit"
    rejected_edit = client.put(
        f"{base}/plans/{created['id']}",
        headers=headers,
        json={"expected_version": 2, "title": created["title"], "brief": created["brief"],
              "topics": changed_tree},
    )
    assert rejected_edit.status_code == 409

    def stale_regeneration_must_not_call_provider(_payload):
        raise AssertionError("stale regeneration must fail before the provider call")

    monkeypatch.setattr(ai, "regenerate_node", stale_regeneration_must_not_call_provider)
    stale_regeneration = client.post(
        f"{base}/plans/{created['id']}/nodes/{editable_headline['id']}/regenerate",
        headers=headers,
        json={"expected_version": 1, "scope": "node"},
    )
    assert stale_regeneration.status_code == 409

    monkeypatch.setattr(
        ai,
        "regenerate_node",
        lambda _payload: (GeneratedNodeContent(title="A revised headline", summary="A focused replacement."),
                          "headline-regeneration-id"),
    )
    regenerated_headline = client.post(
        f"{base}/plans/{created['id']}/nodes/{editable_headline['id']}/regenerate",
        headers=headers,
        json={"expected_version": 2, "scope": "node", "direction": "Make the headline more concrete."},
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
        json={"expected_version": 3, "scope": "subtree", "target_headlines": 2},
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
        json={"expected_version": 3, "scope": "subtree", "target_headlines": 2},
    )
    assert regenerated_branch.status_code == 200, regenerated_branch.text
    assert regenerated_branch.json()["version"] == 4
    replaced_branch = regenerated_branch.json()["topics"][0]["children"][1]
    assert replaced_branch["id"] == other_subtopic["id"]
    assert replaced_branch["title"] == branch.title
    assert all(
        new["id"] not in {old["id"] for old in other_subtopic["children"]}
        for new in replaced_branch["children"]
    )
    assert regenerated_branch.json()["topics"][1] == created["topics"][1]
    with engine.connect() as connection:
        regeneration_metadata = connection.execute(
            text(
                """SELECT operation, target_node_id, scope, model, provider_response_id
                   FROM topic_plan_versions WHERE plan_id = :plan_id AND version = 4"""
            ),
            {"plan_id": created["id"]},
        ).mappings().one()
    assert regeneration_metadata["operation"] == "regenerated"
    assert str(regeneration_metadata["target_node_id"]) == other_subtopic["id"]
    assert regeneration_metadata["scope"] == "subtree"
    assert regeneration_metadata["model"] == ai.OPENAI_MODEL
    assert regeneration_metadata["provider_response_id"] == "branch-regeneration-id"

    lock_topic = client.post(
        f"{base}/plans/{created['id']}/nodes/{first_topic['id']}/lock",
        headers=headers,
        json={"expected_version": 4, "locked": True},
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
        json={"expected_version": 5, "scope": "node"},
    )
    assert rejected_locked_parent.status_code == 409 and provider_calls == 0

    versions = client.get(f"{base}/plans/{created['id']}/versions", headers=headers)
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [5, 4, 3, 2, 1]
    diff = client.get(
        f"{base}/plans/{created['id']}/diff?from_version=1&to_version=4", headers=headers
    )
    assert diff.status_code == 200 and "Updated city mobility" in diff.json()["unified_diff"]
    stale_review = client.post(
        f"{base}/plans/{created['id']}/review",
        headers=headers,
        json={"expected_version": 4, "decision": "approved"},
    )
    assert stale_review.status_code == 409
    approved = client.post(
        f"{base}/plans/{created['id']}/review",
        headers=headers,
        json={"expected_version": 5, "decision": "approved", "comment": "Outline ready for the next step."},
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


def test_topic_edits_preserve_history_validate_tree_and_reject_stale_writes(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics"
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (_outline(), "topic-generation-id"))
    created = client.post(
        f"{base}/plans",
        headers=headers,
        json={"brief": "Explain how urban form changes daily life and access.", "target_topics": 3,
              "target_subtopics": 2, "target_headlines": 2},
    )
    assert created.status_code == 201, created.text
    original = created.json()
    edited_tree = deepcopy(original["topics"])
    edited_tree[0]["title"] = "Urban form and everyday opportunity"
    saved = client.put(
        f"{base}/plans/{original['id']}",
        headers=headers,
        json={"expected_version": 1, "title": original["title"], "brief": original["brief"],
              "topics": edited_tree},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 2
    assert saved.json()["topics"][0]["id"] == original["topics"][0]["id"]
    assert saved.json()["topics"][0]["title"] == "Urban form and everyday opportunity"

    old_version = client.get(f"{base}/plans/{original['id']}/versions/1", headers=headers)
    assert old_version.status_code == 200
    assert old_version.json()["topics"][0]["title"] == original["topics"][0]["title"]
    stale = client.put(
        f"{base}/plans/{original['id']}",
        headers=headers,
        json={"expected_version": 1, "title": original["title"], "brief": original["brief"],
              "topics": original["topics"]},
    )
    assert stale.status_code == 409

    too_shallow = saved.json()["topics"]
    too_shallow[0]["children"] = too_shallow[0]["children"][:1]
    invalid = client.put(
        f"{base}/plans/{original['id']}",
        headers=headers,
        json={"expected_version": 2, "title": saved.json()["title"], "brief": saved.json()["brief"],
              "topics": too_shallow},
    )
    assert invalid.status_code == 422

    duplicated_ids = deepcopy(saved.json()["topics"])
    duplicated_ids[1]["id"] = duplicated_ids[0]["id"]
    duplicate = client.put(
        f"{base}/plans/{original['id']}",
        headers=headers,
        json={"expected_version": 2, "title": saved.json()["title"], "brief": saved.json()["brief"],
              "topics": duplicated_ids},
    )
    assert duplicate.status_code == 422

    oversized_tree = [
        {
            "id": str(uuid4()),
            "kind": "topic",
            "title": f"Topic {topic}",
            "summary": "Topic description.",
            "locked": False,
            "children": [
                {
                    "id": str(uuid4()),
                    "kind": "subtopic",
                    "title": f"Subtopic {topic}-{subtopic}",
                    "summary": "Subtopic description.",
                    "locked": False,
                    "children": [
                        {
                            "id": str(uuid4()),
                            "kind": "headline",
                            "title": f"Headline {topic}-{subtopic}-{headline}",
                            "summary": "Headline description.",
                            "locked": False,
                            "children": [],
                        }
                        for headline in range(1, 9)
                    ],
                }
                for subtopic in range(1, 9)
            ],
        }
        for topic in range(1, 9)
    ]
    oversized = client.put(
        f"{base}/plans/{original['id']}",
        headers=headers,
        json={"expected_version": 2, "title": saved.json()["title"], "brief": saved.json()["brief"],
              "topics": oversized_tree},
    )
    assert oversized.status_code == 422
    diff = client.get(f"{base}/plans/{original['id']}/diff?from_version=1&to_version=2", headers=headers)
    assert diff.status_code == 200 and "Urban form and everyday opportunity" in diff.json()["unified_diff"]


def test_topic_generation_counts_and_inflight_regeneration_conflicts(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics"
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (_outline(), "topic-generation-id"))
    mismatch = client.post(
        f"{base}/plans",
        headers=headers,
        json={"brief": "Explain how urban form changes daily life and access.", "target_topics": 4,
              "target_subtopics": 2, "target_headlines": 2},
    )
    assert mismatch.status_code == 502
    assert client.get(f"{base}/plans", headers=headers).json() == []

    created = client.post(
        f"{base}/plans",
        headers=headers,
        json={"brief": "Explain how urban form changes daily life and access.", "target_topics": 3,
              "target_subtopics": 2, "target_headlines": 2},
    )
    assert created.status_code == 201, created.text
    plan = created.json()
    target = plan["topics"][0]
    calls = 0

    def provider_that_races_an_edit(_payload):
        nonlocal calls
        calls += 1
        changed_tree = plan["topics"]
        changed_tree[0]["title"] = "Updated while generation was running"
        concurrent_edit = client.put(
            f"{base}/plans/{plan['id']}",
            headers=headers,
            json={"expected_version": 1, "title": plan["title"], "brief": plan["brief"],
                  "topics": changed_tree},
        )
        assert concurrent_edit.status_code == 200, concurrent_edit.text
        return GeneratedNodeContent(title="Generated from stale version", summary="Should not be saved."), "late-response"

    monkeypatch.setattr(ai, "regenerate_node", provider_that_races_an_edit)
    conflicted = client.post(
        f"{base}/plans/{plan['id']}/nodes/{target['id']}/regenerate",
        headers=headers,
        json={"expected_version": 1, "scope": "node"},
    )
    assert calls == 1
    assert conflicted.status_code == 409
    current = client.get(f"{base}/plans/{plan['id']}", headers=headers)
    assert current.json()["version"] == 2
    assert current.json()["topics"][0]["title"] == "Updated while generation was running"
    versions = client.get(f"{base}/plans/{plan['id']}/versions", headers=headers)
    assert [item["version"] for item in versions.json()] == [2, 1]


def test_topic_reviews_permissions_and_project_scope(monkeypatch) -> None:
    owner_headers, workspace_id, project_id = _project()
    viewer_registration = client.post(
        "/api/v1/auth/register",
        json={"email": f"topic-viewer-{uuid4()}@example.com", "password": "a-secure-test-password",
              "display_name": "Outline Viewer"},
    )
    assert viewer_registration.status_code == 201, viewer_registration.text
    viewer = viewer_registration.json()
    viewer_headers = {"Authorization": f"Bearer {viewer['access_token']}"}
    member = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner_headers,
        json={"email": viewer["user"]["email"], "role": "viewer"},
    )
    assert member.status_code == 201, member.text
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics"
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (_outline(), "topic-generation-id"))
    created = client.post(
        f"{base}/plans",
        headers=owner_headers,
        json={"brief": "Explain how urban form changes daily life and access.", "target_topics": 3,
              "target_subtopics": 2, "target_headlines": 2},
    )
    assert created.status_code == 201, created.text
    plan_id = created.json()["id"]
    assert client.get(f"{base}/plans/{plan_id}", headers=viewer_headers).status_code == 200

    provider_calls = 0

    def provider_must_not_run(_payload):
        nonlocal provider_calls
        provider_calls += 1
        raise AssertionError("viewer generation should be denied before provider use")

    monkeypatch.setattr(ai, "generate_outline", provider_must_not_run)
    denied_generation = client.post(
        f"{base}/plans",
        headers=viewer_headers,
        json={"brief": "Explain how urban form changes daily life and access."},
    )
    assert denied_generation.status_code == 403 and provider_calls == 0
    denied_review = client.post(
        f"{base}/plans/{plan_id}/review",
        headers=viewer_headers,
        json={"expected_version": 1, "decision": "rejected"},
    )
    assert denied_review.status_code == 403

    rejected = client.post(
        f"{base}/plans/{plan_id}/review",
        headers=owner_headers,
        json={"expected_version": 1, "decision": "rejected", "comment": "Narrow the scope."},
    )
    assert rejected.status_code == 200 and rejected.json()["review_decision"] == "rejected"
    duplicate_review = client.post(
        f"{base}/plans/{plan_id}/review",
        headers=owner_headers,
        json={"expected_version": 1, "decision": "approved"},
    )
    assert duplicate_review.status_code == 409

    _, _, other_project_id = _project()
    cross_project = client.get(
        f"/api/v1/workspaces/{workspace_id}/projects/{other_project_id}/topics/plans",
        headers=owner_headers,
    )
    assert cross_project.status_code == 404
