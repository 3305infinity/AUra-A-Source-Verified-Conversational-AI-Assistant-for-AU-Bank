"""Synthetic retrieval corpus — INVENTED TEST DATA, NOT AU BANK CONTENT.

Every string in this file was written for this test suite. The bank is called
"Testbank", an institution that does not exist. The figures, dates, product
names and terms are fabricated to exercise retrieval behaviour and describe
nothing real.

This matters beyond tidiness. No authorised AU Bank corpus has been ingested
(see `docs/corpus.md`), so any metric measured here is a statement about these
sentences and nothing else. Naming the bank "Testbank" makes that impossible
to forget, and makes it impossible for a fixture to be mistaken for an
authorised document if it is ever seen out of context.

The corpus is built to make hybrid retrieval *distinguishable* from either half
alone. It deliberately contains:

* **Lexical twins** — passages sharing the query's exact words while meaning
  something else, so keyword-only retrieval is visibly wrong.
* **Paraphrases** — passages answering the query in entirely different words,
  so dense-only retrieval is visibly needed.
* **A Hindi passage** — unreachable by an English `tsquery`, reachable by a
  cross-lingual embedding. This is the concrete case that justifies fusion.
* **Distractors** — plausible banking prose irrelevant to every question.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: Name of the fictional institution. Deliberately not "AU".
FICTIONAL_BANK = "Testbank"


@dataclass(frozen=True, slots=True)
class SyntheticChunk:
    key: str
    content: str
    section_title: str | None = None
    language: str | None = "en"


@dataclass(frozen=True, slots=True)
class SyntheticDocument:
    key: str
    title: str
    chunks: tuple[SyntheticChunk, ...]
    #: Set when the document should be attached to a crawled source, so tests
    #: can exercise version and approval filtering.
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class SyntheticQuestion:
    """One evaluation question and the chunk keys that genuinely answer it."""

    question: str
    relevant: tuple[str, ...]
    note: str = ""
    #: Questions no passage answers. Used to measure abstention, which cannot
    #: be measured from answerable questions alone.
    answerable: bool = True
    tags: tuple[str, ...] = field(default_factory=tuple)


DOCUMENTS: tuple[SyntheticDocument, ...] = (
    SyntheticDocument(
        key="debit-card-fees",
        title=f"{FICTIONAL_BANK} Debit Card Fees (synthetic)",
        source_url="https://testbank.invalid/debit-card-fees",
        chunks=(
            SyntheticChunk(
                key="debit-annual-fee",
                section_title="Annual Fees",
                content=(
                    f"The {FICTIONAL_BANK} Classic Debit Card carries an annual "
                    "maintenance fee of 199 rupees plus applicable taxes. The fee is "
                    "charged on the anniversary of card issue."
                ),
            ),
            SyntheticChunk(
                key="debit-fee-waiver",
                section_title="Fee Waivers",
                content=(
                    "The annual maintenance fee is waived for the first year on "
                    "salary accounts and is waived permanently for account holders "
                    "above sixty years of age."
                ),
            ),
            # Lexical twin: contains "annual fee" and "debit card" but answers
            # a different question. Keyword search ranks it; it is not relevant.
            SyntheticChunk(
                key="debit-replacement-charge",
                section_title="Replacement",
                content=(
                    "A replacement debit card is issued at a charge of 250 rupees. "
                    "This replacement charge is separate from the annual fee and is "
                    "not waived for salary accounts."
                ),
            ),
        ),
    ),
    SyntheticDocument(
        key="savings-account",
        title=f"{FICTIONAL_BANK} Savings Account Terms (synthetic)",
        source_url="https://testbank.invalid/savings-account",
        chunks=(
            # Paraphrase: answers "what happens if my balance is too low"
            # without using the words "minimum balance" prominently.
            SyntheticChunk(
                key="savings-shortfall-penalty",
                section_title="Balance Shortfall",
                content=(
                    "Where the average quarterly balance falls short of the required "
                    "level, a shortfall charge of 150 rupees is levied at the end of "
                    "that quarter. The charge is proportionate to the extent of the "
                    "shortfall and never exceeds 600 rupees in a financial year."
                ),
            ),
            SyntheticChunk(
                key="savings-minimum-balance",
                section_title="Minimum Balance",
                content=(
                    "A regular savings account requires an average quarterly balance "
                    "of 5,000 rupees at urban branches and 2,500 rupees at rural "
                    "branches."
                ),
            ),
            SyntheticChunk(
                key="savings-interest",
                section_title="Interest",
                content=(
                    "Interest on savings balances is calculated on the daily closing "
                    "balance and credited quarterly at a rate of 3.5 percent a year "
                    "for balances up to one lakh rupees."
                ),
            ),
        ),
    ),
    SyntheticDocument(
        key="fixed-deposit",
        title=f"{FICTIONAL_BANK} Fixed Deposit Rates (synthetic)",
        source_url="https://testbank.invalid/fixed-deposit",
        chunks=(
            SyntheticChunk(
                key="fd-premature-withdrawal",
                section_title="Premature Withdrawal",
                content=(
                    "A fixed deposit closed before its maturity date earns interest at "
                    "the rate applicable to the period actually completed, reduced by "
                    "a penalty of one percent."
                ),
            ),
            SyntheticChunk(
                key="fd-senior-rates",
                section_title="Senior Citizen Rates",
                content=(
                    "Depositors aged sixty and above receive an additional 0.50 percent "
                    "over the published fixed deposit rate for tenures of one year and "
                    "longer."
                ),
            ),
        ),
    ),
    SyntheticDocument(
        key="hindi-card-charges",
        title=f"{FICTIONAL_BANK} कार्ड शुल्क (synthetic Hindi)",
        source_url="https://testbank.invalid/hindi-card-charges",
        chunks=(
            # Unreachable by an English tsquery; reachable by BGE-M3. This is
            # the passage that proves fusion earns its keep.
            SyntheticChunk(
                key="hindi-atm-limit",
                section_title="नकद निकासी",
                language="hi",
                content=(
                    "दूसरे बैंक के एटीएम से महीने में तीन बार मुफ्त नकद निकासी की जा सकती है। "
                    "उसके बाद हर निकासी पर इक्कीस रुपये का शुल्क लगता है।"
                ),
            ),
        ),
    ),
    SyntheticDocument(
        key="distractors",
        title=f"{FICTIONAL_BANK} General Information (synthetic)",
        source_url="https://testbank.invalid/general",
        chunks=(
            SyntheticChunk(
                key="branch-timings",
                section_title="Branch Timings",
                content=(
                    "Branches are open from half past nine in the morning until half "
                    "past three in the afternoon on weekdays, and until one in the "
                    "afternoon on the second and fourth Saturday of each month."
                ),
            ),
            SyntheticChunk(
                key="lost-card-helpline",
                section_title="Reporting a Lost Card",
                content=(
                    "A lost or stolen card should be blocked immediately through the "
                    "mobile application or by calling the twenty-four hour helpline."
                ),
            ),
        ),
    ),
)


QUESTIONS: tuple[SyntheticQuestion, ...] = (
    SyntheticQuestion(
        question="What is the annual fee on a debit card?",
        relevant=("debit-annual-fee",),
        note="Exact lexical match. Keyword retrieval alone should find this.",
        tags=("lexical",),
    ),
    SyntheticQuestion(
        question="Who does not have to pay the debit card annual fee?",
        relevant=("debit-fee-waiver",),
        note=(
            "The lexical twin 'debit-replacement-charge' shares more query terms "
            "than the correct answer, so keyword-only retrieval misranks this."
        ),
        tags=("lexical-twin",),
    ),
    SyntheticQuestion(
        question="What happens if I do not keep enough money in my account?",
        relevant=("savings-shortfall-penalty", "savings-minimum-balance"),
        note=(
            "Pure paraphrase: the passage says 'average quarterly balance falls "
            "short', the question says 'not keep enough money'. Dense retrieval "
            "is required."
        ),
        tags=("semantic",),
    ),
    SyntheticQuestion(
        question="How much interest do savings accounts earn?",
        relevant=("savings-interest",),
        tags=("lexical",),
    ),
    SyntheticQuestion(
        question="What is the penalty for breaking a fixed deposit early?",
        relevant=("fd-premature-withdrawal",),
        note="'Breaking early' vs 'closed before its maturity date'.",
        tags=("semantic",),
    ),
    SyntheticQuestion(
        question="Do older customers get a better deposit rate?",
        relevant=("fd-senior-rates",),
        note="'Older customers' vs 'aged sixty and above'.",
        tags=("semantic",),
    ),
    SyntheticQuestion(
        question="एटीएम से कितनी बार मुफ्त पैसे निकाल सकते हैं?",
        relevant=("hindi-atm-limit",),
        note="Hindi question, Hindi passage. Keyword works; included as a control.",
        tags=("hindi",),
    ),
    SyntheticQuestion(
        question="How many free ATM withdrawals do I get each month?",
        relevant=("hindi-atm-limit",),
        note=(
            "English question, Hindi passage. ts_rank_cd scores this exactly 0 — "
            "verified — so any recall here comes entirely from dense retrieval."
        ),
        tags=("cross-lingual",),
    ),
    SyntheticQuestion(
        question="When are branches open on Saturdays?",
        relevant=("branch-timings",),
        tags=("lexical",),
    ),
    # Unanswerable. Measures abstention; without these the abstention rate is
    # undefined rather than zero.
    SyntheticQuestion(
        question="What is the share price forecast for next quarter?",
        relevant=(),
        answerable=False,
        note="Nothing in the corpus concerns share prices.",
        tags=("unanswerable",),
    ),
    SyntheticQuestion(
        question="How do I apply for a home loan against agricultural land?",
        relevant=(),
        answerable=False,
        note="Plausibly bank-shaped, entirely absent from the corpus.",
        tags=("unanswerable",),
    ),
)


ALL_CHUNK_KEYS: frozenset[str] = frozenset(
    chunk.key for document in DOCUMENTS for chunk in document.chunks
)


def _validate() -> None:
    """Fail at import if a question cites a chunk that does not exist.

    A typo in a `relevant` key would otherwise show up as a permanently
    unreachable passage and be read as a retrieval failure.
    """
    for question in QUESTIONS:
        unknown = set(question.relevant) - ALL_CHUNK_KEYS
        if unknown:
            raise ValueError(f"question {question.question!r} cites unknown chunks: {unknown}")
        if question.answerable and not question.relevant:
            raise ValueError(f"answerable question has no relevant chunks: {question.question!r}")
        if not question.answerable and question.relevant:
            raise ValueError(f"unanswerable question cites chunks: {question.question!r}")

    keys = [chunk.key for document in DOCUMENTS for chunk in document.chunks]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate chunk keys in the synthetic corpus")


_validate()
