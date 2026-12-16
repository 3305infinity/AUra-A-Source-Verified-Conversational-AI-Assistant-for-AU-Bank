"""Shared media probing and audio demuxing.

Both the audio and video extractors need the same two things — "how long is
this?" and "give me a 16 kHz mono WAV" — so they live here once rather than
twice. `VideoExtractor` previously carried its own copy of the demux; it now
calls this.

Everything here uses PyAV, which is ffmpeg's libraries bound in-process. That
is deliberate rather than shelling out to the `ffmpeg` binary:

* No subprocess, so there is no command line for a filename to be interpolated
  into and no shell quoting to get wrong. Phase 0's threat model takes
  untrusted filenames seriously, and the safest argument is the one that is
  never built.
* Errors arrive as Python exceptions with types, not as a parsed stderr string.
* The decode is bounded by this process's own limits rather than by whatever a
  detached child decides to do.

The `ffmpeg` *binary* is still worth having installed for operators debugging a
file by hand, but AUra does not invoke it.

Duration is probed before transcription, never after. Whisper on CPU runs
slower than real time, so discovering a three-hour recording after transcribing
it means a worker has already been occupied for hours to produce a result that
gets rejected.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.logging import get_logger
from app.services.ingestion.base import ExtractionWarning, WarningCode

logger = get_logger(__name__)

#: Whisper and most ASR models expect 16 kHz mono.
TARGET_SAMPLE_RATE = 16000


class MediaUnavailableError(RuntimeError):
    """PyAV is not installed, so no media can be decoded."""


@dataclass(frozen=True, slots=True)
class MediaProbe:
    duration_seconds: float | None
    has_audio: bool
    has_video: bool
    audio_codec: str | None = None
    container_format: str | None = None
    sample_rate: int | None = None
    channels: int | None = None


def media_support_available() -> tuple[bool, str]:
    """Whether media decoding can run, and why not when it cannot."""
    try:
        import av  # noqa: F401
    except ImportError:
        return False, (
            "Media support is not installed. Install the 'media' extra "
            "(pip install -e '.[media]'), which bundles the ffmpeg libraries."
        )
    return True, "available"


def probe_media(path: Path) -> MediaProbe:
    """Read container metadata without decoding any frames.

    Cheap: it reads headers, not the stream. That is what makes it usable as a
    pre-check before committing a worker to a long transcription.
    """
    available, reason = media_support_available()
    if not available:
        raise MediaUnavailableError(reason)

    import av

    with av.open(str(path)) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        video_streams = [s for s in container.streams if s.type == "video"]

        first_audio = audio_streams[0] if audio_streams else None

        duration: float | None = None
        if container.duration:
            duration = float(container.duration) / 1_000_000
        elif first_audio is not None:
            # Some containers (notably raw-ish Ogg) carry duration only on the
            # stream, so fall back to it rather than reporting "unknown".
            stream_ticks = first_audio.duration
            time_base = first_audio.time_base
            if stream_ticks is not None and time_base is not None:
                duration = float(stream_ticks * time_base)

        codec_context = first_audio.codec_context if first_audio is not None else None
        probe = MediaProbe(
            duration_seconds=duration,
            has_audio=bool(audio_streams),
            has_video=bool(video_streams),
            audio_codec=codec_context.name if codec_context else None,
            container_format=container.format.name if container.format else None,
            sample_rate=getattr(codec_context, "sample_rate", None) if codec_context else None,
            channels=getattr(codec_context, "channels", None) if codec_context else None,
        )

    # Returned outside the `with` so the return type does not depend on how the
    # container's __exit__ is annotated.
    return probe


def extract_audio_track(path: Path) -> tuple[Path | None, float | None, ExtractionWarning | None]:
    """Demux and resample the first audio track to a temporary 16 kHz mono WAV.

    Returns `(wav_path, duration, warning)`. Exactly one of `wav_path` and
    `warning` is set. The caller owns the returned file and must delete it —
    every caller here does so in a `finally`.

    A container with no audio track is a fact about the file, not a failure, so
    it comes back as NO_AUDIO_TRACK rather than an exception.
    """
    available, reason = media_support_available()
    if not available:
        return None, None, ExtractionWarning(WarningCode.MISSING_BINARY, reason)

    import av

    handle, temp_name = tempfile.mkstemp(suffix=".wav")
    os.close(handle)
    temp_path = Path(temp_name)

    try:
        with av.open(str(path)) as container:
            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                temp_path.unlink(missing_ok=True)
                return (
                    None,
                    None,
                    ExtractionWarning(
                        WarningCode.NO_AUDIO_TRACK,
                        "This file contains no audio track, so there is nothing " "to transcribe.",
                    ),
                )

            stream = audio_streams[0]
            duration = float(container.duration) / 1_000_000 if container.duration else None

            with av.open(str(temp_path), mode="w", format="wav") as output:
                out_stream = output.add_stream("pcm_s16le", rate=TARGET_SAMPLE_RATE, layout="mono")
                resampler = av.AudioResampler(format="s16", layout="mono", rate=TARGET_SAMPLE_RATE)
                for frame in container.decode(stream):
                    if not isinstance(frame, av.AudioFrame):
                        # An audio stream yields audio frames; this only guards
                        # against a malformed container claiming otherwise.
                        continue
                    for resampled in resampler.resample(frame):
                        for packet in out_stream.encode(resampled):
                            output.mux(packet)
                for packet in out_stream.encode(None):
                    output.mux(packet)

        return temp_path, duration, None

    except Exception as exc:
        # Always clean up: a half-written WAV must not survive a failed demux.
        temp_path.unlink(missing_ok=True)
        logger.warning("audio_demux_failed", error_type=type(exc).__name__)
        return (
            None,
            None,
            ExtractionWarning(
                WarningCode.UNSUPPORTED_CODEC,
                f"The audio track could not be decoded ({type(exc).__name__}). "
                "The codec may be unsupported.",
            ),
        )


def duration_warning(
    duration: float | None, limit_seconds: int, *, kind: str = "Audio"
) -> str | None:
    """Message when `duration` exceeds the limit, else None."""
    if duration is None or duration <= limit_seconds:
        return None
    return (
        f"{kind} duration ({duration:.0f}s) exceeds the configured maximum of "
        f"{limit_seconds}s. Raise AURA_ASR_MAX_DURATION_SECONDS or split the file."
    )
