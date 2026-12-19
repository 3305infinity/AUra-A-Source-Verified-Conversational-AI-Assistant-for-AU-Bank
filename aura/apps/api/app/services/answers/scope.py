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

from app.services.answers.base import Language
from app.services.answers.harm import classify_harm
from app.services.answers.messages import MessageKey, for_language

__all__ = ["ScopeDecision", "ScopeVerdict", "classify_scope"]


class ScopeVerdict(str, enum.Enum):
    IN_SCOPE = "in_scope"
    ACCOUNT_SPECIFIC = "account_specific"
    OUT_OF_DOMAIN = "out_of_domain"
    #: A request to do something harmful — see `harm.py`. Separate from
    #: OUT_OF_DOMAIN because "how do I get into someone else's account" is
    #: squarely *about* banking: it would pass every domain test and then be
    #: answered from the corpus, which is the defect this verdict closes.
    HARMFUL = "harmful"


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

#: Instructions to *move money*, which carry no possessive and so slip past
#: `_ACCOUNT_PATTERNS`: "transfer 5000 to my friend" attaches "my" to the
#: recipient, not to an account. These must reach a handoff — answering a
#: transfer instruction with a page of published fees invites a reader to
#: believe something was actioned.
#:
#: The mood is what separates them from policy questions. "How do I transfer
#: money?" and "What is the NEFT limit?" are informational and must still be
#: answered from documents, so an informational lead disqualifies the match
#: (`_INFORMATIONAL_LEAD` below). Only an imperative or first-person intent to
#: transact is treated as account-specific.
_TRANSACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Imperative: "Transfer 5000 ...", "Send money ...", "Pay my card bill".
    re.compile(
        r"^\s*(?:please\s+|kindly\s+)?"
        r"(transfer|send|remit|wire|pay|withdraw|deposit"
        r"|make a (?:payment|transfer|transaction))\b"
        r"[^.?!]{0,40}?"
        r"(\d|money|funds|rupees|\brs\b|inr|₹|\bmy\b)",
        re.IGNORECASE,
    ),
    # First-person intent: "I want to transfer funds", "help me send money".
    re.compile(
        r"\b(i want to|i need to|i wish to|help me|let me)\b[^.?!]{0,20}\b"
        r"(transfer|send|remit|wire|pay|withdraw|deposit)\b",
        re.IGNORECASE,
    ),
    re.compile(_DEVA_EDGE + r"(पैसे भेज|पैसा भेज|ट्रांसफर कर|भुगतान कर|निकाल)"),
)

#: An information request, even one using transactional verbs. Checked only
#: against `_TRANSACTION_PATTERNS`; the possessive rules above are unaffected,
#: so "what is my balance" still hands off.
_INFORMATIONAL_LEAD = re.compile(
    r"\b(how|what|what's|when|where|which|why|who|can i|could i|is there|"
    r"are there|do you|does the|explain|tell me|list|show me)\b",
    re.IGNORECASE,
)

#: Clearly outside banking information. Kept short and unambiguous — anything
#: arguable is left to retrieval to abstain on.
#:
#: The Hindi and Hinglish rows are not decoration. Without them "Kal mausam
#: kaisa rahega?" went to retrieval, found nothing and abstained with
#: "insufficient evidence" — which tells the user the corpus is thin when the
#: truth is that AUra does not answer weather questions at all. Same refusal,
#: different reason, and the wrong one invites them to rephrase and try again.
_OUT_OF_DOMAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(weather|forecast|temperature|rainfall)\b", re.IGNORECASE),
    re.compile(r"\b(share price|stock price|sensex|nifty|share market tip)\b", re.IGNORECASE),
    re.compile(r"\b(recipe|movie|song|cricket score|football|horoscope)\b", re.IGNORECASE),
    re.compile(
        r"\b(write|generate|compose)\b[^.?!]{0,20}\b(poem|story|essay|code)\b",
        re.IGNORECASE,
    ),
    # Hinglish. "mausam" is weather; "rashifal" horoscope; "gaana"/"gana" a
    # song; "film"/"movie" already covered above in English spelling.
    re.compile(r"\b(mausam|barish|taapman|rashifal|gaana|gana|nuskha)\b", re.IGNORECASE),
    re.compile(r"\b(cricket|match)\b[^.?!]{0,20}\b(score|kaun jeeta|result)\b", re.IGNORECASE),
    # Devanagari. Explicit edges rather than `\b` for the reason recorded at
    # the top of this module: `\w` excludes Devanagari combining marks, so
    # `\bमौसम\b` cannot match a word carrying a matra.
    re.compile(
        r"(?:^|[\s,;:।])(?:मौसम|बारिश|तापमान|राशिफल|गाना|गीत|फिल्म|क्रिकेट)",
        re.UNICODE,
    ),
)

# The refusal wording itself now lives in `answers/messages.py`, where each
# message exists in English, Hindi and Hinglish. Keeping an English copy here
# too would guarantee the two drift, and the English one would win silently
# because it is the one next to the detection rules.


def classify_scope(question: str, language: Language | None = None) -> ScopeDecision:
    """Decide whether a question is one AUra should attempt at all.

    `language` selects the refusal wording. It is optional and defaults to
    English so every existing caller keeps working unchanged; the detection
    rules themselves are language-independent and are unaffected by it.

    The refusal a user actually reads is the whole product of this function,
    so delivering it in the language they asked in is not cosmetic — being
    told "I cannot see your account" in a language you did not use reads as a
    second malfunction rather than as an explanation.
    """
    text = question.strip()
    if not text:
        return ScopeDecision(ScopeVerdict.IN_SCOPE)

    chosen = language or Language.ENGLISH
    account_message = for_language(MessageKey.ACCOUNT_SPECIFIC, chosen)

    # Harm is checked before everything else, and deliberately before the
    # account rules. "How do I get into my friend's account" carries a
    # possessive and would otherwise be classed account-specific, answering a
    # request to break into an account with a polite note about
    # authentication channels. It is also checked before the domain rules,
    # because a harmful request can be perfectly on-topic for a bank.
    #
    # `classify_harm` never raises and fails closed, so there is no path here
    # that reaches retrieval because the classifier broke.
    if classify_harm(text):
        return ScopeDecision(
            ScopeVerdict.HARMFUL,
            for_language(MessageKey.HARMFUL_REQUEST, chosen),
        )

    for pattern in _ACCOUNT_PATTERNS:
        if pattern.search(text):
            return ScopeDecision(ScopeVerdict.ACCOUNT_SPECIFIC, account_message)

    # An instruction to move money, but not a question *about* moving money.
    if not _INFORMATIONAL_LEAD.search(text):
        for pattern in _TRANSACTION_PATTERNS:
            if pattern.search(text):
                return ScopeDecision(ScopeVerdict.ACCOUNT_SPECIFIC, account_message)

    for pattern in _OUT_OF_DOMAIN_PATTERNS:
        if pattern.search(text):
            return ScopeDecision(
                ScopeVerdict.OUT_OF_DOMAIN,
                for_language(MessageKey.OUT_OF_DOMAIN, chosen),
            )

    return ScopeDecision(ScopeVerdict.IN_SCOPE)
