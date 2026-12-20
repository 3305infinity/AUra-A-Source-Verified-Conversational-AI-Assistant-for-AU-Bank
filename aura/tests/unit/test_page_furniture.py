"""A navigation menu must never become a factual claim about a product.

The chunk these tests are built from was read out of the database after the
real AU Bank import, not invented. Asked "What savings accounts do you offer?"
the assistant answered

    Savings Account Current Account NRI Accounts Debit Card Trade Finance and
    Services Loan

citing page 1 of `01-service-fee-schedule-of-charges.pdf`, which is the fee
schedule page's own navigation bar.

`MENU_LINE` and `NAV_CHUNK` below are verbatim from
chunk 383f02e2-1321-4016-9be9-8661feed4823. `VARIANT_LINES` are verbatim from
chunks 31154dd3 and 3bd4d057 of the same corpus. Nothing here is synthetic
fixture content and no AU Bank product has been invented for the occasion.

See `app/services/answers/furniture.py` for why the four guards already in
place -- ingestion chrome stripping, the 25-character floor, the Markdown
structure filter and the lexical relevance guard -- each missed it.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.services.answers.base import DraftClaim, Language
from app.services.answers.furniture import is_page_furniture
from app.services.answers.grounding import RejectionReason, verify_claim
from app.services.answers.providers.extractive import ExtractiveAnswerProvider, _sentences
from app.services.retrieval.evidence import Evidence

# --- real text, verbatim from the imported corpus --------------------------

#: The navigation bar. 89 characters, so well clear of the length floor.
MENU_LINE = (
    "Savings Account Current Account NRI Accounts Debit Card Trade Finance and Services Loan"
)

#: The chunk it lives in: the tab strip and section headings of /service-fee.
NAV_CHUNK = (
    "Service Fee\n"
    "Service Fees and Charges\n"
    "Download PDF for all Savings Account service fees and charges\n"
    "Select Your Account Type\n"
    "Eligibility Criteria - Minimum Balance Requirement\n"
    "Free Services\n"
    "Debit Card\n"
    "Payment And Collection Services\n"
    "Transactions\n"
    "Delivery Fees\n"
    "Terms & Conditions\n" + MENU_LINE + "\n"
    "Account Type"
)

#: Lines that do name a specific account variant, from the product listing.
VARIANT_LINES = (
    "pdf-icon Imperial Savings Account",
    "pdf-icon Prime Savings Account",
    "pdf-icon Shakti Savings Account",
)

SAVINGS_QUESTION = "What savings accounts do you offer?"
FEE_QUESTION = "What is the annual debit card fee?"


def _evidence(*contents: str) -> tuple[Evidence, ...]:
    """Evidence in the given order, each from its own document."""
    return tuple(
        Evidence(
            chunk_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            owner_id=uuid.uuid4(),
            content=content,
            rrf_score=0.9 - index * 0.01,
        )
        for index, content in enumerate(contents)
    )


def _draft(question: str, evidence: tuple[Evidence, ...]):
    provider = ExtractiveAnswerProvider(max_claims=5, min_overlap=1)
    return asyncio.run(provider.draft(question, evidence, language=Language.ENGLISH))


class TestTheMenuIsNotEvidence:
    def test_the_navigation_line_is_recognised_as_furniture(self) -> None:
        assert is_page_furniture(MENU_LINE)

    def test_it_never_reaches_the_claim_candidates(self) -> None:
        assert MENU_LINE not in _sentences(NAV_CHUNK)

    def test_product_discovery_over_only_navigation_abstains(self) -> None:
        """Requirement 1: headings alone must not answer a product question."""
        draft = _draft(SAVINGS_QUESTION, _evidence(NAV_CHUNK))
        assert draft.claims == (), [claim.text for claim in draft.claims]

    def test_this_is_the_exact_answer_that_was_returned_before(self) -> None:
        """The reproduction, pinned: without the filter the menu is chosen.

        Guards against a future change to the relevance rule quietly making
        the furniture filter the only thing standing between a user and a
        navigation bar presented as the bank's product list.
        """
        candidates = [
            piece
            for piece in NAV_CHUNK.split("\n")
            if len(piece) >= 25 and not is_page_furniture(piece)
        ]
        assert MENU_LINE not in candidates
        # And it really was the best lexical match available in that chunk:
        # the only line carrying both "savings" and the plural "accounts".
        best = [
            piece
            for piece in NAV_CHUNK.split("\n")
            if {"savings", "accounts"} <= {word.lower() for word in piece.split()}
        ]
        assert best == [MENU_LINE]

    def test_a_fee_question_over_only_headings_abstains(self) -> None:
        """Requirement 3: unrelated product headings must not answer a fee question."""
        headings = _evidence(
            "Debit Card Charges And Related Services",
            "Savings Account Current Account NRI Accounts Debit Card",
            "Payment And Collection Services",
        )
        draft = _draft(FEE_QUESTION, headings)
        assert draft.claims == (), [claim.text for claim in draft.claims]


#: The site footer, verbatim from the same document. Twenty-three lines, no
#: sentence among them. Found by the customer benchmark, answering
#: "What is the interest rate on a personal loan?".
FOOTER_SITEMAP = (
    "AU Refer-A-Friend\n"
    "AU 0101 Business App\n"
    "Premium Banking\n"
    "AU Royale\n"
    "AU Platinum\n"
    "AU Royale World\n"
    "AU Royale Salary\n"
    "AU Royale Business Program\n"
    "Personal Banking\n"
    "Savings Account\n"
    "Salary Account\n"
    "Current Account\n"
    "Fixed Deposits\n"
    "Recurring Deposit\n"
    "Cards\n"
    "Credit Card\n"
    "Debit Card\n"
    "Commercial Credit Cards\n"
    "Interest Rates\n"
    "Savings Account Interest Rates\n"
    "Fixed Deposit Interest Rates\n"
    "Bulk FD Interest Rate\n"
    "RD Interest Rates"
)


class TestRejectedLinesAreNotReassembled:
    """A passage judged line by line does not get a second hearing as a block.

    The whole-passage fallback in `_sentences` exists for a line too short to
    split. It used to run whenever nothing survived the per-line filter, which
    meant a chunk whose every line had just been rejected was handed back
    intact -- and the reassembled block escaped the furniture test only
    because the product name "AU 0101" contains digits.
    """

    def test_every_line_is_rejected_on_its_own(self) -> None:
        kept = [
            line
            for line in FOOTER_SITEMAP.split("\n")
            if len(line) >= 25 and not is_page_furniture(line)
        ]
        assert kept == []

    def test_the_block_is_not_offered_as_a_claim(self) -> None:
        assert _sentences(FOOTER_SITEMAP) == []

    def test_a_loan_rate_question_over_the_footer_abstains(self) -> None:
        draft = _draft("What is the interest rate on a personal loan?", _evidence(FOOTER_SITEMAP))
        assert draft.claims == (), [claim.text for claim in draft.claims]

    def test_a_digit_in_a_product_name_does_not_rescue_it(self) -> None:
        """Why the furniture test alone could not catch this one."""
        assert not is_page_furniture(FOOTER_SITEMAP.strip())

    def test_a_single_unsplit_line_still_falls_back(self) -> None:
        """The fallback must keep doing the job it was added for."""
        assert _sentences("Annual fee 199 plus GST") == ["Annual fee 199 plus GST"]


class TestRealProductEvidenceStillAnswers:
    def test_a_line_naming_a_variant_is_not_furniture(self) -> None:
        for line in VARIANT_LINES:
            assert not is_page_furniture(line), line

    def test_a_named_variant_question_answers_with_a_citation(self) -> None:
        """Requirement 2: evidence that identifies the product is answerable."""
        evidence = _evidence(
            "The Imperial Savings Account requires a monthly average balance " "of 10 lakhs.",
            "The Shakti Savings Account requires a monthly average balance of 5000.",
        )
        by_id = {item.chunk_id: item for item in evidence}
        draft = _draft("What is the minimum balance for the Imperial Savings Account?", evidence)
        assert draft.claims, "evidence naming the variant should answer"
        for claim in draft.claims:
            assert claim.chunk_ids, f"uncited claim: {claim.text}"
            cited = [by_id[chunk_id] for chunk_id in claim.chunk_ids]
            assert any(claim.text in item.content for item in cited)
        # The variant actually asked about, not the other one.
        assert any("Imperial" in claim.text for claim in draft.claims)

    def test_multiple_sources_each_keep_their_own_citation(self) -> None:
        """Requirement 5: two product sources, two correctly attributed claims."""
        evidence = _evidence(
            "The Imperial Savings Account requires a monthly average balance " "of 10 lakhs.",
            "The Shakti Savings Account requires a monthly average balance of 5000.",
        )
        by_id = {item.chunk_id: item for item in evidence}
        draft = _draft(
            "Compare the minimum balance of the Imperial Savings Account and "
            "the Shakti Savings Account",
            evidence,
        )
        assert len(draft.claims) >= 2

        for claim in draft.claims:
            cited = [by_id[chunk_id] for chunk_id in claim.chunk_ids]
            assert cited, f"uncited claim: {claim.text}"
            # The citation must point at the document the sentence came from,
            # not merely at some document in the evidence set.
            assert any(
                claim.text in item.content for item in cited
            ), f"{claim.text!r} was attributed to a chunk that does not contain it"

    def test_a_fee_answer_is_unaffected(self) -> None:
        """The demo's main flow must not be collateral damage."""
        evidence = _evidence("Debit Card Charges\nThe annual debit card fee is Rs. 199 plus GST.")
        draft = _draft(FEE_QUESTION, evidence)
        assert any("199" in claim.text for claim in draft.claims), [
            claim.text for claim in draft.claims
        ]


class TestWhatRemovingTheMenuCosts:
    """Honest about where this leaves the question that started it.

    With the menu gone, "What savings accounts do you offer?" abstains, and it
    abstains even against evidence that names real account variants. That is
    the safe direction and it is the behaviour the requirement asks for, but
    it is a loss rather than a win, so it is written down rather than left for
    someone to discover in a demo.

    The cause is in `relevance.py`, not here, and it is two things at once:

    * A question of this shape carries a verb -- `offer` -- that no document
      ever uses, because documents list products rather than offering them.
      It is counted in coverage and it can never be matched.
    * Token matching is exact, so the question's `accounts` and a document's
      `Savings Account` are unrelated words.

    Together a genuine product line covers one of the question's three terms
    where two are required. Folding plurals was tried as a fix and reverted:
    it made this pass, and in doing so it readmitted the *other* chrome in the
    same chunk -- "Download PDF for all Savings Account service fees and
    charges" became the answer instead -- while leaving the deeper problem
    that when every retrieved passage is on-topic, the only discriminating
    term left is the absent verb.
    """

    def test_bare_product_discovery_abstains_even_with_real_variants(self) -> None:
        evidence = _evidence(
            "The Imperial Savings Account requires a monthly average balance " "of 10 lakhs.",
            "The Shakti Savings Account requires a monthly average balance of 5000.",
        )
        draft = _draft(SAVINGS_QUESTION, evidence)
        assert draft.claims == (), [claim.text for claim in draft.claims]

    def test_the_same_evidence_answers_when_the_variant_is_named(self) -> None:
        """Proof the evidence is fine and the question shape is what fails."""
        evidence = _evidence(
            "The Imperial Savings Account requires a monthly average balance " "of 10 lakhs.",
            "The Shakti Savings Account requires a monthly average balance of 5000.",
        )
        draft = _draft("What balance does the Imperial Savings Account require?", evidence)
        assert draft.claims


class TestACitationMustSupportItsClaim:
    """Requirement 4: shared keywords are not support."""

    def test_a_figure_absent_from_the_cited_chunk_is_rejected(self) -> None:
        evidence = _evidence(
            "The annual debit card fee is Rs. 199 plus GST for the Classic variant."
        )
        by_id = {item.chunk_id: item for item in evidence}
        # Same subject, same keywords, different number.
        draft = DraftClaim(
            text="The annual debit card fee is Rs. 299 plus GST.",
            chunk_ids=(evidence[0].chunk_id,),
        )
        result = verify_claim(draft, by_id)
        assert not result.supported
        assert result.reason == RejectionReason.UNSUPPORTED_FACT

    def test_a_chunk_outside_the_retrieved_set_is_rejected(self) -> None:
        evidence = _evidence("The annual debit card fee is Rs. 199 plus GST.")
        by_id = {item.chunk_id: item for item in evidence}
        draft = DraftClaim(text="The annual debit card fee is Rs. 199.", chunk_ids=(uuid.uuid4(),))
        result = verify_claim(draft, by_id)
        assert not result.supported
        assert result.reason == RejectionReason.UNKNOWN_CHUNK


class TestTheRuleDoesNotEatContent:
    @pytest.mark.parametrize(
        "line",
        [
            # Any figure at all means the line is carrying data.
            "Service Fee applicable from 5th Apr 2026",
            "Savings Account Minimum Balance 5000",
            # Sentence punctuation means it is composing a thought.
            "Fees mentioned are exclusive of GST.",
            "Terms and conditions as per respective product will apply.",
            "The annual debit card fee is Rs. 199.",
            # A lowercase content word means it reads as prose.
            "Download PDF for all Savings Account service fees and charges",
            "pdf-icon Imperial Savings Account",
            # Devanagari has no letter case, so the rule must not fire.
            "शुल्क सेवा शर्तें नियम",
            "बचत खाता चालू खाता एनआरआई खाता",
        ],
    )
    def test_content_survives(self, line: str) -> None:
        assert not is_page_furniture(line)

    @pytest.mark.parametrize(
        "line",
        [
            MENU_LINE,
            "Payment And Collection Services",
            "Eligibility Criteria - Minimum Balance Requirement",
            "Savings Account Interest Rates",
            "Terms & Conditions Of Service",
            "AU Royale Business Program",
        ],
    )
    def test_labels_are_rejected(self, line: str) -> None:
        assert is_page_furniture(line)

    def test_an_empty_or_unjudgeable_line_is_left_alone(self) -> None:
        assert not is_page_furniture("")
        assert not is_page_furniture("   ")
        assert not is_page_furniture("Charges")  # one word, below the floor anyway
        assert not is_page_furniture("and of the")  # function words only
