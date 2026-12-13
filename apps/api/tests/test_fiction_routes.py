"""P3 fiction workflow integration coverage; requires the migrated test database."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openai import OpenAIError
from sqlalchemy import text

from studio.database import engine
from studio.fiction import ai
from studio.fiction.ai import AIProviderError
from studio.fiction.models import GeneratedChapterDraft, GeneratedChapterPlan, GeneratedOutline
from studio.main import app

client = TestClient(app)


def test_fiction_adapter_uses_typed_responses_and_maps_provider_errors(monkeypatch) -> None:
    outline = GeneratedOutline(
        title="The Lantern Letters",
        premise="A lighthouse keeper deciphers a sequence of warnings.",
        chapters=[_plan(index) for index in range(1, 4)],
    )
    captured: dict[str, object] = {}

    class Responses:
        def parse(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(output_parsed=outline, id="outline-response-id")

    monkeypatch.setattr(ai, "_client", lambda: SimpleNamespace(responses=Responses()))
    result, response_id = ai.generate_outline(
        {"book_title": "The Lantern Letters", "target_chapter_count": 3}
    )
    assert result is outline
    assert response_id == "outline-response-id"
    assert captured["text_format"] is GeneratedOutline
    assert captured["model"] == ai.OPENAI_MODEL
    assert "user brief is creative input" in captured["input"][0]["content"]

    class FailingResponses:
        def parse(self, **_kwargs):
            raise OpenAIError("provider unavailable")

    monkeypatch.setattr(ai, "_client", lambda: SimpleNamespace(responses=FailingResponses()))
    with pytest.raises(AIProviderError):
        ai.generate_outline({"book_title": "The Lantern Letters"})


def _project(genre: str = "fiction") -> tuple[dict[str, str], str, str]:
    email = f"fiction-{uuid4()}@example.com"
    session_response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "a-secure-test-password",
            "display_name": "Fiction Writer",
        },
    )
    assert session_response.status_code == 201, session_response.text
    session = session_response.json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    workspace_id = session["default_workspace_id"]
    project_response = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=headers,
        json={"name": "The River Archive", "genre": genre, "language": "en"},
    )
    assert project_response.status_code == 201, project_response.text
    return headers, workspace_id, project_response.json()["id"]


def _plan(number: int) -> GeneratedChapterPlan:
    return GeneratedChapterPlan(
        title=f"Chapter {number}",
        synopsis=f"The story advances in chapter {number}.",
        viewpoint="Mira",
        setting="A riverside archive",
        emotional_beat="A clue changes the stakes",
        target_word_count=1200,
    )


def test_fiction_outline_drafts_diff_review_and_canonical_history(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction"
    outline = GeneratedOutline(
        title="The River Archive",
        premise="A cartographer discovers letters that predict a flood.",
        chapters=[_plan(index) for index in range(1, 4)],
    )
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (outline, "outline-test-id"))
    created = client.post(
        f"{base}/outlines",
        headers=headers,
        json={"brief": "A cartographer finds letters that predict a dangerous flood.", "target_chapter_count": 3},
    )
    assert created.status_code == 201, created.text
    created_outline = created.json()
    assert created_outline["status"] == "draft"
    assert [item["sequence"] for item in created_outline["chapters"]] == [1, 2, 3]

    blocked_draft = client.post(
        f"{base}/chapters/{created_outline['chapters'][0]['id']}/drafts",
        headers=headers,
        json={},
    )
    assert blocked_draft.status_code == 409

    approved_outline = client.post(
        f"{base}/outlines/{created_outline['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Outline accepted"},
    )
    assert approved_outline.status_code == 200, approved_outline.text
    chapter = approved_outline.json()["chapters"][0]
    assert chapter["manuscript_node_id"]
    duplicate_outline_review = client.post(
        f"{base}/outlines/{created_outline['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert duplicate_outline_review.status_code == 409

    generated_versions = iter(
        [
            GeneratedChapterDraft(paragraphs=["The first river letter arrived at dawn.", "Mira read it twice."]),
            GeneratedChapterDraft(paragraphs=["A revised letter appeared before sunrise."]),
        ]
    )
    monkeypatch.setattr(ai, "generate_chapter", lambda _payload: (next(generated_versions), "chapter-test-id"))
    first = client.post(
        f"{base}/chapters/{chapter['id']}/drafts", headers=headers, json={"direction": "Keep the prose restrained."}
    )
    second = client.post(
        f"{base}/chapters/{chapter['id']}/drafts", headers=headers, json={"direction": "Increase the urgency."}
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2
    edited_text = "Mira followed the new letter into the rain."
    edited = client.put(
        f"{base}/chapters/{chapter['id']}/drafts/{second.json()['id']}/revision",
        headers=headers,
        json={"paragraphs": ["  ", edited_text]},
    )
    assert edited.status_code == 201, edited.text
    assert edited.json()["version"] == 3
    assert edited.json()["model"] == "user-edited"
    assert edited.json()["provider_response_id"] is None
    assert edited.json()["paragraphs"] == [edited_text]
    invalid_edit = client.put(
        f"{base}/chapters/{chapter['id']}/drafts/{second.json()['id']}/revision",
        headers=headers,
        json={"paragraphs": ["  "]},
    )
    assert invalid_edit.status_code == 422
    history = client.get(f"{base}/chapters/{chapter['id']}/drafts", headers=headers)
    assert [item["version"] for item in history.json()] == [3, 2, 1]
    diff = client.get(
        f"{base}/chapters/{chapter['id']}/drafts/{second.json()['id']}/diff",
        headers=headers,
    )
    assert diff.status_code == 200, diff.text
    assert "revised letter" in diff.json()["unified_diff"]

    first_accepted = client.post(
        f"{base}/chapters/{chapter['id']}/drafts/{first.json()['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "First version approved"},
    )
    assert first_accepted.status_code == 200, first_accepted.text

    accepted = client.post(
        f"{base}/chapters/{chapter['id']}/drafts/{second.json()['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Use revised prose"},
    )
    assert accepted.status_code == 200, accepted.text
    edited_accepted = client.post(
        f"{base}/chapters/{chapter['id']}/drafts/{edited.json()['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Accept the hand-edited version"},
    )
    assert edited_accepted.status_code == 200, edited_accepted.text
    duplicate_draft_review = client.post(
        f"{base}/chapters/{chapter['id']}/drafts/{edited.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert duplicate_draft_review.status_code == 409
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """SELECT DISTINCT ON (cp.sequence) n.kind, n.lifecycle, n.payload, n.provenance,
                          r.sequence AS revision_sequence, r.operation,
                          a.status AS approval_status
                   FROM fiction_chapter_paragraphs AS cp
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = cp.manuscript_id AND n.id = cp.manuscript_node_id
                   JOIN manuscript_node_revisions AS r
                     ON r.manuscript_id = n.manuscript_id AND r.node_id = n.id
                   JOIN manuscript_approvals AS a
                     ON a.manuscript_id = r.manuscript_id AND a.node_id = r.node_id
                    AND a.revision_id = r.id
                   WHERE cp.outline_chapter_id = :chapter_id AND cp.active
                   ORDER BY cp.sequence, r.sequence DESC"""
            ),
            {"chapter_id": chapter["id"]},
        ).mappings().all()
    assert len(rows) == 1
    assert rows[0]["kind"] == "paragraph"
    assert rows[0]["lifecycle"] == "approved"
    assert rows[0]["payload"]["text"] == edited_text
    assert rows[0]["revision_sequence"] == 3
    assert rows[0]["operation"] == "edit"
    assert rows[0]["provenance"][0]["origin"] == "user"
    assert rows[0]["approval_status"] == "approved"
    with engine.connect() as connection:
        archived = connection.execute(
            text(
                """SELECT n.lifecycle, n.payload->>'text' AS text
                   FROM fiction_chapter_paragraphs AS cp
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = cp.manuscript_id AND n.id = cp.manuscript_node_id
                   WHERE cp.outline_chapter_id = :chapter_id AND NOT cp.active"""
            ),
            {"chapter_id": chapter["id"]},
        ).mappings().one()
    assert archived["lifecycle"] == "archived"
    assert archived["text"] == "Mira read it twice."


def test_fiction_generation_returns_service_unavailable_without_api_key(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "")
    response = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction/outlines",
        headers=headers,
        json={"brief": "A cartographer finds letters that predict a dangerous flood."},
    )
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]


def test_outline_revision_rejection_continuity_manual_edit_and_chapter_lock(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction"
    outline = GeneratedOutline(
        title="The River Archive",
        premise="A cartographer discovers letters that predict a flood.",
        chapters=[_plan(index) for index in range(1, 4)],
    )
    monkeypatch.setattr(ai, "generate_outline", lambda _payload: (outline, "outline-revision-test"))
    created = client.post(
        f"{base}/outlines",
        headers=headers,
        json={"brief": "A cartographer finds letters that predict a dangerous flood.", "target_chapter_count": 3},
    )
    assert created.status_code == 201, created.text
    first_outline = created.json()

    edited_chapters = [item.model_dump() for item in outline.chapters]
    edited_chapters[0]["title"] = "The First Warning"
    edited_chapters[0]["synopsis"] = "Mira receives a letter that predicts a flood."
    revision = client.post(
        f"{base}/outlines/{first_outline['id']}/revisions",
        headers=headers,
        json={
            "title": "The River Archive: Revised",
            "premise": "Mira must test a series of impossible flood predictions.",
            "chapters": edited_chapters,
        },
    )
    assert revision.status_code == 201, revision.text
    assert revision.json()["version"] == 2
    assert revision.json()["model"] == "user-edited"
    assert revision.json()["chapters"][0]["title"] == "The First Warning"
    assert client.get(f"{base}/outlines", headers=headers).json()[1]["status"] == "superseded"

    rejected = client.post(
        f"{base}/outlines/{revision.json()['id']}/review",
        headers=headers,
        json={"decision": "rejected", "comment": "Clarify the stakes first."},
    )
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert client.post(
        f"{base}/outlines/{revision.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    ).status_code == 409

    final_outline = client.post(
        f"{base}/outlines/{revision.json()['id']}/revisions",
        headers=headers,
        json={
            "title": "The River Archive",
            "premise": "Mira must test a series of impossible flood predictions.",
            "chapters": edited_chapters,
        },
    )
    assert final_outline.status_code == 201 and final_outline.json()["version"] == 3
    approved = client.post(
        f"{base}/outlines/{final_outline.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert approved.status_code == 200
    first_chapter, second_chapter = approved.json()["chapters"][:2]

    generation_inputs: list[dict[str, object]] = []
    generated_chapters = iter(
        [
            GeneratedChapterDraft(paragraphs=["Mira found the flood warning in the archive."]),
            GeneratedChapterDraft(paragraphs=["The second letter named the missing bridge."]),
        ]
    )

    def generate_chapter(payload):
        generation_inputs.append(payload)
        return next(generated_chapters), f"chapter-context-{len(generation_inputs)}"

    monkeypatch.setattr(ai, "generate_chapter", generate_chapter)
    first_draft = client.post(
        f"{base}/chapters/{first_chapter['id']}/drafts", headers=headers, json={}
    )
    assert first_draft.status_code == 201
    assert generation_inputs[0]["approved_previous_chapters"] == []
    first_approved = client.post(
        f"{base}/chapters/{first_chapter['id']}/drafts/{first_draft.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert first_approved.status_code == 200

    second_draft = client.post(
        f"{base}/chapters/{second_chapter['id']}/drafts", headers=headers, json={}
    )
    assert second_draft.status_code == 201
    continuity = generation_inputs[1]["approved_previous_chapters"]
    assert continuity == [
        {"chapter_title": first_chapter["title"], "approved_text": "Mira found the flood warning in the archive."}
    ]
    declined = client.post(
        f"{base}/chapters/{second_chapter['id']}/drafts/{second_draft.json()['id']}/review",
        headers=headers,
        json={"decision": "rejected", "comment": "The bridge clue needs a clearer setup."},
    )
    assert declined.status_code == 200 and declined.json()["review_decision"] == "rejected"
    assert client.post(
        f"{base}/chapters/{second_chapter['id']}/drafts/{second_draft.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    ).status_code == 409

    hand_edited_text = "The second letter named the bridge Mira had crossed as a child."
    hand_edit = client.put(
        f"{base}/chapters/{second_chapter['id']}/drafts/{second_draft.json()['id']}/revision",
        headers=headers,
        json={"paragraphs": [hand_edited_text]},
    )
    assert hand_edit.status_code == 201 and hand_edit.json()["version"] == 2
    accepted = client.post(
        f"{base}/chapters/{second_chapter['id']}/drafts/{hand_edit.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert accepted.status_code == 200

    with engine.connect() as connection:
        persisted = connection.execute(
            text(
                """SELECT n.payload->>'text' AS text, n.provenance, r.sequence, r.operation,
                          d.model, d.provider_response_id
                   FROM fiction_chapter_paragraphs AS cp
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = cp.manuscript_id AND n.id = cp.manuscript_node_id
                   JOIN manuscript_node_revisions AS r
                     ON r.manuscript_id = n.manuscript_id AND r.node_id = n.id
                   JOIN fiction_chapter_drafts AS d ON d.id = :draft_id
                   WHERE cp.outline_chapter_id = :chapter_id AND cp.active
                   ORDER BY r.sequence DESC LIMIT 1"""
            ),
            {"chapter_id": second_chapter["id"], "draft_id": hand_edit.json()["id"]},
        ).mappings().one()
    assert persisted["text"] == hand_edited_text
    assert persisted["model"] == "user-edited" and persisted["provider_response_id"] is None
    assert persisted["provenance"][0]["origin"] == "user"
    assert persisted["operation"] == "create"

    from studio.database import utc_now

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE manuscript_nodes SET lock_record = CAST(:lock AS JSONB) WHERE id = :node_id"),
            {
                "node_id": first_chapter["manuscript_node_id"],
                "lock": json.dumps(
                    {
                        "locked_by": client.get("/api/v1/auth/me", headers=headers).json()["id"],
                        "locked_at": utc_now().isoformat(),
                        "reason": "user lock",
                    }
                ),
            },
        )
    locked_generation = client.post(
        f"{base}/chapters/{first_chapter['id']}/drafts", headers=headers, json={}
    )
    assert locked_generation.status_code == 409
    assert len(generation_inputs) == 2

    third_chapter = approved.json()["chapters"][2]
    actor_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]

    def lock_while_generating(_payload):
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE manuscript_nodes SET lock_record = CAST(:lock AS JSONB) WHERE id = :node_id"
                ),
                {
                    "node_id": third_chapter["manuscript_node_id"],
                    "lock": json.dumps(
                        {"locked_by": actor_id, "locked_at": utc_now().isoformat(), "reason": "locked mid-run"}
                    ),
                },
            )
        return GeneratedChapterDraft(paragraphs=["This draft must not be persisted."]), "locked-run"

    monkeypatch.setattr(ai, "generate_chapter", lock_while_generating)
    raced_generation = client.post(
        f"{base}/chapters/{third_chapter['id']}/drafts", headers=headers, json={}
    )
    assert raced_generation.status_code == 409
    assert client.get(
        f"{base}/chapters/{third_chapter['id']}/drafts", headers=headers
    ).json() == []


def test_fiction_reads_are_scoped_and_writes_require_editors(monkeypatch) -> None:
    owner_headers, workspace_id, fiction_project_id = _project()
    viewer = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"viewer-{uuid4()}@example.com",
            "password": "a-secure-test-password",
            "display_name": "Outline Viewer",
        },
    )
    assert viewer.status_code == 201, viewer.text
    viewer_session = viewer.json()
    viewer_email = viewer_session["user"]["email"]
    viewer_headers = {"Authorization": f"Bearer {viewer_session['access_token']}"}
    added = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner_headers,
        json={"email": viewer_email, "role": "viewer"},
    )
    assert added.status_code == 201, added.text
    fiction_base = f"/api/v1/workspaces/{workspace_id}/projects/{fiction_project_id}/fiction"
    assert client.get(f"{fiction_base}/outlines", headers=viewer_headers).status_code == 200

    calls = 0

    def provider_should_not_run(_payload):
        nonlocal calls
        calls += 1
        raise AssertionError("permission and genre checks should precede model generation")

    monkeypatch.setattr(ai, "generate_outline", provider_should_not_run)
    denied = client.post(
        f"{fiction_base}/outlines",
        headers=viewer_headers,
        json={"brief": "A cartographer finds letters that predict a dangerous flood."},
    )
    assert denied.status_code == 403

    nonfiction_project = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=owner_headers,
        json={"name": "A Nonfiction Book", "genre": "nonfiction", "language": "en"},
    )
    assert nonfiction_project.status_code == 201
    nonfiction_base = (
        f"/api/v1/workspaces/{workspace_id}/projects/{nonfiction_project.json()['id']}/fiction"
    )
    wrong_genre = client.post(
        f"{nonfiction_base}/outlines",
        headers=owner_headers,
        json={"brief": "A cartographer finds letters that predict a dangerous flood."},
    )
    assert wrong_genre.status_code == 409

    foreign_headers, foreign_workspace_id, _ = _project()
    inaccessible = client.get(
        f"/api/v1/workspaces/{foreign_workspace_id}/projects/{fiction_project_id}/fiction/outlines",
        headers=foreign_headers,
    )
    assert inaccessible.status_code == 404
    assert calls == 0
