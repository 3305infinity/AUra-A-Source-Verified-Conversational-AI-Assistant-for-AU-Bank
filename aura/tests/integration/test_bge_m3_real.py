"""Real BGE-M3 inference tests (Phase 2 Step 3).

These load the actual pinned weights and run actual inference. They are
**skipped, never passed**, when `sentence-transformers` is absent or the pinned
revision is not in the local cache.

Nothing here is mocked. The fake provider's results appear nowhere in this file,
and no assertion in it would pass against the fake provider — the semantic
checks below depend on the model genuinely understanding the text, which is the
whole point of Step 3's "verified, not merely mocked".

The model is session-scoped: loading it takes tens of seconds and roughly 2 GB
of RAM, so loading it per test would make the file unusable.
"""

from __future__ import annotations

import math
import os
import uuid

import pytest

from app.core.config import BGE_M3_DIMENSION
from app.db.models import Chunk, Document, Embedding, ProcessingStatus
from app.repositories.users import UserRepository
from app.services.embeddings.base import EmbeddingError
from tests.conftest import TEST_ISSUER, requires_db

MODEL_NAME = "BAAI/bge-m3"
PINNED_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"

# Windows caches without symlinks unless the process is elevated.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _weights_available() -> tuple[bool, str]:
    """Is the pinned revision usable right now?"""
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return False, (
            "sentence-transformers is not installed " "(pip install -e '.[embeddings-local]')"
        )

    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:  # pragma: no cover
        return False, "huggingface_hub is not installed"

    cached = try_to_load_from_cache(
        repo_id=MODEL_NAME, filename="config.json", revision=PINNED_REVISION
    )
    if not isinstance(cached, str):
        return False, (
            f"{MODEL_NAME}@{PINNED_REVISION[:8]} is not in the local HF cache. "
            "Run `python scripts/download_model.py` (~2.2 GB). Real BGE-M3 "
            "inference is NOT verified without it."
        )
    return True, ""


WEIGHTS_AVAILABLE, SKIP_REASON = _weights_available()

requires_real_model = pytest.mark.skipif(not WEIGHTS_AVAILABLE, reason=SKIP_REASON)

pytestmark = [pytest.mark.real_embeddings, requires_real_model]


@pytest.fixture(scope="session")
def real_provider():
    """The real model, loaded once per session."""
    from app.services.embeddings.bge_m3 import BGEM3EmbeddingProvider

    return BGEM3EmbeddingProvider(
        model_name=MODEL_NAME,
        model_revision=PINNED_REVISION,
        dimension=BGE_M3_DIMENSION,
        device="cpu",
        batch_size=4,
        normalize=True,
        # Already cached; this must not reach the network.
        allow_download=False,
    )


def _cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _l2(vector) -> float:
    return math.sqrt(sum(value * value for value in vector))


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #


class TestModelLoading:
    def test_model_loads_without_network_access(self, real_provider):
        assert real_provider.is_ready() is False
        real_provider.embed_documents(["warm up the model"])
        assert real_provider.is_ready() is True

    def test_loaded_revision_matches_the_pin(self, real_provider):
        """Requesting a revision is not the same as getting one."""
        real_provider.embed_documents(["revision check"])
        assert real_provider.resolved_revision == PINNED_REVISION

    def test_identity_is_reported_for_persistence(self, real_provider):
        result = real_provider.embed_documents(["identity check"])
        assert result.model_name == MODEL_NAME
        assert result.model_revision == PINNED_REVISION
        assert result.dimension == BGE_M3_DIMENSION
        assert result.normalized is True

    def test_uncached_revision_is_refused(self):
        """Rather than silently using whatever revision is cached."""
        from app.services.embeddings.base import ModelLoadError
        from app.services.embeddings.bge_m3 import BGEM3EmbeddingProvider

        provider = BGEM3EmbeddingProvider(
            model_name=MODEL_NAME,
            model_revision="0" * 40,
            dimension=BGE_M3_DIMENSION,
            device="cpu",
            allow_download=False,
        )
        with pytest.raises(ModelLoadError):
            provider.embed_documents(["this must not load"])


# --------------------------------------------------------------------------- #
# Output shape and normalisation
# --------------------------------------------------------------------------- #


class TestOutputShape:
    def test_dimension_is_1024(self, real_provider):
        """The claim the whole schema rests on, measured rather than assumed."""
        result = real_provider.embed_documents(["AU Bank savings account"])
        assert result.dimension == BGE_M3_DIMENSION == 1024
        assert len(result.vectors) == 1
        assert len(result.vectors[0]) == 1024

    def test_vectors_are_unit_length(self, real_provider):
        """Normalisation must be real: cosine and inner product only agree if it is."""
        result = real_provider.embed_documents(
            ["first passage about fees", "second passage about interest"]
        )
        for vector in result.vectors:
            assert _l2(vector) == pytest.approx(1.0, abs=1e-5)

    def test_bge_m3_output_is_already_unit_length_without_the_flag(self):
        """MEASURED BEHAVIOUR: the normalise flag is a no-op for this model.

        BGE-M3's dense head normalises internally, so `normalize_embeddings
        =False` still yields unit vectors. Verified here rather than assumed,
        because it has a direct consequence for Phase 3: cosine distance and
        inner product induce the same ranking for BGE-M3 **regardless of how
        AURA_EMBEDDING_NORMALIZE is set**, so the operator choice cannot
        silently disagree with the flag.

        `embeddings.normalized` is still recorded per row. It describes what
        AUra requested, which stays meaningful if a model without this property
        is ever swapped in.
        """
        from app.services.embeddings.bge_m3 import BGEM3EmbeddingProvider

        provider = BGEM3EmbeddingProvider(
            model_name=MODEL_NAME,
            model_revision=PINNED_REVISION,
            dimension=BGE_M3_DIMENSION,
            device="cpu",
            normalize=False,
            allow_download=False,
        )
        result = provider.embed_documents(["unnormalised output"])
        assert result.normalized is False
        assert _l2(result.vectors[0]) == pytest.approx(1.0, abs=1e-5)

    def test_batching_preserves_order_and_count(self, real_provider):
        """Slice-wise encoding must not reorder or drop anything."""
        texts = [f"Synthetic banking passage number {index}." for index in range(9)]
        result = real_provider.embed_documents(texts)
        assert len(result.vectors) == 9

        # Re-embedding one text alone must reproduce its batched vector.
        single = real_provider.embed_documents([texts[5]])
        assert _cosine(result.vectors[5], single.vectors[0]) == pytest.approx(1.0, abs=1e-4)

    def test_determinism(self, real_provider):
        """Same input, same vector — otherwise reuse-by-hash would be wrong."""
        first = real_provider.embed_documents(["deterministic banking sentence"])
        second = real_provider.embed_documents(["deterministic banking sentence"])
        assert _cosine(first.vectors[0], second.vectors[0]) == pytest.approx(1.0, abs=1e-6)


# --------------------------------------------------------------------------- #
# Multilingual behaviour — the reason BGE-M3 was chosen
# --------------------------------------------------------------------------- #


class TestMultilingualSemantics:
    def test_english_passages_separate_by_topic(self, real_provider):
        result = real_provider.embed_documents(
            [
                "The savings account pays 7.25% interest per annum.",
                "Savings account interest is 7.25 percent each year.",
                "The branch is closed on the second Saturday of the month.",
            ]
        )
        same_topic = _cosine(result.vectors[0], result.vectors[1])
        different_topic = _cosine(result.vectors[0], result.vectors[2])
        assert same_topic > different_topic

    def test_hindi_is_embedded_meaningfully(self, real_provider):
        """Devanagari must not collapse to noise."""
        result = real_provider.embed_documents(
            [
                "बचत खाते पर ब्याज दर 7.25 प्रतिशत प्रति वर्ष है।",
                "बचत खाते का ब्याज हर साल 7.25 प्रतिशत मिलता है।",
                "शाखा महीने के दूसरे शनिवार को बंद रहती है।",
            ]
        )
        same_topic = _cosine(result.vectors[0], result.vectors[1])
        different_topic = _cosine(result.vectors[0], result.vectors[2])
        assert same_topic > different_topic

    def test_cross_lingual_alignment_english_to_hindi(self, real_provider):
        """The actual requirement: a Hindi query must reach English content.

        BGE-M3 was chosen over an English-only model for exactly this. The
        same statement in two languages must sit closer together than two
        unrelated statements in the same language.
        """
        result = real_provider.embed_documents(
            [
                "The savings account pays 7.25% interest per annum.",
                "बचत खाते पर ब्याज दर 7.25 प्रतिशत प्रति वर्ष है।",
                "The branch is closed on the second Saturday of the month.",
            ]
        )
        cross_lingual_same_meaning = _cosine(result.vectors[0], result.vectors[1])
        same_language_different_meaning = _cosine(result.vectors[0], result.vectors[2])
        assert cross_lingual_same_meaning > same_language_different_meaning

    def test_hinglish_reaches_english_content(self, real_provider):
        """Code-switched Latin-script Hindi, a stated AUra requirement."""
        result = real_provider.embed_documents(
            [
                "FD ka interest rate kya hai?",
                "What is the fixed deposit interest rate?",
                "How do I replace a lost debit card?",
            ]
        )
        hinglish_to_english = _cosine(result.vectors[0], result.vectors[1])
        hinglish_to_unrelated = _cosine(result.vectors[0], result.vectors[2])
        assert hinglish_to_english > hinglish_to_unrelated


# --------------------------------------------------------------------------- #
# Banking content
# --------------------------------------------------------------------------- #


class TestBankingContent:
    def test_banking_terms_separate_by_product(self, real_provider):
        result = real_provider.embed_documents(
            [
                "Fixed deposit tenure of 12 months with premature withdrawal penalty.",
                "Fixed deposit booked for one year; breaking it early attracts a penalty.",
                "Credit card annual fee waiver on spends above a threshold.",
            ]
        )
        assert _cosine(result.vectors[0], result.vectors[1]) > _cosine(
            result.vectors[0], result.vectors[2]
        )

    def test_numeric_fee_passages_stay_distinguishable(self, real_provider):
        """Two fee rates must not collapse into one vector.

        Cosine similarity will be high — the sentences differ by one number —
        but it must not be 1.0, or retrieval could never tell a 499 fee from a
        999 fee. Asserting "clearly below identical" is the honest claim; this
        is not evidence that retrieval ranks them correctly, only that the
        distinction survives embedding.
        """
        result = real_provider.embed_documents(
            [
                "The annual maintenance charge is Rs. 499 plus applicable GST.",
                "The annual maintenance charge is Rs. 999 plus applicable GST.",
            ]
        )
        similarity = _cosine(result.vectors[0], result.vectors[1])
        assert similarity < 0.999

    def test_long_passage_is_handled(self, real_provider):
        """A chunk at the configured ceiling must embed, not error."""
        long_text = "AU Bank synthetic fee schedule clause. " * 300
        result = real_provider.embed_documents([long_text])
        assert len(result.vectors[0]) == BGE_M3_DIMENSION
        assert _l2(result.vectors[0]) == pytest.approx(1.0, abs=1e-5)


# --------------------------------------------------------------------------- #
# Input validation
# --------------------------------------------------------------------------- #


class TestInputValidation:
    def test_empty_list_is_rejected(self, real_provider):
        with pytest.raises(EmbeddingError):
            real_provider.embed_documents([])

    def test_whitespace_only_input_is_rejected(self, real_provider):
        with pytest.raises(EmbeddingError):
            real_provider.embed_documents(["   \n\t "])

    def test_query_path_works(self, real_provider):
        result = real_provider.embed_query("What is the savings interest rate?")
        assert len(result.vectors) == 1
        assert result.dimension == BGE_M3_DIMENSION


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #


@pytest.mark.db
@requires_db
class TestRealVectorsPersist:
    async def test_real_vectors_round_trip_through_pgvector(
        self, db_session, real_provider, tmp_path
    ):
        """A genuine BGE-M3 vector must survive storage and come back intact."""
        user = await UserRepository(db_session).get_or_create(
            TEST_ISSUER, f"user_real_bge_{uuid.uuid4().hex[:8]}"
        )
        document = Document(
            owner_id=user.id,
            original_filename="real_vectors.txt",
            storage_key=f"{user.id}/{uuid.uuid4()}",
            mime_type="text/plain",
            file_size=42,
            content_hash="c" * 64,
            version=1,
            processing_status=ProcessingStatus.COMPLETED,
        )
        db_session.add(document)
        await db_session.flush()

        text = "AU Bank fixed deposit rates for senior citizens."
        result = real_provider.embed_documents([text])

        chunk = Chunk(
            document_id=document.id,
            owner_id=user.id,
            chunk_index=0,
            content=text,
            content_hash="d" * 64,
            extraction_method="text_layer",
            language="en",
        )
        db_session.add(chunk)
        await db_session.flush()

        embedding = Embedding(
            chunk_id=chunk.id,
            owner_id=user.id,
            model_name=result.model_name,
            model_revision=result.model_revision,
            dimension=result.dimension,
            normalized=result.normalized,
            vector=list(result.vectors[0]),
        )
        db_session.add(embedding)
        await db_session.flush()

        from sqlalchemy import select

        stored = (
            await db_session.execute(select(Embedding).where(Embedding.id == embedding.id))
        ).scalar_one()
        assert stored.dimension == BGE_M3_DIMENSION
        assert len(stored.vector) == BGE_M3_DIMENSION
        assert stored.model_revision == PINNED_REVISION
        # Round-tripped through float4 storage, so exact equality is not the
        # right assertion; identity under cosine is.
        assert _cosine(list(stored.vector), list(result.vectors[0])) == pytest.approx(1.0, abs=1e-4)

    async def test_real_vector_search_ranks_the_relevant_chunk_first(
        self, db_session, real_provider
    ):
        """End-to-end: real vectors in, pgvector distance search out."""
        from sqlalchemy import select

        user = await UserRepository(db_session).get_or_create(
            TEST_ISSUER, f"user_real_search_{uuid.uuid4().hex[:8]}"
        )
        document = Document(
            owner_id=user.id,
            original_filename="search.txt",
            storage_key=f"{user.id}/{uuid.uuid4()}",
            mime_type="text/plain",
            file_size=10,
            content_hash="e" * 64,
            version=1,
            processing_status=ProcessingStatus.COMPLETED,
        )
        db_session.add(document)
        await db_session.flush()

        passages = [
            "The savings account interest rate is 7.25% per annum.",
            "Branch working hours are 10 am to 4 pm on weekdays.",
            "A lost debit card can be blocked from the mobile application.",
        ]
        vectors = real_provider.embed_documents(passages)

        for index, (passage, vector) in enumerate(zip(passages, vectors.vectors, strict=True)):
            chunk = Chunk(
                document_id=document.id,
                owner_id=user.id,
                chunk_index=index,
                content=passage,
                content_hash=f"{index:064d}",
                extraction_method="text_layer",
                language="en",
            )
            db_session.add(chunk)
            await db_session.flush()
            db_session.add(
                Embedding(
                    chunk_id=chunk.id,
                    owner_id=user.id,
                    model_name=vectors.model_name,
                    model_revision=vectors.model_revision,
                    dimension=vectors.dimension,
                    normalized=vectors.normalized,
                    vector=list(vector),
                )
            )
        await db_session.flush()

        query = real_provider.embed_query("What interest does the savings account pay?")
        nearest = (
            await db_session.execute(
                select(Chunk.content)
                .join(Embedding, Embedding.chunk_id == Chunk.id)
                .where(Embedding.owner_id == user.id)
                .order_by(Embedding.vector.cosine_distance(list(query.vectors[0])))
                .limit(1)
            )
        ).scalar_one()

        assert "7.25%" in nearest
