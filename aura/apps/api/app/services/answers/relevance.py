"""Whether a sentence is actually about the question, or merely shares words.

The first real import exposed this. Asked

    What is the late payment charge on a credit card?

the extractive provider answered with a navigation bar:

    Payment And Collection Services Savings Account Current Account NRI
    Accounts Debit Card Trade Finance and Services Loan

and marked the turn `completed`. The provider was working as written: it
required one shared content word, and the menu shares two -- `card` and
`payment`.

Counting harder does not fix it
-------------------------------
Raising the required overlap to two would have let this exact menu through,
because it does share two. The problem is not *how many* words matched but
*which*: the menu matched the generic category nouns and none of the terms
that make the question specific -- `late`, `charge`, `credit`.

So the test here is discrimination, not quantity.

A term that appears in most of the retrieved passages cannot tell them apart,
whatever its count. On a banking corpus `account`, `card` and `bank` are in
everything; on a corpus of fee schedules so is `charge`. Which words are
uninformative therefore depends on what was retrieved, and is measured from
the evidence in hand rather than fixed in a list here. A hard-coded stop list
would be wrong on the next corpus and wrong silently.

Discrimination alone still was not enough
-----------------------------------------
Measured against the real retrieved set, `payment` is *not* ubiquitous -- it
appears in the menu and in the genuine fee sentence and nowhere else. So the
menu still shared a discriminating term, and a one-term rule still admitted
it.

What separates them is how much of the question each one covers. The menu
accounts for two of the five things the question is about; a real answer
accounts for most of them. So a claim must satisfy **both** of:

1. **Coverage** -- it contains at least half of the question's content terms.
2. **Discrimination** -- at least one of those terms is one that tells the
   retrieved passages apart.

Why both, and not either alone
------------------------------
Coverage alone admits the menu on a different question. Asked for the minimum
balance on a savings account, the menu's "Savings Account Current Account"
covers two of four terms -- half -- and would have been quoted as the answer.

Discrimination alone admits it too, on the original question: measured against
what was actually retrieved, `payment` appears in the menu and in one genuine
sentence and nowhere else, so it *is* discriminating, and a one-term rule let
the menu through. That dead end is recorded as a test.

Requiring coverage **of the discriminating terms only** was the first version
of this file, and it was wrong in the other direction: it threw away real
answers. "Compare the annual fee and minimum balance of the savings account
and current account" is answered by two sentences, each covering its own half
of the question; the terms that make each one right (`annual`, `fee`,
`account`) are the common ones, and demanding half the *rare* terms rejected
both. That was caught by the comparison workflow test, not by inspection.

Why this is not threshold tuning
--------------------------------
Nothing here was adjusted until a case passed, and no number was lowered. The
one constant -- that a term in more than half the retrieved chunks carries no
discriminating power -- is a statement about what "common" means, not a dial.
Its effect is to make the provider abstain more often, never less.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable

__all__ = [
    "MIN_COVERAGE",
    "UBIQUITY_RATIO",
    "discriminating_terms",
    "is_relevant",
]

#: The share of the question's content terms a claim must carry. Half is "this
#: sentence is about the question rather than near it", not a tuned value.
MIN_COVERAGE = 0.5

#: A term found in more than this share of the retrieved chunks is treated as
#: carrying no discriminating power. Half is the natural reading of "common":
#: a word in most of the candidates cannot be what separates them.
UBIQUITY_RATIO = 0.5


def discriminating_terms(
    question_terms: set[str],
    chunk_term_sets: Iterable[set[str]],
    *,
    ubiquity_ratio: float = UBIQUITY_RATIO,
) -> set[str]:
    """The question's terms that actually separate these chunks from each other.

    `chunk_term_sets` is one token set per retrieved chunk. A question term
    appearing in more than `ubiquity_ratio` of them is dropped as
    uninformative.

    A term in *none* of the chunks is kept, deliberately. It is usually the
    most informative word in the question -- `late` and `charge` were absent
    from everything retrieved for the late-payment question, and that absence
    is precisely why nothing retrieved could answer it. Dropping absent terms
    was tried, and it readmitted the navigation menu this module exists to
    reject, because `card` and `payment` were then the whole of the question.
    The caller is responsible for not putting untranslatable words in here;
    see `_relevance_tokens` in the extractive provider.

    With a single chunk retrieved, nothing can be measured -- one passage
    cannot be common or rare relative to itself -- so every question term is
    returned and the guard falls back to plain overlap. That is the permissive
    direction on purpose: with one candidate there is no menu to confuse it
    with.
    """
    chunks = list(chunk_term_sets)
    if len(chunks) < 2:
        return set(question_terms)

    document_frequency: Counter[str] = Counter()
    for terms in chunks:
        for term in question_terms & terms:
            document_frequency[term] += 1

    limit = ubiquity_ratio * len(chunks)
    return {term for term in question_terms if document_frequency[term] <= limit}


def is_relevant(
    sentence_terms: set[str],
    question_terms: set[str],
    discriminating: set[str],
    *,
    min_coverage: float = MIN_COVERAGE,
) -> bool:
    """True when this sentence is about the question rather than near it.

    Both conditions from the module docstring, in order:

    * at least `min_coverage` of the question's terms, so sharing one word out
      of five is proximity rather than an answer;
    * at least one term that distinguishes this passage from the others, so a
      sentence made entirely of the words every passage contains cannot
      qualify on bulk alone.

    When nothing discriminates -- every question term is in nearly every
    chunk, which happens on a single-subject corpus -- the second condition is
    dropped rather than failing everything, and coverage decides alone. The
    guard must never be *stricter* than having no evidence at all.
    """
    if not question_terms:
        return False
    # Ceiling, not round: "at least half" of five terms is three. `round`
    # gives two here -- Python rounds 2.5 to even -- which silently made the
    # rule weaker than it reads, and admitted the menu it was written to
    # reject. Pinned by test_half_of_an_odd_count_rounds_up.
    required = max(1, math.ceil(min_coverage * len(question_terms)))
    if len(sentence_terms & question_terms) < required:
        return False
    if not discriminating:
        return True
    return bool(sentence_terms & discriminating)
