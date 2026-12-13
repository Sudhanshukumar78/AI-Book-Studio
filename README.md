# AI-Book-Studio

## Universal AI Agentic Writing & Publishing Studio

Cross-platform product foundation for researching, writing, designing, typesetting, and publishing books. The approved project brief is captured in [the architecture and phase plan](docs/architecture-and-roadmap.md).

## Phase status

P0 established the repository and local development foundation. P1 added the canonical manuscript contract. P2 added API account authentication, workspace membership, project management, and audit history. P3 provides reviewed, versioned fiction outlines and chapter prose through the API. P4 provides project-scoped web research, editable source records, evidence-linked non-fiction drafts, and reviewed manuscript citations. P5 provides editable, versioned topic trees with node locks, scoped regeneration, diffs, and review. The P5 backend is ready; its UI is scheduled for P11. P6 remains gated on your approval.

## Requirements

- Node.js 24 LTS and npm
- Python 3.13 (the backend supports Python 3.11+)
- Docker Engine/Desktop with Docker Compose

The versions were checked against upstream release/support pages on 2026-12-13. See the architecture document for the recorded baseline and links. Recheck versions when a phase adds a framework or platform-specific native tooling.

## Local development

1. Copy .env.example to .env and replace the local database password.
2. Start PostgreSQL and Redis: docker compose up -d postgres redis.
3. From `apps/api`, create and activate `.venv`, then install the API with `pip install -e ".[dev]"`.
4. From the repository root, apply database migrations: `python apps/api/scripts/migrate.py`.
5. From `apps/api`, start the API: `uvicorn studio.main:app --reload`.
6. From the repository root, start the web app: `npm ci` then `npm run dev:web`.
7. Open [http://localhost:3000](http://localhost:3000) and [http://localhost:8000/health/live](http://localhost:8000/health/live). Dependency readiness is available at [http://localhost:8000/health/ready](http://localhost:8000/health/ready).

To enable fiction writing, non-fiction research, non-fiction drafting, and topic outline generation, set `OPENAI_API_KEY` in the repository `.env` file. `OPENAI_MODEL` defaults to `gpt-6.3-astra`. Generation is optional; the API starts without a key and returns HTTP 503 when a generation request needs an unconfigured provider. Fiction routes are under `/api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction`; follow the [fiction API workflow](docs/fiction-api-workflow.md). Research routes are under `/api/v1/workspaces/{workspace_id}/projects/{project_id}/research`; follow the [non-fiction research API workflow](docs/research-api-workflow.md). Topic plan routes are under `/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics`; follow the [topic planning API workflow](docs/topic-api-workflow.md).

The compose database password is for local development only. P2 provides bearer-token authentication through the API; P3–P5 provide backend fiction, evidence-linked non-fiction, and topic planning workflows. The web sign-in experience, email verification, password reset, OAuth, billing, production secrets, object storage, and deployment policy are still outstanding.

## Checks

Backend checks: from apps/api, run pytest and ruff check src scripts tests. The test suite uses the configured PostgreSQL and Redis services and requires the migrations to be applied.
Web production build: from the root, run npm run build:web.
