"""Checking that a claim means what its evidence means, not just that the numbers match.

The limitation this closes
--------------------------
`grounding.py` verifies that every number and date in a claim appears in a
cited chunk. That is the check that catches fabrication, and it is the one
that matters most. But it is satisfied by a claim that takes a real number and
attaches it to the wrong thing:

    evidence: "The annual fee on the Classic debit card is 199 rupees,
               waived for senior citizens."
    claim:    "The annual fee on a savings account is 199 rupees."

Every figure is grounded. The sentence is false. `grounding.py` says so in its
own docstring and defers the problem; this module is the deferral being paid
off, for the cases that can be decided mechanically.

What it actually does
---------------------
A number in a banking document is bound to four things: a **subject** (which
charge), a **variant** (which product tier), a **segment** (which customer or
branch category) and a **condition** (what must be true). `vocabulary.py` reads
those off a piece of text.

So for each fact in a claim, this module finds the *sentence of the cited
evidence that actually contains that fact* — not the whole chunk, because a
chunk routinely covers several products — and compares the two bindings. A
claim that is bound differently from its source is rejected.

Five mismatches are detected, each mapping to a failure mode that a real
banking assistant produces:

* `subject_mismatch` — the number moved to a different charge or product.
* `segment_mismatch` — a figure that applies to one customer or branch
  category is stated for another, or stated unqualified.
* `condition_dropped` — the evidence qualified the figure ("waived in the
  first year", "subject to average balance") and the claim did not.
* `polarity_reversed` — the evidence says the charge is waived or nil, the
  claim says it is payable, or the reverse.
* `variant_mismatch` — a Platinum figure stated for a Classic card.

What it deliberately does not do
--------------------------------
It is **not** a natural-language entailment model, and nothing here understands
a sentence. It is vocabulary matching over a fixed domain, which means:

* A paraphrase that preserves every binding term but inverts the meaning in
  some way this vocabulary cannot see will pass. General paraphrase checking
  is not solved here and is not claimed to be.
* It can only judge facts. A claim with no numbers and no dates carries no
  fact to locate in the evidence, so there is nothing to bind and nothing to
  check — such a claim passes this gate untouched.
* The vocabulary is Indian retail banking. It will be weaker on anything else.

Direction of the gate
---------------------
This check can only ever **reject**. It never admits a claim that grounding
would have refused, never relaxes abstention, and never rewrites a claim into
something it thinks is better. Request W is explicit that the entailment
problem must not be "solved" by letting fluent unsupported text through, so
the only thing this module can do is tighten.

Verbatim claims
---------------
When a claim is a literal substring of a cited chunk, the subject, variant,
segment and polarity checks are skipped: a quotation cannot misattribute what
it quotes, and running the checks anyway would reject good quotes whose
binding words sit just outside the quoted span.

The **condition** check still runs, and it runs against the whole chunk. That
is the one failure a verbatim quote genuinely can commit: quoting
"the annual fee is 199 rupees" from a chunk whose next line reads
"*waived for senior citizens" is accurate word-for-word and misleading in
effect. Footnote conditions are exactly how Indian fee schedules are written,
so this is the common case, not the exotic one.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.answers.facts import Fact, extract_facts
from app.services.answers.sentences import split_sentences
from app.services.answers.vocabulary import (
    conditions_of,
    segments_of,
    subject_of,
    variants_of,
)
from app.services.assistant.topics import products_in_text

__all__ = [
    "EntailmentIssue",
    "EntailmentResult",
    "check_entailment",
]

# Sentence splitting now comes from `answers/sentences.py`. It used to be a
# local copy of the same regex, justified in a comment here as "an
# implementation detail of a different check". It was not: this module decides
# whether a claim is supported by the evidence, and the provider that writes
# the claim has to see the same sentences, or a claim it quoted correctly gets
# rejected as unsupported. The three copies also shared one bug — they split
# "Rs. 199" in half — and that is exactly the kind of defect a shared module
# gets fixed once. See `sentences.py`.

#: Phrases meaning "nothing is charged". A claim and its evidence must agree
#: about whether a figure is actually payable.
_WAIVED_TERMS: tuple[str, ...] = (
    "waived",
    "waiver",
    "no charge",
    "nil",
    "free of charge",
    "exempt",
    "not applicable",
    "zero",
    "निःशुल्क",
    "छूट",
    "मुफ़्त",
    "शून्य",
)

#: Phrases meaning "this is charged". Used only to detect disagreement with
#: the above, never on its own — most fee sentences say neither.
_PAYABLE_TERMS: tuple[str, ...] = (
    "is charged",
    "are charged",
    "will be charged",
    "is levied",
    "are levied",
    "is payable",
    "are payable",
    "applicable fee",
    "shall pay",
    "must pay",
    "has to pay",
    "have to pay",
    "लिया जाएगा",
    "देय",
)


class IssueKind(str):
    """Why a claim failed entailment. Plain strings; these reach an operator log."""

    PRODUCT_MISMATCH = "product_mismatch"
    SUBJECT_MISMATCH = "subject_mismatch"
    SEGMENT_MISMATCH = "segment_mismatch"
    VARIANT_MISMATCH = "variant_mismatch"
    CONDITION_DROPPED = "condition_dropped"
    POLARITY_REVERSED = "polarity_reversed"


class Severity(str):
    """What should happen to a claim carrying this issue.

    The split matters more than it looks. An early version of this module
    rejected on every issue, including a dropped condition — and because the
    extractive provider quotes verbatim from chunks whose footnotes routinely
    say "waived for senior citizens", it rejected almost every true claim it
    was shown. A gate that abstains on correct answers is not conservative,
    it is broken.

    So the two cases are separated by what is actually wrong with the claim:

    * `REJECT` — the claim says something **false**. The number is bound to
      the wrong product, tier, customer category, or has the opposite polarity
      from its source. There is no version of this worth showing.
    * `DISCLOSE` — the claim is **true but incomplete**. The figure is right;
      the evidence attaches a condition the claim does not carry. Dropping the
      claim would lose a correct answer, so it is kept and the gap is surfaced
      as a limitation.

    `DISCLOSE` follows what AUra already does elsewhere: conflicts are
    reported rather than resolved, and missing citation metadata is named
    rather than faked. Stating a figure and naming what qualifies it is more
    useful than silence.
    """

    REJECT = "reject"
    DISCLOSE = "disclose"


@dataclass(frozen=True, slots=True)
class EntailmentIssue:
    kind: str
    #: Operator-facing explanation. Never returned to an end user verbatim —
    #: it quotes the claim text, and the claim is what we distrust.
    detail: str
    severity: str = Severity.REJECT


@dataclass(frozen=True, slots=True)
class EntailmentResult:
    issues: tuple[EntailmentIssue, ...] = ()

    @property
    def rejections(self) -> tuple[EntailmentIssue, ...]:
        return tuple(i for i in self.issues if i.severity == Severity.REJECT)

    @property
    def disclosures(self) -> tuple[EntailmentIssue, ...]:
        return tuple(i for i in self.issues if i.severity == Severity.DISCLOSE)

    @property
    def entailed(self) -> bool:
        """Whether the claim may be shown at all. Disclosures do not block it."""
        return not self.rejections

    @property
    def first_reason(self) -> str | None:
        rejections = self.rejections
        return rejections[0].kind if rejections else None


def _sentences(text: str) -> list[str]:
    return split_sentences(text)


def _sentence_containing(fact: Fact, chunks: list[str]) -> str | None:
    """The evidence sentence asserting `fact`, or None if it spans none.

    Sentence granularity is the whole point. A chunk headed "Schedule of
    Charges" may carry a savings-account line and a debit-card line; matching
    the claim against the chunk would let either one license either binding.
    """
    for chunk in chunks:
        for sentence in _sentences(chunk):
            for candidate in extract_facts(sentence):
                if fact.same_as(candidate):
                    return sentence
    return None


def _has_any(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in terms)


def _polarity(text: str) -> str | None:
    """`waived`, `payable`, or None when the text does not say.

    None is the common answer and must stay cheap to get: most fee sentences
    simply state a figure. Only an explicit disagreement is actionable.
    """
    waived = _has_any(text, _WAIVED_TERMS)
    payable = _has_any(text, _PAYABLE_TERMS)
    if waived and not payable:
        return "waived"
    if payable and not waived:
        return "payable"
    return None


def _polarity_context(
    claim_segments: frozenset[str],
    fact_sentence: str,
    chunks: list[str],
) -> str:
    """The evidence text whose polarity should be compared against the claim.

    When the claim is about a customer category, the sentence that discusses
    that category is the one that decides whether the charge applies. Falls
    back to the sentence carrying the number, which is the right answer for a
    claim that names no category.
    """
    if claim_segments:
        for chunk in chunks:
            for sentence in _sentences(chunk):
                if segments_of(sentence) & claim_segments:
                    return sentence
    return fact_sentence


def _check_fact(
    fact: Fact,
    claim_text: str,
    evidence_sentence: str,
    cited_contents: list[str],
    *,
    verbatim: bool,
) -> list[EntailmentIssue]:
    issues: list[EntailmentIssue] = []

    if not verbatim:
        # Product before charge type. `subject_of` answers "which charge" —
        # annual fee, penalty, interest — and two sentences can share that
        # label while describing different products entirely. Moving 199 from
        # a debit card to a savings account leaves the subject identical and
        # is exactly the error this module exists to catch, so the product
        # vocabulary is consulted first.
        claim_products = set(products_in_text(claim_text))
        evidence_products = set(products_in_text(evidence_sentence))
        if claim_products and evidence_products and not (claim_products & evidence_products):
            issues.append(
                EntailmentIssue(
                    IssueKind.PRODUCT_MISMATCH,
                    f"claim is about {sorted(claim_products)} but the cited "
                    f"sentence states {fact.raw!r} for {sorted(evidence_products)}",
                )
            )

        claim_subject = subject_of(claim_text)
        evidence_subject = subject_of(evidence_sentence)
        if (
            claim_subject is not None
            and evidence_subject is not None
            and claim_subject != evidence_subject
        ):
            issues.append(
                EntailmentIssue(
                    IssueKind.SUBJECT_MISMATCH,
                    f"claim describes {claim_subject!r} but the cited sentence "
                    f"states {evidence_subject!r} for {fact.raw!r}",
                )
            )

        claim_variants = variants_of(claim_text)
        evidence_variants = variants_of(evidence_sentence)
        # Only when both name a tier and they disagree. A claim that names no
        # tier is general, not wrong.
        if claim_variants and evidence_variants and not (claim_variants & evidence_variants):
            issues.append(
                EntailmentIssue(
                    IssueKind.VARIANT_MISMATCH,
                    f"claim names variant {sorted(claim_variants)} but the cited "
                    f"sentence states {sorted(evidence_variants)} for {fact.raw!r}",
                )
            )

        claim_segments = segments_of(claim_text)
        evidence_segments = segments_of(evidence_sentence)
        if evidence_segments and not (claim_segments & evidence_segments):
            # The evidence restricted this figure to a customer or branch
            # category. Stating it for a different category is wrong; stating
            # it unqualified is worse, because it reads as universal.
            scope = sorted(claim_segments) if claim_segments else "no segment"
            issues.append(
                EntailmentIssue(
                    IssueKind.SEGMENT_MISMATCH,
                    f"the cited sentence restricts {fact.raw!r} to "
                    f"{sorted(evidence_segments)} but the claim states it for {scope}",
                )
            )

        # Polarity is looked up where the *claim's* segment is discussed, not
        # only in the sentence carrying the number. Fee schedules state the
        # charge in one sentence and the exemption in the next:
        #
        #   "The annual fee is 199 rupees. Senior citizens are exempt."
        #
        # A claim saying "senior citizens are charged 199 rupees" contradicts
        # the second sentence while matching the first, so comparing against
        # the fact's own sentence alone would miss the reversal entirely.
        claim_polarity = _polarity(claim_text)
        evidence_polarity = _polarity(
            _polarity_context(claim_segments, evidence_sentence, cited_contents)
        )
        if (
            claim_polarity is not None
            and evidence_polarity is not None
            and claim_polarity != evidence_polarity
        ):
            issues.append(
                EntailmentIssue(
                    IssueKind.POLARITY_REVERSED,
                    f"the cited sentence says {fact.raw!r} is {evidence_polarity} "
                    f"but the claim says {claim_polarity}",
                )
            )

    return issues


def check_entailment(
    claim_text: str,
    facts: tuple[Fact, ...],
    cited_contents: list[str],
    *,
    verbatim: bool = False,
) -> EntailmentResult:
    """Whether `claim_text` is bound the same way its cited evidence is.

    `facts` are the claim's facts as grounding already extracted them — passed
    in rather than re-extracted so the two gates cannot disagree about what the
    claim asserts.

    A fact that grounding matched but whose evidence sentence cannot be located
    here is **not** an issue: grounding compares against the whole chunk and is
    the authority on support. This module only has something to say when it can
    point at the sentence.
    """
    if not facts or not cited_contents:
        return EntailmentResult()

    issues: list[EntailmentIssue] = []

    for fact in facts:
        sentence = _sentence_containing(fact, cited_contents)
        if sentence is None:
            continue
        issues.extend(_check_fact(fact, claim_text, sentence, cited_contents, verbatim=verbatim))

    # The condition check runs for verbatim claims too, and against the whole
    # chunk rather than the matched sentence, because the footnote that waives
    # a fee is usually its own line. See the module docstring.
    if facts:
        evidence_conditions: set[str] = set()
        for content in cited_contents:
            evidence_conditions |= conditions_of(content)
        if evidence_conditions and not conditions_of(claim_text):
            issues.append(
                EntailmentIssue(
                    IssueKind.CONDITION_DROPPED,
                    "the cited evidence qualifies this figure "
                    f"({sorted(evidence_conditions)}) but the claim states it "
                    "unconditionally",
                    severity=Severity.DISCLOSE,
                )
            )

    return EntailmentResult(tuple(issues))
