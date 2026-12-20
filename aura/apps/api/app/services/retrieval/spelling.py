"""Tolerating misspelled questions, without inventing vocabulary.

The problem, measured before it was solved
------------------------------------------
"What is the annual charge on a debit card?" answers with five cited claims.
*"wat is the anual chrge on debit crd"* — the same question, typed the way
people actually type on a phone — abstained with zero claims. So did
"minimum balence requirment savings acount" against a corpus that plainly
states the figure.

Both halves of hybrid retrieval fail on a typo, for different reasons.
Keyword search lexemises `anual` to a lexeme that appears in no document, so
it contributes nothing. Dense search degrades more gently but a question whose
content words are all misspelled embeds somewhere unhelpful. The result is an
abstention that looks principled and is really just a spelling failure — the
worst kind, because the system reports "I could not find this" about something
it holds.

The approach: correct *towards the corpus*, never towards a dictionary
---------------------------------------------------------------------
Candidate corrections come from one place: the words that actually occur in
chunks **this tenant can currently retrieve**, gathered through the same
`visible_chunk_predicate` that gates retrieval itself. There is no English
word list, no spelling model and no external service.

Three properties follow, and they are the reason for the design:

* **A correction can never invent vocabulary.** The only words that can be
  suggested are words a reader could find in an approved document. If the
  corpus does not contain "overdraft", no typo will ever be corrected to it.
* **It inherits governance for free.** Withdraw a source's approval and its
  words leave the vocabulary on the next refresh, because the vocabulary query
  is subject to the same visibility gate as every retrieval query. Nothing
  separate has to remember to invalidate.
* **It cannot leak across tenants.** The vocabulary is owner-scoped by the
  same predicate, so one tenant's document can never contribute a word to
  another tenant's query.

Append, do not substitute
-------------------------
As in `assistant/multilingual.py`, corrections are *appended* to the retrieval
query rather than replacing the user's words:

    typed     : "wat is the anual chrge on debit crd"
    retrieved : "wat is the anual chrge on debit crd annual charge"
    corrections: anual → annual, chrge → charge

The user's phrasing survives for dense retrieval, the corrected terms give
keyword retrieval something the index contains, and a misfired correction can
only add an inert term — it can never change what was asked. The question that
is stored, displayed, language-detected and scope-checked remains byte-for-byte
what the user typed; only the retrieval string differs, exactly as the
multilingual augmentation does.

What stops it guessing
----------------------
A correction is made only when all of these hold:

* the token is at least `_MIN_TOKEN_LENGTH` characters — below that, edit
  distance is noise ("crd" is one edit from "card", "cord", "cad" and "crud");
* the token is not already a corpus word — real words are never "corrected";
* the token is alphabetic — amounts, dates and reference numbers are left
  alone, since a corrected digit would be a changed fact;
* exactly one corpus word sits at the best edit distance. A tie means the
  evidence does not say which word was meant, so nothing is appended. This is
  the same instinct as abstention: no answer beats a guessed one.

The edit-distance budget scales with length (one edit for short words, two for
longer ones), because a single edit in a four-letter word changes a far larger
fraction of it than one edit in "requirement".

What this deliberately does not do
----------------------------------
It does not correct the *answer*, which is quoted verbatim from evidence and
unaffected by any of this. It does not lower any grounding or sufficiency
threshold: a corrected query that still retrieves nothing still abstains. And
it does not attempt phonetic matching or word splitting ("savingsaccount"),
both of which need a model to do safely.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CorpusMode
from app.core.logging import get_logger
from app.db.models import Chunk
from app.services.retrieval.filters import join_visibility, visible_chunk_predicate

logger = get_logger(__name__)

__all__ = [
    "CorpusVocabulary",
    "CorrectedQuery",
    "SpellingCorrection",
    "correct_spelling",
    "reset_vocabulary_cache",
]


#: Below this, edit distance stops discriminating. Four-letter English words
#: are dense enough that ordinary vocabulary sits one edit from unrelated
#: vocabulary, and the first version of this module proved it: asked for the
#: "credit card **late** payment charge", it corrected `late` to `date`,
#: because this corpus happens not to contain "late" and does contain "date".
#: Nothing was harmed — the question still abstained, correctly — but a
#: correction that turns a real word into an unrelated one is wrong whether or
#: not it changes the outcome. Five is where the measured false corrections
#: stop and every genuine typo in the benchmark still qualifies: `anual`,
#: `chrge`, `acount`, `balence`, `requirment` are all five characters or more.
_MIN_TOKEN_LENGTH = 5

#: Above this, a token is a reference number, a URL fragment or a run-together
#: string rather than a word, and comparing it to vocabulary is wasted work.
_MAX_TOKEN_LENGTH = 24

#: A cap on how much of one question may be rewritten. A query where six words
#: need correcting is not a typo — it is a different language, another script,
#: or keyboard mashing — and appending six guesses to it would turn retrieval
#: into noise rather than rescuing it.
_MAX_CORRECTIONS = 4

#: Words split on anything that is not a letter, so "2,000/-" and "AMB:" do not
#: become tokens with punctuation attached. Digits deliberately break tokens:
#: an alphanumeric like "H1FY26" is not a word and must not be corrected.
_WORD_RE = re.compile(r"[a-z]+")


@dataclass(frozen=True, slots=True)
class SpellingCorrection:
    """One token that was corrected, and the corpus word it matched."""

    #: The token exactly as the user typed it, lowercased.
    typed: str
    #: The corpus word appended for it. Always a word present in an approved,
    #: currently-visible document.
    corrected: str
    #: Levenshtein distance between the two. Carried so an operator reading a
    #: log can see how large a leap the correction was.
    distance: int


@dataclass(frozen=True, slots=True)
class CorrectedQuery:
    """A retrieval query, with any spelling corrections appended."""

    #: What the user typed, unchanged.
    original: str
    #: What retrieval should search for.
    corrected: str
    #: Every correction made, in the order the tokens appeared.
    corrections: tuple[SpellingCorrection, ...] = field(default_factory=tuple)

    @property
    def was_corrected(self) -> bool:
        return bool(self.corrections)


#: One edit, and only one. This was two for longer words until the full
#: benchmark was run against the real corpus and every correction logged. At a
#: budget of two, ordinary English absent from a 354-word corpus was being
#: rewritten into unrelated banking vocabulary:
#:
#:     revised -> levied      compare -> company
#:     locker  -> lower       reveal  -> level
#:
#: None of those produced a wrong answer — grounding held, and the run stayed
#: at zero unsupported claims — but "locker" is a real AU Bank product and
#: rewriting it is wrong whether or not the answer survives it. On a larger
#: corpus the same rule would eventually steer a question to the wrong
#: document and return a correctly cited answer about the wrong product, which
#: is the one failure mode this system exists to prevent.
#:
#: Every genuine typo in the benchmark is a single edit: `anual`, `chrge`,
#: `balence`, `requirment`. The budget costs nothing real and removes the
#: entire class.
_MAX_EDIT_DISTANCE = 1

#: How many leading characters a correction must share with the typo. People
#: mistype the middle and end of a word far more often than its opening, and
#: this is what separates the surviving false corrections from the real ones:
#: `saare`→`spare` and `revised`→`levied` differ in the first two characters,
#: while every genuine typo above agrees on them.
_SHARED_PREFIX = 2

#: Suffixes that make one word a grammatical inflection of another rather than
#: a misspelling of it.
_INFLECTION_SUFFIXES = ("s", "es", "d", "ed")


def _is_inflection(token: str, candidate: str) -> bool:
    """True when the two differ only as singular/plural or tense.

    `documents`→`document` and `citizens`→`citizen` were both being issued as
    corrections. They are not corrections: PostgreSQL's full-text search stems
    both sides to the same lexeme, so the keyword half already matches, and the
    dense half is unmoved by a trailing `s`. Appending one buys nothing and
    spends a correction slot that a real typo may need.
    """
    shorter, longer = sorted((token, candidate), key=len)
    if not longer.startswith(shorter):
        return False
    return longer[len(shorter) :] in _INFLECTION_SUFFIXES


def _bounded_distance(left: str, right: str, limit: int) -> int | None:
    """Damerau-Levenshtein distance, or `None` once it exceeds `limit`.

    Transposition counts as one edit, not two, because transposition is what
    typing produces: `balnace` for `balance` is the single most common shape of
    typo there is, and plain Levenshtein scores it 2 — the same as two
    unrelated substitutions.

    The bound is what makes this affordable: scanning a large vocabulary per
    token is only cheap because almost every comparison is abandoned after a
    row or two, and the length pre-check discards most candidates without
    allocating anything.
    """
    if abs(len(left) - len(right)) > limit:
        return None

    # Two previous rows, because a transposition looks back two positions.
    before_previous: list[int] = []
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, start=1):
        current = [i]
        row_best = i
        for j, right_char in enumerate(right, start=1):
            cost = 0 if left_char == right_char else 1
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            if (
                i > 1
                and j > 1
                and left_char == right[j - 2]
                and left[i - 2] == right_char
                and before_previous
            ):
                value = min(value, before_previous[j - 2] + 1)
            current.append(value)
            if value < row_best:
                row_best = value
        # Every remaining cell in this row can only grow from here, so once the
        # best value on the row exceeds the budget the final distance must too.
        if row_best > limit:
            return None
        before_previous, previous = previous, current

    distance = previous[-1]
    return distance if distance <= limit else None


def _best_match(token: str, vocabulary: frozenset[str]) -> tuple[str, int] | None:
    """The single closest corpus word, or `None` if there is not exactly one.

    Returning `None` on a tie is the load-bearing part. "acount" sitting one
    edit from both "account" and "amount" is not a correction the corpus can
    justify — it is a question the evidence does not answer, and guessing it is
    the same mistake as answering a question the documents do not cover.

    Candidates must also open the same way as the token and must not be a mere
    inflection of it; both filters are applied before distance so a rejected
    candidate can never win a tie it was never eligible for.
    """
    best_word: str | None = None
    best_distance = _MAX_EDIT_DISTANCE + 1
    tied = False

    prefix = token[:_SHARED_PREFIX]
    for candidate in vocabulary:
        if not candidate.startswith(prefix):
            continue
        if _is_inflection(token, candidate):
            continue
        distance = _bounded_distance(token, candidate, _MAX_EDIT_DISTANCE)
        if distance is None:
            continue
        if distance < best_distance:
            best_word, best_distance, tied = candidate, distance, False
        elif distance == best_distance and candidate != best_word:
            tied = True

    if best_word is None or tied:
        return None
    return best_word, best_distance


def correct_spelling(query: str, vocabulary: frozenset[str]) -> CorrectedQuery:
    """Append corpus-backed corrections for misspelled words in `query`.

    Pure and synchronous: the vocabulary is supplied, so this is directly
    testable without a database and cannot accidentally widen what a tenant
    can see.
    """
    stripped = query.strip()
    if not stripped or not vocabulary:
        return CorrectedQuery(original=query, corrected=query)

    corrections: list[SpellingCorrection] = []
    attempted: set[str] = set()

    for token in _WORD_RE.findall(stripped.lower()):
        if len(corrections) >= _MAX_CORRECTIONS:
            break
        if not _MIN_TOKEN_LENGTH <= len(token) <= _MAX_TOKEN_LENGTH:
            continue
        # A word the corpus uses is correct by definition here, whatever a
        # dictionary would say about it: "AMB", "Fincare" and "NIL" are all
        # real vocabulary in these documents.
        if token in vocabulary or token in attempted:
            continue
        attempted.add(token)

        match = _best_match(token, vocabulary)
        if match is None:
            continue
        word, distance = match
        corrections.append(SpellingCorrection(typed=token, corrected=word, distance=distance))

    if not corrections:
        return CorrectedQuery(original=query, corrected=query)

    additions: list[str] = []
    for correction in corrections:
        # A question with "balence" twice contributes "balance" once; repeating
        # it would skew keyword ranking towards a word the user never wrote.
        if correction.corrected not in additions:
            additions.append(correction.corrected)

    return CorrectedQuery(
        original=query,
        corrected=f"{stripped} {' '.join(additions)}",
        corrections=tuple(corrections),
    )


@dataclass(slots=True)
class _CachedVocabulary:
    words: frozenset[str]
    chunk_count: int
    fetched_at: float


#: Process-level, deliberately. A `RetrievalService` — and therefore a
#: `CorpusVocabulary` — is constructed per request, so an instance-level cache
#: would be built, used once and discarded, which is the same as no cache at
#: all. Keyed by tenant and corpus mode so the two can never share an entry.
_VOCABULARY_CACHE: dict[tuple[uuid.UUID, CorpusMode], _CachedVocabulary] = {}

#: A bound on the number of tenants held at once, so a long-running process
#: serving many tenants cannot grow this without limit. The oldest entry is
#: dropped; it costs one rebuild to get it back.
_VOCABULARY_CACHE_MAX_TENANTS = 32


def reset_vocabulary_cache() -> None:
    """Drop every cached vocabulary.

    For tests, and for an operator who has changed corpus state out of band and
    does not want to wait for the count guard or the TTL to notice.
    """
    _VOCABULARY_CACHE.clear()


class CorpusVocabulary:
    """The words a tenant's visible corpus actually contains.

    Rebuilding this per question would mean splitting every chunk's text on
    every request, so it is cached — but cached against two guards rather than
    a timer alone:

    * a **visible chunk count**, which changes whenever a document is
      ingested, reprocessed, superseded or has its approval withdrawn. This is
      what keeps a withdrawn document's vocabulary from outliving its
      approval, and it is checked on every call;
    * a short **time-to-live**, which bounds how long an edit that happens to
      leave the count unchanged — a reprocess that produces the same number of
      chunks — can go unnoticed.

    The count query is an indexed aggregate over one tenant's rows; the
    rebuild behind it is the expensive part and runs only when a guard trips.
    """

    #: Seconds. Short enough that a same-count edit is picked up well within a
    #: demo, long enough that a burst of questions rebuilds nothing.
    ttl_seconds: float = 300.0

    def __init__(self, session: AsyncSession, corpus_mode: CorpusMode) -> None:
        self._session = session
        self._corpus_mode = corpus_mode

    async def _visible_chunk_count(self, owner_id: uuid.UUID) -> int:
        statement = join_visibility(select(func.count(Chunk.id))).where(
            visible_chunk_predicate(owner_id, self._corpus_mode)
        )
        return int(await self._session.scalar(statement) or 0)

    async def _load(self, owner_id: uuid.UUID) -> frozenset[str]:
        """Distinct words from every chunk this tenant may retrieve.

        Splitting happens in PostgreSQL rather than in Python so the chunk text
        itself never crosses the wire — on a full corpus that is the difference
        between transferring a few hundred kilobytes of vocabulary and tens of
        megabytes of document text.
        """
        word = func.regexp_split_to_table(func.lower(Chunk.content), "[^a-z]+").label("word")
        visible = (
            join_visibility(select(word))
            .where(visible_chunk_predicate(owner_id, self._corpus_mode))
            .subquery()
        )
        statement = (
            select(visible.c.word)
            .distinct()
            .where(func.length(visible.c.word).between(_MIN_TOKEN_LENGTH, _MAX_TOKEN_LENGTH))
        )
        rows = (await self._session.execute(statement)).scalars().all()
        return frozenset(rows)

    async def words(self, owner_id: uuid.UUID) -> frozenset[str]:
        key = (owner_id, self._corpus_mode)
        cached = _VOCABULARY_CACHE.get(key)
        count = await self._visible_chunk_count(owner_id)

        if (
            cached is not None
            and cached.chunk_count == count
            and time.monotonic() - cached.fetched_at < self.ttl_seconds
        ):
            return cached.words

        words = await self._load(owner_id)
        while len(_VOCABULARY_CACHE) >= _VOCABULARY_CACHE_MAX_TENANTS:
            _VOCABULARY_CACHE.pop(next(iter(_VOCABULARY_CACHE)))
        _VOCABULARY_CACHE[key] = _CachedVocabulary(
            words=words, chunk_count=count, fetched_at=time.monotonic()
        )
        logger.info(
            "retrieval_vocabulary_built",
            words=len(words),
            chunks=count,
            corpus_mode=self._corpus_mode.value,
        )
        return words
