"""Transcribing a spoken question for the chat composer.

This is a different job from transcribing an uploaded recording, and the
difference is why it is a separate module rather than a flag on the ingestion
path:

* It runs **inside an HTTP request**, so it must fail fast and bound its own
  work. Document transcription queues a Celery job and may take an hour.
* The output is **a draft, not a record**. Nothing is stored. The transcript
  goes back to the browser, the user reads it, corrects it if the model
  misheard, and only then sends it as a question. There is no path from this
  function to a database row.
* The clip is **seconds long**, so the limits are tight enough that a
  malicious upload cannot occupy a worker.

What it shares with the ingestion path, deliberately, is the **provider
seam**. There is one `TranscriptionProvider` interface and one approval rule,
so voice input cannot reach a provider that document ingestion is not also
allowed to use. The Phase 0 SEC-07 finding — Cook_GPT posting raw customer
audio to Google's unauthenticated Web Speech endpoint — is prevented here by
the same construction-time guard, not by a second copy of the policy.

## Nothing is retained

The upload is written to a temporary file because the decoder needs a seekable
path, and that file is deleted in a `finally` block whether transcription
succeeded, failed or timed out. Audio of a person speaking to their bank is
about as sensitive as the conversation it starts; keeping it to re-run a
failed job would be convenient and wrong.

The transcript itself is never logged. It is the user's question, and a
question asked out loud can contain anything a typed one can.
"""

from __future__ import annotations

import asyncio
import enum
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.media import (
    MediaUnavailableError,
    media_support_available,
    probe_media,
)
from app.services.ingestion.transcription.base import (
    TranscriptionError,
    TranscriptionProvider,
)

logger = get_logger(__name__)

__all__ = [
    "VoiceRejectionError",
    "VoiceRejectionReason",
    "VoiceTranscript",
    "VoiceTranscriptionService",
]

#: Container formats a browser's MediaRecorder actually produces, plus the
#: ones a user might reasonably attach. Keyed by extension because that is
#: what the temporary file needs; the content signature is what decides.
#:
#: `webm` leads because Chrome and Edge record Opus-in-WebM by default and
#: Safari records MP4/AAC. An allowlist missing either of those rejects most
#: of the market.
_ALLOWED_SUFFIXES: dict[str, tuple[bytes, ...]] = {
    ".webm": (b"\x1a\x45\xdf\xa3",),
    ".ogg": (b"OggS",),
    ".oga": (b"OggS",),
    ".wav": (b"RIFF",),
    ".mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    ".m4a": (),  # `ftyp` sits at offset 4; checked separately.
    ".mp4": (),
}

#: Content types the browser sends for the above. Advisory only — the bytes
#: decide — but a mismatch is worth refusing early.
_ALLOWED_MIME_PREFIXES = ("audio/", "video/webm", "video/mp4")


class VoiceRejectionReason(str, enum.Enum):
    """Why a clip was refused, in a form the UI can branch on."""

    DISABLED = "disabled"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    EMPTY = "empty"
    TOO_LARGE = "too_large"
    UNSUPPORTED_FORMAT = "unsupported_format"
    TOO_LONG = "too_long"
    NO_AUDIO_TRACK = "no_audio_track"
    DECODE_FAILED = "decode_failed"
    TRANSCRIPTION_FAILED = "transcription_failed"
    TIMEOUT = "timeout"


class VoiceRejectionError(Exception):
    """A clip that will not be transcribed, with a reason worth showing.

    Carries a machine-readable `reason` as well as prose, because the UI
    treats these very differently: `TOO_LONG` invites the user to record a
    shorter clip, while `PROVIDER_UNAVAILABLE` means the microphone button
    should not have been offered at all.
    """

    def __init__(self, reason: VoiceRejectionReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True, slots=True)
class VoiceTranscript:
    """What came back. A draft for the user to approve, never a question."""

    text: str
    #: Whisper's own language guess (`en`, `hi`, …), when the provider reports
    #: one. Reported, never acted on — the composer still runs AUra's own
    #: detection on the text the user finally submits, because the user may
    #: have edited it.
    detected_language: str | None
    duration_seconds: float | None
    provider: str
    model: str | None


def _looks_like_allowed_audio(data: bytes, suffix: str) -> bool:
    """Check the magic bytes for the declared container.

    Signature-based, not extension-based, for the same reason the upload
    validator is: a `.wav` extension is a claim by whoever made the request,
    and the bytes are the only evidence.
    """
    signatures = _ALLOWED_SUFFIXES.get(suffix)
    if signatures is None:
        return False
    if signatures:
        return any(data.startswith(signature) for signature in signatures)
    # MP4-family containers carry `ftyp` at offset 4.
    return len(data) >= 12 and data[4:8] == b"ftyp"


class VoiceTranscriptionService:
    """Validates a clip and transcribes it with the configured provider."""

    def __init__(self, settings: Settings, provider: TranscriptionProvider) -> None:
        self._settings = settings
        self._provider = provider

    # ------------------------------------------------------------------ #
    # Availability
    # ------------------------------------------------------------------ #

    def unavailable_reason(self) -> str | None:
        """Why voice input cannot run, or None when it can.

        Checked by the route before accepting an upload and exposed so the
        frontend can hide the microphone rather than offer a button that
        always fails.
        """
        if not self._settings.voice_input_enabled:
            return "Voice input is disabled in this environment."
        if not self._provider.is_available:
            return self._provider.unavailable_reason()
        available, reason = media_support_available()
        if not available:
            return reason
        return None

    # ------------------------------------------------------------------ #
    # Transcription
    # ------------------------------------------------------------------ #

    async def transcribe(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str | None = None,
        language: str | None = None,
    ) -> VoiceTranscript:
        """Validate and transcribe one clip. Raises `VoiceRejectionError`."""
        blocked = self.unavailable_reason()
        if blocked is not None:
            raise VoiceRejectionError(
                VoiceRejectionReason.PROVIDER_UNAVAILABLE
                if self._settings.voice_input_enabled
                else VoiceRejectionReason.DISABLED,
                blocked,
            )

        if not data:
            raise VoiceRejectionError(
                VoiceRejectionReason.EMPTY, "The recording was empty. Nothing was sent."
            )

        if len(data) > self._settings.voice_max_bytes:
            limit_mb = self._settings.voice_max_bytes / 1_048_576
            raise VoiceRejectionError(
                VoiceRejectionReason.TOO_LARGE,
                f"The recording is larger than the {limit_mb:.0f} MB limit for "
                "voice input. Record a shorter clip.",
            )

        if content_type and not content_type.split(";")[0].strip().startswith(
            _ALLOWED_MIME_PREFIXES
        ):
            raise VoiceRejectionError(
                VoiceRejectionReason.UNSUPPORTED_FORMAT,
                "That file is not an audio recording.",
            )

        suffix = Path(filename or "").suffix.lower() or ".webm"
        if not _looks_like_allowed_audio(data, suffix):
            raise VoiceRejectionError(
                VoiceRejectionReason.UNSUPPORTED_FORMAT,
                "The recording is not in a supported audio format. Supported "
                "formats: " + ", ".join(sorted(_ALLOWED_SUFFIXES)) + ".",
            )

        return await asyncio.to_thread(self._transcribe_blocking, data, suffix, language)

    def _transcribe_blocking(
        self, data: bytes, suffix: str, language: str | None
    ) -> VoiceTranscript:
        """Write, probe, transcribe, delete. Runs on a worker thread.

        Both the decoder and the ASR model are synchronous and CPU-bound;
        running them on the event loop would stall every other request for the
        length of a model pass.
        """
        # `mkstemp` rather than `NamedTemporaryFile(delete=False)`: the
        # descriptor is closed by the `with` block before the decoder opens
        # the same path, which Windows requires — it refuses a second open on
        # a file still held by this process.
        descriptor, name = tempfile.mkstemp(suffix=suffix)
        path = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)

            duration = self._check_duration(path)

            try:
                result = self._provider.transcribe(path, language=language)
            except TranscriptionError as exc:
                logger.warning(
                    "voice_transcription_failed",
                    provider=self._provider.name,
                    error_type=type(exc).__name__,
                    # Never the message: a provider can echo a file path, and
                    # never the transcript, which is the user's question.
                )
                raise VoiceRejectionError(
                    VoiceRejectionReason.TRANSCRIPTION_FAILED,
                    "The recording could not be transcribed. Try recording "
                    "again, or type the question instead.",
                ) from exc

            text = result.text.strip()
            logger.info(
                "voice_transcribed",
                provider=result.provider,
                model=result.model,
                detected_language=result.language,
                duration_seconds=duration,
                # Length only. The transcript is the user's question.
                transcript_chars=len(text),
            )

            return VoiceTranscript(
                text=text,
                detected_language=result.language,
                duration_seconds=duration or result.duration_seconds,
                provider=result.provider,
                model=result.model,
            )
        finally:
            # Deleted whether or not anything above succeeded. Audio of
            # someone talking to their bank is not kept to debug a failure.
            path.unlink(missing_ok=True)

    def _check_duration(self, path: Path) -> float | None:
        """Probe the container and enforce the duration ceiling.

        Headers only — no frames are decoded — so this is cheap enough to run
        before committing to a model pass, which is the whole point: a 40
        minute clip should be refused in milliseconds, not after being
        transcribed.
        """
        try:
            probe = probe_media(path)
        except MediaUnavailableError as exc:
            raise VoiceRejectionError(VoiceRejectionReason.PROVIDER_UNAVAILABLE, str(exc)) from exc
        except Exception as exc:
            logger.warning("voice_probe_failed", error_type=type(exc).__name__)
            raise VoiceRejectionError(
                VoiceRejectionReason.DECODE_FAILED,
                "The recording could not be read. It may be incomplete or corrupted.",
            ) from exc

        if not probe.has_audio:
            raise VoiceRejectionError(
                VoiceRejectionReason.NO_AUDIO_TRACK,
                "The file contains no audio track.",
            )

        limit = self._settings.voice_max_duration_seconds
        if probe.duration_seconds is not None and probe.duration_seconds > limit:
            raise VoiceRejectionError(
                VoiceRejectionReason.TOO_LONG,
                f"The recording is {probe.duration_seconds:.0f} seconds long, "
                f"over the {limit:.0f} second limit for a spoken question.",
            )

        return probe.duration_seconds
