"""Project-scoped topic tree generation, editing, review, and branch regeneration."""

from __future__ import annotations

import difflib
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from studio.auth.router import CurrentAuth
from studio.database import engine, utc_now, write_audit_event
from studio.topics import ai
from studio.topics.models import (
    GeneratedHeadline,
    GeneratedSubtopic,
    GeneratedSubtopicBranch,
    GeneratedTopic,
    GeneratedTopicBranch,
    TopicLockRequest,
    TopicPlanDiffResponse,
    TopicPlanEditRequest,
    TopicPlanRequest,
    TopicPlanResponse,
    TopicPlanVersionSummary,
    TopicRegenerateRequest,
    TopicReviewRequest,
    TopicTreeNode,
)
from studio.workspaces.access import require_editor_role, workspace_role

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics",
    tags=["topics"],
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
    return row


def _handle_ai_error(error: RuntimeError) -> None:
    if isinstance(error, ai.AIConfigurationError):
        raise HTTPException(
            status_code=503,
            detail="AI topic generation is not configured. Set OPENAI_API_KEY to enable generation.",
        ) from error
    raise HTTPException(
        status_code=502,
        detail="The topic model could not return a valid outline. Please try again.",
    ) from error


def _topic_node(item: GeneratedHeadline | GeneratedSubtopic | GeneratedTopic, kind: str) -> TopicTreeNode:
    children: list[TopicTreeNode] = []
    if isinstance(item, GeneratedTopic):
        children = [_topic_node(child, "subtopic") for child in item.subtopics]
    elif isinstance(item, GeneratedSubtopic):
        children = [_topic_node(child, "headline") for child in item.headlines]
    return TopicTreeNode(
        id=uuid4(), kind=kind, title=item.title, summary=item.summary, children=children
    )


def _tree_dump(tree: list[TopicTreeNode]) -> list[dict[str, Any]]:
    return [node.model_dump(mode="json") for node in tree]


def _tree_models(value) -> list[TopicTreeNode]:
    return [TopicTreeNode.model_validate(item) for item in value]


def _validate_tree(tree: list[TopicTreeNode]) -> None:
    seen: set[UUID] = set()
    count = 0

    def visit(node: TopicTreeNode) -> None:
        nonlocal count
        count += 1
        if count > 500:
            raise HTTPException(status_code=422, detail="A topic plan cannot contain more than 500 nodes")
        if node.kind in {"topic", "subtopic"} and len(node.children) < 2:
            child_kind = "subtopic" if node.kind == "topic" else "headline"
            raise HTTPException(
                status_code=422,
                detail=f"Every {node.kind} must contain at least two {child_kind} nodes",
            )
        if node.id in seen:
            raise HTTPException(status_code=422, detail="Topic node IDs must be unique in a plan")
        seen.add(node.id)
        for child in node.children:
            visit(child)

    for root in tree:
        if root.kind != "topic":
            raise HTTPException(status_code=422, detail="Every root node must be a topic")
        visit(root)


def _node_index(tree: list[TopicTreeNode]):
    result: dict[UUID, tuple[TopicTreeNode, UUID | None, tuple[UUID, ...], int]] = {}

    def visit(nodes: list[TopicTreeNode], parent_id: UUID | None, path: tuple[UUID, ...]) -> None:
        for sequence, node in enumerate(nodes):
            node_path = (*path, node.id)
            result[node.id] = (node, parent_id, node_path, sequence)
            visit(node.children, node.id, node_path)

    visit(tree, None, ())
    return result


def _preserve_locked_nodes(old_tree: list[TopicTreeNode], new_tree: list[TopicTreeNode]) -> None:
    previous = _node_index(old_tree)
    updated = _node_index(new_tree)
    for node_id, (old, old_parent, old_path, old_position) in previous.items():
        if not old.locked:
            continue
        new_entry = updated.get(node_id)
        if new_entry is None:
            raise HTTPException(status_code=409, detail="Unlock locked topic nodes before deleting them")
        new, new_parent, new_path, new_position = new_entry
        if (
            new != old
            or new_parent != old_parent
            or new_path != old_path
            or new_position != old_position
        ):
            raise HTTPException(status_code=409, detail="Unlock locked topic nodes before changing their branch")


def _refresh_new_ids(tree: list[TopicTreeNode], known_ids: set[UUID]) -> list[TopicTreeNode]:
    def refresh(node: TopicTreeNode) -> TopicTreeNode:
        return node.model_copy(
            update={
                "id": node.id if node.id in known_ids else uuid4(),
                "children": [refresh(child) for child in node.children],
            }
        )

    return [refresh(node) for node in tree]


def _replace_node(tree: list[TopicTreeNode], target_id: UUID, transform):
    found = False

    def visit(node: TopicTreeNode) -> TopicTreeNode:
        nonlocal found
        if node.id == target_id:
            found = True
            return transform(node)
        children = [visit(child) for child in node.children]
        if children != node.children:
            return node.model_copy(update={"children": children})
        return node

    result = [visit(node) for node in tree]
    if not found:
        raise HTTPException(status_code=404, detail="Topic node not found")
    return result


def _response(connection, project_id: UUID, plan_id: UUID, version: int | None = None) -> TopicPlanResponse:
    if version is None:
        version = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id"),
            {"pid": project_id, "id": plan_id},
        ).scalar_one_or_none()
        if version is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
    row = connection.execute(
        text(
            """SELECT p.id, p.project_id, v.id AS version_id, v.version, v.title, v.brief,
                      v.tree, v.operation, v.target_node_id, v.scope, v.created_by, v.created_at,
                      r.decision AS review_decision, r.comment AS review_comment
               FROM topic_plans AS p JOIN topic_plan_versions AS v ON v.plan_id = p.id
               LEFT JOIN topic_plan_reviews AS r ON r.version_id = v.id
               WHERE p.project_id = :project_id AND p.id = :plan_id AND v.version = :version"""
        ),
        {"project_id": project_id, "plan_id": plan_id, "version": version},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Topic plan version not found")
    return TopicPlanResponse(
        id=row["id"],
        project_id=row["project_id"],
        version_id=row["version_id"],
        version=row["version"],
        title=row["title"],
        brief=row["brief"],
        topics=_tree_models(row["tree"]),
        operation=row["operation"],
        target_node_id=row["target_node_id"],
        scope=row["scope"],
        review_decision=row["review_decision"],
        review_comment=row["review_comment"],
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


def _version_row(connection, project_id: UUID, plan_id: UUID, version: int):
    row = connection.execute(
        text(
            """SELECT v.* FROM topic_plan_versions AS v
               WHERE v.project_id = :project_id AND v.plan_id = :plan_id AND v.version = :version"""
        ),
        {"project_id": project_id, "plan_id": plan_id, "version": version},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Topic plan version not found")
    return row


def _insert_version(
    connection,
    *,
    project_id: UUID,
    plan_id: UUID,
    title: str,
    brief: str,
    tree: list[TopicTreeNode],
    operation: str,
    target_node_id: UUID | None,
    scope: str | None,
    actor_id: UUID,
    model: str | None = None,
    provider_response_id: str | None = None,
) -> tuple[UUID, int]:
    current = connection.execute(
        text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id FOR UPDATE"),
        {"pid": project_id, "id": plan_id},
    ).scalar_one_or_none()
    if current is None:
        raise HTTPException(status_code=404, detail="Topic plan not found")
    version = current + 1
    version_id = uuid4()
    dumped_tree = _tree_dump(tree)
    encoded = json.dumps(dumped_tree, ensure_ascii=False, separators=(",", ":"))
    connection.execute(
        text(
            """INSERT INTO topic_plan_versions
               (id, project_id, plan_id, version, title, brief, tree, tree_sha256, operation,
                target_node_id, scope, model, provider_response_id, created_by, created_at)
               VALUES (:id, :project_id, :plan_id, :version, :title, :brief, CAST(:tree AS JSONB),
                       :sha256, :operation, :target_node_id, :scope, :model, :provider_response_id,
                       :created_by, :created_at)"""
        ),
        {
            "id": version_id,
            "project_id": project_id,
            "plan_id": plan_id,
            "version": version,
            "title": title,
            "brief": brief,
            "tree": encoded,
            "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
            "operation": operation,
            "target_node_id": target_node_id,
            "scope": scope,
            "model": model,
            "provider_response_id": provider_response_id,
            "created_by": actor_id,
            "created_at": utc_now(),
        },
    )
    connection.execute(
        text(
            """UPDATE topic_plans SET title = :title, brief = :brief,
               current_version = :version, updated_at = :updated_at WHERE id = :id"""
        ),
        {"title": title, "brief": brief, "version": version, "updated_at": utc_now(), "id": plan_id},
    )
    return version_id, version


@router.post("/plans", response_model=TopicPlanResponse, status_code=status.HTTP_201_CREATED)
def generate_topic_plan(
    workspace_id: UUID, project_id: UUID, payload: TopicPlanRequest, auth: CurrentAuth
) -> TopicPlanResponse:
    with engine.connect() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
    try:
        generated, response_id = ai.generate_outline(
            {
                "book_title": project["name"],
                "language": project["language"],
                "genre": project["genre"],
                "brief": payload.brief,
                "target_topics": payload.target_topics,
                "target_subtopics_per_topic": payload.target_subtopics,
                "target_headlines_per_subtopic": payload.target_headlines,
            }
        )
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    if len(generated.topics) != payload.target_topics or any(
        len(topic.subtopics) != payload.target_subtopics
        or any(len(subtopic.headlines) != payload.target_headlines for subtopic in topic.subtopics)
        for topic in generated.topics
    ):
        raise HTTPException(status_code=502, detail="The topic model did not follow the requested outline counts")
    tree = [_topic_node(topic, "topic") for topic in generated.topics]
    _validate_tree(tree)
    plan_id = uuid4()
    now = utc_now()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        connection.execute(
            text(
                """INSERT INTO topic_plans
                   (id, project_id, title, brief, current_version, created_by, created_at, updated_at)
                   VALUES (:id, :project_id, :title, :brief, 1, :created_by, :now, :now)"""
            ),
            {
                "id": plan_id,
                "project_id": project_id,
                "title": generated.title,
                "brief": payload.brief,
                "created_by": auth.id,
                "now": now,
            },
        )
        version_id = uuid4()
        encoded = json.dumps(_tree_dump(tree), ensure_ascii=False, separators=(",", ":"))
        connection.execute(
            text(
                """INSERT INTO topic_plan_versions
                   (id, project_id, plan_id, version, title, brief, tree, tree_sha256, operation,
                    target_node_id, scope, model, provider_response_id, created_by, created_at)
                   VALUES (:id, :project_id, :plan_id, 1, :title, :brief, CAST(:tree AS JSONB),
                           :sha256, 'generated', NULL, NULL, :model, :provider_response_id,
                           :created_by, :created_at)"""
            ),
            {
                "id": version_id,
                "project_id": project_id,
                "plan_id": plan_id,
                "title": generated.title,
                "brief": payload.brief,
                "tree": encoded,
                "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
                "model": ai.OPENAI_MODEL,
                "provider_response_id": response_id,
                "created_by": auth.id,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type="topics.plan.generated",
            entity_type="topic_plan",
            entity_id=plan_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "model": ai.OPENAI_MODEL, "provider_response_id": response_id},
        )
        return _response(connection, project_id, plan_id, 1)


@router.get("/plans", response_model=list[TopicPlanResponse])
def list_topic_plans(
    workspace_id: UUID, project_id: UUID, auth: CurrentAuth
) -> list[TopicPlanResponse]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        plan_ids = connection.execute(
            text("SELECT id FROM topic_plans WHERE project_id = :project_id ORDER BY updated_at DESC LIMIT 100"),
            {"project_id": project_id},
        ).scalars().all()
        return [_response(connection, project_id, plan_id) for plan_id in plan_ids]


@router.get("/plans/{plan_id}", response_model=TopicPlanResponse)
def read_topic_plan(
    workspace_id: UUID, project_id: UUID, plan_id: UUID, auth: CurrentAuth
) -> TopicPlanResponse:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        return _response(connection, project_id, plan_id)


@router.get("/plans/{plan_id}/versions", response_model=list[TopicPlanVersionSummary])
def list_topic_plan_versions(
    workspace_id: UUID, project_id: UUID, plan_id: UUID, auth: CurrentAuth
) -> list[TopicPlanVersionSummary]:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        if connection.execute(
            text("SELECT 1 FROM topic_plans WHERE project_id = :pid AND id = :id"),
            {"pid": project_id, "id": plan_id},
        ).first() is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        rows = connection.execute(
            text(
                """SELECT v.id AS version_id, v.version, v.operation, v.target_node_id, v.scope,
                          r.decision AS review_decision, v.created_by, v.created_at
                   FROM topic_plan_versions AS v LEFT JOIN topic_plan_reviews AS r ON r.version_id = v.id
                   WHERE v.project_id = :pid AND v.plan_id = :plan_id ORDER BY v.version DESC LIMIT 100"""
            ),
            {"pid": project_id, "plan_id": plan_id},
        ).mappings().all()
    return [TopicPlanVersionSummary(**row) for row in rows]


@router.get("/plans/{plan_id}/versions/{version}", response_model=TopicPlanResponse)
def read_topic_plan_version(
    workspace_id: UUID, project_id: UUID, plan_id: UUID, version: int, auth: CurrentAuth
) -> TopicPlanResponse:
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        return _response(connection, project_id, plan_id, version)


@router.put("/plans/{plan_id}", response_model=TopicPlanResponse)
def edit_topic_plan(
    workspace_id: UUID,
    project_id: UUID,
    plan_id: UUID,
    payload: TopicPlanEditRequest,
    auth: CurrentAuth,
) -> TopicPlanResponse:
    _validate_tree(payload.topics)
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        plan = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id FOR UPDATE"),
            {"pid": project_id, "id": plan_id},
        ).mappings().first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        if plan["current_version"] != payload.expected_version:
            raise HTTPException(status_code=409, detail="This plan changed; load its latest version before editing")
        current = _response(connection, project_id, plan_id, plan["current_version"])
        old_tree = current.topics
        known_ids = set(_node_index(old_tree))
        new_tree = _refresh_new_ids(payload.topics, known_ids)
        _preserve_locked_nodes(old_tree, new_tree)
        _insert_version(
            connection,
            project_id=project_id,
            plan_id=plan_id,
            title=payload.title,
            brief=payload.brief,
            tree=new_tree,
            operation="edited",
            target_node_id=None,
            scope=None,
            actor_id=auth.id,
        )
        write_audit_event(
            connection,
            event_type="topics.plan.edited",
            entity_type="topic_plan",
            entity_id=plan_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "version": plan["current_version"] + 1},
        )
        return _response(connection, project_id, plan_id)


@router.post("/plans/{plan_id}/nodes/{node_id}/lock", response_model=TopicPlanResponse)
def set_topic_node_lock(
    workspace_id: UUID,
    project_id: UUID,
    plan_id: UUID,
    node_id: UUID,
    payload: TopicLockRequest,
    auth: CurrentAuth,
) -> TopicPlanResponse:
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        plan = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id FOR UPDATE"),
            {"pid": project_id, "id": plan_id},
        ).mappings().first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        if plan["current_version"] != payload.expected_version:
            raise HTTPException(status_code=409, detail="This plan changed; load its latest version before changing locks")
        current = _response(connection, project_id, plan_id, plan["current_version"])
        tree = _replace_node(
            current.topics,
            node_id,
            lambda node: node.model_copy(update={"locked": payload.locked}),
        )
        _insert_version(
            connection,
            project_id=project_id,
            plan_id=plan_id,
            title=current.title,
            brief=current.brief,
            tree=tree,
            operation="locked",
            target_node_id=node_id,
            scope=None,
            actor_id=auth.id,
        )
        write_audit_event(
            connection,
            event_type="topics.node.lock.updated",
            entity_type="topic_node",
            entity_id=node_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "plan_id": str(plan_id), "locked": payload.locked},
        )
        return _response(connection, project_id, plan_id)


@router.post("/plans/{plan_id}/nodes/{node_id}/regenerate", response_model=TopicPlanResponse)
def regenerate_topic_node(
    workspace_id: UUID,
    project_id: UUID,
    plan_id: UUID,
    node_id: UUID,
    payload: TopicRegenerateRequest,
    auth: CurrentAuth,
) -> TopicPlanResponse:
    with engine.connect() as connection:
        project = _project(connection, workspace_id, project_id, auth.id, edit=True)
        plan = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id"),
            {"pid": project_id, "id": plan_id},
        ).mappings().first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        if plan["current_version"] != payload.expected_version:
            raise HTTPException(status_code=409, detail="This plan changed; load its latest version before regenerating")
        current = _response(connection, project_id, plan_id, plan["current_version"])
    index = _node_index(current.topics)
    target = index.get(node_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Topic node not found")
    node = target[0]
    if node.locked:
        raise HTTPException(status_code=409, detail="Unlock this topic node before regenerating it")
    if any(index[ancestor_id][0].locked for ancestor_id in target[2][:-1]):
        raise HTTPException(status_code=409, detail="Unlock this topic's parent branch before regenerating it")
    if payload.scope == "subtree":
        def has_lock(item: TopicTreeNode) -> bool:
            return item.locked or any(has_lock(child) for child in item.children)

        if any(has_lock(child) for child in node.children):
            raise HTTPException(status_code=409, detail="Unlock nodes in this branch before regenerating its subtree")
    request_data = {
        "book_title": project["name"],
        "book_language": project["language"],
        "book_genre": project["genre"],
        "plan_title": current.title,
        "plan_brief": current.brief,
        "scope": payload.scope,
        "direction": payload.direction,
        "node": node.model_dump(mode="json"),
        "siblings": [
            sibling.model_dump(mode="json")
            for sibling in (current.topics if target[1] is None else index[target[1]][0].children)
            if sibling.id != node_id
        ],
        "target_subtopics": payload.target_subtopics,
        "target_headlines_per_subtopic": payload.target_headlines,
    }
    try:
        generated, response_id = ai.regenerate_node(request_data)
    except (ai.AIConfigurationError, ai.AIProviderError) as exc:
        _handle_ai_error(exc)
    if isinstance(generated, GeneratedTopicBranch) and (
        len(generated.subtopics) != payload.target_subtopics
        or any(len(item.headlines) != payload.target_headlines for item in generated.subtopics)
    ):
        raise HTTPException(status_code=502, detail="The topic model did not follow the requested branch counts")
    if isinstance(generated, GeneratedSubtopicBranch) and len(generated.headlines) != payload.target_headlines:
        raise HTTPException(status_code=502, detail="The topic model did not follow the requested headline count")

    def update_node(old: TopicTreeNode) -> TopicTreeNode:
        children = old.children
        if isinstance(generated, GeneratedTopicBranch):
            children = [_topic_node(item, "subtopic") for item in generated.subtopics]
        elif isinstance(generated, GeneratedSubtopicBranch):
            children = [_topic_node(item, "headline") for item in generated.headlines]
        return TopicTreeNode(
            id=old.id,
            kind=old.kind,
            title=generated.title,
            summary=generated.summary,
            locked=old.locked,
            children=children,
        )

    tree = _replace_node(current.topics, node_id, update_node)
    _validate_tree(tree)
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        plan_locked = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id FOR UPDATE"),
            {"pid": project_id, "id": plan_id},
        ).mappings().first()
        if plan_locked is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        if plan_locked["current_version"] != current.version:
            raise HTTPException(status_code=409, detail="This plan changed during regeneration; load its latest version")
        _preserve_locked_nodes(current.topics, tree)
        _insert_version(
            connection,
            project_id=project_id,
            plan_id=plan_id,
            title=current.title,
            brief=current.brief,
            tree=tree,
            operation="regenerated",
            target_node_id=node_id,
            scope=payload.scope,
            actor_id=auth.id,
            model=ai.OPENAI_MODEL,
            provider_response_id=response_id,
        )
        write_audit_event(
            connection,
            event_type="topics.node.regenerated",
            entity_type="topic_node",
            entity_id=node_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={
                "project_id": str(project_id),
                "plan_id": str(plan_id),
                "version": current.version + 1,
                "scope": payload.scope,
                "model": ai.OPENAI_MODEL,
                "provider_response_id": response_id,
            },
        )
        return _response(connection, project_id, plan_id)


@router.get("/plans/{plan_id}/diff", response_model=TopicPlanDiffResponse)
def diff_topic_plan(
    workspace_id: UUID,
    project_id: UUID,
    plan_id: UUID,
    auth: CurrentAuth,
    from_version: int,
    to_version: int,
) -> TopicPlanDiffResponse:
    if from_version < 1 or to_version < 1 or from_version == to_version:
        raise HTTPException(status_code=422, detail="Provide two different positive plan versions")
    with engine.connect() as connection:
        _project(connection, workspace_id, project_id, auth.id)
        before = _version_row(connection, project_id, plan_id, from_version)
        after = _version_row(connection, project_id, plan_id, to_version)
    before_text = json.dumps(
        {"title": before["title"], "brief": before["brief"], "topics": before["tree"]},
        ensure_ascii=False,
        indent=2,
    )
    after_text = json.dumps(
        {"title": after["title"], "brief": after["brief"], "topics": after["tree"]},
        ensure_ascii=False,
        indent=2,
    )
    unified = "".join(
        difflib.unified_diff(
            [line + "\n" for line in before_text.splitlines()],
            [line + "\n" for line in after_text.splitlines()],
            fromfile=f"plan-v{from_version}",
            tofile=f"plan-v{to_version}",
        )
    )
    return TopicPlanDiffResponse(
        plan_id=plan_id,
        from_version=from_version,
        to_version=to_version,
        unified_diff=unified,
    )


@router.post("/plans/{plan_id}/review", response_model=TopicPlanResponse)
def review_topic_plan(
    workspace_id: UUID,
    project_id: UUID,
    plan_id: UUID,
    payload: TopicReviewRequest,
    auth: CurrentAuth,
) -> TopicPlanResponse:
    now = utc_now()
    with engine.begin() as connection:
        _project(connection, workspace_id, project_id, auth.id, edit=True)
        version = connection.execute(
            text("SELECT current_version FROM topic_plans WHERE project_id = :pid AND id = :id FOR UPDATE"),
            {"pid": project_id, "id": plan_id},
        ).scalar_one_or_none()
        if version is None:
            raise HTTPException(status_code=404, detail="Topic plan not found")
        if version != payload.expected_version:
            raise HTTPException(status_code=409, detail="This plan changed; load its latest version before reviewing")
        version_row = _version_row(connection, project_id, plan_id, version)
        if connection.execute(
            text("SELECT 1 FROM topic_plan_reviews WHERE version_id = :id"), {"id": version_row["id"]}
        ).first():
            raise HTTPException(status_code=409, detail="This topic plan version has already been reviewed")
        connection.execute(
            text(
                """INSERT INTO topic_plan_reviews
                   (id, project_id, version_id, plan_id, reviewer_id, decision, comment, created_at)
                   VALUES (:id, :project_id, :version_id, :plan_id, :reviewer, :decision, :comment, :created_at)"""
            ),
            {
                "id": uuid4(),
                "project_id": project_id,
                "version_id": version_row["id"],
                "plan_id": plan_id,
                "reviewer": auth.id,
                "decision": payload.decision,
                "comment": payload.comment,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type=f"topics.plan.{payload.decision}",
            entity_type="topic_plan",
            entity_id=plan_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
            details={"project_id": str(project_id), "version": version},
        )
        return _response(connection, project_id, plan_id, version)
