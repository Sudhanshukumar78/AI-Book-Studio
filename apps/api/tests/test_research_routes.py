"""P4 integration coverage; requires the P4 migration, PostgreSQL, and Redis."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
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
    with pytest.raises(ValueError):
        ai.ProviderCitation(
            url="https://example.org/primary-study",
            title="Invalid range",
            start_index=12,
            end_index=12,
        )

    outside_report = SimpleNamespace(
        id="outside-report",
        output_text="Short report.",
        output=[
            SimpleNamespace(
                type="message",
                content=[
                    SimpleNamespace(
                        annotations=[
                            SimpleNamespace(
                                type="url_citation",
                                url="https://example.org/primary-study",
                                title="Primary Study",
                                start_index=0,
                                end_index=80,
                            )
                        ]
                    )
                ],
            )
        ],
    )

    class InvalidRangeResponses:
        def create(self, **kwargs):
            return outside_report

    monkeypatch.setattr(ai, "_client", lambda: SimpleNamespace(responses=InvalidRangeResponses()))
    with pytest.raises(ai.AIProviderError, match="offsets outside the report"):
        ai.research("Find primary evidence about this research question.")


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
                        text="This paragraph cites a source outside the selected set.",
                        source_ids=[uuid4()],
                    )
                ]
            ),
            "invalid-source-test-id",
        ),
    )
    out_of_scope = client.post(
        f"{base}/drafts",
        headers=headers,
        json={
            "title": "Heat and Tree Canopy",
            "brief": "Explain the relationship between tree canopy and neighborhood heat exposure.",
            "source_ids": [source_id],
            "research_run_id": research_run["id"],
        },
    )
    assert out_of_scope.status_code == 502
    assert client.get(f"{base}/drafts", headers=headers).json() == []

    monkeypatch.setattr(
        ai,
        "generate_draft",
        lambda _payload: (
            GeneratedNonfictionDraft(
                paragraphs=[
                    EvidenceParagraph(
                        text="Urban tree canopy can reduce exposure to neighborhood heat.",
                        source_ids=[source_id, manual_source_id],
                    ),
                    EvidenceParagraph(
                        text="Heat exposure varies between neighborhoods.",
                        source_ids=[manual_source_id],
                    ),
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
    hand_edited_text = "Equitable tree planning can lower neighborhood heat exposure."
    edited_after_review = client.post(
        f"{base}/drafts/{edited.json()['id']}/revisions",
        headers=headers,
        json={"paragraphs": [{"text": hand_edited_text, "source_ids": [source_id]}]},
    )
    assert edited_after_review.status_code == 201, edited_after_review.text
    assert edited_after_review.json()["version"] == 3
    assert edited_after_review.json()["model"] == "user-edited"
    edited_again_approved = client.post(
        f"{base}/drafts/{edited_after_review.json()['id']}/review",
        headers=headers,
        json={"decision": "approved", "comment": "Final prose reviewed"},
    )
    assert edited_again_approved.status_code == 200
    history = client.get(f"{base}/drafts?series_id={draft_data['series_id']}", headers=headers)
    assert [item["version"] for item in history.json()] == [3, 2, 1]
    with engine.connect() as connection:
        materialized = connection.execute(
            text(
                """SELECT p.kind AS paragraph_kind, p.payload->>'text' AS paragraph_text,
                          p.provenance AS paragraph_provenance, pr.operation AS paragraph_operation,
                          c.kind AS citation_kind, c.payload->>'source_id' AS cited_source_id,
                          c.provenance AS citation_provenance,
                          p.lifecycle AS paragraph_lifecycle, c.lifecycle AS citation_lifecycle
                   FROM nonfiction_series_paragraphs AS sp
                   JOIN manuscript_nodes AS p
                     ON p.manuscript_id = sp.manuscript_id AND p.id = sp.manuscript_node_id
                   JOIN manuscript_node_revisions AS pr
                     ON pr.manuscript_id = p.manuscript_id AND pr.node_id = p.id
                   JOIN nonfiction_series_citations AS sc
                     ON sc.project_id = sp.project_id AND sc.series_id = sp.series_id
                    AND sc.paragraph_sequence = sp.sequence AND sc.active
                   JOIN manuscript_nodes AS c
                     ON c.manuscript_id = sc.manuscript_id AND c.id = sc.manuscript_node_id
                   WHERE sp.series_id = :series_id AND sp.active
                   ORDER BY pr.sequence DESC LIMIT 1"""
            ),
            {"series_id": edited.json()["series_id"]},
        ).mappings().one()
    assert materialized["paragraph_kind"] == "paragraph"
    assert materialized["paragraph_lifecycle"] == "approved"
    assert materialized["paragraph_text"] == hand_edited_text
    assert materialized["paragraph_provenance"][0]["origin"] == "user"
    assert materialized["paragraph_operation"] == "edit"
    assert materialized["citation_kind"] == "citation"
    assert materialized["citation_lifecycle"] == "approved"
    assert materialized["cited_source_id"] == source_id
    assert materialized["citation_provenance"][0]["origin"] == "user"
    with engine.connect() as connection:
        archived_citations = connection.execute(
            text(
                """SELECT n.lifecycle, c.source_id
                   FROM nonfiction_series_citations AS c
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = c.manuscript_id AND n.id = c.manuscript_node_id
                   WHERE c.series_id = :series_id AND NOT c.active"""
            ),
            {"series_id": edited.json()["series_id"]},
            ).mappings().all()
        archived_paragraphs = connection.execute(
            text(
                """SELECT n.lifecycle, n.payload->>'text' AS text
                   FROM nonfiction_series_paragraphs AS p JOIN manuscript_nodes AS n
                     ON n.manuscript_id = p.manuscript_id AND n.id = p.manuscript_node_id
                   WHERE p.series_id = :series_id AND NOT p.active"""
            ),
            {"series_id": edited.json()["series_id"]},
        ).mappings().all()
    assert len(archived_citations) == 2
    assert all(item["lifecycle"] == "archived" for item in archived_citations)
    assert all(str(item["source_id"]) == manual_source_id for item in archived_citations)
    assert len(archived_paragraphs) == 1
    assert archived_paragraphs[0]["lifecycle"] == "archived"
    assert archived_paragraphs[0]["text"] == "Heat exposure varies between neighborhoods."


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
    null_title = client.patch(
        f"{base}/sources/{response.json()['id']}", headers=headers, json={"title": None}
    )
    assert null_title.status_code == 422

    calls = 0

    def should_not_generate(_payload):
        nonlocal calls
        calls += 1
        raise AssertionError("archived sources should be rejected before drafting")

    monkeypatch.setattr(ai, "generate_draft", should_not_generate)
    blocked = client.post(
        f"{base}/drafts",
        headers=headers,
        json={
            "title": "Census findings",
            "brief": "Summarize the newly released population figures.",
            "source_ids": [response.json()["id"]],
        },
    )
    assert blocked.status_code == 422 and calls == 0
    reactivated = client.patch(
        f"{base}/sources/{response.json()['id']}",
        headers=headers,
        json={"status": "active"},
    )
    assert reactivated.status_code == 200 and reactivated.json()["status"] == "active"
    monkeypatch.setattr(
        ai,
        "generate_draft",
        lambda _payload: (
            GeneratedNonfictionDraft(
                paragraphs=[EvidenceParagraph(text="The census recorded a population increase.", source_ids=[response.json()["id"]])]
            ),
            "reactivated-source-test",
        ),
    )
    active_draft = client.post(
        f"{base}/drafts",
        headers=headers,
        json={
            "title": "Census findings",
            "brief": "Summarize the newly released population figures.",
            "source_ids": [response.json()["id"]],
        },
    )
    assert active_draft.status_code == 201, active_draft.text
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


def test_research_reads_allow_viewers_but_provider_writes_require_editors(monkeypatch) -> None:
    owner_headers, workspace_id, project_id = _project()
    viewer = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"research-viewer-{uuid4()}@example.com",
            "password": "a-secure-test-password",
            "display_name": "Research Viewer",
        },
    )
    assert viewer.status_code == 201, viewer.text
    viewer_session = viewer.json()
    viewer_headers = {"Authorization": f"Bearer {viewer_session['access_token']}"}
    member = client.post(
        f"/api/v1/workspaces/{workspace_id}/members",
        headers=owner_headers,
        json={"email": viewer_session["user"]["email"], "role": "viewer"},
    )
    assert member.status_code == 201, member.text
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/research"
    assert client.get(f"{base}/sources", headers=viewer_headers).status_code == 200

    calls = 0

    def provider_should_not_run(_query):
        nonlocal calls
        calls += 1
        raise AssertionError("viewers must not start provider jobs")

    monkeypatch.setattr(ai, "research", provider_should_not_run)
    denied = client.post(
        f"{base}/runs",
        headers=viewer_headers,
        json={"query": "What evidence links tree canopy and heat exposure?"},
    )
    assert denied.status_code == 403 and calls == 0


def test_draft_rejects_duplicate_and_cross_project_sources_before_provider(monkeypatch) -> None:
    writer_headers, workspace_id, project_id = _project()
    other_headers, other_workspace_id, other_project_id = _project()

    def create_source(headers, workspace, project, host):
        response = client.post(
            f"/api/v1/workspaces/{workspace}/projects/{project}/research/sources",
            headers=headers,
            json={"url": f"https://{host}/source", "title": "Study"},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    local_source_id = create_source(writer_headers, workspace_id, project_id, "local.example")
    private_source_id = create_source(
        other_headers, other_workspace_id, other_project_id, "private.example"
    )
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/research"
    calls = 0

    def provider_should_not_run(_payload):
        nonlocal calls
        calls += 1
        raise AssertionError("invalid source selection must fail before calling the provider")

    monkeypatch.setattr(ai, "generate_draft", provider_should_not_run)
    request = {
        "title": "Evidence summary",
        "brief": "Summarize the evidence recorded in the selected study.",
    }
    duplicate = client.post(
        f"{base}/drafts",
        headers=writer_headers,
        json={**request, "source_ids": [local_source_id, local_source_id]},
    )
    assert duplicate.status_code == 422

    foreign = client.post(
        f"{base}/drafts",
        headers=writer_headers,
        json={**request, "source_ids": [private_source_id]},
    )
    assert foreign.status_code == 422
    assert calls == 0


def test_rejected_draft_remains_reviewable_without_manuscript_changes(monkeypatch) -> None:
    headers, workspace_id, project_id = _project()
    base = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/research"
    source = client.post(
        f"{base}/sources",
        headers=headers,
        json={"url": "https://example.org/review-study", "title": "Review Study"},
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    monkeypatch.setattr(
        ai,
        "generate_draft",
        lambda _payload: (
            GeneratedNonfictionDraft(
                paragraphs=[EvidenceParagraph(text="A claim supported by the study.", source_ids=[source_id])]
            ),
            "review-test-response",
        ),
    )
    created = client.post(
        f"{base}/drafts",
        headers=headers,
        json={
            "title": "Review section",
            "brief": "Summarize what this source establishes and what remains uncertain.",
            "source_ids": [source_id],
        },
    )
    assert created.status_code == 201, created.text
    rejected = client.post(
        f"{base}/drafts/{created.json()['id']}/review",
        headers=headers,
        json={"decision": "rejected", "comment": "Check the study limitations"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["review_decision"] == "rejected"

    duplicate_review = client.post(
        f"{base}/drafts/{created.json()['id']}/review",
        headers=headers,
        json={"decision": "approved"},
    )
    assert duplicate_review.status_code == 409
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """SELECT count(*) FROM manuscript_nodes AS n
                   JOIN projects AS p ON p.manuscript_id = n.manuscript_id
                   WHERE p.id = :project_id"""
            ),
            {"project_id": project_id},
        ).scalar_one()
    assert row == 0
