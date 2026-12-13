"""Contracts for non-fiction research and source-linked drafts."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator


class ResearchModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResearchRequest(ResearchModel):
    query: str = Field(min_length=10, max_length=12000)


class SourceCreate(ResearchModel):
    url: AnyHttpUrl = Field(max_length=2048)
    title: str = Field(min_length=1, max_length=1000)
    authors: list[str] = Field(default_factory=list, max_length=20)
    publisher: str | None = Field(default=None, max_length=500)
    published_on: date | None = None
    source_type: Literal["web_page", "book", "journal", "report", "dataset", "other"] = "web_page"
    locator: str | None = Field(default=None, max_length=500)
    excerpt: str | None = Field(default=None, max_length=12000)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("url")
    @classmethod
    def url_must_not_contain_credentials(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.username is not None or value.password is not None:
            raise ValueError("source URLs cannot contain embedded credentials")
        return value


class SourceEdit(ResearchModel):
    title: str | None = Field(default=None, min_length=1, max_length=1000)
    authors: list[str] | None = Field(default=None, max_length=20)
    publisher: str | None = Field(default=None, max_length=500)
    published_on: date | None = None
    source_type: Literal["web_page", "book", "journal", "report", "dataset", "other"] | None = None
    locator: str | None = Field(default=None, max_length=500)
    excerpt: str | None = Field(default=None, max_length=12000)
    notes: str | None = Field(default=None, max_length=4000)
    status: Literal["active", "archived"] | None = None

    @model_validator(mode="after")
    def required_patch_values_cannot_be_null(self) -> "SourceEdit":
        for name in ("title", "authors", "source_type", "status"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null; provide a value or omit the field")
        return self


class ResearchSourceResponse(ResearchModel):
    id: UUID
    url: AnyHttpUrl
    title: str
    authors: list[str]
    publisher: str | None
    published_on: date | None
    source_type: str
    locator: str | None
    excerpt: str | None
    notes: str | None
    origin: str
    status: str
    created_at: datetime


class ResearchCitationResponse(ResearchModel):
    ordinal: int
    source_id: UUID
    start_index: int
    end_index: int


class ResearchRunResponse(ResearchModel):
    id: UUID
    query: str
    report: str
    model: str
    provider_response_id: str | None
    created_at: datetime
    sources: list[ResearchSourceResponse]
    citations: list[ResearchCitationResponse]


class EvidenceParagraph(ResearchModel):
    text: str = Field(min_length=1, max_length=12000)
    source_ids: list[UUID] = Field(min_length=1, max_length=12)


class GeneratedNonfictionDraft(ResearchModel):
    paragraphs: list[EvidenceParagraph] = Field(min_length=1, max_length=60)


class NonfictionDraftRequest(ResearchModel):
    title: str = Field(min_length=1, max_length=500)
    brief: str = Field(min_length=20, max_length=12000)
    source_ids: list[UUID] = Field(min_length=1, max_length=30)
    research_run_id: UUID | None = None
    series_id: UUID | None = None
    target_word_count: int = Field(default=1200, ge=250, le=5000)


class NonfictionDraftEditRequest(ResearchModel):
    paragraphs: list[EvidenceParagraph] = Field(min_length=1, max_length=60)


class NonfictionReviewRequest(ResearchModel):
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


class NonfictionDraftParagraph(ResearchModel):
    sequence: int
    text: str
    source_ids: list[UUID]


class NonfictionDraftResponse(ResearchModel):
    id: UUID
    series_id: UUID
    version: int
    title: str
    brief: str
    research_run_id: UUID | None
    paragraphs: list[NonfictionDraftParagraph]
    body: str
    body_sha256: str
    model: str
    provider_response_id: str | None
    created_by: UUID
    created_at: datetime
    review_decision: str | None = None
    review_comment: str | None = None


class NonfictionDraftDiffResponse(ResearchModel):
    draft_id: UUID
    against_version: int
    version: int
    unified_diff: str
