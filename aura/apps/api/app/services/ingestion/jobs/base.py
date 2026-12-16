"""Job queue interface.

The database row is the source of truth, not the broker. Everything in this
module follows from that one decision:

* `enqueue` reports whether dispatch succeeded; it never raises past the caller
  for an unreachable broker. The caller persists the outcome either way.
* A failed dispatch is `QUEUE_FAILED`, a recoverable state, not `FAILED`.
* The API therefore never returns a success that means "we lost your work" —
  Step 2's explicit requirement, and the same class of mistake as Phase 0
  SEC-18 (`"Processed file "` returned after a swallowed exception).

Three implementations exist and are named for what they do. `InlineJobQueue`
runs work synchronously and is forbidden in production by `Settings`; it is not
a stand-in for a worker and nothing in the test suite treats it as evidence
that Celery works.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class EnqueueOutcome:
    """Result of handing a job to the broker.

    `dispatched=False` with a `reason` is a normal, expected outcome — a broker
    can be down — and the caller is responsible for persisting it honestly.
    """

    dispatched: bool
    broker_task_id: str | None = None
    reason: str | None = None
    #: True when the work ran to completion inside this call (inline queue).
    executed_inline: bool = False


@dataclass(frozen=True, slots=True)
class QueueHealth:
    """Worker/broker health, for the readiness and admin endpoints."""

    backend: str
    broker_reachable: bool
    worker_count: int = 0
    detail: str | None = None
    workers: tuple[str, ...] = field(default_factory=tuple)

    @property
    def healthy(self) -> bool:
        """Reachable broker *and* at least one worker.

        A reachable broker with no workers is the quietest failure mode there
        is: every enqueue succeeds and nothing is ever processed. Treating it
        as healthy would hide exactly the outage an operator needs to see.
        """
        return self.broker_reachable and self.worker_count > 0


class JobQueue(ABC):
    """Dispatch seam. Celery today; SQS or similar later without touching callers."""

    name: str = "base"

    @abstractmethod
    async def enqueue_document_ingest(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, document_id: uuid.UUID
    ) -> EnqueueOutcome:
        """Dispatch document processing. Must not raise for a broker outage."""

    @abstractmethod
    async def enqueue_source_crawl(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, source_id: uuid.UUID
    ) -> EnqueueOutcome:
        """Dispatch a source crawl. Must not raise for a broker outage."""

    @abstractmethod
    async def health(self) -> QueueHealth:
        """Report broker and worker availability. Must not raise."""


class DisabledJobQueue(JobQueue):
    """Accepts nothing and says so.

    Used when `AURA_JOB_QUEUE=disabled`. Jobs are still persisted, so work is
    queued in the database and can be dispatched later; it simply is not
    dispatched now.
    """

    name = "disabled"

    _REASON = (
        "Background processing is disabled (AURA_JOB_QUEUE=disabled). The job "
        "has been recorded and can be dispatched once a queue is configured."
    )

    async def enqueue_document_ingest(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, document_id: uuid.UUID
    ) -> EnqueueOutcome:
        return EnqueueOutcome(dispatched=False, reason=self._REASON)

    async def enqueue_source_crawl(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, source_id: uuid.UUID
    ) -> EnqueueOutcome:
        return EnqueueOutcome(dispatched=False, reason=self._REASON)

    async def health(self) -> QueueHealth:
        return QueueHealth(
            backend=self.name,
            broker_reachable=False,
            worker_count=0,
            detail="Queue dispatch is disabled by configuration.",
        )
