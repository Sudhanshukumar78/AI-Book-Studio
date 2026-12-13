# Product architecture and phase plan

**Project:** Universal AI Agentic Writing & Publishing Studio  
**Prepared:** 2026-12-13  
**Status:** P0 and P1 complete; P2 is waiting for explicit approval.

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

The P1 PostgreSQL migration plan is `apps/api/migrations/0001_manuscript_contract.sql`: normalized book, node, revision, and approval tables; JSONB for typed payload and metadata; relational identity/order constraints; and immutable revision snapshots. The migration is not applied until database-backed persistence is introduced. Version edits as append-only revisions with optimistic concurrency; support restore, compare, lock, approve, and selective regeneration without losing prior content. A regeneration request contract scopes targets and expected revisions. Binary assets remain in object storage and are referenced by UUID.

Core entity families: users and workspaces; memberships and roles; book projects; manuscript nodes and revisions; comments and approvals; research sources and citations; assets and licenses; design themes and templates; generation requests and agent runs; export jobs and publication artifacts; audiobook tracks; audit events. Tenant scope and authorization must be enforced at service and database boundaries. Detailed ERD, schema migrations, and canonical JSON schema are P1 deliverables, not P0 claims.

## API architecture

FastAPI exposes /api/v1 domain routers for identity, workspaces, projects, manuscripts, research, generation, assets, design, exports, and audio as phases deliver them. Use Pydantic request/response contracts generated into OpenAPI, opaque IDs, pagination, idempotency keys for create/generate/export requests, consistent problem responses, request correlation IDs, and explicit rate/usage controls. Long tasks return a job resource; clients can poll or subscribe to progress over SSE. Keep /health/live for process liveness and add dependency-aware readiness only with actual dependency clients.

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
| P2 | Identity, authentication, workspace and project management | Secure auth, ownership boundaries, project CRUD and audit trail |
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

P1 is complete. No identity, workspace, project CRUD, or persistent manuscript service was implemented. Wait for explicit approval before starting P2.

## Decisions for later phases

Select cloud/object-storage provider, production authentication and billing, task queue/deployment topology, model routing and data-retention policy, exact print specifications, audiobook voice provider/licensing, and supported language/market commitments when their phase is reached. These choices do not block P0.
