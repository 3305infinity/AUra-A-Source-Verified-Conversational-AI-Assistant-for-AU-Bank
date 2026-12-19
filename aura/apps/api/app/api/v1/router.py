"""API v1 router aggregation.

Versioned from the start. Phase 0 recorded Cook_GPT having no versioning, so no
endpoint could change shape without breaking every client at once.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import (
    admin,
    admin_crawl,
    analytics,
    answers,
    assistant,
    conversations,
    corpus,
    documents,
    feedback,
    health,
    retrieval,
    sources,
    voice,
    widget,
    widget_admin,
)

api_router = APIRouter()

# Health is mounted without the /api/v1 prefix by main.py as well, so probes
# have a stable path that does not move with the API version.
api_router.include_router(health.router)
api_router.include_router(sources.router)
api_router.include_router(admin.router)
api_router.include_router(admin_crawl.router)
api_router.include_router(documents.router)
# Asked by the welcome screen before it renders. Must be mounted ahead of the
# chat routes only in the sense that it has no dependency on them: a client
# with an empty corpus never reaches /answers at all.
api_router.include_router(corpus.router)
api_router.include_router(retrieval.router)
api_router.include_router(answers.router)
api_router.include_router(assistant.router)
api_router.include_router(conversations.router)
api_router.include_router(feedback.router)
api_router.include_router(analytics.router)
api_router.include_router(voice.router)
# Tenant-scoped widget registration. Uses `CurrentUser` like every other
# first-party route, so a widget session cannot reach it.
api_router.include_router(widget_admin.router)
# The public, anonymous boundary. Everything under it is reachable from a
# stranger's website; see the module docstring for what that constrains.
api_router.include_router(widget.router)
