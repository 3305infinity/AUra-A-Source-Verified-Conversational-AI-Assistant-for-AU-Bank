"""Embedding provider tests.

What these prove: dimension enforcement, input validation, determinism of the
fake provider, and that no silent reshaping occurs.

What these do NOT prove: that BGE-M3 itself produces good vectors. The
`embeddings-local` extra was not installed and the model was not downloaded, so
the real adapter's happy path is untested. The 1024 claim rests on the published
model card plus `_validate_output`, which would raise if the model ever returned
something else. The real-model test below is explicitly gated and skipped.
"""

from __future__ import annotations

import math

import pytest

from app.core.config import BGE_M3_DIMENSION, Environment, Settings
from app.services.embeddings.base import EmbeddingError, EmbeddingProvider
from app.services.embeddings.factory import build_embedding_provider
from app.services.embeddings.fake import FakeEmbeddingProvider


class TestFakeProviderDimensions:
    def test_produces_1024_dimensional_vectors(self):
        result = FakeEmbeddingProvider().embed_documents(["hello world"])
        assert result.dimension == 1024
        assert len(result.vectors[0]) == 1024

    def test_dimension_matches_schema_constant(self):
        assert FakeEmbeddingProvider().dimension == BGE_M3_DIMENSION

    def test_batch_returns_one_vector_per_input(self):
        result = FakeEmbeddingProvider().embed_documents(["a", "b", "c"])
        assert len(result.vectors) == 3
        assert all(len(v) == 1024 for v in result.vectors)

    def test_query_embedding_has_same_dimension(self):
        assert len(FakeEmbeddingProvider().embed_query("q").vectors[0]) == 1024


class TestDeterminism:
    def test_same_text_yields_same_vector(self):
        provider = FakeEmbeddingProvider()
        first = provider.embed_documents(["identical text"]).vectors[0]
        second = provider.embed_documents(["identical text"]).vectors[0]
        assert first == second

    def test_different_text_yields_different_vectors(self):
        provider = FakeEmbeddingProvider()
        a = provider.embed_documents(["text one"]).vectors[0]
        b = provider.embed_documents(["text two"]).vectors[0]
        assert a != b

    def test_fresh_instances_agree(self):
        assert (
            FakeEmbeddingProvider().embed_documents(["x"]).vectors[0]
            == FakeEmbeddingProvider().embed_documents(["x"]).vectors[0]
        )


class TestNormalisation:
    def test_normalised_vectors_are_unit_length(self):
        vector = FakeEmbeddingProvider(normalize=True).embed_documents(["t"]).vectors[0]
        norm = math.sqrt(sum(v * v for v in vector))
        assert norm == pytest.approx(1.0, abs=1e-9)

    def test_unnormalised_vectors_are_not_unit_length(self):
        vector = FakeEmbeddingProvider(normalize=False).embed_documents(["t"]).vectors[0]
        norm = math.sqrt(sum(v * v for v in vector))
        assert norm != pytest.approx(1.0, abs=1e-6)

    def test_normalisation_flag_is_reported(self):
        assert FakeEmbeddingProvider(normalize=True).embed_documents(["t"]).normalized
        assert not FakeEmbeddingProvider(normalize=False).embed_documents(["t"]).normalized


class TestInputValidation:
    def test_empty_list_rejected(self):
        with pytest.raises(EmbeddingError, match="must not be empty"):
            FakeEmbeddingProvider().embed_documents([])

    def test_empty_string_rejected(self):
        with pytest.raises(EmbeddingError, match="is empty"):
            FakeEmbeddingProvider().embed_documents(["valid", ""])

    def test_whitespace_only_rejected(self):
        with pytest.raises(EmbeddingError, match="is empty"):
            FakeEmbeddingProvider().embed_documents(["   "])

    def test_non_string_rejected(self):
        with pytest.raises(EmbeddingError, match="not a string"):
            FakeEmbeddingProvider().embed_documents(["ok", 123])  # type: ignore[list-item]

    def test_non_list_rejected(self):
        with pytest.raises(EmbeddingError, match="must be a list"):
            FakeEmbeddingProvider().embed_documents("not a list")  # type: ignore[arg-type]

    def test_overlong_input_is_truncated_not_rejected(self):
        provider = FakeEmbeddingProvider(max_input_chars=100)
        result = provider.embed_documents(["x" * 5000])
        assert len(result.vectors[0]) == 1024


class TestNoSilentReshaping:
    """SEC-13: a dimension mismatch must raise, never be padded or truncated."""

    def test_wrong_dimension_output_raises(self):
        class BrokenProvider(EmbeddingProvider):
            name = "broken"

            def is_ready(self) -> bool:
                return True

            def embed_documents(self, texts):  # type: ignore[no-untyped-def]
                vectors = [[0.1] * 768 for _ in texts]  # wrong size on purpose
                self._validate_output(vectors, len(texts))
                raise AssertionError("unreachable")

            def embed_query(self, text):  # type: ignore[no-untyped-def]
                return self.embed_documents([text])

        provider = BrokenProvider(model_name="broken", dimension=1024)
        with pytest.raises(EmbeddingError, match="dimension 768, expected 1024"):
            provider.embed_documents(["text"])

    def test_wrong_count_output_raises(self):
        provider = FakeEmbeddingProvider()
        with pytest.raises(EmbeddingError, match="expected 3 vectors"):
            provider._validate_output([[0.0] * 1024], 3)


class TestFactory:
    def test_fake_provider_selected(self, tmp_path):
        settings = Settings(
            env=Environment.test,
            embedding_provider="fake",
            storage_root=tmp_path / "s",
        )
        provider = build_embedding_provider(settings)
        assert provider.name == "fake"
        assert provider.dimension == 1024

    def test_bge_m3_is_constructed_without_loading_the_model(self, tmp_path):
        """Construction must be cheap; loading is lazy."""
        settings = Settings(
            env=Environment.test,
            embedding_provider="bge_m3",
            storage_root=tmp_path / "s",
        )
        provider = build_embedding_provider(settings)
        assert provider.name == "bge_m3"
        assert provider.dimension == 1024
        assert provider.is_ready() is False  # not loaded yet

    def test_bge_m3_reports_clear_error_when_package_missing(self, tmp_path):
        import importlib.util

        if importlib.util.find_spec("sentence_transformers") is not None:
            pytest.skip("embeddings-local extra is installed")

        from app.services.embeddings.base import ModelLoadError

        settings = Settings(
            env=Environment.test,
            embedding_provider="bge_m3",
            storage_root=tmp_path / "s",
        )
        provider = build_embedding_provider(settings)
        with pytest.raises(ModelLoadError, match="embeddings-local"):
            provider.embed_documents(["text"])

    def test_unknown_provider_rejected(self, tmp_path):
        settings = Settings(env=Environment.test, storage_root=tmp_path / "s")
        object.__setattr__(settings, "embedding_provider", "nonexistent")
        with pytest.raises(ValueError, match="Unknown embedding provider"):
            build_embedding_provider(settings)


# Real-model verification lives in tests/integration/test_bge_m3_real.py as of
# Phase 2. The weights are downloaded, loaded and run there — model loading,
# revision pinning, output shape, normalisation, determinism, English, Hindi,
# Hinglish, cross-lingual alignment, banking terminology, numeric fee passages
# and pgvector persistence. The unconditional `skipif(True)` that used to stand
# here was honest for Phase 1, when the model had never been loaded; keeping it
# now would under-report what is actually verified.
