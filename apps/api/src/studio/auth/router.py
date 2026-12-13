"""Account registration, password authentication, and revocable bearer sessions."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from studio.database import engine, utc_now, write_audit_event
from studio.security import (
    enforce_auth_rate_limit,
    hash_password,
    needs_password_rehash,
    new_session_token,
    token_digest,
    verify_password,
    verify_unknown_user,
)
from studio.settings import SESSION_TTL_HOURS

router = APIRouter(prefix="/api/v1/auth", tags=["identity"])
bearer_scheme = HTTPBearer(auto_error=False)


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(APIModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class LoginRequest(APIModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class UserResponse(APIModel):
    id: UUID
    email: EmailStr
    display_name: str
    created_at: datetime


class SessionResponse(APIModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserResponse
    default_workspace_id: UUID


class AuthContext(APIModel):
    id: UUID
    email: EmailStr
    display_name: str
    session_id: UUID


def _issue_session(connection, user, workspace_id: UUID) -> SessionResponse:
    now = utc_now()
    expires_at = now + timedelta(hours=SESSION_TTL_HOURS)
    token = new_session_token()
    session_id = uuid4()
    connection.execute(
        text(
            """INSERT INTO user_sessions
               (id, user_id, token_sha256, created_at, expires_at)
               VALUES (:id, :user_id, :token_sha256, :created_at, :expires_at)"""
        ),
        {
            "id": session_id,
            "user_id": user["id"],
            "token_sha256": token_digest(token),
            "created_at": now,
            "expires_at": expires_at,
        },
    )
    return SessionResponse(
        access_token=token,
        expires_at=expires_at,
        user=UserResponse(
            id=user["id"],
            email=user["email"],
            display_name=user["display_name"],
            created_at=user["created_at"],
        ),
        default_workspace_id=workspace_id,
    )


def current_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AuthContext:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """SELECT u.id, u.email, u.display_name, s.id AS session_id
                   FROM user_sessions AS s
                   JOIN users AS u ON u.id = s.user_id
                   WHERE s.token_sha256 = :token_sha256
                     AND s.revoked_at IS NULL
                     AND s.expires_at > :now
                     AND u.disabled_at IS NULL"""
            ),
            {"token_sha256": token_digest(credentials.credentials), "now": utc_now()},
        ).mappings().first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthContext(
        id=row["id"], email=row["email"], display_name=row["display_name"], session_id=row["session_id"]
    )


CurrentAuth = Annotated[AuthContext, Depends(current_auth)]


@router.post("/register", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, request: Request) -> SessionResponse:
    enforce_auth_rate_limit(request, registration=True)
    password_hash = hash_password(payload.password)
    now = utc_now()
    user_id = uuid4()
    workspace_id = uuid4()
    user = {
        "id": user_id,
        "email": str(payload.email),
        "display_name": payload.display_name,
        "created_at": now,
    }
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO users (id, email, password_hash, display_name, created_at, updated_at)
                       VALUES (:id, :email, :password_hash, :display_name, :created_at, :updated_at)"""
                ),
                {**user, "password_hash": password_hash, "updated_at": now},
            )
            connection.execute(
                text(
                    """INSERT INTO workspaces (id, name, owner_user_id, created_at, updated_at)
                       VALUES (:id, :name, :owner_user_id, :created_at, :updated_at)"""
                ),
                {
                    "id": workspace_id,
                    "name": "Personal",
                    "owner_user_id": user_id,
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
                    "user_id": user_id,
                    "added_by": user_id,
                    "created_at": now,
                },
            )
            session = _issue_session(connection, user, workspace_id)
            write_audit_event(
                connection,
                event_type="user.registered",
                entity_type="user",
                entity_id=user_id,
                actor_id=user_id,
            )
            write_audit_event(
                connection,
                event_type="workspace.created",
                entity_type="workspace",
                entity_id=workspace_id,
                actor_id=user_id,
                workspace_id=workspace_id,
                details={"source": "registration"},
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="An account with this email already exists") from exc
    return session


@router.post("/login", response_model=SessionResponse)
def login(payload: LoginRequest, request: Request) -> SessionResponse:
    enforce_auth_rate_limit(request)
    with engine.begin() as connection:
        user_row = connection.execute(
            text(
                """SELECT id, email, display_name, password_hash, created_at, disabled_at
                   FROM users WHERE email = :email FOR UPDATE"""
            ),
            {"email": str(payload.email)},
        ).mappings().first()
        if user_row is None:
            verify_unknown_user(payload.password)
            raise HTTPException(status_code=401, detail="Email or password is incorrect")
        if not verify_password(payload.password, user_row["password_hash"]) or user_row["disabled_at"]:
            raise HTTPException(status_code=401, detail="Email or password is incorrect")
        if needs_password_rehash(user_row["password_hash"]):
            connection.execute(
                text("UPDATE users SET password_hash = :password_hash, updated_at = :updated_at WHERE id = :id"),
                {
                    "password_hash": hash_password(payload.password),
                    "updated_at": utc_now(),
                    "id": user_row["id"],
                },
            )
        workspace_id = connection.execute(
            text(
                """SELECT workspace_id FROM workspace_memberships
                   WHERE user_id = :user_id AND role = 'owner'
                   ORDER BY created_at LIMIT 1"""
            ),
            {"user_id": user_row["id"]},
        ).scalar_one_or_none()
        if workspace_id is None:
            workspace_id = connection.execute(
                text(
                    """SELECT workspace_id FROM workspace_memberships
                       WHERE user_id = :user_id ORDER BY created_at LIMIT 1"""
                ),
                {"user_id": user_row["id"]},
            ).scalar_one_or_none()
        if workspace_id is None:
            raise HTTPException(status_code=403, detail="Account has no workspace membership")
        user = {
            "id": user_row["id"],
            "email": user_row["email"],
            "display_name": user_row["display_name"],
            "created_at": user_row["created_at"],
        }
        session = _issue_session(connection, user, workspace_id)
        write_audit_event(
            connection,
            event_type="auth.session.created",
            entity_type="session",
            entity_id=None,
            actor_id=user_row["id"],
            details={"expires_at": session.expires_at.isoformat()},
        )
    return session


@router.get("/me", response_model=UserResponse)
def read_current_user(auth: CurrentAuth) -> UserResponse:
    with engine.connect() as connection:
        user = connection.execute(
            text("SELECT id, email, display_name, created_at FROM users WHERE id = :id"),
            {"id": auth.id},
        ).mappings().one()
    return UserResponse(**user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(auth: CurrentAuth) -> Response:
    now = utc_now()
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE user_sessions SET revoked_at = :now WHERE id = :id AND revoked_at IS NULL"),
            {"now": now, "id": auth.session_id},
        )
        write_audit_event(
            connection,
            event_type="auth.session.revoked",
            entity_type="session",
            entity_id=auth.session_id,
            actor_id=auth.id,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

