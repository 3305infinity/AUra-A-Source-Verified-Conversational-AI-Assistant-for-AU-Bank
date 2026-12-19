"""Deterministic grounded answering by selecting evidence sentences.

No model, no network, no API key. This provider answers by **quoting** — it
scores the sentences inside retrieved passages against the question and
returns the best ones verbatim, each citing the chunk it came from.

That design is not a placeholder for a "real" LLM. It is the configuration
with the strongest safety property available: a provider that only ever
reproduces source text **cannot fabricate a fee, a rate or a date**, because
it has no mechanism for producing a token that was not already in an approved,
active, tenant-scoped document. Grounding verification still runs over its
output — defence in depth, and the check must not be conditional on which
provider ran — but it has nothing to catch.

What it gives up is fluency. It will not combine two passages into one
sentence, resolve a pronoun, or phrase an answer conversationally; a user
asking a three-part question gets three quoted sentences rather than a
paragraph. For a banking assistant that is a reasonable trade today, and the
seam for a paraphrasing provider is `AnswerProvider`, which this implements
like any other.

The ranking is intentionally plain: term overlap with the question, weighted
by the retrieval rank the passage already earned, with a bonus for sentences
carrying numbers when the question asks for one. Nothing here is tuned — see
docs/answers.md, which says so.
"""

from __future__ import annotations

import re

from app.services.answers.aspects import aspects_in
from app.services.answers.base import (
    AnswerProvider,
    DraftAnswer,
    DraftClaim,
    Language,
)
from app.services.answers.facts import extract_facts

# Shared banking vocabulary rather than assistant logic; see the matching note
# in `answers/service.py`. Nothing in that module imports this package beyond
# `Language`, so there is no cycle.
from app.services.assistant.multilingual import normalise_query
from app.services.retrieval.evidence import Evidence

__all__ = ["ExtractiveAnswerProvider"]

#: Sentence boundaries for English and Devanagari. The danda (।) ends a Hindi
#: sentence and is invisible to a purely Latin splitter.
_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+|\n+")

_WORD_RE = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)

#: Words carrying no topical signal. Removing them stops a long question
#: scoring every passage equally well on "the" and "of".
_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "me",
        "much",
        "my",
        "of",
        "on",
        "or",
        "that",
        "the",
        "there",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "kya",
        "hai",
        "hain",
        "ka",
        "ki",
        "ke",
        "ko",
        "se",
        "है",
        "हैं",
        "का",
        "की",
        "के",
        "को",
        "से",
        "में",
        "पर",
        "और",
        "क्या",
    }
)

#: A sentence shorter than this is usually a heading fragment, not a statement.
_MIN_SENTENCE_CHARS = 25


def _tokens(text: str) -> set[str]:
    return {
        word for word in _WORD_RE.findall(text.lower()) if word not in _STOPWORDS and len(word) > 1
    }


def _sentences(text: str) -> list[str]:
    """Split a passage, keeping anything substantial enough to stand alone."""
    pieces = [piece.strip() for piece in _SENTENCE_RE.split(text) if piece.strip()]
    kept = [piece for piece in pieces if len(piece) >= _MIN_SENTENCE_CHARS]
    # A short passage that never splits is still usable whole.
    return kept or ([text.strip()] if text.strip() else [])


class ExtractiveAnswerProvider(AnswerProvider):
    """Quotes the most relevant evidence sentences, with citations."""

    name = "extractive"

    def __init__(self, *, max_claims: int = 5, min_overlap: int = 1) -> None:
        self._max_claims = max_claims
        self._min_overlap = min_overlap

    def is_ready(self) -> bool:
        # Nothing to load, nothing to reach. Always available, which is part
        # of the point: the safe configuration is also the one that works
        # without infrastructure.
        return True

    async def draft(
        self,
        question: str,
        evidence: tuple[Evidence, ...],
        *,
        language: Language,
    ) -> DraftAnswer:
        # Score against the normalised question, not the raw one.
        #
        # Selection here is lexical overlap, and a Devanagari question shares
        # no tokens at all with an English passage — so "बचत खाते में न्यूनतम
        # बैलेंस कितना होना चाहिए?" scored zero against a corpus that stated
        # the figure outright, and the answer came back as "insufficient
        # evidence" over evidence that was sitting right there. Retrieval had
        # already found the passage; only the quoting step could not see it.
        #
        # This is still not translation. The normaliser appends canonical
        # English banking terms from a fixed table; the sentences returned are
        # the document's own words, unchanged, as they always were. The
        # provider's safety property — it cannot produce a token that was not
        # already in an approved document — is untouched.
        question_tokens = _tokens(normalise_query(question).normalised)
        wants_number = bool(aspects_in(question)) or any(
            term in question.lower()
            for term in ("how much", "how many", "rate", "fee", "charge", "kitna", "कितना")
        )

        scored: list[tuple[float, str, Evidence]] = []
        for position, item in enumerate(evidence):
            # Earlier retrieval ranks start higher; the decay is gentle so a
            # strongly matching sentence low in the list can still surface.
            rank_weight = 1.0 / (1.0 + position * 0.25)

            for sentence in _sentences(item.content):
                overlap = len(question_tokens & _tokens(sentence))
                if overlap < self._min_overlap:
                    continue
                score = overlap * rank_weight
                if wants_number and extract_facts(sentence):
                    # A question asking "how much" is answered by the sentence
                    # with the figure in it, not the one describing the product.
                    score += 0.75 * rank_weight
                scored.append((score, sentence, item))

        scored.sort(key=lambda row: (-row[0], row[2].chunk_id.bytes, row[1]))

        claims: list[DraftClaim] = []
        seen: set[str] = set()
        for _score, sentence, item in scored:
            if len(claims) >= self._max_claims:
                break
            normalised = " ".join(sentence.lower().split())
            if normalised in seen:
                continue
            seen.add(normalised)
            claims.append(DraftClaim(text=sentence, chunk_ids=(item.chunk_id,)))

        return DraftAnswer(
            claims=tuple(claims),
            language=language,
            provider=self.name,
            model_name=None,
        )
