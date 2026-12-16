"""BGE-M3 embedding provider.

Model: `BAAI/bge-m3`, dense output, **1024 dimensions**.

Why BGE-M3 for AUra: it is natively multilingual, trained on 100+ languages
including Hindi, and handles code-switched input — which matters because
Hinglish queries ("FD ka interest rate kya hai?") are a stated requirement.
It is also symmetric, so a query and a passage embed through the same path with
no instruction prefix, which removes the asymmetric-prefix mistake Phase 0 found
in Cook_GPT's Gemini configuration.

Normalisation policy: vectors are L2-normalised by default
(`AURA_EMBEDDING_NORMALIZE=true`). With unit-length vectors, cosine similarity
and inner product induce the same ranking, so the choice of pgvector operator
cannot silently disagree with the model. Phase 3 should index with `vector_ip_ops`
or `vector_cosine_ops` consistent with this flag. The flag is recorded per-row in
`embeddings.normalized` so a later change is detectable rather than ambiguous.

**Measured in Phase 2:** BGE-M3's dense head normalises internally, so its
output is unit-length *even with `normalize=False`*. The flag is therefore a
no-op for this specific model — confirmed by
`test_bge_m3_output_is_already_unit_length_without_the_flag`. It is still
recorded per row, because it describes what AUra asked for and stays meaningful
if a model without that property is swapped in later.

Loading is lazy and explicit about failure. Nothing is downloaded at import or
at application startup unless `AURA_EMBEDDING_ALLOW_DOWNLOAD=true`.

Revision pinning
----------------
The revision is both *requested* and *verified*. Requesting it is not enough:
if the weights were already in the cache under a different revision,
`SentenceTransformer` loads what it finds. `_verify_revision` re-resolves the
commit hash from the local cache and refuses to continue on a mismatch —
vectors from two revisions are not comparable, and nothing downstream would
detect the drift because the dimension stays 1024 either way.

Memory
------
`encode` is called over bounded slices rather than on the whole list, so peak
memory is a function of `batch_size`, not of how many chunks a document
produced. A 2 000-chunk PDF would otherwise build one enormous activation
tensor.

**Verification status (Phase 2):** the model has been loaded and run. See
`tests/integration/test_bge_m3_real.py`, which is skipped — never silently
passed — when the weights are absent.
"""

from __future__ import annotations

import os
from typing import Any

from app.core.logging import get_logger
from app.services.embeddings.base import (
    EmbeddingError,
    EmbeddingProvider,
    EmbeddingResult,
    ModelLoadError,
)

logger = get_logger(__name__)

BGE_M3_MODEL_NAME = "BAAI/bge-m3"
BGE_M3_DIMENSION = 1024


class BGEM3EmbeddingProvider(EmbeddingProvider):
    name = "bge_m3"

    def __init__(
        self,
        *,
        model_name: str = BGE_M3_MODEL_NAME,
        model_revision: str | None = None,
        dimension: int = BGE_M3_DIMENSION,
        device: str = "cpu",
        batch_size: int = 16,
        normalize: bool = True,
        max_input_chars: int = 8192,
        allow_download: bool = False,
        verify_revision: bool = True,
    ) -> None:
        super().__init__(
            model_name=model_name,
            dimension=dimension,
            model_revision=model_revision,
            normalize=normalize,
            max_input_chars=max_input_chars,
        )
        self._device = device
        self._batch_size = batch_size
        self._allow_download = allow_download
        self._verify_revision = verify_revision
        self._model: Any | None = None
        self._resolved_revision: str | None = None

    @property
    def resolved_revision(self) -> str | None:
        """The revision actually loaded, once the model has been loaded."""
        return self._resolved_revision

    # ------------------------------------------------------------------ #
    # Model loading
    # ------------------------------------------------------------------ #

    def is_ready(self) -> bool:
        return self._model is not None

    def _resolve_device(self) -> str:
        """Resolve `auto`, falling back to CPU when no accelerator is present."""
        if self._device != "auto":
            return self._device
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
            if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                return "mps"
        except ImportError:
            pass
        return "cpu"

    def _load(self) -> Any:
        """Load the model once, lazily.

        No automatic model substitution: if the configured model cannot be
        loaded, this raises. Quietly falling back to a different model would
        produce vectors incomparable with everything already stored.
        """
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise ModelLoadError(
                "sentence-transformers is not installed. Install the "
                "'embeddings-local' extra: pip install -e '.[embeddings-local]'. "
                "For tests and local development set AURA_EMBEDDING_PROVIDER=fake."
            ) from exc

        if not self._allow_download:
            # Offline mode: the model must already be in the local HF cache.
            # Prevents a multi-GB download being triggered by a request.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

        device = self._resolve_device()
        try:
            model = SentenceTransformer(
                self._model_name,
                device=device,
                revision=self._model_revision,
            )
        except Exception as exc:
            raise ModelLoadError(
                f"Could not load embedding model '{self._model_name}' "
                f"(revision {self._model_revision or 'default'}) on device "
                f"'{device}': {type(exc).__name__}. "
                + (
                    "Downloads are disabled; ensure the model is present in the "
                    "local Hugging Face cache, or set "
                    "AURA_EMBEDDING_ALLOW_DOWNLOAD=true."
                    if not self._allow_download
                    else "Check the model name, revision and network access."
                )
            ) from exc

        # Verify the model actually produces the dimension we promised the
        # database. Catching it here is far better than at insert time.
        reported = model.get_sentence_embedding_dimension()
        if reported != self._dimension:
            raise ModelLoadError(
                f"Model '{self._model_name}' produces {reported}-dimensional "
                f"vectors but {self._dimension} was configured. Refusing to "
                "continue: the schema stores vector(1024) and mismatched "
                "vectors cannot be stored or compared."
            )

        self._verify_loaded_revision()

        self._model = model
        logger.info(
            "embedding_model_loaded",
            model=self._model_name,
            requested_revision=self._model_revision,
            resolved_revision=self._resolved_revision,
            device=device,
            dimension=self._dimension,
        )
        return model

    def _verify_loaded_revision(self) -> None:
        """Confirm the cache really holds the revision we asked for.

        Requesting a revision is not the same as getting one. If the weights
        were already cached under a different commit, `SentenceTransformer`
        loads what is there without complaint — and vectors from two revisions
        are silently incomparable, because the dimension is 1024 either way.

        A failure to *determine* the revision is logged but not fatal: the
        model is loaded and working, and refusing to serve because a cache
        lookup is unavailable would be a worse trade than recording that the
        revision is unconfirmed.
        """
        if not self._model_revision:
            return

        try:
            from huggingface_hub import try_to_load_from_cache
        except ImportError:  # pragma: no cover - huggingface_hub ships with ST
            logger.warning("revision_check_skipped", reason="huggingface_hub_missing")
            return

        try:
            cached = try_to_load_from_cache(
                repo_id=self._model_name,
                filename="config.json",
                revision=self._model_revision,
            )
        except Exception as exc:  # pragma: no cover - cache layout dependent
            logger.warning("revision_check_failed", error_type=type(exc).__name__)
            return

        if not isinstance(cached, str):
            raise ModelLoadError(
                f"Revision '{self._model_revision}' of '{self._model_name}' is "
                "not present in the local Hugging Face cache. Refusing to use "
                "whatever revision happens to be cached instead: vectors from "
                "different revisions are not comparable, and the dimension "
                "check would not catch the difference. Run "
                "`python scripts/download_model.py` to fetch the pinned revision."
            )

        self._resolved_revision = self._model_revision

    # ------------------------------------------------------------------ #
    # Embedding
    # ------------------------------------------------------------------ #

    def _encode(self, texts: list[str]) -> EmbeddingResult:
        model = self._load()
        vectors: list[list[float]] = []

        # Encode in bounded slices so peak memory depends on `batch_size`, not
        # on how many chunks the document produced. `encode` would otherwise
        # hold activations for the entire list at once.
        for start in range(0, len(texts), self._batch_size):
            window = texts[start : start + self._batch_size]
            try:
                raw = model.encode(
                    window,
                    batch_size=self._batch_size,
                    normalize_embeddings=self._normalize,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                )
            except Exception as exc:
                raise EmbeddingError(f"Embedding generation failed: {type(exc).__name__}") from exc
            vectors.extend([float(value) for value in row] for row in raw)

        self._validate_output(vectors, len(texts))

        return EmbeddingResult(
            vectors=tuple(tuple(vector) for vector in vectors),
            model_name=self._model_name,
            model_revision=self._model_revision,
            dimension=self._dimension,
            normalized=self._normalize,
        )

    def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        return self._encode(self._validate_inputs(texts))

    def embed_query(self, text: str) -> EmbeddingResult:
        """Embed a query.

        BGE-M3 is symmetric — no instruction prefix is applied, and none should
        be added without re-embedding the corpus to match.
        """
        return self._encode(self._validate_inputs([text]))
