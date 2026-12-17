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

Deletion needs no rule here: `ON DELETE CASCADE` on the composite foreign keys
removes a deleted document's chunks and their embeddings, so there is no
tombstone to filter.
"""

from __future__ import annotations

import uuid
from typing import Any, TypeVar

from sqlalchemy import ColumnElement, and_, or_
from sqlalchemy.sql import Select

from app.db.models import (
    ApprovalStatus,
    Chunk,
    Document,
    ProcessingStatus,
    Source,
    SourceVersion,
    VersionStatus,
)


def visible_chunk_predicate(owner_id: uuid.UUID) -> ColumnElement[bool]:
    """The full visibility condition for one tenant.

    Assumes the query has already joined `Document`, and outer-joined
    `SourceVersion` and `Source`. Use `join_visibility` to do that correctly;
    an inner join to either would silently drop every ordinary upload.
    """
    return and_(
        Chunk.owner_id == owner_id,
        Document.owner_id == owner_id,
        Document.processing_status == ProcessingStatus.COMPLETED,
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
