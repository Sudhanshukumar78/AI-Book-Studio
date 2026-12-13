"""Password hashing, opaque session tokens, and Redis-backed auth throttling."""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request, status

from studio.database import redis_client
from studio.settings import (
    APP_ENV,
    AUTH_LOGIN_LIMIT,
    AUTH_LOGIN_WINDOW_SECONDS,
    AUTH_REGISTER_LIMIT,
    AUTH_REGISTER_WINDOW_SECONDS,
)

password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    type=Type.ID,
)
_DUMMY_PASSWORD_HASH = password_hasher.hash("not-a-real-user-password")


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    try:
        return password_hasher.verify(encoded_hash, password)
    except VerificationError:
        return False


def verify_unknown_user(password: str) -> None:
    verify_password(password, _DUMMY_PASSWORD_HASH)


def needs_password_rehash(encoded_hash: str) -> bool:
    return password_hasher.check_needs_rehash(encoded_hash)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def enforce_auth_rate_limit(request: Request, *, registration: bool = False) -> None:
    raw_ip = request.client.host if request.client is not None else "unknown"
    ip_digest = hashlib.sha256(raw_ip.encode("utf-8")).hexdigest()
    operation = "register" if registration else "login"
    limit = AUTH_REGISTER_LIMIT if registration else AUTH_LOGIN_LIMIT
    window = AUTH_REGISTER_WINDOW_SECONDS if registration else AUTH_LOGIN_WINDOW_SECONDS
    key = f"studio:{APP_ENV}:auth:{operation}:{ip_digest}"
    try:
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, window)
        ttl = redis_client.ttl(key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable",
            headers={"Retry-After": "5"},
        ) from exc
    if count > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts",
            headers={"Retry-After": str(max(ttl, 1))},
        )

