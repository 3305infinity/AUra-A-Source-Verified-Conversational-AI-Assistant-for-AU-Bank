"""Deterministic fake embedding provider — TEST AND LOCAL DEVELOPMENT ONLY.

Produces 1024-dimensional vectors derived from a hash of the input text. They
are deterministic and dimensionally valid, so the full persistence path
(generate → validate → store in `vector(1024)` → read back) can be exercised
with no model, no GPU and no download.

They are **not** semantic. Similar sentences do not get similar vectors.
Anything that depends on meaning — retrieval quality, ranking, reranking — is
untestable with this provider and must wait for the real model.

Guarded: `Settings._validate_production_safety` refuses to start the
application when `embedding_provider="fake"` and `AURA_ENV=production`.
"""

from __future__ import annotations

import hashlib
import math
import struct

from app.services.embeddings.base import EmbeddingProvider, EmbeddingResult


class FakeEmbeddingProvider(EmbeddingProvider):
    """Hash-based deterministic embeddings."""

    name = "fake"

    def __init__(
        self,
        *,
        dimension: int = 1024,
        model_name: str = "fake-deterministic-v1",
        normalize: bool = True,
        max_input_chars: int = 8192,
    ) -> None:
        super().__init__(
            model_name=model_name,
            dimension=dimension,
            model_revision="fake-v1",
            normalize=normalize,
            max_input_chars=max_input_chars,
        )

    def is_ready(self) -> bool:
        return True

    def _vector_for(self, text: str) -> list[float]:
        """Expand a SHA-512 digest chain into `dimension` floats.

        Each 8-byte slice becomes one float in [-1, 1). The digest is re-hashed
        with a counter until enough bytes exist, so the output is deterministic
        and uniformly distributed for any dimension.
        """
        values: list[float] = []
        counter = 0
        while len(values) < self._dimension:
            digest = hashlib.sha512(text.encode("utf-8") + counter.to_bytes(4, "big")).digest()
            for offset in range(0, len(digest), 8):
                if len(values) >= self._dimension:
                    break
                (raw,) = struct.unpack(">Q", digest[offset : offset + 8])
                values.append((raw / float(1 << 63)) - 1.0)
            counter += 1

        if self._normalize:
            norm = math.sqrt(sum(value * value for value in values))
            if norm > 0:
                values = [value / norm for value in values]
        return values

    def _encode(self, texts: list[str]) -> EmbeddingResult:
        vectors = [self._vector_for(text) for text in texts]
        # Run the same output validation as a real provider, so the fake cannot
        # mask a dimension bug in the surrounding code.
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
        return self._encode(self._validate_inputs([text]))
