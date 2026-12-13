"""Project-scoped fiction outlines, chapter drafts, review, and manuscript history."""

from __future__ import annotations

import difflib
import hashlib
import json
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from studio.auth.router import CurrentAuth
from studio.database import engine, utc_now, write_audit_event
from studio.fiction import ai
from studio.fiction.models import (
    FictionChapterDraftEditRequest,
    FictionChapterDraftRequest,
    FictionDraftDiffResponse,
    FictionDraftResponse,
    FictionOutlineChapterResponse,
    FictionOutlineEditRequest,
    FictionOutlineRequest,
    FictionOutlineResponse,
    FictionReviewRequest,
)
from studio.manuscript.models import (
    ActorKind,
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
from studio.workspaces.access import require_editor_role, workspace_role

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction",
    tags=["fiction"],
)


def _project(connection, workspace_id: UUID, project_id: UUID, user_id: UUID, *, edit: bool = False):
    role = workspace_role(connection, workspace_id, user_id)
    if edit:
        require_editor_role(role)
    row = connection.execute(
        text(
            """SELECT p.id, p.workspace_id, p.manuscript_id, p.name, m.language, m.genre
               FROM projects AS p
               JOIN manuscripts AS m ON m.id = p.manuscript_id
               WHERE p.id = :project_id AND p.workspace_id = :workspace_id
                 AND p.archived_at IS NULL"""
        ),
        {"project_id": project_id, "workspace_id": workspace_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if row["genre"] != "fiction":
        raise HTTPException(status_code=409, detail="The fiction studio requires a fiction project")
    return row


def _handle_ai_error(error: RuntimeError) -> None:
    if isinstance(error, ai.AIConfigurationError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI writing is not configured. Set OPENAI_API_KEY to enable generation.",
        ) from error
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="The writing model could not return a valid result. Please try again.",
    ) from error


def _outline_row(connection, project_id: UUID, outline_id: UUID):
    row = connection.execute(
        text(
            """SELECT o.*, r.decision AS review_decision, r.comment AS review_comment
               FROM fiction_outlines AS o
               LEFT JOIN fiction_outline_reviews AS r ON r.outline_id = o.id
               WHERE o.project_id = :project_id AND o.id = :outline_id"""
        ),
        {"project_id": project_id, "outline_id": outline_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Fiction outline not found")
    return row


def _outline_chapter_rows(connection, outline_id: UUID):
    return connection.execute(
        text(
            """SELECT id, sequence, title, synopsis, viewpoint, setting, emotional_beat,
                      target_word_count, manuscript_node_id
               FROM fiction_outline_chapters WHERE outline_id = :outline_id
               ORDER BY sequence"""
        ),
        {"outline_id": outline_id},
    ).mappings().all()


def _outline_response(connection, row) -> FictionOutlineResponse:
    chapters = [FictionOutlineChapterResponse(**item) for item in _outline_chapter_rows(connection, row["id"])]
    return FictionOutlineResponse(**row, chapters=chapters)


def _body(paragraphs: list[str]) -> str:
    return "\n\n".join(paragraph.strip() for paragraph in paragraphs if paragraph.strip())


def _draft_response(row) -> FictionDraftResponse:
    paragraphs = list(row["paragraphs"])
    return FictionDraftResponse(
        id=row["id"],
        outline_chapter_id=row["outline_chapter_id"],
        version=row["version"],
        paragraphs=paragraphs,
        body=_body(paragraphs),
        body_sha256=row["body_sha256"],
        model=row["model"],
        provider_response_id=row["provider_response_id"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        review_decision=row.get("review_decision"),
        review_comment=row.get("review_comment"),
    )


def _draft_row(connection, chapter_id: UUID, draft_id: UUID):
    row = connection.execute(
        text(
            """SELECT d.*, r.decision AS review_decision, r.comment AS review_comment
               FROM fiction_chapter_drafts AS d
               LEFT JOIN fiction_chapter_reviews AS r ON r.draft_id = d.id
               WHERE d.outline_chapter_id = :chapter_id AND d.id = :draft_id"""
        ),
        {"chapter_id": chapter_id, "draft_id": draft_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Chapter draft not found")
    return row


def _create_node_revision(
    connection,
    *,
    manuscript_id: UUID,
    node: ContainerNode | TextNode,
    actor_id: UUID,
    operation: RevisionOperation,
    change_summary: str,
) -> UUID:
    previous = connection.execute(
        text(
            """SELECT id, sequence FROM manuscript_node_revisions
               WHERE manuscript_id = :manuscript_id AND node_id = :node_id
               ORDER BY sequence DESC LIMIT 1"""
        ),
        {"manuscript_id": manuscript_id, "node_id": node.id},
    ).mappings().first()
    sequence = previous["sequence"] + 1 if previous else 1
    revision_id = uuid4()
    connection.execute(
        text(
            """INSERT INTO manuscript_node_revisions
               (manuscript_id, node_id, id, sequence, parent_revision_id, created_at, actor,
                operation, change_summary, content_sha256, snapshot)
               VALUES (:manuscript_id, :node_id, :id, :sequence, :parent_revision_id, :created_at,
                       CAST(:actor AS JSONB), :operation, :change_summary, :content_sha256,
                       CAST(:snapshot AS JSONB))"""
        ),
        {
            "manuscript_id": manuscript_id,
            "node_id": node.id,
            "id": revision_id,
            "sequence": sequence,
            "parent_revision_id": previous["id"] if previous else None,
            "created_at": utc_now(),
            "actor": json.dumps({"kind": "user", "id": str(actor_id)}, separators=(",", ":")),
            "operation": operation.value,
            "change_summary": change_summary,
            "content_sha256": canonical_node_hash(node),
            "snapshot": json.dumps(node.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")),
        },
    )
    return revision_id


def _record_node_approval(
    connection, *, manuscript_id: UUID, node_id: UUID, revision_id: UUID, actor_id: UUID
) -> None:
    connection.execute(
        text(
            """INSERT INTO manuscript_approvals
               (manuscript_id, node_id, id, revision_id, status, actor_id, decided_at)
               VALUES (:manuscript_id, :node_id, :id, :revision_id, 'approved', :actor_id, :decided_at)"""
        ),
        {
            "manuscript_id": manuscript_id,
            "node_id": node_id,
            "id": uuid4(),
            "revision_id": revision_id,
            "actor_id": actor_id,
            "decided_at": utc_now(),
        },
    )


def _insert_manuscript_node(connection, *, manuscript_id: UUID, node: ContainerNode | TextNode) -> None:
    connection.execute(
        text(
            """INSERT INTO manuscript_nodes
               (manuscript_id, id, parent_id, kind, order_index, lifecycle, payload, style,
                provenance, lock_record)
               VALUES (:manuscript_id, :id, :parent_id, :kind, :order_index, :lifecycle,
                       CAST(:payload AS JSONB), CAST(:style AS JSONB), CAST(:provenance AS JSONB), NULL)"""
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
            "provenance": json.dumps([item.model_dump(mode="json") for item in node.provenance], ensure_ascii=False),
        },
    )


def _write_current_text_node(
    connection,
    *,
    manuscript_id: UUID,
    node: TextNode,
) -> None:
    payload = json.dumps(node.payload.model_dump(mode="json"), ensure_ascii=False)
    style = json.dumps(node.style.model_dump(mode="json"), ensure_ascii=False)
    provenance = json.dumps([item.model_dump(mode="json") for item in node.provenance], ensure_ascii=False)
    exists = connection.execute(
        text("SELECT 1 FROM manuscript_nodes WHERE manuscript_id = :manuscript_id AND id = :id"),
        {"manuscript_id": manuscript_id, "id": node.id},
    ).first()
    if exists:
        connection.execute(
            text(
                """UPDATE manuscript_nodes SET parent_id = :parent_id, order_index = :order_index,
                   lifecycle = :lifecycle, payload = CAST(:payload AS JSONB), style = CAST(:style AS JSONB),
                   provenance = CAST(:provenance AS JSONB)
                   WHERE manuscript_id = :manuscript_id AND id = :id"""
            ),
            {
                "manuscript_id": manuscript_id,
                "id": node.id,
                "parent_id": node.parent_id,
                "order_index": node.order_index,
                "lifecycle": node.lifecycle.value,
                "payload": payload,
                "style": style,
                "provenance": provenance,
            },
        )
    else:
        _insert_manuscript_node(connection, manuscript_id=manuscript_id, node=node)


def _apply_approved_draft(
    connection,
    *,
    chapter_row,
    draft_row,
    manuscript_id: UUID,
    actor_id: UUID,
) -> None:
    chapter_node = connection.execute(
        text(
            """SELECT id, lock_record FROM manuscript_nodes
               WHERE manuscript_id = :manuscript_id AND id = :node_id FOR UPDATE"""
        ),
        {"manuscript_id": manuscript_id, "node_id": chapter_row["manuscript_node_id"]},
    ).mappings().first()
    if chapter_node is None:
        raise HTTPException(status_code=409, detail="Approved outline chapter is missing from the manuscript")
    if chapter_node["lock_record"] is not None:
        raise HTTPException(status_code=409, detail="This chapter is locked")

    mappings = connection.execute(
        text(
            """SELECT cp.sequence, cp.manuscript_node_id, cp.active, n.lock_record
               FROM fiction_chapter_paragraphs AS cp
               JOIN manuscript_nodes AS n
                 ON n.manuscript_id = cp.manuscript_id AND n.id = cp.manuscript_node_id
               WHERE cp.outline_chapter_id = :chapter_id
               ORDER BY cp.sequence FOR UPDATE OF cp, n"""
        ),
        {"chapter_id": chapter_row["id"]},
    ).mappings().all()
    by_sequence = {item["sequence"]: item for item in mappings}
    if any(item["lock_record"] is not None for item in mappings if item["active"]):
        raise HTTPException(status_code=409, detail="A paragraph in this chapter is locked")

    paragraphs = list(draft_row["paragraphs"])
    user_edited = draft_row["model"] == "user-edited"
    model_note = (
        f"User-edited fiction chapter draft v{draft_row['version']}"
        if user_edited
        else f"OpenAI {draft_row['model']} chapter draft v{draft_row['version']}"
    )
    origin = ActorKind.USER if user_edited else ActorKind.AI_AGENT
    for sequence, paragraph in enumerate(paragraphs, start=1):
        mapped = by_sequence.get(sequence)
        node_id = mapped["manuscript_node_id"] if mapped else uuid4()
        node = TextNode(
            kind="paragraph",
            id=node_id,
            parent_id=chapter_row["manuscript_node_id"],
            order_index=sequence - 1,
            lifecycle=NodeLifecycle.APPROVED,
            payload=TextPayload(text=paragraph),
            provenance=[Provenance(origin=origin, note=model_note)],
        )
        _write_current_text_node(connection, manuscript_id=manuscript_id, node=node)
        revision_id = _create_node_revision(
            connection,
            manuscript_id=manuscript_id,
            node=node,
            actor_id=actor_id,
            operation=(
                RevisionOperation.EDIT if user_edited else RevisionOperation.REGENERATE
            ) if mapped else RevisionOperation.CREATE,
            change_summary=f"Approved fiction chapter draft v{draft_row['version']}",
        )
        _record_node_approval(
            connection,
            manuscript_id=manuscript_id,
            node_id=node_id,
            revision_id=revision_id,
            actor_id=actor_id,
        )
        if mapped:
            connection.execute(
                text(
                    """UPDATE fiction_chapter_paragraphs SET active = TRUE
                       WHERE outline_chapter_id = :chapter_id AND sequence = :sequence"""
                ),
                {"chapter_id": chapter_row["id"], "sequence": sequence},
            )
        else:
            connection.execute(
                text(
                    """INSERT INTO fiction_chapter_paragraphs
                       (outline_chapter_id, manuscript_id, sequence, manuscript_node_id, active)
                       VALUES (:chapter_id, :manuscript_id, :sequence, :node_id, TRUE)"""
                ),
                {
                    "chapter_id": chapter_row["id"],
                    "manuscript_id": manuscript_id,
                    "sequence": sequence,
                    "node_id": node_id,
                },
            )

    for mapped in mappings:
        if not mapped["active"] or mapped["sequence"] <= len(paragraphs):
            continue
        node_row = connection.execute(
            text(
                """SELECT id, parent_id, order_index, payload, style, provenance
                   FROM manuscript_nodes WHERE manuscript_id = :manuscript_id AND id = :id FOR UPDATE"""
            ),
            {"manuscript_id": manuscript_id, "id": mapped["manuscript_node_id"]},
        ).mappings().one()
        node = TextNode(
            kind="paragraph",
            id=node_row["id"],
            parent_id=node_row["parent_id"],
            order_index=node_row["order_index"],
            lifecycle=NodeLifecycle.ARCHIVED,
            payload=TextPayload(**node_row["payload"]),
            style=StyleReference(**node_row["style"]),
            provenance=[Provenance(**item) for item in node_row["provenance"]],
        )
        connection.execute(
            text(
                """UPDATE manuscript_nodes SET lifecycle = 'archived',
                       provenance = CAST(:provenance AS JSONB)
                   WHERE manuscript_id = :manuscript_id AND id = :id"""
            ),
            {
                "manuscript_id": manuscript_id,
                "id": node.id,
                "provenance": json.dumps([item.model_dump(mode="json") for item in node.provenance]),
            },
        )
        _create_node_revision(
            connection,
            manuscript_id=manuscript_id,
            node=node,
            actor_id=actor_id,
            operation=RevisionOperation.EDIT,
            change_summary=f"Archived paragraph after approving fiction chapter draft v{draft_row['version']}",
        )
        connection.execute(
            text(
                """UPDATE fiction_chapter_paragraphs SET active = FALSE
                   WHERE outline_chapter_id = :chapter_id AND sequence = :sequence"""
            ),
            {"chapter_id": chapter_row["id"], "sequence": mapped["sequence"]},
        )


@router.post("/outlines", response_model=FictionOutlineResponse, status_code=status.HTTP_201_CREATED)
def generate_outline(
    workspace_id: UUID,
    project_id: UUID,
    payload: FictionOutlineRequest,
    auth: CurrentAuth,
) -> FictionOutlineResponse:
    with engine.connect() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
    try:
        generated, provider_response_id = ai.generate_outline(
            {
                "book_title": project["name"],
                "language": project["language"],
                "brief": payload.brief,
                "tone": payload.tone,
                "audience": payload.audience,
                "target_chapter_count": payload.target_chapter_count,
                "target_words_per_chapter": payload.target_words_per_chapter,
            }
        )
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    if len(generated.chapters) != payload.target_chapter_count:
        raise HTTPException(status_code=502, detail="The writing model returned the wrong number of chapters")
    now = utc_now()
    outline_id = uuid4()
    try:
        with engine.begin() as connection:
            project = _project(connection, workspace_id, project_id, auth.id, edit=True)
            connection.execute(
                text("SELECT id FROM projects WHERE id = :project_id FOR UPDATE"),
                {"project_id": project_id},
            )
            version = connection.execute(
                text("SELECT COALESCE(MAX(version), 0) + 1 FROM fiction_outlines WHERE project_id = :project_id"),
                {"project_id": project_id},
            ).scalar_one()
            connection.execute(
                text(
                    """UPDATE fiction_outlines SET status = 'superseded'
                       WHERE project_id = :project_id AND status = 'draft'"""
                ),
                {"project_id": project_id},
            )
            connection.execute(
                text(
                    """INSERT INTO fiction_outlines
                       (id, project_id, version, title, premise, brief, language, model, status, created_by, created_at)
                       VALUES (:id, :project_id, :version, :title, :premise, :brief, :language,
                               :model, 'draft', :created_by, :created_at)"""
                ),
                {
                    "id": outline_id,
                    "project_id": project_id,
                    "version": version,
                    "title": generated.title,
                    "premise": generated.premise,
                    "brief": payload.brief,
                    "language": project["language"],
                    "model": ai.OPENAI_MODEL,
                    "created_by": auth.id,
                    "created_at": now,
                },
            )
            for sequence, chapter in enumerate(generated.chapters, start=1):
                connection.execute(
                    text(
                        """INSERT INTO fiction_outline_chapters
                           (id, outline_id, manuscript_id, sequence, title, synopsis, viewpoint, setting,
                            emotional_beat, target_word_count)
                           VALUES (:id, :outline_id, :manuscript_id, :sequence, :title, :synopsis, :viewpoint,
                                   :setting, :emotional_beat, :target_word_count)"""
                    ),
                    {
                        "id": uuid4(),
                        "outline_id": outline_id,
                        "manuscript_id": project["manuscript_id"],
                        "sequence": sequence,
                        **chapter.model_dump(),
                    },
                )
            write_audit_event(
                connection,
                event_type="fiction.outline.generated",
                entity_type="fiction_outline",
                entity_id=outline_id,
                actor_id=auth.id,
                workspace_id=workspace_id,
                details={
                    "project_id": str(project_id),
                    "version": version,
                    "chapter_count": len(generated.chapters),
                    "model": ai.OPENAI_MODEL,
                    "provider_response_id": provider_response_id,
                },
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="The outline changed concurrently; retry the request") from exc
    with engine.connect() as connection:
        return _outline_response(connection, _outline_row(connection, project_id, outline_id))


@router.get("/outlines", response_model=list[FictionOutlineResponse])
def list_outlines(workspace_id: UUID, project_id: UUID, auth: CurrentAuth) -> list[FictionOutlineResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        rows = connection.execute(
            text(
                """SELECT o.id FROM fiction_outlines AS o
                   WHERE o.project_id = :project_id ORDER BY o.version DESC LIMIT 50"""
            ),
            {"project_id": project_id},
        ).mappings().all()
        return [
            _outline_response(connection, _outline_row(connection, project_id, row["id"])) for row in rows
        ]


@router.post("/outlines/{outline_id}/revisions", response_model=FictionOutlineResponse, status_code=201)
def revise_outline(
    workspace_id: UUID,
    project_id: UUID,
    outline_id: UUID,
    payload: FictionOutlineEditRequest,
    auth: CurrentAuth,
) -> FictionOutlineResponse:
    now = utc_now()
    new_outline_id = uuid4()
    with engine.begin() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        original = _outline_row(connection, project_id, outline_id)
        connection.execute(
            text("SELECT id FROM projects WHERE id = :project_id FOR UPDATE"),
            {"project_id": project_id},
        )
        version = connection.execute(
            text("SELECT COALESCE(MAX(version), 0) + 1 FROM fiction_outlines WHERE project_id = :project_id"),
            {"project_id": project_id},
        ).scalar_one()
        connection.execute(
            text("UPDATE fiction_outlines SET status = 'superseded' WHERE id = :id AND status = 'draft'"),
            {"id": outline_id},
        )
        connection.execute(
            text(
                """INSERT INTO fiction_outlines
                   (id, project_id, version, title, premise, brief, language, model, status, created_by, created_at)
                   VALUES (:id, :project_id, :version, :title, :premise, :brief, :language,
                           'user-edited', 'draft', :created_by, :created_at)"""
            ),
            {
                "id": new_outline_id,
                "project_id": project_id,
                "version": version,
                "title": payload.title,
                "premise": payload.premise,
                "brief": original["brief"],
                "language": original["language"],
                "created_by": auth.id,
                "created_at": now,
            },
        )
        for sequence, chapter in enumerate(payload.chapters, start=1):
            connection.execute(
                text(
                    """INSERT INTO fiction_outline_chapters
                       (id, outline_id, manuscript_id, sequence, title, synopsis, viewpoint, setting,
                        emotional_beat, target_word_count)
                       VALUES (:id, :outline_id, :manuscript_id, :sequence, :title, :synopsis, :viewpoint,
                               :setting, :emotional_beat, :target_word_count)"""
                ),
                {
                    "id": uuid4(),
                    "outline_id": new_outline_id,
                    "manuscript_id": project["manuscript_id"],
                    "sequence": sequence,
                    **chapter.model_dump(),
                },
            )
        write_audit_event(
            connection,
            event_type="fiction.outline.revised",
            entity_type="fiction_outline",
            entity_id=new_outline_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "previous_outline_id": str(outline_id), "version": version},
        )
    with engine.connect() as connection:
        return _outline_response(connection, _outline_row(connection, project_id, new_outline_id))


@router.post("/outlines/{outline_id}/review", response_model=FictionOutlineResponse)
def review_outline(
    workspace_id: UUID,
    project_id: UUID,
    outline_id: UUID,
    payload: FictionReviewRequest,
    auth: CurrentAuth,
) -> FictionOutlineResponse:
    now = utc_now()
    with engine.begin() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        connection.execute(
            text("SELECT id FROM fiction_outlines WHERE id = :id FOR UPDATE"), {"id": outline_id}
        )
        outline = _outline_row(connection, project_id, outline_id)
        if outline["status"] != "draft":
            raise HTTPException(status_code=409, detail="Only a draft outline can be reviewed")
        if payload.decision == "approved":
            existing_order = connection.execute(
                text(
                    """SELECT COALESCE(MAX(order_index), -1) + 1 FROM manuscript_nodes
                       WHERE manuscript_id = :manuscript_id AND parent_id IS NULL"""
                ),
                {"manuscript_id": project["manuscript_id"]},
            ).scalar_one()
            for chapter in _outline_chapter_rows(connection, outline_id):
                node = ContainerNode(
                    kind="chapter",
                    order_index=existing_order + chapter["sequence"] - 1,
                    lifecycle=NodeLifecycle.APPROVED,
                    payload=ContainerPayload(title=chapter["title"], summary=chapter["synopsis"]),
                    provenance=[
                        Provenance(
                            origin=ActorKind.AI_AGENT,
                            note=f"Approved fiction outline v{outline['version']}",
                        )
                    ],
                )
                _insert_manuscript_node(connection, manuscript_id=project["manuscript_id"], node=node)
                revision_id = _create_node_revision(
                    connection,
                    manuscript_id=project["manuscript_id"],
                    node=node,
                    actor_id=auth.id,
                    operation=RevisionOperation.CREATE,
                    change_summary="Approved chapter outline",
                )
                connection.execute(
                    text(
                        """UPDATE fiction_outline_chapters SET manuscript_node_id = :node_id
                           WHERE id = :chapter_id"""
                    ),
                    {"node_id": node.id, "chapter_id": chapter["id"]},
                )
                _record_node_approval(
                    connection,
                    manuscript_id=project["manuscript_id"],
                    node_id=node.id,
                    revision_id=revision_id,
                    actor_id=auth.id,
                )
            connection.execute(
                text("UPDATE manuscripts SET updated_at = :now WHERE id = :id"),
                {"now": now, "id": project["manuscript_id"]},
            )
        connection.execute(
            text("UPDATE fiction_outlines SET status = :decision WHERE id = :id"),
            {"decision": payload.decision, "id": outline_id},
        )
        connection.execute(
            text(
                """INSERT INTO fiction_outline_reviews
                   (id, outline_id, reviewer_id, decision, comment, created_at)
                   VALUES (:id, :outline_id, :reviewer_id, :decision, :comment, :created_at)"""
            ),
            {
                "id": uuid4(),
                "outline_id": outline_id,
                "reviewer_id": auth.id,
                "decision": payload.decision,
                "comment": payload.comment,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type=f"fiction.outline.{payload.decision}",
            entity_type="fiction_outline",
            entity_id=outline_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "version": outline["version"]},
        )
    with engine.connect() as connection:
        return _outline_response(connection, _outline_row(connection, project_id, outline_id))


@router.post("/chapters/{chapter_id}/drafts", response_model=FictionDraftResponse, status_code=201)
def generate_chapter_draft(
    workspace_id: UUID,
    project_id: UUID,
    chapter_id: UUID,
    payload: FictionChapterDraftRequest,
    auth: CurrentAuth,
) -> FictionDraftResponse:
    with engine.connect() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        chapter = connection.execute(
            text(
                """SELECT c.*, o.title AS book_title, o.premise, o.brief, o.language,
                          o.status AS outline_status, o.version AS outline_version,
                          o.project_id, n.lock_record
                   FROM fiction_outline_chapters AS c
                   JOIN fiction_outlines AS o ON o.id = c.outline_id
                   LEFT JOIN manuscript_nodes AS n
                     ON n.manuscript_id = c.manuscript_id AND n.id = c.manuscript_node_id
                   WHERE c.id = :chapter_id AND o.project_id = :project_id"""
            ),
            {"chapter_id": chapter_id, "project_id": project_id},
        ).mappings().first()
        if chapter is None:
            raise HTTPException(status_code=404, detail="Fiction outline chapter not found")
        if chapter["outline_status"] != "approved" or chapter["manuscript_node_id"] is None:
            raise HTTPException(status_code=409, detail="Approve the outline before drafting chapters")
        if chapter["lock_record"] is not None:
            raise HTTPException(status_code=409, detail="This chapter is locked")
        continuity: list[dict[str, str]] = []
        if payload.include_previous_chapters:
            earlier = connection.execute(
                text(
                    """SELECT c.sequence, c.title, c.manuscript_node_id
                       FROM fiction_outline_chapters AS c
                       WHERE c.outline_id = (SELECT outline_id FROM fiction_outline_chapters WHERE id = :chapter_id)
                         AND c.sequence < :sequence AND c.manuscript_node_id IS NOT NULL
                       ORDER BY c.sequence DESC LIMIT 3"""
                ),
                {"chapter_id": chapter_id, "sequence": chapter["sequence"]},
            ).mappings().all()
            for previous in reversed(earlier):
                rows = connection.execute(
                    text(
                        """SELECT payload->>'text' AS text FROM manuscript_nodes
                           WHERE manuscript_id = :manuscript_id AND parent_id = :parent_id
                             AND kind = 'paragraph' AND lifecycle = 'approved'
                           ORDER BY order_index"""
                    ),
                    {"manuscript_id": project["manuscript_id"], "parent_id": previous["manuscript_node_id"]},
                ).mappings().all()
                body = _body([row["text"] for row in rows])
                if body:
                    continuity.append({"chapter_title": previous["title"], "approved_text": body[-8000:]})
    request_payload = {
        "book_title": chapter["book_title"],
        "premise": chapter["premise"],
        "language": chapter["language"],
        "chapter_number": chapter["sequence"],
        "chapter_title": chapter["title"],
        "chapter_synopsis": chapter["synopsis"],
        "viewpoint": chapter["viewpoint"],
        "setting": chapter["setting"],
        "emotional_beat": chapter["emotional_beat"],
        "target_word_count": chapter["target_word_count"],
        "editor_direction": payload.direction,
        "approved_previous_chapters": continuity,
    }
    try:
        generated, provider_response_id = ai.generate_chapter(request_payload)
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    if not _body(generated.paragraphs) or sum(len(item) for item in generated.paragraphs) > 75000:
        raise HTTPException(status_code=502, detail="The writing model returned an invalid chapter length")
    now = utc_now()
    draft_id = uuid4()
    paragraphs_json = json.dumps(generated.paragraphs, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(_body(generated.paragraphs).encode("utf-8")).hexdigest()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        current_chapter = connection.execute(
            text(
                """SELECT n.lock_record FROM fiction_outline_chapters AS c
                   JOIN fiction_outlines AS o ON o.id = c.outline_id
                   JOIN manuscript_nodes AS n
                     ON n.manuscript_id = c.manuscript_id AND n.id = c.manuscript_node_id
                   WHERE c.id = :chapter_id AND o.project_id = :project_id FOR UPDATE OF c, n"""
            ),
            {"chapter_id": chapter_id, "project_id": project_id},
        ).mappings().first()
        if current_chapter is None:
            raise HTTPException(status_code=404, detail="Fiction outline chapter not found")
        if current_chapter["lock_record"] is not None:
            raise HTTPException(status_code=409, detail="This chapter is locked")
        version = connection.execute(
            text(
                """SELECT COALESCE(MAX(version), 0) + 1
                   FROM fiction_chapter_drafts WHERE outline_chapter_id = :chapter_id"""
            ),
            {"chapter_id": chapter_id},
        ).scalar_one()
        connection.execute(
            text(
                """INSERT INTO fiction_chapter_drafts
                   (id, outline_chapter_id, version, paragraphs, body_sha256, model,
                    provider_response_id, created_by, created_at)
                   VALUES (:id, :chapter_id, :version, CAST(:paragraphs AS JSONB), :body_sha256,
                           :model, :provider_response_id, :created_by, :created_at)"""
            ),
            {
                "id": draft_id,
                "chapter_id": chapter_id,
                "version": version,
                "paragraphs": paragraphs_json,
                "body_sha256": digest,
                "model": ai.OPENAI_MODEL,
                "provider_response_id": provider_response_id,
                "created_by": auth.id,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type="fiction.chapter.draft.generated",
            entity_type="fiction_chapter_draft",
            entity_id=draft_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={
                "project_id": str(project_id),
                "chapter_id": str(chapter_id),
                "version": version,
                "model": ai.OPENAI_MODEL,
                "provider_response_id": provider_response_id,
            },
        )
    with engine.connect() as connection:
        return _draft_response(_draft_row(connection, chapter_id, draft_id))


@router.put(
    "/chapters/{chapter_id}/drafts/{draft_id}/revision",
    response_model=FictionDraftResponse,
    status_code=status.HTTP_201_CREATED,
)
def edit_chapter_draft(
    workspace_id: UUID,
    project_id: UUID,
    chapter_id: UUID,
    draft_id: UUID,
    payload: FictionChapterDraftEditRequest,
    auth: CurrentAuth,
) -> FictionDraftResponse:
    now = utc_now()
    revision_id = uuid4()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        chapter = connection.execute(
            text(
                """SELECT c.id FROM fiction_outline_chapters AS c
                   JOIN fiction_outlines AS o ON o.id = c.outline_id
                   WHERE c.id = :chapter_id AND o.project_id = :project_id FOR UPDATE OF c"""
            ),
            {"chapter_id": chapter_id, "project_id": project_id},
        ).first()
        if chapter is None:
            raise HTTPException(status_code=404, detail="Fiction outline chapter not found")
        source = connection.execute(
            text(
                """SELECT id FROM fiction_chapter_drafts
                   WHERE id = :draft_id AND outline_chapter_id = :chapter_id FOR UPDATE"""
            ),
            {"draft_id": draft_id, "chapter_id": chapter_id},
        ).first()
        if source is None:
            raise HTTPException(status_code=404, detail="Chapter draft not found")
        version = connection.execute(
            text(
                """SELECT COALESCE(MAX(version), 0) + 1
                   FROM fiction_chapter_drafts WHERE outline_chapter_id = :chapter_id"""
            ),
            {"chapter_id": chapter_id},
        ).scalar_one()
        connection.execute(
            text(
                """INSERT INTO fiction_chapter_drafts
                   (id, outline_chapter_id, version, paragraphs, body_sha256, model,
                    provider_response_id, created_by, created_at)
                   VALUES (:id, :chapter_id, :version, CAST(:paragraphs AS JSONB), :body_sha256,
                           'user-edited', NULL, :created_by, :created_at)"""
            ),
            {
                "id": revision_id,
                "chapter_id": chapter_id,
                "version": version,
                "paragraphs": json.dumps(payload.paragraphs, ensure_ascii=False, separators=(",", ":")),
                "body_sha256": hashlib.sha256(_body(payload.paragraphs).encode("utf-8")).hexdigest(),
                "created_by": auth.id,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type="fiction.chapter.draft.edited",
            entity_type="fiction_chapter_draft",
            entity_id=revision_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={
                "project_id": str(project_id),
                "chapter_id": str(chapter_id),
                "source_draft_id": str(draft_id),
                "version": version,
            },
        )
    with engine.connect() as connection:
        return _draft_response(_draft_row(connection, chapter_id, revision_id))


@router.get("/chapters/{chapter_id}/drafts", response_model=list[FictionDraftResponse])
def list_chapter_drafts(
    workspace_id: UUID, project_id: UUID, chapter_id: UUID, auth: CurrentAuth
) -> list[FictionDraftResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        chapter = connection.execute(
            text(
                """SELECT c.id FROM fiction_outline_chapters AS c
                   JOIN fiction_outlines AS o ON o.id = c.outline_id
                   WHERE c.id = :chapter_id AND o.project_id = :project_id"""
            ),
            {"chapter_id": chapter_id, "project_id": project_id},
        ).first()
        if chapter is None:
            raise HTTPException(status_code=404, detail="Fiction outline chapter not found")
        rows = connection.execute(
            text(
                """SELECT d.*, r.decision AS review_decision, r.comment AS review_comment
                   FROM fiction_chapter_drafts AS d
                   LEFT JOIN fiction_chapter_reviews AS r ON r.draft_id = d.id
                   WHERE d.outline_chapter_id = :chapter_id ORDER BY d.version DESC LIMIT 50"""
            ),
            {"chapter_id": chapter_id},
        ).mappings().all()
    return [_draft_response(row) for row in rows]


@router.get("/chapters/{chapter_id}/drafts/{draft_id}/diff", response_model=FictionDraftDiffResponse)
def diff_chapter_draft(
    workspace_id: UUID,
    project_id: UUID,
    chapter_id: UUID,
    draft_id: UUID,
    auth: CurrentAuth,
    against_version: int | None = None,
) -> FictionDraftDiffResponse:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        current = _draft_row(connection, chapter_id, draft_id)
        baseline_version = against_version if against_version is not None else current["version"] - 1
        baseline = connection.execute(
            text(
                """SELECT paragraphs FROM fiction_chapter_drafts
                   WHERE outline_chapter_id = :chapter_id AND version = :version"""
            ),
            {"chapter_id": chapter_id, "version": baseline_version},
        ).mappings().first()
    if baseline_version < 1 or baseline is None:
        raise HTTPException(status_code=404, detail="The requested comparison version was not found")
    base_lines = [line + "\n" for line in _body(list(baseline["paragraphs"])).splitlines()]
    current_lines = [line + "\n" for line in _body(list(current["paragraphs"])).splitlines()]
    diff = "".join(
        difflib.unified_diff(
            base_lines,
            current_lines,
            fromfile=f"draft-v{baseline_version}",
            tofile=f"draft-v{current['version']}",
        )
    )
    return FictionDraftDiffResponse(
        draft_id=draft_id,
        against_version=baseline_version,
        version=current["version"],
        unified_diff=diff,
    )


@router.post(
    "/chapters/{chapter_id}/drafts/{draft_id}/review", response_model=FictionDraftResponse
)
def review_chapter_draft(
    workspace_id: UUID,
    project_id: UUID,
    chapter_id: UUID,
    draft_id: UUID,
    payload: FictionReviewRequest,
    auth: CurrentAuth,
) -> FictionDraftResponse:
    now = utc_now()
    with engine.begin() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        chapter = connection.execute(
            text(
                """SELECT c.*, o.status AS outline_status, o.project_id
                   FROM fiction_outline_chapters AS c
                   JOIN fiction_outlines AS o ON o.id = c.outline_id
                   WHERE c.id = :chapter_id AND o.project_id = :project_id FOR UPDATE OF c"""
            ),
            {"chapter_id": chapter_id, "project_id": project_id},
        ).mappings().first()
        if chapter is None:
            raise HTTPException(status_code=404, detail="Fiction outline chapter not found")
        draft = connection.execute(
            text(
                """SELECT * FROM fiction_chapter_drafts
                   WHERE id = :draft_id AND outline_chapter_id = :chapter_id FOR UPDATE"""
            ),
            {"draft_id": draft_id, "chapter_id": chapter_id},
        ).mappings().first()
        if draft is None:
            raise HTTPException(status_code=404, detail="Chapter draft not found")
        existing_review = connection.execute(
            text("SELECT 1 FROM fiction_chapter_reviews WHERE draft_id = :draft_id"),
            {"draft_id": draft_id},
        ).first()
        if existing_review:
            raise HTTPException(status_code=409, detail="This chapter draft has already been reviewed")
        if payload.decision == "approved":
            if chapter["outline_status"] != "approved" or chapter["manuscript_node_id"] is None:
                raise HTTPException(status_code=409, detail="Approve the outline before accepting chapter prose")
            _apply_approved_draft(
                connection,
                chapter_row=chapter,
                draft_row=draft,
                manuscript_id=project["manuscript_id"],
                actor_id=auth.id,
            )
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
                """INSERT INTO fiction_chapter_reviews
                   (id, draft_id, reviewer_id, decision, comment, created_at)
                   VALUES (:id, :draft_id, :reviewer_id, :decision, :comment, :created_at)"""
            ),
            {
                "id": uuid4(),
                "draft_id": draft_id,
                "reviewer_id": auth.id,
                "decision": payload.decision,
                "comment": payload.comment,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type=f"fiction.chapter.draft.{payload.decision}",
            entity_type="fiction_chapter_draft",
            entity_id=draft_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={
                "project_id": str(project_id),
                "chapter_id": str(chapter_id),
                "version": draft["version"],
            },
        )
    with engine.connect() as connection:
        return _draft_response(_draft_row(connection, chapter_id, draft_id))
