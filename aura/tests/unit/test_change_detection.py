"""Deciding what kind of change a re-crawl found.

The failure mode this protects is subtle and expensive: a categoriser that
calls every edit a rate change produces a change feed nobody reads, and the one
night the savings rate actually moves it is buried among fifty marketing
tweaks. The brief says so directly — "do not assume every textual change is
financially important" — so the tests are mostly about what must *not* be
reported as material.
"""

from __future__ import annotations

from app.db.models import ChangeCategory
from app.services.ingestion.changes import categorise_change


class TestMaterialChanges:
    def test_a_moved_rate_is_a_rate_change(self):
        verdict = categorise_change(
            "Savings account interest rate is 7.25% p.a.",
            "Savings account interest rate is 7.50% p.a.",
        )
        assert ChangeCategory.RATE_CHANGED in verdict.categories
        assert verdict.material

    def test_the_evidence_names_the_numbers(self):
        """A change record that cannot say what moved is not evidence."""
        verdict = categorise_change("Rate is 7.25%", "Rate is 7.5%")
        rates = verdict.details["rates"]
        assert "7.25" in rates["removed"]
        assert "7.5" in rates["added"]

    def test_a_changed_fee_is_a_fee_change(self):
        verdict = categorise_change(
            "Annual maintenance fee: Rs. 250",
            "Annual maintenance fee: Rs. 400",
        )
        assert ChangeCategory.FEE_CHANGED in verdict.categories
        assert verdict.material

    def test_rupee_spellings_are_treated_alike(self):
        """The pages mix ₹, Rs. and INR; a spelling change is not a fee change."""
        verdict = categorise_change(
            "Annual fee: Rs. 250",
            "Annual fee: ₹250",
        )
        assert ChangeCategory.FEE_CHANGED not in verdict.categories

    def test_a_new_effective_date_is_flagged(self):
        verdict = categorise_change(
            "Rates w.e.f. 01.01.2026 apply.",
            "Rates w.e.f. 01.04.2026 apply.",
        )
        assert ChangeCategory.EFFECTIVE_DATE_CHANGED in verdict.categories
        assert verdict.material

    def test_changed_eligibility_wording_is_flagged(self):
        verdict = categorise_change(
            "Eligibility: minimum age 21 years.",
            "Eligibility: minimum age 18 years.",
        )
        assert ChangeCategory.ELIGIBILITY_CHANGED in verdict.categories
        assert verdict.material

    def test_a_changed_table_row_is_detected(self):
        verdict = categorise_change(
            "Tenure: 1 year | Rate: 7.00%\nTenure: 2 years | Rate: 7.25%",
            "Tenure: 1 year | Rate: 7.00%\nTenure: 2 years | Rate: 7.60%",
        )
        assert ChangeCategory.TABLE_CHANGED in verdict.categories


class TestNoiseIsNotMaterial:
    """The half that keeps the change feed readable."""

    def test_rewritten_prose_is_editorial(self):
        verdict = categorise_change(
            "We offer a savings account for your everyday needs.",
            "Our savings account is designed for your everyday banking.",
        )
        assert verdict.categories == (ChangeCategory.EDITORIAL,)
        assert not verdict.material

    def test_a_trailing_zero_is_not_a_rate_change(self):
        """`7.5%` and `7.50%` are the same rate written two ways."""
        verdict = categorise_change("Rate is 7.5% p.a.", "Rate is 7.50% p.a.")
        assert ChangeCategory.RATE_CHANGED not in verdict.categories

    def test_reflowed_whitespace_in_a_table_is_not_a_table_change(self):
        verdict = categorise_change(
            "Tenure: 1 year | Rate: 7.00%",
            "Tenure:  1 year   |   Rate: 7.00%",
        )
        assert ChangeCategory.TABLE_CHANGED not in verdict.categories

    def test_an_edited_example_amount_is_not_a_fee_change(self):
        """A loan page changing its worked example must not read as a fee
        change — nothing on a line about fees moved."""
        verdict = categorise_change(
            "For example, borrow Rs. 500000 over five years.",
            "For example, borrow Rs. 600000 over five years.",
        )
        assert ChangeCategory.FEE_CHANGED not in verdict.categories
        assert not verdict.material

    def test_an_unclassifiable_change_says_so_rather_than_guessing(self):
        verdict = categorise_change("Alpha beta.", "Gamma delta.")
        assert verdict.primary is ChangeCategory.EDITORIAL
        assert "note" in verdict.details


class TestRecordsStayFreeOfPageContent:
    def test_eligibility_evidence_is_counts_not_text(self):
        """A change record must not become a copy of the source page."""
        verdict = categorise_change(
            "Eligibility: resident individuals with a CIBIL score above 700.",
            "Eligibility: resident individuals with a CIBIL score above 750.",
        )
        evidence = verdict.details["eligibility"]
        assert set(evidence) == {"added_count", "removed_count"}
        assert "CIBIL" not in str(evidence)
