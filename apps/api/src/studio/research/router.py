"""Project-scoped source research and evidence-linked non-fiction workflows."""

from __future__ import annotations

import difflib
import hashlib
import json
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from studio.auth.router import CurrentAuth
from studio.database import engine, utc_now, write_audit_event
from studio.manuscript.models import (
    ActorKind,
    ApprovalStatus,
    CitationNode,
    CitationPayload,
    ContainerNode,
    ContainerPayload,
    NodeLifecycle,
    Provenance,
    RevisionOperation,
    StyleReference,
    TextNode,
    TextPayload,
    canonical_node_hash,
)
from studio.research import ai
from studio.research.models import (
    NonfictionDraftDiffResponse,
    NonfictionDraftEditRequest,
    NonfictionDraftParagraph,
    NonfictionDraftRequest,
    NonfictionDraftResponse,
    NonfictionReviewRequest,
    ResearchCitationResponse,
    ResearchRequest,
    ResearchRunResponse,
    ResearchSourceResponse,
    SourceCreate,
    SourceEdit,
)
from studio.workspaces.access import require_editor_role, workspace_role

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/projects/{project_id}/research",
    tags=["research"],
)


def _project(connection, workspace_id: UUID, project_id: UUID, user_id: UUID, *, edit: bool = False):
    role = workspace_role(connection, workspace_id, user_id)
    if edit:
        require_editor_role(role)
    row = connection.execute(
        text(
            """SELECT p.id, p.workspace_id, p.manuscript_id, p.name, m.language, m.genre
               FROM projects AS p JOIN manuscripts AS m ON m.id = p.manuscript_id
               WHERE p.id = :project_id AND p.workspace_id = :workspace_id AND p.archived_at IS NULL"""
        ),
        {"project_id": project_id, "workspace_id": workspace_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if row["genre"] != "nonfiction":
        raise HTTPException(status_code=409, detail="Research studio requires a non-fiction project")
    return row


def _handle_ai_error(error: RuntimeError) -> None:
    if isinstance(error, ai.AIConfigurationError):
        raise HTTPException(
            status_code=503,
            detail="AI research is not configured. Set OPENAI_API_KEY to enable generation.",
        ) from error
    raise HTTPException(
        status_code=502,
        detail="The research model could not return valid cited output. Please try again.",
    ) from error


def _source_response(row) -> ResearchSourceResponse:
    return ResearchSourceResponse(
        id=row["id"],
        url=row["url"],
        title=row["title"],
        authors=list(row["authors"] or []),
        publisher=row["publisher"],
        published_on=row["published_on"],
        source_type=row["source_type"],
        locator=row["locator"],
        excerpt=row["excerpt"],
        notes=row["notes"],
        origin=row["origin"],
        status=row["status"],
        created_at=row["created_at"],
    )


def _source_rows(connection, project_id: UUID, source_ids: list[UUID] | None = None):
    if source_ids is None:
        return connection.execute(
            text("SELECT * FROM research_sources WHERE project_id = :project_id ORDER BY title LIMIT 300"),
            {"project_id": project_id},
        ).mappings().all()
    return connection.execute(
        text(
            """SELECT * FROM research_sources WHERE project_id = :project_id AND id = ANY(:source_ids)
               ORDER BY title"""
        ),
        {"project_id": project_id, "source_ids": source_ids},
    ).mappings().all()


def _research_run_response(connection, row) -> ResearchRunResponse:
    citations = connection.execute(
        text(
            """SELECT rc.ordinal, rc.source_id, rc.start_index, rc.end_index
               FROM research_run_citations AS rc WHERE rc.run_id = :run_id ORDER BY rc.ordinal"""
        ),
        {"run_id": row["id"]},
    ).mappings().all()
    source_ids = list(dict.fromkeys(item["source_id"] for item in citations))
    sources = _source_rows(connection, row["project_id"], source_ids) if source_ids else []
    return ResearchRunResponse(
        id=row["id"],
        query=row["query"],
        report=row["report"],
        model=row["model"],
        provider_response_id=row["provider_response_id"],
        created_at=row["created_at"],
        sources=[_source_response(item) for item in sources],
        citations=[ResearchCitationResponse(**item) for item in citations],
    )


def _draft_body(paragraphs: list[dict]) -> str:
    return "\n\n".join(item["text"].strip() for item in paragraphs if item["text"].strip())


def _draft_row(connection, project_id: UUID, draft_id: UUID):
    row = connection.execute(
        text(
            """SELECT d.*, s.title, r.decision AS review_decision, r.comment AS review_comment
               FROM nonfiction_drafts AS d JOIN nonfiction_draft_series AS s ON s.id = d.series_id
               LEFT JOIN nonfiction_draft_reviews AS r ON r.draft_id = d.id
               WHERE d.project_id = :project_id AND d.id = :draft_id"""
        ),
        {"project_id": project_id, "draft_id": draft_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Non-fiction draft not found")
    return row


def _draft_response(connection, row) -> NonfictionDraftResponse:
    stored = list(row["paragraphs"])
    paragraphs = [
        NonfictionDraftParagraph(
            sequence=index,
            text=paragraph["text"],
            source_ids=[UUID(value) for value in paragraph["source_ids"]],
        )
        for index, paragraph in enumerate(stored, start=1)
    ]
    return NonfictionDraftResponse(
        id=row["id"],
        series_id=row["series_id"],
        version=row["version"],
        title=row["title"],
        brief=row["brief"],
        research_run_id=row["research_run_id"],
        paragraphs=paragraphs,
        body=_draft_body(stored),
        body_sha256=row["body_sha256"],
        model=row["model"],
        provider_response_id=row["provider_response_id"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        review_decision=row["review_decision"],
        review_comment=row["review_comment"],
    )


def _create_revision(connection, *, manuscript_id: UUID, node, actor_id: UUID, operation: RevisionOperation,
                     change_summary: str) -> UUID:
    previous = connection.execute(
        text(
            """SELECT id, sequence FROM manuscript_node_revisions
               WHERE manuscript_id = :manuscript_id AND node_id = :node_id
               ORDER BY sequence DESC LIMIT 1"""
        ),
        {"manuscript_id": manuscript_id, "node_id": node.id},
    ).mappings().first()
    revision_id = uuid4()
    connection.execute(
        text(
            """INSERT INTO manuscript_node_revisions
               (manuscript_id, node_id, id, sequence, parent_revision_id, created_at, actor,
                operation, change_summary, content_sha256, snapshot)
               VALUES (:manuscript_id, :node_id, :id, :sequence, :parent_id, :created_at,
                       CAST(:actor AS JSONB), :operation, :summary, :content_sha256, CAST(:snapshot AS JSONB))"""
        ),
        {
            "manuscript_id": manuscript_id,
            "node_id": node.id,
            "id": revision_id,
            "sequence": previous["sequence"] + 1 if previous else 1,
            "parent_id": previous["id"] if previous else None,
            "created_at": utc_now(),
            "actor": json.dumps({"kind": "user", "id": str(actor_id)}, separators=(",", ":")),
            "operation": operation.value,
            "summary": change_summary,
            "content_sha256": canonical_node_hash(node),
            "snapshot": json.dumps(node.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")),
        },
    )
    return revision_id


def _approve_node(connection, *, manuscript_id: UUID, node_id: UUID, revision_id: UUID, actor_id: UUID) -> None:
    connection.execute(
        text(
            """INSERT INTO manuscript_approvals
               (manuscript_id, node_id, id, revision_id, status, actor_id, decided_at)
               VALUES (:manuscript_id, :node_id, :id, :revision_id, :status, :actor_id, :decided_at)"""
        ),
        {
            "manuscript_id": manuscript_id,
            "node_id": node_id,
            "id": uuid4(),
            "revision_id": revision_id,
            "status": ApprovalStatus.APPROVED.value,
            "actor_id": actor_id,
            "decided_at": utc_now(),
        },
    )


def _write_node(connection, *, manuscript_id: UUID, node, actor_id: UUID, summary: str,
                operation: RevisionOperation) -> UUID:
    current = connection.execute(
        text(
            """SELECT style, provenance FROM manuscript_nodes
               WHERE manuscript_id = :manuscript_id AND id = :id FOR UPDATE"""
        ),
        {"manuscript_id": manuscript_id, "id": node.id},
    ).mappings().first()
    if current:
        node = node.model_copy(
            update={
                "style": StyleReference(**current["style"]),
            }
        )
        connection.execute(
            text(
                """UPDATE manuscript_nodes SET parent_id = :parent_id, order_index = :order_index,
                   lifecycle = :lifecycle, kind = :kind, payload = CAST(:payload AS JSONB),
                   provenance = CAST(:provenance AS JSONB)
                   WHERE manuscript_id = :manuscript_id AND id = :id"""
            ),
            {
                "manuscript_id": manuscript_id,
                "id": node.id,
                "parent_id": node.parent_id,
                "order_index": node.order_index,
                "lifecycle": node.lifecycle.value,
                "kind": node.kind,
                "payload": json.dumps(node.payload.model_dump(mode="json"), ensure_ascii=False),
                "provenance": json.dumps(
                    [item.model_dump(mode="json") for item in node.provenance], ensure_ascii=False
                ),
            },
        )
    else:
        connection.execute(
            text(
                """INSERT INTO manuscript_nodes
                   (manuscript_id, id, parent_id, kind, order_index, lifecycle, payload, style, provenance)
                   VALUES (:manuscript_id, :id, :parent_id, :kind, :order_index, :lifecycle,
                           CAST(:payload AS JSONB), CAST(:style AS JSONB), CAST(:provenance AS JSONB))"""
            ),
            {
                "manuscript_id": manuscript_id,
                "id": node.id,
                "parent_id": node.parent_id,
                "kind": node.kind,
                "order_index": node.order_index,
                "lifecycle": node.lifecycle.value,
                "payload": json.dumps(node.payload.model_dump(mode="json"), ensure_ascii=False),
                "style": json.dumps(node.style.model_dump(mode="json"), ensure_ascii=False),
                "provenance": json.dumps([item.model_dump(mode="json") for item in node.provenance]),
            },
        )
    revision_id = _create_revision(
        connection,
        manuscript_id=manuscript_id,
        node=node,
        actor_id=actor_id,
        operation=operation,
        change_summary=summary,
    )
    _approve_node(connection, manuscript_id=manuscript_id, node_id=node.id, revision_id=revision_id, actor_id=actor_id)
    return revision_id


def _archive_node(connection, *, manuscript_id: UUID, node_id: UUID, actor_id: UUID, summary: str) -> None:
    row = connection.execute(
        text(
            """SELECT id, parent_id, kind, order_index, payload, style, provenance
               FROM manuscript_nodes WHERE manuscript_id = :manuscript_id AND id = :id FOR UPDATE"""
        ),
        {"manuscript_id": manuscript_id, "id": node_id},
    ).mappings().one()
    common = {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "order_index": row["order_index"],
        "lifecycle": NodeLifecycle.ARCHIVED,
        "style": StyleReference(**row["style"]),
        "provenance": [Provenance(**item) for item in row["provenance"]],
    }
    if row["kind"] == "paragraph":
        node = TextNode(kind="paragraph", **common, payload=TextPayload(**row["payload"]))
    elif row["kind"] == "citation":
        node = CitationNode(kind="citation", **common, payload=CitationPayload(**row["payload"]))
    else:
        raise HTTPException(status_code=409, detail="Cannot archive an unexpected manuscript node kind")
    connection.execute(
        text("UPDATE manuscript_nodes SET lifecycle = 'archived' WHERE manuscript_id = :mid AND id = :id"),
        {"mid": manuscript_id, "id": node_id},
    )
    _create_revision(
        connection,
        manuscript_id=manuscript_id,
        node=node,
        actor_id=actor_id,
        operation=RevisionOperation.EDIT,
        change_summary=summary,
    )


@router.post("/sources", response_model=ResearchSourceResponse, status_code=status.HTTP_201_CREATED)
def create_source(
    workspace_id: UUID, project_id: UUID, payload: SourceCreate, auth: CurrentAuth
) -> ResearchSourceResponse:
    now = utc_now()
    source_id = uuid4()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        try:
            connection.execute(
                text(
                    """INSERT INTO research_sources
                       (id, project_id, url, title, authors, publisher, published_on, source_type,
                        locator, excerpt, notes, origin, status, created_by, created_at, updated_at)
                       VALUES (:id, :project_id, :url, :title, CAST(:authors AS JSONB), :publisher,
                               :published_on, :source_type, :locator, :excerpt, :notes, 'manual',
                               'active', :created_by, :now, :now)"""
                ),
                {
                    "id": source_id,
                    "project_id": project_id,
                    "url": str(payload.url),
                    "title": payload.title,
                    "authors": json.dumps(payload.authors, ensure_ascii=False),
                    "publisher": payload.publisher,
                    "published_on": payload.published_on,
                    "source_type": payload.source_type,
                    "locator": payload.locator,
                    "excerpt": payload.excerpt,
                    "notes": payload.notes,
                    "created_by": auth.id,
                    "now": now,
                },
            )
        except Exception as exc:
            if "research_sources_project_id_url_key" in str(exc):
                raise HTTPException(status_code=409, detail="This source URL is already recorded") from exc
            raise
        write_audit_event(
            connection,
            event_type="research.source.created",
            entity_type="research_source",
            entity_id=source_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "origin": "manual"},
        )
        row = connection.execute(
            text("SELECT * FROM research_sources WHERE id = :id"), {"id": source_id}
        ).mappings().one()
    return _source_response(row)


@router.get("/sources", response_model=list[ResearchSourceResponse])
def list_sources(workspace_id: UUID, project_id: UUID, auth: CurrentAuth) -> list[ResearchSourceResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        rows = _source_rows(connection, project_id)
    return [_source_response(item) for item in rows]


@router.patch("/sources/{source_id}", response_model=ResearchSourceResponse)
def edit_source(
    workspace_id: UUID,
    project_id: UUID,
    source_id: UUID,
    payload: SourceEdit,
    auth: CurrentAuth,
) -> ResearchSourceResponse:
    values = payload.model_dump(exclude_unset=True)
    if not values:
        raise HTTPException(status_code=422, detail="Provide at least one source field to update")
    allowed = {
        "title", "authors", "publisher", "published_on", "source_type", "locator", "excerpt", "notes", "status"
    }
    if set(values) - allowed:
        raise HTTPException(status_code=422, detail="Unsupported source field")
    assignments: list[str] = []
    parameters: dict[str, object] = {"id": source_id, "project_id": project_id, "updated_at": utc_now()}
    for key, value in values.items():
        assignments.append(f"{key} = CAST(:{key} AS JSONB)" if key == "authors" else f"{key} = :{key}")
        parameters[key] = json.dumps(value, ensure_ascii=False) if key == "authors" else value
    assignments.append("updated_at = :updated_at")
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        result = connection.execute(
            text(
                f"UPDATE research_sources SET {', '.join(assignments)} "
                "WHERE project_id = :project_id AND id = :id"
            ),
            parameters,
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Research source not found")
        row = connection.execute(
            text("SELECT * FROM research_sources WHERE id = :id"), {"id": source_id}
        ).mappings().one()
        write_audit_event(
            connection,
            event_type="research.source.updated",
            entity_type="research_source",
            entity_id=source_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "fields": sorted(values)},
        )
    return _source_response(row)


@router.post("/runs", response_model=ResearchRunResponse, status_code=status.HTTP_201_CREATED)
def create_research_run(
    workspace_id: UUID, project_id: UUID, payload: ResearchRequest, auth: CurrentAuth
) -> ResearchRunResponse:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
    try:
        generated = ai.research(payload.query)
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    now = utc_now()
    run_id = uuid4()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        connection.execute(
            text(
                """INSERT INTO research_runs
                   (id, project_id, query, report, model, provider_response_id, created_by, created_at)
                   VALUES (:id, :project_id, :query, :report, :model, :response_id, :created_by, :created_at)"""
            ),
            {
                "id": run_id,
                "project_id": project_id,
                "query": payload.query,
                "report": generated.report,
                "model": ai.OPENAI_MODEL,
                "response_id": generated.provider_response_id,
                "created_by": auth.id,
                "created_at": now,
            },
        )
        for ordinal, citation in enumerate(generated.citations, start=1):
            url = str(citation.url)
            source = connection.execute(
                text("SELECT id FROM research_sources WHERE project_id = :project_id AND url = :url FOR UPDATE"),
                {"project_id": project_id, "url": url},
            ).first()
            if source is None:
                source_id = uuid4()
                inserted_source_id = connection.execute(
                    text(
                        """INSERT INTO research_sources
                           (id, project_id, url, title, authors, source_type, origin, status,
                            created_by, created_at, updated_at)
                           VALUES (:id, :project_id, :url, :title, '[]'::JSONB, 'web_page',
                                   'web_search', 'active', :created_by, :now, :now)
                           ON CONFLICT (project_id, url) DO NOTHING
                           RETURNING id"""
                    ),
                    {
                        "id": source_id,
                        "project_id": project_id,
                        "url": url,
                        "title": citation.title,
                        "created_by": auth.id,
                        "now": now,
                    },
                ).scalar_one_or_none()
                if inserted_source_id is None:
                    # Another research run may have inserted this URL after our initial lookup.
                    source_id = connection.execute(
                        text("SELECT id FROM research_sources WHERE project_id = :project_id AND url = :url"),
                        {"project_id": project_id, "url": url},
                    ).scalar_one()
                else:
                    source_id = inserted_source_id
            else:
                source_id = source[0]
            connection.execute(
                text(
                    """INSERT INTO research_run_citations
                       (id, project_id, run_id, source_id, ordinal, start_index, end_index)
                       VALUES (:id, :project_id, :run_id, :source_id, :ordinal, :start, :end)"""
                ),
                {
                    "id": uuid4(),
                    "project_id": project_id,
                    "run_id": run_id,
                    "source_id": source_id,
                    "ordinal": ordinal,
                    "start": citation.start_index,
                    "end": citation.end_index,
                },
            )
        write_audit_event(
            connection,
            event_type="research.run.completed",
            entity_type="research_run",
            entity_id=run_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "source_count": len(generated.citations), "model": ai.OPENAI_MODEL},
        )
        row = connection.execute(
            text("SELECT * FROM research_runs WHERE id = :id"), {"id": run_id}
        ).mappings().one()
        return _research_run_response(connection, row)


@router.get("/runs", response_model=list[ResearchRunResponse])
def list_research_runs(
    workspace_id: UUID, project_id: UUID, auth: CurrentAuth
) -> list[ResearchRunResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        rows = connection.execute(
            text("SELECT * FROM research_runs WHERE project_id = :project_id ORDER BY created_at DESC LIMIT 50"),
            {"project_id": project_id},
        ).mappings().all()
        return [_research_run_response(connection, row) for row in rows]


def _validate_sources(connection, project_id: UUID, source_ids: list[UUID]):
    if len(set(source_ids)) != len(source_ids):
        raise HTTPException(status_code=422, detail="Source IDs must not be repeated")
    rows = _source_rows(connection, project_id, source_ids)
    if len(rows) != len(source_ids) or any(item["status"] != "active" for item in rows):
        raise HTTPException(status_code=422, detail="Every cited source must be active in this project")
    return rows


def _store_draft(connection, *, project_id: UUID, series_id: UUID, brief: str,
                 research_run_id: UUID | None, paragraphs: list[dict], model: str,
                 provider_response_id: str | None, created_by: UUID) -> UUID:
    version = connection.execute(
        text("SELECT COALESCE(MAX(version), 0) + 1 FROM nonfiction_drafts WHERE series_id = :series_id"),
        {"series_id": series_id},
    ).scalar_one()
    draft_id = uuid4()
    now = utc_now()
    body = _draft_body(paragraphs)
    connection.execute(
        text(
            """INSERT INTO nonfiction_drafts
               (id, project_id, series_id, version, brief, research_run_id, paragraphs, body_sha256,
                model, provider_response_id, created_by, created_at)
               VALUES (:id, :project_id, :series_id, :version, :brief, :run_id, CAST(:paragraphs AS JSONB),
                       :digest, :model, :response_id, :created_by, :created_at)"""
        ),
        {
            "id": draft_id,
            "project_id": project_id,
            "series_id": series_id,
            "version": version,
            "brief": brief,
            "run_id": research_run_id,
            "paragraphs": json.dumps(paragraphs, ensure_ascii=False, separators=(",", ":")),
            "digest": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "model": model,
            "response_id": provider_response_id,
            "created_by": created_by,
            "created_at": now,
        },
    )
    for sequence, paragraph in enumerate(paragraphs, start=1):
        for source_id in paragraph["source_ids"]:
            connection.execute(
                text(
                    """INSERT INTO nonfiction_draft_paragraph_sources
                       (draft_id, paragraph_sequence, project_id, source_id)
                       VALUES (:draft_id, :sequence, :project_id, :source_id)"""
                ),
                {
                    "draft_id": draft_id,
                    "sequence": sequence,
                    "project_id": project_id,
                    "source_id": UUID(source_id),
                },
            )
    return draft_id


@router.post("/drafts", response_model=NonfictionDraftResponse, status_code=status.HTTP_201_CREATED)
def generate_nonfiction_draft(
    workspace_id: UUID,
    project_id: UUID,
    payload: NonfictionDraftRequest,
    auth: CurrentAuth,
) -> NonfictionDraftResponse:
    with engine.connect() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        sources = _validate_sources(connection, project_id, payload.source_ids)
        if payload.research_run_id:
            run = connection.execute(
                text("SELECT id, report FROM research_runs WHERE project_id = :pid AND id = :id"),
                {"pid": project_id, "id": payload.research_run_id},
            ).mappings().first()
            if run is None:
                raise HTTPException(status_code=404, detail="Research run not found")
            report = run["report"]
        else:
            report = None
        series = None
        if payload.series_id:
            series = connection.execute(
                text("SELECT id, title FROM nonfiction_draft_series WHERE project_id = :pid AND id = :id"),
                {"pid": project_id, "id": payload.series_id},
            ).mappings().first()
            if series is None:
                raise HTTPException(status_code=404, detail="Non-fiction draft series not found")
    request_data = {
        "book_title": project["name"],
        "book_language": project["language"],
        "draft_title": series["title"] if series else payload.title,
        "brief": payload.brief,
        "target_word_count": payload.target_word_count,
        "research_report": report,
        "allowed_source_ids": [str(item["id"]) for item in sources],
        "sources": [
            {
                "id": str(item["id"]),
                "title": item["title"],
                "url": item["url"],
                "authors": list(item["authors"] or []),
                "publisher": item["publisher"],
                "published_on": item["published_on"].isoformat() if item["published_on"] else None,
                "locator": item["locator"],
                "excerpt": item["excerpt"],
                "notes": item["notes"],
            }
            for item in sources
        ],
    }
    try:
        generated, response_id = ai.generate_draft(request_data)
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    allowed_ids = set(payload.source_ids)
    if any(
        not paragraph.text.strip()
        or not set(paragraph.source_ids) <= allowed_ids
        or len(set(paragraph.source_ids)) != len(paragraph.source_ids)
        for paragraph in generated.paragraphs
    ):
        raise HTTPException(status_code=502, detail="The writing model returned a citation outside the selected sources")
    paragraphs = [
        {"text": item.text.strip(), "source_ids": [str(value) for value in item.source_ids]}
        for item in generated.paragraphs
    ]
    body = _draft_body(paragraphs)
    if len(body) > 120000:
        raise HTTPException(status_code=502, detail="The writing model returned an oversized draft")
    with engine.begin() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        _validate_sources(connection, project_id, payload.source_ids)
        if payload.research_run_id:
            run_exists = connection.execute(
                text("SELECT 1 FROM research_runs WHERE project_id = :pid AND id = :id"),
                {"pid": project_id, "id": payload.research_run_id},
            ).first()
            if run_exists is None:
                raise HTTPException(status_code=404, detail="Research run not found")
        if payload.series_id:
            series_id = payload.series_id
            locked_series = connection.execute(
                text("SELECT id FROM nonfiction_draft_series WHERE project_id = :pid AND id = :id FOR UPDATE"),
                {"pid": project_id, "id": series_id},
            ).first()
            if locked_series is None:
                raise HTTPException(status_code=404, detail="Non-fiction draft series not found")
        else:
            series_id = uuid4()
            connection.execute(
                text(
                    """INSERT INTO nonfiction_draft_series
                       (id, project_id, manuscript_id, title, created_by, created_at)
                       VALUES (:id, :project_id, :manuscript_id, :title, :created_by, :created_at)"""
                ),
                {
                    "id": series_id,
                    "project_id": project_id,
                    "manuscript_id": project["manuscript_id"],
                    "title": payload.title,
                    "created_by": auth.id,
                    "created_at": utc_now(),
                },
            )
        draft_id = _store_draft(
            connection,
            project_id=project_id,
            series_id=series_id,
            brief=payload.brief,
            research_run_id=payload.research_run_id,
            paragraphs=paragraphs,
            model=ai.OPENAI_MODEL,
            provider_response_id=response_id,
            created_by=auth.id,
        )
        write_audit_event(
            connection,
            event_type="research.nonfiction.draft.generated",
            entity_type="nonfiction_draft",
            entity_id=draft_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "series_id": str(series_id), "model": ai.OPENAI_MODEL},
        )
        return _draft_response(connection, _draft_row(connection, project_id, draft_id))

@router.get("/drafts", response_model=list[NonfictionDraftResponse])
def list_nonfiction_drafts(
    workspace_id: UUID,
    project_id: UUID,
    auth: CurrentAuth,
    series_id: UUID | None = None,
) -> list[NonfictionDraftResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        if series_id:
            exists = connection.execute(
                text("SELECT 1 FROM nonfiction_draft_series WHERE project_id = :pid AND id = :id"),
                {"pid": project_id, "id": series_id},
            ).first()
            if exists is None:
                raise HTTPException(status_code=404, detail="Non-fiction draft series not found")
        if series_id is None:
            query = text(
                """SELECT d.id FROM nonfiction_drafts AS d WHERE d.project_id = :pid
                   ORDER BY d.created_at DESC LIMIT 100"""
            )
            params = {"pid": project_id}
        else:
            query = text(
                """SELECT d.id FROM nonfiction_drafts AS d WHERE d.project_id = :pid
                   AND d.series_id = :series_id ORDER BY d.created_at DESC LIMIT 100"""
            )
            params = {"pid": project_id, "series_id": series_id}
        rows = connection.execute(query, params).scalars().all()
        return [_draft_response(connection, _draft_row(connection, project_id, item)) for item in rows]


@router.post("/drafts/{draft_id}/revisions", response_model=NonfictionDraftResponse,
             status_code=status.HTTP_201_CREATED)
def revise_nonfiction_draft(
    workspace_id: UUID,
    project_id: UUID,
    draft_id: UUID,
    payload: NonfictionDraftEditRequest,
    auth: CurrentAuth,
) -> NonfictionDraftResponse:
    paragraphs = [
        {"text": item.text.strip(), "source_ids": [str(value) for value in item.source_ids]}
        for item in payload.paragraphs
    ]
    if any(len(set(item["source_ids"])) != len(item["source_ids"]) for item in paragraphs):
        raise HTTPException(status_code=422, detail="A paragraph cannot cite the same source more than once")
    if len(_draft_body(paragraphs)) > 120000:
        raise HTTPException(status_code=422, detail="The revised draft is too long")
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        original = _draft_row(connection, project_id, draft_id)
        source_ids = list(dict.fromkeys(UUID(value) for item in paragraphs for value in item["source_ids"]))
        _validate_sources(connection, project_id, source_ids)
        connection.execute(
            text("SELECT id FROM nonfiction_draft_series WHERE id = :id FOR UPDATE"),
            {"id": original["series_id"]},
        )
        revision_id = _store_draft(
            connection,
            project_id=project_id,
            series_id=original["series_id"],
            brief=original["brief"],
            research_run_id=original["research_run_id"],
            paragraphs=paragraphs,
            model="user-edited",
            provider_response_id=None,
            created_by=auth.id,
        )
        write_audit_event(
            connection,
            event_type="research.nonfiction.draft.revised",
            entity_type="nonfiction_draft",
            entity_id=revision_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "based_on": str(draft_id)},
        )
        return _draft_response(connection, _draft_row(connection, project_id, revision_id))


@router.get("/drafts/{draft_id}/diff", response_model=NonfictionDraftDiffResponse)
def diff_nonfiction_draft(
    workspace_id: UUID,
    project_id: UUID,
    draft_id: UUID,
    auth: CurrentAuth,
    against_version: int | None = None,
) -> NonfictionDraftDiffResponse:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        current = _draft_row(connection, project_id, draft_id)
        baseline_version = against_version if against_version is not None else current["version"] - 1
        baseline = connection.execute(
            text("SELECT paragraphs FROM nonfiction_drafts WHERE series_id = :series AND version = :version"),
            {"series": current["series_id"], "version": baseline_version},
        ).mappings().first()
    if baseline_version < 1 or baseline is None:
        raise HTTPException(status_code=404, detail="The requested comparison version was not found")
    diff = "".join(
        difflib.unified_diff(
            [line + "\n" for line in _draft_body(list(baseline["paragraphs"])).splitlines()],
            [line + "\n" for line in _draft_body(list(current["paragraphs"])).splitlines()],
            fromfile=f"draft-v{baseline_version}",
            tofile=f"draft-v{current['version']}",
        )
    )
    return NonfictionDraftDiffResponse(
        draft_id=draft_id,
        against_version=baseline_version,
        version=current["version"],
        unified_diff=diff,
    )


def _apply_approved_draft(connection, *, project, series, draft, actor_id: UUID) -> None:
    manuscript_id = project["manuscript_id"]
    user_edited = draft["model"] == "user-edited"
    note = (
        f"User-edited non-fiction draft v{draft['version']}"
        if user_edited
        else f"Approved non-fiction draft v{draft['version']}"
    )
    draft_origin = ActorKind.USER if user_edited else ActorKind.AI_AGENT
    if series["manuscript_node_id"] is None:
        chapter_id = uuid4()
        order_index = connection.execute(
            text(
                """SELECT COALESCE(MAX(order_index), -1) + 1 FROM manuscript_nodes
                   WHERE manuscript_id = :mid AND parent_id IS NULL"""
            ),
            {"mid": manuscript_id},
        ).scalar_one()
        chapter_node = ContainerNode(
            kind="chapter",
            id=chapter_id,
            parent_id=None,
            order_index=order_index,
            lifecycle=NodeLifecycle.APPROVED,
            payload=ContainerPayload(title=series["title"]),
            provenance=[Provenance(origin=ActorKind.USER, note="User-created non-fiction section")],
        )
        _write_node(
            connection,
            manuscript_id=manuscript_id,
            node=chapter_node,
            actor_id=actor_id,
            summary="Approved non-fiction section title",
            operation=RevisionOperation.CREATE,
        )
        connection.execute(
            text("UPDATE nonfiction_draft_series SET manuscript_node_id = :node_id WHERE id = :series_id"),
            {"node_id": chapter_id, "series_id": series["id"]},
        )
        series = {**series, "manuscript_node_id": chapter_id}
    chapter = connection.execute(
        text(
            "SELECT lock_record FROM manuscript_nodes WHERE manuscript_id = :mid AND id = :id FOR UPDATE"
        ),
        {"mid": manuscript_id, "id": series["manuscript_node_id"]},
    ).mappings().one()
    if chapter["lock_record"] is not None:
        raise HTTPException(status_code=409, detail="This manuscript chapter is locked")

    paragraph_rows = connection.execute(
        text(
            """SELECT p.sequence, p.manuscript_node_id, p.active, n.lock_record
               FROM nonfiction_series_paragraphs AS p JOIN manuscript_nodes AS n
                 ON n.manuscript_id = p.manuscript_id AND n.id = p.manuscript_node_id
               WHERE p.series_id = :series_id ORDER BY p.sequence FOR UPDATE OF p, n"""
        ),
        {"series_id": series["id"]},
    ).mappings().all()
    citation_rows = connection.execute(
        text(
            """SELECT c.paragraph_sequence, c.citation_sequence, c.source_id, c.manuscript_node_id,
                      c.active, n.lock_record
               FROM nonfiction_series_citations AS c JOIN manuscript_nodes AS n
                 ON n.manuscript_id = c.manuscript_id AND n.id = c.manuscript_node_id
               WHERE c.series_id = :series_id
               ORDER BY c.paragraph_sequence, c.citation_sequence FOR UPDATE OF c, n"""
        ),
        {"series_id": series["id"]},
    ).mappings().all()
    if any(row["active"] and row["lock_record"] is not None for row in [*paragraph_rows, *citation_rows]):
        raise HTTPException(status_code=409, detail="A paragraph or citation in this section is locked")

    paragraphs = list(draft["paragraphs"])
    source_ids = list(dict.fromkeys(UUID(source_id) for para in paragraphs for source_id in para["source_ids"]))
    sources = _validate_sources(connection, project["id"], source_ids)
    source_by_id = {row["id"]: row for row in sources}
    paragraph_by_sequence = {row["sequence"]: row for row in paragraph_rows}
    citation_by_key = {
        (row["paragraph_sequence"], row["citation_sequence"]): row for row in citation_rows
    }
    desired_citations: set[tuple[int, int]] = set()
    for paragraph_sequence, paragraph in enumerate(paragraphs, start=1):
        existing = paragraph_by_sequence.get(paragraph_sequence)
        paragraph_node_id = existing["manuscript_node_id"] if existing else uuid4()
        text_node = TextNode(
            kind="paragraph",
            id=paragraph_node_id,
            parent_id=series["manuscript_node_id"],
            order_index=paragraph_sequence - 1,
            lifecycle=NodeLifecycle.APPROVED,
            payload=TextPayload(text=paragraph["text"]),
            provenance=[Provenance(origin=draft_origin, note=note)],
        )
        _write_node(
            connection,
            manuscript_id=manuscript_id,
            node=text_node,
            actor_id=actor_id,
            summary=note,
            operation=(RevisionOperation.EDIT if user_edited else RevisionOperation.REGENERATE)
            if existing
            else RevisionOperation.CREATE,
        )
        if existing:
            connection.execute(
                text(
                    "UPDATE nonfiction_series_paragraphs SET active = TRUE "
                    "WHERE series_id = :series_id AND sequence = :sequence"
                ),
                {"series_id": series["id"], "sequence": paragraph_sequence},
            )
        else:
            connection.execute(
                text(
                    """INSERT INTO nonfiction_series_paragraphs
                       (project_id, series_id, manuscript_id, sequence, manuscript_node_id, active)
                       VALUES (:project_id, :series_id, :manuscript_id, :sequence, :node_id, TRUE)"""
                ),
                {
                    "project_id": project["id"],
                    "series_id": series["id"],
                    "manuscript_id": manuscript_id,
                    "sequence": paragraph_sequence,
                    "node_id": paragraph_node_id,
                },
            )

        for citation_sequence, source_id_text in enumerate(paragraph["source_ids"], start=1):
            source_id = UUID(source_id_text)
            citation_key = (paragraph_sequence, citation_sequence)
            old_citation = citation_by_key.get(citation_key)
            citation_node_id = old_citation["manuscript_node_id"] if old_citation else uuid4()
            source = source_by_id[source_id]
            citation_node = CitationNode(
                kind="citation",
                id=citation_node_id,
                parent_id=paragraph_node_id,
                order_index=citation_sequence - 1,
                lifecycle=NodeLifecycle.APPROVED,
                payload=CitationPayload(
                    source_id=source_id,
                    locator=source["locator"],
                    display_text=source["title"][:500],
                ),
                provenance=[Provenance(origin=draft_origin, note=note)],
            )
            _write_node(
                connection,
                manuscript_id=manuscript_id,
                node=citation_node,
                actor_id=actor_id,
                summary=f"Approved evidence citation for paragraph {paragraph_sequence}",
                operation=(RevisionOperation.EDIT if user_edited else RevisionOperation.REGENERATE)
                if old_citation
                else RevisionOperation.CREATE,
            )
            if old_citation:
                connection.execute(
                    text(
                        """UPDATE nonfiction_series_citations
                           SET source_id = :source_id, active = TRUE
                           WHERE series_id = :series_id AND paragraph_sequence = :paragraph_sequence
                             AND citation_sequence = :citation_sequence"""
                    ),
                    {
                        "source_id": source_id,
                        "series_id": series["id"],
                        "paragraph_sequence": paragraph_sequence,
                        "citation_sequence": citation_sequence,
                    },
                )
            else:
                connection.execute(
                    text(
                        """INSERT INTO nonfiction_series_citations
                           (project_id, series_id, manuscript_id, paragraph_sequence, citation_sequence,
                            source_id, manuscript_node_id, active)
                           VALUES (:project_id, :series_id, :manuscript_id, :paragraph_sequence,
                                   :citation_sequence, :source_id, :node_id, TRUE)"""
                    ),
                    {
                        "project_id": project["id"],
                        "series_id": series["id"],
                        "manuscript_id": manuscript_id,
                        "paragraph_sequence": paragraph_sequence,
                        "citation_sequence": citation_sequence,
                        "source_id": source_id,
                        "node_id": citation_node_id,
                    },
                )
            desired_citations.add(citation_key)

    for old in citation_rows:
        key = (old["paragraph_sequence"], old["citation_sequence"])
        if old["active"] and key not in desired_citations:
            _archive_node(
                connection,
                manuscript_id=manuscript_id,
                node_id=old["manuscript_node_id"],
                actor_id=actor_id,
                summary=f"Archived superseded citation after approving draft v{draft['version']}",
            )
            connection.execute(
                text(
                    """UPDATE nonfiction_series_citations SET active = FALSE
                       WHERE series_id = :series_id AND paragraph_sequence = :paragraph_sequence
                         AND citation_sequence = :citation_sequence"""
                ),
                {
                    "series_id": series["id"],
                    "paragraph_sequence": old["paragraph_sequence"],
                    "citation_sequence": old["citation_sequence"],
                },
            )

    for old in paragraph_rows:
        if old["active"] and old["sequence"] > len(paragraphs):
            _archive_node(
                connection,
                manuscript_id=manuscript_id,
                node_id=old["manuscript_node_id"],
                actor_id=actor_id,
                summary=f"Archived superseded paragraph after approving draft v{draft['version']}",
            )
            connection.execute(
                text(
                    """UPDATE nonfiction_series_paragraphs SET active = FALSE
                       WHERE series_id = :series_id AND sequence = :sequence"""
                ),
                {"series_id": series["id"], "sequence": old["sequence"]},
            )


@router.post("/drafts/{draft_id}/review", response_model=NonfictionDraftResponse)
def review_nonfiction_draft(
    workspace_id: UUID,
    project_id: UUID,
    draft_id: UUID,
    payload: NonfictionReviewRequest,
    auth: CurrentAuth,
) -> NonfictionDraftResponse:
    now = utc_now()
    with engine.begin() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        draft = connection.execute(
            text("SELECT * FROM nonfiction_drafts WHERE project_id = :pid AND id = :id FOR UPDATE"),
            {"pid": project_id, "id": draft_id},
        ).mappings().first()
        if draft is None:
            raise HTTPException(status_code=404, detail="Non-fiction draft not found")
        if connection.execute(
            text("SELECT 1 FROM nonfiction_draft_reviews WHERE draft_id = :id"), {"id": draft_id}
        ).first():
            raise HTTPException(status_code=409, detail="This non-fiction draft has already been reviewed")
        series = connection.execute(
            text("SELECT * FROM nonfiction_draft_series WHERE id = :id FOR UPDATE"),
            {"id": draft["series_id"]},
        ).mappings().one()
        if payload.decision == "approved":
            _apply_approved_draft(connection, project=project, series=series, draft=draft, actor_id=auth.id)
            connection.execute(
                text("UPDATE manuscripts SET updated_at = :now WHERE id = :id"),
                {"now": now, "id": project["manuscript_id"]},
            )
            connection.execute(
                text("UPDATE projects SET updated_at = :now WHERE id = :id"),
                {"now": now, "id": project_id},
            )
        connection.execute(
            text(
                """INSERT INTO nonfiction_draft_reviews
                   (id, draft_id, reviewer_id, decision, comment, created_at)
                   VALUES (:id, :draft_id, :reviewer, :decision, :comment, :created_at)"""
            ),
            {
                "id": uuid4(),
                "draft_id": draft_id,
                "reviewer": auth.id,
                "decision": payload.decision,
                "comment": payload.comment,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type=f"research.nonfiction.draft.{payload.decision}",
            entity_type="nonfiction_draft",
            entity_id=draft_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "version": draft["version"]},
        )
        return _draft_response(connection, _draft_row(connection, project_id, draft_id))

