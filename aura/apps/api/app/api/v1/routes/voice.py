"""Turning a spoken question into editable text.

Two endpoints, and the split matters.

`GET /voice/capability` tells the browser whether voice input can work *before*
anyone presses a button. Without it the only way to discover that no ASR
provider is configured is to record a clip, upload it and read an error, which
wastes the user's time and their bandwidth to learn something the server knew
all along. The microphone control is hidden when this says no.

`POST /voice/transcribe` accepts one clip and returns text. It does **not**
ask a question, create a conversation, or store anything. That is the
deliberate shape: the transcript comes back as a draft, the user reads it,
edits it if the model misheard, and submits it through the ordinary message
route. Nothing is auto-submitted, because a speech model that renders "do not
transfer" as "now transfer" must never be one step away from acting.

Nothing is persisted. The audio is deleted in a `finally` block and the
transcript exists only in the response body.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile, status

from app.core.config import Settings
from app.core.logging import get_logger
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.schemas.voice import VoiceCapabilityRead, VoiceTranscriptRead
from app.services.ingestion.transcription.registry import build_transcription_provider
from app.services.voice import (
    VoiceRejectionError,
    VoiceRejectionReason,
    VoiceTranscriptionService,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/voice", tags=["voice"])

#: Reasons that are the caller's fault rather than the server's. Everything
#: else is a 503: the request was fine, the capability is not there.
_CLIENT_ERRORS = {
    VoiceRejectionReason.EMPTY,
    VoiceRejectionReason.TOO_LARGE,
    VoiceRejectionReason.UNSUPPORTED_FORMAT,
    VoiceRejectionReason.TOO_LONG,
    VoiceRejectionReason.NO_AUDIO_TRACK,
    VoiceRejectionReason.DECODE_FAILED,
}

_STATUS_FOR_REASON = {
    VoiceRejectionReason.TOO_LARGE: status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    VoiceRejectionReason.UNSUPPORTED_FORMAT: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
}


def _service(settings: Settings) -> VoiceTranscriptionService:
    """Build the service for this request.

    `build_transcription_provider` is the one place that refuses an unapproved
    network provider, and it is called here rather than at import so a
    misconfiguration surfaces as a 503 on this route instead of preventing the
    whole API from starting.
    """
    return VoiceTranscriptionService(settings, build_transcription_provider(settings))


@router.get("/capability", response_model=VoiceCapabilityRead)
async def voice_capability(
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> VoiceCapabilityRead:
    """Whether voice input will work, and within what limits.

    Authenticated like every other route: the limits describe this
    deployment's configuration, which is not something to hand to an
    unauthenticated caller.
    """
    try:
        service = _service(settings)
        reason = service.unavailable_reason()
    except Exception as exc:
        # An unapproved or unbuildable provider must read as "unavailable",
        # not as a 500. The type is logged; the message may name a model path.
        logger.warning("voice_capability_unavailable", error_type=type(exc).__name__)
        reason = "No approved speech-to-text provider is configured."

    return VoiceCapabilityRead(
        available=reason is None,
        reason=reason,
        max_bytes=settings.voice_max_bytes,
        max_duration_seconds=settings.voice_max_duration_seconds,
    )


@router.post("/transcribe", response_model=VoiceTranscriptRead)
async def transcribe_voice(
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
    audio: Annotated[UploadFile, File(description="One short spoken question.")],
    language: Annotated[str | None, Form()] = None,
) -> VoiceTranscriptRead:
    """Transcribe one clip and return it for the user to review.

    `language` is a hint passed to the model, not a promise about the output.
    Left unset, Whisper detects — which is the right default for a user who
    switches between Hindi and English mid-conversation.
    """
    from fastapi import HTTPException

    # Read with a bound. `UploadFile.read()` with no argument would pull an
    # arbitrarily large body into memory before any size check could run, so
    # the limit is applied to the read itself rather than to what came back.
    data = await audio.read(settings.voice_max_bytes + 1)

    try:
        service = _service(settings)
        transcript = await service.transcribe(
            data,
            filename=audio.filename or "recording.webm",
            content_type=audio.content_type,
            language=language or None,
        )
    except VoiceRejectionError as exc:
        code = _STATUS_FOR_REASON.get(
            exc.reason,
            status.HTTP_400_BAD_REQUEST
            if exc.reason in _CLIENT_ERRORS
            else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
        raise HTTPException(
            status_code=code,
            detail={"reason": exc.reason.value, "message": exc.message},
        ) from exc

    return VoiceTranscriptRead(
        text=transcript.text,
        detected_language=transcript.detected_language,
        duration_seconds=transcript.duration_seconds,
        provider=transcript.provider,
        model=transcript.model,
    )
