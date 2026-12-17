"""What AUra will and will not answer.

Two refusals, for different reasons.

**Account-specific questions** are refused because AUra has no access to
customer data and never should. "What is my balance", "why was my loan
rejected", "block my card" are all answerable only from systems this assistant
is deliberately not connected to. Answering them from general documentation
would produce a confident statement about *a* customer's position that is not
about *this* customer — the worst available outcome.

**Out-of-domain questions** are refused because the corpus is banking
information. A question about share prices or the weather has no supporting
evidence and never will, and saying so immediately is better than retrieving
nothing and reporting weak evidence.

The detection is deliberately conservative. A false positive here refuses a
question AUra could have answered, which is a visible, reportable failure. A
false negative merely falls through to retrieval, which will abstain on its
own if there is nothing to find. So the patterns demand clear first-person
account language rather than guessing from topic alone.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

__all__ = ["ScopeDecision", "ScopeVerdict", "classify_scope"]


class ScopeVerdict(str, enum.Enum):
    IN_SCOPE = "in_scope"
    ACCOUNT_SPECIFIC = "account_specific"
    OUT_OF_DOMAIN = "out_of_domain"


@dataclass(frozen=True, slots=True)
class ScopeDecision:
    verdict: ScopeVerdict
    #: Shown to the user. Says what AUra cannot do and why, without naming
    #: internal systems, prompts or model details.
    message: str = ""

    @property
    def in_scope(self) -> bool:
        return self.verdict is ScopeVerdict.IN_SCOPE


# NOTE ON `\b` AND DEVANAGARI.
#
# Python's `\b` is defined against `\w`, which covers Unicode *alphanumerics*
# but not combining marks. A Devanagari word ending in a matra — मेरा is
# म + े + र + ा, where ा is U+093E, category Mn — therefore has no word
# boundary after it, and `\bमेरा\b` never matches. This cost a Hindi
# account-privacy check that silently passed every test written in English.
#
# So Latin patterns use `\b` and Devanagari patterns use whitespace or string
# edges instead. They are kept separate rather than merged into one clever
# expression, because the next person to add a Hindi term should not have to
# rediscover this.
_DEVA_EDGE = r"(?:^|[\s,;:।])"

#: First-person account language. The possessive is what matters: "what is the
#: minimum balance" is a policy question, "what is my balance" is not.
_ACCOUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(my|mera|meri|mere)\b[^.?!]{0,40}\b"
        r"(balance|account|card|loan|transaction|statement|emi|cibil|score|"
        r"application|limit)\b",
        re.IGNORECASE,
    ),
    re.compile(
        _DEVA_EDGE + r"(हमारा|हमारी|मेरा|मेरी|मेरे)[^.?!।]{0,40}" r"(खाता|खाते|कार्ड|बैलेंस|शेष|लेनदेन|ऋण|लोन)",
    ),
    re.compile(
        r"\b(am i|was i|why was i|have i|do i qualify|can i get|will i get)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(block|freeze|close|cancel|activate|reset)\b[^.?!]{0,20}\b"
        r"(my|this)\b[^.?!]{0,20}\b(card|account|loan)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(rejected|declined|approved|sanctioned)\b[^.?!]{0,30}\bmy\b", re.IGNORECASE),
)

#: Clearly outside banking information. Kept short and unambiguous — anything
#: arguable is left to retrieval to abstain on.
_OUT_OF_DOMAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(weather|forecast|temperature|rainfall)\b", re.IGNORECASE),
    re.compile(r"\b(share price|stock price|sensex|nifty|share market tip)\b", re.IGNORECASE),
    re.compile(r"\b(recipe|movie|song|cricket score|football|horoscope)\b", re.IGNORECASE),
    re.compile(
        r"\b(write|generate|compose)\b[^.?!]{0,20}\b(poem|story|essay|code)\b",
        re.IGNORECASE,
    ),
)

_ACCOUNT_MESSAGE = (
    "This assistant provides general banking information from published "
    "documents and has no access to individual account details. Questions "
    "about a specific account, application or card need to go to the bank "
    "directly through an authenticated channel."
)

_DOMAIN_MESSAGE = (
    "This assistant answers questions about published banking products, fees, "
    "rates and terms. This question falls outside that scope."
)


def classify_scope(question: str) -> ScopeDecision:
    """Decide whether a question is one AUra should attempt at all."""
    text = question.strip()
    if not text:
        return ScopeDecision(ScopeVerdict.IN_SCOPE)

    for pattern in _ACCOUNT_PATTERNS:
        if pattern.search(text):
            return ScopeDecision(ScopeVerdict.ACCOUNT_SPECIFIC, _ACCOUNT_MESSAGE)

    for pattern in _OUT_OF_DOMAIN_PATTERNS:
        if pattern.search(text):
            return ScopeDecision(ScopeVerdict.OUT_OF_DOMAIN, _DOMAIN_MESSAGE)

    return ScopeDecision(ScopeVerdict.IN_SCOPE)
