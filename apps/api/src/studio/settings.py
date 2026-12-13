"""Environment-backed API configuration."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
load_dotenv(REPOSITORY_ROOT / ".env", override=False)


def required_setting(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be configured")
    return value


APP_ENV = os.getenv("APP_ENV", "development")
DATABASE_URL = required_setting("DATABASE_URL")
REDIS_URL = required_setting("REDIS_URL")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-6.3-astra").strip()
SESSION_TTL_HOURS = int(os.getenv("STUDIO_SESSION_TTL_HOURS", "24"))
AUTH_LOGIN_LIMIT = int(os.getenv("STUDIO_AUTH_LOGIN_LIMIT", "8"))
AUTH_LOGIN_WINDOW_SECONDS = int(os.getenv("STUDIO_AUTH_LOGIN_WINDOW_SECONDS", "900"))
AUTH_REGISTER_LIMIT = int(os.getenv("STUDIO_AUTH_REGISTER_LIMIT", "3"))
AUTH_REGISTER_WINDOW_SECONDS = int(os.getenv("STUDIO_AUTH_REGISTER_WINDOW_SECONDS", "3600"))

if SESSION_TTL_HOURS < 1 or SESSION_TTL_HOURS > 720:
    raise RuntimeError("STUDIO_SESSION_TTL_HOURS must be between 1 and 720")
if min(AUTH_LOGIN_LIMIT, AUTH_LOGIN_WINDOW_SECONDS, AUTH_REGISTER_LIMIT, AUTH_REGISTER_WINDOW_SECONDS) < 1:
    raise RuntimeError("Authentication rate-limit values must be positive")

