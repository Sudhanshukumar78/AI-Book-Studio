# AI-Book-Studio

## Universal AI Agentic Writing & Publishing Studio

Cross-platform product foundation for researching, writing, designing, typesetting, and publishing books. The approved project brief is captured in [the architecture and phase plan](docs/architecture-and-roadmap.md).

## P0 status

P0 establishes the repository layout, local infrastructure, API health endpoint, web application shell, and CI workflow. It does not implement book projects, manuscript data, AI writing, or publication flows; those belong to later phases and require approval one phase at a time.

## Requirements

- Node.js 24 LTS and npm
- Python 3.13 (the backend supports Python 3.11+)
- Docker Engine/Desktop with Docker Compose

The versions were checked against upstream release/support pages on 2026-12-13. See the architecture document for the recorded baseline and links. Recheck versions when a phase adds a framework or platform-specific native tooling.

## Local development

1. Copy .env.example to .env and replace the local database password.
2. Start PostgreSQL and Redis: docker compose up -d postgres redis.
3. Start the API from apps/api: python -m venv .venv, activate it, run pip install -e ".[dev]", then uvicorn studio.main:app --reload.
4. Start the web app from the repository root: npm ci then npm run dev:web.
5. Open http://localhost:3000 and http://localhost:8000/health/live.

The compose database password is for local development only. Production secrets, authentication, migrations, storage, and deployment policy are intentionally not configured in P0.

## Checks

Backend checks: from apps/api, run pytest and ruff check src tests.
Web production build: from the root, run npm run build:web.
