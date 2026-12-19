"""Read models for voice input.

Both are responses only. There is deliberately no write schema: the audio
arrives as multipart form data, and the transcript goes out as a draft that
the user edits and submits through the ordinary message route. Nothing here
creates or stores anything.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class VoiceCapabilityRead(BaseModel):
    """Whether the microphone should be offered at all."""

    #: True only when voice input is enabled, an approved ASR provider is
    #: available, and the media decoder is installed. The UI hides the
    #: microphone when this is False rather than showing a control that is
    #: guaranteed to fail.
    available: bool
    #: Operator-facing explanation when `available` is False. Names the
    #: missing capability — an absent extra, a disabled provider — never a
    #: file path or a credential.
    reason: str | None = None
    #: Limits the client enforces before uploading, so an oversized clip is
    #: refused in the browser rather than after a slow upload. The server
    #: still enforces both; these are a courtesy, not the control.
    max_bytes: int
    max_duration_seconds: float


class VoiceTranscriptRead(BaseModel):
    """A transcript, for the user to read and correct before sending."""

    #: What the model heard. Shown in an editable field, never submitted
    #: automatically — a speech model that renders "do not transfer" as "now
    #: transfer" must not be one step away from acting.
    text: str = Field(description="Editable draft. Never auto-submitted.")
    #: The ASR model's own language guess (`en`, `hi`, …), when it reports
    #: one. Informational: AUra re-detects the language from whatever the user
    #: finally submits, because they may have edited it.
    detected_language: str | None = None
    duration_seconds: float | None = None
    #: Which provider and model produced this, so the UI can be honest about
    #: transcription quality rather than presenting every transcript as equal.
    provider: str
    model: str | None = None
