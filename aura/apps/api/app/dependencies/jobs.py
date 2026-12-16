"""Job queue dependency.

The queue is built once during lifespan startup and read from `app.state`, so a
request never constructs a Celery app — building one per request would create a
broker connection per request.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.services.ingestion.jobs.base import JobQueue


def get_job_queue(request: Request) -> JobQueue:
    """Return the queue created during startup."""
    queue = getattr(request.app.state, "job_queue", None)
    if queue is None:
        # Startup is what builds this. Reaching here means the app was created
        # without its lifespan, which is a bug — not a condition to paper over
        # by silently constructing a queue with a different configuration.
        raise RuntimeError("Job queue is not initialised.")
    return queue


CurrentJobQueue = Annotated[JobQueue, Depends(get_job_queue)]
