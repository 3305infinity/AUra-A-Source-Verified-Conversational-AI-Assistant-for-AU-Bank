"""Conflict detection, and — more importantly — conflict restraint.

Roughly half this file asserts that nothing is reported. That ratio is
deliberate. A real banking corpus is full of numbers that differ legitimately:
variants, segments, conditions, effective periods. A detector that fires on
those produces a report nobody reads, and the one genuine contradiction is
lost in the noise.

So the tests pair each true-positive with the false-positives it most
resembles — 199 vs 299 for the same card is a conflict; 199 vs 749 for Classic
vs Platinum is not, and the only difference is one word in the text.

All content is synthetic and describes a fictional bank.
"""

from __future__ import annotations

import uuid
from datetime import date

from app.services.answers.base import Citation, Claim
from app.services.answers.conflicts import detect_conflicts
from app.services.answers.facts import extract_facts


def claim(
    text: str,
    *,
    effective: date | None = None,
    url: str = "https://testbank.invalid/a",
) -> Claim:
    return Claim(
        text=text,
        citations=(
            Citation(
                chunk_id=uuid.uuid4(),
                document_id=uuid.uuid4(),
                document_title="Testbank Charges (synthetic)",
                source_url=url,
                effective_date=effective,
            ),
        ),
        facts=extract_facts(text),
    )


class TestGenuineConflicts:
    def test_two_different_fees_for_the_same_charge_conflict(self) -> None:
        conflicts = detect_conflicts(
            (
                claim("The annual maintenance fee on the debit card is 199 rupees."),
                claim("The annual maintenance fee on the debit card is 299 rupees."),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].subject == "annual fee"
        assert conflicts[0].date_separated is False

    def test_two_different_rates_conflict(self) -> None:
        conflicts = detect_conflicts(
            (
                claim("The interest rate on fixed deposits is 6.5% per annum."),
                claim("The interest rate on fixed deposits is 7.5% per annum."),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].subject == "interest rate"

    def test_two_different_tenures_conflict(self) -> None:
        """DURATION is declared comparable, so it must actually be compared.

        Tenure contradictions matter as much as fee ones: a deposit quoted at
        both 12 and 24 months has a maturity date the customer cannot predict.
        """
        conflicts = detect_conflicts(
            (
                claim("The tenure for this fixed deposit is 12 months."),
                claim("The tenure for this fixed deposit is 24 months."),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].subject == "tenure"
        assert conflicts[0].kind == "tenure or period"

    def test_two_different_eligibility_ages_conflict(self) -> None:
        """AGE is declared comparable, so it must actually be compared."""
        conflicts = detect_conflicts(
            (
                claim("The applicant must be 21 years of age."),
                claim("The applicant must be 18 years of age."),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].subject == "eligibility age"
        assert conflicts[0].kind == "eligibility age"

    def test_both_competing_claims_are_returned_with_citations(self) -> None:
        """The report shows the disagreement rather than resolving it, so a
        reader can go and look at both documents."""
        conflicts = detect_conflicts(
            (
                claim("The annual fee is 199 rupees.", url="https://testbank.invalid/a"),
                claim("The annual fee is 299 rupees.", url="https://testbank.invalid/b"),
            )
        )
        urls = {c.citations[0].source_url for c in conflicts[0].claims}
        assert urls == {"https://testbank.invalid/a", "https://testbank.invalid/b"}

    def test_the_explanation_does_not_pick_a_winner(self) -> None:
        conflicts = detect_conflicts(
            (
                claim("The annual fee is 199 rupees."),
                claim("The annual fee is 299 rupees."),
            )
        )
        explanation = conflicts[0].explanation.lower()
        assert "199" in explanation and "299" in explanation
        assert "correct" not in explanation


class TestRestraint:
    """Differences that are supposed to differ."""

    def test_two_different_products_do_not_conflict(self) -> None:
        """Found by the evaluation dataset, not by reading the code.

        Asked to compare the annual fee on two accounts, AUra reported
        CONFLICTING_EVIDENCE: both statements are about an annual fee, neither
        names a card variant or a customer segment, and the figures differ. The
        only thing separating them is the product, which the detector did not
        look at.

        Comparing two products is something users ask for constantly, and the
        answer to it cannot be "these sources disagree".
        """
        assert (
            detect_conflicts(
                (
                    claim("The annual fee on the savings account is 250 rupees."),
                    claim("The annual fee on the current account is 750 rupees."),
                )
            )
            == ()
        )

    def test_a_claim_naming_no_product_still_conflicts(self) -> None:
        """Silence about the product is not evidence of a different one.

        Fee schedules are full of terse lines that name a charge and a figure
        and nothing else. Treating "no product named" as its own product would
        suppress exactly the contradictions this module exists to find.
        """
        conflicts = detect_conflicts(
            (
                claim("The annual maintenance fee is 199 rupees."),
                claim("The annual maintenance fee is 299 rupees."),
            )
        )
        assert len(conflicts) == 1

    def test_different_card_variants_do_not_conflict(self) -> None:
        assert (
            detect_conflicts(
                (
                    claim("The Classic debit card annual fee is 199 rupees."),
                    claim("The Platinum debit card annual fee is 749 rupees."),
                )
            )
            == ()
        )

    def test_different_customer_segments_do_not_conflict(self) -> None:
        assert (
            detect_conflicts(
                (
                    claim("Fixed deposits earn interest at 6.5% per annum."),
                    claim("Senior citizens aged 60 and above earn interest at 7.0% per annum."),
                )
            )
            == ()
        )

    def test_different_charges_do_not_conflict(self) -> None:
        """An annual fee and a replacement charge are different things, and
        there is no reason they should match."""
        assert (
            detect_conflicts(
                (
                    claim("The annual maintenance fee is 199 rupees."),
                    claim("A replacement debit card is issued at a charge of 250 rupees."),
                )
            )
            == ()
        )

    def test_a_conditional_waiver_does_not_conflict_with_the_base_fee(self) -> None:
        assert (
            detect_conflicts(
                (
                    claim("The annual maintenance fee is 199 rupees."),
                    claim(
                        "The annual maintenance fee is waived in the first year, "
                        "making it 0 rupees for salary accounts."
                    ),
                )
            )
            == ()
        )

    def test_different_tenures_for_different_variants_do_not_conflict(self) -> None:
        """The restraint pairing for the tenure true-positive above.

        Same subject, same kind, different values — and legitimate, because a
        product variant explains the difference.
        """
        conflicts = detect_conflicts(
            (
                claim("The tenure for this fixed deposit is 12 months."),
                claim("The tenure for the Platinum fixed deposit is 24 months."),
            )
        )
        assert conflicts == ()

    def test_different_eligibility_ages_for_different_segments_do_not_conflict(
        self,
    ) -> None:
        """The restraint pairing for the eligibility-age true-positive above.

        A senior-citizen minimum age sitting beside the general one is how
        eligibility tables are written, not a contradiction.
        """
        conflicts = detect_conflicts(
            (
                claim("The applicant must be 21 years of age."),
                claim("A senior citizen applicant must be 60 years of age."),
            )
        )
        assert conflicts == ()

    def test_the_same_value_stated_twice_does_not_conflict(self) -> None:
        assert (
            detect_conflicts(
                (
                    claim("The annual fee is 199 rupees."),
                    claim("An annual fee of Rs 199 applies to the debit card."),
                )
            )
            == ()
        )

    def test_different_kinds_do_not_conflict(self) -> None:
        """A fee and a rate are not comparable even as bare numbers."""
        assert (
            detect_conflicts(
                (
                    claim("The annual fee is 199 rupees."),
                    claim("The interest rate is 199%."),
                )
            )
            == ()
        )

    def test_a_single_claim_cannot_conflict(self) -> None:
        assert detect_conflicts((claim("The annual fee is 199 rupees."),)) == ()

    def test_claims_without_an_identifiable_subject_are_not_compared(self) -> None:
        """Two bare numbers with no vocabulary to say what they describe."""
        assert detect_conflicts((claim("It is 199 rupees."), claim("It is 299 rupees."))) == ()


class TestEffectiveDates:
    def test_different_effective_dates_are_flagged_not_resolved(self) -> None:
        """The newer document is NOT assumed to win. Which version applies is
        a policy question about the source, and silently picking the later
        date would answer it without authority."""
        conflicts = detect_conflicts(
            (
                claim("The annual fee is 149 rupees.", effective=date(2025, 4, 1)),
                claim("The annual fee is 199 rupees.", effective=date(2026, 4, 1)),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].date_separated is True
        assert "does not assume" in conflicts[0].explanation

    def test_a_dated_conflict_still_surfaces_both_values(self) -> None:
        conflicts = detect_conflicts(
            (
                claim("The annual fee is 149 rupees.", effective=date(2025, 4, 1)),
                claim("The annual fee is 199 rupees.", effective=date(2026, 4, 1)),
            )
        )
        assert "149" in conflicts[0].explanation
        assert "199" in conflicts[0].explanation

    def test_identical_dates_are_not_treated_as_separating(self) -> None:
        conflicts = detect_conflicts(
            (
                claim("The annual fee is 149 rupees.", effective=date(2026, 4, 1)),
                claim("The annual fee is 199 rupees.", effective=date(2026, 4, 1)),
            )
        )
        assert len(conflicts) == 1
        assert conflicts[0].date_separated is False


class TestHindi:
    def test_a_hindi_and_english_statement_of_the_same_fee_do_not_conflict(self) -> None:
        """Same number, two scripts. Flagging this would make every bilingual
        corpus look self-contradictory."""
        assert (
            detect_conflicts(
                (
                    claim("The annual fee is 199 rupees."),
                    claim("वार्षिक शुल्क 199 रुपये है।"),
                )
            )
            == ()
        )
