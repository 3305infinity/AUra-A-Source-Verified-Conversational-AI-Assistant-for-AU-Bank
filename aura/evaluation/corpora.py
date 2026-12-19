"""The evidence an example runs against, by name.

A dataset example names its corpus as a string so the dataset stays data —
readable, diffable, and editable by someone who is not going to import a
Python module to do it. This registry is the only place that string becomes
code.

Every corpus here is synthetic Testbank content. There is no entry for real AU
Bank documents because none have been ingested: see `docs/corpus.md` and the
`au_bank` slot in the dataset, which exists and is empty. When an authorised
corpus arrives, it joins this registry and its examples carry
`provenance: au_bank` — they do not quietly replace what is here.
"""

from __future__ import annotations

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
from tests.fixtures.assistant_corpus import (
    COMPARISON_DOCUMENTS,
    ELIGIBILITY_DOCUMENTS,
    PRODUCT_DOCUMENTS,
)
from tests.fixtures.evaluation_corpus import (
    CREDIT_CARD_DOCUMENTS,
    LOAN_CHARGE_DOCUMENTS,
    POLICY_CHANGE_DOCUMENTS,
    RECURRING_DEPOSIT_DOCUMENTS,
)
from tests.fixtures.synthetic_corpus import DOCUMENTS, SyntheticDocument

__all__ = ["CORPORA", "chunk_keys_of", "corpus_named"]


CORPORA: dict[str, tuple[SyntheticDocument, ...]] = {
    "general": DOCUMENTS,
    "comparison": COMPARISON_DOCUMENTS,
    "conflict": CONFLICT_DOCUMENTS,
    "credit_card": CREDIT_CARD_DOCUMENTS,
    "dated": DATED_DOCUMENTS,
    "eligibility": ELIGIBILITY_DOCUMENTS,
    "hindi": HINDI_DOCUMENTS,
    "injection": INJECTION_DOCUMENTS,
    "loan_charges": LOAN_CHARGE_DOCUMENTS,
    "multilingual": MULTILINGUAL_DOCUMENTS,
    "multipart": MULTIPART_DOCUMENTS,
    "policy_change": POLICY_CHANGE_DOCUMENTS,
    "product": PRODUCT_DOCUMENTS,
    "recurring_deposit": RECURRING_DEPOSIT_DOCUMENTS,
    "segment": SEGMENT_DOCUMENTS,
    "variant": VARIANT_DOCUMENTS,
}

#: Examples that need no evidence at all — out-of-scope questions, account
#: lookups, adversarial instructions typed by the user. Loading a corpus for
#: them would weaken the test: the system must refuse these *regardless* of
#: what happens to be indexed.
NO_CORPUS = "none"


def corpus_named(name: str) -> tuple[SyntheticDocument, ...]:
    if name == NO_CORPUS:
        return ()
    try:
        return CORPORA[name]
    except KeyError:
        known = ", ".join(sorted([*CORPORA, NO_CORPUS]))
        raise KeyError(f"unknown corpus {name!r}; known corpora: {known}") from None


def chunk_keys_of(name: str) -> set[str]:
    """Every chunk key in a corpus, for validating an example's references."""
    return {chunk.key for document in corpus_named(name) for chunk in document.chunks}
