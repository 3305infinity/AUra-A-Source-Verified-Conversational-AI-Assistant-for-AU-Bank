"""Synthetic documents for the assistant workflows.

A separate file from `answer_corpus.py` so the Request N fixtures stay exactly
as the answer tests rely on them. Everything here describes the same fictional
Testbank and exists to exercise routing and workflow shaping, not retrieval
quality.

The comparison corpus is the interesting one. It states the fee for **both**
products and the minimum balance for only **one**, deliberately: a comparison
table must show the missing cell as unavailable rather than borrowing the
other product's figure, and a corpus where every cell is fillable cannot catch
that.
"""

from __future__ import annotations

from tests.fixtures.synthetic_corpus import (
    FICTIONAL_BANK,
    SyntheticChunk,
    SyntheticDocument,
)

__all__ = [
    "COMPARISON_DOCUMENTS",
    "ELIGIBILITY_DOCUMENTS",
    "PRODUCT_DOCUMENTS",
]


#: Two products, each with a fee; only the savings account states a minimum
#: balance. The current account's minimum-balance cell must come back empty.
COMPARISON_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="savings-terms",
        title=f"{FICTIONAL_BANK} Savings Account Terms (synthetic)",
        source_url="https://testbank.invalid/savings",
        chunks=(
            SyntheticChunk(
                key="savings-fee",
                section_title="Charges",
                content="The annual fee on the savings account is 250 rupees.",
            ),
            SyntheticChunk(
                key="savings-balance",
                section_title="Balance",
                content=("The savings account requires a minimum balance of 5000 rupees."),
            ),
        ),
    ),
    SyntheticDocument(
        key="current-terms",
        title=f"{FICTIONAL_BANK} Current Account Terms (synthetic)",
        source_url="https://testbank.invalid/current",
        chunks=(
            SyntheticChunk(
                key="current-fee",
                section_title="Charges",
                content="The annual fee on the current account is 750 rupees.",
            ),
            # Deliberately no minimum-balance statement for this product.
        ),
    ),
)


#: One product described well enough for a discovery answer to name it.
PRODUCT_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="student-products",
        title=f"{FICTIONAL_BANK} Student Products (synthetic)",
        source_url="https://testbank.invalid/student",
        chunks=(
            SyntheticChunk(
                key="student-savings",
                section_title="Student Savings",
                content=(
                    "The savings account for students has an annual fee of 0 "
                    "rupees and requires a minimum balance of 500 rupees."
                ),
            ),
        ),
    ),
)


#: Eligibility and documents, with a real URL for the official-link workflow.
ELIGIBILITY_DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="home-loan-eligibility",
        title=f"{FICTIONAL_BANK} Home Loan Eligibility (synthetic)",
        source_url="https://testbank.invalid/home-loan",
        chunks=(
            SyntheticChunk(
                key="loan-age",
                section_title="Eligibility",
                content=("The applicant must be 21 years of age to apply for a home loan."),
            ),
            SyntheticChunk(
                key="loan-documents",
                section_title="Documents",
                content=(
                    "The documents required are proof of identity, proof of "
                    "address and 3 months of salary slips."
                ),
            ),
        ),
    ),
)
