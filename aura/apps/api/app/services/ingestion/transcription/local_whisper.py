"""On-device transcription via faster-whisper.

This is the only *real* ASR adapter in AUra, and it is permitted once enabled
for one reason: `requires_network = False`. Audio never leaves the host, so
there is no third-party processor and no residency question — which is exactly
what made Phase 0 SEC-07 a blocker.

The model is loaded lazily on first use and cached on the instance. A missing
package, a missing model or a load failure produces a clear, actionable
message; nothing falls back to a hosted service.

Resource bounds (Checkpoint E)
------------------------------
Whisper on CPU runs slower than real time — measured here at roughly 0.8x for
`tiny/int8`, and considerably worse for `small` and above. Two consequences
are handled explicitly:

* **Duration** is checked by the caller *before* transcription starts
  (`services/ingestion/media.py`). Rejecting a three-hour file after
  transcribing it wastes exactly the three hours it was meant to save.
* **Wall-clock** is bounded by `asr_timeout_seconds`. Decoding runs on a
  worker thread and the wait is bounded; on timeout the caller gets a
  TranscriptionError rather than a job that never returns.

  The honest limitation: the underlying CTranslate2 call is not interruptible,
  so the thread keeps running until it finishes on its own. The timeout frees
  the *job*, not the CPU. It is a liveness guard, not a kill switch, and it is
  documented as such rather than implied to be more.

Model downloads
---------------
`WhisperModel(...)` will fetch from HuggingFace if the model is absent. That is
why `asr_allow_download` gates it: the API must never download weights during
startup or a request. Operators run `scripts/download_model.py --whisper`
deliberately.
"""

from __future__ import annotations

import concurrent.futures
import threading
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.transcription.base import (
    TranscriptionError,
    TranscriptionProvider,
    TranscriptionResult,
    TranscriptSegment,
)

logger = get_logger(__name__)

#: Model sizes faster-whisper recognises by bare name. Anything else is treated
#: as a path or a HuggingFace repo id and passed through untouched.
KNOWN_MODEL_SIZES = frozenset(
    {
        "tiny",
        "tiny.en",
        "base",
        "base.en",
        "small",
        "small.en",
        "medium",
        "medium.en",
        "large-v1",
        "large-v2",
        "large-v3",
        "distil-large-v3",
    }
)

#: Rough RAM needed per model size, for the operator-facing docs and errors.
APPROXIMATE_MEMORY_MB = {
    "tiny": 400,
    "base": 500,
    "small": 1000,
    "medium": 2600,
    "large-v3": 4700,
}


class LocalWhisperProvider(TranscriptionProvider):
    name = "local_whisper"
    # The decisive property: nothing is transmitted.
    requires_network = False
    is_approved = True

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any | None = None
        self._batched: Any | None = None
        self._available: bool | None = None
        self._reason = ""
        # Model load is expensive and not thread-safe to race; one worker
        # process may transcribe from more than one thread.
        self._load_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Availability
    # ------------------------------------------------------------------ #

    @property
    def is_available(self) -> bool:
        """Check the package is importable. Does not load the model."""
        if self._available is not None:
            return self._available
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            self._available = False
            self._reason = (
                "faster-whisper is not installed. Install the 'asr-local' extra: "
                "pip install -e '.[asr-local]'"
            )
            return False
        self._available = True
        return True

    def unavailable_reason(self) -> str:
        if self._available is None:
            self.is_available  # noqa: B018 - populate cached reason
        return self._reason or "Local transcription is unavailable."

    @property
    def resolved_device(self) -> str:
        """The device that will actually be used.

        `auto` is resolved here rather than handed to the library, so the
        health endpoint and the logs report what is really happening instead of
        the word "auto".
        """
        configured = self._settings.asr_local_device
        if configured != "auto":
            return configured
        try:
            import torch

            return "cuda" if torch.cuda.is_available() else "cpu"
        except ImportError:
            return "cpu"

    @property
    def model_identifier(self) -> str:
        return self._settings.asr_local_model

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #

    def _load_model(self) -> Any:
        """Load and cache the model. Lazy: never at import or startup."""
        if self._model is not None:
            return self._model

        with self._load_lock:
            if self._model is not None:
                return self._model

            from faster_whisper import WhisperModel

            device = self.resolved_device
            kwargs: dict[str, Any] = {
                "device": device,
                "compute_type": self._settings.asr_local_compute_type,
            }
            if self._settings.asr_local_model_revision:
                kwargs["revision"] = self._settings.asr_local_model_revision
            if not self._settings.asr_allow_download:
                # Refuse to reach the network during a job. An absent model is
                # an operator action, not something to fix mid-request.
                kwargs["local_files_only"] = True

            try:
                model = WhisperModel(self._settings.asr_local_model, **kwargs)
            except Exception as exc:
                raise TranscriptionError(self._load_failure_message(exc)) from exc

            self._model = model
            if self._settings.asr_batch_size > 0:
                self._batched = self._build_batched(model)

            logger.info(
                "whisper_model_loaded",
                model=self._settings.asr_local_model,
                device=device,
                compute_type=self._settings.asr_local_compute_type,
                batched=self._batched is not None,
            )
            return model

    def _build_batched(self, model: Any) -> Any | None:
        """Wrap the model for batched decoding, where the version supports it.

        `BatchedInferencePipeline` arrived in faster-whisper 1.1. Returning None
        when it is absent degrades to the sequential path rather than failing
        the job over a throughput optimisation.
        """
        try:
            from faster_whisper import BatchedInferencePipeline
        except ImportError:
            logger.warning("whisper_batching_unavailable", reason="BatchedInferencePipeline")
            return None
        try:
            return BatchedInferencePipeline(model=model)
        except Exception as exc:
            logger.warning("whisper_batching_failed", error_type=type(exc).__name__)
            return None

    def _load_failure_message(self, exc: Exception) -> str:
        model = self._settings.asr_local_model
        hint = (
            "Download it first with: python scripts/download_model.py --whisper "
            f"--whisper-model {model}"
            if not self._settings.asr_allow_download
            else "Verify the model name and that the machine can reach the model host."
        )
        memory = APPROXIMATE_MEMORY_MB.get(model.split(".")[0])
        memory_note = f" Model '{model}' needs roughly {memory} MB of RAM." if memory else ""
        return (
            f"Could not load the local Whisper model '{model}' on device "
            f"'{self.resolved_device}': {type(exc).__name__}. {hint}{memory_note}"
        )

    # ------------------------------------------------------------------ #
    # Transcription
    # ------------------------------------------------------------------ #

    def transcribe(self, path: Path, *, language: str | None = None) -> TranscriptionResult:
        if not self.is_available:
            raise TranscriptionError(self.unavailable_reason())

        model = self._load_model()
        # An explicit argument beats configuration; configuration beats
        # detection. Detection is the default because a mixed-language corpus
        # is the expected case.
        effective_language = language or self._settings.asr_language

        timeout = self._settings.asr_timeout_seconds
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self._decode, model, path, effective_language)
            try:
                segments, info = future.result(timeout=timeout)
            except concurrent.futures.TimeoutError as exc:
                # The decode thread cannot be cancelled; see the module
                # docstring. We stop waiting, the job fails cleanly and can be
                # retried, and the thread finishes in the background.
                logger.warning("whisper_timeout", timeout_seconds=timeout)
                raise TranscriptionError(
                    f"Transcription exceeded the {timeout}s limit and was abandoned. "
                    "Use a smaller model, enable GPU, or split the recording."
                ) from exc
            except TranscriptionError:
                raise
            except Exception as exc:
                raise TranscriptionError(
                    f"Local transcription failed: {type(exc).__name__}"
                ) from exc
            finally:
                # Do not block shutdown on a decode we have given up on.
                pool.shutdown(wait=False, cancel_futures=True)

        duration = float(getattr(info, "duration", 0.0) or 0.0)
        if duration > self._settings.asr_max_duration_seconds:
            # Belt and braces: callers probe duration first, but a container
            # can under-report and the decoder is the authority.
            raise TranscriptionError(
                f"Audio duration ({duration:.0f}s) exceeds the configured maximum "
                f"of {self._settings.asr_max_duration_seconds}s."
            )

        detected = str(getattr(info, "language", None) or effective_language or "unknown")
        return TranscriptionResult(
            segments=segments,
            language=detected,
            duration_seconds=duration,
            provider=self.name,
            model=self._settings.asr_local_model,
            metadata={
                "on_device": True,
                "device": self.resolved_device,
                "compute_type": self._settings.asr_local_compute_type,
                "model_revision": self._settings.asr_local_model_revision,
                "language_probability": float(getattr(info, "language_probability", 0.0) or 0.0),
                "language_was_overridden": effective_language is not None,
                "batched": self._batched is not None,
            },
        )

    def _decode(
        self, model: Any, path: Path, language: str | None
    ) -> tuple[tuple[TranscriptSegment, ...], Any]:
        """Run the decode. Executed on a worker thread so the wait is bounded."""
        engine = self._batched or model
        kwargs: dict[str, Any] = {
            "language": language,
            "vad_filter": True,
            "beam_size": 5,
        }
        if self._batched is not None:
            kwargs["batch_size"] = self._settings.asr_batch_size

        segments_iter, info = engine.transcribe(str(path), **kwargs)
        segments = tuple(
            TranscriptSegment(
                text=str(segment.text).strip(),
                start_seconds=float(segment.start),
                end_seconds=float(segment.end),
                # avg_logprob is a log probability, not a 0-1 confidence;
                # exposed as-is rather than rescaled into a fake confidence.
                confidence=getattr(segment, "avg_logprob", None),
            )
            for segment in segments_iter
            if str(segment.text).strip()
        )
        return segments, info
