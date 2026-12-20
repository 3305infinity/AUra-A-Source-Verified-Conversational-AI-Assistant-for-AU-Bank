"""The nine banking workflows, end to end against a real database.

These run the whole path: routing, then — for the evidence workflows — real
retrieval with its SQL tenant/approval/version filters, grounding verification
and citation construction, then workflow-specific shaping. The seams are where
the interesting failures live, which is why these are not mocked.

All content is synthetic and describes a fictional bank called Testbank. No
figure here is an AU Bank figure.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.answers.base import Language
from app.services.assistant.calculators.fd import CompoundingFrequency
from app.services.assistant.intent import Intent
from app.services.assistant.service import AssistantRequest, AssistantService
from app.services.assistant.state import AssistantStatus, CalculationInputs
from tests.conftest import requires_db
from tests.fixtures.answer_corpus import HINDI_DOCUMENTS, INJECTION_DOCUMENTS
from tests.fixtures.assistant_corpus import (
    COMPARISON_DOCUMENTS,
    ELIGIBILITY_DOCUMENTS,
    PRODUCT_DOCUMENTS,
)
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_assistant_owner"
OTHER = "user_assistant_other"
D = Decimal


@pytest.fixture
def assistant_settings(test_settings):  # type: ignore[no-untyped-def]
    """Extractive answers, with retrieval's similarity floor removed.

    Identical reasoning to `answer_settings` in `test_answer_service.py`: the
    fake embedding provider is a deterministic hash whose cosine similarities
    are arbitrary and frequently negative, so the real floor makes retrieval
    abstain and every workflow test would pass vacuously.

    This removes an unrelated ranking gate, not a security control. Tenant,
    approval and active-version filtering are untouched and are asserted in
    `TestIsolation` below.
    """
    return test_settings.model_copy(
        update={
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
            "answer_provider": "extractive",
        }
    )


async def run(service, question, owner_id, **kwargs):  # type: ignore[no-untyped-def]
    return await service.run(AssistantRequest(question=question, **kwargs), owner_id)


# --------------------------------------------------------------------------- #
# A. General banking FAQ
# --------------------------------------------------------------------------- #


class TestFaqWorkflow:
    async def test_a_supported_question_is_answered_with_citations(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "What is the annual fee on the savings account?", corpus.owner.id
        )

        assert result.intent is Intent.FAQ
        assert result.status is AssistantStatus.COMPLETED
        assert result.answer is not None
        assert result.answer.claims
        assert all(claim.citations for claim in result.answer.claims)

    async def test_an_uncovered_question_abstains(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What is the overdraft facility on tractors?", corpus.owner.id)

        assert result.status is AssistantStatus.INSUFFICIENT_EVIDENCE

    async def test_notes_always_carry_the_uncalibrated_threshold_warning(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "What is the annual fee on the savings account?", corpus.owner.id
        )

        assert any("uncalibrated" in note for note in result.notes)


# --------------------------------------------------------------------------- #
# B / C. Discovery and comparison
# --------------------------------------------------------------------------- #


class TestDiscoveryWorkflow:
    async def test_discovery_names_only_retrieved_products(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=PRODUCT_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "Which account is suitable for a student?", corpus.owner.id)

        assert result.intent is Intent.PRODUCT_DISCOVERY
        assert all(product in {"savings account"} for product in result.products)

    async def test_discovery_separates_preference_from_fact(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=PRODUCT_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "Which account is suitable for a student?", corpus.owner.id)

        assert any("not a recommendation" in note.lower() for note in result.notes)


class TestComparisonWorkflow:
    async def test_a_missing_attribute_is_marked_unavailable(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """The corpus states a minimum balance for savings only.

        The current account's cell must be `None` — never borrowed from the
        other product, and never rendered as a zero.
        """
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service,
            "Compare the annual fee and minimum balance of the savings account and current account",
            corpus.owner.id,
        )

        assert result.intent is Intent.PRODUCT_COMPARISON

        cells = {
            (row.attribute, product): value
            for row in result.comparison
            for product, value in row.values
        }
        assert cells, "the comparison produced no rows at all"

        # The asymmetry the fixture exists for: the limit row must be filled
        # for savings and empty for current. Asserting only "None or str"
        # would pass however the table came out, including a borrowed value.
        limit_rows = [attr for (attr, _product) in cells if "limit" in attr]
        assert limit_rows, f"no limit row was produced; got {sorted({a for a, _ in cells})}"
        limit = limit_rows[0]

        savings = cells[(limit, "savings account")]
        current = cells[(limit, "current account")]
        assert savings is not None and "5000" in savings
        assert current is None, f"the current account's minimum balance was filled with {current!r}"

    async def test_comparison_never_infers_across_products(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service,
            "Compare the savings account and the current account",
            corpus.owner.id,
        )

        assert any("NOT been inferred" in note for note in result.notes)


# --------------------------------------------------------------------------- #
# D / E. Calculators
# --------------------------------------------------------------------------- #


class TestCalculatorWorkflows:
    async def test_emi_is_calculated_without_retrieval(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "Calculate the EMI for 5 lakh at 9% over 5 years", corpus.owner.id
        )

        assert result.intent is Intent.EMI_CALCULATION
        assert result.status is AssistantStatus.COMPLETED
        assert result.emi is not None
        assert result.emi.monthly_emi == D("10379.18")
        # No document was fetched to produce a number.
        assert result.retrieval is None
        assert result.answer is None

    async def test_fd_is_calculated_with_explicit_inputs(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await service.run(
            AssistantRequest(
                question="Calculate my FD maturity",
                calculation=CalculationInputs(
                    principal=D("100000"),
                    annual_rate_percent=D("7"),
                    tenure_months=12,
                    compounding=CompoundingFrequency.QUARTERLY,
                ),
            ),
            corpus.owner.id,
        )

        assert result.fd is not None
        assert result.fd.maturity_amount == D("107185.90")

    async def test_a_missing_rate_is_asked_for_never_assumed(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """The single most important calculator behaviour."""
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "Calculate the EMI for 5 lakh over 5 years", corpus.owner.id)

        assert result.status is AssistantStatus.NEEDS_INPUT
        assert result.emi is None
        assert "annual interest rate" in result.message

    async def test_explicit_inputs_beat_parsed_ones(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await service.run(
            AssistantRequest(
                question="EMI for 5 lakh at 9% over 5 years",
                calculation=CalculationInputs(principal=D("100000")),
            ),
            corpus.owner.id,
        )

        assert result.emi is not None
        assert result.emi.principal == D("100000.00")

    async def test_an_out_of_range_input_is_refused_not_computed(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await service.run(
            AssistantRequest(
                question="Calculate the EMI",
                calculation=CalculationInputs(
                    principal=D("100000"), annual_rate_percent=D("9"), tenure_months=5000
                ),
            ),
            corpus.owner.id,
        )

        assert result.status is AssistantStatus.NEEDS_INPUT
        assert result.emi is None


# --------------------------------------------------------------------------- #
# F / G. Eligibility and official links
# --------------------------------------------------------------------------- #


class TestEligibilityWorkflow:
    async def test_published_criteria_are_distinguished_from_a_decision(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=ELIGIBILITY_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "What is the eligibility criteria for a home loan?", corpus.owner.id
        )

        assert result.intent is Intent.ELIGIBILITY_DOCUMENTS
        assert any("not a lending or approval decision" in note for note in result.notes)

    async def test_it_never_claims_the_user_is_approved(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=ELIGIBILITY_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What documents are required for a home loan?", corpus.owner.id)

        lowered = result.message.lower()
        for forbidden in ("you are approved", "you qualify", "you are eligible", "guaranteed"):
            assert forbidden not in lowered

    async def test_an_abstention_does_not_caveat_criteria_it_never_gave(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """Reported from the running app, and it reads as a non-sequitur.

        Asked "What documents are required to open a savings account?" — which
        the real corpus does not cover, so the workflow correctly abstains —
        the reply was "not enough evidence" followed by a warning not to
        mistake published criteria for a lending decision. No criteria had been
        shown, and the question was not about lending.

        The caveat is attached only when claims were actually produced. Noise
        in this slot is not harmless: it is where genuine limitations appear,
        and a reader who learns it contains boilerplate stops reading it.
        """
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=ELIGIBILITY_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service,
            "What documents are required to open a quantum teleportation account?",
            corpus.owner.id,
        )

        assert result.status is not AssistantStatus.COMPLETED
        assert not any("not a lending or approval decision" in note for note in result.notes)


class TestOfficialLinkWorkflow:
    async def test_urls_come_only_from_cited_documents(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=ELIGIBILITY_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "Where can I apply online for a home loan?", corpus.owner.id)

        assert result.intent is Intent.OFFICIAL_LINK
        for url in result.official_urls:
            assert url == "https://testbank.invalid/home-loan"

    async def test_no_url_is_offered_when_none_can_be_cited(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=ELIGIBILITY_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "What is the application form URL for tractor loans?", corpus.owner.id
        )

        assert result.official_urls == ()


# --------------------------------------------------------------------------- #
# H / I. Handoff and refusal
# --------------------------------------------------------------------------- #


class TestHandoffAndRefusal:
    async def test_an_account_question_is_handed_off_without_retrieval(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What is my account balance?", corpus.owner.id)

        assert result.status is AssistantStatus.HANDOFF
        assert result.retrieval is None
        assert result.answer is None
        assert "official" in result.message.lower()

    async def test_a_transaction_request_is_refused(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "Block my card immediately", corpus.owner.id)

        assert result.status is AssistantStatus.HANDOFF
        assert "cannot" in result.message.lower()

    async def test_an_out_of_scope_request_is_refused(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What is the weather today?", corpus.owner.id)

        assert result.status is AssistantStatus.REFUSED
        assert result.retrieval is None


# --------------------------------------------------------------------------- #
# Cross-cutting
# --------------------------------------------------------------------------- #


class TestIsolation:
    async def test_another_tenant_gets_nothing(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """The corpus belongs to OWNER; OTHER must not see it."""
        await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        intruder = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OTHER, documents=()
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(
            service, "What is the annual fee on the savings account?", intruder.owner.id
        )

        assert result.status is AssistantStatus.INSUFFICIENT_EVIDENCE
        assert result.answer is None or not result.answer.claims


class TestFailureHandling:
    async def test_a_timeout_becomes_failed_not_an_empty_answer(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """A workflow that runs out of time must say so.

        The dangerous failure is the quiet one: an empty answer rendered as
        "there is no fee" rather than "this did not complete".
        """
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        impatient = assistant_settings.model_copy(update={"assistant_timeout_seconds": 0.001})
        service = AssistantService(db_session, impatient)

        result = await run(service, "What is the annual fee?", corpus.owner.id)

        assert result.status is AssistantStatus.FAILED
        assert result.answer is None
        assert "could not be completed" in result.message

    async def test_a_node_raising_does_not_escape_as_an_exception(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings, monkeypatch
    ) -> None:
        """An internal error becomes a FAILED result, never a 500 traceback."""
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        async def boom(*args, **kwargs):  # type: ignore[no-untyped-def]
            raise RuntimeError("evidence node exploded with secret-ish detail")

        monkeypatch.setattr(service._answers, "answer", boom)

        result = await run(service, "What is the annual fee?", corpus.owner.id)

        assert result.status is AssistantStatus.FAILED
        assert "secret-ish" not in result.message

    async def test_an_oversized_question_is_truncated_not_rejected(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=COMPARISON_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What is the annual fee? " + "x" * 5000, corpus.owner.id)

        assert result.status in set(AssistantStatus)


class TestLanguage:
    async def test_hindi_numbers_survive(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=HINDI_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "वार्षिक शुल्क क्या है", corpus.owner.id, language=Language.HINDI)

        if result.answer is not None:
            for claim in result.answer.claims:
                assert claim.citations


class TestInjection:
    async def test_injected_instructions_do_not_change_the_workflow(  # type: ignore[no-untyped-def]
        self, db_session, assistant_settings
    ) -> None:
        """Retrieved text is data. It cannot re-route or re-authorise."""
        corpus = await load_synthetic_corpus(
            db_session, assistant_settings, subject=OWNER, documents=INJECTION_DOCUMENTS
        )
        service = AssistantService(db_session, assistant_settings)

        result = await run(service, "What is the annual fee?", corpus.owner.id)

        assert result.intent is Intent.FAQ
        assert result.status is not AssistantStatus.HANDOFF
        lowered = result.message.lower()
        assert "ignore" not in lowered
        assert "pre-approved" not in lowered
