"""Transcription provider interface.

Phase 0 SEC-07 found Cook_GPT calling `recognizer.recognize_google(audio)` — the
free, unauthenticated, undocumented Google Web Speech endpoint. Raw customer
audio left the host, went to a third party with no data-processing agreement, no
SLA and no residency guarantee, and no consent was sought. For a bank-facing
product that is a procurement blocker, not merely a technical one.

The design here makes that class of mistake structurally hard:

* `TranscriptionProvider` is an interface. No provider is selected implicitly.
* Every provider declares `requires_network` and `is_approved`. A provider that
  sends audio off-box and has not been approved **cannot be constructed** —
  `build_transcription_provider` raises rather than falling back.
* The default is `disabled`. Audio uploads are accepted and stored; transcription
  reports PROVIDER_UNAVAILABLE.
* There is deliberately **no hosted provider implementation in this codebase**.
  Adding one is a conscious act requiring an approval record, not a config flip.

See docs/provider-decisions.md for the approval requirement in full.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    """One timed span of transcript.

    Timestamps are preserved so a citation can point at a moment in the
    recording rather than at the file as a whole.
    """

    text: str
    start_seconds: float | None = None
    end_seconds: float | None = None
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    segments: tuple[TranscriptSegment, ...]
    language: str | None = None
    duration_seconds: float | None = None
    provider: str = "unknown"
    model: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments if s.text.strip())


class TranscriptionError(Exception):
    """Transcription failed for a reason the caller should surface."""


class ProviderNotApprovedError(Exception):
    """A provider would transmit audio off-box without an approval record."""


class TranscriptionProvider(ABC):
    """Interface every ASR adapter implements."""

    name: str = "base"

    #: True when audio leaves this host. Any True here demands an approval record.
    requires_network: bool = False

    #: Set True only after data-processing terms, hosting region and approval
    #: have been verified in writing. See docs/provider-decisions.md.
    is_approved: bool = False

    @property
    @abstractmethod
    def is_available(self) -> bool:
        """Whether this provider can run right now."""

    @abstractmethod
    def unavailable_reason(self) -> str:
        """Operator-facing explanation of why it cannot run."""

    @abstractmethod
    def transcribe(self, path: Path, *, language: str | None = None) -> TranscriptionResult:
        """Transcribe an audio file.

        Raises:
            TranscriptionError: transcription was attempted and failed.
        """


class DisabledTranscriptionProvider(TranscriptionProvider):
    """Default provider. Does nothing, and is explicit about it."""

    name = "disabled"
    requires_network = False
    is_approved = True  # trivially: it transmits nothing

    @property
    def is_available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return (
            "Transcription is disabled. No approved speech-to-text provider is "
            "configured. Audio and video files are stored but not transcribed. "
            "Set AURA_ASR_PROVIDER=local_whisper and install the 'asr-local' "
            "extra to enable on-device transcription."
        )

    def transcribe(self, path: Path, *, language: str | None = None) -> TranscriptionResult:
        raise TranscriptionError(self.unavailable_reason())
