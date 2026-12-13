"""Workspace lifecycle, membership management, and audit history."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from studio.auth.router import CurrentAuth
from studio.database import engine, utc_now, write_audit_event
from studio.workspaces.access import require_admin_role, workspace_role

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])


class WorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WorkspaceCreate(WorkspaceModel):
    name: str = Field(min_length=1, max_length=160)


class WorkspaceResponse(WorkspaceModel):
    id: UUID
    name: str
    role: str
    owner_user_id: UUID
    created_at: datetime


class MemberCreate(WorkspaceModel):
    email: EmailStr
    role: Literal["admin", "editor", "viewer"] = "editor"

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class MemberResponse(WorkspaceModel):
    user_id: UUID
    email: EmailStr
    display_name: str
    role: str
    created_at: datetime


class AuditEventResponse(WorkspaceModel):
    id: UUID
    workspace_id: UUID | None
    actor_id: UUID | None
    event_type: str
    entity_type: str
    entity_id: UUID | None
    details: dict[str, object]
    created_at: datetime


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(auth: CurrentAuth) -> list[WorkspaceResponse]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """SELECT w.id, w.name, w.owner_user_id, w.created_at, m.role
                   FROM workspace_memberships AS m
                   JOIN workspaces AS w ON w.id = m.workspace_id
                   WHERE m.user_id = :user_id
                   ORDER BY w.created_at, w.id"""
            ),
            {"user_id": auth.id},
        ).mappings().all()
    return [WorkspaceResponse(**row) for row in rows]


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, auth: CurrentAuth) -> WorkspaceResponse:
    now = utc_now()
    workspace_id = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO workspaces (id, name, owner_user_id, created_at, updated_at)
                   VALUES (:id, :name, :owner_user_id, :created_at, :updated_at)"""
            ),
            {
                "id": workspace_id,
                "name": payload.name,
                "owner_user_id": auth.id,
                "created_at": now,
                "updated_at": now,
            },
        )
        connection.execute(
            text(
                """INSERT INTO workspace_memberships
                   (workspace_id, user_id, role, added_by, created_at)
                   VALUES (:workspace_id, :user_id, 'owner', :added_by, :created_at)"""
            ),
            {
                "workspace_id": workspace_id,
                "user_id": auth.id,
                "added_by": auth.id,
                "created_at": now,
            },
        )
        write_audit_event(
            connection,
            event_type="workspace.created",
            entity_type="workspace",
            entity_id=workspace_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
        )
    return WorkspaceResponse(
        id=workspace_id,
        name=payload.name,
        role="owner",
        owner_user_id=auth.id,
        created_at=now,
    )


@router.get("/{workspace_id}/members", response_model=list[MemberResponse])
def list_members(workspace_id: UUID, auth: CurrentAuth) -> list[MemberResponse]:
    with engine.connect() as connection:
        workspace_role(connection, workspace_id, auth.id)
        rows = connection.execute(
            text(
                """SELECT u.id AS user_id, u.email, u.display_name, m.role, m.created_at
                   FROM workspace_memberships AS m
                   JOIN users AS u ON u.id = m.user_id
                   WHERE m.workspace_id = :workspace_id
                   ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END,
                            m.created_at, u.id"""
            ),
            {"workspace_id": workspace_id},
        ).mappings().all()
    return [MemberResponse(**row) for row in rows]


@router.post("/{workspace_id}/members", response_model=MemberResponse, status_code=201)
def add_member(workspace_id: UUID, payload: MemberCreate, auth: CurrentAuth) -> MemberResponse:
    now = utc_now()
    try:
        with engine.begin() as connection:
            actor_role = workspace_role(connection, workspace_id, auth.id)
            require_admin_role(actor_role)
            if payload.role == "admin" and actor_role != "owner":
                raise HTTPException(status_code=403, detail="Only the workspace owner can assign admin role")
            target = connection.execute(
                text("SELECT id, email, display_name FROM users WHERE email = :email AND disabled_at IS NULL"),
                {"email": str(payload.email)},
            ).mappings().first()
            if target is None:
                raise HTTPException(status_code=404, detail="An active account with this email was not found")
            connection.execute(
                text(
                    """INSERT INTO workspace_memberships
                       (workspace_id, user_id, role, added_by, created_at)
                       VALUES (:workspace_id, :user_id, :role, :added_by, :created_at)"""
                ),
                {
                    "workspace_id": workspace_id,
                    "user_id": target["id"],
                    "role": payload.role,
                    "added_by": auth.id,
                    "created_at": now,
                },
            )
            write_audit_event(
                connection,
                event_type="workspace.member.added",
                entity_type="workspace_membership",
                entity_id=target["id"],
                actor_id=auth.id,
                workspace_id=workspace_id,
                details={"role": payload.role},
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="This account is already a workspace member") from exc
    return MemberResponse(
        user_id=target["id"],
        email=target["email"],
        display_name=target["display_name"],
        role=payload.role,
        created_at=now,
    )


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
def remove_member(workspace_id: UUID, user_id: UUID, auth: CurrentAuth) -> None:
    with engine.begin() as connection:
        actor_role = workspace_role(connection, workspace_id, auth.id)
        require_admin_role(actor_role)
        target_role = connection.execute(
            text(
                "SELECT role FROM workspace_memberships WHERE workspace_id = :workspace_id AND user_id = :user_id"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        ).scalar_one_or_none()
        if target_role is None:
            raise HTTPException(status_code=404, detail="Workspace member not found")
        if target_role == "owner":
            raise HTTPException(status_code=409, detail="The workspace owner cannot be removed")
        if actor_role != "owner" and target_role == "admin":
            raise HTTPException(status_code=403, detail="Only the workspace owner can remove an admin")
        connection.execute(
            text("DELETE FROM workspace_memberships WHERE workspace_id = :workspace_id AND user_id = :user_id"),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
        write_audit_event(
            connection,
            event_type="workspace.member.removed",
            entity_type="workspace_membership",
            entity_id=user_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
        )


@router.get("/{workspace_id}/audit", response_model=list[AuditEventResponse])
def read_audit_events(
    workspace_id: UUID,
    auth: CurrentAuth,
    limit: int = 100,
) -> list[AuditEventResponse]:
    safe_limit = min(max(limit, 1), 250)
    with engine.connect() as connection:
        role = workspace_role(connection, workspace_id, auth.id)
        require_admin_role(role)
        rows = connection.execute(
            text(
                """SELECT id, workspace_id, actor_id, event_type, entity_type, entity_id, details, created_at
                   FROM audit_events WHERE workspace_id = :workspace_id
                   ORDER BY created_at DESC, id DESC LIMIT :limit"""
            ),
            {"workspace_id": workspace_id, "limit": safe_limit},
        ).mappings().all()
    return [AuditEventResponse(**row) for row in rows]

