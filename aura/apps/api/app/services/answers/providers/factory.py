"""Answer provider construction.

Explicit selection, no fallback. If a provider is configured and cannot be
built, the error propagates rather than quietly degrading to a different one —
the same rule the embedding factory follows, for the same reason: a silent
substitution produces output that looks right and was produced by something
other than what the operator asked for.

Request T added the first hosted provider, `bedrock`. It is off by default and
has to be named explicitly, because selecting it means sending retrieved bank
documents to a third party. The decision is recorded in
docs/provider-decisions.md; the data actually transmitted is enumerated in
`providers/bedrock.py`.

Fallback is the one exception to "no fallback", and it is not a silent one:
nothing is wrapped unless `answer_fallback_provider` is set, the substitute is
restricted by `Settings` to providers that cannot generate ungrounded text,
and every substitution logs. See `providers/fallback.py`.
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


def _build_one(name: str, settings: Settings) -> AnswerProvider:
    """Construct a single provider by name, with no fallback wrapping."""
    if name == "disabled":
        return DisabledAnswerProvider()
    if name == "extractive":
        return ExtractiveAnswerProvider(
            max_claims=settings.answer_max_claims,
            min_overlap=settings.answer_min_term_overlap,
        )
    if name == "bedrock":
        from app.services.answers.providers.bedrock import BedrockAnswerProvider

        return BedrockAnswerProvider(settings)
    if name == "mock":
        if settings.is_production:
            # Belt and braces; Settings validation already refuses this.
            raise ValueError("The mock answer provider must never be used in production.")
        from app.services.answers.providers.mock import MockAnswerProvider

        return MockAnswerProvider()
    raise ValueError(f"Unknown answer provider: {name}")


def build_answer_provider(settings: Settings) -> AnswerProvider:
    """Construct the configured provider, wrapped in a fallback if one is set."""
    provider = _build_one(settings.answer_provider, settings)

    fallback_name = settings.answer_fallback_provider
    if fallback_name:
        from app.services.answers.providers.fallback import FallbackAnswerProvider

        substitute = _build_one(fallback_name, settings)
        logger.info(
            "answer_provider_fallback_configured",
            provider=provider.name,
            substitute=substitute.name,
        )
        provider = FallbackAnswerProvider(provider, substitute)

    logger.info(
        "answer_provider_selected",
        provider=provider.name,
        model=provider.model_name,
        # Whether a hosted call could be attempted at all. `False` on a
        # configured hosted provider is the single most useful line in the
        # startup log when answers are coming back as GENERATION_FAILED.
        ready=provider.is_ready(),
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
    """Every setting that changes what `build_answer_provider` produces.

    A missing entry here is a real bug, not an optimisation detail: two
    `Settings` differing only in an omitted field would share one cached
    provider, so the second caller would silently get the first caller's
    model. The Bedrock fields are included for exactly that reason.
    """
    return (
        settings.answer_provider,
        settings.answer_fallback_provider,
        settings.answer_max_claims,
        settings.answer_min_term_overlap,
        settings.bedrock_model_id,
        settings.bedrock_region,
        settings.bedrock_max_tokens,
        settings.bedrock_temperature,
        settings.bedrock_connect_timeout_seconds,
        settings.bedrock_read_timeout_seconds,
        settings.bedrock_max_attempts,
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
