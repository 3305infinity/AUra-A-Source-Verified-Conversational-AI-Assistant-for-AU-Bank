"""Dispatching a batch corpus refresh to a worker.

A refresh is long — hundreds of paced fetches — so it must not run inside an
HTTP request. It is also not an `IngestionJob`: those rows describe work on one
document or one source, and a refresh is the batch above them. Rather than
bending that model, a refresh is dispatched as its own named Celery task and
tracked by its own `refresh_runs` row, which is the record an operator reads.

The run row is created by the *worker*, not by the dispatcher. That ordering
matters: if the dispatcher created it and the broker then refused the message,
the lock would be held by a run no worker was ever going to execute, and every
later refresh would be refused as "already running".
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)

__all__ = ["RefreshDispatch", "dispatch_refresh"]

TASK_REFRESH_CORPUS = "aura.refresh_corpus"


@dataclass(frozen=True, slots=True)
class RefreshDispatch:
    """Whether the refresh reached a worker."""

    dispatched: bool
    broker_task_id: str | None = None
    reason: str | None = None


async def dispatch_refresh(
    settings: Settings,
    *,
    owner_id: uuid.UUID,
    trigger: str,
    triggered_by: str | None = None,
    url_ids: Sequence[uuid.UUID] | None = None,
) -> RefreshDispatch:
    """Send one refresh message. Never raises; reports failure honestly."""
    from app.services.ingestion.jobs.celery_app import build_celery_app

    payload = [str(identifier) for identifier in (url_ids or ())]

    def _send() -> str | None:
        app = build_celery_app(settings)
        result = app.send_task(
            TASK_REFRESH_CORPUS,
            args=[str(owner_id), trigger, triggered_by, payload],
            queue=settings.celery_task_queue,
            # Same reasoning as the job queue: the broker socket timeout bounds
            # this, and a publish retry on the request path would not.
            retry=False,
        )
        return str(result.id) if result is not None else None

    try:
        task_id = await asyncio.to_thread(_send)
    except Exception as exc:
        reason = (
            f"Could not submit the refresh to the job queue ({type(exc).__name__}). "
            "Nothing was started."
        )
        logger.error("refresh_dispatch_failed", error_type=type(exc).__name__)
        return RefreshDispatch(dispatched=False, reason=reason)

    logger.info("refresh_dispatched", owner_id=str(owner_id), trigger=trigger)
    return RefreshDispatch(dispatched=True, broker_task_id=task_id)
