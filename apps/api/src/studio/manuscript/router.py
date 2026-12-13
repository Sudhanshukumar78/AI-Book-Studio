"""Versioned, stateless endpoints for manuscript contract validation."""

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from studio.manuscript.models import BookManifest

router = APIRouter(prefix="/api/v1/manuscripts", tags=["manuscripts"])


class ValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: Literal[True] = True
    schema_version: Literal["1.0.0"]
    manuscript: BookManifest


@router.get("/schema", summary="Get the canonical manuscript JSON Schema")
def manuscript_schema() -> dict[str, Any]:
    """Return the machine-readable v1 contract used by all client platforms."""
    return BookManifest.model_json_schema()


@router.post("/validate", response_model=ValidationResult, summary="Validate a manuscript")
def validate_manuscript(manuscript: BookManifest) -> ValidationResult:
    """Validate hierarchy and round-trip a canonical manuscript without storing it."""
    return ValidationResult(schema_version=manuscript.schema_version, manuscript=manuscript)

