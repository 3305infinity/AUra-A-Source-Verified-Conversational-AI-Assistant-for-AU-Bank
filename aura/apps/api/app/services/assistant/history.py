"""Making a follow-up question answerable on its own.

Request R gave conversations durable storage. The assistant still answered
every question as though it were the first, so "what about its fees?" retrieved
documents about the word *fees* and nothing about whatever "it" was. This
module closes that gap, and the way it closes it is the design decision worth
reading.

**A follow-up is rewritten into a standalone question, and only the rewritten
question moves forward.** Retrieval, scope classification, drafting and
grounding all run on the resolved text exactly as they would on a first
question. There is no second path, no history-aware retrieval mode and no
"conversational" branch where the safety checks are looser.

Three properties fall out of that, each of which the request asks for by name.

**Previous assistant claims are never treated as evidence.** Referents are
drawn from prior *user* turns only — see `_referent_sources`. This is not
squeamishness about model output; it is the difference between a mistake that
ends and one that compounds. If an earlier answer wrongly said a card's fee
was 500, and the next question is "is that waived in the first year?", a
system that resolved "that" from the assistant's text would carry the wrong
figure into a new retrieval and then ground a new claim on top of it. Resolving
from what the *user* asked about — "the credit card" — retrieves the card's
real terms, and the earlier error dies where it was made.

**Fresh evidence is retrieved for every factual answer.** Nothing is cached
between turns. Resolution produces a string; that string goes through the full
retrieval pipeline. An answer in turn five is supported by documents fetched
in turn five.

**Nothing crosses a conversation or a tenant.** History arrives as an argument,
already loaded by an owner-scoped repository query. This module performs no
I/O, holds no state between calls and has no way to reach a row it was not
handed, so the isolation property lives entirely in the SQL that produced the
turns rather than being re-implemented — and re-weakened — here.

What this is not: it is not coreference resolution. It is a bounded
substitution over a fixed product vocabulary, and it declines to guess. A
pronoun with no product in recent history resolves to nothing, the question
goes to retrieval bare, and retrieval abstains on its own. That is a worse
answer than a model could give and a much better failure than a confident
answer about the wrong product.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field

from app.services.assistant.topics import products_in_text

__all__ = [
    "HistoryTurn",
    "Resolution",
    "TurnRole",
    "resolve_references",
    "select_history",
]


class TurnRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class HistoryTurn:
    """One earlier message, reduced to what resolution needs.

    Carries no identifiers. A turn cannot be traced back to a row, a user or a
    tenant from here, which keeps this module incapable of leaking one into a
    prompt even by accident.
    """

    role: TurnRole
    content: str


@dataclass(frozen=True, slots=True)
class Resolution:
    """The question to actually run, and an account of how it was derived."""

    #: What goes to scope classification, retrieval and the provider.
    question: str
    #: Exactly what the user typed. Stored and displayed unchanged.
    original: str
    #: Products pulled from earlier user turns to fill a reference.
    referents: tuple[str, ...] = field(default_factory=tuple)
    #: True when a reference was detected but history offered nothing to fill
    #: it. The question runs unresolved and will usually abstain — surfaced so
    #: a caller can say "I am not sure what 'it' refers to" rather than
    #: pretending the abstention was about the corpus.
    unresolved_reference: bool = False

    @property
    def was_rewritten(self) -> bool:
        return self.question != self.original


# --------------------------------------------------------------------------- #
# Detecting that a question depends on an earlier one
# --------------------------------------------------------------------------- #

#: Pronouns and determiners standing in for a product. `\bit\b` is safe
#: because English does not use "it" as a noun elsewhere in this register, but
#: "that" and "this" are constrained to a following noun ("that card", "this
#: account") or an end-of-clause position, so "what is that fee for" resolves
#: while "is that so" does not drag in a product.
_REFERENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(it|its|it's|they|them|their|theirs|these|those)\b", re.IGNORECASE),
    re.compile(r"\b(that|this)\s+(one|product|account|card|loan|deposit|scheme)\b", re.IGNORECASE),
    re.compile(r"\bthe\s+(other|first|second|latter|former)\s+(one|product)?\b", re.IGNORECASE),
    re.compile(r"\b(both|either)\s+(of\s+)?(them|these|those)\b", re.IGNORECASE),
    # Elliptical openers: the question has no verb phrase of its own and
    # inherits the topic wholesale. "What about the fees?", "And the tenure?"
    re.compile(r"^\s*(?:and|but|so)?\s*(?:what|how)\s+about\b", re.IGNORECASE),
    re.compile(r"^\s*(?:and|but)\s+(?:the|for)\b", re.IGNORECASE),
)

#: Hindi and Hinglish equivalents. Devanagari gets whitespace edges rather than
#: `\b` for the reason recorded at length in `answers/scope.py`: Python's `\b`
#: is defined against `\w`, which excludes combining marks, so a word ending in
#: a matra has no boundary after it and `\bइसका\b` never matches.
_DEVA_EDGE = r"(?:^|[\s,;:।])"
_REFERENCE_PATTERNS_DEVA: tuple[re.Pattern[str], ...] = (
    re.compile(_DEVA_EDGE + r"(इसका|इसकी|इसके|इसमें|उसका|उसकी|उसके|उसमें|इनका|उनका|दोनों)"),
    re.compile(r"\b(iska|iski|iske|uska|uski|uske|inka|unka|dono|usme|isme)\b", re.IGNORECASE),
    # Elliptical openers. "और first year free hai kya?" and "Aur iske
    # documents?" are the Hindi/Hinglish form of "And the tenure?" — the
    # question carries no pronoun at all and inherits its topic wholesale.
    #
    # The English rule above demands `and` be followed by `the`/`for`, because
    # bare "and …" is a common way to start an ordinary English sentence. The
    # same caution is unnecessary here: a question opening with `और`/`aur` is
    # a continuation, and `resolve_references` independently declines to
    # inherit anything when the question names its own product.
    re.compile(r"^\s*(?:और|तो)\b", re.UNICODE),
    re.compile(r"^\s*(?:aur|toh|to)\s+", re.IGNORECASE),
)

#: A question asking for a second product to be set against the first.
_COMPARISON_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(compare|versus|vs\.?|difference|better|cheaper)\b", re.IGNORECASE),
    re.compile(r"\bthe\s+other\s+(one|product)?\b", re.IGNORECASE),
)


def _has_reference(question: str) -> bool:
    return any(
        pattern.search(question) for pattern in (*_REFERENCE_PATTERNS, *_REFERENCE_PATTERNS_DEVA)
    )


def _wants_comparison(question: str) -> bool:
    return any(pattern.search(question) for pattern in _COMPARISON_PATTERNS)


def _referent_sources(history: tuple[HistoryTurn, ...]) -> tuple[str, ...]:
    """The turns a referent may be drawn from: the user's own, newest first.

    Assistant turns are excluded here rather than filtered at the call site,
    so the rule is enforced in one place and a future caller cannot opt out of
    it by passing a differently-built list. See the module docstring for why
    this matters more than it looks.
    """
    return tuple(turn.content for turn in reversed(history) if turn.role is TurnRole.USER)


# --------------------------------------------------------------------------- #
# Bounding what gets loaded
# --------------------------------------------------------------------------- #


def select_history(
    turns: tuple[HistoryTurn, ...],
    *,
    max_turns: int,
    max_chars: int,
) -> tuple[HistoryTurn, ...]:
    """Keep the most recent turns within both budgets.

    Oldest first in, oldest first out. Turns are kept or dropped whole: a
    half-truncated question resolves to a product the user did not mention,
    which is worse than not resolving at all.

    Both limits are needed. `max_turns` bounds the database read; `max_chars`
    bounds what a single pasted wall of text can do to the budget, because one
    8,000-character turn is within any sensible turn count and still too big.
    """
    if max_turns <= 0 or max_chars <= 0 or not turns:
        return ()

    recent = turns[-max_turns:]

    kept: list[HistoryTurn] = []
    budget = max_chars
    for turn in reversed(recent):
        cost = len(turn.content)
        if cost > budget:
            break
        kept.append(turn)
        budget -= cost

    kept.reverse()
    return tuple(kept)


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #

#: Cap on appended context. Resolution adds a clause, not a transcript.
_MAX_REFERENTS = 2


def resolve_references(question: str, history: tuple[HistoryTurn, ...]) -> Resolution:
    """Rewrite a follow-up into a question that stands on its own.

    Returns the original unchanged when there is nothing to resolve: no
    history, no reference marker, or the question already names a product. The
    last of those is what keeps "what are the credit card fees?" from being
    contaminated by an earlier turn about home loans — an explicit topic always
    wins over an inherited one.
    """
    original = question
    stripped = question.strip()

    if not stripped:
        return Resolution(question=original, original=original)

    # NOTE: an empty history does NOT short-circuit here, and that is the
    # point. "What about its fees?" as the first message of a thread is an
    # unresolvable reference, and saying so is far more useful than letting it
    # reach retrieval and come back as "the corpus does not cover this" —
    # which would be a false explanation of a true abstention. Falling through
    # lets the `not referents` branch below report it honestly.
    if not _has_reference(stripped):
        return Resolution(question=original, original=original)

    # An explicit product in the question overrides anything in history. Only
    # when a comparison is being asked for does an earlier product still get
    # pulled in, because "compare it with the other one" names one side and
    # needs the other.
    own_products = products_in_text(stripped)
    comparison = _wants_comparison(stripped)
    if own_products and not comparison:
        return Resolution(question=original, original=original)

    wanted = _MAX_REFERENTS if comparison else 1

    referents: list[str] = []
    for content in _referent_sources(history):
        for label in products_in_text(content):
            if label not in referents and label not in own_products:
                referents.append(label)
            if len(referents) >= wanted:
                break
        if len(referents) >= wanted:
            break

    if not referents:
        return Resolution(
            question=original,
            original=original,
            unresolved_reference=True,
        )

    # Appended as a parenthetical rather than substituted into the sentence.
    # Substitution would need to agree in number and case to stay grammatical,
    # and a wrong substitution silently changes what was asked; appending
    # cannot corrupt the user's words because it does not touch them.
    context = ", ".join(referents)
    resolved = f"{stripped} (referring to: {context})"

    return Resolution(
        question=resolved,
        original=original,
        referents=tuple(referents),
    )
