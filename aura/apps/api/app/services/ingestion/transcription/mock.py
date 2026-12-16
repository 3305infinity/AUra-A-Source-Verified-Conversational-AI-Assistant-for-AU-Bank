"""Deterministic mock transcription provider — TEST USE ONLY.

This exists so the audio/video ingestion path can be exercised end to end
without a model, a GPU or a network call.

It is honest about being a fixture:

* `name` is `"mock"` and appears in every result's `provider` field, so a
  transcript produced here is identifiable as fabricated wherever it surfaces.
* Output is derived from the file's SHA-256, not from its audio. It is
  deterministic and meaningless.
* `Settings._validate_production_safety` refuses to start the application when
  `asr_provider="mock"` and `AURA_ENV=production`.

**Do not** read a mock transcript as evidence that transcription works. Phase 1
claims an interface and a local adapter; it does not claim a verified hosted
integration.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.services.ingestion.transcription.base import (
    TranscriptionError,
    TranscriptionProvider,
    TranscriptionResult,
    TranscriptSegment,
)

# Fixed sentence pool. Synthetic, non-banking, obviously placeholder content —
# so a mock transcript that leaks into a UI is recognisable at a glance.
_SENTENCES = (
    "This is synthetic transcript content produced by the AUra mock provider.",
    "No real audio was processed to generate this text.",
    "The mock provider is deterministic and derives its output from a file hash.",
    "Enable an approved transcription provider to obtain real transcripts.",
    "This placeholder exists so that ingestion tests can run without a model.",
)

_SEGMENT_SECONDS = 5.0


class MockTranscriptionProvider(TranscriptionProvider):
    name = "mock"
    requires_network = False
    is_approved = True  # transmits nothing; fabricates locally

    def __init__(self, segment_count: int = 3) -> None:
        self._segment_count = max(1, segment_count)

    @property
    def is_available(self) -> bool:
        return True

    def unavailable_reason(self) -> str:
        return ""

    def transcribe(self, path: Path, *, language: str | None = None) -> TranscriptionResult:
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise TranscriptionError(
                f"Mock provider could not read the file: {type(exc).__name__}"
            ) from exc

        # Deterministic selection: same file, same transcript, every run.
        seed = int(digest[:8], 16)
        segments: list[TranscriptSegment] = []
        for index in range(self._segment_count):
            sentence = _SENTENCES[(seed + index) % len(_SENTENCES)]
            segments.append(
                TranscriptSegment(
                    text=sentence,
                    start_seconds=index * _SEGMENT_SECONDS,
                    end_seconds=(index + 1) * _SEGMENT_SECONDS,
                    confidence=1.0,
                )
            )

        return TranscriptionResult(
            segments=tuple(segments),
            language=language or "en",
            duration_seconds=self._segment_count * _SEGMENT_SECONDS,
            provider=self.name,
            model="mock-deterministic-v1",
            metadata={
                "synthetic": True,
                "warning": "Fabricated transcript. Not derived from audio.",
                "source_sha256_prefix": digest[:16],
            },
        )
