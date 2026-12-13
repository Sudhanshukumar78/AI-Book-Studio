"""Request and response contracts for the fiction writing workflow."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FictionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GeneratedChapterPlan(FictionModel):
    title: str = Field(min_length=1, max_length=300)
    synopsis: str = Field(min_length=1, max_length=4000)
    viewpoint: str = Field(max_length=200)
    setting: str = Field(max_length=500)
    emotional_beat: str = Field(max_length=500)
    target_word_count: int = Field(ge=250, le=5000)


class GeneratedOutline(FictionModel):
    title: str = Field(min_length=1, max_length=500)
    premise: str = Field(min_length=1, max_length=4000)
    chapters: list[GeneratedChapterPlan] = Field(min_length=3, max_length=20)


class GeneratedChapterDraft(FictionModel):
    paragraphs: list[str] = Field(min_length=1, max_length=50)


class FictionOutlineRequest(FictionModel):
    brief: str = Field(min_length=20, max_length=12000)
    tone: str = Field(default="", max_length=500)
    audience: str = Field(default="", max_length=500)
    target_chapter_count: int = Field(default=12, ge=3, le=20)
    target_words_per_chapter: int = Field(default=1800, ge=250, le=5000)


class FictionOutlineEditRequest(FictionModel):
    title: str = Field(min_length=1, max_length=500)
    premise: str = Field(min_length=1, max_length=4000)
    chapters: list[GeneratedChapterPlan] = Field(min_length=3, max_length=20)


class FictionChapterDraftRequest(FictionModel):
    direction: str = Field(default="", max_length=4000)
    include_previous_chapters: bool = True


class FictionChapterDraftEditRequest(FictionModel):
    paragraphs: list[str] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def normalize_paragraphs(self) -> "FictionChapterDraftEditRequest":
        self.paragraphs = [paragraph.strip() for paragraph in self.paragraphs if paragraph.strip()]
        if not self.paragraphs:
            raise ValueError("Provide at least one non-empty paragraph")
        if sum(len(paragraph) for paragraph in self.paragraphs) > 75000:
            raise ValueError("A chapter draft cannot exceed 75,000 characters")
        return self


class FictionReviewRequest(FictionModel):
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


class FictionOutlineChapterResponse(FictionModel):
    id: UUID
    sequence: int
    title: str
    synopsis: str
    viewpoint: str
    setting: str
    emotional_beat: str
    target_word_count: int
    manuscript_node_id: UUID | None


class FictionOutlineResponse(FictionModel):
    id: UUID
    project_id: UUID
    version: int
    title: str
    premise: str
    brief: str
    language: str
    model: str
    status: str
    created_by: UUID
    created_at: datetime
    review_decision: str | None = None
    review_comment: str | None = None
    chapters: list[FictionOutlineChapterResponse]


class FictionDraftResponse(FictionModel):
    id: UUID
    outline_chapter_id: UUID
    version: int
    paragraphs: list[str]
    body: str
    body_sha256: str
    model: str
    provider_response_id: str | None
    created_by: UUID
    created_at: datetime
    review_decision: str | None = None
    review_comment: str | None = None


class FictionDraftDiffResponse(FictionModel):
    draft_id: UUID
    against_version: int
    version: int
    unified_diff: str
