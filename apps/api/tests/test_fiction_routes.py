"""P3 fiction workflow integration coverage; requires the migrated test database."""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from studio.database import engine
from studio.fiction import ai
from studio.fiction.models import GeneratedChapterDraft, GeneratedChapterPlan, GeneratedOutline
from studio.main import app

client = TestClient(app)


def _project() -> tuple[dict[str, str], str, str]:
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
        json={"name": "The River Archive", "genre": "fiction", "language": "en"},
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

    approved_outline = client.post(
        f"{base}/outlines/{created_outline['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Outline accepted"},
    )
    assert approved_outline.status_code == 200, approved_outline.text
    chapter = approved_outline.json()["chapters"][0]
    assert chapter["manuscript_node_id"]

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
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """SELECT DISTINCT ON (cp.sequence) n.kind, n.lifecycle, n.payload,
                          r.sequence AS revision_sequence,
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
    assert rows[0]["payload"]["text"] == "A revised letter appeared before sunrise."
    assert rows[0]["revision_sequence"] == 2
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
