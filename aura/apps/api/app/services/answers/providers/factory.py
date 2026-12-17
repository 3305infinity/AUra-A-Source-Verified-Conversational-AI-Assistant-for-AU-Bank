"""Answer provider construction.

Explicit selection, no fallback. If a provider is configured and cannot be
built, the error propagates rather than quietly degrading to a different one —
the same rule the embedding factory follows, for the same reason: a silent
substitution produces output that looks right and was produced by something
other than what the operator asked for.

There is deliberately **no hosted-LLM provider here yet.** Adding one means
sending retrieved bank documents to a third party, which is a data-exposure
decision requiring a named provider, a data-processing position and a
documented fallback. `docs/answers.md` records what adding one would require.
The abstraction is complete, so that work is implementing one class.
"""

from __future__ import annotations

import threading

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.answers.base import AnswerProvider
from app.services.answers.providers.disabled import DisabledAnswerProvider
from app.services.answers.providers.extractive import ExtractiveAnswerProvider

logger = get_logger(__name__)

__all__ = [
    "build_answer_provider",
    "clear_answer_provider_cache",
    "get_answer_provider",
]


def build_answer_provider(settings: Settings) -> AnswerProvider:
    """Construct the configured provider."""
    provider_name = settings.answer_provider

    if provider_name == "disabled":
        provider: AnswerProvider = DisabledAnswerProvider()
    elif provider_name == "extractive":
        provider = ExtractiveAnswerProvider(
            max_claims=settings.answer_max_claims,
            min_overlap=settings.answer_min_term_overlap,
        )
    elif provider_name == "mock":
        if settings.is_production:
            # Belt and braces; Settings validation already refuses this.
            raise ValueError("The mock answer provider must never be used in production.")
        from app.services.answers.providers.mock import MockAnswerProvider

        provider = MockAnswerProvider()
    else:
        raise ValueError(f"Unknown answer provider: {provider_name}")

    logger.info(
        "answer_provider_selected",
        provider=provider.name,
        model=provider.model_name,
    )
    return provider


# --------------------------------------------------------------------------- #
# Process-level cache
# --------------------------------------------------------------------------- #
#
# None of the current providers is expensive to construct, so this exists for
# consistency with the embedding and reranker factories and so that a future
# provider holding a connection pool or a loaded model gets one instance per
# process without any call site changing.

_PROVIDER_CACHE: dict[tuple[object, ...], AnswerProvider] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(settings: Settings) -> tuple[object, ...]:
    return (
        settings.answer_provider,
        settings.answer_max_claims,
        settings.answer_min_term_overlap,
    )


def get_answer_provider(settings: Settings) -> AnswerProvider:
    """Return the shared provider for these settings, building it if needed."""
    key = _cache_key(settings)
    cached = _PROVIDER_CACHE.get(key)
    if cached is not None:
        return cached

    with _CACHE_LOCK:
        cached = _PROVIDER_CACHE.get(key)
        if cached is None:
            cached = build_answer_provider(settings)
            _PROVIDER_CACHE[key] = cached
    return cached


def clear_answer_provider_cache() -> None:
    """Drop cached providers. For tests."""
    with _CACHE_LOCK:
        _PROVIDER_CACHE.clear()
