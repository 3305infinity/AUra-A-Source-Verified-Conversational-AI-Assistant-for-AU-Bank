"""Background job processing for ingestion (Phase 2 Step 2).

Public surface:

* `JobQueue` / `EnqueueOutcome` / `QueueHealth` — the dispatch seam.
* `build_job_queue` — selects Celery, inline or disabled from settings.
* `JobRunner` — the single execution path, shared by the worker and inline mode.
* `submit_document_ingest` / `submit_source_crawl` — create-then-dispatch, in
  that order, with the dispatch outcome recorded honestly.
"""

from app.services.ingestion.jobs.base import (
    DisabledJobQueue,
    EnqueueOutcome,
    JobQueue,
    QueueHealth,
)
from app.services.ingestion.jobs.queue import (
    CeleryJobQueue,
    InlineJobQueue,
    build_job_queue,
)
from app.services.ingestion.jobs.runner import (
    JobNotFoundError,
    JobResult,
    JobRunner,
    PermanentJobError,
    compute_backoff_seconds,
)
from app.services.ingestion.jobs.submission import (
    JobSubmission,
    document_idempotency_key,
    document_status_detail,
    submit_document_ingest,
    submit_source_crawl,
)

__all__ = [
    "CeleryJobQueue",
    "DisabledJobQueue",
    "EnqueueOutcome",
    "InlineJobQueue",
    "JobNotFoundError",
    "JobQueue",
    "JobResult",
    "JobRunner",
    "JobSubmission",
    "PermanentJobError",
    "QueueHealth",
    "build_job_queue",
    "compute_backoff_seconds",
    "document_idempotency_key",
    "document_status_detail",
    "submit_document_ingest",
    "submit_source_crawl",
]
