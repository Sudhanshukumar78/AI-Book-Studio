"""Contracts for generated and user-edited topic trees."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TopicModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GeneratedHeadline(TopicModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=1500)


class GeneratedSubtopic(TopicModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=2000)
    headlines: list[GeneratedHeadline] = Field(min_length=2, max_length=8)


class GeneratedTopic(TopicModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=3000)
    subtopics: list[GeneratedSubtopic] = Field(min_length=2, max_length=8)


class GeneratedTopicOutline(TopicModel):
    title: str = Field(min_length=1, max_length=500)
    topics: list[GeneratedTopic] = Field(min_length=3, max_length=8)


class GeneratedNodeContent(TopicModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=3000)


class GeneratedTopicBranch(GeneratedNodeContent):
    subtopics: list[GeneratedSubtopic] = Field(min_length=2, max_length=8)


class GeneratedSubtopicBranch(GeneratedNodeContent):
    headlines: list[GeneratedHeadline] = Field(min_length=2, max_length=8)


class TopicTreeNode(TopicModel):
    id: UUID = Field(default_factory=uuid4)
    kind: Literal["topic", "subtopic", "headline"]
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=3000)
    locked: bool = False
    children: list["TopicTreeNode"] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def child_kinds_match_depth(self) -> "TopicTreeNode":
        expected = {"topic": "subtopic", "subtopic": "headline", "headline": None}[self.kind]
        if expected is None and self.children:
            raise ValueError("headlines cannot contain child nodes")
        if expected is not None and any(child.kind != expected for child in self.children):
            raise ValueError(f"{self.kind} children must be {expected} nodes")
        return self


class TopicPlanRequest(TopicModel):
    brief: str = Field(min_length=20, max_length=12000)
    target_topics: int = Field(default=5, ge=3, le=8)
    target_subtopics: int = Field(default=3, ge=2, le=6)
    target_headlines: int = Field(default=4, ge=2, le=6)


class TopicPlanEditRequest(TopicModel):
    expected_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=500)
    brief: str = Field(min_length=20, max_length=12000)
    topics: list[TopicTreeNode] = Field(min_length=1, max_length=12)


class TopicRegenerateRequest(TopicModel):
    expected_version: int = Field(ge=1)
    scope: Literal["node", "subtree"] = "node"
    direction: str = Field(default="", max_length=3000)
    target_subtopics: int = Field(default=3, ge=2, le=6)
    target_headlines: int = Field(default=4, ge=2, le=6)


class TopicLockRequest(TopicModel):
    expected_version: int = Field(ge=1)
    locked: bool


class TopicReviewRequest(TopicModel):
    expected_version: int = Field(ge=1)
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


class TopicPlanResponse(TopicModel):
    id: UUID
    project_id: UUID
    version_id: UUID
    version: int
    title: str
    brief: str
    topics: list[TopicTreeNode]
    operation: str
    target_node_id: UUID | None
    scope: str | None
    review_decision: str | None = None
    review_comment: str | None = None
    created_by: UUID
    created_at: datetime


class TopicPlanVersionSummary(TopicModel):
    version_id: UUID
    version: int
    operation: str
    target_node_id: UUID | None
    scope: str | None
    review_decision: str | None
    created_by: UUID
    created_at: datetime


class TopicPlanDiffResponse(TopicModel):
    plan_id: UUID
    from_version: int
    to_version: int
    unified_diff: str
