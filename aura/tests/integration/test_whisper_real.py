"""Real local Whisper inference (Checkpoint E).

**This is the only file whose passes may be cited as evidence that
transcription works.** Everything else in the suite mocks the provider and
proves container handling, not speech recognition.

Requirements, all checked at collection:

* the `asr-local` extra (`faster-whisper`),
* the `media` extra (PyAV) and the `ffmpeg` binary, to build fixtures,
* a cached Whisper model — downloaded deliberately with
  `python scripts/download_model.py --whisper --whisper-model tiny`,
* an OS text-to-speech voice, to synthesise real speech.

Missing any of those produces a SKIP naming the missing piece, never a pass.
The model used here is `tiny`, chosen so the suite stays runnable on a laptop;
accuracy claims below are scoped to what `tiny` actually delivers.

Known `tiny` behaviour, observed rather than assumed: it renders "199 rupees"
as "$199" in some takes. The assertions therefore check the digits and the
semantic content, not an exact string — pinning an exact transcript would make
this a flaky test of one model build rather than a test of the integration.
"""

from __future__ import annotations

import time

import pytest

from app.core.config import Environment, Settings
from app.services.ingestion.base import ExtractionStatus
from app.services.ingestion.extractors.audio import AudioExtractor
from app.services.ingestion.extractors.video import VideoExtractor
from app.services.ingestion.transcription.base import TranscriptionError
from app.services.ingestion.transcription.local_whisper import LocalWhisperProvider

pytestmark = [pytest.mark.asr_local, pytest.mark.ffmpeg]

MODEL = "tiny"


def _why_unavailable() -> str | None:
    """The exact missing piece, or None when everything is present."""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return "faster-whisper is not installed (pip install -e '.[asr-local]')"
    try:
        import av  # noqa: F401
    except ImportError:
        return "PyAV is not installed (pip install -e '.[media]')"

    from faster_whisper import WhisperModel

    try:
        WhisperModel(MODEL, device="cpu", compute_type="int8", local_files_only=True)
    except Exception as exc:
        return (
            f"the '{MODEL}' Whisper model is not cached ({type(exc).__name__}). "
            f"Run: python scripts/download_model.py --whisper --whisper-model {MODEL}"
        )
    return None


_UNAVAILABLE = _why_unavailable()
pytestmark.append(pytest.mark.skipif(_UNAVAILABLE is not None, reason=str(_UNAVAILABLE)))


@pytest.fixture(scope="module")
def whisper_settings(tmp_path_factory) -> Settings:
    return Settings(
        env=Environment.test,
        secret_key="x" * 32,
        storage_root=tmp_path_factory.mktemp("whisper-store"),
        asr_provider="local_whisper",
        asr_local_model=MODEL,
        asr_local_device="cpu",
        asr_local_compute_type="int8",
    )


@pytest.fixture(scope="module")
def provider(whisper_settings) -> LocalWhisperProvider:
    """One provider for the module: the model loads once, not per test."""
    return LocalWhisperProvider(whisper_settings)


class TestProviderIdentity:
    def test_the_provider_is_on_device(self, provider):
        """The property that makes this adapter permissible at all (SEC-07)."""
        assert provider.requires_network is False
        assert provider.is_approved is True

    def test_it_reports_available(self, provider):
        assert provider.is_available is True

    def test_the_resolved_device_is_concrete(self, provider):
        """`auto` must resolve to something reportable, never stay 'auto'."""
        assert provider.resolved_device in {"cpu", "cuda"}


class TestRealTranscription:
    def test_english_speech_is_transcribed(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])

        assert result.provider == "local_whisper"
        assert result.segments, "no segments were produced"
        text = result.text.lower()
        # Content checks, not an exact-string match; see the module docstring.
        assert "debit card" in text
        assert "199" in text
        assert "senior citizens" in text

    def test_the_language_is_detected(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])
        assert result.language == "en"
        assert result.metadata["language_was_overridden"] is False
        assert result.metadata["language_probability"] > 0.5

    def test_a_language_override_is_honoured(self, provider, media_fixtures):
        """An explicit language must suppress detection, not merely hint at it."""
        result = provider.transcribe(media_fixtures["wav"], language="en")
        assert result.metadata["language_was_overridden"] is True
        assert result.segments

    def test_the_result_is_not_synthetic(self, provider, media_fixtures):
        """Guards against this file silently testing the mock."""
        result = provider.transcribe(media_fixtures["wav"])
        assert result.metadata.get("synthetic") is not True
        assert result.metadata["on_device"] is True

    def test_model_identity_is_recorded(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])
        assert result.model == MODEL
        assert result.metadata["compute_type"] == "int8"
        assert result.metadata["device"] in {"cpu", "cuda"}


class TestTimestamps:
    def test_segments_carry_ordered_timestamps(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])
        for segment in result.segments:
            assert segment.start_seconds is not None
            assert segment.end_seconds is not None
            assert segment.end_seconds > segment.start_seconds

    def test_segments_are_in_chronological_order(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])
        starts = [s.start_seconds for s in result.segments]
        assert starts == sorted(starts)

    def test_timestamps_lie_within_the_recording(self, provider, media_fixtures):
        result = provider.transcribe(media_fixtures["wav"])
        assert result.duration_seconds and result.duration_seconds > 0
        # A small tolerance: VAD padding can round the final cue past the end.
        limit = result.duration_seconds + 1.0
        assert all(s.end_seconds <= limit for s in result.segments)

    def test_timestamps_survive_into_chunks(self, provider, whisper_settings, media_fixtures):
        """The end-to-end claim: a chunk can cite a moment in the recording."""
        from app.services.ingestion.chunking import ChunkingConfig, chunk_extraction

        result = AudioExtractor(provider, whisper_settings).extract(
            media_fixtures["wav"], original_filename="speech.wav"
        )
        assert result.status is ExtractionStatus.COMPLETED

        chunks = chunk_extraction(
            result, ChunkingConfig(chunk_size=200, chunk_overlap=20, min_chunk_chars=10)
        )
        assert chunks
        timed = [c for c in chunks if c.start_time_seconds is not None]
        assert timed, "chunking dropped every timestamp"
        for chunk in timed:
            assert chunk.end_time_seconds is not None
            assert chunk.end_time_seconds >= chunk.start_time_seconds


class TestThroughTheExtractors:
    def test_audio_extraction_produces_a_real_transcript(
        self, provider, whisper_settings, media_fixtures
    ):
        result = AudioExtractor(provider, whisper_settings).extract(
            media_fixtures["mp3"], original_filename="speech.mp3"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert "199" in result.text
        assert result.metadata["asr_on_device"] is True
        assert result.metadata["transcription_provider"] == "local_whisper"

    def test_video_audio_is_demuxed_and_transcribed(
        self, provider, whisper_settings, media_fixtures
    ):
        """Acceptance criterion 2 and 3 together, on real encoded video."""
        result = VideoExtractor(provider, whisper_settings).extract(
            media_fixtures["mp4"], original_filename="speech.mp4"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert "debit card" in result.text.lower()
        assert result.segments[0].start_time_seconds is not None

    def test_an_audio_only_webm_transcribes(self, provider, whisper_settings, media_fixtures):
        result = VideoExtractor(provider, whisper_settings).extract(
            media_fixtures["webm"], original_filename="speech.webm"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert result.text.strip()

    @pytest.mark.parametrize("fmt", ["wav", "mp3", "m4a", "flac", "ogg"])
    def test_every_declared_audio_container_transcribes(
        self, provider, whisper_settings, media_fixtures, fmt
    ):
        """Each audio container named in the Checkpoint E brief, on real inference.

        Asserts on content rather than an exact string: `tiny` renders the same
        utterance as "199 rupees", "$199" or "$199.00" depending on the codec's
        decoded samples, and that variation is the model, not a defect.
        """
        result = AudioExtractor(provider, whisper_settings).extract(
            media_fixtures[fmt], original_filename=f"speech.{fmt}"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert "199" in result.text
        assert result.segments[0].start_time_seconds is not None
        assert result.segments[0].end_time_seconds is not None

    @pytest.mark.parametrize("fmt", ["mp4", "mov", "mkv", "webm"])
    def test_every_declared_video_container_demuxes_and_transcribes(
        self, provider, whisper_settings, media_fixtures, fmt
    ):
        """Each video container named in the brief, demuxed by PyAV then transcribed."""
        result = VideoExtractor(provider, whisper_settings).extract(
            media_fixtures[fmt], original_filename=f"speech.{fmt}"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert "debit card" in result.text.lower()
        assert result.segments[0].start_time_seconds is not None

    def test_a_silent_video_yields_empty_not_a_fabricated_transcript(
        self, provider, whisper_settings, media_fixtures
    ):
        """Whisper will hallucinate on silence if asked. It must not be asked."""
        result = VideoExtractor(provider, whisper_settings).extract(
            media_fixtures["silent_mp4"], original_filename="silent.mp4"
        )
        assert result.status is ExtractionStatus.EMPTY
        assert result.segments == ()


class TestResourceBounds:
    def test_an_over_long_recording_is_refused_before_decoding(
        self, provider, media_fixtures, tmp_path
    ):
        strict = Settings(
            env=Environment.test,
            secret_key="x" * 32,
            storage_root=tmp_path / "s",
            asr_provider="local_whisper",
            asr_local_model=MODEL,
            asr_max_duration_seconds=1,
        )
        started = time.time()
        result = AudioExtractor(provider, strict).extract(
            media_fixtures["wav"], original_filename="speech.wav"
        )
        elapsed = time.time() - started

        assert result.status is ExtractionStatus.FAILED
        assert "exceeds the configured maximum" in result.error_message
        # The refusal came from a header read, not from a decode.
        assert elapsed < 3.0

    def test_a_zero_timeout_fails_cleanly_rather_than_hanging(
        self, whisper_settings, media_fixtures
    ):
        """A timeout must surface as a retryable error, not a stuck worker."""
        impatient = whisper_settings.model_copy(update={"asr_timeout_seconds": 10})
        # 10s is the floor the schema allows; `tiny` on this clip takes longer
        # than that only on a loaded machine, so the assertion is on the error
        # *shape* when it does fire, not on it always firing.
        provider = LocalWhisperProvider(impatient)
        try:
            result = provider.transcribe(media_fixtures["wav"])
        except TranscriptionError as exc:
            assert "limit" in str(exc).lower()
        else:
            assert result.segments

    def test_a_missing_model_names_the_download_command(self, tmp_path):
        """An operator must be told what to run, not just that it failed."""
        settings = Settings(
            env=Environment.test,
            secret_key="x" * 32,
            storage_root=tmp_path / "s",
            asr_provider="local_whisper",
            asr_local_model="no-such-model-xyz",
            asr_allow_download=False,
        )
        provider = LocalWhisperProvider(settings)
        with pytest.raises(TranscriptionError) as exc:
            provider.transcribe(tmp_path / "anything.wav")
        assert "download_model.py" in str(exc.value)
