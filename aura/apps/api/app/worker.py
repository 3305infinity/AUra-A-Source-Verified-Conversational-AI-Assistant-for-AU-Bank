"""Celery worker entrypoint.

Run from the repository root:

    # worker
    celery -A app.worker.celery_app worker --loglevel=info -Q aura-ingestion

    # scheduler (separate process; exactly one per deployment)
    celery -A app.worker.celery_app beat --loglevel=info

`apps/api` must be on `PYTHONPATH`; `pip install -e .` puts it there.

Importing this module registers the tasks and installs the beat schedule. It
deliberately does **not** connect to the database: the engine is created in
`worker_process_init`, after Celery forks, because a pool inherited across a
fork shares sockets between processes and corrupts protocol state.
"""

from __future__ import annotations

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.ingestion.jobs import tasks as _tasks  # noqa: F401 - registers tasks
from app.services.ingestion.jobs.celery_app import celery_app
from app.services.ingestion.jobs.scheduler import beat_schedule

logger = get_logger(__name__)

_settings = get_settings()
celery_app.conf.beat_schedule = beat_schedule(_settings)

# Celery's conventional name, so `-A app.worker` works as well as
# `-A app.worker.celery_app`.
app = celery_app

__all__ = ["app", "celery_app"]
