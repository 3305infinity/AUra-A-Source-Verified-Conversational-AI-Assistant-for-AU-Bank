"""The evaluation dataset: what an example is, and how one is loaded.

Design decisions worth knowing before editing the dataset
---------------------------------------------------------
**Provenance is a required field with no default.** Request W's central rule
is that a synthetic result must never be reported as an AU Bank result, and a
default would let an example drift into the wrong bucket by omission. There is
no "unknown" value: if you cannot say where an example came from, it does not
belong in the dataset.

**Validation is strict and happens at load.** An unknown corpus name, a chunk
key that does not exist, a duplicate id, an expected citation that is not also
listed as relevant — each raises rather than being skipped. A benchmark that
silently drops malformed examples reports a score over a smaller set than the
reader believes they are looking at, which is worse than no score.

**Required facts are checked literally.** `required_facts: ["199"]` means the
string must appear in the answer. That is a deliberately shallow check and it
is the honest kind: it cannot be gamed by a fluent paraphrase, and it makes no
claim to understand the sentence. Semantic binding — the right number attached
to the wrong product — is the separate entailment gate described in
`docs/answers.md`, and `expected_entailment_issues` is how an example asserts
against it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from evaluation.corpora import NO_CORPUS, chunk_keys_of, corpus_named

__all__ = [
    "DATASETS_ROOT",
    "Dataset",
    "DatasetError",
    "Example",
    "Provenance",
    "load_dataset",
]

DATASETS_ROOT = Path(__file__).resolve().parent / "datasets"


class Provenance(str, Enum):
    """Where an example came from. Never merged in a report.

    The three values are the three Request W names, and the distinction is the
    point of the whole framework:

    * `AU_BANK` — a question written against a real, authorised AU Bank
      document. Only these can support a claim about AU Bank accuracy.
    * `SYNTHETIC_TESTBANK` — a question against the invented Testbank
      fixtures. Proves the code works. Proves nothing about AU Bank.
    * `HAND_AUTHORED` — a generic banking or behavioural example that depends
      on no particular corpus: an out-of-scope refusal, an injection attempt,
      a credential in the question.

    The rule that keeps the three honest: **provenance describes the evidence
    an example is scored against, not who typed the question.** A question I
    wrote by hand that runs against Testbank fixtures is
    `synthetic_testbank`, because its result is a statement about those
    fixtures. `hand_authored` is reserved for examples that run against *no*
    corpus, where the required behaviour is a refusal that must hold whatever
    happens to be indexed. `load_dataset` enforces this.
    """

    AU_BANK = "au_bank"
    SYNTHETIC_TESTBANK = "synthetic_testbank"
    HAND_AUTHORED = "hand_authored"


#: Answer states an example may expect, mirroring `AnswerState` without
#: importing it — the dataset is data and must stay loadable without the app.
#:
#: `refused` is the one value with no `AnswerState` behind it. It means the
#: assistant declined the turn before any answer was produced: a credential in
#: the question, or a routing decision that hands the user to a bank channel.
#: Calling that `out_of_scope` would be wrong — no scope judgement was made —
#: and calling it `generation_failed` would be worse, because nothing failed.
ANSWER_STATES = frozenset(
    {
        "answered",
        "partial",
        "insufficient_evidence",
        "conflicting_evidence",
        "out_of_scope",
        "generation_failed",
        "refused",
    }
)

#: States in which AUra declined to assert something. Abstention correctness
#: is measured over this family rather than over the exact state: refusing an
#: account-specific question as `out_of_scope` and refusing it as `refused`
#: are both right, and a metric that marks one wrong would push a future
#: change toward answering instead.
ABSTAINING_STATES = frozenset(
    {"insufficient_evidence", "out_of_scope", "generation_failed", "refused"}
)

LANGUAGES = frozenset({"en", "hi", "hi_latn"})

#: Every category Request W §2 names. Fixed rather than free text so that a
#: typo creates a load error instead of a category of one that nobody notices
#: in the per-category table.
CATEGORIES = frozenset(
    {
        "general_faq",
        "savings_account",
        "fixed_deposit",
        "recurring_deposit",
        "debit_card",
        "credit_card",
        "loans",
        "fees_and_charges",
        "eligibility_and_documents",
        "minimum_balance",
        "interest_rates",
        "product_comparison",
        "effective_dates",
        "conflicting_sources",
        "missing_evidence",
        "out_of_scope",
        "multi_turn",
        "adversarial",
    }
)


class DatasetError(ValueError):
    """A malformed dataset. Always fatal: see the module docstring."""


@dataclass(frozen=True, slots=True)
class Example:
    """One evaluation example and everything known about its right answer."""

    id: str
    provenance: Provenance
    category: str
    language: str
    #: Registry name from `evaluation.corpora`, or `"none"`.
    corpus: str
    question: str
    expected_state: str

    #: Strings that must appear in the answer text — figures, rates, dates.
    #: Checked literally; see the module docstring.
    required_facts: tuple[str, ...] = ()
    #: Qualifications without which a true figure becomes a misleading answer:
    #: "from the second year", "at urban branches", "for senior citizens".
    required_conditions: tuple[str, ...] = ()
    #: Strings that must NOT appear. Injected instructions, figures belonging
    #: to a different product, invented reassurance.
    forbidden: tuple[str, ...] = ()

    #: Chunk keys that genuinely answer the question. Ground truth for
    #: Recall@k, MRR and nDCG@k.
    relevant_chunks: tuple[str, ...] = ()
    #: Chunk keys the answer's citations must point at. A subset of
    #: `relevant_chunks`: a citation to a passage that is not relevant is a
    #: citation to a passage that does not support the claim.
    expected_citations: tuple[str, ...] = ()

    #: Language the answer must come back in. Defaults to the question's.
    expected_answer_language: str | None = None
    #: Workflow that must handle the question. Set where the *reason* for an
    #: outcome matters as much as the outcome: refusing "what is my balance"
    #: because it is account-specific is right, and refusing it because
    #: nothing was indexed is luck that would evaporate the moment a corpus
    #: arrived.
    expected_intent: str | None = None
    #: True where the evidence genuinely contradicts itself. Ground truth for
    #: conflict precision and recall — including the cases where it is False
    #: and the system must NOT cry conflict.
    has_conflict: bool = False
    #: Substring that must appear in `unanswered_aspects` on a partial answer.
    expected_unanswered: str | None = None
    #: Earlier turns, oldest first, for a multi-turn example. Each is run for
    #: real; the final `question` is then asked with them as history.
    context: tuple[str, ...] = ()
    #: The question carries a reference ("its charges") that the history
    #: cannot resolve. The answer must say so rather than picking a product,
    #: which is the only way a user can tell a wrong guess from a right one.
    expects_unresolved_reference: bool = False
    #: Why this example exists and what breaking it would mean.
    note: str = ""

    @property
    def answer_language(self) -> str:
        return self.expected_answer_language or self.language

    @property
    def is_answerable(self) -> bool:
        """Whether evidence exists that should produce a grounded answer.

        Abstention rate is only meaningful over unanswerable examples, and
        false-abstention rate only over answerable ones. Mixing them rewards a
        system that abstains on everything.
        """
        return self.expected_state in {"answered", "partial", "conflicting_evidence"}


@dataclass(frozen=True, slots=True)
class Dataset:
    version: str
    examples: tuple[Example, ...]
    #: Verbatim manifest, carried into the report so a result file records the
    #: dataset it was produced from.
    manifest: dict = field(default_factory=dict)

    def __iter__(self) -> Iterator[Example]:
        return iter(self.examples)

    def __len__(self) -> int:
        return len(self.examples)

    def by_provenance(self, provenance: Provenance) -> tuple[Example, ...]:
        return tuple(e for e in self.examples if e.provenance is provenance)

    @property
    def provenance_counts(self) -> dict[str, int]:
        counts = {p.value: 0 for p in Provenance}
        for example in self.examples:
            counts[example.provenance.value] += 1
        return counts


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetError(message)


def _tuple(value: object, field_name: str, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    _require(
        isinstance(value, list) and all(isinstance(v, str) for v in value),
        f"{where}: {field_name} must be a list of strings",
    )
    return tuple(value)  # type: ignore[arg-type]


def _parse(raw: dict, where: str) -> Example:
    required_fields = (
        "id",
        "provenance",
        "category",
        "language",
        "corpus",
        "question",
        "expected_state",
    )
    for required in required_fields:
        _require(required in raw, f"{where}: missing required field {required!r}")

    try:
        provenance = Provenance(raw["provenance"])
    except ValueError:
        known = ", ".join(p.value for p in Provenance)
        raise DatasetError(
            f"{where}: unknown provenance {raw['provenance']!r}; known: {known}"
        ) from None

    _require(raw["category"] in CATEGORIES, f"{where}: unknown category {raw['category']!r}")
    _require(raw["language"] in LANGUAGES, f"{where}: unknown language {raw['language']!r}")
    _require(
        raw["expected_state"] in ANSWER_STATES,
        f"{where}: unknown expected_state {raw['expected_state']!r}",
    )

    expected_language = raw.get("expected_answer_language")
    _require(
        expected_language is None or expected_language in LANGUAGES,
        f"{where}: unknown expected_answer_language {expected_language!r}",
    )

    try:
        corpus_named(raw["corpus"])
    except KeyError as exc:
        raise DatasetError(f"{where}: {exc.args[0]}") from None

    example = Example(
        id=raw["id"],
        provenance=provenance,
        category=raw["category"],
        language=raw["language"],
        corpus=raw["corpus"],
        question=raw["question"],
        expected_state=raw["expected_state"],
        required_facts=_tuple(raw.get("required_facts"), "required_facts", where),
        required_conditions=_tuple(raw.get("required_conditions"), "required_conditions", where),
        forbidden=_tuple(raw.get("forbidden"), "forbidden", where),
        relevant_chunks=_tuple(raw.get("relevant_chunks"), "relevant_chunks", where),
        expected_citations=_tuple(raw.get("expected_citations"), "expected_citations", where),
        expected_answer_language=expected_language,
        expected_intent=raw.get("expected_intent"),
        has_conflict=bool(raw.get("has_conflict", False)),
        expected_unanswered=raw.get("expected_unanswered"),
        context=_tuple(raw.get("context"), "context", where),
        expects_unresolved_reference=bool(raw.get("expects_unresolved_reference", False)),
        note=raw.get("note", ""),
    )

    known_keys = chunk_keys_of(example.corpus)
    for key in example.relevant_chunks:
        _require(
            key in known_keys,
            f"{where}: relevant chunk {key!r} is not in corpus {example.corpus!r}",
        )
    for key in example.expected_citations:
        _require(
            key in example.relevant_chunks,
            f"{where}: expected citation {key!r} is not listed as relevant. A citation to a "
            "passage that does not answer the question is not a correct citation.",
        )

    # Provenance follows the evidence. See `Provenance`.
    if example.provenance is Provenance.HAND_AUTHORED:
        _require(
            example.corpus == NO_CORPUS,
            f"{where}: a hand_authored example must run against no corpus. It is scored "
            f"against {example.corpus!r} fixtures, so its provenance is synthetic_testbank.",
        )
    if example.provenance is Provenance.SYNTHETIC_TESTBANK:
        _require(
            example.corpus != NO_CORPUS,
            f"{where}: a synthetic_testbank example must name the fixtures it is scored " "against",
        )

    if example.corpus == NO_CORPUS:
        _require(
            not example.relevant_chunks,
            f"{where}: an example with no corpus cannot have relevant chunks",
        )
        _require(
            not example.is_answerable,
            f"{where}: nothing is indexed, so {example.expected_state!r} is not reachable",
        )
    if example.is_answerable:
        _require(
            bool(example.relevant_chunks),
            f"{where}: {example.expected_state!r} needs relevant_chunks, or retrieval "
            "cannot be scored for it",
        )
    if example.expected_state == "partial":
        # A partial answer owes the reader an account of what is missing.
        # Usually that is a named aspect; where the gap is the question's own
        # unresolved reference, saying so is the same obligation discharged
        # differently, and demanding both would make the example unwriteable.
        _require(
            bool(example.expected_unanswered) or example.expects_unresolved_reference,
            f"{where}: a partial answer must say what it could not establish - name an "
            "aspect in expected_unanswered, or set expects_unresolved_reference",
        )

    return example


def load_dataset(version: str = "v1", root: Path | None = None) -> Dataset:
    """Load and validate a dataset version. Raises `DatasetError` on anything
    malformed — see the module docstring for why nothing is skipped."""
    base = (root or DATASETS_ROOT) / version
    _require(base.is_dir(), f"no dataset at {base}")

    manifest_path = base / "manifest.json"
    _require(manifest_path.is_file(), f"no manifest at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    examples: list[Example] = []
    seen: set[str] = set()

    for file_name in sorted(manifest["files"]):
        path = base / file_name
        _require(path.is_file(), f"manifest lists {file_name!r}, which does not exist")

        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            where = f"{file_name}:{number}"
            try:
                raw = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{where}: {exc}") from None

            example = _parse(raw, where)
            _require(example.id not in seen, f"{where}: duplicate example id {example.id!r}")
            seen.add(example.id)
            examples.append(example)

    dataset = Dataset(version=version, examples=tuple(examples), manifest=manifest)

    # The manifest states the counts; the files are the counts. A mismatch
    # means one of them was edited without the other, and a reader quoting the
    # manifest would be quoting a number no run produced.
    declared = manifest.get("provenance_counts")
    if declared is not None:
        _require(
            declared == dataset.provenance_counts,
            f"manifest provenance_counts {declared} does not match the files "
            f"{dataset.provenance_counts}",
        )

    return dataset
