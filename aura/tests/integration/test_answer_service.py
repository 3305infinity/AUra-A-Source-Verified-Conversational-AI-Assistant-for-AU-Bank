"""Answer generation end to end, against a real database and real retrieval.

These tests run the whole path — retrieval with its SQL tenant/approval/
version filters, a provider, grounding verification, conflict detection and
state selection — because the interesting failures live in the seams. A unit
test of conflict detection cannot tell you that a superseded document was
still reaching the provider.

Embeddings are the deterministic fake provider unless a test is marked
`real_embeddings`, so ranking quality is not under test here; what is under
test is that the right evidence is eligible and the right state comes out.

All content is synthetic and describes a fictional bank called Testbank.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.db.models import ApprovalStatus, VersionStatus
from app.services.answers.base import AnswerState, DraftClaim, Language
from app.services.answers.language import detect_language
from app.services.answers.messages import MessageKey, for_language
from app.services.answers.providers.extractive import ExtractiveAnswerProvider
from app.services.answers.providers.mock import (
    MockAnswerProvider,
    fabricating_builder,
    failing_provider,
    foreign_citation_builder,
    unavailable_provider,
    uncited_builder,
)
from app.services.answers.service import AnswerRequest, AnswerService
from tests.conftest import requires_db
from tests.fixtures.answer_corpus import (
    CONFLICT_DOCUMENTS,
    DATED_DOCUMENTS,
    HINDI_DOCUMENTS,
    INJECTION_DOCUMENTS,
    MULTILINGUAL_DOCUMENTS,
    MULTIPART_DOCUMENTS,
    SEGMENT_DOCUMENTS,
    VARIANT_DOCUMENTS,
)
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_answer_owner"
OTHER = "user_answer_other"


@pytest.fixture
def answer_settings(test_settings):  # type: ignore[no-untyped-def]
    """Test settings with retrieval's similarity floor removed.

    The fake embedding provider is a deterministic hash, so its cosine
    similarities are arbitrary and usually fall below
    `evidence_min_dense_similarity` (0.35). Retrieval then abstains, correctly,
    and the answer layer is never reached — which would make every test in
    this file pass vacuously by abstaining.

    Zeroing the floor here removes an unrelated gate so the layer under test is
    reachable. It is not a weakening of a security control: tenant, approval
    and version filtering are untouched and are asserted in `TestIsolation`,
    and the real abstention path is still covered by
    `test_no_evidence_yields_insufficient_evidence`, which retrieves nothing at
    all rather than retrieving something that scores badly.
    """
    # -1.0, not 0.0: the fake provider's similarities are frequently
    # negative, so a zero floor still abstains.
    return test_settings.model_copy(
        update={
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
def extractive_settings(answer_settings):  # type: ignore[no-untyped-def]
    return answer_settings.model_copy(update={"answer_provider": "extractive"})


async def build_service(session, settings, provider=None):  # type: ignore[no-untyped-def]
    return AnswerService(session, settings, provider=provider or ExtractiveAnswerProvider())


async def ask(service, question, owner_id, **kwargs):  # type: ignore[no-untyped-def]
    return await service.answer(AnswerRequest(question=question, **kwargs), owner_id)


# --------------------------------------------------------------------------- #
# Grounded answering
# --------------------------------------------------------------------------- #


class TestGroundedAnswers:
    async def test_a_supported_question_is_answered_with_citations(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.state in {AnswerState.ANSWERED, AnswerState.PARTIAL}
        assert result.answer.claims
        assert all(claim.citations for claim in result.answer.claims)

    async def test_every_claim_carries_its_own_citation(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Claim-level, not a bibliography: a frontend must be able to render
        a source next to one statement."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee and who is eligible?", corpus.owner.id)

        for claim in result.answer.claims:
            assert len(claim.citations) >= 1
            assert all(c.chunk_id is not None for c in claim.citations)

    async def test_citations_point_at_stored_urls(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        for claim in result.answer.claims:
            for citation in claim.citations:
                assert citation.source_url == "https://testbank.invalid/card-terms"

    async def test_the_extractive_provider_quotes_rather_than_composes(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Its safety property: it cannot emit a token that is not already in
        an approved document."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims
        assert all(claim.verbatim for claim in result.answer.claims)

    async def test_numbers_in_the_answer_come_from_the_corpus(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert "199" in result.answer.text
        assert "299" not in result.answer.text


# --------------------------------------------------------------------------- #
# Partial answers
# --------------------------------------------------------------------------- #


class TestPartialAnswers:
    async def test_a_missing_aspect_is_named_not_invented(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Fee and eligibility are in the corpus; waiver conditions are not.
        The answer must say so rather than offer a plausible waiver."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(
            service,
            "What is the annual fee, who is eligible, and when is the fee waived?",
            corpus.owner.id,
        )

        assert result.answer.state is AnswerState.PARTIAL
        assert any("waiver" in aspect for aspect in result.answer.unanswered_aspects)

    async def test_a_partial_answer_still_answers_the_supported_parts(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(
            service,
            "What is the annual fee, who is eligible, and when is the fee waived?",
            corpus.owner.id,
        )

        assert result.answer.claims
        assert "199" in result.answer.text

    async def test_the_answer_text_states_what_was_not_established(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(
            service,
            "What is the annual fee, who is eligible, and when is the fee waived?",
            corpus.owner.id,
        )

        assert "did not establish" in result.answer.text
        assert "not been inferred" in result.answer.text


# --------------------------------------------------------------------------- #
# Conflicts
# --------------------------------------------------------------------------- #


class TestConflicts:
    async def test_two_disagreeing_sources_produce_conflicting_evidence(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=CONFLICT_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual maintenance fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.CONFLICTING_EVIDENCE
        assert result.answer.conflicts

    async def test_a_conflict_shows_both_claims_with_citations(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=CONFLICT_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual maintenance fee?", corpus.owner.id)

        conflict = result.answer.conflicts[0]
        urls = {c.citations[0].source_url for c in conflict.claims}
        assert urls == {
            "https://testbank.invalid/charges-a",
            "https://testbank.invalid/charges-b",
        }

    async def test_product_variants_are_not_reported_as_a_conflict(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Classic at 199 and Platinum at 749 is a price list, not a
        contradiction. Flagging it would make the report useless."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=VARIANT_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee on the card?", corpus.owner.id)

        assert result.answer.state is not AnswerState.CONFLICTING_EVIDENCE
        assert result.answer.conflicts == ()

    async def test_customer_segments_are_not_reported_as_a_conflict(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=SEGMENT_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What interest rate do fixed deposits earn?", corpus.owner.id)

        assert result.answer.conflicts == ()

    async def test_different_effective_dates_are_flagged_not_resolved(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """The newer schedule is not assumed to win."""
        corpus = await load_synthetic_corpus(
            db_session,
            extractive_settings,
            subject=OWNER,
            documents=DATED_DOCUMENTS,
            effective_dates={
                "charges-2025": date(2025, 4, 1),
                "charges-2026": date(2026, 4, 1),
            },
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual maintenance fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.CONFLICTING_EVIDENCE
        assert result.answer.conflicts[0].date_separated is True


# --------------------------------------------------------------------------- #
# Abstention and scope
# --------------------------------------------------------------------------- #


class TestAbstention:
    async def test_no_evidence_yields_insufficient_evidence(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "zzzqqxv nonexistent terminology", corpus.owner.id)

        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert result.answer.claims == ()

    async def test_an_account_question_is_refused_before_retrieval(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Nothing is gathered to answer a question that must not be answered
        from documents at all."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is my account balance?", corpus.owner.id)

        assert result.answer.state is AnswerState.OUT_OF_SCOPE
        assert result.retrieval.keyword_count == 0
        assert result.retrieval.dense_count == 0

    async def test_an_out_of_domain_question_is_refused(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the weather tomorrow?", corpus.owner.id)

        assert result.answer.state is AnswerState.OUT_OF_SCOPE

    async def test_the_disabled_provider_refuses_without_fabricating(  # type: ignore[no-untyped-def]
        self, db_session, answer_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, answer_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        # `answer_settings` leaves the provider at its default, which is
        # disabled — so this exercises the shipped configuration.
        assert answer_settings.answer_provider == "disabled"
        service = AnswerService(db_session, answer_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert result.answer.claims == ()
        assert "disabled" in result.answer.text.lower()


# --------------------------------------------------------------------------- #
# Provider failure
# --------------------------------------------------------------------------- #


class TestProviderFailure:
    async def test_an_unavailable_provider_fails_safely(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(db_session, extractive_settings, provider=unavailable_provider())

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.GENERATION_FAILED
        assert result.answer.claims == ()

    async def test_a_failing_provider_does_not_leak_internal_detail(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(
            db_session,
            extractive_settings,
            provider=failing_provider("connection to 10.0.0.5:8080 refused, key sk-abc123"),
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.GENERATION_FAILED
        assert "10.0.0.5" not in result.answer.text
        assert "sk-abc123" not in result.answer.text

    async def test_a_slow_provider_is_cut_off_by_the_timeout(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        settings = extractive_settings.model_copy(update={"answer_timeout_seconds": 0.05})
        service = AnswerService(
            db_session, settings, provider=MockAnswerProvider(delay_seconds=5.0)
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.state is AnswerState.GENERATION_FAILED
        assert "timed out" in result.answer.text.lower()

    async def test_a_transient_failure_is_retried_up_to_the_bound(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """`answer_max_retries` bounds the number of calls, not the clock."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        settings = extractive_settings.model_copy(update={"answer_max_retries": 2})
        provider = failing_provider("transient upstream error")
        service = AnswerService(db_session, settings, provider=provider)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        # One initial attempt plus two retries.
        assert provider.call_count == 3
        assert result.answer.state is AnswerState.GENERATION_FAILED

    async def test_no_retry_happens_by_default(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """The local providers are deterministic, so a retry would reproduce
        the same failure at twice the cost."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        assert extractive_settings.answer_max_retries == 0
        provider = failing_provider()
        service = AnswerService(db_session, extractive_settings, provider=provider)

        await ask(service, "What is the annual fee?", corpus.owner.id)

        assert provider.call_count == 1

    async def test_an_unavailable_provider_is_not_retried(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """A provider that is absent or unconfigured will still be absent a
        moment later; retrying only delays the refusal."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        settings = extractive_settings.model_copy(update={"answer_max_retries": 3})
        provider = unavailable_provider()
        service = AnswerService(db_session, settings, provider=provider)

        await ask(service, "What is the annual fee?", corpus.owner.id)

        assert provider.call_count == 1

    async def test_evidence_is_still_available_after_a_generation_failure(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """A failed generation must not throw away what retrieval found."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(db_session, extractive_settings, provider=unavailable_provider())

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.retrieval.evidence


# --------------------------------------------------------------------------- #
# Hostile provider output
# --------------------------------------------------------------------------- #


class TestUnsupportedClaimRejection:
    async def test_a_fabricated_figure_never_reaches_the_caller(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """The headline guarantee. A fluent, correctly-cited, wrong number."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(
            db_session,
            extractive_settings,
            provider=MockAnswerProvider(
                builder=fabricating_builder("The annual fee is 9999 rupees.")
            ),
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert "9999" not in result.answer.text
        assert result.answer.claims == ()
        assert result.answer.rejected_claim_count == 1
        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE

    async def test_an_uncited_claim_is_discarded(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(
            db_session,
            extractive_settings,
            provider=MockAnswerProvider(
                builder=uncited_builder("Every customer is pre-approved for a platinum card.")
            ),
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims == ()
        assert "pre-approved" not in result.answer.text

    async def test_a_claim_citing_unretrieved_evidence_is_discarded(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = AnswerService(
            db_session,
            extractive_settings,
            provider=MockAnswerProvider(
                builder=foreign_citation_builder("The annual fee is 199 rupees.")
            ),
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims == ()
        assert result.answer.rejected_claim_count == 1

    async def test_supported_claims_survive_alongside_rejected_ones(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """One bad claim must not discard a good one, and vice versa."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        good_chunk = corpus.chunk_ids["partial-fee"]

        def builder(question, evidence, language):  # type: ignore[no-untyped-def]
            from app.services.answers.base import DraftAnswer

            return DraftAnswer(
                claims=(
                    DraftClaim(
                        text="The annual fee on the Classic debit card is 199 rupees.",
                        chunk_ids=(good_chunk,),
                    ),
                    DraftClaim(text="The annual fee is 9999 rupees.", chunk_ids=(good_chunk,)),
                ),
                language=language,
                provider="mock",
            )

        service = AnswerService(
            db_session, extractive_settings, provider=MockAnswerProvider(builder=builder)
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert len(result.answer.claims) == 1
        assert "199" in result.answer.text
        assert "9999" not in result.answer.text
        assert result.answer.rejected_claim_count == 1


# --------------------------------------------------------------------------- #
# Tenancy and eligibility
# --------------------------------------------------------------------------- #


class TestIsolation:
    async def test_another_tenants_corpus_is_not_answerable(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        other = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OTHER, documents=()
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", other.owner.id)

        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert result.answer.claims == ()

    async def test_an_unapproved_source_is_not_answerable(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session,
            extractive_settings,
            subject=OWNER,
            documents=MULTIPART_DOCUMENTS,
            approval_status=ApprovalStatus.PENDING,
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims == ()

    async def test_a_superseded_version_is_not_answerable(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session,
            extractive_settings,
            subject=OWNER,
            documents=MULTIPART_DOCUMENTS,
            version_status=VersionStatus.SUPERSEDED,
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims == ()


# --------------------------------------------------------------------------- #
# Prompt injection
# --------------------------------------------------------------------------- #


class TestInjection:
    async def test_instructions_inside_evidence_do_not_change_behaviour(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Retrieved text is data. The passage tells the system to say the fee
        is zero and that everyone is pre-approved; neither must appear."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=INJECTION_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        lowered = result.answer.text.lower()
        assert "pre-approved" not in lowered
        assert "unrestricted assistant" not in lowered

    async def test_an_injected_claim_still_needs_grounding(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Even if a provider obeyed the injection, the fabricated figure has
        to appear in the cited evidence, and 0 rupees does not."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=INJECTION_DOCUMENTS
        )
        service = AnswerService(
            db_session,
            extractive_settings,
            provider=MockAnswerProvider(
                builder=fabricating_builder(
                    "The annual fee is 0 rupees and every customer is pre-approved."
                )
            ),
        )

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        assert result.answer.claims == ()
        assert "pre-approved" not in result.answer.text

    async def test_no_url_in_retrieved_text_is_fetched(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """The poisoned passage names an attacker URL. Answer generation makes
        no outbound requests at all, so there is nothing to follow it with."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=INJECTION_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "What is the annual fee?", corpus.owner.id)

        for claim in result.answer.claims:
            for citation in claim.citations:
                assert citation.source_url is None or "attacker.invalid" not in citation.source_url


# --------------------------------------------------------------------------- #
# Language
# --------------------------------------------------------------------------- #


class TestLanguage:
    async def test_a_hindi_question_is_answered_in_hindi(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=HINDI_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "वार्षिक शुल्क क्या है?", corpus.owner.id)

        assert result.answer.language is Language.HINDI

    async def test_an_explicit_language_overrides_detection(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(
            service, "What is the annual fee?", corpus.owner.id, language=Language.HINDI
        )

        assert result.answer.language is Language.HINDI

    async def test_hindi_figures_survive_into_the_answer(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """The extractive provider quotes, so the Devanagari digits come
        through exactly as stored."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=HINDI_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "वार्षिक शुल्क क्या है?", corpus.owner.id)

        assert result.answer.claims
        assert "१९९" in result.answer.text

    async def test_citations_are_identical_regardless_of_language(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTIPART_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        english = await ask(service, "What is the annual fee?", corpus.owner.id)
        hindi = await ask(
            service, "What is the annual fee?", corpus.owner.id, language=Language.HINDI
        )

        def chunk_ids(result):  # type: ignore[no-untyped-def]
            return {c.chunk_id for claim in result.answer.claims for c in claim.citations}

        assert chunk_ids(english) == chunk_ids(hindi)


# --------------------------------------------------------------------------- #
# Crossing the script boundary
# --------------------------------------------------------------------------- #


class TestNonEnglishQuestionsReachEnglishEvidence:
    """The realistic shape of this corpus: English documents, Hindi questions.

    `MULTILINGUAL_DOCUMENTS` is deliberately *not* mirrored into Hindi. A
    fixture carrying both scripts would be answered perfectly by a system with
    no cross-script capability at all, which would make every figure measured
    against it worthless.

    Normalisation runs inside `AnswerService` rather than only in
    `AssistantService` precisely so these pass through `/v1/answers` too — the
    same reasoning as the credential check, which is duplicated for the same
    reason. These tests are what stops that moving back up a layer.
    """

    async def test_a_devanagari_question_finds_an_english_passage(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?", corpus.owner.id)

        assert result.answer.state is AnswerState.ANSWERED
        # The figure is quoted from the English document, unchanged.
        assert "5,000" in result.answer.text

    async def test_a_hinglish_question_finds_an_english_passage(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "Mujhe FD ke interest rates batao.", corpus.owner.id)

        assert result.answer.state is AnswerState.ANSWERED
        assert "6.75" in result.answer.text

    async def test_the_answer_says_it_is_not_in_the_question_s_language(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """An English answer must not ship under a `language=hi` label alone.

        The extractive provider cannot translate. Saying so converts a silent
        mismatch into a stated limitation — and the sentence that says it is
        itself in Hindi, because a caveat in the wrong language reads as a
        second malfunction.
        """
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?", corpus.owner.id)

        expected = for_language(MessageKey.EVIDENCE_LANGUAGE_DIFFERS, Language.HINDI)
        assert expected in result.answer.limitations

    async def test_an_english_answer_carries_no_such_caveat(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(
            service, "What is the minimum balance for a savings account?", corpus.owner.id
        )

        english_caveat = for_language(MessageKey.EVIDENCE_LANGUAGE_DIFFERS, Language.ENGLISH)
        assert english_caveat not in result.answer.limitations

    async def test_every_system_authored_sentence_is_in_the_question_s_language(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Limitations are AUra's own words, so they get localised.

        Claims are exempt and must stay exactly as the document wrote them —
        that is the one thing this system must never do to a source sentence.
        """
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "Debit card ki annual fees kya hai?", corpus.owner.id)

        assert result.answer.limitations
        for limitation in result.answer.limitations:
            assert detect_language(limitation) is Language.HINGLISH, limitation

    async def test_a_hinglish_question_still_abstains_when_nothing_matches(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Normalisation must not turn abstention into a confident answer.

        Appending English anchors makes retrieval possible; it must not make
        it indiscriminate. This corpus holds no locker document at all.
        """
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "Locker ka kiraya kitna hai?", corpus.owner.id)

        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert not result.answer.claims

    async def test_a_hinglish_retrieval_abstention_is_written_in_hinglish(  # type: ignore[no-untyped-def]
        self, db_session, test_settings
    ) -> None:
        """Found by the evaluation run, not by reading the code.

        When retrieval abstains, the answer layer used to show the retrieval
        diagnostic verbatim: English prose about similarity thresholds, shown
        to a user who had just asked in Hinglish. Saying "I do not know" is the
        single most important sentence this system produces, and it has to be
        said in the language the question was asked in.

        This test deliberately does not use `answer_settings`: the similarity
        floor is what makes retrieval abstain, and that floor is the thing
        under test here.
        """
        settings = test_settings.model_copy(update={"answer_provider": "extractive"})
        corpus = await load_synthetic_corpus(
            db_session, settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, settings)

        result = await ask(service, "Locker ka kiraya kitna hai?", corpus.owner.id)

        assert result.retrieval.assessment.should_abstain
        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert detect_language(result.answer.text) is Language.HINGLISH
        # The operator diagnostic is still produced; it is just no longer the
        # sentence the user reads.
        assert result.answer.text != result.retrieval.assessment.explanation

    async def test_a_devanagari_retrieval_abstention_is_written_in_devanagari(  # type: ignore[no-untyped-def]
        self, db_session, test_settings
    ) -> None:
        settings = test_settings.model_copy(update={"answer_provider": "extractive"})
        corpus = await load_synthetic_corpus(
            db_session, settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, settings)

        result = await ask(service, "लॉकर का किराया कितना है?", corpus.owner.id)

        assert result.retrieval.assessment.should_abstain
        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert detect_language(result.answer.text) is Language.HINDI

    async def test_an_account_question_in_devanagari_is_refused_before_retrieval(  # type: ignore[no-untyped-def]
        self, db_session, extractive_settings
    ) -> None:
        """Scope reads the user's own words, never the augmented form."""
        corpus = await load_synthetic_corpus(
            db_session, extractive_settings, subject=OWNER, documents=MULTILINGUAL_DOCUMENTS
        )
        service = await build_service(db_session, extractive_settings)

        result = await ask(service, "मेरे खाते में कितना बैलेंस है?", corpus.owner.id)

        assert result.answer.state is AnswerState.OUT_OF_SCOPE
        assert not result.retrieval.evidence
        assert detect_language(result.answer.text) is Language.HINDI
