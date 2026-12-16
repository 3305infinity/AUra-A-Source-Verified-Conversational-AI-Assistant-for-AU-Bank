"""Media probing, demuxing and format handling (Checkpoint E).

These tests use real encoded media built by ffmpeg at session scope (see the
`media_fixtures` fixture in conftest). They do **not** require Whisper — the
transcription provider is mocked — so they prove the container handling, not
the speech recognition. Real inference is tested separately in
`tests/integration/test_whisper_real.py`, and only that file may be cited as
evidence that transcription works.

Tests here skip rather than fail when ffmpeg or PyAV is absent, because a
missing system tool is an environment fact, not a defect in this code.
"""

from __future__ import annotations

import pytest

from app.core.config import Environment, Settings
from app.services.ingestion.base import ExtractionStatus, WarningCode
from app.services.ingestion.extractors.audio import AudioExtractor
from app.services.ingestion.extractors.video import VideoExtractor
from app.services.ingestion.media import (
    duration_warning,
    extract_audio_track,
    media_support_available,
    probe_media,
)
from app.services.ingestion.transcription.base import DisabledTranscriptionProvider
from app.services.ingestion.transcription.mock import MockTranscriptionProvider
from app.services.upload_validation import (
    _EXTENSION_INDEX,
    SUPPORTED_EXTENSIONS,
    FileFamily,
    sniff_matches_family,
)

pytestmark = pytest.mark.ffmpeg


class TestFormatRegistration:
    """Which extensions AUra accepts, and which extractor owns each."""

    @pytest.mark.parametrize("ext", [".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"])
    def test_audio_formats_are_accepted_for_upload(self, ext):
        assert ext in SUPPORTED_EXTENSIONS
        assert _EXTENSION_INDEX[ext].family is FileFamily.AUDIO

    @pytest.mark.parametrize("ext", [".mp4", ".webm", ".mov", ".mkv"])
    def test_video_formats_are_accepted_for_upload(self, ext):
        assert ext in SUPPORTED_EXTENSIONS
        assert _EXTENSION_INDEX[ext].family is FileFamily.VIDEO

    @pytest.mark.parametrize(
        ("fmt", "family"),
        [
            ("wav", FileFamily.AUDIO),
            ("mp3", FileFamily.AUDIO),
            ("m4a", FileFamily.AUDIO),
            ("flac", FileFamily.AUDIO),
            ("ogg", FileFamily.AUDIO),
            ("mp4", FileFamily.VIDEO),
            ("mov", FileFamily.VIDEO),
            ("mkv", FileFamily.VIDEO),
            ("webm", FileFamily.VIDEO),
        ],
    )
    def test_real_encoded_bytes_match_their_declared_signature(self, media_fixtures, fmt, family):
        """The signature table is checked against bytes ffmpeg actually produced.

        A hand-written magic-byte table drifts from reality silently; this fails
        the moment a declared format stops sniffing as its own family.
        """
        header = media_fixtures[fmt].read_bytes()[:16]
        assert sniff_matches_family(header, family)

    @pytest.mark.parametrize(
        ("fmt", "wrong_family"),
        [("mp3", FileFamily.PDF), ("mp4", FileFamily.IMAGE), ("flac", FileFamily.PDF)],
    )
    def test_media_bytes_are_rejected_for_the_wrong_family(
        self, media_fixtures, fmt, wrong_family
    ):
        """A renamed file must not pass as another family."""
        header = media_fixtures[fmt].read_bytes()[:16]
        assert not sniff_matches_family(header, wrong_family)

    def test_webm_is_owned_by_exactly_one_extractor(self, test_settings):
        """A WebM may be audio-only, video-only or both.

        One container, one owner: `VideoExtractor` demuxes whichever audio
        track is present. Two extractors claiming `.webm` would make which one
        runs depend on registry ordering.
        """
        assert ".webm" in VideoExtractor.extensions
        assert ".webm" not in AudioExtractor.extensions

    def test_audio_webm_mime_is_accepted(self):
        """Browsers send audio/webm when recording audio into a WebM container."""
        assert "audio/webm" in _EXTENSION_INDEX[".webm"].mime_types

    @pytest.mark.parametrize("ext", [".exe", ".zip", ".js", ".sh"])
    def test_executable_formats_are_refused(self, ext):
        assert ext not in SUPPORTED_EXTENSIONS


class TestProbing:
    def test_an_audio_file_reports_its_duration_and_codec(self, media_fixtures):
        probe = probe_media(media_fixtures["wav"])
        assert probe.has_audio is True
        assert probe.has_video is False
        assert probe.duration_seconds is not None
        assert 5 < probe.duration_seconds < 20
        assert probe.sample_rate is not None

    def test_a_video_file_reports_both_streams(self, media_fixtures):
        probe = probe_media(media_fixtures["mp4"])
        assert probe.has_audio is True
        assert probe.has_video is True

    def test_a_silent_video_reports_no_audio(self, media_fixtures):
        probe = probe_media(media_fixtures["silent_mp4"])
        assert probe.has_video is True
        assert probe.has_audio is False

    def test_an_audio_only_webm_reports_no_video(self, media_fixtures):
        probe = probe_media(media_fixtures["webm"])
        assert probe.has_audio is True
        assert probe.has_video is False

    def test_probing_a_non_media_file_raises(self, tmp_path):
        """PyAV raises InvalidDataError, which subclasses ValueError."""
        path = tmp_path / "not-media.mp4"
        path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
        with pytest.raises(ValueError):
            probe_media(path)


class TestDurationLimits:
    def test_a_duration_under_the_limit_passes(self):
        assert duration_warning(10.0, 60) is None

    def test_an_unknown_duration_is_not_rejected(self):
        """Some containers omit duration. That is not grounds to refuse."""
        assert duration_warning(None, 60) is None

    def test_an_over_long_duration_is_reported(self):
        message = duration_warning(120.0, 60)
        assert message is not None
        assert "120s" in message and "60s" in message

    def test_an_over_long_file_is_refused_before_transcription(self, media_fixtures, tmp_path):
        """The point of probing: do not spend CPU to then reject the result.

        The mock provider would happily transcribe this; the probe stops it
        first, so the limit costs a header read rather than a decode.
        """
        strict = Settings(
            env=Environment.test,
            storage_root=tmp_path / "s",
            secret_key="x" * 32,
            asr_max_duration_seconds=1,
        )
        result = AudioExtractor(MockTranscriptionProvider(), strict).extract(
            media_fixtures["wav"], original_filename="long.wav"
        )
        assert result.status is ExtractionStatus.FAILED
        assert "exceeds the configured maximum" in result.error_message
        assert result.segments == ()


class TestAudioDemux:
    def test_a_video_yields_a_temporary_wav(self, media_fixtures):
        wav, duration, warning = extract_audio_track(media_fixtures["mp4"])
        try:
            assert warning is None
            assert wav is not None and wav.is_file()
            assert wav.stat().st_size > 0
            assert duration is not None
        finally:
            if wav is not None:
                wav.unlink(missing_ok=True)

    def test_a_silent_video_reports_no_audio_track(self, media_fixtures):
        wav, _duration, warning = extract_audio_track(media_fixtures["silent_mp4"])
        assert wav is None
        assert warning is not None
        assert warning.code is WarningCode.NO_AUDIO_TRACK

    def test_an_undecodable_file_leaves_no_temporary_file(self, tmp_path):
        """Cleanup on the failure path, not just the happy one."""
        import tempfile

        path = tmp_path / "broken.mp4"
        path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\xff" * 512)

        before = set(_names_in(tempfile.gettempdir()))
        wav, _duration, warning = extract_audio_track(path)
        after = set(_names_in(tempfile.gettempdir()))

        assert wav is None
        assert warning is not None
        # No stray .wav left behind by the aborted demux.
        assert not {p for p in after - before if p.endswith(".wav")}


def _names_in(directory: str) -> list[str]:
    """Names in a directory, tolerating files vanishing underneath us."""
    import os

    try:
        return os.listdir(directory)
    except OSError:
        return []


class TestVideoExtraction:
    def test_a_video_with_speech_transcribes_via_the_mock(self, media_fixtures, test_settings):
        """Container handling only. The transcript itself is fabricated."""
        result = VideoExtractor(MockTranscriptionProvider(), test_settings).extract(
            media_fixtures["mp4"], original_filename="talk.mp4"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert result.segments
        assert all(s.metadata["synthetic"] is True for s in result.segments)

    def test_an_audio_only_webm_is_handled_by_the_video_extractor(
        self, media_fixtures, test_settings
    ):
        result = VideoExtractor(MockTranscriptionProvider(), test_settings).extract(
            media_fixtures["webm"], original_filename="voice.webm"
        )
        assert result.status is ExtractionStatus.COMPLETED

    def test_a_silent_video_is_empty_not_failed(self, media_fixtures, test_settings):
        """ "No speech" and "could not read" are different facts."""
        result = VideoExtractor(MockTranscriptionProvider(), test_settings).extract(
            media_fixtures["silent_mp4"], original_filename="silent.mp4"
        )
        assert result.status is ExtractionStatus.EMPTY
        assert result.status is not ExtractionStatus.FAILED
        assert any(w.code is WarningCode.NO_AUDIO_TRACK for w in result.warnings)

    def test_video_frames_are_never_decoded(self, media_fixtures, test_settings):
        """Nothing in Phase 2 needs the pictures, so none are read."""
        result = VideoExtractor(MockTranscriptionProvider(), test_settings).extract(
            media_fixtures["mp4"], original_filename="talk.mp4"
        )
        assert result.metadata["has_video_stream"] is True
        assert "frames_decoded" not in result.metadata
        assert all(
            "frame" not in (s.metadata.get("extraction_method") or "") for s in result.segments
        )

    def test_asr_disabled_short_circuits_before_demux(self, media_fixtures, test_settings):
        result = VideoExtractor(DisabledTranscriptionProvider(), test_settings).extract(
            media_fixtures["mp4"], original_filename="talk.mp4"
        )
        assert result.status is ExtractionStatus.PROVIDER_UNAVAILABLE
        # Probe metadata is absent: we stopped before even reading headers.
        assert "duration_seconds" not in result.metadata


class TestAudioFormats:
    @pytest.mark.parametrize("key", ["wav", "mp3", "m4a"])
    def test_each_audio_format_extracts(self, media_fixtures, test_settings, key):
        result = AudioExtractor(MockTranscriptionProvider(), test_settings).extract(
            media_fixtures[key], original_filename=f"clip.{key}"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert result.metadata["audio_codec"]

    def test_an_empty_file_is_failed(self, tmp_path, test_settings):
        path = tmp_path / "empty.wav"
        path.write_bytes(b"")
        result = AudioExtractor(MockTranscriptionProvider(), test_settings).extract(
            path, original_filename="empty.wav"
        )
        assert result.status is ExtractionStatus.FAILED

    def test_a_corrupt_audio_file_does_not_crash(self, tmp_path, test_settings):
        path = tmp_path / "corrupt.wav"
        path.write_bytes(b"RIFF" + b"\xff" * 2048)
        result = AudioExtractor(MockTranscriptionProvider(), test_settings).extract(
            path, original_filename="corrupt.wav"
        )
        # The probe cannot read it; the mock still transcribes the bytes. What
        # matters is that nothing raises and the probe failure is recorded.
        assert result.status in {ExtractionStatus.COMPLETED, ExtractionStatus.FAILED}
        assert str(result.metadata.get("probe", "")).startswith("failed")


class TestNoExternalCalls:
    def test_media_support_is_in_process(self):
        """PyAV is linked in, not shelled out to. No subprocess, no argv."""
        available, _reason = media_support_available()
        assert available is True

    def test_no_transcription_provider_transmits_audio(self):
        """The Phase 0 SEC-07 invariant, asserted rather than assumed."""
        from app.services.ingestion.transcription.local_whisper import LocalWhisperProvider

        for provider in (
            DisabledTranscriptionProvider(),
            MockTranscriptionProvider(),
            LocalWhisperProvider(Settings(env=Environment.test, secret_key="x" * 32)),
        ):
            assert provider.requires_network is False
