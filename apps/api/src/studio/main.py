"""HTTP entry point for the Studio API."""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from studio.auth.router import router as auth_router
from studio.database import engine, redis_client
from studio.fiction.router import router as fiction_router
from studio.manuscript.router import router as manuscript_router
from studio.projects.router import router as projects_router
from studio.research.router import router as research_router
from studio.topics.router import router as topics_router
from studio.workspaces.router import router as workspaces_router

app = FastAPI(
    title="Universal AI Writing & Publishing Studio API",
    version="0.1.0",
    description="Universal AI Writing & Publishing Studio API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)
app.include_router(workspaces_router)
app.include_router(projects_router)
app.include_router(manuscript_router)
app.include_router(fiction_router)
app.include_router(research_router)
app.include_router(topics_router)


@app.get("/health/live", tags=["health"], summary="Process liveness")
def live() -> dict[str, str]:
    """Confirm that the API process can serve requests; this does not check dependencies."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Dependency readiness")
def ready() -> dict[str, str]:
    """Confirm PostgreSQL and Redis can serve this API instance."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        redis_client.ping()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="A required service is unavailable") from exc
    return {"status": "ready"}
