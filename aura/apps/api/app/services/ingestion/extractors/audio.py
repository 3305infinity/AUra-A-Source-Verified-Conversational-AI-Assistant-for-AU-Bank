"""Audio extraction: validate, probe, then delegate to the transcription provider.

Timestamps from the provider are preserved onto each `TextSegment`, so a chunk
derived from audio can cite "from 2:15 to 2:30" rather than just naming the file.

Order of checks is the point (Checkpoint E):

    size → duration → provider availability → transcription

Duration is probed from the container header *before* any decoding, because
Whisper on CPU runs slower than real time. Checking afterwards — which is what
the provider alone would do — means a three-hour file occupies a worker for
hours to produce a result that is then rejected.

A container we cannot probe is not fatal. The provider still enforces the
duration limit on the decoded stream, so an unprobeable file degrades to the
slower check rather than being refused outright.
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
    TextSegment,
    WarningCode,
)
from app.services.ingestion.media import (
    MediaUnavailableError,
    duration_warning,
    probe_media,
)
from app.services.ingestion.transcription.base import (
    TranscriptionError,
    TranscriptionProvider,
    TranscriptionResult,
)

logger = get_logger(__name__)


def transcript_to_segments(
    result: TranscriptionResult, *, source_filename: str | None = None
) -> tuple[TextSegment, ...]:
    """Convert transcript cues into text segments, preserving timing.

    Every segment carries enough provenance to be citable on its own: which
    model produced it, in what language, and over which span of the recording.
    """
    model_revision = result.metadata.get("model_revision")
    return tuple(
        TextSegment(
            text=segment.text,
            start_time_seconds=segment.start_seconds,
            end_time_seconds=segment.end_seconds,
            metadata={
                "extraction_method": "transcription",
                "transcription_provider": result.provider,
                "transcription_model": result.model,
                "transcription_model_revision": model_revision,
                "language": result.language,
                "media_duration_seconds": result.duration_seconds,
                "original_filename": source_filename,
                # Propagated so fabricated mock output stays identifiable
                # wherever a chunk ends up.
                **({"synthetic": True} if result.metadata.get("synthetic") else {}),
            },
        )
        for segment in result.segments
        if segment.text.strip()
    )


class AudioExtractor(Extractor):
    # `.webm` is deliberately absent: a WebM container may hold audio, video or
    # both, and `VideoExtractor` already demuxes whichever track is present.
    # Registering it twice would mean two extractors claiming one extension.
    extensions = frozenset({".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"})

    def __init__(self, provider: TranscriptionProvider, settings: Settings) -> None:
        self._provider = provider
        self._settings = settings

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            size = path.stat().st_size
        except OSError as exc:
            return self._failed(
                original_filename, f"Audio file could not be read: {type(exc).__name__}"
            )

        if size == 0:
            return self._failed(original_filename, "Audio file is empty.")

        if size > self._settings.max_media_upload_bytes:
            return self._failed(
                original_filename,
                f"Audio file exceeds the maximum media size of "
                f"{self._settings.max_media_upload_bytes} bytes.",
            )

        metadata: dict[str, object] = {
            "file_size_bytes": size,
            "transcription_provider": self._provider.name,
        }

        probe_result = self._probe(path, metadata)
        if probe_result is not None:
            return probe_result

        if not self._provider.is_available:
            # Capability off, not a failure. The file is stored and can be
            # re-processed once a provider is enabled.
            reason = self._provider.unavailable_reason()
            return ExtractionResult(
                status=ExtractionStatus.PROVIDER_UNAVAILABLE,
                source_filename=original_filename,
                warnings=(ExtractionWarning(WarningCode.ASR_UNAVAILABLE, reason),),
                metadata=metadata,
                error_message=reason,
            )

        try:
            result = self._provider.transcribe(path, language=self._settings.asr_language)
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
            "duration_seconds": result.duration_seconds,
            "transcription_model": result.model,
            "segment_count": len(segments),
            **{f"asr_{k}": v for k, v in result.metadata.items()},
        }

        if not segments:
            return ExtractionResult(
                status=ExtractionStatus.EMPTY,
                source_filename=original_filename,
                metadata=metadata,
                error_message="No speech was detected in the audio.",
            )

        logger.info(
            "audio_transcribed",
            provider=result.provider,
            segments=len(segments),
            duration=result.duration_seconds,
        )
        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=segments,
            metadata=metadata,
        )

    def _probe(self, path: Path, metadata: dict[str, object]) -> ExtractionResult | None:
        """Header-only pre-check. Returns a result only when it should stop us.

        Records what it learns into `metadata` either way, so an operator can
        see the codec and duration even for a file that went on to fail.
        """
        try:
            probe = probe_media(path)
        except MediaUnavailableError:
            # PyAV absent. The provider's own duration check still applies.
            metadata["probe"] = "unavailable"
            return None
        except Exception as exc:
            metadata["probe"] = f"failed: {type(exc).__name__}"
            return None

        metadata |= {
            "duration_seconds": probe.duration_seconds,
            "audio_codec": probe.audio_codec,
            "container_format": probe.container_format,
            "sample_rate": probe.sample_rate,
            "channels": probe.channels,
        }

        if not probe.has_audio:
            return ExtractionResult(
                status=ExtractionStatus.EMPTY,
                source_filename=path.name,
                warnings=(
                    ExtractionWarning(
                        WarningCode.NO_AUDIO_TRACK,
                        "This file contains no audio track, so there is nothing " "to transcribe.",
                    ),
                ),
                metadata=metadata,
                error_message="No audio track was found.",
            )

        over = duration_warning(
            probe.duration_seconds, self._settings.asr_max_duration_seconds, kind="Audio"
        )
        if over is not None:
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=path.name,
                warnings=(ExtractionWarning(WarningCode.TRUNCATED, over),),
                metadata=metadata,
                error_message=over,
            )
        return None
