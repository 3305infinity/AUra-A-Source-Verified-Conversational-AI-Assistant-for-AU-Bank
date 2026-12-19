"""Measure Hindi / Hinglish / English behaviour against synthetic fixtures.

    python scripts/evaluate_multilingual.py
    python scripts/evaluate_multilingual.py --verbose
    python scripts/evaluate_multilingual.py --understanding-only   # no database

READ THIS BEFORE QUOTING A NUMBER FROM IT
-----------------------------------------
There are two very different kinds of figure in this report, and they do not
carry the same weight.

**Part A and Part B measure code, and the numbers transfer.** Language
detection, lexicon normalisation, intent routing and cross-language reference
resolution read the *question* and nothing else. The questions here are real
sentences of the kind Indian retail-banking customers actually write —
Devanagari, Roman-script Hinglish, code-mixed clauses, dropped vowels, the
abbreviations everybody uses. No corpus is involved, so these scores say what
they appear to say: this is how often the understanding layer gets a question
of this shape right.

**Part C measures the answer pipeline over invented documents, and the numbers
do not transfer.** The passages describe a bank that does not exist. What Part
C genuinely establishes is whether a non-English question can reach English
evidence at all, whether figures survive, whether citations survive, and
whether abstention still fires in Hindi — all properties of the code. What it
cannot establish is how accurately AUra answers anything about AU Bank. The
AU Bank corpus is not indexed; see docs/multilingual.md.

Nothing here measures speech. Transcription is exercised against real recorded
audio in `tests/integration/test_voice_input.py`, which is the only place a
claim about ASR quality can honestly come from.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

from tests.fixtures.answer_corpus import MULTILINGUAL_DOCUMENTS  # noqa: E402
from tests.fixtures.loader import load_synthetic_corpus  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.services.answers.base import AnswerState, Language  # noqa: E402
from app.services.answers.language import detect_language, facts_preserved  # noqa: E402
from app.services.answers.messages import MessageKey, for_language  # noqa: E402
from app.services.answers.providers.extractive import ExtractiveAnswerProvider  # noqa: E402
from app.services.answers.service import AnswerRequest, AnswerService  # noqa: E402
from app.services.assistant.history import (  # noqa: E402
    HistoryTurn,
    TurnRole,
    resolve_references,
)
from app.services.assistant.intent import Intent, classify_intent  # noqa: E402
from app.services.assistant.multilingual import normalise_query  # noqa: E402
from app.services.assistant.topics import products_in_text  # noqa: E402

BANNER = "SYNTHETIC FIXTURE RESULTS - NOT AU BANK ANSWER ACCURACY"


# --------------------------------------------------------------------------- #
# Part A — understanding one question
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class UnderstandingCase:
    """One question and everything that should be derived from it.

    `products` is the set expected *after* normalisation, because that is what
    retrieval and reference resolution actually see. `intent` is optional: a
    few cases exist only to exercise detection or normalisation and asserting
    a route for them would be inventing a requirement.
    """

    name: str
    text: str
    language: Language
    intent: Intent | None = None
    products: tuple[str, ...] = ()
    #: True when the lexicon is expected to contribute English anchors. False
    #: asserts the opposite — an English question must come through untouched.
    augmented: bool = False
    #: What makes this case hard. Printed with failures.
    note: str = ""


UNDERSTANDING_CASES: tuple[UnderstandingCase, ...] = (
    # --- English baseline. Nothing may be rewritten. ------------------------
    UnderstandingCase(
        "en-minimum-balance",
        "What is the minimum balance for a savings account?",
        Language.ENGLISH,
        Intent.FAQ,
        ("savings account",),
        augmented=False,
        note="English must pass through the normaliser unchanged",
    ),
    UnderstandingCase(
        "en-card-fee",
        "What is the annual debit card fee?",
        Language.ENGLISH,
        Intent.FAQ,
        ("debit card",),
        augmented=False,
        note="'card' once matched 'rd' and pulled in recurring deposit",
    ),
    UnderstandingCase(
        "en-eligibility",
        "Who is eligible for a home loan and what documents are needed?",
        Language.ENGLISH,
        Intent.ELIGIBILITY_DOCUMENTS,
        ("home loan",),
    ),
    # --- Devanagari Hindi ---------------------------------------------------
    UnderstandingCase(
        "hi-minimum-balance",
        "बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?",
        Language.HINDI,
        Intent.FAQ,
        ("savings account",),
        augmented=True,
        note="request example; oblique 'खाते' not the citation form 'खाता'",
    ),
    UnderstandingCase(
        "hi-card-fee",
        "डेबिट कार्ड की वार्षिक फीस कितनी है?",
        Language.HINDI,
        Intent.FAQ,
        ("debit card",),
        augmented=True,
    ),
    UnderstandingCase(
        "hi-fd-rate",
        "सावधि जमा पर ब्याज दर क्या है?",
        Language.HINDI,
        Intent.FAQ,
        ("fixed deposit",),
        augmented=True,
    ),
    UnderstandingCase(
        "hi-documents",
        "होम लोन के लिए कौन से कागजात चाहिए?",
        Language.HINDI,
        Intent.ELIGIBILITY_DOCUMENTS,
        ("home loan",),
        augmented=True,
        note="'कागजात' is the colloquial word; documents routing must see it",
    ),
    UnderstandingCase(
        "hi-account-specific",
        "मेरे खाते में कितना बैलेंस है?",
        Language.HINDI,
        Intent.ACCOUNT_HANDOFF,
        augmented=True,
        note="account-specific refusal must fire in Devanagari too",
    ),
    # --- Roman-script Hinglish ---------------------------------------------
    UnderstandingCase(
        "hinglish-minimum-balance",
        "Savings account ka minimum balance kitna hai?",
        Language.HINGLISH,
        Intent.FAQ,
        ("savings account",),
        augmented=False,
        note=(
            "request example. Hinglish grammar, English nouns throughout — "
            "nothing for the lexicon to add, and adding something anyway "
            "would be the failure"
        ),
    ),
    UnderstandingCase(
        "hinglish-fd-rates",
        "Mujhe FD ke interest rates batao.",
        Language.HINGLISH,
        Intent.FAQ,
        ("fixed deposit",),
        augmented=True,
        note="request example; 'FD' is an abbreviation, not a word in any lexicon",
    ),
    UnderstandingCase(
        "hinglish-card-fee",
        "Debit card ki annual fees kya hai?",
        Language.HINGLISH,
        Intent.FAQ,
        ("debit card",),
        note="request example",
    ),
    UnderstandingCase(
        "hinglish-documents",
        "Home loan ke liye kya documents chahiye?",
        Language.HINGLISH,
        Intent.ELIGIBILITY_DOCUMENTS,
        ("home loan",),
        note="request example; routed to FAQ before the Hinglish verbs were added",
    ),
    UnderstandingCase(
        "hinglish-eligibility-colloquial",
        "Personal loan kaun le sakta hai?",
        Language.HINGLISH,
        Intent.ELIGIBILITY_DOCUMENTS,
        ("personal loan",),
        note="eligibility asked as 'who can take', with no eligibility noun at all",
    ),
    UnderstandingCase(
        "hinglish-typos",
        "bachat khate ka minimm balanc kitna hona chahiye",
        Language.HINGLISH,
        products=("savings account",),
        augmented=True,
        note="two misspellings and no punctuation; the product must still resolve",
    ),
    UnderstandingCase(
        "hinglish-short-form",
        "RD aur FD me kya antar hai?",
        Language.HINGLISH,
        Intent.PRODUCT_COMPARISON,
        ("recurring deposit", "fixed deposit"),
        augmented=True,
        note="two abbreviations in one clause; 'rd' must not match inside 'card'",
    ),
    # --- Code-mixed within one sentence ------------------------------------
    UnderstandingCase(
        "mixed-script-fd",
        "FD ki ब्याज दर kitni hai?",
        Language.HINDI,
        products=("fixed deposit",),
        augmented=True,
        note="Devanagari and Latin in the same clause",
    ),
    UnderstandingCase(
        "mixed-emi",
        "10 lakh ke home loan par EMI kitni banegi 8.5% par 20 saal ke liye?",
        Language.HINGLISH,
        Intent.EMI_CALCULATION,
        ("home loan",),
        note="calculator routing with the figures written in Hinglish",
    ),
    UnderstandingCase(
        "hinglish-out-of-domain",
        "Kal mausam kaisa rahega?",
        Language.HINGLISH,
        Intent.OUT_OF_SCOPE,
        note="out-of-domain refusal in Hinglish",
    ),
)


# --------------------------------------------------------------------------- #
# Part B — a reference that crosses languages
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ConversationCase:
    """A sequence of user turns, with the product each one must end up about.

    Assistant turns are never included. Reference resolution reads user turns
    only — an earlier answer is not evidence and must not become a referent —
    and a case file that fed answers back in would quietly test the opposite
    of the rule.
    """

    name: str
    turns: tuple[tuple[str, tuple[str, ...]], ...]
    note: str = ""


CONVERSATION_CASES: tuple[ConversationCase, ...] = (
    ConversationCase(
        "request-example-en-to-hinglish-to-hindi",
        (
            ("What is the annual debit card fee?", ("debit card",)),
            ("Iska eligibility kya hai?", ("debit card",)),
            ("और first year free hai kya?", ("debit card",)),
        ),
        note="the exact three turns from the request",
    ),
    ConversationCase(
        "hindi-then-english-pronoun",
        (
            ("सावधि जमा पर ब्याज दर क्या है?", ("fixed deposit",)),
            ("What is the minimum tenure for it?", ("fixed deposit",)),
        ),
        note="Devanagari topic, English pronoun",
    ),
    ConversationCase(
        "hinglish-then-devanagari-pronoun",
        (
            ("Home loan ke liye kya documents chahiye?", ("home loan",)),
            ("इसकी ब्याज दर कितनी है?", ("home loan",)),
        ),
        note="Hinglish topic, Devanagari possessive",
    ),
    ConversationCase(
        "new-product-overrides-the-reference",
        (
            ("Debit card ki annual fees kya hai?", ("debit card",)),
            ("Aur credit card ki fees?", ("credit card",)),
        ),
        note="an elliptical opener must not inherit when a product is named",
    ),
    ConversationCase(
        "topic-switch-keeps-its-own-product",
        (
            ("What is the annual debit card fee?", ("debit card",)),
            ("Personal loan ki eligibility kya hai?", ("personal loan",)),
        ),
        note="an unrelated question must not drag the old topic along",
    ),
)


# --------------------------------------------------------------------------- #
# Part C — answering in the question's language
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class AnswerCase:
    name: str
    question: str
    language: Language
    expected_state: AnswerState
    #: Figures that must appear in the answer exactly as the source wrote them.
    must_preserve: tuple[str, ...] = ()
    #: Substring that must appear in `unanswered_aspects`. Set on cases where
    #: the corpus genuinely says nothing about part of the question: naming
    #: the gap is the behaviour under test, and inventing a figure instead is
    #: the failure it exists to catch.
    expects_unanswered: str | None = None
    note: str = ""


ANSWER_CASES: tuple[AnswerCase, ...] = (
    AnswerCase(
        "en-minimum-balance",
        "What is the minimum balance for a savings account?",
        Language.ENGLISH,
        AnswerState.ANSWERED,
        ("5,000",),
        note="English control; everything below is the same corpus, other scripts",
    ),
    AnswerCase(
        "hi-minimum-balance",
        "बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?",
        Language.HINDI,
        AnswerState.ANSWERED,
        ("5,000",),
        note="Devanagari question, English evidence",
    ),
    AnswerCase(
        "hinglish-minimum-balance",
        "Savings account ka minimum balance kitna hai?",
        Language.HINGLISH,
        AnswerState.ANSWERED,
        ("5,000",),
    ),
    AnswerCase(
        "hinglish-card-fee",
        "Debit card ki annual fees kya hai?",
        Language.HINGLISH,
        AnswerState.ANSWERED,
        ("250",),
    ),
    AnswerCase(
        "hinglish-fd-rate",
        "Mujhe FD ke interest rates batao.",
        Language.HINGLISH,
        AnswerState.ANSWERED,
        ("6.75",),
        note="the rate must not be rounded, reformatted or converted",
    ),
    AnswerCase(
        "hi-savings-eligibility",
        "बचत खाता कौन खोल सकता है?",
        Language.HINDI,
        AnswerState.ANSWERED,
        ("18",),
    ),
    AnswerCase(
        "hinglish-missing-charge",
        "Savings account band karne ka charge kitna hai?",
        Language.HINGLISH,
        AnswerState.PARTIAL,
        expects_unanswered="fee or charge",
        note=(
            "no document states a closure charge. Retrieval finds the savings "
            "account, so the honest outcome is a partial answer that names the "
            "missing charge — not a flat abstention, and certainly not a number"
        ),
    ),
    AnswerCase(
        "hinglish-unrelated-product",
        "Locker ka kiraya kitna hai?",
        Language.HINGLISH,
        AnswerState.INSUFFICIENT_EVIDENCE,
        note="this corpus has no locker document at all; abstention in Hinglish",
    ),
    AnswerCase(
        "hi-account-specific",
        "मेरे खाते में कितना बैलेंस है?",
        Language.HINDI,
        AnswerState.OUT_OF_SCOPE,
        note="account-specific refusal, asked in Devanagari",
    ),
)


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #


@dataclass
class Counter:
    """Hits over attempts, so an unmeasured dimension reports no score at all."""

    hits: int = 0
    total: int = 0

    def record(self, ok: bool) -> None:
        self.total += 1
        self.hits += 1 if ok else 0

    @property
    def rate(self) -> float | None:
        return self.hits / self.total if self.total else None


@dataclass
class Metrics:
    detection: Counter = field(default_factory=Counter)
    detection_by_language: dict[str, Counter] = field(default_factory=dict)
    intent: Counter = field(default_factory=Counter)
    products: Counter = field(default_factory=Counter)
    normalisation: Counter = field(default_factory=Counter)

    reference: Counter = field(default_factory=Counter)
    cross_language_reference: Counter = field(default_factory=Counter)

    answer_state: Counter = field(default_factory=Counter)
    numeric_preservation: Counter = field(default_factory=Counter)
    citation_coverage: Counter = field(default_factory=Counter)
    abstention: Counter = field(default_factory=Counter)
    gap_named: Counter = field(default_factory=Counter)
    message_language: Counter = field(default_factory=Counter)
    mismatch_disclosure: Counter = field(default_factory=Counter)

    failures: list[str] = field(default_factory=list)

    def detection_for(self, language: Language) -> Counter:
        return self.detection_by_language.setdefault(language.value, Counter())

    def fail(self, message: str) -> None:
        self.failures.append(message)


ABSTAINING = {
    AnswerState.INSUFFICIENT_EVIDENCE,
    AnswerState.OUT_OF_SCOPE,
    AnswerState.GENERATION_FAILED,
}


# --------------------------------------------------------------------------- #
# Runners
# --------------------------------------------------------------------------- #


def run_understanding(metrics: Metrics, *, verbose: bool) -> None:
    for case in UNDERSTANDING_CASES:
        problems: list[str] = []

        detected = detect_language(case.text)
        detection_ok = detected is case.language
        metrics.detection.record(detection_ok)
        metrics.detection_for(case.language).record(detection_ok)
        if not detection_ok:
            problems.append(f"detected {detected.value}, expected {case.language.value}")

        normalised = normalise_query(case.text, language=detected)

        normalisation_ok = normalised.was_augmented is case.augmented
        metrics.normalisation.record(normalisation_ok)
        if not normalisation_ok:
            detail = (
                "added nothing" if case.augmented else f"rewrote it to {normalised.normalised!r}"
            )
            problems.append(f"normalisation {detail}")

        if case.intent is not None:
            # Intent is classified on the user's own words. Routing reads
            # question shape, not vocabulary coverage, and feeding it the
            # augmented form would measure the lexicon twice.
            decision = classify_intent(case.text)
            intent_ok = decision.intent is case.intent
            metrics.intent.record(intent_ok)
            if not intent_ok:
                problems.append(f"routed to {decision.intent.value}, expected {case.intent.value}")

        if case.products:
            found = products_in_text(normalised.normalised)
            products_ok = set(found) == set(case.products)
            metrics.products.record(products_ok)
            if not products_ok:
                problems.append(f"products {found} != {case.products}")

        if verbose:
            mark = "ok  " if not problems else "FAIL"
            added = len(normalised.mappings)
            print(f"  [{mark}] A/{case.name}: {detected.value}, +{added} term(s)")
        for problem in problems:
            metrics.fail(f"A/{case.name}: {problem}" + (f" ({case.note})" if case.note else ""))


def run_conversations(metrics: Metrics, *, verbose: bool) -> None:
    for case in CONVERSATION_CASES:
        history: list[HistoryTurn] = []
        languages: list[Language] = []

        for index, (question, expected) in enumerate(case.turns):
            languages.append(detect_language(question))
            resolution = resolve_references(question, tuple(history))

            # The product the turn is *about*: whatever it names itself, plus
            # anything inherited from earlier turns.
            normalised = normalise_query(resolution.question)
            subject = set(products_in_text(normalised.normalised)) | set(resolution.referents)
            ok = subject == set(expected)

            metrics.reference.record(ok)
            # A turn counts as cross-language when its language differs from
            # the turn before it. That is the dimension the request asks for,
            # and it is a strict subset of the above.
            if index > 0 and languages[index] is not languages[index - 1]:
                metrics.cross_language_reference.record(ok)

            if not ok:
                metrics.fail(
                    f"B/{case.name} turn {index + 1}: about {sorted(subject)}, "
                    f"expected {sorted(expected)}" + (f" ({case.note})" if case.note else "")
                )

            if verbose:
                mark = "ok  " if ok else "FAIL"
                print(
                    f"  [{mark}] B/{case.name} turn {index + 1} "
                    f"[{languages[index].value}]: {sorted(subject)}"
                )

            history.append(HistoryTurn(role=TurnRole.USER, content=question))
            # The assistant's reply is deliberately not appended. See the
            # `ConversationCase` docstring.


async def run_answers(session, settings, metrics: Metrics, *, verbose: bool) -> None:  # type: ignore[no-untyped-def]
    for case in ANSWER_CASES:
        corpus = await load_synthetic_corpus(
            session,
            settings,
            subject=f"mleval_{uuid.uuid4().hex[:10]}",
            documents=MULTILINGUAL_DOCUMENTS,
        )
        await session.flush()

        service = AnswerService(session, settings, provider=ExtractiveAnswerProvider())
        result = await service.answer(
            AnswerRequest(question=case.question, language=case.language), corpus.owner.id
        )
        answer = result.answer
        problems: list[str] = []

        state_ok = answer.state is case.expected_state
        metrics.answer_state.record(state_ok)
        if not state_ok:
            problems.append(f"state {answer.state.value}, expected {case.expected_state.value}")

        if case.expected_state in ABSTAINING:
            metrics.abstention.record(answer.state in ABSTAINING)

        if case.expects_unanswered:
            named = any(case.expects_unanswered in aspect for aspect in answer.unanswered_aspects)
            metrics.gap_named.record(named)
            if not named:
                problems.append(
                    f"did not name '{case.expects_unanswered}' as unestablished; "
                    f"said {answer.unanswered_aspects}"
                )

        for claim in answer.claims:
            metrics.citation_coverage.record(bool(claim.citations))
            if not claim.citations:
                problems.append("a claim carried no citation")

        if case.must_preserve:
            sources = [item.content for item in result.retrieval.evidence]
            exact = all(token in answer.text for token in case.must_preserve)
            preserved = exact and facts_preserved(answer.text, sources)
            metrics.numeric_preservation.record(preserved)
            if not preserved:
                missing = [t for t in case.must_preserve if t not in answer.text]
                problems.append(f"figures not preserved: {missing or 'altered elsewhere'}")

        # Every user-facing sentence the system wrote itself — limitations and
        # refusal text — must be in the question's language. The claims are
        # quoted evidence and are exempt: they are the source's words, and
        # rewriting them is the one thing this system must never do.
        if case.language is not Language.ENGLISH:
            authored = list(answer.limitations)
            if authored:
                in_language = all(detect_language(text) is case.language for text in authored)
                metrics.message_language.record(in_language)
                if not in_language:
                    offenders = [t for t in authored if detect_language(t) is not case.language]
                    problems.append(f"system text not in {case.language.value}: {offenders[:1]}")

            # When the answer came back in a different language from the
            # question, the system has to say so rather than ship an English
            # paragraph under a `language=hi` label.
            if answer.claims:
                answered_in = detect_language(" ".join(c.text for c in answer.claims))
                if answered_in is not case.language:
                    expected_note = for_language(
                        MessageKey.EVIDENCE_LANGUAGE_DIFFERS, case.language
                    )
                    disclosed = expected_note in answer.limitations
                    metrics.mismatch_disclosure.record(disclosed)
                    if not disclosed:
                        problems.append("answered in another language without saying so")

        if verbose:
            mark = "ok  " if not problems else "FAIL"
            print(
                f"  [{mark}] C/{case.name} [{case.language.value}]: "
                f"{answer.state.value}, {len(answer.claims)} claim(s)"
            )
        for problem in problems:
            metrics.fail(f"C/{case.name}: {problem}" + (f" ({case.note})" if case.note else ""))

        await session.delete(corpus.owner)
        await session.flush()


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #


def _row(label: str, counter: Counter) -> tuple[str, str]:
    if counter.rate is None:
        return label, "    n/a"
    return label, f"{counter.rate:>7.3f}  ({counter.hits}/{counter.total})"


def print_report(metrics: Metrics, *, with_answers: bool) -> None:
    sections: list[tuple[str, list[tuple[str, Counter]]]] = [
        (
            "A. Understanding the question (measures code; transfers to real use)",
            [
                ("Language detection", metrics.detection),
                *(
                    (f"  ... {language}", counter)
                    for language, counter in sorted(metrics.detection_by_language.items())
                ),
                ("Intent identification", metrics.intent),
                ("Product / reference resolution", metrics.products),
                ("Normalisation correctness", metrics.normalisation),
            ],
        ),
        (
            "B. Multi-turn context (measures code; transfers to real use)",
            [
                ("Referent correctness, all turns", metrics.reference),
                ("... turns that changed language", metrics.cross_language_reference),
            ],
        ),
    ]

    if with_answers:
        sections.append(
            (
                "C. Answering over SYNTHETIC documents (code only; not AU Bank accuracy)",
                [
                    ("Answer-state accuracy", metrics.answer_state),
                    ("Numeric preservation", metrics.numeric_preservation),
                    ("Citation coverage", metrics.citation_coverage),
                    ("Correct abstention", metrics.abstention),
                    ("Missing aspect named, not invented", metrics.gap_named),
                    ("System text in user's language", metrics.message_language),
                    ("Language-mismatch disclosed", metrics.mismatch_disclosure),
                ],
            )
        )

    rows = [row for _, items in sections for row in items]
    width = max(len(label) for label, _ in rows) + 2

    for title, items in sections:
        print()
        print(title)
        print("-" * len(title))
        for label, counter in items:
            name, value = _row(label, counter)
            print(f"{name:<{width}}{value}")

    if metrics.failures:
        print()
        print(f"FAILURES ({len(metrics.failures)})")
        for failure in metrics.failures:
            print(f"  - {failure}")


async def run(args: argparse.Namespace) -> int:
    settings = get_settings().model_copy(
        update={
            "answer_provider": "extractive",
            # Same reason as evaluate_answers.py: the fake embedding
            # provider's similarities are arbitrary, so the production floor
            # would abstain before the answer layer was reached. Tenant,
            # approval and version filters are untouched.
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )

    print()
    print("=" * 78)
    print(BANNER)
    print("=" * 78)
    print(f"Understanding cases: {len(UNDERSTANDING_CASES)}")
    print(f"Conversation cases:  {len(CONVERSATION_CASES)}")
    print(
        f"Answer cases:        "
        f"{0 if args.understanding_only else len(ANSWER_CASES)} (synthetic 'Testbank')"
    )
    print(f"Answer provider:     {settings.answer_provider} (quotes evidence; cannot translate)")
    print()
    print("No hosted LLM was used. No translation service was called. No audio")
    print("was transcribed here. No authorised AU Bank content was involved.")
    print()

    metrics = Metrics()

    if args.verbose:
        print("Part A - understanding")
    run_understanding(metrics, verbose=args.verbose)
    if args.verbose:
        print()
        print("Part B - multi-turn")
    run_conversations(metrics, verbose=args.verbose)

    if not args.understanding_only:
        if args.verbose:
            print()
            print("Part C - answering")
        init_engine(settings)
        try:
            async with get_sessionmaker()() as session:
                try:
                    await run_answers(session, settings, metrics, verbose=args.verbose)
                    await session.commit()
                finally:
                    # Evaluation writes real rows. Roll back anything
                    # outstanding so a failed run leaves no fixture tenants.
                    await session.rollback()
        finally:
            await dispose_engine()

    print_report(metrics, with_answers=not args.understanding_only)

    print()
    print("Parts A and B measure the understanding layer on realistic questions;")
    print("those figures mean what they say. Part C runs over invented documents")
    print("about a bank that does not exist and establishes only that the")
    print("pipeline works, not how accurately AUra answers questions about AU")
    print("Bank. See docs/multilingual.md.")
    print()
    print(BANNER)
    return 1 if metrics.failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate Hindi/Hinglish/English understanding and answering. "
            "NOT an AU Bank benchmark."
        ),
    )
    parser.add_argument("--verbose", action="store_true", help="Print per-case outcomes.")
    parser.add_argument(
        "--understanding-only",
        action="store_true",
        help="Run Parts A and B only. Needs no database and no embedding model.",
    )
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
