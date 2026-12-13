"""Workspace-scoped book project CRUD over the canonical manuscript identity."""

from datetime import datetime
from typing import Self
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from studio.auth.router import CurrentAuth
from studio.database import engine, utc_now, write_audit_event
from studio.manuscript.models import BookGenre, WritingDirection
from studio.workspaces.access import require_editor_role, workspace_role

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/projects", tags=["projects"])
LANGUAGE_PATTERN = r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$"


class ProjectModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectCreate(ProjectModel):
    name: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=4000)
    genre: BookGenre = BookGenre.OTHER
    language: str = Field(default="en", pattern=LANGUAGE_PATTERN)
    direction: WritingDirection = WritingDirection.LTR


class ProjectUpdate(ProjectModel):
    name: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=4000)
    genre: BookGenre | None = None
    language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    direction: WritingDirection | None = None

    @model_validator(mode="after")
    def require_at_least_one_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("at least one project field must be provided")
        if any(
            field in self.model_fields_set and getattr(self, field) is None
            for field in ("name", "genre", "language", "direction")
        ):
            raise ValueError("name, genre, language, and direction cannot be null")
        return self


class ProjectResponse(ProjectModel):
    id: UUID
    workspace_id: UUID
    manuscript_id: UUID
    name: str
    description: str | None
    genre: BookGenre
    language: str
    direction: WritingDirection
    created_by: UUID
    created_at: datetime
    updated_at: datetime


PROJECT_SELECT = """SELECT p.id, p.workspace_id, p.manuscript_id, p.name, p.description,
       m.genre, m.language, m.direction, p.created_by, p.created_at, p.updated_at
       FROM projects AS p JOIN manuscripts AS m ON m.id = p.manuscript_id"""


def _response(row) -> ProjectResponse:
    return ProjectResponse(**row)


@router.get("", response_model=list[ProjectResponse])
def list_projects(workspace_id: UUID, auth: CurrentAuth) -> list[ProjectResponse]:
    with engine.connect() as connection:
        workspace_role(connection, workspace_id, auth.id)
        rows = connection.execute(
            text(
                PROJECT_SELECT
                + " WHERE p.workspace_id = :workspace_id AND p.archived_at IS NULL"
                + " ORDER BY p.updated_at DESC, p.id"
            ),
            {"workspace_id": workspace_id},
        ).mappings().all()
    return [_response(row) for row in rows]


@router.post("", response_model=ProjectResponse, status_code=201)
def create_project(workspace_id: UUID, payload: ProjectCreate, auth: CurrentAuth) -> ProjectResponse:
    now = utc_now()
    project_id = uuid4()
    manuscript_id = uuid4()
    try:
        with engine.begin() as connection:
            role = workspace_role(connection, workspace_id, auth.id)
            require_editor_role(role)
            connection.execute(
                text(
                    """INSERT INTO manuscripts
                       (id, schema_version, title, language, direction, genre, created_at, updated_at)
                       VALUES (:id, '1.0.0', :title, :language, :direction, :genre, :created_at, :updated_at)"""
                ),
                {
                    "id": manuscript_id,
                    "title": payload.name,
                    "language": payload.language,
                    "direction": payload.direction.value,
                    "genre": payload.genre.value,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            connection.execute(
                text(
                    """INSERT INTO projects
                       (id, workspace_id, manuscript_id, created_by, name, description, created_at, updated_at)
                       VALUES (:id, :workspace_id, :manuscript_id, :created_by, :name, :description,
                               :created_at, :updated_at)"""
                ),
                {
                    "id": project_id,
                    "workspace_id": workspace_id,
                    "manuscript_id": manuscript_id,
                    "created_by": auth.id,
                    "name": payload.name,
                    "description": payload.description,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            write_audit_event(
                connection,
                event_type="project.created",
                entity_type="project",
                entity_id=project_id,
                actor_id=auth.id,
                workspace_id=workspace_id,
                details={"manuscript_id": str(manuscript_id), "genre": payload.genre.value},
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="An active project with this name already exists") from exc
    return ProjectResponse(
        id=project_id,
        workspace_id=workspace_id,
        manuscript_id=manuscript_id,
        name=payload.name,
        description=payload.description,
        genre=payload.genre,
        language=payload.language,
        direction=payload.direction,
        created_by=auth.id,
        created_at=now,
        updated_at=now,
    )


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(workspace_id: UUID, project_id: UUID, auth: CurrentAuth) -> ProjectResponse:
    with engine.connect() as connection:
        workspace_role(connection, workspace_id, auth.id)
        row = connection.execute(
            text(
                PROJECT_SELECT
                + " WHERE p.workspace_id = :workspace_id AND p.id = :project_id AND p.archived_at IS NULL"
            ),
            {"workspace_id": workspace_id, "project_id": project_id},
        ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return _response(row)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    workspace_id: UUID,
    project_id: UUID,
    payload: ProjectUpdate,
    auth: CurrentAuth,
) -> ProjectResponse:
    changes = payload.model_dump(exclude_unset=True)
    now = utc_now()
    try:
        with engine.begin() as connection:
            role = workspace_role(connection, workspace_id, auth.id)
            require_editor_role(role)
            existing = connection.execute(
                text(
                    PROJECT_SELECT
                    + " WHERE p.workspace_id = :workspace_id AND p.id = :project_id AND p.archived_at IS NULL FOR UPDATE OF p"
                ),
                {"workspace_id": workspace_id, "project_id": project_id},
            ).mappings().first()
            if existing is None:
                raise HTTPException(status_code=404, detail="Project not found")
            values = {
                "name": changes.get("name", existing["name"]),
                "description": changes.get("description", existing["description"]),
                "genre": changes.get("genre", existing["genre"]),
                "language": changes.get("language", existing["language"]),
                "direction": changes.get("direction", existing["direction"]),
                "updated_at": now,
            }
            values["genre"] = values["genre"].value if isinstance(values["genre"], BookGenre) else values["genre"]
            values["direction"] = (
                values["direction"].value
                if isinstance(values["direction"], WritingDirection)
                else values["direction"]
            )
            connection.execute(
                text(
                    """UPDATE projects SET name = :name, description = :description, updated_at = :updated_at
                       WHERE id = :project_id AND workspace_id = :workspace_id"""
                ),
                {**values, "project_id": project_id, "workspace_id": workspace_id},
            )
            connection.execute(
                text(
                    """UPDATE manuscripts SET title = :name, genre = :genre, language = :language,
                              direction = :direction, updated_at = :updated_at
                       WHERE id = :manuscript_id"""
                ),
                {**values, "manuscript_id": existing["manuscript_id"]},
            )
            write_audit_event(
                connection,
                event_type="project.updated",
                entity_type="project",
                entity_id=project_id,
                actor_id=auth.id,
                workspace_id=workspace_id,
                details={"changed_fields": sorted(changes)},
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="An active project with this name already exists") from exc
    return get_project(workspace_id, project_id, auth)


@router.delete("/{project_id}", status_code=204)
def archive_project(workspace_id: UUID, project_id: UUID, auth: CurrentAuth) -> None:
    now = utc_now()
    with engine.begin() as connection:
        role = workspace_role(connection, workspace_id, auth.id)
        require_editor_role(role)
        updated = connection.execute(
            text(
                """UPDATE projects SET archived_at = :now, updated_at = :now
                   WHERE id = :project_id AND workspace_id = :workspace_id AND archived_at IS NULL"""
            ),
            {"now": now, "project_id": project_id, "workspace_id": workspace_id},
        )
        if updated.rowcount == 0:
            raise HTTPException(status_code=404, detail="Project not found")
        write_audit_event(
            connection,
            event_type="project.archived",
            entity_type="project",
            entity_id=project_id,
            actor_id=auth.id,
            workspace_id=workspace_id,
        )

