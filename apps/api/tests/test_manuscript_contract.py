from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from studio.manuscript.models import (
    Actor,
    ActorKind,
    BookManifest,
    NodeRevision,
    RevisionOperation,
    canonical_node_hash,
)

ROOT = Path(__file__).resolve().parents[3]


def make_manuscript() -> dict[str, object]:
    chapter_id = uuid4()
    return {
        "schema_version": "1.0.0",
        "title": "A Shared Story",
        "language": "hi-IN",
        "direction": "ltr",
        "genre": "fiction",
        "nodes": [
            {
                "id": str(chapter_id),
                "kind": "chapter",
                "order_index": 0,
                "payload": {"title": "पहला अध्याय"},
            },
            {
                "kind": "paragraph",
                "parent_id": str(chapter_id),
                "order_index": 0,
                "payload": {"text": "A Unicode-safe manuscript paragraph."},
            },
        ],
    }


def test_manifest_round_trips_with_stable_ids_and_unicode() -> None:
    first = BookManifest.model_validate(make_manuscript())
    second = BookManifest.model_validate_json(first.model_dump_json())

    assert second == first
    assert second.nodes[0].payload.title == "पहला अध्याय"
    assert second.nodes[1].parent_id == second.nodes[0].id


def test_shared_schema_artifact_and_example_match_model() -> None:
    schema_path = ROOT / "packages" / "contracts" / "manuscript-v1.schema.json"
    example_path = ROOT / "packages" / "contracts" / "examples" / "manuscript-v1.json"
    generated_schema = BookManifest.model_json_schema()
    generated_schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"

    assert json.loads(schema_path.read_text(encoding="utf-8")) == generated_schema
    assert BookManifest.model_validate_json(example_path.read_text(encoding="utf-8"))


def test_rejects_missing_parent_and_invalid_hierarchy() -> None:
    data = make_manuscript()
    data["nodes"][1]["parent_id"] = str(uuid4())

    with pytest.raises(ValidationError, match="parent_id"):
        BookManifest.model_validate(data)


def test_rejects_duplicate_sibling_positions() -> None:
    data = make_manuscript()
    data["nodes"][1]["parent_id"] = None

    with pytest.raises(ValidationError, match="order_index"):
        BookManifest.model_validate(data)


def test_rejects_invalid_table_shape_and_inaccessible_figure() -> None:
    data = make_manuscript()
    data["nodes"] = [
        {
            "kind": "chapter",
            "order_index": 0,
            "payload": {"title": "Chapter"},
        },
        {
            "kind": "table",
            "order_index": 0,
            "payload": {"columns": ["A", "B"], "rows": [["only one"]]},
        },
    ]
    with pytest.raises(ValidationError, match="one cell per column"):
        BookManifest.model_validate(data)

    data["nodes"][1] = {
        "kind": "figure",
        "order_index": 0,
        "payload": {"asset_id": str(uuid4())},
    }
    with pytest.raises(ValidationError, match="alt_text"):
        BookManifest.model_validate(data)


def test_revision_hash_and_append_only_parent_chain() -> None:
    book = BookManifest.model_validate(make_manuscript())
    node = book.nodes[0]
    revision = NodeRevision(
        node_id=node.id,
        sequence=1,
        created_at=datetime.now(timezone.utc),
        actor=Actor(kind=ActorKind.USER, id=uuid4()),
        operation=RevisionOperation.CREATE,
        change_summary="Initial chapter",
        content_sha256=canonical_node_hash(node),
        snapshot=node,
    )
    book = book.model_copy(update={"revisions": [revision]})
    assert BookManifest.model_validate(book.model_dump()) == book

    invalid = book.model_dump()
    invalid["revisions"][0]["content_sha256"] = "0" * 64
    with pytest.raises(ValidationError, match="does not match"):
        BookManifest.model_validate(invalid)


def test_regeneration_request_scopes_targets_and_expected_revisions() -> None:
    from studio.manuscript.models import RegenerationRequest

    target = uuid4()
    with pytest.raises(ValidationError, match="must be unique"):
        RegenerationRequest(
            target_node_ids=[target, target],
            instruction="Rewrite this paragraph",
        )

    with pytest.raises(ValidationError, match="preserve_approved"):
        RegenerationRequest(
            target_node_ids=[target],
            instruction="Rewrite this paragraph",
            preserve_approved=False,
        )

