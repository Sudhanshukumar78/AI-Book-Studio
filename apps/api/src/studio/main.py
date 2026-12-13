"""HTTP entry point for the Studio API."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from studio.manuscript.router import router as manuscript_router

app = FastAPI(
    title="Universal AI Writing & Publishing Studio API",
    version="0.1.0",
    description="API foundation with the canonical manuscript contract.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(manuscript_router)


@app.get("/health/live", tags=["health"], summary="Process liveness")
def live() -> dict[str, str]:
    """Confirm that the API process can serve requests; this does not check dependencies."""
    return {"status": "ok"}
