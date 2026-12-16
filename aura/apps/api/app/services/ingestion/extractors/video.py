"""Video extraction: demux the audio track locally, then transcribe.

Audio extraction uses PyAV (ffmpeg's libraries, in-process) via
`services/ingestion/media.py` — the same code the audio path uses, rather than
a second copy here. Two properties matter:

* It is **local**. The audio track is written to a temporary file on this host
  and handed to the configured transcription provider — which, by default, is
  disabled and transmits nothing.
* Missing libraries and unsupported codecs are **reported**, not swallowed.
  Phase 0 found Cook_GPT's media path failing with messages that did not
  distinguish "ffmpeg absent" from "no speech found".

Video frames are never decoded. Only the audio stream is read, because nothing
in Phase 2 needs the pictures and decoding them would cost CPU for no gain.

This extractor also owns `.webm`, which may contain audio only, video only or
both. The demux takes whichever audio track exists, so an audio-only WebM works
here without a second extractor claiming the same extension.

The temporary WAV is always removed, including on failure.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    ExtractionWarning,
    Extractor,
    WarningCode,
)
from app.services.ingestion.extractors.audio import transcript_to_segments
from app.services.ingestion.media import (
    MediaUnavailableError,
    duration_warning,
    extract_audio_track,
    media_support_available,
    probe_media,
)
from app.services.ingestion.transcription.base import (
    TranscriptionError,
    TranscriptionProvider,
)

logger = get_logger(__name__)


class VideoExtractor(Extractor):
    extensions = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi"})

    def __init__(self, provider: TranscriptionProvider, settings: Settings) -> None:
        self._provider = provider
        self._settings = settings

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            size = path.stat().st_size
        except OSError as exc:
            return self._failed(
                original_filename, f"Video file could not be read: {type(exc).__name__}"
            )

        if size == 0:
            return self._failed(original_filename, "Video file is empty.")
        if size > self._settings.max_media_upload_bytes:
            return self._failed(
                original_filename,
                f"Video file exceeds the maximum media size of "
                f"{self._settings.max_media_upload_bytes} bytes.",
            )

        metadata: dict[str, object] = {
            "file_size_bytes": size,
            "transcription_provider": self._provider.name,
        }

        # Check transcription availability BEFORE demuxing: extracting audio we
        # cannot transcribe is wasted CPU and a pointless temp file.
        if not self._provider.is_available:
            reason = self._provider.unavailable_reason()
            return ExtractionResult(
                status=ExtractionStatus.PROVIDER_UNAVAILABLE,
                source_filename=original_filename,
                warnings=(ExtractionWarning(WarningCode.ASR_UNAVAILABLE, reason),),
                metadata=metadata,
                error_message=reason,
            )

        available, reason = media_support_available()
        if not available:
            return ExtractionResult(
                status=ExtractionStatus.PROVIDER_UNAVAILABLE,
                source_filename=original_filename,
                warnings=(ExtractionWarning(WarningCode.MISSING_BINARY, reason),),
                metadata=metadata,
                error_message=reason,
            )

        # Header-only probe first, so an over-long recording is refused before
        # the expensive demux rather than after it.
        early = self._probe(path, original_filename, metadata)
        if early is not None:
            return early

        temp_wav: Path | None = None
        try:
            temp_wav, duration, warning = extract_audio_track(path)
            if warning is not None:
                return ExtractionResult(
                    status=ExtractionStatus.EMPTY
                    if warning.code is WarningCode.NO_AUDIO_TRACK
                    else ExtractionStatus.FAILED,
                    source_filename=original_filename,
                    warnings=(warning,),
                    metadata=metadata,
                    error_message=warning.message,
                )

            assert temp_wav is not None
            if duration is not None:
                metadata["duration_seconds"] = duration

            over = duration_warning(
                duration, self._settings.asr_max_duration_seconds, kind="Video audio"
            )
            if over is not None:
                return self._failed(original_filename, over)

            try:
                result = self._provider.transcribe(temp_wav, language=self._settings.asr_language)
            except TranscriptionError as exc:
                return ExtractionResult(
                    status=ExtractionStatus.FAILED,
                    source_filename=original_filename,
                    warnings=(ExtractionWarning(WarningCode.ASR_FAILED, str(exc)),),
                    metadata=metadata,
                    error_message=str(exc),
                )

            segments = transcript_to_segments(result, source_filename=original_filename)
            metadata |= {
                "language": result.language,
                "transcription_model": result.model,
                "segment_count": len(segments),
                **{f"asr_{k}": v for k, v in result.metadata.items()},
            }

            if not segments:
                return ExtractionResult(
                    status=ExtractionStatus.EMPTY,
                    source_filename=original_filename,
                    metadata=metadata,
                    error_message="No speech was detected in the video's audio track.",
                )

            logger.info("video_transcribed", segments=len(segments), duration=duration)
            return ExtractionResult(
                status=ExtractionStatus.COMPLETED,
                source_filename=original_filename,
                segments=segments,
                metadata=metadata,
            )
        finally:
            # Always, including on every return above and on any exception.
            if temp_wav is not None:
                temp_wav.unlink(missing_ok=True)

    def _probe(
        self, path: Path, original_filename: str, metadata: dict[str, object]
    ) -> ExtractionResult | None:
        """Header-only pre-check. Returns a result only when it should stop us."""
        try:
            probe = probe_media(path)
        except MediaUnavailableError:
            metadata["probe"] = "unavailable"
            return None
        except Exception as exc:
            # An unprobeable container may still demux; let the demux decide.
            metadata["probe"] = f"failed: {type(exc).__name__}"
            return None

        metadata |= {
            "duration_seconds": probe.duration_seconds,
            "audio_codec": probe.audio_codec,
            "container_format": probe.container_format,
            "has_video_stream": probe.has_video,
        }

        if not probe.has_audio:
            return ExtractionResult(
                status=ExtractionStatus.EMPTY,
                source_filename=original_filename,
                warnings=(
                    ExtractionWarning(
                        WarningCode.NO_AUDIO_TRACK,
                        "The video contains no audio track, so there is nothing " "to transcribe.",
                    ),
                ),
                metadata=metadata,
                error_message="The video contains no audio track.",
            )

        over = duration_warning(
            probe.duration_seconds, self._settings.asr_max_duration_seconds, kind="Video audio"
        )
        if over is not None:
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=original_filename,
                warnings=(ExtractionWarning(WarningCode.TRUNCATED, over),),
                metadata=metadata,
                error_message=over,
            )
        return None
