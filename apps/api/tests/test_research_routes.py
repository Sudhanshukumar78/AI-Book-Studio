"""P4 integration coverage; requires the P4 migration, PostgreSQL, and Redis."""

from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from studio.database import engine
from studio.main import app
from studio.research import ai
from studio.research.models import EvidenceParagraph, GeneratedNonfictionDraft

client = TestClient(app)


def test_research_adapter_requires_web_search_and_extracts_provider_citations(monkeypatch) -> None:
    citation = SimpleNamespace(
        type="url_citation",
        url="https://example.org/primary-study",
        title="Primary Study",
        start_index=0,
        end_index=12,
    )
    response = SimpleNamespace(
        id="provider-response",
        output_text="The study found a measurable change.",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(annotations=[citation])],
            )
        ],
    )
    captured: dict[str, object] = {}

    class Responses:
        def create(self, **kwargs):
            captured.update(kwargs)
            return response

    monkeypatch.setattr(ai, "_client", lambda: SimpleNamespace(responses=Responses()))
    result = ai.research("Find primary evidence about this research question.")

    assert captured["tool_choice"] == "required"
    assert captured["tools"] == [{"type": "web_search", "search_context_size": "high"}]
    assert result.provider_response_id == "provider-response"
    assert str(result.citations[0].url) == "https://example.org/primary-study"


def _project(genre: str = "nonfiction") -> tuple[dict[str, str], str, str]:
    email = f"research-{uuid4()}@example.com"
    registered = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "a-secure-test-password",
            "display_name": "Research Writer",
        },
    )
    assert registered.status_code == 201, registered.text
    session = registered.json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    workspace_id = session["default_workspace_id"]
    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        headers=headers,
        json={"name": "Evidence and Cities", "genre": genre, "language": "en"},
    )
    assert created.status_code == 201, created.text
    return headers, workspace_id, created.json()["id"]


def test_research_source_draft_review_and_canonical_citations(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/research"
    report = "Urban trees reduce heat exposure when canopy is distributed equitably."
    generated_research = ai.ProviderResearchResult(
        report=report,
        provider_response_id="research-test-id",
        citations=[
            ai.ProviderCitation(
                url="https://example.org/urban-canopy",
                title="Urban Canopy Review",
                start_index=0,
                end_index=25,
            )
        ],
    )
    monkeypatch.setattr(ai, "research", lambda _query: generated_research)
    researched = client.post(
        f"{base}/runs",
        headers=headers,
        json={"query": "What evidence links urban tree canopy and neighborhood heat exposure?"},
    )
    assert researched.status_code == 201, researched.text
    research_run = researched.json()
    assert research_run["provider_response_id"] == "research-test-id"
    assert research_run["sources"][0]["url"] == "https://example.org/urban-canopy"
    assert research_run["citations"][0]["source_id"] == research_run["sources"][0]["id"]

    source_id = research_run["sources"][0]["id"]
    manual = client.post(
        f"{base}/sources",
        headers=headers,
        json={"url": "https://example.edu/city-study", "title": "City Heat Study", "source_type": "journal"},
    )
    assert manual.status_code == 201, manual.text
    manual_source_id = manual.json()["id"]
    monkeypatch.setattr(
        ai,
        "generate_draft",
        lambda _payload: (
            GeneratedNonfictionDraft(
                paragraphs=[
                    EvidenceParagraph(
                        text="Urban tree canopy can reduce exposure to neighborhood heat.",
                        source_ids=[source_id, manual_source_id],
                    )
                ]
            ),
            "draft-test-id",
        ),
    )
    draft = client.post(
        f"{base}/drafts",
        headers=headers,
        json={
            "title": "Heat and Tree Canopy",
            "brief": "Explain the relationship between tree canopy and neighborhood heat exposure.",
            "source_ids": [source_id, manual_source_id],
            "research_run_id": research_run["id"],
        },
    )
    assert draft.status_code == 201, draft.text
    draft_data = draft.json()
    assert draft_data["paragraphs"][0]["source_ids"] == [source_id, manual_source_id]

    edited = client.post(
        f"{base}/drafts/{draft_data['id']}/revisions",
        headers=headers,
        json={
            "paragraphs": [
                {
                    "text": "Equitably distributed urban tree canopy can reduce neighborhood heat exposure.",
                    "source_ids": [source_id],
                }
            ]
        },
    )
    assert edited.status_code == 201, edited.text
    assert edited.json()["version"] == 2
    diff = client.get(
        f"{base}/drafts/{edited.json()['id']}/diff", headers=headers
    )
    assert diff.status_code == 200
    assert "Equitably distributed" in diff.json()["unified_diff"]

    first_approved = client.post(
        f"{base}/drafts/{draft_data['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Initial evidence checked"},
    )
    assert first_approved.status_code == 200, first_approved.text

    approved = client.post(
        f"{base}/drafts/{edited.json()['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Evidence checked"},
    )
    assert approved.status_code == 200, approved.text
    with engine.connect() as connection:
        materialized = connection.execute(
            text(
                """SELECT p.kind AS paragraph_kind, p.payload->>'text' AS paragraph_text,
                          c.kind AS citation_kind, c.payload->>'source_id' AS cited_source_id,
                          p.lifecycle AS paragraph_lifecycle, c.lifecycle AS citation_lifecycle
                   FROM nonfiction_series_paragraphs AS sp
                   JOIN manuscript_nodes AS p
                     ON p.manuscript_id = sp.manuscript_id AND p.id = sp.manuscript_node_id
                   JOIN nonfiction_series_citations AS sc
                     ON sc.project_id = sp.project_id AND sc.series_id = sp.series_id
                    AND sc.paragraph_sequence = sp.sequence AND sc.active
                   JOIN manuscript_nodes AS c
                     ON c.manuscript_id = sc.manuscript_id AND c.id = sc.manuscript_node_id
                   WHERE sp.series_id = :series_id AND sp.active"""
            ),
            {"series_id": edited.json()["series_id"]},
        ).mappings().one()
    assert materialized["paragraph_kind"] == "paragraph"
    assert materialized["paragraph_lifecycle"] == "approved"
    assert materialized["paragraph_text"].startswith("Equitably distributed")
    assert materialized["citation_kind"] == "citation"
    assert materialized["citation_lifecycle"] == "approved"
    assert materialized["cited_source_id"] == source_id
    with engine.connect() as connection:
        archived_citation = connection.execute(
            text(
                """SELECT n.lifecycle, c.source_id
                   FROM nonfiction_series_citations AS c
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = c.manuscript_id AND n.id = c.manuscript_node_id
                   WHERE c.series_id = :series_id AND NOT c.active"""
            ),
            {"series_id": edited.json()["series_id"]},
        ).mappings().one()
    assert archived_citation["lifecycle"] == "archived"
    assert str(archived_citation["source_id"]) == manual_source_id


def test_manual_source_is_editable_and_project_scoped(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/research"
    credential_url = client.post(
        f"{base}/sources",
        headers=headers,
        json={"url": "https://writer:secret@example.net/source", "title": "Invalid credential URL"},
    )
    assert credential_url.status_code == 422
    response = client.post(
        f"{base}/sources",
        headers=headers,
        json={
            "url": "https://example.net/census",
            "title": "National Census",
            "publisher": "Statistics Office",
            "source_type": "dataset",
            "notes": "Initial note",
        },
    )
    assert response.status_code == 201, response.text
    edited = client.patch(
        f"{base}/sources/{response.json()['id']}",
        headers=headers,
        json={"notes": "Checked against the official release", "status": "archived"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "archived"
    assert edited.json()["notes"] == "Checked against the official release"
    duplicate = client.post(
        f"{base}/sources",
        headers=headers,
        json={"url": "https://example.net/census", "title": "Duplicate source"},
    )
    assert duplicate.status_code == 409

    fiction_headers, fiction_workspace, fiction_project = _project("fiction")
    wrong_genre = client.get(
        f"/api/v1/workspaces/{fiction_workspace}/projects/{fiction_project}/research/sources",
        headers=fiction_headers,
    )
    assert wrong_genre.status_code == 409
