"""SQLAlchemy models.

Ownership model
---------------
Every tenant-scoped row carries `owner_id` directly, including `Chunk`, where it
is technically derivable through `Document`. That denormalisation is deliberate:
it lets every query filter on `owner_id` without a join, so a tenant predicate
can never be "forgotten because the join made it look unnecessary". Phase 0
SEC-03 was a missing tenant predicate; cheap, uniform filtering is the
structural defence.

Consistency between `Chunk.owner_id` and `Document.owner_id` is enforced by the
database, not by application code: a composite foreign key
`(document_id, owner_id) -> documents(id, owner_id)` makes a mismatched pair
unrepresentable. The same applies to `Embedding -> Chunk`.

Dimension safety
----------------
Phase 0 SEC-13 was a dimension mismatch between code and config. Here the vector
column is `Vector(1024)` — PostgreSQL rejects any other length at insert time —
*and* a CHECK constraint pins the `dimension` column to 1024, so the recorded
metadata cannot drift from the stored vector.

Versioning (Phase 2)
--------------------
`SourceVersion` is the unit of content history. Exactly one version per source
may be ACTIVE, enforced by a partial unique index rather than by application
code — a failed re-crawl therefore *cannot* replace a good version, because the
new row is only promoted to ACTIVE after its processing succeeds, inside the
same transaction that demotes the old one.

`Source.current_content_hash` and `Source.current_version_number` are
denormalised read-path caches of the ACTIVE version. The `source_versions` row
is authoritative; both caches are written in the same transaction as the
promotion, so they cannot drift.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from typing import Any, ClassVar

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.core.config import BGE_M3_DIMENSION


class Base(DeclarativeBase):
    """Declarative base. Alembic autogenerate targets `Base.metadata`."""

    type_annotation_map: ClassVar[dict] = {dict[str, Any]: JSONB}


# --------------------------------------------------------------------------- #
# Enums — stored as native PostgreSQL enum types.
# --------------------------------------------------------------------------- #


class SourceType(str, enum.Enum):
    WEB_PAGE = "web_page"
    PDF_PUBLICATION = "pdf_publication"
    INTERNAL_UPLOAD = "internal_upload"
    PRODUCT_SHEET = "product_sheet"
    OTHER = "other"


class ApprovalStatus(str, enum.Enum):
    """Whether a source is cleared for use in customer-facing answers.

    Defaults to PENDING. AUra is a bank-facing assistant; a source must be
    approved deliberately, never by omission.
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class ProcessingStatus(str, enum.Enum):
    PENDING = "pending"
    EXTRACTING = "extracting"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    COMPLETED = "completed"
    FAILED = "failed"
    # Stored successfully, but no text could be produced — e.g. a scanned PDF
    # with OCR disabled, or audio with ASR disabled. Distinct from FAILED:
    # nothing went wrong, a capability is simply switched off.
    PROVIDER_UNAVAILABLE = "provider_unavailable"


class JobType(str, enum.Enum):
    DOCUMENT_INGEST = "document_ingest"
    SOURCE_CRAWL = "source_crawl"


class JobStatus(str, enum.Enum):
    """Lifecycle of one ingestion job.

    `QUEUE_FAILED` is deliberately distinct from `FAILED`. If the broker is
    unreachable the work itself has not failed — the row is intact and
    retryable. Collapsing the two would make an infrastructure outage look like
    a corrupt document, and would hide recoverable work from an operator.
    """

    PENDING = "pending"
    QUEUED = "queued"
    QUEUE_FAILED = "queue_failed"
    PROCESSING = "processing"
    RETRY_SCHEDULED = "retry_scheduled"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: Statuses from which a job may be resubmitted.
RETRYABLE_JOB_STATUSES = frozenset(
    {JobStatus.FAILED, JobStatus.QUEUE_FAILED, JobStatus.RETRY_SCHEDULED, JobStatus.CANCELLED}
)

#: Statuses meaning "work is outstanding"; used by the admin counters.
ACTIVE_JOB_STATUSES = frozenset(
    {JobStatus.PENDING, JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.RETRY_SCHEDULED}
)


class MessageRole(str, enum.Enum):
    """Who produced a conversation message.

    Only two values, and deliberately not "system": AUra sends no system
    prompt, because no model is prompted. A third value would imply a turn
    type the workflow layer has no way to produce.
    """

    USER = "user"
    ASSISTANT = "assistant"


class FeedbackRating(str, enum.Enum):
    """Whether an answer helped. Deliberately binary.

    A five-star scale invites a middle value that means nothing actionable,
    and the thing an operator needs from feedback is a list of answers to go
    and read. `reason` carries the nuance.
    """

    HELPFUL = "helpful"
    NOT_HELPFUL = "not_helpful"


class FeedbackReason(str, enum.Enum):
    """Why an answer was marked unhelpful.

    A closed set, because free text alone is unanalysable at volume and
    because an open box is where people paste account numbers. `comment` is
    still available and is screened for credentials before it is stored.

    These map onto the failure modes the evaluation framework measures, so a
    spike in `INCORRECT_CITATION` from real users can be checked against the
    citation metrics directly rather than through interpretation.
    """

    INCORRECT_ANSWER = "incorrect_answer"
    MISSING_INFORMATION = "missing_information"
    IRRELEVANT_RESULT = "irrelevant_result"
    INCORRECT_CITATION = "incorrect_citation"
    WRONG_LANGUAGE = "wrong_language"
    OTHER = "other"


class VersionStatus(str, enum.Enum):
    """State of one source version.

    Only `ACTIVE` is visible as "the current content". A version is created
    `PENDING`, and is promoted to `ACTIVE` only after extraction, chunking and
    embedding all succeed. A version that fails becomes `FAILED` and the
    previously `ACTIVE` version is untouched — that is the Step 8 guarantee,
    implemented as a state machine rather than as an overwrite.
    """

    PENDING = "pending"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    FAILED = "failed"


class UrlInclusion(str, enum.Enum):
    """Whether a discovered URL is wanted in the knowledge base.

    `PENDING` is the honest default for a URL that has been seen but not yet
    judged. Nothing is ever dropped on the floor: a URL that is not wanted is
    recorded `EXCLUDED` with a reason, so "why is this page not answerable?"
    has an answer in data rather than in someone's memory.
    """

    PENDING = "pending"
    INCLUDED = "included"
    EXCLUDED = "excluded"


class UrlContentKind(str, enum.Enum):
    """What a discovered URL points at.

    Separated from `content_type` because the decision that matters downstream
    is "which extractor runs", and that survives a server sending
    `application/octet-stream` for a PDF.
    """

    HTML = "html"
    PDF = "pdf"
    OTHER = "other"
    UNKNOWN = "unknown"


class ChangeCategory(str, enum.Enum):
    """What kind of change a re-crawl found.

    These are deliberately coarse. Step 6 warns against assuming every textual
    change is financially important, so the categories that *are* financially
    important — rates, fees, eligibility, effective dates — are named, and
    everything else is `EDITORIAL`. The categoriser may only promote a change
    out of `EDITORIAL` on evidence it can point at.
    """

    NEW_PAGE = "new_page"
    REMOVED_PAGE = "removed_page"
    REDIRECT_CHANGED = "redirect_changed"
    RATE_CHANGED = "rate_changed"
    FEE_CHANGED = "fee_changed"
    ELIGIBILITY_CHANGED = "eligibility_changed"
    EFFECTIVE_DATE_CHANGED = "effective_date_changed"
    TABLE_CHANGED = "table_changed"
    EDITORIAL = "editorial"


class ChangeProcessingStatus(str, enum.Enum):
    """How far a detected change has got through the pipeline."""

    DETECTED = "detected"
    INDEXED = "indexed"
    FAILED = "failed"


class RefreshTrigger(str, enum.Enum):
    """What caused a refresh run to start."""

    SCHEDULED = "scheduled"
    MANUAL_FULL = "manual_full"
    MANUAL_SELECTED = "manual_selected"
    MANUAL_RETRY = "manual_retry"


class RefreshRunStatus(str, enum.Enum):
    """Lifecycle of one batch refresh.

    `RUNNING` is not a success. Step 7 requires that an incomplete run can never
    be mistaken for a successful one, so there is no path that reports progress
    as an outcome: a run leaves `RUNNING` only by being completed, failed, or
    reaped as `INTERRUPTED` after a worker died.
    """

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class CrawlStatus(str, enum.Enum):
    """Outcome of one crawl attempt.

    The three SKIPPED variants are separate because they have different
    remedies: approve the source, wait for the rate-limit window, or change the
    crawl policy. A single `SKIPPED` would tell an operator nothing.
    """

    SUCCESS_UNCHANGED = "success_unchanged"
    SUCCESS_CHANGED = "success_changed"
    FAILED = "failed"
    SKIPPED_NOT_APPROVED = "skipped_not_approved"
    SKIPPED_RATE_LIMITED = "skipped_rate_limited"
    SKIPPED_ROBOTS = "skipped_robots"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4, nullable=False)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# --------------------------------------------------------------------------- #
# User
# --------------------------------------------------------------------------- #


class User(Base, TimestampMixin):
    """An internal user record mapped from a verified external identity.

    `(auth_issuer, auth_subject)` is the natural key and is UNIQUE. Both are
    stored exactly as they appeared in the verified JWT.

    The uniqueness constraint is **case-sensitive**, which is the entire point:
    PostgreSQL's default collation compares `user_abc` and `USER_ABC` as
    different values, so they produce two rows. Phase 0 SEC-02 collapsed them
    into one tenant. Never add `citext`, `lower()` or a functional index here.
    """

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("auth_issuer", "auth_subject", name="uq_users_issuer_subject"),
        CheckConstraint("length(auth_subject) > 0", name="ck_users_subject_not_empty"),
        CheckConstraint("length(auth_issuer) > 0", name="ck_users_issuer_not_empty"),
        Index("ix_users_auth_subject", "auth_subject"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    auth_issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    auth_subject: Mapped[str] = mapped_column(String(512), nullable=False)

    sources: Mapped[list[Source]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )
    documents: Mapped[list[Document]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        # Never render auth_subject — it is a PII-adjacent identifier (SEC-10).
        return f"User(id={self.id!s})"


# --------------------------------------------------------------------------- #
# Source
# --------------------------------------------------------------------------- #


class Source(Base, TimestampMixin):
    """A provenance record: where a document came from.

    Phase 1 scopes sources to their owner. A future phase adds an administrative
    scope for the shared, AU Bank-approved corpus; `owner_id` is non-nullable
    today so that no row can exist without a defined scope in the meantime.
    """

    __tablename__ = "sources"
    __table_args__ = (
        # A tenant cannot register the same URL twice; two tenants can.
        UniqueConstraint("owner_id", "canonical_url", name="uq_sources_owner_url"),
        # Target of the composite FKs from source_versions, crawl_runs and
        # ingestion_jobs — same pattern as documents/chunks.
        UniqueConstraint("id", "owner_id", name="uq_sources_id_owner"),
        CheckConstraint("length(title) > 0", name="ck_sources_title_not_empty"),
        CheckConstraint("crawl_frequency_hours >= 1", name="ck_sources_crawl_frequency_positive"),
        CheckConstraint(
            "current_content_hash IS NULL OR length(current_content_hash) = 64",
            name="ck_sources_current_hash_sha256",
        ),
        Index("ix_sources_owner_id", "owner_id"),
        Index("ix_sources_owner_approval", "owner_id", "approval_status"),
        Index("ix_sources_domain", "domain"),
        # Supports the scheduler's "which sources are due?" query without a
        # full scan as the registry grows.
        Index("ix_sources_crawl_due", "crawl_enabled", "is_active", "last_crawled_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    canonical_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        SAEnum(SourceType, name="source_type", native_enum=True),
        nullable=False,
        default=SourceType.OTHER,
    )
    approval_status: Mapped[ApprovalStatus] = mapped_column(
        SAEnum(ApprovalStatus, name="approval_status", native_enum=True),
        nullable=False,
        default=ApprovalStatus.PENDING,
    )

    # --- Crawl registry (Phase 2 Step 4) ---------------------------------
    # Registration domain, derived from canonical_url at creation. Stored so a
    # domain allowlist check is an indexed lookup rather than a per-row parse,
    # and so a source cannot be silently re-pointed at another domain later.
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Administrative on/off switch, independent of approval. A source may be
    # approved yet paused.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Crawling is OFF by default. Registering a source does not grant permission
    # to fetch it: that needs approval AND this flag. Two deliberate acts.
    crawl_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    crawl_frequency_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)

    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_successful_crawl_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Denormalised caches of the ACTIVE version. See the module docstring: the
    # source_versions row is authoritative, these are written in the same
    # transaction as the promotion.
    current_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    owner: Mapped[User] = relationship(back_populates="sources")
    documents: Mapped[list[Document]] = relationship(back_populates="source")
    versions: Mapped[list[SourceVersion]] = relationship(
        back_populates="source", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"Source(id={self.id!s}, type={self.source_type.value})"


# --------------------------------------------------------------------------- #
# Document
# --------------------------------------------------------------------------- #


class Document(Base, TimestampMixin):
    """An uploaded file and its processing state.

    `storage_key` is server-generated and opaque — never the user's filename.
    Phase 0 SEC-12 found Cook_GPT writing to `uploads/<secure_filename>`, so two
    tenants uploading `statement.pdf` raced on one path and could ingest each
    other's content.
    """

    __tablename__ = "documents"
    __table_args__ = (
        # Target of the composite FK from chunks. Guarantees a chunk's owner
        # always matches its document's owner.
        UniqueConstraint("id", "owner_id", name="uq_documents_id_owner"),
        UniqueConstraint("storage_key", name="uq_documents_storage_key"),
        # Same bytes, same owner, same version is a duplicate upload.
        UniqueConstraint(
            "owner_id", "content_hash", "version", name="uq_documents_owner_hash_version"
        ),
        CheckConstraint("file_size >= 0", name="ck_documents_size_non_negative"),
        CheckConstraint("version >= 1", name="ck_documents_version_positive"),
        CheckConstraint("length(content_hash) = 64", name="ck_documents_hash_sha256"),
        Index("ix_documents_owner_id", "owner_id"),
        Index("ix_documents_owner_status", "owner_id", "processing_status"),
        Index("ix_documents_source_id", "source_id"),
        Index("ix_documents_source_version_id", "source_version_id"),
        # Lookup path for duplicate/version detection during a crawl.
        Index("ix_documents_owner_hash", "owner_id", "content_hash"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    # The crawl version this document is the payload of. NULL for a direct
    # upload, which has no crawl history.
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("source_versions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )

    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    # Human-readable title: a PDF's metadata title or a web page's <title>.
    # Distinct from `original_filename`, which is what the uploader called it.
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    processing_status: Mapped[ProcessingStatus] = mapped_column(
        SAEnum(ProcessingStatus, name="processing_status", native_enum=True),
        nullable=False,
        default=ProcessingStatus.PENDING,
    )
    # Operator-facing detail for a FAILED or PROVIDER_UNAVAILABLE document.
    # Never contains document content.
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    owner: Mapped[User] = relationship(back_populates="documents")
    source: Mapped[Source | None] = relationship(
        back_populates="documents", foreign_keys=[source_id]
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"Document(id={self.id!s}, status={self.processing_status.value})"


# --------------------------------------------------------------------------- #
# Chunk
# --------------------------------------------------------------------------- #


class Chunk(Base):
    """A retrievable span of text with provenance metadata."""

    __tablename__ = "chunks"
    __table_args__ = (
        # Composite FK: a chunk's owner must equal its document's owner.
        # Makes cross-tenant association unrepresentable at the schema level.
        ForeignKeyConstraint(
            ["document_id", "owner_id"],
            ["documents.id", "documents.owner_id"],
            ondelete="CASCADE",
            name="fk_chunks_document_owner",
        ),
        UniqueConstraint("id", "owner_id", name="uq_chunks_id_owner"),
        UniqueConstraint("document_id", "chunk_index", name="uq_chunks_document_index"),
        CheckConstraint("chunk_index >= 0", name="ck_chunks_index_non_negative"),
        CheckConstraint("length(content) > 0", name="ck_chunks_content_not_empty"),
        CheckConstraint("page_number IS NULL OR page_number >= 1", name="ck_chunks_page_positive"),
        CheckConstraint("length(content_hash) = 64", name="ck_chunks_hash_sha256"),
        Index("ix_chunks_owner_id", "owner_id"),
        Index("ix_chunks_document_id", "document_id"),
        # The lookup behind section-level incremental reprocessing: find a
        # chunk from the previous version with identical content, so its vector
        # can be carried forward instead of re-embedded.
        Index("ix_chunks_owner_content_hash", "owner_id", "content_hash"),
        # Retrieval (0003). Tenant first: every query filters by owner before
        # it ranks, so this keeps a multi-tenant table from scanning another
        # tenant's rows only to discard them.
        Index("ix_chunks_owner_document", "owner_id", "document_id"),
        Index("ix_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # sha256 of the chunk text. Carried as a column rather than computed on
    # demand so incremental reprocessing is an indexed join, not a table scan
    # plus 10 000 hash computations.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # How this text was obtained: text_layer, ocr, transcription, html, csv.
    # A column rather than metadata because answer quality depends on it — OCR
    # text is less reliable than a text layer and a reader should be able to
    # filter on that.
    extraction_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # BCP-47-ish tag where detectable ("en", "hi"). NULL means "not detected",
    # never "assumed English".
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Media timestamps, in seconds from the start. Null for non-media sources.
    start_time_seconds: Mapped[float | None] = mapped_column(nullable=True)
    end_time_seconds: Mapped[float | None] = mapped_column(nullable=True)
    # `metadata` is reserved by SQLAlchemy's Declarative API, so the attribute is
    # `chunk_metadata` while the column keeps the schema-level name `metadata`.
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Full-text index of `section_title` (weight A) and `content` (weight B).
    # PostgreSQL computes it — see migration 0003. Mapped read-only so nothing
    # in the application can write it and no INSERT tries to supply it;
    # `deferred` so ordinary queries never drag a large tsvector into memory
    # for rows they are only going to read `content` from.
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR,
        # Must stay identical to migration 0003. Stated here too so the model
        # is self-describing and `create_all` would build the same column
        # rather than a plain, never-populated one.
        Computed(
            "setweight(to_tsvector('english'::regconfig, coalesce(section_title, '')), 'A') "
            "|| setweight(to_tsvector('english'::regconfig, content), 'B')",
            persisted=True,
        ),
        nullable=True,
        deferred=True,
    )

    document: Mapped[Document] = relationship(back_populates="chunks")
    embeddings: Mapped[list[Embedding]] = relationship(
        back_populates="chunk", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        # Never render `content` (SEC-10).
        return f"Chunk(id={self.id!s}, index={self.chunk_index})"


# --------------------------------------------------------------------------- #
# Embedding
# --------------------------------------------------------------------------- #


class Embedding(Base):
    """A dense vector for one chunk, under one named model.

    Three layers prevent the Phase 0 SEC-13 dimension drift:
      1. `Vector(1024)` — PostgreSQL rejects a wrong-length vector on insert.
      2. `ck_embeddings_dimension` — the recorded dimension must be 1024.
      3. The provider asserts its own output length before returning (see
         `services/embeddings/base.py`).
    """

    __tablename__ = "embeddings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["chunk_id", "owner_id"],
            ["chunks.id", "chunks.owner_id"],
            ondelete="CASCADE",
            name="fk_embeddings_chunk_owner",
        ),
        # One vector per chunk per model. Re-embedding with the same model is an
        # upsert, not a silent duplicate.
        UniqueConstraint("chunk_id", "model_name", name="uq_embeddings_chunk_model"),
        CheckConstraint(f"dimension = {BGE_M3_DIMENSION}", name="ck_embeddings_dimension"),
        CheckConstraint("length(model_name) > 0", name="ck_embeddings_model_not_empty"),
        Index("ix_embeddings_owner_id", "owner_id"),
        Index("ix_embeddings_chunk_id", "chunk_id"),
        # Approximate nearest-neighbour index for dense retrieval. The
        # operator class must match the distance the query uses:
        # `DenseRetriever` uses cosine, so an index built with
        # `vector_l2_ops` would exist, look healthy, and never be chosen —
        # the query would silently fall back to a sequential scan.
        Index(
            "ix_embeddings_vector_hnsw",
            "vector",
            postgresql_using="hnsw",
            postgresql_ops={"vector": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    chunk_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Pinned revision of the weights that produced this vector. Vectors from
    # different revisions are not comparable, so this must be recorded.
    model_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=text("true")
    )
    vector: Mapped[list[float]] = mapped_column(Vector(BGE_M3_DIMENSION), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    chunk: Mapped[Chunk] = relationship(back_populates="embeddings")

    def __repr__(self) -> str:
        return f"Embedding(id={self.id!s}, model={self.model_name}, dim={self.dimension})"


# --------------------------------------------------------------------------- #
# SourceVersion
# --------------------------------------------------------------------------- #


class SourceVersion(Base):
    """One fetched state of a source.

    The partial unique index below is the mechanism behind "a failed crawl never
    replaces the last good version". At most one row per source can be ACTIVE,
    and promotion happens only after processing succeeds. There is no code path
    that overwrites content in place — a new state is always a new row.
    """

    __tablename__ = "source_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            ondelete="CASCADE",
            name="fk_source_versions_source_owner",
        ),
        UniqueConstraint("id", "owner_id", name="uq_source_versions_id_owner"),
        UniqueConstraint("source_id", "version_number", name="uq_source_versions_source_number"),
        CheckConstraint("version_number >= 1", name="ck_source_versions_number_positive"),
        CheckConstraint("length(content_hash) = 64", name="ck_source_versions_hash_sha256"),
        # At most one ACTIVE version per source. Enforced by PostgreSQL, so two
        # concurrent crawls cannot both promote. The predicate uses the stored
        # enum label, which SQLAlchemy writes as the member NAME.
        Index(
            "uq_source_versions_one_active",
            "source_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_source_versions_owner_id", "owner_id"),
        Index("ix_source_versions_source_id", "source_id"),
        Index("ix_source_versions_content_hash", "source_id", "content_hash"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # sha256 of the *normalised* content, not the raw bytes. Raw bytes change on
    # every fetch for pages carrying a timestamp or a CSRF token, which would
    # make every crawl look like a change and re-embed the whole corpus.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[VersionStatus] = mapped_column(
        SAEnum(VersionStatus, name="version_status", native_enum=True),
        nullable=False,
        default=VersionStatus.PENDING,
    )

    # The document holding this version's payload. Nullable because the version
    # row is created before the document is stored.
    document_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    fetched_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Date the content itself says it takes effect ("w.e.f. 1 April 2026"),
    # where a parser can find one. Distinct from fetched_at.
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    source: Mapped[Source] = relationship(back_populates="versions")

    def __repr__(self) -> str:
        return f"SourceVersion(id={self.id!s}, n={self.version_number}, status={self.status.value})"


# --------------------------------------------------------------------------- #
# CrawlRun
# --------------------------------------------------------------------------- #


class CrawlRun(Base):
    """One crawl attempt and its outcome.

    Recorded for every attempt including skips, so "why has this source not
    updated?" is answerable from data rather than from logs.
    """

    __tablename__ = "crawl_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            ondelete="CASCADE",
            name="fk_crawl_runs_source_owner",
        ),
        Index("ix_crawl_runs_owner_id", "owner_id"),
        Index("ix_crawl_runs_source_started", "source_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    status: Mapped[CrawlStatus] = mapped_column(
        SAEnum(CrawlStatus, name="crawl_status", native_enum=True), nullable=False
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bytes_fetched: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Operator-facing. Never contains fetched page content.
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"CrawlRun(id={self.id!s}, status={self.status.value})"


# --------------------------------------------------------------------------- #
# DiscoveredUrl
# --------------------------------------------------------------------------- #


class DiscoveredUrl(Base, TimestampMixin):
    """One URL the discovery pass has seen, wanted or not.

    This is the *inventory*, and it is deliberately a different table from
    `sources`. A `Source` is something an administrator approved and AUra is
    allowed to fetch; a `DiscoveredUrl` is something that merely exists. Keeping
    them apart is what lets the five populations Step 2 asks for stay
    distinguishable — discovered, relevant, approved, crawled, indexed — instead
    of collapsing into one ambiguous "source" count.

    `source_id` is the join between the two and is null until a URL is promoted,
    so "approved" is never inferred from the inventory's own columns.
    """

    __tablename__ = "discovered_urls"
    __table_args__ = (
        # Same shape as sources: one tenant cannot hold a canonical URL twice,
        # two tenants can hold it independently.
        UniqueConstraint("owner_id", "canonical_url", name="uq_discovered_urls_owner_canonical"),
        CheckConstraint(
            "content_hash IS NULL OR length(content_hash) = 64",
            name="ck_discovered_urls_hash_sha256",
        ),
        # An exclusion without a reason is exactly the silent discard Step 2
        # forbids, so the database refuses to store one.
        CheckConstraint(
            "inclusion <> 'EXCLUDED' OR exclusion_reason IS NOT NULL",
            name="ck_discovered_urls_exclusion_has_reason",
        ),
        CheckConstraint(
            "priority >= 0 AND priority <= 100", name="ck_discovered_urls_priority_range"
        ),
        CheckConstraint("failure_count >= 0", name="ck_discovered_urls_failure_count"),
        CheckConstraint("discovery_depth >= 0", name="ck_discovered_urls_depth_non_negative"),
        Index("ix_discovered_urls_depth", "owner_id", "discovery_depth"),
        Index("ix_discovered_urls_owner_id", "owner_id"),
        Index("ix_discovered_urls_owner_inclusion", "owner_id", "inclusion"),
        Index("ix_discovered_urls_category", "owner_id", "page_category"),
        Index("ix_discovered_urls_source_id", "source_id"),
        # Drives "what should this refresh fetch next?" — included URLs in
        # priority order, cheapest-first on the last attempt.
        Index(
            "ix_discovered_urls_crawl_queue",
            "owner_id",
            "inclusion",
            "priority",
            "last_crawl_attempt_at",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    # --- identity -------------------------------------------------------- #
    # All three are kept because they answer different questions: what the
    # sitemap said, where we actually landed, and what the page calls itself.
    original_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    final_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    canonical_url: Mapped[str] = mapped_column(String(2048), nullable=False)

    # --- discovery ------------------------------------------------------- #
    discovery_method: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The page this URL was found on, for link- and PDF-discovered URLs. Null
    #: for sitemap entries, which have no referrer.
    discovered_from_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    #: Link-hops from a seed. 0 for sitemap and search hits, which are seeds by
    #: definition; n+1 for a URL found on a page at depth n. The per-run URL cap
    #: bounds how *much* a crawl does, but only this bounds how *far* it wanders
    #: from the pages it was pointed at.
    discovery_depth: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    first_discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # --- classification -------------------------------------------------- #
    page_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_kind: Mapped[UrlContentKind] = mapped_column(
        SAEnum(UrlContentKind, name="url_content_kind", native_enum=True),
        nullable=False,
        default=UrlContentKind.UNKNOWN,
    )
    inclusion: Mapped[UrlInclusion] = mapped_column(
        SAEnum(UrlInclusion, name="url_inclusion", native_enum=True),
        nullable=False,
        default=UrlInclusion.PENDING,
    )
    #: Why this URL was proposed, or why it was not. Free text written by the
    #: classifier, never by a user.
    inclusion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclusion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclusion_class: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: 0 is crawled first. Derived from the Step 3 priority list.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50)

    # --- observed state -------------------------------------------------- #
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_crawl_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_successful_crawl_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # --- promotion ------------------------------------------------------- #
    #: Set when this URL becomes a registered source. Null means "inventory
    #: only" — never fetched, never approved.
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("sources.id", ondelete="SET NULL"),
        nullable=True,
    )

    def __repr__(self) -> str:
        # URL omitted: inventory rows are logged in bulk and a URL is the one
        # field here that is worth keeping out of a log line by default.
        return f"DiscoveredUrl(id={self.id!s}, inclusion={self.inclusion.value})"


# --------------------------------------------------------------------------- #
# RefreshRun
# --------------------------------------------------------------------------- #


class RefreshRun(Base):
    """One batch refresh of the corpus, scheduled or operator-triggered.

    `CrawlRun` already records *per-source* attempts. This is the level above:
    the thing an operator means by "last night's crawl". Both exist because
    "which page failed?" and "did the refresh finish?" are different questions
    and conflating them is how an incomplete run gets reported as a success.

    The partial unique index on `status = 'RUNNING'` is the concurrency control
    Step 7 asks for: PostgreSQL, not application code, refuses a second
    simultaneous run.
    """

    __tablename__ = "refresh_runs"
    __table_args__ = (
        # At most one run in flight, enforced by the database so two workers
        # racing cannot both win. Matches the predicate style used by
        # uq_source_versions_one_active: the stored label is the member NAME.
        Index(
            "uq_refresh_runs_one_running",
            "owner_id",
            unique=True,
            postgresql_where=text("status = 'RUNNING'"),
        ),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_refresh_runs_finished_after_started",
        ),
        Index("ix_refresh_runs_owner_started", "owner_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    trigger: Mapped[RefreshTrigger] = mapped_column(
        SAEnum(RefreshTrigger, name="refresh_trigger", native_enum=True), nullable=False
    )
    status: Mapped[RefreshRunStatus] = mapped_column(
        SAEnum(RefreshRunStatus, name="refresh_run_status", native_enum=True),
        nullable=False,
        default=RefreshRunStatus.RUNNING,
    )
    #: Subject of the administrator who pressed the button; null when the
    #: scheduler started it. Recorded so a manual refresh is attributable.
    triggered_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Updated as the run progresses. Lets a stalled run be told apart from a
    #: slow one, and lets the reaper find runs whose worker died.
    heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # --- counters (Step 7) ------------------------------------------------ #
    urls_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    urls_eligible: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    urls_crawled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    urls_changed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    urls_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    urls_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pdfs_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pdfs_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    #: Operator-facing summary. Never contains fetched page content.
    failure_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"RefreshRun(id={self.id!s}, status={self.status.value})"


# --------------------------------------------------------------------------- #
# ContentChange
# --------------------------------------------------------------------------- #


class ContentChange(Base):
    """A difference between two versions of the same source.

    Kept forever. Step 6 requires enough history to explain which source backed
    an answer, and a change log that is pruned cannot do that. The row points at
    two `source_versions` rows rather than storing the content, so the evidence
    is the version history itself.
    """

    __tablename__ = "content_changes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            ondelete="CASCADE",
            name="fk_content_changes_source_owner",
        ),
        Index("ix_content_changes_owner_detected", "owner_id", "detected_at"),
        Index("ix_content_changes_source", "source_id", "detected_at"),
        Index("ix_content_changes_category", "owner_id", "category"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    refresh_run_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    #: Null for a first version or a newly discovered page — there is nothing
    #: to compare against, and inventing one would misreport a new page as a
    #: change.
    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    new_version_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    category: Mapped[ChangeCategory] = mapped_column(
        SAEnum(ChangeCategory, name="change_category", native_enum=True), nullable=False
    )
    #: Whether this change reached the version that retrieval actually serves.
    #: A change detected on a version that failed to index is still recorded,
    #: but it did not affect what users are answered from.
    affects_retrieval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processing_status: Mapped[ChangeProcessingStatus] = mapped_column(
        SAEnum(ChangeProcessingStatus, name="change_processing_status", native_enum=True),
        nullable=False,
        default=ChangeProcessingStatus.DETECTED,
    )

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    #: Structured evidence for the category — which numbers moved, which
    #: headings appeared. Never the page text itself.
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    def __repr__(self) -> str:
        return f"ContentChange(id={self.id!s}, category={self.category.value})"


# --------------------------------------------------------------------------- #
# IngestionJob
# --------------------------------------------------------------------------- #


class IngestionJob(Base, TimestampMixin):
    """A unit of background work.

    This row — not the broker — is the source of truth. Redis is a dispatch
    mechanism; if it loses a message the job is still here, still `QUEUED`, and
    still recoverable. The inverse design (broker as truth) is what makes queue
    outages silently lose work.

    `idempotency_key` is what makes re-submission safe: the same key returns the
    existing job rather than creating a second one, so a client retrying a
    timed-out request does not double-process a document.
    """

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "owner_id"],
            ["documents.id", "documents.owner_id"],
            ondelete="CASCADE",
            name="fk_ingestion_jobs_document_owner",
        ),
        ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            ondelete="CASCADE",
            name="fk_ingestion_jobs_source_owner",
        ),
        UniqueConstraint("id", "owner_id", name="uq_ingestion_jobs_id_owner"),
        UniqueConstraint("owner_id", "idempotency_key", name="uq_ingestion_jobs_owner_idempotency"),
        CheckConstraint("attempts >= 0", name="ck_ingestion_jobs_attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="ck_ingestion_jobs_max_attempts_positive"),
        # A job must target exactly one thing. Prevents a malformed row that
        # the worker would have to guess about.
        CheckConstraint(
            "(document_id IS NOT NULL)::int + (source_id IS NOT NULL)::int = 1",
            name="ck_ingestion_jobs_single_target",
        ),
        Index("ix_ingestion_jobs_owner_id", "owner_id"),
        Index("ix_ingestion_jobs_owner_status", "owner_id", "status"),
        Index("ix_ingestion_jobs_document_id", "document_id"),
        Index("ix_ingestion_jobs_source_id", "source_id"),
        Index("ix_ingestion_jobs_status_retry", "status", "next_retry_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_type: Mapped[JobType] = mapped_column(
        SAEnum(JobType, name="job_type", native_enum=True), nullable=False
    )
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, name="job_status", native_enum=True),
        nullable=False,
        default=JobStatus.PENDING,
    )

    document_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    # Operator-facing summary of the most recent failure. Never document text.
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Broker-assigned id, for correlating with worker logs. Not authoritative.
    broker_task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    errors: Mapped[list[ProcessingError]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def attempts_remaining(self) -> int:
        return max(0, self.max_attempts - self.attempts)

    def __repr__(self) -> str:
        return (
            f"IngestionJob(id={self.id!s}, type={self.job_type.value}, "
            f"status={self.status.value})"
        )


# --------------------------------------------------------------------------- #
# ProcessingError
# --------------------------------------------------------------------------- #


class ProcessingError(Base):
    """One recorded failure, kept per attempt.

    A job's `last_error` is overwritten each attempt; this table keeps the full
    history. "It failed three times for three different reasons" is a different
    problem from "it failed three times for the same reason", and only the
    history can tell them apart.
    """

    __tablename__ = "processing_errors"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "owner_id"],
            ["ingestion_jobs.id", "ingestion_jobs.owner_id"],
            ondelete="CASCADE",
            name="fk_processing_errors_job_owner",
        ),
        CheckConstraint("attempt >= 1", name="ck_processing_errors_attempt_positive"),
        Index("ix_processing_errors_owner_id", "owner_id"),
        Index("ix_processing_errors_job_id", "job_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    # Which phase failed: queue, fetch, extract, chunk, embed, persist.
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    # Safe, operator-facing text. Exception type names and our own messages
    # only — never raw document or page content (SEC-10).
    message: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    job: Mapped[IngestionJob] = relationship(back_populates="errors")

    def __repr__(self) -> str:
        return f"ProcessingError(job={self.job_id!s}, stage={self.stage}, attempt={self.attempt})"


# --------------------------------------------------------------------------- #
# Conversations
# --------------------------------------------------------------------------- #


class Conversation(Base, TimestampMixin):
    """One chat thread belonging to exactly one tenant.

    Tenancy is structural, following the same pattern as `Document`/`Chunk`:
    `(id, owner_id)` is UNIQUE so that `ConversationMessage` can carry a
    composite foreign key. A message whose `owner_id` disagrees with its
    conversation's is rejected by PostgreSQL, not by a predicate someone has
    to remember to write.

    `archived_at` rather than a row delete is the default lifecycle. A banking
    conversation is a record of what the bank told someone, and a user who
    archives a thread by accident should not destroy that. Hard deletion is
    offered separately and is explicit.
    """

    __tablename__ = "conversations"
    __table_args__ = (
        # Target of the composite FK from conversation_messages.
        UniqueConstraint("id", "owner_id", name="uq_conversations_id_owner"),
        CheckConstraint("length(title) > 0", name="ck_conversations_title_not_empty"),
        CheckConstraint("length(title) <= 200", name="ck_conversations_title_length"),
        Index("ix_conversations_owner_id", "owner_id"),
        # The sidebar query: a tenant's live threads, most recent first.
        Index(
            "ix_conversations_owner_active",
            "owner_id",
            "archived_at",
            "updated_at",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    #: Derived from the first question, or set by the user. Never generated by
    #: a model — this phase adds no summarisation.
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConversationMessage.created_at",
    )

    def __repr__(self) -> str:
        # Never render the title — a banking question can carry personal
        # detail, and a repr reaches logs and tracebacks (SEC-10).
        return f"Conversation(id={self.id!s}, messages={len(self.messages)})"


class ConversationMessage(Base):
    """One turn. A user question, or the assistant result that answered it.

    `payload` holds the full `AssistantResponse` as it was returned, so a
    reloaded conversation renders exactly what the user saw — claims,
    citations, comparison cells, calculation figures and abstention states
    included. It is written from the API's own JSON serialisation, which emits
    `Decimal` as a **string**: an instalment must survive a round trip through
    storage without ever becoming a float.

    What is deliberately absent: tokens, headers, credentials, and any
    account or transaction detail. Account-specific questions never reach a
    workflow that produces one, and the payload is a projection of a response
    AUra itself composed from approved documents.
    """

    __tablename__ = "conversation_messages"
    __table_args__ = (
        # The structural tenant guarantee: a message cannot be attached to
        # another tenant's conversation, whatever the application does.
        ForeignKeyConstraint(
            ["conversation_id", "owner_id"],
            ["conversations.id", "conversations.owner_id"],
            ondelete="CASCADE",
            name="fk_conversation_messages_conversation_owner",
        ),
        CheckConstraint("length(content) <= 8000", name="ck_conversation_messages_content_length"),
        # Idempotency: a retried submission carries the same client key and
        # must not produce a second turn. `role` is part of the key because
        # one submission legitimately writes *two* rows — the question and
        # the answer — and a two-column constraint would reject the pair it
        # exists to protect. What it forbids is a second question, or a
        # second answer, under the same key. Scoped to the conversation so
        # two tenants cannot collide; NULL stays unconstrained.
        UniqueConstraint(
            "conversation_id",
            "client_message_id",
            "role",
            name="uq_conversation_messages_client_id",
        ),
        # Target of the composite FK from `answer_feedback`, so that a piece
        # of feedback cannot be attached to another tenant's message. Same
        # structural pattern as `conversations` → `conversation_messages`.
        UniqueConstraint("id", "owner_id", name="uq_conversation_messages_id_owner"),
        Index("ix_conversation_messages_owner_id", "owner_id"),
        Index("ix_conversation_messages_conversation", "conversation_id", "created_at"),
        # Analytics scans group persisted answers by outcome over a time
        # window. Without this the dashboard sequentially scans every message
        # a tenant has ever sent on each refresh.
        Index("ix_conversation_messages_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    role: Mapped[MessageRole] = mapped_column(
        SAEnum(MessageRole, name="message_role", native_enum=True),
        nullable=False,
    )
    #: The question, or the assistant's prose. Bounded by a CHECK as well as by
    #: the request schema, so a direct writer cannot store an unbounded blob.
    content: Mapped[str] = mapped_column(Text, nullable=False)

    #: Which workflow ran, and how it ended. Null on a user turn. Stored as
    #: plain strings rather than the enums so that a future intent does not
    #: require a migration to read old rows back.
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)

    #: The full structured response. Null on a user turn.
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    #: Client-supplied idempotency key for the submission that produced this
    #: turn. Both messages of one turn share it.
    client_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: Wall-clock milliseconds the assistant took to produce this turn, server
    #: side. Null on a user turn, and null on any answer stored before this
    #: column existed — which is why the analytics layer reports the sample
    #: size alongside every percentile rather than implying it covers
    #: everything.
    #:
    #: Persisted rather than held in a process-local histogram because the
    #: dashboard must survive a restart, and because a percentile over three
    #: answers is a number an operator needs to be told not to trust.
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    #: `clock_timestamp()`, not `now()`. `now()` is the *transaction* start
    #: time, so a question and the answer written beside it in one transaction
    #: received an identical timestamp and the transcript order fell back to a
    #: random UUID — the reply could sort above the question it answered.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")

    def __repr__(self) -> str:
        # Never render content (SEC-10).
        return f"ConversationMessage(id={self.id!s}, role={self.role.value})"


# --------------------------------------------------------------------------- #
# Feedback
# --------------------------------------------------------------------------- #


class AnswerFeedback(Base, TimestampMixin):
    """One tenant's verdict on one assistant turn.

    Tenancy is structural, not a predicate: the composite foreign key to
    `(conversation_messages.id, owner_id)` means PostgreSQL rejects feedback
    attached to another tenant's message. An attacker who guesses a message id
    gets a foreign-key violation, not someone else's row.

    **One row per message per tenant**, enforced by a unique constraint. That
    is what stops a client retrying a submission from accumulating records:
    a second submission updates the first rather than inserting beside it,
    which also gives correction and withdrawal for free.

    `withdrawn_at` rather than a delete. Feedback is evidence about how the
    product behaved on a date, and a withdrawn verdict should stop counting
    without erasing the fact that it was given.

    What this is NOT
    ----------------
    Not training data, and not banking content. Nothing here feeds retrieval,
    generation or the corpus. A user who marks a wrong answer "helpful" does
    not make it true, and a user who writes "the fee is actually 250" has not
    published a rate. Feedback routes to a human reviewing a queue; it is
    never read back into an answer.
    """

    __tablename__ = "answer_feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["message_id", "owner_id"],
            ["conversation_messages.id", "conversation_messages.owner_id"],
            ondelete="CASCADE",
            name="fk_answer_feedback_message_owner",
        ),
        # The duplicate-submission guard. Scoped by owner as well as message
        # so the constraint reads correctly even though the FK already ties
        # the two together.
        UniqueConstraint("message_id", "owner_id", name="uq_answer_feedback_message_owner"),
        CheckConstraint("length(comment) <= 1000", name="ck_answer_feedback_comment_length"),
        Index("ix_answer_feedback_owner_id", "owner_id"),
        # The admin aggregate: counts by rating and reason over a window.
        Index("ix_answer_feedback_created", "created_at"),
        Index("ix_answer_feedback_rating", "rating", "reason"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    message_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    #: Denormalised so the admin queue can group by thread without a join
    #: back through messages. Not a foreign key on its own; the composite FK
    #: above already guarantees the message belongs to this tenant.
    conversation_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)

    rating: Mapped[FeedbackRating] = mapped_column(
        SAEnum(FeedbackRating, name="feedback_rating", native_enum=True), nullable=False
    )
    reason: Mapped[FeedbackReason | None] = mapped_column(
        SAEnum(FeedbackReason, name="feedback_reason", native_enum=True), nullable=True
    )
    #: Free text, bounded and **credential-screened before it is stored**.
    #: A comment box on a banking product is where someone pastes an OTP.
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: What the answer looked like when it was judged. Snapshotted rather than
    #: joined, because the point of feedback is "this answer, on this day" —
    #: a later re-crawl changes the live answer and must not retroactively
    #: change what a user was complaining about.
    answer_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    answer_intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    answer_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: Source versions the judged answer actually cited. The link Request W
    #: asks for: it makes "which document version was wrong" answerable even
    #: after that version is superseded.
    cited_source_version_ids: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    #: Withdrawn feedback stops counting but is not erased.
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        # Never render the comment (SEC-10): it is user free text.
        return f"AnswerFeedback(message={self.message_id!s}, rating={self.rating.value})"


# --------------------------------------------------------------------------- #
# Embeddable widget (Request X)
# --------------------------------------------------------------------------- #


class Widget(Base, TimestampMixin):
    """A registered embeddable assistant belonging to exactly one tenant.

    `public_id` is the value a customer pastes into their HTML. It is public by
    definition — it travels in a URL path so that a CORS preflight, which
    carries no body, can still resolve the allowed origins. Everything that
    follows from that is a deliberate consequence:

    * **A public id is an identifier, not a credential.** It names a widget; it
      does not prove anything. Possession of one grants an anonymous,
      origin-checked, rate-limited, short-lived session scoped to a throwaway
      user, and nothing else. See `docs/widget-security.md`.
    * **It leaks nothing about the tenant.** Ids are random, not derived from
      the owner, and the lookup returns an identical 404 for "no such widget",
      "revoked" and "inactive", so enumeration cannot distinguish a real
      tenant's disabled widget from a value nobody ever registered.

    `allowed_origins` is the list of scheme+host+port values permitted to open
    a session. It is checked against the `Origin` header, which a browser sets
    and page JavaScript cannot forge. It is **not** treated as authentication:
    a non-browser client can send any Origin it likes, so the origin check is a
    deployment guard-rail and the session token is the thing that carries
    authority.
    """

    __tablename__ = "widgets"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_widgets_public_id"),
        CheckConstraint("length(public_id) >= 16", name="ck_widgets_public_id_length"),
        CheckConstraint("length(name) > 0", name="ck_widgets_name_not_empty"),
        Index("ix_widgets_owner_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    #: The embed id. Random, URL-safe, never derived from the owner.
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Operator-facing label. Never rendered in the widget.
    name: Mapped[str] = mapped_column(String(120), nullable=False)

    #: Exact origins ("https://example.com"), already normalised on write.
    allowed_origins: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    #: Customer-controlled presentation only. The platform-enforced half of the
    #: configuration is not stored here and cannot be overridden from it --
    #: citations, grounding, abstention and the disclaimer are not options.
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    #: Revocation is a timestamp rather than a delete: a widget id that was
    #: once live may still be embedded on pages the tenant does not control,
    #: and those requests should be refused rather than 404 for a new reason.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def is_live(self) -> bool:
        return self.revoked_at is None

    def __repr__(self) -> str:
        # The public id is not secret, but it is still an identifier tied to a
        # tenant; keep it out of logs by default (SEC-10).
        return f"Widget(id={self.id!s}, live={self.is_live})"
