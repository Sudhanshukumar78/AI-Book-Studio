# Canonical manuscript data model (P1)

## Contract

The canonical payload is JSON Schema 2020-12, version `1.0.0`, generated from `BookManifest` in `apps/api/src/studio/manuscript/models.py`. The API validates and returns the same contract for web and mobile clients. The example is `packages/contracts/examples/manuscript-v1.json`.

Each book has locale, writing direction, genre, timestamps, and ordered semantic nodes. Nodes use immutable UUID identities and parent/order references rather than page positions, so editing a node does not change its identity or couple it to a print layout. The node union covers parts, chapters, sections, headings, paragraphs, block quotes, lists, tables, figures, captions, citations, and dividers. Typed payloads keep platform-specific rendering out of the shared model.

Every node carries lifecycle, style-token references, provenance, and an optional lock record. Approval records point to a node and may be tied to an exact revision. Per-node revisions carry a typed snapshot, actor, operation, timestamp, append-only sequence, parent revision, summary, and SHA-256 digest. Regeneration requests identify their target node IDs and optional expected revision IDs. The contract requires preserving approved nodes and excluding locked nodes; a later service must also enforce this against persisted state.

The model validates unique IDs, valid parent references, permitted parent-child kinds, sibling ordering, acyclic hierarchy, revision identity/hash/sequence chains, and approval references. AI runs do not write this contract directly; later orchestration phases will propose validated operations for user review.

## Storage mapping

`apps/api/migrations/0001_manuscript_contract.sql` maps book metadata, node identity and ordering, append-only revisions, and approvals to normalized PostgreSQL tables. Typed payload, style, provenance, lock, actor, and revision snapshot data use JSONB, with relational keys retained for identity and referential integrity. Sibling order is unique per parent, including book-root nodes. Binary assets remain outside PostgreSQL and are referenced by asset UUIDs.

This migration is the P1 schema artifact; it has not been applied to a running database. P2 adds workspace/user ownership and authorization boundaries before any project CRUD or tenant data is exposed. Revision writes must append and must not update or delete prior snapshots; service-level enforcement and database audit controls are part of the later persistence/security work.

## Compatibility and limits

Adding optional fields can be handled within a compatible contract revision. Changing node meaning, discriminator values, required fields, or revision semantics requires a new major schema version and an explicit migration. The JSON Schema represents field-level validation; cross-node hierarchy and history rules are enforced by the Pydantic model and API validation endpoint.

The P1 validation endpoint is stateless. It proves the model can validate and round-trip payloads; it does not create books, authenticate users, persist edits, or run regeneration. Those belong to later approved phases.
