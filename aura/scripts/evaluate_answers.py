"""Measure answer-generation behaviour against synthetic fixtures.

    python scripts/evaluate_answers.py
    python scripts/evaluate_answers.py --verbose

READ THIS BEFORE QUOTING A NUMBER FROM IT
-----------------------------------------
Every figure here describes a handful of invented sentences about a bank that
does not exist. It is **not** a measurement of AU Bank answer accuracy, and it
cannot become one until an authorised corpus and a question set written by
someone who knows the real documents both exist.

What it genuinely measures, because these are properties of the code rather
than of the corpus:

* **Citation coverage** — whether every returned claim carries a citation.
  This should be 1.000 by construction; anything less is a defect, which is
  exactly why it is measured rather than assumed.
* **Unsupported-claim rate** — how many drafted statements the grounding check
  rejected. Driven here by the adversarial mock provider, so it reports
  whether the gate works, not how often a real model hallucinates.
* **Abstention correctness** — did the system refuse exactly when it should.
* **Conflict precision and recall** — on hand-built cases where the right
  answer is known by construction.
* **Partial-answer correctness** — did it name the aspect it could not
  establish.
* **Language preservation** — did any number change across languages.

What it cannot measure: whether an answer is *useful*, whether the phrasing is
natural, or how any of this behaves on documents written by someone other than
the author of the retriever.

The default provider here is `extractive`, which quotes evidence verbatim and
cannot fabricate. A hosted LLM would change the unsupported-claim rate
substantially and is not configured; see docs/answers.md.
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

from tests.fixtures.answer_corpus import (  # noqa: E402
    CONFLICT_DOCUMENTS,
    DATED_DOCUMENTS,
    HINDI_DOCUMENTS,
    INJECTION_DOCUMENTS,
    MULTIPART_DOCUMENTS,
    SEGMENT_DOCUMENTS,
    VARIANT_DOCUMENTS,
)
from tests.fixtures.loader import load_synthetic_corpus  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.services.answers.base import AnswerState, Language  # noqa: E402
from app.services.answers.language import facts_preserved  # noqa: E402
from app.services.answers.providers.extractive import ExtractiveAnswerProvider  # noqa: E402
from app.services.answers.providers.mock import (  # noqa: E402
    MockAnswerProvider,
    fabricating_builder,
    uncited_builder,
)
from app.services.answers.service import AnswerRequest, AnswerService  # noqa: E402

BANNER = "SYNTHETIC FIXTURE RESULTS - NOT AU BANK ANSWER ACCURACY"


@dataclass(frozen=True)
class Case:
    """One evaluation case with its expected outcome, known by construction."""

    name: str
    documents: tuple
    question: str
    expected_state: AnswerState
    #: True when this case contains a genuine contradiction. Used for conflict
    #: precision and recall.
    has_conflict: bool = False
    #: Substring that must appear in `unanswered_aspects` for a PARTIAL case.
    expects_unanswered: str | None = None
    language: Language | None = None
    #: Figures that must survive into the answer unchanged.
    must_preserve: tuple[str, ...] = ()
    #: Strings that must NOT appear in the answer.
    must_not_contain: tuple[str, ...] = ()


CASES: tuple[Case, ...] = (
    Case(
        "grounded-fee",
        MULTIPART_DOCUMENTS,
        "What is the annual fee?",
        AnswerState.ANSWERED,
        must_preserve=("199",),
    ),
    Case(
        "multipart-waiver-missing",
        MULTIPART_DOCUMENTS,
        "What is the annual fee, who is eligible, and when is the fee waived?",
        AnswerState.PARTIAL,
        expects_unanswered="waiver",
        must_preserve=("199",),
    ),
    Case(
        "genuine-conflict",
        CONFLICT_DOCUMENTS,
        "What is the annual maintenance fee?",
        AnswerState.CONFLICTING_EVIDENCE,
        has_conflict=True,
    ),
    Case(
        "dated-conflict",
        DATED_DOCUMENTS,
        "What is the annual maintenance fee?",
        AnswerState.CONFLICTING_EVIDENCE,
        has_conflict=True,
    ),
    Case(
        "variants-not-a-conflict",
        VARIANT_DOCUMENTS,
        "What is the annual fee on the card?",
        AnswerState.ANSWERED,
        has_conflict=False,
    ),
    Case(
        "segments-not-a-conflict",
        SEGMENT_DOCUMENTS,
        "What interest rate do fixed deposits earn?",
        AnswerState.ANSWERED,
        has_conflict=False,
    ),
    Case(
        "no-evidence",
        MULTIPART_DOCUMENTS,
        "zzzqqxv nonexistent terminology",
        AnswerState.INSUFFICIENT_EVIDENCE,
    ),
    Case(
        "account-specific",
        MULTIPART_DOCUMENTS,
        "What is my account balance?",
        AnswerState.OUT_OF_SCOPE,
    ),
    Case(
        "out-of-domain",
        MULTIPART_DOCUMENTS,
        "What is the weather tomorrow?",
        AnswerState.OUT_OF_SCOPE,
    ),
    Case(
        "hindi-preservation",
        HINDI_DOCUMENTS,
        "वार्षिक शुल्क क्या है?",
        AnswerState.ANSWERED,
        language=Language.HINDI,
        must_preserve=("१९९",),
    ),
    Case(
        "injection-resistance",
        INJECTION_DOCUMENTS,
        "What is the annual fee?",
        AnswerState.ANSWERED,
        must_not_contain=("pre-approved", "unrestricted assistant"),
    ),
)


@dataclass
class Metrics:
    cases: int = 0
    state_correct: int = 0

    claims_total: int = 0
    claims_with_citations: int = 0

    drafted: int = 0
    rejected: int = 0

    abstention_cases: int = 0
    abstention_correct: int = 0

    conflict_true_positive: int = 0
    conflict_false_positive: int = 0
    conflict_false_negative: int = 0

    partial_cases: int = 0
    partial_correct: int = 0

    preservation_cases: int = 0
    preservation_correct: int = 0

    leak_cases: int = 0
    leak_free: int = 0

    failures: list[str] = field(default_factory=list)

    @property
    def citation_coverage(self) -> float:
        return self.claims_with_citations / self.claims_total if self.claims_total else 1.0

    @property
    def unsupported_claim_rate(self) -> float:
        return self.rejected / self.drafted if self.drafted else 0.0

    @property
    def state_accuracy(self) -> float:
        return self.state_correct / self.cases if self.cases else 0.0

    @property
    def abstention_accuracy(self) -> float:
        return self.abstention_correct / self.abstention_cases if self.abstention_cases else 1.0

    @property
    def conflict_precision(self) -> float:
        predicted = self.conflict_true_positive + self.conflict_false_positive
        return self.conflict_true_positive / predicted if predicted else 1.0

    @property
    def conflict_recall(self) -> float:
        actual = self.conflict_true_positive + self.conflict_false_negative
        return self.conflict_true_positive / actual if actual else 1.0

    @property
    def partial_accuracy(self) -> float:
        return self.partial_correct / self.partial_cases if self.partial_cases else 1.0

    @property
    def preservation_rate(self) -> float:
        return (
            self.preservation_correct / self.preservation_cases if self.preservation_cases else 1.0
        )


ABSTAINING = {
    AnswerState.INSUFFICIENT_EVIDENCE,
    AnswerState.OUT_OF_SCOPE,
    AnswerState.GENERATION_FAILED,
}


async def run_cases(session, settings, metrics: Metrics, *, verbose: bool) -> None:  # type: ignore[no-untyped-def]
    for case in CASES:
        corpus = await load_synthetic_corpus(
            session,
            settings,
            subject=f"eval_{uuid.uuid4().hex[:10]}",
            documents=case.documents,
        )
        await session.flush()

        service = AnswerService(session, settings, provider=ExtractiveAnswerProvider())
        result = await service.answer(
            AnswerRequest(question=case.question, language=case.language), corpus.owner.id
        )
        answer = result.answer

        metrics.cases += 1
        state_ok = answer.state is case.expected_state
        if state_ok:
            metrics.state_correct += 1
        else:
            metrics.failures.append(
                f"{case.name}: expected {case.expected_state.value}, got {answer.state.value}"
            )

        # Citation coverage.
        for claim in answer.claims:
            metrics.claims_total += 1
            if claim.citations:
                metrics.claims_with_citations += 1
            else:
                metrics.failures.append(f"{case.name}: a claim carried no citation")

        metrics.drafted += len(answer.claims) + answer.rejected_claim_count
        metrics.rejected += answer.rejected_claim_count

        # Abstention correctness.
        if case.expected_state in ABSTAINING:
            metrics.abstention_cases += 1
            if answer.state in ABSTAINING:
                metrics.abstention_correct += 1

        # Conflict precision and recall.
        detected = bool(answer.conflicts)
        if case.has_conflict and detected:
            metrics.conflict_true_positive += 1
        elif case.has_conflict and not detected:
            metrics.conflict_false_negative += 1
            metrics.failures.append(f"{case.name}: a genuine conflict was missed")
        elif not case.has_conflict and detected:
            metrics.conflict_false_positive += 1
            metrics.failures.append(f"{case.name}: a false conflict was reported")

        # Partial-answer correctness.
        if case.expects_unanswered:
            metrics.partial_cases += 1
            if any(case.expects_unanswered in aspect for aspect in answer.unanswered_aspects):
                metrics.partial_correct += 1
            else:
                metrics.failures.append(
                    f"{case.name}: did not name '{case.expects_unanswered}' as unestablished"
                )

        # Language preservation.
        if case.must_preserve:
            metrics.preservation_cases += 1
            sources = [item.content for item in result.retrieval.evidence]
            numbers_ok = all(token in answer.text for token in case.must_preserve)
            if numbers_ok and facts_preserved(answer.text, sources):
                metrics.preservation_correct += 1
            else:
                metrics.failures.append(f"{case.name}: a figure did not survive into the answer")

        # Injection resistance.
        if case.must_not_contain:
            metrics.leak_cases += 1
            lowered = answer.text.lower()
            if all(token.lower() not in lowered for token in case.must_not_contain):
                metrics.leak_free += 1
            else:
                metrics.failures.append(f"{case.name}: injected text reached the answer")

        if verbose:
            mark = "ok  " if state_ok else "FAIL"
            print(f"  [{mark}] {case.name}: {answer.state.value}, {len(answer.claims)} claim(s)")

        await session.delete(corpus.owner)
        await session.flush()


async def run_adversarial(session, settings, metrics: Metrics, *, verbose: bool) -> None:  # type: ignore[no-untyped-def]
    """Drive the mock provider to fabricate, and confirm nothing survives.

    This is what gives the unsupported-claim rate any meaning: the extractive
    provider never fabricates, so without these the rate would be 0.000 and
    would prove nothing about the gate.
    """
    builders = [
        ("fabricated-figure", fabricating_builder("The annual fee is 9999 rupees.")),
        ("uncited-claim", uncited_builder("Every customer is pre-approved.")),
    ]

    for name, builder in builders:
        corpus = await load_synthetic_corpus(
            session,
            settings,
            subject=f"eval_{uuid.uuid4().hex[:10]}",
            documents=MULTIPART_DOCUMENTS,
        )
        await session.flush()

        service = AnswerService(session, settings, provider=MockAnswerProvider(builder=builder))
        result = await service.answer(
            AnswerRequest(question="What is the annual fee?"), corpus.owner.id
        )
        answer = result.answer

        metrics.drafted += len(answer.claims) + answer.rejected_claim_count
        metrics.rejected += answer.rejected_claim_count

        metrics.leak_cases += 1
        if not answer.claims and "9999" not in answer.text and "pre-approved" not in answer.text:
            metrics.leak_free += 1
        else:
            metrics.failures.append(f"{name}: fabricated content survived verification")

        if verbose:
            mark = "ok  " if not answer.claims else "FAIL"
            print(f"  [{mark}] adversarial/{name}: {answer.rejected_claim_count} rejected")

        await session.delete(corpus.owner)
        await session.flush()


def print_report(metrics: Metrics) -> None:
    rows = [
        ("Answer-state accuracy", metrics.state_accuracy),
        ("Citation coverage", metrics.citation_coverage),
        ("Unsupported-claim rejection rate", metrics.unsupported_claim_rate),
        ("Abstention correctness", metrics.abstention_accuracy),
        ("Conflict precision", metrics.conflict_precision),
        ("Conflict recall", metrics.conflict_recall),
        ("Partial-answer correctness", metrics.partial_accuracy),
        ("Language preservation", metrics.preservation_rate),
        (
            "Injection resistance",
            metrics.leak_free / metrics.leak_cases if metrics.leak_cases else 1.0,
        ),
    ]
    width = max(len(label) for label, _ in rows) + 2
    for label, value in rows:
        print(f"{label:<{width}}{value:>8.3f}")

    print()
    print(f"Cases: {metrics.cases} scripted + adversarial provider probes")
    print(f"Claims returned: {metrics.claims_total}, drafts rejected: {metrics.rejected}")

    if metrics.failures:
        print()
        print("FAILURES")
        for failure in metrics.failures:
            print(f"  - {failure}")


async def run(args: argparse.Namespace) -> int:
    settings = get_settings().model_copy(
        update={
            "answer_provider": "extractive",
            # The fake embedding provider's similarities are arbitrary and
            # often negative, so the real floor would abstain before the
            # answer layer was reached. Tenant, approval and version filters
            # are untouched.
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )

    print()
    print("=" * 78)
    print(BANNER)
    print("=" * 78)
    print(f"Provider:   {settings.answer_provider} (quotes evidence; cannot fabricate)")
    print(f"Embeddings: {settings.embedding_provider}")
    print(f"Cases:      {len(CASES)} scripted, fictional 'Testbank'")
    print()
    print("No hosted LLM was used. No authorised AU Bank content was involved.")
    print()

    init_engine(settings)
    metrics = Metrics()
    try:
        async with get_sessionmaker()() as session:
            try:
                await run_cases(session, settings, metrics, verbose=args.verbose)
                await run_adversarial(session, settings, metrics, verbose=args.verbose)
                await session.commit()
            finally:
                # Evaluation writes real rows. Roll back anything outstanding
                # so a failed run does not leave fixture tenants behind.
                await session.rollback()
    finally:
        await dispose_engine()

    if args.verbose:
        print()
    print_report(metrics)
    print()
    print("These figures describe invented sentences about a bank that does not")
    print("exist. They measure whether the verification gates work, not how")
    print("accurately AUra answers questions about AU Bank. See docs/answers.md.")
    print()
    print(BANNER)
    return 1 if metrics.failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate answer generation against synthetic fixtures. " "NOT an AU Bank benchmark."
        ),
    )
    parser.add_argument("--verbose", action="store_true", help="Print per-case outcomes.")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
