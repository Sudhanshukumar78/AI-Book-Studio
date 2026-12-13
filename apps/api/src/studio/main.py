"""HTTP entry point for the Studio API."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Universal AI Writing & Publishing Studio API",
    version="0.1.0",
    description="API foundation. Product routes will be added in their approved phases.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health/live", tags=["health"], summary="Process liveness")
def live() -> dict[str, str]:
    """Confirm that the API process can serve requests; this does not check dependencies."""
    return {"status": "ok"}
