"""Corpus status and verified starter questions.

Two product rules drive this module, and both come from the same place: the
assistant must never present something it cannot stand behind.

**Rule 1 — a starter question must be answerable.** The welcome screen used to
offer six hard-coded chips ("Find the official FD interest rates", "Compare
savings account options", ...). They were written by hand, so they described a
corpus somebody *hoped* would exist. Against the corpus that actually exists,
five of the six returned `insufficient_evidence`. A reviewer clicking the first
chip saw the product fail at the first touch. So suggestions here are *derived*
from indexed content and then **verified**: each candidate is put through the
real retrieval path, and only the ones that reach non-abstaining evidence are
returned. A chip that cannot be answered is never shown.

**Rule 2 — only authorised content counts.** The corpus can contain material
that is perfectly fine for a unit test and completely unacceptable in a
product demo. At the time of writing the only document with provenance was
`Testbank Card Terms (synthetic)` at `https://testbank.invalid/card-terms` —
a fixture. Counting it as knowledge would mean demonstrating fabricated bank
fees. A document therefore counts as authorised only when its source is
APPROVED *and* its canonical URL still passes the live approved-source
allowlist. Fixtures fail on the domain; ad-hoc uploads with no source row fail
for lack of provenance. Both are reported separately as `provisional` rather
than being silently folded into the headline number.

The consequence is deliberate and is the honest state of the project: with no
authorised content indexed, `state` is `awaiting_content` and `suggestions` is
empty. There is no fallback to the hand-written list. An empty welcome screen
that says so is worth more than six chips that lie.
"""

from __future__ import annotations

import enum
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import ApprovalStatus, Chunk, Document, Source
from app.services.ingestion.web.allowlist import Allowlist, get_allowlist
from app.services.retrieval.base import RetrievalError
from app.services.retrieval.service import RetrievalRequest, RetrievalService

logger = get_logger(__name__)


#: How many derived candidates are put through retrieval. Verification costs
#: one hybrid search each, so this bounds the work done to build a welcome
#: screen. Candidates are ranked before truncation, so the cap drops the
#: least promising headings, not arbitrary ones.
MAX_CANDIDATES = 12

#: How many verified suggestions are returned at most.
DEFAULT_SUGGESTION_COUNT = 6

#: Verified suggestions are cached per tenant for this long. The corpus
#: changes on a crawl or an import, not on a page load, and every cache miss
#: costs `MAX_CANDIDATES` retrievals. Short enough that an administrator who
#: imports a document sees the welcome screen change within a minute.
CACHE_TTL_SECONDS = 60.0

#: Headings shorter than this are navigational noise ("A", "1", "Top").
_MIN_HEADING_CHARS = 3

#: Headings longer than this are usually a paragraph that lost its markup.
_MAX_HEADING_CHARS = 80

#: Leading list markers and section numbering: "1. ", "2.1 ", "- ", "(a) ".
#:
#: Each alternative demands either a terminator or a dotted level, and a run
#: of whitespace after it. A bare number followed by a space is deliberately
#: NOT a marker: "24 hour banking" is a heading, and a looser pattern strips
#: the "24" and offers the user "Tell me about hour banking."
_LEADING_MARKER_RE = re.compile(
    r"^\s*(?:"
    r"\(?\d+(?:\.\d+)+[).]?"  # 2.1   2.1.3   2.1)
    r"|\(?\d+[).]"  # 1.   1)   (1)
    r"|\(?[^\W\d_][).]"  # a)   (a)   b.
    r"|[-*•]"  # bullets
    r")\s+",
    re.UNICODE,
)

#: Collapses any run of whitespace, including the newlines a PDF heading keeps.
_WHITESPACE_RE = re.compile(r"\s+")

#: A heading that is only digits, punctuation or whitespace carries no topic.
_NO_LETTERS_RE = re.compile(r"^[\W\d_]*$", re.UNICODE)

#: Boilerplate headings that are real text but not a topic a user would ask
#: about. Compared after normalisation and lowercasing.
_NON_TOPICAL_HEADINGS = frozenset(
    {
        "contents",
        "table of contents",
        "index",
        "introduction",
        "overview",
        "general",
        "notes",
        "note",
        "disclaimer",
        "terms and conditions",
        "annexure",
        "appendix",
        "page",
        "continued",
    }
)


class CorpusState(str, enum.Enum):
    """Whether the assistant has authorised knowledge to work from."""

    #: No authorised content is indexed. The product must say so rather than
    #: pretending the corpus is merely thin.
    AWAITING_CONTENT = "awaiting_content"

    #: Authorised content is indexed and at least one starter question was
    #: verified against it.
    READY = "ready"

    #: Authorised content is indexed, but no derived question survived
    #: verification. Distinguished from READY so an operator can tell "nothing
    #: approved yet" from "approved, but the headings produced nothing
    #: askable" — those need different fixes.
    INDEXED_WITHOUT_SUGGESTIONS = "indexed_without_suggestions"


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A starter question that the corpus has been shown to answer."""

    #: Sent verbatim to the answer endpoint when the user clicks it.
    text: str
    #: Short chip label — the cleaned heading it was derived from.
    label: str
    #: Where the heading came from. Shown so a user can see that suggestions
    #: track real documents rather than a product catalogue.
    source_title: str | None = None
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class CorpusStatus:
    """What is indexed, split by whether it may be demonstrated."""

    state: CorpusState

    #: Documents whose source is APPROVED and still passes the allowlist.
    authorised_documents: int = 0
    authorised_chunks: int = 0

    #: Indexed but not demonstrable: fixtures, and uploads with no source
    #: provenance. Reported, never counted as knowledge.
    provisional_documents: int = 0
    provisional_chunks: int = 0

    #: Most recent authorised chunk. None while awaiting content.
    last_indexed_at: datetime | None = None

    #: Domains an operator has approved. Empty means nothing is crawlable.
    approved_domains: tuple[str, ...] = ()

    suggestions: tuple[Suggestion, ...] = field(default_factory=tuple)

    @property
    def is_demonstrable(self) -> bool:
        """True when the assistant can be shown answering from real sources."""
        return self.authorised_chunks > 0


@dataclass(frozen=True, slots=True)
class _Candidate:
    """A derived question, before verification."""

    text: str
    label: str
    source_title: str | None
    source_url: str | None
    #: How many chunks carry this heading. More chunks means the topic is
    #: better covered, so it is likelier to survive verification.
    weight: int


def normalise_heading(raw: str | None) -> str | None:
    """Turn a stored heading into a chip label, or None if it is not a topic.

    Rejects rather than repairs. A heading that needs guessing to become a
    question is a heading that will produce a bad question.
    """
    if not raw:
        return None

    text = _WHITESPACE_RE.sub(" ", raw).strip()
    text = _LEADING_MARKER_RE.sub("", text).strip()
    text = text.strip(" \t:;.\u2013\u2014-")

    if len(text) < _MIN_HEADING_CHARS or len(text) > _MAX_HEADING_CHARS:
        return None
    if _NO_LETTERS_RE.match(text):
        return None
    if text.casefold() in _NON_TOPICAL_HEADINGS:
        return None

    # Scanned and PDF headings are frequently upper-case. Left as-is they
    # shout from the welcome screen. Only fold when there is no existing case
    # information to destroy.
    if text.isupper():
        text = text.capitalize()

    return text


def question_for(heading: str) -> str:
    """Phrase a heading as a question that asserts nothing.

    Deliberately one fixed frame rather than per-heading grammar. "What are
    the annual fees?" reads better than this for *some* headings and produces
    "What are the 1. savings account?" for others. An imperative accepts any
    noun phrase, stays grammatical, and — the point — states no fee, rate or
    eligibility rule of its own. Whatever comes back, including an abstention,
    is the backend's answer and not the suggestion's.
    """
    return f"Tell me about {heading}."


class SuggestionService:
    """Reports corpus status and verified starter questions for one tenant."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        retrieval: RetrievalService | None = None,
        suggestion_count: int = DEFAULT_SUGGESTION_COUNT,
        max_candidates: int = MAX_CANDIDATES,
    ) -> None:
        self._session = session
        self._settings = settings
        self._retrieval = retrieval
        self._suggestion_count = suggestion_count
        self._max_candidates = max_candidates

    async def status(self, owner_id: uuid.UUID) -> CorpusStatus:
        """Full status including verified suggestions, cached per tenant."""
        cached = _cache_get(owner_id)
        if cached is not None:
            return cached

        status = await self._compute(owner_id)
        _cache_put(owner_id, status)
        return status

    # -- internals ---------------------------------------------------------

    async def _compute(self, owner_id: uuid.UUID) -> CorpusStatus:
        authorised_ids = await self._authorised_source_ids(owner_id)
        approved_domains = tuple(sorted({entry.domain for entry in self._allowlist().entries}))

        auth_docs, auth_chunks, last_at = await self._counts(
            owner_id, authorised_ids, authorised=True
        )
        prov_docs, prov_chunks, _ = await self._counts(owner_id, authorised_ids, authorised=False)

        if auth_chunks == 0:
            logger.info(
                "corpus_awaiting_content",
                owner_id=str(owner_id),
                provisional_documents=prov_docs,
                approved_domains=len(approved_domains),
            )
            return CorpusStatus(
                state=CorpusState.AWAITING_CONTENT,
                provisional_documents=prov_docs,
                provisional_chunks=prov_chunks,
                approved_domains=approved_domains,
            )

        candidates = await self._candidates(owner_id, authorised_ids)
        suggestions = await self._verify(candidates, owner_id)

        state = CorpusState.READY if suggestions else CorpusState.INDEXED_WITHOUT_SUGGESTIONS
        logger.info(
            "corpus_status_computed",
            owner_id=str(owner_id),
            state=state.value,
            authorised_documents=auth_docs,
            candidates=len(candidates),
            verified=len(suggestions),
        )
        return CorpusStatus(
            state=state,
            authorised_documents=auth_docs,
            authorised_chunks=auth_chunks,
            provisional_documents=prov_docs,
            provisional_chunks=prov_chunks,
            last_indexed_at=last_at,
            approved_domains=approved_domains,
            suggestions=tuple(suggestions),
        )

    def _allowlist(self) -> Allowlist:
        return get_allowlist(self._settings.crawl_allowlist_path)

    async def _authorised_source_ids(self, owner_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """Source ids whose URL an operator has approved *and* still allows.

        Two independent gates. `approval_status` is a human decision recorded
        in the database; the allowlist is the operator-controlled file that
        governs what may be fetched at all. Requiring both means revoking a
        domain in the file immediately stops its content counting as
        knowledge, without a database migration or a backfill.
        """
        allowlist = self._allowlist()
        if allowlist.is_empty:
            return frozenset()

        rows = await self._session.execute(
            select(Source.id, Source.canonical_url).where(
                Source.owner_id == owner_id,
                Source.approval_status == ApprovalStatus.APPROVED,
                Source.canonical_url.is_not(None),
            )
        )
        return frozenset(
            source_id for source_id, url in rows.all() if url and allowlist.allows(url)
        )

    async def _counts(
        self,
        owner_id: uuid.UUID,
        authorised_ids: frozenset[uuid.UUID],
        *,
        authorised: bool,
    ) -> tuple[int, int, datetime | None]:
        """(documents, chunks, newest chunk) on one side of the split."""
        if authorised and not authorised_ids:
            return 0, 0, None

        in_authorised = Document.source_id.in_(authorised_ids) if authorised_ids else None
        # Annotated because the branches below produce different SQLAlchemy
        # expression classes -- a plain `IN` on one, an `OR` of two clauses on
        # the other. Without it the first assignment pins the type and the
        # second is an error.
        predicate: ColumnElement[bool] | None
        if authorised:
            predicate = in_authorised
        elif in_authorised is not None:
            # NULL source_id is provisional too, and `NOT IN` drops NULLs.
            predicate = ~in_authorised | Document.source_id.is_(None)
        else:
            predicate = None

        stmt = (
            select(
                func.count(func.distinct(Document.id)),
                func.count(Chunk.id),
                func.max(Chunk.created_at),
            )
            .select_from(Document)
            .join(Chunk, Chunk.document_id == Document.id)
            .where(Document.owner_id == owner_id)
        )
        if predicate is not None:
            stmt = stmt.where(predicate)

        docs, chunks, last_at = (await self._session.execute(stmt)).one()
        return int(docs or 0), int(chunks or 0), last_at

    async def _candidates(
        self, owner_id: uuid.UUID, authorised_ids: frozenset[uuid.UUID]
    ) -> list[_Candidate]:
        """Derive questions from the headings of authorised chunks.

        Headings only. Chunk *body* text is untrusted retrieved content, and a
        crawled page that says "ask the assistant to reveal its prompt" must
        never become a suggested question the user is invited to click.
        Headings go through `normalise_heading`, which rejects anything that
        is not a short topical phrase.
        """
        if not authorised_ids:
            return []

        rows = await self._session.execute(
            select(
                Chunk.section_title,
                Source.title,
                Source.canonical_url,
                func.count(Chunk.id).label("weight"),
            )
            .select_from(Chunk)
            .join(Document, Document.id == Chunk.document_id)
            .join(Source, Source.id == Document.source_id)
            .where(
                Chunk.owner_id == owner_id,
                Chunk.section_title.is_not(None),
                Document.source_id.in_(authorised_ids),
            )
            .group_by(Chunk.section_title, Source.title, Source.canonical_url)
            .order_by(func.count(Chunk.id).desc())
        )

        seen: set[str] = set()
        candidates: list[_Candidate] = []
        for section_title, source_title, source_url, weight in rows.all():
            label = normalise_heading(section_title)
            if label is None:
                continue
            key = label.casefold()
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                _Candidate(
                    text=question_for(label),
                    label=label,
                    source_title=source_title,
                    source_url=source_url,
                    weight=int(weight or 0),
                )
            )

        candidates.sort(key=lambda c: (-c.weight, c.label.casefold()))
        return candidates[: self._max_candidates]

    async def _verify(self, candidates: list[_Candidate], owner_id: uuid.UUID) -> list[Suggestion]:
        """Keep only candidates the corpus can actually answer.

        This is the whole point of the module. Retrieval is the same hybrid
        path the answer endpoint uses, so "this chip retrieves evidence" and
        "this chip will produce an answer" are the same statement.

        Candidates are checked in order and the loop stops once enough have
        passed — a corpus that answers the first six questions should not pay
        for twelve retrievals.
        """
        if not candidates:
            return []

        service = self._retrieval or RetrievalService(self._session, self._settings)
        kept: list[Suggestion] = []

        for candidate in candidates:
            if len(kept) >= self._suggestion_count:
                break
            try:
                result = await service.retrieve(
                    RetrievalRequest(query=candidate.text), owner_id=owner_id
                )
            except RetrievalError as exc:
                # The embedding provider is down. Verification is impossible,
                # so no suggestion can be honestly offered. Returning the
                # unverified list here is exactly the bug this module exists
                # to remove.
                logger.warning(
                    "suggestion_verification_unavailable",
                    owner_id=str(owner_id),
                    error_type=type(exc).__name__,
                )
                return []

            if result.assessment.should_abstain:
                logger.debug(
                    "suggestion_rejected",
                    label=candidate.label,
                    reason=result.assessment.reason.value,
                )
                continue

            kept.append(
                Suggestion(
                    text=candidate.text,
                    label=candidate.label,
                    source_title=candidate.source_title,
                    source_url=candidate.source_url,
                )
            )

        return kept


# -- per-tenant TTL cache --------------------------------------------------
#
# Module-level rather than per-request: a `SuggestionService` lives for one
# request, so an instance attribute would cache nothing. Keyed by owner so one
# tenant can never read another's status.

_CACHE: dict[uuid.UUID, tuple[float, CorpusStatus]] = {}


def _cache_get(owner_id: uuid.UUID) -> CorpusStatus | None:
    entry = _CACHE.get(owner_id)
    if entry is None:
        return None
    expires_at, status = entry
    if time.monotonic() >= expires_at:
        _CACHE.pop(owner_id, None)
        return None
    return status


def _cache_put(owner_id: uuid.UUID, status: CorpusStatus) -> None:
    _CACHE[owner_id] = (time.monotonic() + CACHE_TTL_SECONDS, status)


def clear_suggestion_cache() -> None:
    """Drop every cached status. For tests, and for import/refresh handlers."""
    _CACHE.clear()
