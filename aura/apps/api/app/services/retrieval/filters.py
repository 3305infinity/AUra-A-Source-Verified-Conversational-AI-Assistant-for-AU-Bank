"""What a tenant is allowed to retrieve.

One definition, used by both retrievers. That is the point of this module:
keyword search and dense search ask different questions of the database, and
if each carried its own copy of the visibility rules, the copies would drift —
and the drift would be in the direction of returning something that should not
have been returned. A reviewer should have exactly one place to check.

The rules, and why each exists:

* **Tenant.** `chunks.owner_id` must equal the caller. Enforced in the query
  rather than by filtering afterwards, so another tenant's rows are never
  loaded into the process at all. The composite foreign keys already make a
  cross-tenant chunk unrepresentable; this makes a cross-tenant *read*
  impossible too.

* **Processing status.** Only `COMPLETED` documents. A document still
  extracting has chunks that may be a partial read of the file, and answering
  from half a fee schedule is worse than not answering.

* **Active version.** A chunk belonging to a source version that is not
  `ACTIVE` is invisible. This is what makes "a superseded fee is never quoted"
  true: when a new version is promoted, the old one becomes `SUPERSEDED` in
  the same transaction, and its chunks stop being retrievable without anything
  having to delete them. Versions that are `PENDING` (mid-import) or `FAILED`
  (a crawl that produced nothing) are likewise excluded, so partially
  processed content cannot leak into an answer.

* **Source approval.** A chunk from a source whose approval was revoked stops
  being retrievable immediately, with no re-indexing step. Approval is not a
  one-time gate at ingestion: it is checked at read time, so withdrawing it
  takes effect at once.

Documents with no source — ordinary uploads — are exempt from the last two
rules, because there is no source to approve and no version to supersede. They
are the tenant's own files and are visible once processed. They are *not*
exempt from the tenant rule.

* **Corpus mode.** That upload exemption is exactly how fictional content
  reached a demo answer: a sample fee schedule was uploaded to the demo tenant
  to prove the pipeline worked end to end, had no source to approve, and so
  was retrievable — and answered "What are the fees and charges?" as though it
  described AU Bank. `CorpusMode.submission` closes it by requiring an
  approved, *active* source for every retrievable chunk. Nothing is deleted
  and no fixture is lost; the content simply stops being visible to retrieval.

  The rule is about authorisation, not about how a file arrived. An upload
  that an operator has attached to an approved source is authorised content
  and stays visible. An upload nobody approved is not AU Bank material, and in
  a submission demo it must not be able to become an answer.

Deletion needs no rule here: `ON DELETE CASCADE` on the composite foreign keys
removes a deleted document's chunks and their embeddings, so there is no
tombstone to filter.
"""

from __future__ import annotations

import uuid
from typing import Any, TypeVar

from sqlalchemy import ColumnElement, and_, func, or_
from sqlalchemy.sql import Select

from app.core.config import CorpusMode
from app.db.models import (
    ApprovalStatus,
    Chunk,
    Document,
    ProcessingStatus,
    Source,
    SourceVersion,
    VersionStatus,
)

#: Host names reserved by RFC 2606 and RFC 6761 so that they can never be
#: registered: `.invalid`, `.test`, `.example`, `.localhost`, and the
#: `example.com/net/org` second-level names. They exist for documentation and
#: test fixtures, which is exactly what they are used for here --
#: `testbank.invalid` is the synthetic corpus.
#:
#: This cannot exclude a real bank. That is the point of using the reserved
#: list rather than a hand-written denylist of fixture names: a denylist has
#: to be updated every time someone adds a fixture, and the one time it is
#: forgotten is the demo.
_RESERVED_HOST_PATTERN = r"(^|\.)(invalid|test|example|localhost)$|(^|\.)example\.(com|net|org)$"


def _source_host() -> ColumnElement[str]:
    """The source's host, from `domain` or else parsed out of its URL.

    Both are needed. Crawled AU Bank sources carry a `canonical_url` and a
    null `domain`; the synthetic fixture carries both. Reading only one column
    would miss whichever rows populate the other.
    """
    raw = func.coalesce(
        Source.domain,
        # The authority: everything between "://" and the next "/".
        func.substring(Source.canonical_url, "://([^/]+)"),
    )
    # Ports are not part of the name being matched.
    return func.lower(func.split_part(raw, ":", 1))


def _not_a_reserved_test_domain() -> ColumnElement[bool]:
    """Exclude sources whose host is reserved for tests and documentation.

    Approval alone turned out not to be enough. The widget demo tenant was
    seeded with `https://testbank.invalid/card-terms` as an *approved, active*
    source, so the approval rule passed it and submission mode still served
    synthetic card fees. Approval records that an operator chose a source; it
    does not record that the source is real.

    A null host is allowed through: a source with neither a domain nor a URL
    is not a reserved test name, and excluding it would quietly drop content
    whose only fault is incomplete metadata. The approval rule still applies
    to it.
    """
    host = _source_host()
    return or_(host.is_(None), ~host.op("~")(_RESERVED_HOST_PATTERN))


def visible_chunk_predicate(
    owner_id: uuid.UUID,
    corpus_mode: CorpusMode = CorpusMode.development,
) -> ColumnElement[bool]:
    """The full visibility condition for one tenant.

    Assumes the query has already joined `Document`, and outer-joined
    `SourceVersion` and `Source`. Use `join_visibility` to do that correctly;
    an inner join to either would silently drop every ordinary upload.

    `corpus_mode` defaults to the permissive mode so that an existing caller
    keeps its existing behaviour. Callers that serve user questions pass the
    configured mode; see `RetrievalService`.
    """
    common = (
        Chunk.owner_id == owner_id,
        Document.owner_id == owner_id,
        Document.processing_status == ProcessingStatus.COMPLETED,
    )

    if corpus_mode is CorpusMode.submission:
        # No `or_` escape hatches here. Every clause is required, which is the
        # whole difference: a chunk is retrievable only if an operator
        # approved the source it came from and that source is still active.
        return and_(
            *common,
            Document.source_id.is_not(None),
            Source.approval_status == ApprovalStatus.APPROVED,
            Source.is_active.is_(True),
            _not_a_reserved_test_domain(),
            Document.source_version_id.is_not(None),
            SourceVersion.status == VersionStatus.ACTIVE,
        )

    return and_(
        *common,
        # Either the document has no source version (a direct upload), or the
        # version it belongs to is the one currently serving.
        or_(
            Document.source_version_id.is_(None),
            SourceVersion.status == VersionStatus.ACTIVE,
        ),
        or_(
            Document.source_id.is_(None),
            Source.approval_status == ApprovalStatus.APPROVED,
        ),
    )


#: Preserves the caller's column types through the joins. Without it, adding
#: joins would erase the Select's type and every downstream row access would
#: fall back to `object`.
_S = TypeVar("_S", bound=Select[Any])


def join_visibility(statement: _S) -> _S:
    """Add the joins `visible_chunk_predicate` depends on.

    Every join is an OUTER join and both carry the tenant in their ON clause.
    Two separate reasons, both load-bearing:

    * **Outer**, because `source_id` and `source_version_id` are nullable. An
      inner join would express "only chunks that came from a source", quietly
      making every uploaded document unretrievable — a bug that looks like bad
      recall rather than a filter mistake.
    * **Tenant in the ON clause**, so the join itself cannot reach across
      tenants even momentarily. Matching on id alone would be correct only
      because of the composite keys; stating the owner makes it correct on its
      own terms.
    """
    return (
        statement.join(
            Document,
            and_(Chunk.document_id == Document.id, Chunk.owner_id == Document.owner_id),
        )
        .outerjoin(
            SourceVersion,
            and_(
                Document.source_version_id == SourceVersion.id,
                Document.owner_id == SourceVersion.owner_id,
            ),
        )
        .outerjoin(
            Source,
            and_(Document.source_id == Source.id, Document.owner_id == Source.owner_id),
        )
    )
