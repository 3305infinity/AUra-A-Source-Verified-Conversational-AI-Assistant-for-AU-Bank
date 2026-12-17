"""API v1 router aggregation.

Versioned from the start. Phase 0 recorded Cook_GPT having no versioning, so no
endpoint could change shape without breaking every client at once.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import admin, answers, documents, health, retrieval, sources

api_router = APIRouter()

# Health is mounted without the /api/v1 prefix by main.py as well, so probes
# have a stable path that does not move with the API version.
api_router.include_router(health.router)
api_router.include_router(sources.router)
api_router.include_router(admin.router)
api_router.include_router(documents.router)
api_router.include_router(retrieval.router)
api_router.include_router(answers.router)
