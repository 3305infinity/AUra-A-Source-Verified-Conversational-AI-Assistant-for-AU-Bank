"""Embedding provider interface.

Phase 0 SEC-13 found Cook_GPT defaulting to 384 dimensions while its deployment
config said 768 — a drift that only surfaces as a confusing rejected upsert.
Two rules here prevent the whole class of problem:

* **No silent reshaping.** `_validate_output` raises on any wrong-length vector.
  Nothing is truncated or zero-padded to fit. A dimension mismatch is a loud
  failure at the point of generation, not a corrupted row discovered later.
* **Query and document paths are separate.** `embed_documents` and
  `embed_query` are distinct methods. Phase 0 found Cook_GPT hard-coding
  `task_type="retrieval_document"` for *both*, which measurably degrades
  retrieval. BGE-M3 is symmetric and needs no instruction prefix, but the seam
  exists so an asymmetric model can be swapped in without touching call sites.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class EmbeddingError(Exception):
    """Embedding generation failed."""


class ModelLoadError(EmbeddingError):
    """The model could not be loaded. Message names the remedy."""


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vectors: tuple[tuple[float, ...], ...]
    model_name: str
    model_revision: str | None
    dimension: int
    normalized: bool

    def __len__(self) -> int:
        return len(self.vectors)


class EmbeddingProvider(ABC):
    """Interface for dense text embedding."""

    name: str = "base"

    def __init__(
        self,
        *,
        model_name: str,
        dimension: int,
        model_revision: str | None = None,
        normalize: bool = True,
        max_input_chars: int = 8192,
    ) -> None:
        self._model_name = model_name
        self._dimension = dimension
        self._model_revision = model_revision
        self._normalize = normalize
        self._max_input_chars = max_input_chars

    # -- properties -------------------------------------------------------

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def model_revision(self) -> str | None:
        return self._model_revision

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def normalized(self) -> bool:
        return self._normalize

    # -- abstract ---------------------------------------------------------

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        """Embed texts for storage and later retrieval."""

    @abstractmethod
    def embed_query(self, text: str) -> EmbeddingResult:
        """Embed a search query.

        Separate from `embed_documents` so an asymmetric model can apply a
        different instruction prefix without changing callers.
        """

    @abstractmethod
    def is_ready(self) -> bool:
        """Whether the model is loaded and usable without further work."""

    # -- shared helpers ---------------------------------------------------

    def _validate_inputs(self, texts: list[str]) -> list[str]:
        """Validate and bound inputs before they reach the model."""
        if not isinstance(texts, list):
            raise EmbeddingError("texts must be a list of strings")
        if not texts:
            raise EmbeddingError("texts must not be empty")

        cleaned: list[str] = []
        for index, text in enumerate(texts):
            if not isinstance(text, str):
                raise EmbeddingError(f"texts[{index}] is not a string")
            stripped = text.strip()
            if not stripped:
                raise EmbeddingError(f"texts[{index}] is empty")
            # Truncation here is explicit and bounded; unlike dimension
            # truncation it does not corrupt the vector space, it only limits
            # how much of an over-long chunk is represented.
            cleaned.append(stripped[: self._max_input_chars])
        return cleaned

    def _validate_output(self, vectors: list[list[float]], expected_count: int) -> None:
        """Reject any output that does not match the declared contract."""
        if len(vectors) != expected_count:
            raise EmbeddingError(f"expected {expected_count} vectors, got {len(vectors)}")
        for index, vector in enumerate(vectors):
            if len(vector) != self._dimension:
                # Never pad or truncate — that is the SEC-13 failure mode.
                raise EmbeddingError(
                    f"vector {index} has dimension {len(vector)}, expected "
                    f"{self._dimension}. The model does not match the configured "
                    "dimension; this is not corrected automatically because doing "
                    "so would silently corrupt the vector space."
                )
