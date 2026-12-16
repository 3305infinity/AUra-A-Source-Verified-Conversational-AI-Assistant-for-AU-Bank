"""Transcription provider construction.

The guard below is the enforcement point for the Phase 0 SEC-07 rule. Any
provider that transmits audio off-box must carry an approval record, and if it
does not, construction raises — it does not warn and continue, and it does not
fall back to a permitted provider.

A silent fallback is exactly how Cook_GPT ended up shipping audio to Google: the
code path looked like a sensible default rather than a decision.
"""

from __future__ import annotations

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.transcription.base import (
    DisabledTranscriptionProvider,
    ProviderNotApprovedError,
    TranscriptionProvider,
)
from app.services.ingestion.transcription.local_whisper import LocalWhisperProvider
from app.services.ingestion.transcription.mock import MockTranscriptionProvider

logger = get_logger(__name__)


def build_transcription_provider(settings: Settings) -> TranscriptionProvider:
    """Construct the configured provider, refusing unapproved network providers."""
    provider: TranscriptionProvider

    match settings.asr_provider:
        case "mock":
            if settings.is_production:
                # Belt and braces; Settings validation already refuses this.
                raise ProviderNotApprovedError(
                    "The mock transcription provider fabricates transcripts and "
                    "must never be enabled in production."
                )
            provider = MockTranscriptionProvider()
        case "local_whisper":
            provider = LocalWhisperProvider(settings)
        case _:
            provider = DisabledTranscriptionProvider()

    _assert_approved(provider)
    logger.info(
        "transcription_provider_selected",
        provider=provider.name,
        requires_network=provider.requires_network,
        available=provider.is_available,
    )
    return provider


def _assert_approved(provider: TranscriptionProvider) -> None:
    """Refuse any off-box provider lacking an approval record."""
    if provider.requires_network and not provider.is_approved:
        raise ProviderNotApprovedError(
            f"Transcription provider '{provider.name}' transmits audio outside "
            "this host and has not been approved. Verify its data-processing "
            "terms, hosting region and approval status, record the decision in "
            "docs/provider-decisions.md, and set is_approved=True only then. "
            "See Phase 0 SEC-07."
        )
