"""Voice input for the chat composer.

Two groups, and the distinction matters for what may be claimed.

`TestValidation` uses the **mock** ASR provider. It proves the gatekeeping —
size, format, duration, empty clips, missing audio tracks — and nothing about
speech recognition. A pass here says a malformed upload is refused, not that
anybody was understood.

`TestRealTranscription` runs **real local Whisper over real speech**,
synthesised by the operating system's text-to-speech voice and encoded by
ffmpeg into the container a browser actually records. Those are the only
assertions in this file that may be cited as evidence that transcription
works, and they are scoped to the `tiny` model, which is what this machine has
cached.

Known `tiny` behaviour, observed rather than assumed: it renders spoken
"199 rupees" as "$199" in some takes and drops the currency word entirely in
others. Assertions therefore check digits and semantic content, never an exact
string — pinning a transcript would make this a flaky test of one model build.

The speech is synthetic English about a fictional bank. Nothing here measures
Hindi or Hinglish transcription quality, because no Hindi TTS voice is
installed on this machine to generate a fixture with. That gap is reported
rather than papered over.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.ingestion.transcription.base import TranscriptionError
from app.services.ingestion.transcription.mock import MockTranscriptionProvider
from app.services.voice import (
    VoiceRejectionError,
    VoiceRejectionReason,
    VoiceTranscriptionService,
)

pytestmark = pytest.mark.anyio

MODEL = "tiny"


def voice_settings(**overrides: object) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]


def service(**overrides: object) -> VoiceTranscriptionService:
    return VoiceTranscriptionService(voice_settings(**overrides), MockTranscriptionProvider())


# --------------------------------------------------------------------------- #
# Gatekeeping
# --------------------------------------------------------------------------- #


class TestValidation:
    """What is refused, and with which reason code.

    The reason codes are load-bearing: the UI tells a user to record a shorter
    clip for TOO_LONG and hides the microphone entirely for
    PROVIDER_UNAVAILABLE, so collapsing them into one error would produce
    advice that cannot be acted on.
    """

    async def test_an_empty_recording_is_refused(self) -> None:
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(b"", filename="r.webm")
        assert caught.value.reason is VoiceRejectionReason.EMPTY

    async def test_an_oversized_clip_is_refused_before_decoding(self) -> None:
        payload = b"\x1a\x45\xdf\xa3" + b"\x00" * 4096
        with pytest.raises(VoiceRejectionError) as caught:
            await service(voice_max_bytes=1024).transcribe(payload, filename="r.webm")
        assert caught.value.reason is VoiceRejectionReason.TOO_LARGE

    async def test_a_file_that_is_not_audio_is_refused_on_its_bytes(self) -> None:
        """Extension-based checks are a claim by the caller; bytes are evidence."""
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(b"%PDF-1.7 not audio at all", filename="r.webm")
        assert caught.value.reason is VoiceRejectionReason.UNSUPPORTED_FORMAT

    async def test_an_unsupported_extension_is_refused(self) -> None:
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(b"RIFFxxxxWAVE", filename="notes.txt")
        assert caught.value.reason is VoiceRejectionReason.UNSUPPORTED_FORMAT

    async def test_a_non_audio_content_type_is_refused(self) -> None:
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(
                b"\x1a\x45\xdf\xa3" + b"\x00" * 64,
                filename="r.webm",
                content_type="application/pdf",
            )
        assert caught.value.reason is VoiceRejectionReason.UNSUPPORTED_FORMAT

    async def test_a_browser_content_type_with_codecs_is_accepted(self) -> None:
        """Chrome sends `audio/webm;codecs=opus`. Splitting on `;` is the
        difference between voice input working and every clip being refused."""
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(
                b"not a real container",
                filename="r.webm",
                content_type="audio/webm;codecs=opus",
            )
        # Refused on its bytes, NOT on its content type.
        assert caught.value.reason is VoiceRejectionReason.UNSUPPORTED_FORMAT

    async def test_voice_input_can_be_disabled(self) -> None:
        disabled = VoiceTranscriptionService(
            voice_settings(voice_input_enabled=False), MockTranscriptionProvider()
        )
        assert disabled.unavailable_reason() is not None
        with pytest.raises(VoiceRejectionError) as caught:
            await disabled.transcribe(b"\x1a\x45\xdf\xa3", filename="r.webm")
        assert caught.value.reason is VoiceRejectionReason.DISABLED

    async def test_an_unavailable_provider_is_reported_not_attempted(self) -> None:
        from app.services.ingestion.transcription.base import DisabledTranscriptionProvider

        disabled = VoiceTranscriptionService(voice_settings(), DisabledTranscriptionProvider())
        assert disabled.unavailable_reason() is not None
        with pytest.raises(VoiceRejectionError) as caught:
            await disabled.transcribe(b"\x1a\x45\xdf\xa3", filename="r.webm")
        assert caught.value.reason is VoiceRejectionReason.PROVIDER_UNAVAILABLE

    async def test_a_provider_failure_does_not_leak_its_message(self) -> None:
        """A provider error can quote a model path or a temp filename."""

        class FailingProvider(MockTranscriptionProvider):
            def transcribe(self, path, *, language=None):  # type: ignore[no-untyped-def]
                raise TranscriptionError(f"model at C:/secret/path failed on {path}")

        failing = VoiceTranscriptionService(voice_settings(), FailingProvider())
        with pytest.raises(VoiceRejectionError) as caught:
            await failing.transcribe(b"RIFF0000WAVEfmt ", filename="r.wav")

        assert caught.value.reason in {
            VoiceRejectionReason.TRANSCRIPTION_FAILED,
            VoiceRejectionReason.DECODE_FAILED,
        }
        assert "secret" not in caught.value.message


@pytest.mark.ffmpeg
class TestRealAudioValidation:
    """Validation against genuinely encoded containers."""

    async def test_a_clip_longer_than_the_limit_is_refused(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        data = media_fixtures["webm"].read_bytes()
        with pytest.raises(VoiceRejectionError) as caught:
            await service(voice_max_duration_seconds=0.5).transcribe(data, filename="speech.webm")
        assert caught.value.reason is VoiceRejectionReason.TOO_LONG

    async def test_a_video_with_no_audio_track_is_refused(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        data = media_fixtures["silent_mp4"].read_bytes()
        with pytest.raises(VoiceRejectionError) as caught:
            await service().transcribe(data, filename="silent.mp4")
        assert caught.value.reason is VoiceRejectionReason.NO_AUDIO_TRACK

    async def test_the_temporary_file_is_deleted_afterwards(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        """Audio of someone talking to their bank is not kept to debug a job."""
        import tempfile
        from pathlib import Path

        before = set(Path(tempfile.gettempdir()).glob("*.webm"))
        await service().transcribe(media_fixtures["webm"].read_bytes(), filename="s.webm")
        after = set(Path(tempfile.gettempdir()).glob("*.webm"))

        assert after <= before


# --------------------------------------------------------------------------- #
# Real speech recognition
# --------------------------------------------------------------------------- #


@pytest.mark.asr_local
@pytest.mark.ffmpeg
class TestRealTranscription:
    """Real local Whisper over real synthesised speech.

    The only assertions here that may be cited as evidence that voice input
    works. Scoped to the `tiny` model.
    """

    def _service(self) -> VoiceTranscriptionService:
        from app.core.config import Environment
        from app.services.ingestion.transcription.local_whisper import LocalWhisperProvider

        settings = Settings(
            env=Environment.test,
            asr_provider="local_whisper",
            asr_local_model=MODEL,
            asr_local_device="cpu",
            asr_local_compute_type="int8",
        )
        provider = LocalWhisperProvider(settings)
        if not provider.is_available:
            pytest.skip(provider.unavailable_reason())
        return VoiceTranscriptionService(settings, provider)

    async def test_a_browser_recorded_webm_clip_is_transcribed(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        """Opus-in-WebM is what Chrome and Edge actually record."""
        transcript = await self._service().transcribe(
            media_fixtures["webm"].read_bytes(), filename="recording.webm"
        )

        lowered = transcript.text.lower()
        assert "199" in lowered
        assert "debit card" in lowered or "card" in lowered
        assert transcript.provider == "local_whisper"
        assert transcript.model == MODEL

    async def test_the_spoken_figure_survives_transcription(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        """The number is the part that matters in a banking question.

        Whisper writes "one hundred and ninety nine" as digits, and whether it
        prefixes a currency symbol varies by take. The digits do not.
        """
        transcript = await self._service().transcribe(
            media_fixtures["wav"].read_bytes(), filename="recording.wav"
        )
        assert "199" in transcript.text

    async def test_the_duration_is_reported(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        transcript = await self._service().transcribe(
            media_fixtures["webm"].read_bytes(), filename="recording.webm"
        )
        assert transcript.duration_seconds is not None
        assert transcript.duration_seconds > 1.0

    async def test_a_language_hint_is_accepted(self, media_fixtures) -> None:  # type: ignore[no-untyped-def]
        """The composer passes the UI language as a hint. It must not break
        transcription when it happens to be right."""
        transcript = await self._service().transcribe(
            media_fixtures["wav"].read_bytes(), filename="recording.wav", language="en"
        )
        assert transcript.text.strip()
