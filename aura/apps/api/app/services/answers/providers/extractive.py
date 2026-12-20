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
from app.services.answers.furniture import is_page_furniture

# Shared banking vocabulary rather than assistant logic; see the matching note
# in `answers/service.py`. Nothing in that module imports this package beyond
# `Language`, so there is no cycle.
from app.services.answers.relevance import discriminating_terms, is_relevant
from app.services.answers.sentences import split_sentences
from app.services.assistant.multilingual import NormalisedQuery, normalise_query
from app.services.retrieval.evidence import Evidence

__all__ = ["ExtractiveAnswerProvider"]

_WORD_RE = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)

#: Words carrying no topical signal. Removing them stops a long question
#: scoring every passage equally well on "the" and "of".
#:
#: **The list must cover the same word in every language the product accepts.**
#: It did not, and the asymmetry was expensive. `how`, `much`, `do` and `will`
#: were listed; their Hinglish spellings `kitna`, `karna` and `padega` were
#: not. So "Minimum balance kitna maintain karna padega?" was read as a
#: six-content-word question, three of whose words no document can ever
#: contain -- documents do not ask questions -- and those three then made up
#: most of the *discriminating* set, because a term absent from every passage
#: is trivially rare. The relevance guard became unsatisfiable and the
#: question abstained over evidence that was sitting in the retrieved set.
#: The English spelling of the same question answered fine, which is what
#: makes this a defect in Hinglish support rather than a judgement about
#: thresholds.
#:
#: The rule for adding a word, so this does not drift back: **only add a term
#: whose English counterpart is already in this list.** `kitna` earns its
#: place because `how` and `much` are here; `bhai` does not, however little it
#: contributes, because no English vocative is here either. Nothing below was
#: chosen by trying it and seeing whether a case started passing.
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
        # --- Hinglish, each paired with an English entry already above ----
        "kya",  # what
        "hai",  # is
        "hain",  # are
        "ka",  # of
        "ki",  # of
        "ke",  # of
        "ko",  # to
        "se",  # from
        "kitna",  # how much
        "kitne",  # how many
        "kitni",  # how much
        "karna",  # do
        "karne",  # do
        "karta",  # does
        "karte",  # do
        "padega",  # will have to
        "padta",  # has to
        "hota",  # is
        "hoti",  # is
        "hote",  # are
        "mujhe",  # me
        "mera",  # my
        "meri",  # my
        "aap",  # you
        "aapka",  # your
        "aapki",  # your
        "kaun",  # who
        "kaunsa",  # which
        "kaunsi",  # which
        "kahan",  # where
        "kab",  # when
        "kyun",  # why
        "kyu",  # why
        "mein",  # in
        "par",  # on
        "aur",  # and
        "ye",  # this
        "wo",  # that
        "woh",  # that
        # --- Devanagari, the same words again -----------------------------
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
        "कितना",  # how much
        "कितने",  # how many
        "कितनी",  # how much
        "करना",  # do
        "करने",  # do
        "पड़ेगा",  # will have to
        "होता",  # is
        "होती",  # is
        "मुझे",  # me
        "मेरा",  # my
        "आप",  # you
        "आपका",  # your
        "कौन",  # who
        "कौनसा",  # which
        "कहाँ",  # where
        "कब",  # when
        "क्यों",  # why
        "यह",  # this
        "वह",  # that
        "क्या",
    }
)

#: A sentence shorter than this is usually a heading fragment, not a statement.
_MIN_SENTENCE_CHARS = 25

#: Markdown structure, matched so it can be excluded from claim candidates.
#: A heading needs a space or end-of-line after the hashes so that a hashtag
#: or an issue reference ("#2 charges apply") is not mistaken for one.
_ATX_HEADING_RE = re.compile(r"^#{1,6}(?:\s|$)")
#: "|---|", "| :--- | ---: |". Requires at least one dash cell.
_TABLE_DELIMITER_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?$")
#: Horizontal rules and setext underlines.
_RULE_RE = re.compile(r"^(?:\*\s*){3,}$|^(?:-\s*){3,}$|^(?:_\s*){3,}$|^={3,}$")
#: A list marker with no content after it.
_EMPTY_MARKER_RE = re.compile(r"^(?:[-*+•]|\d+[.)])\s*$")


def _tokens(text: str) -> set[str]:
    return {
        word for word in _WORD_RE.findall(text.lower()) if word not in _STOPWORDS and len(word) > 1
    }


def _relevance_tokens(
    normalised: NormalisedQuery,
    question_tokens: set[str],
    chunk_term_sets: list[set[str]],
) -> set[str]:
    """The terms the relevance guard measures a sentence against.

    The guard asks how much of the question a sentence covers, and it counts a
    term the evidence never uses -- that absence is the signal that nothing
    retrieved can answer the question. For an English question against English
    documents the question's own words are the right basis, and narrowing them
    is what would let the navigation menu back in.

    A question asked in another language has two spellings of its subject: its
    own words, and the English the normaliser appended for retrieval. Only one
    of them is the language the matched documents are written in, and counting
    the other demands coverage of terms no passage can contain. Both failures
    are real and were caught by the integration suite:

    * "Mujhe FD ke interest rates batao" against English fee schedules --
      counting `mujhe` and `batao` made the rule unsatisfiable.
    * "वार्षिक शुल्क क्या है?" against **Hindi** documents -- narrowing to the
      mapped `fee` and `annual`, which appear nowhere in a Devanagari
      document, did the same thing in the other direction.

    So the basis is whichever spelling the retrieved evidence actually uses.
    Nothing is assumed about which language the corpus is in; it is read off
    the chunks in hand. If neither spelling appears, the question's own words
    stand and the provider abstains -- which is the honest outcome when the
    evidence shares nothing with the question.

    An English question keeps every one of its words even when the lexicon
    expanded an abbreviation in it: "What are the FD interest rates?" maps
    `fd`, and narrowing to `fixed deposit` would quietly discard `interest`
    and `rates`. Retrieval and scoring always use the full token set; only
    this aboutness test chooses between the two.
    """
    if normalised.language is Language.ENGLISH:
        return question_tokens

    mapped = _tokens(" ".join(mapping.english for mapping in normalised.mappings))
    if mapped and any(mapped & terms for terms in chunk_term_sets):
        return mapped
    return _tokens(normalised.original) or question_tokens


def _is_structure(piece: str) -> bool:
    """True for a line that is document *structure* rather than a statement.

    Two kinds, and they are found by different means. Markdown structure is
    *syntax* and is matched below. Layout structure — a navigation bar, a tab
    strip, a table of contents — survives extraction as ordinary prose-shaped
    text with no syntax at all, and is matched by `is_page_furniture`; see
    `answers/furniture.py` for the answer that made it necessary.

    Crawled and uploaded Markdown keeps its syntax in the stored chunk, and
    the splitter breaks on newlines, so a heading arrives here looking exactly
    like a sentence and clears the length floor:

        "### Debit card charges (FICTIONAL)"

    It was then quoted back as a claim, with a citation, as though the
    document had asserted it. A heading is a label for the statements beneath
    it; presenting one as a finding is a category error, and the rendered
    hashes made the answer look broken as well.

    Only structure is matched. A **table data row is deliberately not
    structural** — `| Annual maintenance | 123 |` carries the fee a user
    asked for, and dropping it would discard the answer to keep the
    formatting tidy. Rendering it readably is the front end's job.
    """
    stripped = piece.strip()
    if not stripped:
        return True
    # ATX heading: "#", "## ", "### Charges".
    if _ATX_HEADING_RE.match(stripped):
        return True
    # Table delimiter: "|---|:---:|". Carries no content by definition.
    if _TABLE_DELIMITER_RE.match(stripped):
        return True
    # Horizontal rule, and the setext underlines "===" / "---".
    if _RULE_RE.match(stripped):
        return True
    # A bullet or list marker with nothing after it.
    if _EMPTY_MARKER_RE.match(stripped):
        return True
    # A menu, tab strip or heading that arrived without any syntax to give it
    # away. Last because it is the only one of these that has to reason about
    # the words rather than the punctuation.
    return is_page_furniture(stripped)


def _sentences(text: str) -> list[str]:
    """Split a passage, keeping anything substantial enough to stand alone."""
    pieces = split_sentences(text)
    kept = [
        piece for piece in pieces if len(piece) >= _MIN_SENTENCE_CHARS and not _is_structure(piece)
    ]
    if kept:
        return kept

    # Nothing survived. The fallback below exists for a passage too short to
    # split -- a single line that the length floor would otherwise discard --
    # and it must not run when the passage *did* split, because then every
    # piece has already been looked at and rejected, and handing the whole
    # back re-admits exactly the text that was just thrown out.
    #
    # That is not hypothetical. Asked "What is the interest rate on a personal
    # loan?" the provider answered with the site's footer sitemap:
    #
    #     AU Refer-A-Friend / AU 0101 Business App / Premium Banking / ...
    #     Savings Account Interest Rates / Fixed Deposit Interest Rates
    #
    # Twenty-three lines, every one of them rejected individually -- most
    # below the length floor, the rest page furniture -- and then glued back
    # together into a single claim. The reassembled block escaped the
    # furniture test for the silliest possible reason: the product name
    # "AU 0101" contains digits, and a line carrying a figure is deliberately
    # left alone so that a fee is never filtered out of an answer.
    #
    # So the rule is about provenance, not shape: text that has already been
    # judged piece by piece does not get a second hearing as a block.
    if len(pieces) > 1:
        return []

    whole = text.strip()
    return [whole] if whole and not _is_structure(whole) else []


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
        normalised = normalise_query(question)
        question_tokens = _tokens(normalised.normalised)
        evidence_tokens = [_tokens(item.content) for item in evidence]
        relevance_tokens = _relevance_tokens(normalised, question_tokens, evidence_tokens)
        wants_number = bool(aspects_in(question)) or any(
            term in question.lower()
            for term in ("how much", "how many", "rate", "fee", "charge", "kitna", "कितना")
        )

        # Which of the question's terms actually separate these passages from
        # one another. A nav bar shares `card` and `payment` with almost any
        # banking question; it shares none of what makes this one specific.
        # See answers/relevance.py for why counting overlap did not suffice.
        discriminating = discriminating_terms(relevance_tokens, evidence_tokens)

        scored: list[tuple[float, str, Evidence]] = []
        for position, item in enumerate(evidence):
            # Earlier retrieval ranks start higher; the decay is gentle so a
            # strongly matching sentence low in the list can still surface.
            rank_weight = 1.0 / (1.0 + position * 0.25)

            for sentence in _sentences(item.content):
                sentence_tokens = _tokens(sentence)
                overlap = len(question_tokens & sentence_tokens)
                if overlap < self._min_overlap:
                    continue
                # Sharing a word is proximity, not an answer.
                if not is_relevant(sentence_tokens, relevance_tokens, discriminating):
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
            # Not `normalised`: that name is already bound to the
            # NormalisedQuery for this question further up, and reusing it here
            # shadowed it with a str. Harmless at runtime, three mypy errors.
            dedupe_key = " ".join(sentence.lower().split())
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            claims.append(DraftClaim(text=sentence, chunk_ids=(item.chunk_id,)))

        return DraftAnswer(
            claims=tuple(claims),
            language=language,
            provider=self.name,
            model_name=None,
        )
