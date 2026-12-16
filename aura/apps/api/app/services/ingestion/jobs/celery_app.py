"""Celery application and worker process context.

Why a persistent event loop
---------------------------
Celery tasks are synchronous functions; our data layer is async SQLAlchemy over
asyncpg. The obvious `asyncio.run(...)` inside each task is wrong here: asyncpg
connections are bound to the loop that created them, so a pooled engine built
under one `asyncio.run` cannot be used by the next one. The result is either a
fresh engine per task (a connection storm) or cross-loop errors.

So the worker process owns exactly one event loop, on a background thread, for
its whole life. Tasks submit coroutines to it and block on the result. One
engine, one pool, no cross-loop reuse.

Acknowledgement
---------------
`task_acks_late=True`: a message is acknowledged after the task finishes, not
when it is received. If a worker is killed mid-job the broker redelivers rather
than silently dropping the work — and redelivery is safe because the job row
carries the state and re-processing is idempotent.

`worker_prefetch_multiplier=1`: ingestion tasks are long and uneven. Prefetching
lets one worker hoard a queue of slow jobs while another idles.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any, TypeVar

from celery import Celery
from celery.signals import worker_process_init, worker_process_shutdown

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger

logger = get_logger(__name__)

T = TypeVar("T")


#: Seconds the broker socket may spend connecting or waiting. Deliberately
#: short. A publish is on the request path for an upload, and an unreachable
#: broker must become a fast, recorded `QUEUE_FAILED` rather than a hung
#: request — an `asyncio.wait_for` around a blocking socket does not help,
#: because a thread stuck in `connect()` cannot be cancelled. The only real
#: control is the socket timeout itself.
BROKER_SOCKET_TIMEOUT = 3.0


def build_celery_app(settings: Settings | None = None, *, for_worker: bool = False) -> Celery:
    """Construct the Celery application from settings.

    `for_worker=True` relaxes the connection policy: a worker starting up
    before Redis is ready should wait and retry, whereas an API publishing a
    message should fail fast and record the failure.
    """
    settings = settings or get_settings()

    app = Celery("aura", broker=settings.effective_broker_url)
    app.conf.update(
        result_backend=settings.effective_result_backend,
        # Bound every broker socket operation.
        broker_connection_timeout=BROKER_SOCKET_TIMEOUT,
        broker_transport_options={
            "socket_connect_timeout": BROKER_SOCKET_TIMEOUT,
            "socket_timeout": BROKER_SOCKET_TIMEOUT,
            "socket_keepalive": True,
            "max_retries": 0 if not for_worker else 3,
        },
        redis_socket_connect_timeout=BROKER_SOCKET_TIMEOUT,
        redis_socket_timeout=BROKER_SOCKET_TIMEOUT,
        # Publishing must not retry on the request path; the job row is already
        # durable, so failing fast and marking QUEUE_FAILED is strictly better
        # than making a user wait through a retry ladder.
        broker_connection_max_retries=None if for_worker else 0,
        broker_connection_retry=for_worker,
        task_default_queue=settings.celery_task_queue,
        task_serializer="json",
        result_serializer="json",
        # JSON only. Pickle would let a compromised broker execute arbitrary
        # code in the worker.
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        # Ack after completion so a worker crash redelivers rather than drops.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=settings.job_soft_time_limit_seconds,
        task_time_limit=settings.job_time_limit_seconds,
        # Our retries are scheduled in the database, not by Celery, so the job
        # row stays the single source of truth.
        task_default_retry_delay=settings.job_retry_backoff_seconds,
        broker_connection_retry_on_startup=for_worker,
        result_expires=86400,
        worker_send_task_events=True,
        task_send_sent_event=True,
    )
    return app


# The module-level app is the worker's: `-A app.worker` loads this module, and
# a worker booting slightly ahead of Redis should wait rather than die.
celery_app = build_celery_app(for_worker=True)


# --------------------------------------------------------------------------- #
# Worker-process async context
# --------------------------------------------------------------------------- #


class WorkerLoop:
    """A single event loop on a background thread, owned by the worker process."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._loop is not None:
                return
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=self._run_forever, args=(loop,), name="aura-worker-loop", daemon=True
            )
            thread.start()
            self._loop = loop
            self._thread = thread
            logger.info("worker_loop_started")

    @staticmethod
    def _run_forever(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    def submit(self, coro: Coroutine[Any, Any, T], *, timeout: float | None = None) -> T:
        """Run a coroutine on the worker loop and block until it finishes."""
        if self._loop is None:
            self.start()
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout)

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop, self._thread = None, None

        if loop is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=10)
        loop.close()
        logger.info("worker_loop_stopped")


worker_loop = WorkerLoop()


class WorkerContext:
    """Lazily-built, process-wide worker dependencies.

    Built on first use rather than at import, so that importing this module for
    its task names (the API does, to dispatch by name) does not open a database
    connection.
    """

    def __init__(self) -> None:
        self._settings: Settings | None = None
        self._initialised = False
        self._lock = threading.Lock()

    def ensure(self) -> Settings:
        with self._lock:
            if self._initialised:
                assert self._settings is not None
                return self._settings

            settings = get_settings()
            configure_logging(settings.log_level, json_output=settings.env.value != "development")

            # The engine must be created on the worker loop, because asyncpg
            # binds connections to the loop that creates them.
            worker_loop.start()
            worker_loop.submit(_init_engine_on_loop(settings))

            self._settings = settings
            self._initialised = True
            logger.info(
                "worker_context_ready",
                embedding_provider=settings.embedding_provider,
                asr_provider=settings.asr_provider,
                queue=settings.celery_task_queue,
            )
            return settings

    def shutdown(self) -> None:
        if not self._initialised:
            return
        from app.db.session import dispose_engine

        try:
            worker_loop.submit(dispose_engine(), timeout=15)
        except Exception as exc:  # pragma: no cover - shutdown best effort
            logger.warning("worker_dispose_failed", error_type=type(exc).__name__)
        worker_loop.stop()
        self._initialised = False


async def _init_engine_on_loop(settings: Settings) -> None:
    from app.db.session import init_engine

    init_engine(settings)


worker_context = WorkerContext()


@worker_process_init.connect
def _on_worker_process_init(**_kwargs: Any) -> None:
    """Build per-process state after fork.

    Must be per-process, not per-worker: a forked child inheriting a parent's
    connection pool shares sockets between processes, which corrupts protocol
    state in ways that are miserable to debug.
    """
    worker_context.ensure()


@worker_process_shutdown.connect
def _on_worker_process_shutdown(**_kwargs: Any) -> None:
    worker_context.shutdown()
