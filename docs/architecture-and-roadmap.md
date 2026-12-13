# Product architecture and phase plan

**Project:** Universal AI Agentic Writing & Publishing Studio  
**Prepared:** 2026-12-13  
**Status:** P0 through P5 complete; P6 is waiting for explicit approval.

## Product boundary

One commercial book-production workspace for fiction and non-fiction. The user owns the manuscript and controls every semantic unit and production decision. AI is an assistive, traceable workflow that proposes changes; it does not silently replace approved or locked content. Web, Android, and iOS share the same API and canonical manuscript contract.

## System architecture

Clients: Next.js web, React Native Android, React Native iOS. They call a versioned FastAPI API over HTTPS; SSE streams progress for long jobs. The API modular monolith owns identity, projects, manuscript, research, assets, design, publishing, and audiobook domains. PostgreSQL stores transactional data and workflow metadata. Redis supports cache and transient coordination. LangGraph workers execute bounded AI workflows using OpenAI APIs. S3-compatible object storage holds originals and derived publication assets.

Start as a modular monolith with separately deployable background workers. Keep domain boundaries and API contracts explicit; split services only after measured load or operational needs justify it. Put long-running research, generation, image, layout, and audio jobs behind a durable queue. Persist workflow checkpoints and artifacts so work can pause, resume, be reviewed, or be retried safely.

## Technology baseline

Checked against upstream release/support pages on 2026-12-13. Use maintained stable lines and lock exact patch versions when each workspace is installed. Recheck versions before every later phase that introduces a new platform or major dependency.

| Area | Baseline | Use |
| --- | --- | --- |
| Web | Next.js 16.5.1, React 19.3, TypeScript 5.9+ | Responsive browser product |
| Mobile | React Native 0.89, TypeScript, Node.js 24 LTS | Android and iOS; Expo SDK alignment to be confirmed in P12 |
| API | Python 3.13, FastAPI 0.163.x, Pydantic 2 | Versioned HTTP API and validation |
| Data | PostgreSQL 19 | Transactional product data, JSONB metadata, full-text and relational constraints |
| Cache/jobs | Redis 8.12+ | Cache, throttling primitives, transient coordination; durable job state remains with the worker system |
| Agent orchestration | LangGraph 1.3.x | Explicit workflows, checkpointing, human review, bounded retries |
| Model provider | OpenAI API behind an internal provider interface | Model access, structured outputs, usage and safety policy |
| Files | S3-compatible object storage | Original and derived image, audio, and publication artifacts |
| Local environment | Docker Compose | Repeatable local PostgreSQL and Redis |
| Delivery | GitHub Actions CI; container deployment selected in P17 | Checks, tests, build artifacts, deploy gates |

Sources: [Next.js 16.5.1 release](https://github.com/vercel/next.js/releases/tag/v16.5.1), [Next.js security advisories](https://github.com/vercel/next.js/security/advisories), [React Native releases](https://reactnative.dev/releases/overview), [Python releases](https://www.python.org/downloads/source/), [FastAPI release notes](https://fastapi.tiangolo.com/release-notes/), [PostgreSQL 19 announcement](https://www.postgresql.org/about/press/presskit19/en/), [Node.js release schedule](https://nodejs.org/en/about/previous-releases), [Redis release notes](https://redis.io/docs/latest/develop/whats-new/), [LangGraph package releases](https://pypi.org/project/langgraph/), and [OpenAI API documentation](https://platform.openai.com/docs/).

## Canonical manuscript and data architecture (P1 implementation)

The implemented contract is a platform-neutral, versioned semantic tree rather than a page-layout document. A book has stable identity, metadata, language, genre, and ordered nodes. Parts contain chapters; chapters contain sections and semantic content nodes, including headings, paragraphs, lists, tables, figures, captions, citations, and decorative elements. Every node has an immutable ID, type, parent/order relation, typed content payload, style references, lifecycle state, provenance, and lock state. The canonical model and API are in `apps/api/src/studio/manuscript/`; clients share `packages/contracts/manuscript-v1.schema.json`.

The P1 PostgreSQL migration is `apps/api/migrations/0001_manuscript_contract.sql`: normalized book, node, revision, and approval tables; JSONB for typed payload and metadata; relational identity/order constraints; and immutable revision snapshots. P2 adds users, workspaces, memberships, projects, sessions, and audit events in `0002_identity_workspaces_projects.sql`. Apply numbered migrations with `apps/api/scripts/migrate.py`. Version edits as append-only revisions with optimistic concurrency; support restore, compare, lock, approve, and selective regeneration without losing prior content. A regeneration request contract scopes targets and expected revisions. Binary assets remain in object storage and are referenced by UUID.

Core entity families: users and workspaces; memberships and roles; book projects; manuscript nodes and revisions; comments and approvals; research sources and citations; assets and licenses; design themes and templates; generation requests and agent runs; export jobs and publication artifacts; audiobook tracks; audit events. Tenant scope and authorization must be enforced at service and database boundaries. Detailed ERD, schema migrations, and canonical JSON schema are P1 deliverables, not P0 claims.

## API architecture

FastAPI exposes /api/v1 domain routers for identity, workspaces, projects, manuscripts, research, generation, assets, design, exports, and audio as phases deliver them. P2 provides registration, login, current-user, logout, workspace and member management, audit reads, and project CRUD/archive. Passwords are Argon2id hashed; opaque bearer tokens are returned once and stored as SHA-256 digests; Redis applies per-IP login and registration throttles. Workspace roles gate reads and edits, and inaccessible workspaces return 404. P2 does not yet provide email verification, password recovery, OAuth, cookie sessions, or a client sign-in UI. Use Pydantic request/response contracts generated into OpenAPI, opaque IDs, pagination, idempotency keys for create/generate/export requests, consistent problem responses, request correlation IDs, and explicit rate/usage controls. Long tasks return a job resource; clients can poll or subscribe to progress over SSE. `/health/live` checks process liveness and `/health/ready` checks Postgres and Redis.

## UI and user-control architecture

Web uses responsive, keyboard-accessible Next.js screens. Android and iOS use React Native with native navigation and platform behavior. Shared TypeScript packages will hold API clients, validation/contract types, design tokens, and pure cross-platform business rules where practical. Navigation follows the user's work: dashboard, create book, fiction/non-fiction/research, outline and headline studio, manuscript editor, visual studio, design, typesetting, publishing, audiobook, and project settings. The editor uses a hierarchical tree plus focused writing canvas and properties panel. Every AI change is previewed as a diff and requires user acceptance; node locks, approvals, and version restore are first-class controls.

Accessibility, localization, and Indic scripts are foundational constraints: semantic controls, keyboard support, screen-reader labels, font and line-height choices, Unicode normalization awareness, and no assumption that text direction or word boundaries are English-only.

## AI agent architecture

Use bounded LangGraph workflows, not unconstrained autonomous agents. A workflow declares typed input/output, allowed tools, model policy, budget/time limit, cancellation, checkpoint, and audit record. Initial roles: planner/orchestrator; fiction editor; non-fiction researcher; outline architect; source verifier; copy editor; visual prompt designer; layout preflight; audiobook narrator/QA. Agents produce proposed manuscript operations with source/provenance and confidence; schema validation, policy checks, citation checks, and human approval gate writes. Tool permissions are least-privilege and scoped to a project; prompt injection in retrieved research is treated as untrusted data. Track model/version, prompt template, inputs, outputs, token/cost use, retries, approvals, and rollback linkage for each run.

## Repository layout

- apps/api: FastAPI app, domain modules, migrations, tests
- apps/web: Next.js browser application
- apps/mobile: React Native app (P12/P13)
- packages/contracts: canonical JSON Schema and examples (P1)
- packages/ui: shared design tokens/components as feasible
- packages/api-client: generated/shared typed API client
- packages/publishing: format-neutral rendering interfaces
- infra/containers: production container definitions (later phase)
- infra/deployment: environment-specific deployment (P17)
- docs: architecture, decisions, and phase records

## Phase roadmap and gates

Only one phase is implemented at a time. Each phase ends with its own completion report, acceptance criteria, and explicit approval gate. Scope beyond the active phase is not pulled forward.

| Phase | Scope | Exit evidence |
| --- | --- | --- |
| P0 | Repository foundation, architecture, local services, CI, API/web shells | Reproducible setup; health route; CI checks/build pass |
| P1 | Canonical semantic manuscript model | Versioned schema, migration plan, examples and round-trip contract tests approved |
| P2 | Identity, authentication, workspace and project management | Argon2id passwords, revocable sessions, role checks, project CRUD, audit trail, integration tests |
| P3 | Fiction writing engine | Outline-to-chapter workflow, user review/diff, version history |
| P4 | Non-fiction research/writing | Source records, citations, evidence-linked drafts and review gates |
| P5 | Topic, subtopic and headline studio | Editable outline tree and scoped regeneration |
| P6 | Multi-agent orchestration | Typed workflows, checkpoints, budgets, cancellation, tracing and approvals |
| P7 | Advanced manuscript editor | Hierarchy navigation, editing, comments, compare/restore, lock/approve |
| P8 | Image generation | Asset pipeline, provenance, editing and node association |
| P9 | Design templates and dividers | User-adjustable theme tokens, templates and safe SVG ornaments |
| P10 | Typesetting | Deterministic layout model, preview and preflight findings |
| P11 | Responsive web product | Integrated accessible web workflows through approved modules |
| P12 | Android app | Shared contracts, native UX, offline/error behavior and release checks |
| P13 | iOS app | Shared contracts, native UX, offline/error behavior and release checks |
| P14 | Multi-format publishing | Validated EPUB, DOCX, PDF and print-ready output pipelines |
| P15 | Audiobook production | Narration, track editing, pronunciation controls and audio QA |
| P16 | Multilingual and accessibility | Indic typography, localization and accessibility acceptance |
| P17 | Security, testing, production deployment | Threat review, operational controls, performance evidence, backup/restore and deployment runbook |

## P0 acceptance criteria

- [x] No existing implementation was overwritten; the two candidate folders were inspected and were empty shells.
- [x] Initial product, system, data, API, UI, and agent architecture plus all phase gates are documented.
- [x] Local PostgreSQL and Redis services are described by Compose with health checks.
- [x] API liveness endpoint and automated route tests are implemented.
- [x] Responsive web foundation with a live API connection check and root workspace scripts is implemented.
- [x] CI workflow is configured for backend tests/lint and web typecheck/build.
- [x] Initialize Git metadata and connect the project checkout to `origin/main`.

### P0 verification record

- API editable install: passed in an isolated copy. API tests: 2 passed on Python 3.14.3 with FastAPI 0.163.2. Two upstream deprecation warnings appeared from the current FastAPI/Starlette test client stack.
- Ruff: passed with cache disabled.
- Docker Compose: configuration validation passed; containers were not started.
- Web: initial 16.4.0 build stopped on a Next.js security advisory. Updated to upstream Next.js 16.5.1; isolated npm ci, typecheck, production build, and full npm audit pass with zero reported vulnerabilities.
- Git: the local checkout tracks `origin/main`; the P0 foundation was pushed before P1 began.

P0 code, architecture, CI foundation, and Git connection are in place. P1 began after Git repair and the user's explicit approval.

## P1 acceptance criteria

- [x] Versioned `BookManifest` contract with typed semantic node payloads for prose, structure, lists, tables, figures, citations, and dividers.
- [x] Stable node IDs, parent/order validation, style references, provenance, lifecycle, lock and approval records.
- [x] Append-only per-node revision snapshots with actor, operation, parent chain, timezone-aware timestamps, and verified SHA-256 digest.
- [x] Scoped regeneration request contract with target IDs, expected revisions, and approved/locked-content safeguards enforced by the request schema.
- [x] Shared JSON Schema 2020-12 artifact, example payload, stateless validation endpoint, and schema endpoint for client consumption.
- [x] PostgreSQL migration artifact and storage mapping documented; no database migration is applied in this phase.
- [x] API tests and lint checks pass.

### P1 verification record

- API tests: 12 passed on Python 3.14.3, FastAPI 0.163.2, and Pydantic 2.14.4. Existing upstream deprecation warnings remain in FastAPI/Starlette's telemetry and test client stack.
- Ruff: passed for API source, scripts, and tests.
- `GET /api/v1/manuscripts/schema` returns the canonical schema; `POST /api/v1/manuscripts/validate` validates and round-trips payloads and rejects invalid hierarchy with HTTP 422.
- The shared schema artifact was generated from `BookManifest` and checked for exact parity by tests; the shared example validates against the same model.
- Database migration SQL was added but not executed because P1 is a contract and schema phase; database-backed persistence follows project ownership/authentication in P2.

P1 was completed and approved before P2 began.

## P2 acceptance criteria

- [x] Additive database migration for users, workspaces, memberships, projects, bearer sessions, and audit events; numbered migration runner supports repeatable application.
- [x] Register and authenticate accounts with Argon2id password hashes, normalized email addresses, generic login failures, Redis throttles, expiring sessions, and logout revocation.
- [x] Create and list workspaces; manage member invitations by existing account, role-scoped membership removal, and administrator audit reads.
- [x] Create, list, read, update, and archive workspace projects linked to canonical P1 manuscripts.
- [x] Enforce workspace visibility and editor/admin role requirements in API routes; record key account, workspace, membership, and project events.
- [x] Add live/readiness health checks and database-backed API integration tests in CI with Postgres and Redis services.

### P2 verification record

- API integration and contract tests: 15 passed on Python 3.14.3, FastAPI 0.163.2, SQLAlchemy 2.1.10, PostgreSQL 19, and Redis 8.12. The test run reported two upstream deprecation warnings (FastAPI telemetry and Starlette's HTTPX test client).
- Ruff: passed for API source, migration scripts, and tests.
- Migration runner applied `0001_manuscript_contract.sql` and `0002_identity_workspaces_projects.sql` to the local development database and a separate `studio_p2_test` database.
- Registration, login, duplicate registration, wrong-password rejection, session digest storage, logout revocation, workspace role restrictions, cross-workspace privacy, project lifecycle, and audit access were exercised by integration tests.
- CI now provisions PostgreSQL and Redis, applies migrations, then runs the API test suite. The web build and typecheck remain configured as before.

P2 was completed and approved before P3 began.

## P3 acceptance criteria

- [x] Add a project-scoped fiction generation API with authenticated workspace access and editor-only writes.
- [x] Generate a schema-validated outline, retain user-edited outline versions, and require explicit outline approval before chapter drafting.
- [x] Generate versioned chapter drafts with earlier approved chapter context, provide a unified diff, and record an editorial decision for each draft.
- [x] Let users edit generated chapter prose as a new immutable draft version; preserve user authorship/provenance when approved.
- [x] Apply approved chapter prose as individually addressable canonical P1 paragraph nodes, each with an immutable revision and approval record; preserve prior revisions and archive superseded paragraphs.
- [x] Persist outline, draft, review, and AI provider response metadata in additive migration `0003_fiction_writing.sql`; add audit events for generation, edits, and review actions.
- [x] Recheck chapter locks while serializing draft persistence, so a chapter locked during model generation cannot accept a stale result.
- [x] Validate model output with OpenAI Structured Outputs and return a clear service-unavailable response when the API key is not configured.

### P3 verification record

- P3 integration tests: 5 passed, covering typed provider requests/error mapping, outline revision/rejection/approval, editor and project scoping, chapter ordering, prior-approved-chapter continuity, manual prose edits and provenance, version diffs/history, chapter locks including a lock applied while generation is in flight, canonical revisions/approvals, and missing-key handling.
- Full API tests: 25 passed on Python 3.14.3 with local PostgreSQL and Redis. Ruff passed. One upstream FastAPI telemetry deprecation warning remains.
- A live provider smoke test was attempted using a three-chapter outline and one short chapter request. OpenAI returned HTTP 429 `credit_balance_exhausted` before producing the outline; no generated output was persisted. The configured key loads, but live account credits/model access could not be validated.
- Migration runner applied `0003_fiction_writing.sql` to the isolated local test database. The migration uses composite manuscript/node foreign keys to preserve P1 manuscript scoping.
- P3 exposes backend APIs only; see the [fiction API workflow guide](fiction-api-workflow.md). The fiction studio interface remains part of the later web-app phase. Live generation requires a configured `OPENAI_API_KEY` and available API credits; async orchestration and streaming remain in P6.

P3 was completed and approved before P4 began.

## P4 acceptance criteria

- [x] Add project-scoped, role-checked source records with manual entry, metadata editing, archive state, and private visibility.
- [x] Search the live web through the Responses API `web_search` tool; store the resulting research report, actual URL citation annotations, source records, citation offsets, model, and response ID.
- [x] Generate non-fiction paragraphs from a selected source set and optional research run. Require at least one selected project source per paragraph and reject any provider citation outside that set.
- [x] Support user-edited draft versions, version comparison, and explicit approve/reject reviews.
- [x] On approval, materialize the chapter, prose paragraphs, and citation nodes in the canonical P1 manuscript with revision and approval records. Preserve previous versions and archive superseded paragraphs/citations.
- [x] Add tenant-aware foreign keys and audit events for source, research, draft, and review operations.

### P4 verification record

- P4 tests: 6 passed, covering required web-search configuration, citation extraction and range validation, research/source persistence, source-grounded generation, selected-source and tenant-boundary enforcement, draft revisions after review, version diffs and history, approval and rejection behavior, canonical paragraph/citation materialization, provenance, archival of replaced content, source edits/archive/reactivation, duplicate URLs, genre checks, and viewer/editor permissions. Provider calls were mocked.
- Full API suite: 28 passed on Python 3.14.3 with local PostgreSQL and Redis. Ruff and AST parsing of 34 Python files passed. The test run required clearing a stale local registration throttle counter in Redis because integration tests share the local TestClient IP. One upstream FastAPI telemetry deprecation warning remains.
- Migration runner applied `0004_research_nonfiction.sql` to the local development database. The migration adds project-scoped source/research records, cited draft versions, and canonical node mappings.
- Concurrent research runs that discover the same URL now reuse the project source record instead of surfacing a uniqueness error. The research route uses synchronous Responses API web search with a four-call cap. Live research and generation could not be verified because the configured OpenAI account previously returned `credit_balance_exhausted`; durable background workflows remain in P6.
- `docs/research-api-workflow.md` documents the end-to-end API steps and common user-facing errors. P4 is API-only; its interactive web and mobile studios remain scheduled for P11–P13.

P4 was completed and approved before P5 began.

## P5 acceptance criteria

- [x] Generate a language- and genre-aware book outline with requested topic, subtopic, and headline counts, using structured model output.
- [x] Provide project-scoped list/read endpoints, editable tree versions, node locks, version history, and diffs.
- [x] Regenerate only a selected node or its descendants, preserve siblings and stable IDs, enforce locks on changed branches, and reject stale concurrent updates.
- [x] Record explicit approve/reject decisions, audit events, tree checksums, provider model, and response IDs.
- [x] Restrict writes to workspace editors and preserve tenant-scoped project/version references in PostgreSQL.

### P5 verification record

- P5 integration tests: 5 passed. Coverage includes exact generated outline counts, no persistence after provider-count mismatch, versioned manual edits and diffs, minimum tree shape, stale edit/lock/review preconditions, in-flight regeneration conflicts, locked branch enforcement, stable unaffected nodes, review rejection and duplicate-review rejection, viewer/editor permissions, and project isolation. Provider output was mocked.
- Full API suite: 31 passed on Python 3.14.3 with local PostgreSQL and Redis. Ruff and Python AST parsing passed. The suite was run after clearing the local registration throttle counter shared by TestClient requests. One upstream FastAPI telemetry deprecation warning remains.
- Migration runner applied `0005_topic_plans.sql` to the local development database. Immutable plan versions store the canonical topic tree JSONB and SHA-256 checksum, with optional model/provider response identifiers.
- Mutating edit, lock, regeneration, and review requests now require `expected_version`; stale requests return HTTP 409 and must reload the current plan. The API rejects topics and subtopics with fewer than two children, and validates exact counts returned by the provider before saving.
- `docs/topic-api-workflow.md` documents the author workflow and version-conflict recovery. P5 exposes backend APIs only; the topic studio interface remains in P11. Durable asynchronous orchestration and streaming remain in P6.

P5 is complete. P6 (multi-agent orchestration) requires your explicit approval before implementation.

## Decisions for later phases

Select cloud/object-storage provider, production authentication and billing, task queue/deployment topology, model routing and data-retention policy, exact print specifications, audiobook voice provider/licensing, and supported language/market commitments when their phase is reached. These choices do not block P0.
