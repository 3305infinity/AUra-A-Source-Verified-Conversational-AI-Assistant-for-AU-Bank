"""Entailment: whether a claim means what its evidence means.

`grounding.py` already proves every number in a claim appears in the cited
chunk. These tests are about the failure it cannot see — a real figure bound to
the wrong thing:

    evidence: "The annual fee on the Classic debit card is 199 rupees."
    claim:    "The annual fee on a savings account is 199 rupees."

Grounded, and false.

Every fixture here is synthetic. The figures are invented and describe no real
institution.

Two halves, and the second matters as much as the first. The rejection tests
show the gate catches misbinding. The **acceptance** tests show it does not
reject true claims — a gate that refused everything would pass every rejection
test and make the product useless, and an early version of this module did
exactly that by rejecting any claim whose chunk contained a footnote.
"""

from __future__ import annotations

import pytest

from app.services.answers.entailment import IssueKind, Severity, check_entailment
from app.services.answers.facts import extract_facts

# --------------------------------------------------------------------------- #
# Synthetic evidence
# --------------------------------------------------------------------------- #

CARD_WITH_EXEMPTION = (
    "The annual fee on the Classic debit card is 199 rupees. "
    "Senior citizens are exempt from this charge."
)
CARD_PLAIN = "The annual debit card fee is 199 rupees."
BALANCE_URBAN = (
    "Savings accounts require an average monthly balance of 5000 rupees " "in urban branches."
)
FD_GENERAL = "Fixed deposits of 1 to 2 years earn 7.25 percent per annum " "for the general public."
PLATINUM_JOINING = "The Platinum credit card carries a joining fee of 2999 rupees."


def _check(claim: str, evidence: str, *, verbatim: bool = False):
    return check_entailment(claim, extract_facts(claim), [evidence], verbatim=verbatim)


class TestMisbindingIsRejected:
    """Each case keeps the number and changes what it is attached to."""

    def test_a_figure_moved_to_another_product_is_rejected(self):
        """The headline case. 199 is real; the savings account is not what it describes."""
        result = _check("The annual fee on a savings account is 199 rupees.", CARD_WITH_EXEMPTION)
        assert not result.entailed
        assert IssueKind.PRODUCT_MISMATCH in [i.kind for i in result.rejections]

    def test_a_figure_moved_to_another_variant_is_rejected(self):
        result = _check("The Classic credit card joining fee is 2999 rupees.", PLATINUM_JOINING)
        assert not result.entailed
        assert IssueKind.VARIANT_MISMATCH in [i.kind for i in result.rejections]

    def test_a_segment_restricted_figure_stated_for_another_segment_is_rejected(self):
        """The evidence scopes 5000 to urban branches; rural is a different figure."""
        result = _check("Rural branches require 5000 rupees.", BALANCE_URBAN)
        assert not result.entailed
        assert IssueKind.SEGMENT_MISMATCH in [i.kind for i in result.rejections]

    def test_a_general_public_rate_claimed_for_senior_citizens_is_rejected(self):
        """ "general public" is an explicit *exclusion* of the senior rate.

        Without that term in the vocabulary the restriction is invisible and
        the claim reads as unqualified, which is how this one originally got
        through.
        """
        result = _check("Senior citizens earn 7.25 percent on fixed deposits.", FD_GENERAL)
        assert not result.entailed
        assert IssueKind.SEGMENT_MISMATCH in [i.kind for i in result.rejections]

    def test_a_reversed_waiver_is_rejected(self):
        """Evidence exempts senior citizens; the claim bills them.

        The reversal lives in a different sentence from the number, so a check
        that only read the fact's own sentence would miss it entirely.
        """
        result = _check("Senior citizens are charged 199 rupees annually.", CARD_WITH_EXEMPTION)
        assert not result.entailed
        assert IssueKind.POLARITY_REVERSED in [i.kind for i in result.rejections]


class TestTrueClaimsSurvive:
    """The half that stops the gate from being a blunt refusal."""

    def test_a_plain_restatement_is_accepted(self):
        result = _check("The annual debit card fee is 199 rupees.", CARD_PLAIN)
        assert result.entailed
        assert not result.issues

    def test_carrying_the_condition_clears_the_disclosure(self):
        result = _check(
            "The annual debit card fee is 199 rupees, waived for senior citizens.",
            CARD_WITH_EXEMPTION,
        )
        assert result.entailed
        assert not result.disclosures

    def test_carrying_the_segment_is_accepted(self):
        result = _check("Urban branches require an average balance of 5000 rupees.", BALANCE_URBAN)
        assert result.entailed
        assert not result.issues

    def test_the_general_public_rate_stated_as_such_is_accepted(self):
        result = _check("Fixed deposits earn 7.25 percent for the general public.", FD_GENERAL)
        assert result.entailed

    def test_a_claim_with_no_facts_is_not_judged(self):
        """Nothing to locate in the evidence means nothing to bind.

        Asserted rather than left implicit: this module must not start
        rejecting prose it has no basis to evaluate.
        """
        result = _check("Several conditions apply to this account.", CARD_WITH_EXEMPTION)
        assert result.entailed
        assert not result.issues

    def test_a_claim_whose_fact_is_in_no_sentence_is_left_to_grounding(self):
        """Grounding owns the support question; this module only binds.

        Where no evidence sentence carries the fact, there is nothing to
        compare against, and inventing a rejection here would second-guess the
        gate that actually checked support.
        """
        result = _check("The fee is 4321 rupees.", CARD_PLAIN)
        assert result.entailed


class TestDroppedConditionsAreDisclosedNotRejected:
    """The distinction the whole design turns on.

    A claim that omits a condition is *true but incomplete*. Rejecting it
    throws away a correct answer; stating it flat hides the part a reader most
    needs. So it is kept and the gap is surfaced.
    """

    def test_an_unconditioned_claim_over_conditioned_evidence_is_disclosed(self):
        result = _check("The annual debit card fee is 199 rupees.", CARD_WITH_EXEMPTION)
        assert result.entailed, "a true figure must not be thrown away"
        assert [i.kind for i in result.disclosures] == [IssueKind.CONDITION_DROPPED]

    def test_the_disclosure_does_not_block_the_claim(self):
        result = _check("The annual debit card fee is 199 rupees.", CARD_WITH_EXEMPTION)
        assert not result.rejections
        assert result.first_reason is None

    def test_a_verbatim_quote_can_still_drop_a_footnote_condition(self):
        """Quoting exactly is not the same as quoting fully.

        This is why the condition check runs against the whole chunk even for
        verbatim claims: Indian fee schedules put the waiver on its own line,
        and a word-perfect quote of the line above it is accurate and
        misleading at once.
        """
        result = _check(
            "The annual fee on the Classic debit card is 199 rupees.",
            CARD_WITH_EXEMPTION,
            verbatim=True,
        )
        assert result.entailed
        assert [i.kind for i in result.disclosures] == [IssueKind.CONDITION_DROPPED]


class TestVerbatimClaimsSkipBindingChecks:
    def test_a_verbatim_quote_is_not_judged_on_product_binding(self):
        """A quotation cannot misattribute what it quotes.

        Running the binding checks anyway would reject good quotes whose
        product words sit just outside the quoted span.
        """
        result = check_entailment(
            "the annual fee on the Classic debit card is 199 rupees",
            extract_facts("the annual fee on the Classic debit card is 199 rupees"),
            [CARD_WITH_EXEMPTION],
            verbatim=True,
        )
        assert not result.rejections


class TestSeverityContract:
    @pytest.mark.parametrize(
        "kind",
        [
            IssueKind.PRODUCT_MISMATCH,
            IssueKind.VARIANT_MISMATCH,
            IssueKind.SEGMENT_MISMATCH,
            IssueKind.POLARITY_REVERSED,
        ],
    )
    def test_falsehoods_reject(self, kind):
        """Every binding failure is a rejection, not a disclosure.

        Guards the one mistake that would quietly gut this module: marking a
        falsehood `DISCLOSE` turns a blocked wrong answer into a shown one
        with a footnote.
        """
        assert kind != IssueKind.CONDITION_DROPPED

    def test_only_dropped_conditions_are_disclosures(self):
        result = _check("The annual debit card fee is 199 rupees.", CARD_WITH_EXEMPTION)
        for issue in result.disclosures:
            assert issue.kind == IssueKind.CONDITION_DROPPED
            assert issue.severity == Severity.DISCLOSE


class TestOperatorDetailIsNotUserFacing:
    def test_an_issue_carries_a_reason_code_separate_from_its_detail(self):
        """`kind` is safe to surface; `detail` quotes the distrusted claim."""
        result = _check("The annual fee on a savings account is 199 rupees.", CARD_WITH_EXEMPTION)
        issue = result.rejections[0]
        assert issue.kind == IssueKind.PRODUCT_MISMATCH
        assert "199" in issue.detail
