"""Embedding provider construction.

Explicit selection only. There is no automatic switching and no fallback: if
`bge_m3` is configured and cannot load, the error propagates. Silently
substituting a different model would produce vectors incomparable with
everything already stored — a corruption that is invisible until retrieval
quality degrades for reasons nobody can trace.
"""

from __future__ import annotations

import threading

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.embeddings.base import EmbeddingProvider
from app.services.embeddings.bge_m3 import BGEM3EmbeddingProvider
from app.services.embeddings.fake import FakeEmbeddingProvider

logger = get_logger(__name__)


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Construct the configured provider. Does not load the model."""
    if settings.embedding_provider == "bge_m3":
        provider: EmbeddingProvider = BGEM3EmbeddingProvider(
            model_name=settings.embedding_model_name,
            model_revision=settings.embedding_model_revision,
            dimension=settings.embedding_dimension,
            device=settings.embedding_device,
            batch_size=settings.embedding_batch_size,
            normalize=settings.embedding_normalize,
            max_input_chars=settings.embedding_max_input_chars,
            allow_download=settings.embedding_allow_download,
        )
        if settings.is_production and not settings.embedding_model_revision:
            # An unpinned revision in production means today's vectors may not
            # be comparable with tomorrow's, with nothing to detect it.
            raise ValueError(
                "embedding_model_revision must be pinned in production; an "
                "unpinned revision silently produces incomparable vectors."
            )
    elif settings.embedding_provider == "fake":
        if settings.is_production:
            # Belt and braces; Settings validation already refuses this.
            raise ValueError("The fake embedding provider must never be used in production.")
        provider = FakeEmbeddingProvider(
            dimension=settings.embedding_dimension,
            normalize=settings.embedding_normalize,
            max_input_chars=settings.embedding_max_input_chars,
        )
    else:
        raise ValueError(f"Unknown embedding provider: {settings.embedding_provider}")

    logger.info(
        "embedding_provider_selected",
        provider=provider.name,
        model=provider.model_name,
        dimension=provider.dimension,
        normalized=provider.normalized,
    )
    return provider


# --------------------------------------------------------------------------- #
# Process-level cache
# --------------------------------------------------------------------------- #
#
# A worker must load BGE-M3 once, not once per job: the model is ~2.2 GB and
# takes tens of seconds to load, so rebuilding the provider per job would
# dominate every job's runtime and multiply memory use.
#
# Keyed on the settings that actually determine the model's identity and
# behaviour — not on `Settings` itself, which is a mutable pydantic model and
# therefore unhashable. Keying on the identity fields means a test that
# constructs different settings gets a different provider rather than a stale
# cached one.

_PROVIDER_CACHE: dict[tuple[object, ...], EmbeddingProvider] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(settings: Settings) -> tuple[object, ...]:
    return (
        settings.embedding_provider,
        settings.embedding_model_name,
        settings.embedding_model_revision,
        settings.embedding_dimension,
        settings.embedding_device,
        settings.embedding_batch_size,
        settings.embedding_normalize,
        settings.embedding_max_input_chars,
        settings.embedding_allow_download,
    )


def get_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Return the shared provider for these settings, building it if needed.

    Thread-safe: Celery's prefork pool is one process per worker, but a
    threaded pool would otherwise race two model loads and hold two copies of
    the weights in memory.
    """
    key = _cache_key(settings)
    cached = _PROVIDER_CACHE.get(key)
    if cached is not None:
        return cached

    with _CACHE_LOCK:
        cached = _PROVIDER_CACHE.get(key)
        if cached is None:
            cached = build_embedding_provider(settings)
            _PROVIDER_CACHE[key] = cached
    return cached


def clear_embedding_provider_cache() -> None:
    """Drop cached providers. For tests, and for releasing model memory."""
    with _CACHE_LOCK:
        _PROVIDER_CACHE.clear()
