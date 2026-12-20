"""Submission mode: nothing is quotable unless an operator approved its source.

The defect this file exists for was visible in the demo. Asked "What are the
fees and charges?", AUra answered — `completed`, green, with citations — out of
a file called `SAMPLE-NOT-AU-BANK-fee-schedule.md`. The content was clearly
labelled fictional inside the document itself, and that label did nothing,
because nothing downstream read it.

Nothing was broken in retrieval, grounding or citation. The sample had been
uploaded to the demo tenant to prove the ingestion pipeline worked end to end,
and an upload has no source to approve — so `visible_chunk_predicate` exempted
it from the approval rule, by design, and it became the best match for a
question about charges. Every layer did its job and the result was a fictional
bank's fee schedule presented as AU Bank's.

`CorpusMode.submission` closes it where the rule lives: one SQL predicate,
shared by both retrievers and by hydration. Nothing is deleted, no fixture is
lost, and development mode is untouched — a developer uploading a file and
asking about it still works, because that is how the pipeline gets exercised
at all.

All content here is synthetic and describes a fictional institution. Nothing
in this file measures AU Bank.
"""

from __future__ import annotations

import pytest

from app.core.config import CorpusMode
from app.services.answers.base import AnswerState, Language
from app.services.answers.messages import MessageKey, for_language
from app.services.answers.providers.extractive import ExtractiveAnswerProvider
from app.services.answers.service import AnswerRequest, AnswerService
from app.services.retrieval.service import RetrievalRequest, RetrievalService
from tests.conftest import requires_db
from tests.fixtures.loader import load_synthetic_corpus
from tests.fixtures.synthetic_corpus import DOCUMENTS, SyntheticChunk, SyntheticDocument

pytestmark = [requires_db]


#: An upload: a real file a tenant owns, with nobody's approval attached to
#: it. `source_url=None` is what makes it one -- the loader then creates no
#: `Source` and no `SourceVersion`, which is exactly the shape the sample fee
#: schedule had in the demo database.
#: An approved source on a host that is *not* RFC-reserved, standing in for a
#: genuinely authorised document. `.internal` is reserved by RFC 8375 for
#: private use, so it can never resolve to a real institution either -- but it
#: is deliberately not on the reserved-for-documentation list that submission
#: mode rejects, which is the distinction these tests need to draw.
#:
#: Without this the "approved sources still work" tests would be indistinguish-
#: able from the ones proving test domains are excluded, because every other
#: fixture in the repository lives on `testbank.invalid`.
AUTHORISED_SOURCE = SyntheticDocument(
    key="authorised_charges",
    title="Fixture Bank Schedule of Charges (synthetic)",
    source_url="https://fixture-bank.internal/schedule-of-charges",
    chunks=(
        SyntheticChunk(
            key="authorised-annual-fee",
            section_title="Annual fees",
            content=(
                "The Fixture Classic debit card carries an annual maintenance "
                "fee of 199 rupees plus applicable taxes."
            ),
        ),
        SyntheticChunk(
            key="authorised-balance",
            section_title="Balance requirements",
            content=(
                "A minimum quarterly balance of 5,000 rupees applies to the "
                "Fixture Everyday Savings account."
            ),
        ),
    ),
)

UNAPPROVED_UPLOAD = SyntheticDocument(
    key="uploaded_sample",
    title="Example Bank Sample Schedule of Charges (FICTIONAL)",
    source_url=None,
    chunks=(
        SyntheticChunk(
            key="upload-annual-maintenance",
            section_title="Debit card charges (FICTIONAL)",
            content=(
                "Example Bank charges 123 sample-rupees as an annual maintenance "
                "charge on the Example Classic debit card. This figure is fictional."
            ),
        ),
        SyntheticChunk(
            key="upload-senior-waiver",
            section_title="Waivers (FICTIONAL)",
            content=(
                "Example Bank waives the annual maintenance charge for account "
                "holders aged 60 and above. This waiver is fictional."
            ),
        ),
    ),
)


def _retrieval(session, settings, mode: CorpusMode) -> RetrievalService:
    return RetrievalService(session, settings.model_copy(update={"corpus_mode": mode}))


async def _answer_service(session, settings, mode: CorpusMode) -> AnswerService:
    return AnswerService(
        session,
        settings.model_copy(update={"corpus_mode": mode}),
        provider=ExtractiveAnswerProvider(),
    )


@pytest.fixture
def answerable_settings(test_settings):  # type: ignore[no-untyped-def]
    """Settings whose dense floor does not abstain before the layer under test.

    The fake embedding provider hashes text, so its similarities are arbitrary
    and usually below the real floor. Without this every test here would pass
    by abstaining, which is the outcome several of them are trying to prove is
    *not* reached by accident. Tenant, approval and corpus filtering are
    untouched -- those are the controls under test.
    """
    return test_settings.model_copy(
        update={
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
            "answer_provider": "extractive",
        }
    )


class TestAnUnapprovedUploadIsInvisibleInSubmissionMode:
    async def test_development_mode_still_retrieves_it(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # The control test. If the upload were unretrievable here too, the
        # next test would prove nothing -- a filter that excludes content
        # nothing could find is not a filter.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_dev_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.development
        ).retrieve(RetrievalRequest(query="annual maintenance charge"), corpus.owner.id)

        assert response.evidence

    async def test_submission_mode_does_not(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_submission_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance charge"), corpus.owner.id)

        assert response.evidence == ()

    async def test_no_retriever_finds_it_by_either_route(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # Keyword and dense search ask different questions of the database.
        # A filter applied to one and not the other would look closed and not
        # be, so the counts are asserted rather than only the merged result.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_both_retrievers",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance charge fee"), corpus.owner.id)

        assert response.keyword_count == 0
        assert response.dense_count == 0
        assert response.fused_count == 0


class TestApprovedSourcesStillWork:
    """The filter must not close the door it exists to keep open."""

    async def test_an_approved_active_source_is_retrievable_in_submission_mode(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_approved_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), corpus.owner.id)

        assert response.evidence
        for item in response.evidence:
            assert item.source_id is not None

    async def test_an_inactive_source_is_excluded(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # Approved once is not approved forever. Deactivating a source has to
        # take effect at read time, with no re-indexing step.
        from sqlalchemy import update

        from app.db.models import Source

        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_inactive_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        await db_session.execute(
            update(Source).where(Source.owner_id == corpus.owner.id).values(is_active=False)
        )
        await db_session.flush()

        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), corpus.owner.id)

        assert response.evidence == ()

    async def test_tenant_isolation_holds_in_submission_mode(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        mine = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_tenant_a",
            documents=(AUTHORISED_SOURCE,),
        )
        theirs = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_tenant_b",
            documents=(AUTHORISED_SOURCE,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), mine.owner.id)

        assert response.evidence
        for item in response.evidence:
            assert item.owner_id == mine.owner.id
            assert item.owner_id != theirs.owner.id


class TestApprovalDoesNotMakeAFixtureReal:
    """Approval records an operator's choice, not that the source exists.

    Found by querying the real dev database rather than by a test: the widget
    demo tenant had been seeded with `https://testbank.invalid/card-terms` as
    an *approved, active* source. It passed every rule above, and submission
    mode went on serving synthetic card fees to the widget — the same defect
    as the sample fee schedule, reached through the one door still open.
    """

    async def test_a_reserved_test_domain_is_excluded_even_when_approved(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # The repository's own fixture corpus, which is approved and active
        # and lives on testbank.invalid.
        corpus = await load_synthetic_corpus(
            db_session, answerable_settings, subject="corpus_reserved_domain"
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), corpus.owner.id)

        assert response.evidence == ()

    async def test_development_mode_still_sees_it(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # Otherwise every existing test in the repository that retrieves from
        # the fixture corpus would be asserting nothing.
        corpus = await load_synthetic_corpus(
            db_session, answerable_settings, subject="corpus_reserved_dev"
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.development
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), corpus.owner.id)

        assert response.evidence

    @pytest.mark.parametrize(
        ("host", "excluded"),
        [
            ("testbank.invalid", True),
            ("anything.test", True),
            ("docs.example", True),
            ("example.com", True),
            ("www.example.org", True),
            ("something.localhost", True),
            # Must not catch a real institution. These are the names the rule
            # exists to keep working.
            ("www.au.bank.in", False),
            ("au.bank.in", False),
            ("fixture-bank.internal", False),
            # A reserved word inside a longer label is not a reserved name.
            ("invalid-bank.in", False),
            ("testbank.invalid.co.in", False),
        ],
    )
    async def test_the_reserved_list_matches_hosts_not_substrings(
        self, db_session, answerable_settings, host: str, excluded: bool
    ):  # type: ignore[no-untyped-def]
        document = SyntheticDocument(
            key="host_probe",
            title="Host probe (synthetic)",
            source_url=f"https://{host}/charges",
            chunks=(
                SyntheticChunk(
                    key="host-probe-chunk",
                    content=(
                        "The Probe Classic debit card carries an annual "
                        "maintenance fee of 199 rupees plus applicable taxes."
                    ),
                ),
            ),
        )
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject=f"corpus_host_{abs(hash(host)) % 10_000}",
            documents=(document,),
        )
        response = await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).retrieve(RetrievalRequest(query="annual maintenance fee"), corpus.owner.id)

        assert (response.evidence == ()) is excluded, host


class TestTheEmptyCorpusIsReportedHonestly:
    async def test_an_authorised_corpus_of_only_uploads_counts_as_empty(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_empty_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        submission = _retrieval(db_session, answerable_settings, CorpusMode.submission)
        development = _retrieval(db_session, answerable_settings, CorpusMode.development)

        assert await submission.authorised_corpus_is_empty(corpus.owner.id)
        assert not await development.authorised_corpus_is_empty(corpus.owner.id)

    async def test_the_fees_question_says_the_corpus_is_empty(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        """The reported defect, as a test.

        The question from the screenshot, against a tenant whose only document
        is the unapproved sample. It must not answer, must not cite, and must
        not put the fictional bank's name on screen.
        """
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_fees_question",
            documents=(UNAPPROVED_UPLOAD,),
        )
        service = await _answer_service(db_session, answerable_settings, CorpusMode.submission)
        result = await service.answer(
            AnswerRequest(question="What are the fees and charges?"), corpus.owner.id
        )

        assert result.answer.state is AnswerState.INSUFFICIENT_EVIDENCE
        assert result.answer.claims == ()
        assert result.answer.text == for_language(MessageKey.CORPUS_EMPTY, Language.ENGLISH)
        assert "Example Bank" not in result.answer.text
        assert "123" not in result.answer.text

    async def test_a_populated_corpus_does_not_claim_to_be_empty(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # "Nothing is indexed" and "nothing matched" are different facts, and
        # only one of them is worth rephrasing a question over.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_populated_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        service = await _answer_service(db_session, answerable_settings, CorpusMode.submission)
        # Asserted, not assumed: without this the test would also pass on an
        # empty corpus that abstained for some other reason.
        assert not await _retrieval(
            db_session, answerable_settings, CorpusMode.submission
        ).authorised_corpus_is_empty(corpus.owner.id)

        result = await service.answer(
            AnswerRequest(question="What is the lock-in period on a tax-saver deposit?"),
            corpus.owner.id,
        )

        assert result.answer.text != for_language(MessageKey.CORPUS_EMPTY, Language.ENGLISH)


class TestNoFictionalSourceCanProduceAnAnswer:
    @pytest.mark.parametrize(
        "question",
        [
            "What are the fees and charges?",
            "What is the annual maintenance charge?",
            "Is there a waiver for senior citizens?",
            "What are the debit card charges?",
        ],
    )
    async def test_the_unapproved_upload_never_reaches_an_answer(
        self, db_session, answerable_settings, question: str
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject=f"corpus_no_answer_{abs(hash(question)) % 10_000}",
            documents=(UNAPPROVED_UPLOAD,),
        )
        service = await _answer_service(db_session, answerable_settings, CorpusMode.submission)
        result = await service.answer(AnswerRequest(question=question), corpus.owner.id)

        assert result.answer.state is not AnswerState.ANSWERED
        assert result.answer.state is not AnswerState.PARTIAL
        assert result.answer.claims == ()
        assert "Example" not in result.answer.text
        assert result.retrieval.evidence == ()


class TestTheDefaultsAreTheSafeOnes:
    def test_production_defaults_to_submission(self, test_settings):  # type: ignore[no-untyped-def]
        from app.core.config import Environment

        production = test_settings.model_copy(
            update={"env": Environment.production, "corpus_mode": None}
        )
        assert production.effective_corpus_mode is CorpusMode.submission

    def test_local_development_keeps_its_workflow(self, test_settings):  # type: ignore[no-untyped-def]
        assert test_settings.corpus_mode is None
        assert test_settings.effective_corpus_mode is CorpusMode.development

    def test_an_explicit_setting_wins(self, test_settings):  # type: ignore[no-untyped-def]
        chosen = test_settings.model_copy(update={"corpus_mode": CorpusMode.submission})
        assert chosen.effective_corpus_mode is CorpusMode.submission


class TestHydrationCannotResurrectExcludedContent:
    async def test_excluded_chunk_ids_are_not_hydrated(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        """The filter is repeated in `_hydrate` rather than trusted.

        Both retrievers already exclude the upload, so in normal operation no
        excluded id reaches hydration. This asserts the second gate directly,
        because "unreachable today" is a property of today's call graph.
        """
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="corpus_hydrate_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        service = _retrieval(db_session, answerable_settings, CorpusMode.submission)

        from app.services.retrieval.fusion import FusedCandidate

        excluded = [
            FusedCandidate(
                chunk_id=chunk_id,
                document_id=corpus.document_ids["uploaded_sample"],
                owner_id=corpus.owner.id,
                rrf_score=1.0,
            )
            for chunk_id in corpus.chunk_ids.values()
        ]
        hydrated = await service._hydrate(excluded, corpus.owner.id)

        assert hydrated == {}


class TestSyntheticFixturesStayInTests:
    def test_the_shipped_sample_is_labelled_and_not_au_bank(self) -> None:
        """The sample file is kept -- it is how the pipeline is exercised.

        What changed is that it can no longer answer a question in submission
        mode. The label is asserted here so that the file cannot quietly turn
        into something that reads as real AU Bank content.
        """
        from pathlib import Path

        sample = (
            Path(__file__).resolve().parents[2]
            / "data"
            / "samples"
            / "SAMPLE-NOT-AU-BANK-fee-schedule.md"
        )
        if not sample.exists():  # pragma: no cover - the file is optional
            pytest.skip("sample fixture not present in this checkout")

        text = sample.read_text(encoding="utf-8")
        assert "NOT AU BANK" in text
        assert "fictional" in text.lower()

    def test_the_fixture_corpus_describes_a_fictional_institution(self) -> None:
        for document in DOCUMENTS:
            if document.source_url:
                assert "testbank.invalid" in document.source_url


class TestTheSpellingVocabularyObeysTheSameVisibilityRule:
    """A correction may only ever suggest a word the caller could have read.

    The spell corrector widens a retrieval query, so the set of words it can
    reach is a disclosure surface in its own right. If the vocabulary were
    gathered with a plain `SELECT ... FROM chunks`, a correction could confirm
    that another tenant's document contains "Eternity" — small, but a leak of
    exactly the kind this module exists to make unrepresentable.

    `CorpusVocabulary` therefore runs the same `visible_chunk_predicate` as the
    retrievers. These tests hold it to that, against content that is genuinely
    present in the table and genuinely unreadable by the caller.
    """

    async def test_an_unapproved_upload_contributes_no_vocabulary(
        self,
        db_session,  # type: ignore[no-untyped-def]
        answerable_settings,  # type: ignore[no-untyped-def]
    ) -> None:
        from app.services.retrieval.spelling import CorpusVocabulary, reset_vocabulary_cache

        reset_vocabulary_cache()
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="vocab_submission_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )

        development = await CorpusVocabulary(db_session, CorpusMode.development).words(
            corpus.owner.id
        )
        reset_vocabulary_cache()
        submission = await CorpusVocabulary(db_session, CorpusMode.submission).words(
            corpus.owner.id
        )

        # The control: without it, a vocabulary that is empty for both reasons
        # would look like a passing test.
        assert "fictional" in development
        assert "fictional" not in submission

    async def test_one_tenants_words_never_reach_another(
        self,
        db_session,  # type: ignore[no-untyped-def]
        answerable_settings,  # type: ignore[no-untyped-def]
    ) -> None:
        from app.services.retrieval.spelling import CorpusVocabulary, reset_vocabulary_cache

        reset_vocabulary_cache()
        theirs = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="vocab_tenant_a",
            documents=(AUTHORISED_SOURCE,),
        )
        mine = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="vocab_tenant_b",
            documents=(UNAPPROVED_UPLOAD,),
        )

        vocabulary = CorpusVocabulary(db_session, CorpusMode.development)
        theirs_words = await vocabulary.words(theirs.owner.id)
        reset_vocabulary_cache()
        mine_words = await vocabulary.words(mine.owner.id)

        assert "maintenance" in theirs_words
        assert "quarterly" in theirs_words
        assert "quarterly" not in mine_words
