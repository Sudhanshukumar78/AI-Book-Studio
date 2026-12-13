"""Canonical, platform-neutral manuscript contract (schema version 1.0.0)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
import json
from typing import Annotated, Literal, TypeAlias
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContractModel(BaseModel):
    """Strict base type shared by every serialized contract object."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class BookGenre(StrEnum):
    FICTION = "fiction"
    NONFICTION = "nonfiction"
    OTHER = "other"


class WritingDirection(StrEnum):
    LTR = "ltr"
    RTL = "rtl"


class NodeLifecycle(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    ARCHIVED = "archived"


class NodeKind(StrEnum):
    PART = "part"
    CHAPTER = "chapter"
    SECTION = "section"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    BLOCKQUOTE = "blockquote"
    LIST = "list"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    CITATION = "citation"
    DIVIDER = "divider"


class ActorKind(StrEnum):
    USER = "user"
    AI_AGENT = "ai_agent"
    IMPORT = "import"
    SYSTEM = "system"


class ApprovalStatus(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"


class RevisionOperation(StrEnum):
    CREATE = "create"
    EDIT = "edit"
    REGENERATE = "regenerate"
    RESTORE = "restore"
    IMPORT = "import"


class Actor(ContractModel):
    kind: ActorKind
    id: UUID | None = None
    label: str | None = Field(default=None, max_length=160)


class Provenance(ContractModel):
    origin: ActorKind
    source_ids: list[UUID] = Field(default_factory=list)
    agent_run_id: UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


class StyleReference(ContractModel):
    """Semantic style token plus portable, presentation-neutral overrides."""

    token: str | None = Field(default=None, max_length=120)
    overrides: dict[str, str | int | float | bool] = Field(default_factory=dict)


class LockRecord(ContractModel):
    locked_by: UUID
    locked_at: datetime
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def lock_time_is_timezone_aware(self) -> LockRecord:
        if self.locked_at.tzinfo is None or self.locked_at.utcoffset() is None:
            raise ValueError("locked_at must include a timezone")
        return self


class NodeBase(ContractModel):
    id: UUID = Field(default_factory=uuid4)
    parent_id: UUID | None = None
    order_index: int = Field(ge=0)
    lifecycle: NodeLifecycle = NodeLifecycle.DRAFT
    style: StyleReference = Field(default_factory=StyleReference)
    provenance: list[Provenance] = Field(default_factory=list)
    lock: LockRecord | None = None


class ContainerPayload(ContractModel):
    title: str = Field(min_length=1, max_length=500)
    summary: str | None = Field(default=None, max_length=4000)


class TextPayload(ContractModel):
    text: str = Field(min_length=1)


class ListPayload(ContractModel):
    ordered: bool = False
    items: list[str] = Field(min_length=1)


class TablePayload(ContractModel):
    columns: list[str] = Field(min_length=1)
    rows: list[list[str]] = Field(default_factory=list)
    caption: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def rows_match_columns(self) -> TablePayload:
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("every table row must have one cell per column")
        return self


class FigurePayload(ContractModel):
    asset_id: UUID
    alt_text: str = ""
    decorative: bool = False
    source_note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def accessible_description(self) -> FigurePayload:
        if not self.decorative and not self.alt_text.strip():
            raise ValueError("non-decorative figures require alt_text")
        if self.decorative and self.alt_text.strip():
            raise ValueError("decorative figures must not carry redundant alt_text")
        return self


class CitationPayload(ContractModel):
    source_id: UUID
    locator: str | None = Field(default=None, max_length=500)
    display_text: str | None = Field(default=None, max_length=500)


class DividerPayload(ContractModel):
    ornament_id: UUID | None = None
    accessible_label: str | None = Field(default=None, max_length=200)


class ContainerNode(NodeBase):
    kind: Literal["part", "chapter", "section"]
    payload: ContainerPayload


class TextNode(NodeBase):
    kind: Literal["heading", "paragraph", "blockquote", "caption"]
    payload: TextPayload


class ListNode(NodeBase):
    kind: Literal["list"]
    payload: ListPayload


class TableNode(NodeBase):
    kind: Literal["table"]
    payload: TablePayload


class FigureNode(NodeBase):
    kind: Literal["figure"]
    payload: FigurePayload


class CitationNode(NodeBase):
    kind: Literal["citation"]
    payload: CitationPayload


class DividerNode(NodeBase):
    kind: Literal["divider"]
    payload: DividerPayload


ManuscriptNode: TypeAlias = Annotated[
    ContainerNode | TextNode | ListNode | TableNode | FigureNode | CitationNode | DividerNode,
    Field(discriminator="kind"),
]


class NodeRevision(ContractModel):
    id: UUID = Field(default_factory=uuid4)
    node_id: UUID
    sequence: int = Field(ge=1)
    parent_revision_id: UUID | None = None
    created_at: datetime
    actor: Actor
    operation: RevisionOperation
    change_summary: str = Field(min_length=1, max_length=2000)
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    snapshot: ManuscriptNode

    @model_validator(mode="after")
    def revision_identity_and_time_are_valid(self) -> NodeRevision:
        if self.snapshot.id != self.node_id:
            raise ValueError("revision snapshot id must match node_id")
        if self.created_at.tzinfo is None or self.created_at.utcoffset() is None:
            raise ValueError("created_at must include a timezone")
        if canonical_node_hash(self.snapshot) != self.content_sha256:
            raise ValueError("content_sha256 does not match the revision snapshot")
        return self


class ApprovalRecord(ContractModel):
    id: UUID = Field(default_factory=uuid4)
    node_id: UUID
    revision_id: UUID | None = None
    status: ApprovalStatus
    actor_id: UUID
    decided_at: datetime
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def decision_time_is_timezone_aware(self) -> ApprovalRecord:
        if self.decided_at.tzinfo is None or self.decided_at.utcoffset() is None:
            raise ValueError("decided_at must include a timezone")
        return self


class BookManifest(ContractModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    id: UUID = Field(default_factory=uuid4)
    title: str = Field(min_length=1, max_length=500)
    subtitle: str | None = Field(default=None, max_length=500)
    language: str = Field(default="en", pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
    direction: WritingDirection = WritingDirection.LTR
    genre: BookGenre = BookGenre.OTHER
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    nodes: list[ManuscriptNode] = Field(default_factory=list)
    revisions: list[NodeRevision] = Field(default_factory=list)
    approvals: list[ApprovalRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def timestamps_are_ordered_and_timezone_aware(self) -> BookManifest:
        for name, value in (("created_at", self.created_at), ("updated_at", self.updated_at)):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must include a timezone")
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot precede created_at")
        return self

    @model_validator(mode="after")
    def validate_tree_and_history(self) -> BookManifest:
        by_id = {node.id: node for node in self.nodes}
        if len(by_id) != len(self.nodes):
            raise ValueError("manuscript node IDs must be unique")

        sibling_positions: set[tuple[UUID | None, int]] = set()
        parent_kinds = {
            "part": {None},
            "chapter": {None, "part"},
            "section": {"chapter", "section"},
            "heading": {"chapter", "section"},
            "paragraph": {"chapter", "section"},
            "blockquote": {"chapter", "section"},
            "list": {"chapter", "section"},
            "table": {"chapter", "section"},
            "figure": {"chapter", "section"},
            "caption": {"figure", "table"},
            "citation": {"paragraph", "blockquote"},
            "divider": {"chapter", "section"},
        }
        for node in self.nodes:
            slot = (node.parent_id, node.order_index)
            if slot in sibling_positions:
                raise ValueError("order_index must be unique among siblings")
            sibling_positions.add(slot)
            if node.parent_id is None:
                parent_kind = None
            else:
                parent = by_id.get(node.parent_id)
                if parent is None:
                    raise ValueError("every parent_id must reference a node in this manuscript")
                if node.parent_id == node.id:
                    raise ValueError("a manuscript node cannot be its own parent")
                parent_kind = parent.kind
            if parent_kind not in parent_kinds[node.kind]:
                raise ValueError(f"{node.kind} cannot be nested under {parent_kind or 'the book'}")

        for node in self.nodes:
            visited: set[UUID] = set()
            current: ManuscriptNode | None = node
            while current is not None:
                if current.id in visited:
                    raise ValueError("manuscript hierarchy cannot contain cycles")
                visited.add(current.id)
                current = by_id.get(current.parent_id) if current.parent_id else None

        revisions_by_node: dict[UUID, list[NodeRevision]] = {}
        revisions_by_id = {revision.id: revision for revision in self.revisions}
        if len(revisions_by_id) != len(self.revisions):
            raise ValueError("revision IDs must be unique")
        for revision in self.revisions:
            if revision.node_id not in by_id:
                raise ValueError("every revision must reference a node in this manuscript")
            revisions_by_node.setdefault(revision.node_id, []).append(revision)
        for node_revisions in revisions_by_node.values():
            ordered = sorted(node_revisions, key=lambda item: item.sequence)
            sequences = [item.sequence for item in ordered]
            if sequences != list(range(1, len(ordered) + 1)):
                raise ValueError("node revision sequences must start at 1 and be contiguous")
            for index, revision in enumerate(ordered):
                expected_parent = ordered[index - 1].id if index else None
                if revision.parent_revision_id != expected_parent:
                    raise ValueError("revision history must form an append-only parent chain")

        for approval in self.approvals:
            if approval.node_id not in by_id:
                raise ValueError("every approval must reference a node in this manuscript")
            if approval.revision_id is not None:
                revision = revisions_by_id.get(approval.revision_id)
                if revision is None or revision.node_id != approval.node_id:
                    raise ValueError("approval revision must belong to its approved node")
        return self


class ExpectedRevision(ContractModel):
    node_id: UUID
    revision_id: UUID


class RegenerationRequest(ContractModel):
    """A scoped request contract; execution is delivered in later AI phases."""

    id: UUID = Field(default_factory=uuid4)
    target_node_ids: list[UUID] = Field(min_length=1)
    expected_revisions: list[ExpectedRevision] = Field(default_factory=list)
    instruction: str = Field(min_length=1, max_length=8000)
    include_descendants: bool = False
    preserve_approved: Literal[True] = True
    exclude_locked: Literal[True] = True

    @model_validator(mode="after")
    def targets_are_unique_and_revision_scoped(self) -> RegenerationRequest:
        if len(set(self.target_node_ids)) != len(self.target_node_ids):
            raise ValueError("target_node_ids must be unique")
        expected_ids = [item.node_id for item in self.expected_revisions]
        if len(set(expected_ids)) != len(expected_ids):
            raise ValueError("expected_revisions may include each node only once")
        if not set(expected_ids).issubset(self.target_node_ids):
            raise ValueError("expected revisions must refer to targeted nodes")
        return self


def canonical_node_hash(node: ManuscriptNode) -> str:
    """Return a stable SHA-256 digest for a serialized node snapshot."""

    payload = json.dumps(
        node.model_dump(mode="json"),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(payload).hexdigest()
