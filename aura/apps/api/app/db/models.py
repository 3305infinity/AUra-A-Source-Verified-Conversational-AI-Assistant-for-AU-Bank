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
