"""Reranker construction and the explicit "no reranking" case.

`DisabledReranker` is a real implementation of the interface, not a null
object that pretends to work. It returns `applied=False` and no scores, so a
caller cannot mistake fusion order for a model's judgement. That distinction
is the whole reason the interface carries `applied`.
"""

from __future__ import annotations

import threading
import uuid

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.retrieval.rerank.base import Reranker, RerankOutcome

logger = get_logger(__name__)


class DisabledReranker(Reranker):
    """Scores nothing and says so."""

    name = "disabled"

    async def rerank(
        self, query: str, passages: list[tuple[uuid.UUID, str]], *, limit: int | None = None
    ) -> RerankOutcome:
        return RerankOutcome(
            items=(),
            applied=False,
            provider=self.name,
            model_name=None,
            reason=(
                "Reranking is disabled (AURA_RERANKER_PROVIDER=disabled). "
                "Results are ordered by fused retrieval score only."
            ),
        )

    def is_ready(self) -> bool:
        # True: being disabled is a working configuration, not a fault. A
        # health check should not report a deployment unhealthy for running
        # without an optional model.
        return True


def build_reranker(settings: Settings) -> Reranker:
    """Construct the configured reranker. Does not load any model."""
    if settings.reranker_provider == "disabled":
        return DisabledReranker()

    if settings.reranker_provider == "cross_encoder":
        from app.services.retrieval.rerank.cross_encoder import CrossEncoderReranker

        return CrossEncoderReranker(
            model_name=settings.reranker_model_name,
            model_revision=settings.reranker_model_revision,
            device=settings.reranker_device,
            batch_size=settings.reranker_batch_size,
            max_length=settings.reranker_max_length,
            allow_download=settings.reranker_allow_download,
        )

    raise ValueError(f"Unknown reranker provider: {settings.reranker_provider}")


# --------------------------------------------------------------------------- #
# Process-level cache
# --------------------------------------------------------------------------- #
#
# Same reasoning as the embedding provider cache: the weights are large and
# slow to load, so one instance per process rather than one per request.

_RERANKER_CACHE: dict[tuple[object, ...], Reranker] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(settings: Settings) -> tuple[object, ...]:
    return (
        settings.reranker_provider,
        settings.reranker_model_name,
        settings.reranker_model_revision,
        settings.reranker_device,
        settings.reranker_batch_size,
        settings.reranker_max_length,
        settings.reranker_allow_download,
    )


def get_reranker(settings: Settings) -> Reranker:
    """Return the shared reranker for these settings, building it if needed."""
    key = _cache_key(settings)
    cached = _RERANKER_CACHE.get(key)
    if cached is not None:
        return cached

    with _CACHE_LOCK:
        cached = _RERANKER_CACHE.get(key)
        if cached is None:
            cached = build_reranker(settings)
            _RERANKER_CACHE[key] = cached
    return cached


def clear_reranker_cache() -> None:
    """Drop cached rerankers. For tests, and for releasing model memory."""
    with _CACHE_LOCK:
        _RERANKER_CACHE.clear()
