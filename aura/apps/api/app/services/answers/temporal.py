"""Questions that ask about a period the documents do not cover.

A schedule of charges states the rates **in force**. It does not fix a rate
for a future year, and nothing in it ever will. So "what will the debit card
charge be in 2030?" has no answer in the corpus — but it retrieves perfectly
well, because every content word in it ("debit card", "charge") is all over
the fee schedule.

The result, before this module existed, was an answer with `state=answered`
and four correctly cited claims about charges that apply now, offered in reply
to a question about 2030. Every individual claim was true and properly
sourced. The answer as a whole implied the bank had published a 2030 figure.

That is the failure this guards against, and it is a different shape from the
ones the other checks catch:

* Grounding, facts and citation all pass — the claims *are* in the documents.
* Evidence sufficiency passes — the retrieval was good.
* Nothing is fabricated at the claim level.

The mismatch is between the *period the question asks about* and the period
the evidence speaks for, and only the question text can reveal it.

## Why this adds a limitation rather than refusing

Refusing outright would be worse than the bug. Someone asking about 2030
usually still wants to know what is charged today, and the documents answer
that precisely. So the claims stay, with their citations, and the answer
carries an explicit statement that a figure for that period is not established
by the published documents. The reader gets the real information and an
accurate account of what it is.

## Why the detection is narrow

It fires only on an explicit four-digit year later than the year the question
is asked in. Not on "next year", not on "in future", not on "will" — those are
frequently about a rule that is already published ("will I be charged if I
close the account?") and refusing to state a current fee because a sentence
contained "will" would be a regression. A false negative here falls through to
the previous behaviour; a false positive puts a caveat on an answer that did
not need one.
"""

from __future__ import annotations

import re
from datetime import date

__all__ = ["future_period_mentioned"]

#: A bare four-digit year in the plausible calendar range. Bounded at both
#: ends so that an amount ("INR 1399"), a tenure in days, an account number
#: fragment or a phone number cannot be read as a year.
_YEAR = re.compile(r"(?<!\d)(19|20|21)\d{2}(?!\d)")

#: Years far enough out that a schedule could not be speaking for them even in
#: principle. The guard is the *current* year, read at call time rather than
#: baked in, so this does not quietly start misfiring in January.
_MAX_PLAUSIBLE_YEAR = 2999


def future_period_mentioned(question: str, *, today: date | None = None) -> int | None:
    """The latest future year the question names, or `None`.

    `today` is injectable so the behaviour can be tested without freezing the
    clock globally. The comparison is against the current year, not against a
    constant: a question about 2026 asked in 2026 is about now.
    """
    if not question:
        return None

    current_year = (today or date.today()).year
    future_years = [
        year
        for match in _YEAR.finditer(question)
        if current_year < (year := int(match.group(0))) <= _MAX_PLAUSIBLE_YEAR
    ]
    return max(future_years) if future_years else None
