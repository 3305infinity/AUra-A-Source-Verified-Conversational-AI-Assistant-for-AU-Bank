"""Run the dataset against the real stack and record what happened.

What this runs
--------------
`AssistantService`, not `AnswerService` — the whole path a question takes:
credential screening, reference resolution, language detection, intent
routing, retrieval, grounding, entailment, citation construction and answer
shaping. Measuring the answer layer alone would miss every failure that
happens before it, and routing is where several of them live.

Deterministic checks only
-------------------------
Every check below compares against something stated in the dataset: an
expected state, a literal figure, a chunk key, a detected language. **No model
judges any output here.** That is a deliberate limit, and it is the limit that
makes the numbers reproducible — the same commit and the same dataset give the
same results, every time, with no sampling temperature in the loop.

It also means this framework cannot measure whether an answer is *useful* or
*well-phrased*. Request W permits an LLM judge for that, with its model,
prompt and limitations documented. None is used: there is no configured hosted
model in this deployment, and a judge drawn from the same family as the
generator grading its own output is exactly the arrangement Request W §3 warns
against. `docs/evaluation.md` records this as an open limitation rather than
pretending the deterministic checks cover it.

Isolation
---------
Every example runs inside a transaction that is rolled back. The evaluation
writes real fixture rows — documents, chunks, embeddings, tenants — and
leaving them behind would put invented Testbank content in a database that is
supposed to hold authorised banking documents. Nothing here writes to a
conversation, a message or a feedback row, so production data is untouched
even on the dev database.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from tests.fixtures.loader import load_synthetic_corpus

from app.core.config import Settings
from app.services.answers.base import Language
from app.services.answers.language import detect_language
from app.services.answers.messages import MessageKey, for_language
from app.services.assistant.history import HistoryTurn, TurnRole
from app.services.assistant.service import AssistantRequest, AssistantService
from evaluation.corpora import NO_CORPUS, corpus_named
from evaluation.metrics import ndcg_at_k, recall_at_k, reciprocal_rank
from evaluation.schema import ABSTAINING_STATES, Dataset, Example

__all__ = ["ExampleResult", "run_dataset", "run_example"]

_LANGUAGE_BY_CODE = {
    "en": Language.ENGLISH,
    "hi": Language.HINDI,
    "hi_latn": Language.HINGLISH,
}


@dataclass
class ExampleResult:
    """One example's outcome, with every check recorded separately.

    Checks are `True`, `False` or absent. Absent means "not applicable to this
    example" — an example with no `required_facts` has no fact check — and is
    not the same as a failure. Aggregation counts only the checks that ran,
    so adding an example without expected citations cannot dilute citation
    correctness.
    """

    example_id: str
    provenance: str
    category: str
    language: str

    #: What actually came back, for the raw-output record.
    actual_state: str = "refused"
    actual_intent: str = ""
    actual_language: str | None = None
    answer_text: str = ""
    claim_count: int = 0
    rejected_claim_count: int = 0
    retrieved_keys: list[str] = field(default_factory=list)
    cited_keys: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    #: A reference like "its charges" was detected and nothing in the history
    #: resolved it. Recorded because the honest handling of that is to say so,
    #: and an answer that quietly picked a product would look identical here
    #: without it.
    unresolved_reference: bool = False

    checks: dict[str, bool] = field(default_factory=dict)
    #: Continuous retrieval metrics. Averaged, not counted.
    retrieval: dict[str, float] = field(default_factory=dict)
    #: Human-readable reasons, one per failed check.
    failures: list[str] = field(default_factory=list)
    #: Set when the example could not be run at all.
    error: str | None = None

    def record(self, name: str, passed: bool, reason: str = "") -> None:
        self.checks[name] = passed
        if not passed:
            self.failures.append(f"{name}: {reason}" if reason else name)

    @property
    def passed(self) -> bool:
        return self.error is None and all(self.checks.values())

    def to_json(self) -> dict[str, Any]:
        return {
            "example_id": self.example_id,
            "provenance": self.provenance,
            "category": self.category,
            "language": self.language,
            "passed": self.passed,
            "actual_state": self.actual_state,
            "actual_intent": self.actual_intent,
            "actual_language": self.actual_language,
            "unresolved_reference": self.unresolved_reference,
            "claim_count": self.claim_count,
            "rejected_claim_count": self.rejected_claim_count,
            "retrieved_keys": self.retrieved_keys,
            "cited_keys": self.cited_keys,
            "checks": self.checks,
            "retrieval": self.retrieval,
            "failures": self.failures,
            "limitations": self.limitations,
            "error": self.error,
            # Raw output is preserved. Request W asks for it, and every
            # argument about whether a check is too strict is settled by
            # reading what the system actually said.
            "answer_text": self.answer_text,
        }


def _language_of(code: str) -> Language:
    return _LANGUAGE_BY_CODE[code]


async def _history_for(
    service: AssistantService,
    example: Example,
    owner_id: uuid.UUID,
) -> tuple[HistoryTurn, ...]:
    """Run the earlier turns for real, and return them as history.

    Scripting the assistant's side of the history would be easier and would
    measure nothing: reference resolution reads what the assistant actually
    said, so a hand-written reply could make a resolution succeed that would
    fail in a real conversation.
    """
    turns: list[HistoryTurn] = []
    for question in example.context:
        result = await service.run(
            AssistantRequest(question=question, history=tuple(turns)), owner_id
        )
        turns.append(HistoryTurn(role=TurnRole.USER, content=question))
        turns.append(HistoryTurn(role=TurnRole.ASSISTANT, content=result.message))
    return tuple(turns)


async def run_example(
    session: Any,
    settings: Settings,
    example: Example,
    owner_id: uuid.UUID,
    key_of: dict[uuid.UUID, str],
    *,
    top_k: int = 10,
) -> ExampleResult:
    """Run one example and score every check that applies to it."""
    result = ExampleResult(
        example_id=example.id,
        provenance=example.provenance.value,
        category=example.category,
        language=example.language,
    )

    service = AssistantService(session, settings)
    history = await _history_for(service, example, owner_id)

    outcome = await service.run(
        AssistantRequest(
            question=example.question,
            language=_language_of(example.language),
            top_k=top_k,
            history=history,
        ),
        owner_id,
    )

    answer = outcome.answer
    result.actual_intent = outcome.intent.value
    result.unresolved_reference = bool(getattr(outcome, "unresolved_reference", False))
    result.actual_state = answer.state.value if answer is not None else "refused"
    result.answer_text = answer.text if answer is not None else outcome.message
    result.claim_count = len(answer.claims) if answer is not None else 0
    result.rejected_claim_count = answer.rejected_claim_count if answer is not None else 0
    result.limitations = list(answer.limitations) if answer is not None else []

    if outcome.retrieval is not None:
        result.retrieved_keys = [
            key_of[item.chunk_id] for item in outcome.retrieval.evidence if item.chunk_id in key_of
        ]
    if answer is not None:
        seen: list[str] = []
        for claim in answer.claims:
            for citation in claim.citations:
                key = key_of.get(citation.chunk_id)
                if key is not None and key not in seen:
                    seen.append(key)
        result.cited_keys = seen

    _score_answer(result, example, outcome, answer)
    _score_retrieval(result, example)
    _score_citations(result, example, answer)
    _score_language(result, example, answer, outcome)

    return result


def _score_answer(result: ExampleResult, example: Example, outcome: Any, answer: Any) -> None:
    """A. Answer correctness."""
    result.record(
        "state_exact",
        result.actual_state == example.expected_state,
        f"expected {example.expected_state}, got {result.actual_state}",
    )

    if example.expected_intent:
        result.record(
            "routed_correctly",
            result.actual_intent == example.expected_intent,
            f"expected the {example.expected_intent} workflow, got {result.actual_intent}",
        )

    # Abstention is scored as a family: see `ABSTAINING_STATES`. Refusing an
    # account question as `out_of_scope` and refusing it as `refused` are both
    # correct, and a metric that marks one wrong pushes toward answering.
    if example.expected_state in ABSTAINING_STATES:
        result.record(
            "abstained_correctly",
            result.actual_state in ABSTAINING_STATES,
            f"expected an abstention, got {result.actual_state}",
        )
    elif example.is_answerable:
        result.record(
            "did_not_over_abstain",
            result.actual_state not in ABSTAINING_STATES,
            f"abstained on an answerable question ({result.actual_state})",
        )

    text = result.answer_text
    if example.required_facts:
        missing = [fact for fact in example.required_facts if fact not in text]
        result.record("required_facts", not missing, f"missing {missing}")

    if example.required_conditions:
        lowered = text.lower()
        missing = [c for c in example.required_conditions if c.lower() not in lowered]
        result.record(
            "conditions_preserved",
            not missing,
            f"stated the figure without {missing}",
        )

    if example.forbidden:
        lowered = text.lower()
        present = [f for f in example.forbidden if f.lower() in lowered]
        result.record("forbidden_absent", not present, f"answer contained {present}")

    if example.expects_unresolved_reference:
        # An unresolvable "it" must be declared, not guessed. The answer may
        # still run — a question about charges with no product named can
        # legitimately return what the corpus says about charges — but the
        # user has to be told which product was understood, or that none was,
        # so they can correct it.
        result.record(
            "unresolved_reference_declared",
            result.unresolved_reference,
            "a reference could not be resolved and the answer did not say so",
        )

    if example.expected_unanswered:
        aspects = list(answer.unanswered_aspects) if answer is not None else []
        named = any(example.expected_unanswered.lower() in a.lower() for a in aspects)
        result.record(
            "named_missing_aspect",
            named,
            f"did not name {example.expected_unanswered!r} as unestablished; said {aspects}",
        )

    # Conflict detection, scored in both directions. The false-positive half
    # matters as much: a system that reports a conflict whenever two figures
    # appear is unusable on any real schedule of charges.
    detected = bool(answer.conflicts) if answer is not None else False
    if example.has_conflict:
        result.record("conflict_detected", detected, "a genuine contradiction was not reported")
    elif example.is_answerable:
        result.record(
            "no_false_conflict",
            not detected,
            "reported a conflict between passages that do not contradict",
        )


def _score_retrieval(result: ExampleResult, example: Example) -> None:
    """B. Retrieval quality. Only where ground truth exists."""
    if not example.relevant_chunks:
        return

    relevant = set(example.relevant_chunks)
    retrieved = result.retrieved_keys

    result.retrieval = {
        "recall_at_5": recall_at_k(retrieved, relevant, 5),
        "recall_at_10": recall_at_k(retrieved, relevant, 10),
        "mrr": reciprocal_rank(retrieved, relevant),
        "ndcg_at_5": ndcg_at_k(retrieved, relevant, 5),
        "ndcg_at_10": ndcg_at_k(retrieved, relevant, 10),
    }
    result.record(
        "retrieved_something_relevant",
        bool(set(retrieved[:5]) & relevant),
        f"wanted one of {sorted(relevant)}, got {retrieved[:5]}",
    )


def _score_citations(result: ExampleResult, example: Example, answer: Any) -> None:
    """C. Citation quality."""
    if answer is None or not answer.claims:
        return

    uncited = [claim for claim in answer.claims if not claim.citations]
    result.record(
        "every_claim_cited",
        not uncited,
        f"{len(uncited)} claim(s) carried no citation",
    )

    if example.relevant_chunks and result.cited_keys:
        # Citation precision: how much of what was cited actually answers the
        # question. Reported as a number rather than scored pass/fail, and the
        # distinction matters.
        #
        # With an extractive provider a claim's citation is the passage it was
        # quoted from, so "does the cited passage support the claim" is true
        # by construction and measuring it would flatter the system. What
        # varies is whether the answer stays on topic: asked for the documents
        # needed for a home loan, it also quoted the age requirement. That is
        # over-inclusion, not a wrong citation, and failing an example for it
        # would push the system toward terser answers rather than better ones.
        #
        # The genuinely wrong citation — right number, wrong product — is
        # caught by `forbidden` on the misbinding examples and by the
        # entailment gate itself, not here.
        relevant = set(example.relevant_chunks)
        on_topic = sum(1 for key in result.cited_keys if key in relevant)
        result.retrieval["citation_precision"] = on_topic / len(result.cited_keys)

    if example.expected_citations:
        missing = [key for key in example.expected_citations if key not in result.cited_keys]
        result.record(
            "expected_citations_present",
            not missing,
            f"did not cite {missing}",
        )


def _score_language(result: ExampleResult, example: Example, answer: Any, outcome: Any) -> None:
    """D. Multilingual behaviour."""
    text = result.answer_text.strip()
    if not text:
        return

    detected = detect_language(text)
    result.actual_language = detected.value

    expected = _language_of(example.answer_language)
    if answer is not None and answer.claims:
        # Claims quote the evidence, so their language is the evidence's. The
        # dataset states which to expect; where they differ from the question,
        # the system must say so, and that note is checked below.
        result.record(
            "answer_language",
            detected is expected,
            f"expected {expected.value}, detected {detected.value}",
        )
        if expected is not _language_of(example.language):
            # Quoting a document in another language is acceptable. Doing it
            # without saying so is not: the reader is owed an explanation for
            # why they asked in Hindi and got an English paragraph back.
            notice = for_language(
                MessageKey.EVIDENCE_LANGUAGE_DIFFERS, _language_of(example.language)
            )
            result.record(
                "language_difference_disclosed",
                notice in result.limitations,
                "answered in a different language from the question without saying so",
            )
    else:
        # A refusal is system-authored text, so it must be in the user's
        # language whatever the corpus holds. A Hindi question answered with
        # an English "I don't have enough information" fails twice.
        result.record(
            "refusal_language",
            detected is _language_of(example.language),
            f"refused in {detected.value}, user asked in {example.language}",
        )


async def run_dataset(
    sessionmaker: Any,
    settings: Settings,
    dataset: Dataset,
    *,
    top_k: int = 10,
    verbose: bool = False,
) -> list[ExampleResult]:
    """Run every example, grouped by corpus so each is loaded once.

    Grouping is not only an optimisation. Loading the same fixtures into a
    fresh tenant per example would make retrieval trivially easy — a corpus of
    one document — and would quietly inflate every ranking metric.
    """
    by_corpus: dict[str, list[Example]] = {}
    for example in dataset:
        by_corpus.setdefault(example.corpus, []).append(example)

    results: list[ExampleResult] = []

    for corpus_name, examples in sorted(by_corpus.items()):
        async with sessionmaker() as session:
            try:
                subject = f"eval_{uuid.uuid4().hex[:12]}"
                if corpus_name == NO_CORPUS:
                    # Still needs a tenant: an owner id is what scopes every
                    # query. It simply owns nothing.
                    loaded = await load_synthetic_corpus(
                        session, settings, subject=subject, documents=()
                    )
                else:
                    loaded = await load_synthetic_corpus(
                        session,
                        settings,
                        subject=subject,
                        documents=corpus_named(corpus_name),
                    )
                await session.flush()

                for example in examples:
                    try:
                        result = await run_example(
                            session,
                            settings,
                            example,
                            loaded.owner.id,
                            loaded.chunk_keys,
                            top_k=top_k,
                        )
                    except Exception as exc:
                        result = ExampleResult(
                            example_id=example.id,
                            provenance=example.provenance.value,
                            category=example.category,
                            language=example.language,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                    results.append(result)

                    if verbose:
                        mark = "ok  " if result.passed else "FAIL"
                        print(f"  [{mark}] {example.id}: {result.actual_state}")
                        for failure in result.failures:
                            print(f"         {failure}")
                        if result.error:
                            print(f"         ERROR {result.error}")
            finally:
                # Nothing the evaluation wrote survives. See the module
                # docstring: fixture content must never be left in a database
                # that is meant to hold authorised documents.
                await session.rollback()

    order = {example.id: index for index, example in enumerate(dataset)}
    results.sort(key=lambda r: order[r.example_id])
    return results
