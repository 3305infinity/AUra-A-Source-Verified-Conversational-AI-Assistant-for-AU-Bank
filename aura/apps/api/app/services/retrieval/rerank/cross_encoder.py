"""Cross-encoder reranking via sentence-transformers.

Default model: `BAAI/bge-reranker-v2-m3` — the reranker trained alongside
BGE-M3, multilingual for the same reason, so a Hindi or Hinglish query is
scored by a model that has seen Hindi rather than one that treats it as noise.

Loading follows the embedding provider's rules exactly, because the failure
modes are identical:

* **Lazy.** Nothing loads at import or at application startup. The first
  `rerank` call pays for it.
* **No download unless asked.** With `allow_download=False` the Hugging Face
  libraries are put in offline mode before the model is constructed, so a
  missing model fails fast with a message naming the download command instead
  of silently pulling gigabytes inside a request.
* **No substitution.** A model that will not load raises. Quietly scoring with
  some other model would produce numbers that look like relevance and are not
  comparable to anything.

Scores are raw logits, not probabilities, and are **not** normalised into
[0, 1]. A sigmoid would make them look like confidences, and a cross-encoder
logit is not a confidence — it is only meaningful as an ordering within one
query. Reporting the raw value keeps that honest.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any

from app.core.logging import get_logger
from app.services.retrieval.rerank.base import (
    RerankedItem,
    Reranker,
    RerankerUnavailableError,
    RerankOutcome,
)

logger = get_logger(__name__)


class CrossEncoderReranker(Reranker):
    """Local cross-encoder scoring. CPU by default."""

    name = "cross_encoder"

    def __init__(
        self,
        *,
        model_name: str,
        model_revision: str | None = None,
        device: str = "cpu",
        batch_size: int = 8,
        max_length: int = 512,
        allow_download: bool = False,
    ) -> None:
        self._model_name = model_name
        self._model_revision = model_revision
        self._device = device
        self._batch_size = batch_size
        self._max_length = max_length
        self._allow_download = allow_download
        self._model: Any | None = None

    @property
    def model_name(self) -> str:
        return self._model_name

    def is_ready(self) -> bool:
        """True only if the model is already loaded.

        Deliberately does not attempt a load: a readiness probe that pulls a
        2 GB model is a readiness probe that times out.
        """
        return self._model is not None

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #

    def _load(self) -> Any:
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise RerankerUnavailableError(
                "sentence-transformers is not installed. Install the "
                "'embeddings-local' extra to enable reranking."
            ) from exc

        if not self._allow_download:
            # Set before construction; the libraries read these at call time.
            # Without this a missing model silently starts a multi-gigabyte
            # download inside whatever request triggered the first rerank.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

        try:
            model = CrossEncoder(
                self._model_name,
                device=self._device,
                max_length=self._max_length,
                revision=self._model_revision,
            )
        except Exception as exc:
            raise RerankerUnavailableError(
                f"Could not load reranker '{self._model_name}' on device "
                f"'{self._device}': {type(exc).__name__}: {exc}. "
                "If the weights are absent, download them explicitly with "
                "`python scripts/download_model.py --reranker`, or set "
                "AURA_RERANKER_PROVIDER=disabled to run without reranking."
            ) from exc

        self._model = model
        logger.info(
            "reranker_loaded",
            model=self._model_name,
            device=self._device,
            revision=self._model_revision,
        )
        return model

    # ------------------------------------------------------------------ #
    # Scoring
    # ------------------------------------------------------------------ #

    async def rerank(
        self, query: str, passages: list[tuple[uuid.UUID, str]], *, limit: int | None = None
    ) -> RerankOutcome:
        if not passages:
            return RerankOutcome(
                items=(),
                applied=False,
                provider=self.name,
                model_name=self._model_name,
                reason="Nothing to rerank.",
            )

        model = await asyncio.to_thread(self._load)
        pairs = [[query, text] for _, text in passages]

        def _score() -> list[float]:
            raw = model.predict(
                pairs,
                batch_size=self._batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
            return [float(value) for value in raw]

        scores = await asyncio.to_thread(_score)

        if len(scores) != len(passages):
            raise RerankerUnavailableError(
                f"Reranker returned {len(scores)} scores for {len(passages)} passages."
            )

        order = sorted(
            zip(passages, scores, strict=True),
            # Descending score; chunk id breaks exact ties so repeated runs
            # cannot diverge.
            key=lambda pair: (-pair[1], pair[0][0].bytes),
        )
        items = tuple(
            RerankedItem(chunk_id=chunk_id, score=score, rank=position)
            for position, ((chunk_id, _text), score) in enumerate(order, start=1)
        )

        logger.info("rerank_completed", scored=len(items), model=self._model_name)
        return RerankOutcome(
            items=items[:limit] if limit is not None else items,
            applied=True,
            provider=self.name,
            model_name=self._model_name,
        )
