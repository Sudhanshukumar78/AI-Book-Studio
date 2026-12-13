"""Workspace membership and role checks shared by workspace and project routes."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection


def workspace_role(connection: Connection, workspace_id: UUID, user_id: UUID) -> str:
    role = connection.execute(
        text(
            "SELECT role FROM workspace_memberships WHERE workspace_id = :workspace_id AND user_id = :user_id"
        ),
        {"workspace_id": workspace_id, "user_id": user_id},
    ).scalar_one_or_none()
    if role is None:
        # Use 404 for both absent and inaccessible workspaces to avoid ID enumeration.
        raise HTTPException(status_code=404, detail="Workspace not found")
    return role


def require_editor_role(role: str) -> None:
    if role not in {"owner", "admin", "editor"}:
        raise HTTPException(status_code=403, detail="Workspace editor access is required")


def require_admin_role(role: str) -> None:
    if role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace administrator access is required")

