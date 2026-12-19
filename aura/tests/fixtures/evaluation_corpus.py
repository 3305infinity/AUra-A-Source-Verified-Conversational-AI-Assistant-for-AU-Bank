"""Additional synthetic corpora for the evaluation dataset.

INVENTED TEST DATA, NOT AU BANK CONTENT. Same fictional institution as the
rest of `tests/fixtures/`: "Testbank", which does not exist. Every figure,
date, product name and condition below was written for this evaluation and
describes nothing real.

Why a new file rather than additions to `answer_corpus.py`: the corpora there
each exist to isolate one answer-layer behaviour, and the tests that use them
assert against their exact contents. These exist to give the evaluation
dataset coverage of product categories Request W names — recurring deposits,
credit cards, loan charges, and a policy that changed on a stated date — which
is a different job. Keeping them apart means widening evaluation coverage can
never alter what an existing test is measuring.

Two deliberate properties, because an evaluation corpus that is uniformly
clean measures nothing interesting:

* `RECURRING_DEPOSIT_DOCUMENTS` states a rate for one tenure band only. A
  question about another band has to abstain rather than interpolate.
* `CREDIT_CARD_DOCUMENTS` attaches the waiver to a spend condition, which is
  the case where a true figure becomes a false answer once the condition is
  dropped.
"""

from __future__ import annotations

from tests.fixtures.synthetic_corpus import (
    FICTIONAL_BANK,
    SyntheticChunk,
    SyntheticDocument,
)

__all__ = [
    "CREDIT_CARD_DOCUMENTS",
    "LOAN_CHARGE_DOCUMENTS",
    "POLICY_CHANGE_DOCUMENTS",
    "RECURRING_DEPOSIT_DOCUMENTS",
]


#: Recurring deposits. One tenure band only, on purpose.
RECURRING_DEPOSIT_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="recurring-deposit",
        title=f"{FICTIONAL_BANK} Recurring Deposit Terms (synthetic)",
        source_url="https://testbank.invalid/recurring-deposit",
        chunks=(
            SyntheticChunk(
                key="rd-rate-12m",
                section_title="Recurring Deposit Interest Rates",
                content=(
                    "A recurring deposit of 12 months earns interest at 6.25 percent "
                    "per annum. The minimum monthly instalment is 500 rupees."
                ),
            ),
            SyntheticChunk(
                key="rd-missed-instalment",
                section_title="Missed Instalments",
                content=(
                    "Where a monthly instalment is not paid on the due date, a charge "
                    "of 10 rupees for every 1,000 rupees of instalment is recovered "
                    "at the time of maturity."
                ),
            ),
        ),
    ),
)


#: A credit card whose annual fee is waived only on a spend condition.
CREDIT_CARD_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="credit-card-terms",
        title=f"{FICTIONAL_BANK} Credit Card Terms (synthetic)",
        source_url="https://testbank.invalid/credit-card",
        chunks=(
            SyntheticChunk(
                key="cc-annual-fee",
                section_title="Annual Fee",
                content=(
                    "The annual fee on the Testbank Everyday credit card is 499 rupees "
                    "plus applicable taxes. The fee is waived from the second year "
                    "where annual spends reach 50,000 rupees."
                ),
            ),
            SyntheticChunk(
                key="cc-cash-advance",
                section_title="Cash Advance",
                content=(
                    "A cash advance on the credit card attracts a transaction charge "
                    "of 2.5 percent of the amount withdrawn, subject to a minimum of "
                    "300 rupees. Interest accrues from the date of withdrawal."
                ),
            ),
        ),
    ),
)


#: Loan charges, separate from the eligibility corpus in `assistant_corpus`.
LOAN_CHARGE_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="personal-loan-charges",
        title=f"{FICTIONAL_BANK} Personal Loan Charges (synthetic)",
        source_url="https://testbank.invalid/personal-loan-charges",
        chunks=(
            SyntheticChunk(
                key="loan-processing-fee",
                section_title="Processing Fee",
                content=(
                    "The processing fee on a personal loan is 2 percent of the "
                    "sanctioned amount, subject to a minimum of 1,500 rupees and a "
                    "maximum of 10,000 rupees."
                ),
            ),
            SyntheticChunk(
                key="loan-foreclosure",
                section_title="Foreclosure",
                content=(
                    "A personal loan may be foreclosed after 12 monthly instalments "
                    "have been paid. The foreclosure charge is 4 percent of the "
                    "outstanding principal."
                ),
            ),
        ),
    ),
)


#: One policy, stated twice with explicit effective dates. Unlike
#: `DATED_DOCUMENTS` in `answer_corpus.py`, both passages name their own
#: effective period in the text, so an answer can resolve them correctly
#: instead of being obliged to report a contradiction.
POLICY_CHANGE_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="atm-policy-old",
        title=f"{FICTIONAL_BANK} ATM Usage Policy until March 2026 (synthetic)",
        source_url="https://testbank.invalid/atm-policy-2025",
        chunks=(
            SyntheticChunk(
                key="atm-free-old",
                section_title="Free ATM Transactions until 31 March 2026",
                content=(
                    "Until 31 March 2026, five free transactions a month are available "
                    "at Testbank ATMs. Each transaction beyond that is charged 20 "
                    "rupees."
                ),
            ),
        ),
    ),
    SyntheticDocument(
        key="atm-policy-new",
        title=f"{FICTIONAL_BANK} ATM Usage Policy from April 2026 (synthetic)",
        source_url="https://testbank.invalid/atm-policy-2026",
        chunks=(
            SyntheticChunk(
                key="atm-free-new",
                section_title="Free ATM Transactions with effect from 1 April 2026",
                content=(
                    "With effect from 1 April 2026, three free transactions a month "
                    "are available at Testbank ATMs. Each transaction beyond that is "
                    "charged 23 rupees."
                ),
            ),
        ),
    ),
)
