"""Which workflow a question belongs to.

Deterministic and keyword-driven, with **no model in the path**. Two reasons,
and the second is the one that matters.

The first is testability: the same question always routes the same way, so a
routing test asserts behaviour rather than sampling it.

The second is that routing is a *safety* decision. "Is this an account-specific
request?" decides whether AUra refuses and hands off. A classifier that is
right 97% of the time is one that occasionally answers "why was my loan
rejected" from a generic eligibility page. The refusal paths therefore run
first and are expressed as explicit patterns, not as a confidence score.

**Order is the contract.** The first matching rule wins, and the order below is
deliberate rather than incidental:

1. Scope refusals (account-specific, then out-of-domain) — delegated to the
   existing `classify_scope`, not reimplemented.
2. Calculators, which need an explicit arithmetic request.
3. Comparison, before discovery: "compare X and Y" is also a product question,
   and the comparison workflow is the more specific answer.
4. Eligibility and documents, before FAQ.
5. Links and forms, before FAQ.
6. Discovery, before FAQ.
7. FAQ as the fallback, because an unrecognised banking question should be
   answered from documents rather than refused.

A question that matches nothing lands on FAQ, which retrieves and abstains on
its own if the corpus has nothing. That is the safe fallback: the failure mode
is "I could not find this", not a wrong workflow.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

from app.services.answers.messages import MessageKey
from app.services.answers.scope import ScopeVerdict, classify_scope

__all__ = ["Intent", "IntentDecision", "classify_intent"]


class Intent(str, enum.Enum):
    """The nine workflows, one per Request O section."""

    FAQ = "faq"
    PRODUCT_DISCOVERY = "product_discovery"
    PRODUCT_COMPARISON = "product_comparison"
    EMI_CALCULATION = "emi_calculation"
    FD_CALCULATION = "fd_calculation"
    ELIGIBILITY_DOCUMENTS = "eligibility_documents"
    OFFICIAL_LINK = "official_link"
    ACCOUNT_HANDOFF = "account_handoff"
    OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True, slots=True)
class IntentDecision:
    intent: Intent
    #: Why this route was taken, for logs and for the response. Names the rule,
    #: never quotes the question — a banking question can carry an account
    #: number and this string reaches logs.
    reason: str
    #: Which refusal to render, when `intent` is `OUT_OF_SCOPE`. `None` means
    #: the default out-of-domain wording, so every existing construction of
    #: this dataclass keeps its current behaviour.
    refusal_key: MessageKey | None = None


# See the note in `scope.py`: Python's `\b` is defined against `\w`, which
# excludes Devanagari combining marks, so `\bशुल्क\b` cannot match a word ending
# in a matra. Devanagari terms use explicit edges instead.
_DEVA_EDGE = r"(?:^|[\s,;:।])"


def _latin(*terms: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(terms) + r")\b", re.IGNORECASE)


def _latin_plural(*terms: str) -> re.Pattern[str]:
    """Like `_latin`, but a trailing "s" still counts as the same term.

    `\\b(?:account)\\b` does not match "accounts" — "s" is a word character, so
    the closing boundary fails. That silently broke every discovery question
    phrased in the plural ("what accounts do you offer?"), which is how people
    actually ask about a product range. Applied only to the product vocabulary,
    where every term is a countable noun.
    """
    return re.compile(r"\b(?:" + "|".join(terms) + r")s?\b", re.IGNORECASE)


def _deva(*terms: str) -> re.Pattern[str]:
    return re.compile(_DEVA_EDGE + r"(?:" + "|".join(terms) + r")")


#: An EMI request needs loan-repayment vocabulary. "What is an EMI?" is a
#: definition question and must reach the FAQ workflow instead, so the bare
#: word alone is not enough — `_asks_to_compute` gates on that.
_EMI_TERMS = _latin("emi", "instalment", "installment", "monthly payment", "repayment")
_EMI_DEVA = _deva("ईएमआई", "किस्त", "मासिक किस्त")

_FD_TERMS = _latin(
    "fd", "fixed deposit", "term deposit", "maturity amount", "maturity value", "recurring deposit"
)
_FD_DEVA = _deva("सावधि जमा", "एफडी", "परिपक्वता")

#: Words that turn a topic into a calculation request.
_COMPUTE_TERMS = _latin(
    "calculate",
    "calculator",
    "compute",
    "work out",
    "how much",
    "what will",
    "what would",
    "tell me the",
)
_COMPUTE_DEVA = _deva("गणना", "कितना")

_COMPARE_TERMS = _latin(
    "compare",
    "comparison",
    "versus",
    "vs",
    "difference between",
    "differences between",
    # Hinglish. "antar" and "fark" are the words a Hindi speaker reaches for,
    # and neither contains any of the English terms above: "RD aur FD me kya
    # antar hai?" routed to plain retrieval until these were added, which is
    # the wrong workflow for a question with two products in it.
    "antar",
    "antar hai",
    "fark",
    "farak",
    "fark kya",
    "tulna",
)
_COMPARE_DEVA = _deva("तुलना", "अंतर", "फर्क", "फ़र्क")
#: "X or Y" is a comparison only alongside a product word; "savings or current
#: account" compares, "pay by card or cash" does not.
_OR_CHOICE = re.compile(
    r"\b(?:which|better|should i choose)\b[^.?!]{0,60}\bor\b",
    re.IGNORECASE,
)
#: The Hinglish equivalent: "X aur Y me kya antar hai", "X ya Y behtar hai".
#: Written separately from `_OR_CHOICE` because the choice word comes *after*
#: the alternatives in Hindi word order, not before them.
_OR_CHOICE_HINGLISH = re.compile(
    r"\b(?:aur|ya)\b[^.?!]{0,60}\b(?:behtar|accha|achha|sahi|better)\b",
    re.IGNORECASE,
)

_ELIGIBILITY_TERMS = _latin(
    "eligibility",
    "eligible",
    "eligibility criteria",
    "qualify",
    "qualifies",
    "who can apply",
    "documents required",
    "required documents",
    "document list",
    "kyc",
    "proof of",
    "minimum age",
    "income requirement",
    # Hinglish. These are how the question is actually typed by a Hindi
    # speaker using a Latin keyboard, which is the dominant input mode in
    # Indian retail banking — far more common than Devanagari.
    "patrata",
    "yogyata",
    "dastavez",
    "dastavej",
    "kagzat",
    "kaagzaat",
    "kaun le sakta",
    "kaun apply kar sakta",
)
_ELIGIBILITY_DEVA = _deva("पात्रता", "दस्तावेज़", "दस्तावेज", "योग्यता", "कागजात")
#: "documents required" and "what documents are required" are the same
#: question with the words in a different order, and the fixed phrases above
#: catch only the first. Matching either order costs nothing: a false positive
#: lands on the eligibility workflow, which retrieves and cites exactly as the
#: FAQ one does, only with the published-criteria framing added.
#: The verb alternation includes the Hinglish ones. "Home loan ke liye kya
#: documents chahiye?" is the single most natural way to ask this in India and
#: used to route to the FAQ workflow, because the noun was English and only
#: the verb was Hindi — which is exactly what code-mixing looks like.
_DOCUMENTS_LOOSE = re.compile(
    r"\bdocuments?\b[^.?!]{0,30}"
    r"\b(?:required|needed|need|necessary|submit|provide|carry|bring"
    r"|chahiye|chahiyen|lagenge|lagega|lagte|denge|dene)\b"
    r"|\b(?:what|which|list of|required|needed|kya|kaun|kaunse|konse)\b"
    r"[^.?!]{0,20}\bdocuments?\b",
    re.IGNORECASE,
)

_LINK_TERMS = _latin(
    "link",
    "url",
    "website",
    "web page",
    "webpage",
    "official page",
    "application form",
    "apply online",
    "download the form",
    "where do i apply",
    "where can i apply",
)
_LINK_DEVA = _deva("लिंक", "आवेदन पत्र", "वेबसाइट")

_DISCOVERY_TERMS = _latin(
    "which product",
    "which account",
    "which card",
    "which loan",
    "recommend",
    "suggest",
    "options",
    "suitable",
    "best for",
    "right for me",
    "what products",
    "what accounts",
    "types of",
    "kinds of",
    # How a product range is actually asked about. Comparison is evaluated
    # before discovery, so "what is the difference between X and Y" still
    # reaches the comparison workflow rather than being caught by "different".
    "different",
    "do you offer",
    "do you have",
    "are available",
)
_DISCOVERY_DEVA = _deva("कौन सा", "कौनसा", "सुझाव")

#: Product vocabulary, used to keep "or"-style comparisons and discovery
#: anchored to banking rather than firing on any either/or sentence.
_PRODUCT_TERMS = _latin_plural(
    "account",
    "savings",
    "current",
    "card",
    "credit card",
    "debit card",
    "loan",
    "deposit",
    "fd",
    "rd",
    "locker",
    "insurance",
    "overdraft",
)
_PRODUCT_DEVA = _deva("खाता", "खाते", "कार्ड", "ऋण", "लोन", "जमा")


def _matches(text: str, *patterns: re.Pattern[str]) -> bool:
    return any(p.search(text) for p in patterns)


def _asks_to_compute(text: str) -> bool:
    """Whether the question wants a number rather than an explanation.

    Either explicit computing vocabulary, or a digit — "EMI for 5 lakh over 5
    years at 9%" is plainly a calculation even without the word "calculate".
    """
    return _matches(text, _COMPUTE_TERMS, _COMPUTE_DEVA) or bool(re.search(r"\d", text))


def classify_intent(
    question: str,
    *,
    has_explicit_calculation: bool = False,
) -> IntentDecision:
    """Route one question to exactly one workflow.

    `has_explicit_calculation` is true when the request itself carried a
    complete set of calculator inputs. It narrowly overrides the
    account-specific refusal, and only alongside calculator vocabulary — see
    below for why that is safe.

    Routing decides *which* workflow answers, not what it says. The refusal
    wording for a routed-away question is produced by the node that handles
    it, in the user's language — see `nodes.handoff_node`.
    """
    text = question.strip()
    if not text:
        return IntentDecision(Intent.FAQ, "empty question routed to retrieval")

    # 1. Safety refusals first, reusing the existing scope classifier rather
    #    than growing a second set of account-detection patterns that could
    #    drift away from it.
    scope = classify_scope(text)
    if scope.verdict is ScopeVerdict.ACCOUNT_SPECIFIC:
        # "Calculate my EMI" trips the account patterns, because "my EMI" can
        # mean "the instalment on the loan I already hold" — which AUra must
        # refuse. But when the caller has supplied every number themselves and
        # is plainly asking for arithmetic, no account is involved: the
        # calculator reads only the request's own inputs, performs no
        # retrieval and touches no customer data. Refusing that is unhelpful
        # without being safer.
        #
        # The override is kept deliberately narrow — complete explicit inputs
        # AND calculator vocabulary — so that "what is my account balance"
        # still hands off even when a calculation block is attached.
        if has_explicit_calculation:
            if _matches(text, _EMI_TERMS, _EMI_DEVA):
                return IntentDecision(
                    Intent.EMI_CALCULATION,
                    "explicit calculator inputs supplied with the request",
                )
            if _matches(text, _FD_TERMS, _FD_DEVA):
                return IntentDecision(
                    Intent.FD_CALCULATION,
                    "explicit calculator inputs supplied with the request",
                )
        return IntentDecision(Intent.ACCOUNT_HANDOFF, "account-specific request")
    if scope.verdict is ScopeVerdict.OUT_OF_DOMAIN:
        return IntentDecision(Intent.OUT_OF_SCOPE, "outside banking information")
    # Reuses the existing refusal workflow and `AssistantStatus.REFUSED`
    # rather than adding a response shape: the client already renders this
    # state. Only the message differs, carried on the decision so the refusal
    # node does not have to re-derive why it is refusing.
    if scope.verdict is ScopeVerdict.HARMFUL:
        return IntentDecision(
            Intent.OUT_OF_SCOPE,
            "request cannot be assisted with",
            refusal_key=MessageKey.HARMFUL_REQUEST,
        )

    # 2. Calculators, but only when a number is actually being asked for.
    #    Supplying a complete set of inputs is itself that request: nobody
    #    attaches a principal, a rate and a tenure to ask for a definition.
    wants_number = _asks_to_compute(text) or has_explicit_calculation
    if _matches(text, _EMI_TERMS, _EMI_DEVA) and wants_number:
        return IntentDecision(Intent.EMI_CALCULATION, "loan repayment calculation")
    if _matches(text, _FD_TERMS, _FD_DEVA) and wants_number:
        return IntentDecision(Intent.FD_CALCULATION, "deposit maturity calculation")

    # 3. Comparison before discovery: it is the more specific product question.
    has_product = _matches(text, _PRODUCT_TERMS, _PRODUCT_DEVA)
    if _matches(text, _COMPARE_TERMS, _COMPARE_DEVA):
        return IntentDecision(Intent.PRODUCT_COMPARISON, "explicit comparison request")
    if has_product and (_OR_CHOICE.search(text) or _OR_CHOICE_HINGLISH.search(text)):
        return IntentDecision(Intent.PRODUCT_COMPARISON, "either/or product choice")

    # 4. Eligibility and documents.
    if _matches(text, _ELIGIBILITY_TERMS, _ELIGIBILITY_DEVA, _DOCUMENTS_LOOSE):
        return IntentDecision(Intent.ELIGIBILITY_DOCUMENTS, "eligibility or document request")

    # 5. Official pages and forms.
    if _matches(text, _LINK_TERMS, _LINK_DEVA):
        return IntentDecision(Intent.OFFICIAL_LINK, "official page or form request")

    # 6. Discovery.
    if _matches(text, _DISCOVERY_TERMS, _DISCOVERY_DEVA) and has_product:
        return IntentDecision(Intent.PRODUCT_DISCOVERY, "product discovery request")

    # 7. Fallback. Retrieval abstains on its own if the corpus has nothing.
    return IntentDecision(Intent.FAQ, "general banking question")
