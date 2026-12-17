"""Application configuration.

Every setting is environment-driven and validated at import time by Pydantic.

Three Phase 0 findings are closed structurally here rather than by convention:

* **SEC-08 (wildcard CORS).** `cors_origins` has no wildcard fallback. An empty
  allowlist means *no* browser origin is permitted, and `"*"` is rejected
  outright in production.
* **SEC-13 (dimension drift).** `embedding_dimension` is fixed at 1024 and
  cross-checked against the provider at load time. There is no "default that
  disagrees with the deployed config".
* **SEC-09 / test bypass.** `auth_test_override_enabled` cannot coexist with
  `AURA_ENV=production`; the validator raises and the process refuses to start.

The guiding rule is *fail closed*: a missing or ambiguous setting must make the
application refuse to serve, never quietly serve something less safe.
"""

from __future__ import annotations

import enum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# The dense dimension of BAAI/bge-m3. Declared as a module constant rather than
# a bare literal so that the schema, the provider and the settings all reference
# one definition. Changing this requires re-embedding the entire corpus.
BGE_M3_DIMENSION = 1024


class Environment(str, enum.Enum):
    development = "development"
    test = "test"
    production = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AURA_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ---------------------------------------------------------
    env: Environment = Environment.development
    app_name: str = "aura-api"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_bodies: bool = False

    # --- Database ------------------------------------------------------------
    database_url: str = "postgresql+asyncpg://aura:aura_local_dev_password@localhost:5433/aura"
    test_database_url: str = (
        "postgresql+asyncpg://aura:aura_local_dev_password@localhost:5433/aura_test"
    )
    db_pool_size: Annotated[int, Field(ge=1, le=100)] = 5
    db_max_overflow: Annotated[int, Field(ge=0, le=100)] = 10
    db_echo: bool = False

    # --- CORS ----------------------------------------------------------------
    # NoDecode: without it, pydantic-settings tries to JSON-decode this value
    # from the environment before any validator runs, so the plain
    # comma-separated form documented in .env.example would fail to parse.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Clerk ---------------------------------------------------------------
    clerk_issuer: str = ""
    clerk_jwks_url: str = ""
    clerk_audience: str = ""
    clerk_jwks_cache_ttl: Annotated[int, Field(ge=0, le=86400)] = 600
    clerk_jwks_min_refresh_interval: Annotated[int, Field(ge=0, le=3600)] = 30
    clerk_jwks_timeout: Annotated[float, Field(gt=0, le=60)] = 5.0
    clerk_leeway: Annotated[int, Field(ge=0, le=300)] = 10

    # --- Test-only auth override ---------------------------------------------
    auth_test_override_enabled: bool = False
    auth_test_override_secret: str = ""

    # --- Administrators ------------------------------------------------------
    # Who may approve a source for crawling. Entries are "issuer|subject",
    # matched against the verified JWT claims exactly as they were verified.
    #
    # Deliberately NOT a column on `users`. Approval authority that lives in the
    # database is authority the API can write to: anyone who reaches a SQL
    # injection, a mass-assignment bug or a stolen session could grant it to
    # themselves. Here, becoming an administrator requires editing the server's
    # configuration and restarting it — something no API request can do.
    #
    # Empty by default, so a fresh deployment has no administrators and nothing
    # can be approved until an operator makes a deliberate choice.
    admin_subjects: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Uploads -------------------------------------------------------------
    storage_root: Path = Path("./var/storage")
    max_upload_bytes: Annotated[int, Field(ge=1024, le=1_073_741_824)] = 26_214_400
    max_request_bytes: Annotated[int, Field(ge=1024, le=67_108_864)] = 1_048_576
    max_media_upload_bytes: Annotated[int, Field(ge=1024, le=5_368_709_120)] = 209_715_200

    # --- Embeddings ----------------------------------------------------------
    embedding_provider: Literal["fake", "bge_m3"] = "fake"
    embedding_model_name: str = "BAAI/bge-m3"
    embedding_model_revision: str = "5617a9f61b028005a4858fdac845db406aefb181"
    embedding_dimension: Annotated[int, Field(ge=1, le=16384)] = BGE_M3_DIMENSION
    embedding_device: Literal["cpu", "cuda", "mps", "auto"] = "cpu"
    embedding_batch_size: Annotated[int, Field(ge=1, le=512)] = 16
    embedding_max_input_chars: Annotated[int, Field(ge=1, le=1_000_000)] = 8192
    embedding_normalize: bool = True
    embedding_allow_download: bool = False

    # --- Transcription -------------------------------------------------------
    asr_provider: Literal["disabled", "mock", "local_whisper"] = "disabled"
    asr_local_model: str = "small"
    asr_local_device: Literal["cpu", "cuda", "auto"] = "cpu"
    asr_local_compute_type: str = "int8"
    asr_max_duration_seconds: Annotated[int, Field(ge=1, le=86400)] = 3600
    # Wall-clock ceiling for one transcription. Whisper on CPU runs slower than
    # real time, so a long recording can occupy a worker for far longer than
    # its own duration; without this a single file can starve the queue.
    asr_timeout_seconds: Annotated[int, Field(ge=10, le=86400)] = 1800
    # Optional ISO-639-1 override ("en", "hi"). None means Whisper detects the
    # language itself, which is right for a mixed-language corpus. Set it only
    # when the content is known to be one language — detection occasionally
    # mislabels short or noisy clips, and a wrong label costs retrieval quality.
    asr_language: str | None = None
    # Batched inference trades memory for throughput. 0 keeps the sequential
    # path, which is the safer default on a shared worker; raise it only where
    # the memory headroom has actually been measured.
    asr_batch_size: Annotated[int, Field(ge=0, le=32)] = 0
    # Pin the model snapshot the way embeddings pin theirs. None accepts
    # whatever is cached, which is fine locally and not fine in production.
    asr_local_model_revision: str | None = None
    # Mirrors `embedding_allow_download`. False means a missing model is an
    # error telling the operator to run the downloader, never a silent fetch
    # during a job or at API startup.
    asr_allow_download: bool = False

    # --- OCR -----------------------------------------------------------------
    ocr_provider: Literal["disabled", "tesseract"] = "disabled"
    ocr_tesseract_cmd: str = ""
    ocr_languages: str = "eng+hin"

    # --- Chunking ------------------------------------------------------------
    chunk_size: Annotated[int, Field(ge=100, le=20000)] = 1200
    chunk_overlap: Annotated[int, Field(ge=0, le=5000)] = 150
    chunk_min_chars: Annotated[int, Field(ge=0, le=1000)] = 50

    # --- Background jobs (Phase 2) -------------------------------------------
    # celery   — real queue, dedicated worker process.
    # inline   — run the job synchronously inside the request. Development and
    #            tests only; forbidden in production because Step 2's whole
    #            point is that parsing and embedding must not block a request.
    # disabled — accept and persist jobs but never dispatch them. For a
    #            deployment that only wants manual/CLI processing.
    job_queue: Literal["celery", "inline", "disabled"] = "celery"
    redis_url: str = "redis://localhost:6380/0"
    # Default to redis_url when blank; see `effective_broker_url`.
    celery_broker_url: str = ""
    celery_result_backend: str = ""
    celery_task_queue: str = "aura-ingestion"
    job_max_attempts: Annotated[int, Field(ge=1, le=10)] = 3
    job_retry_backoff_seconds: Annotated[int, Field(ge=1, le=3600)] = 60
    job_retry_backoff_max_seconds: Annotated[int, Field(ge=1, le=86400)] = 3600
    # Hard ceiling on one job. Beyond this the worker is assumed wedged.
    job_soft_time_limit_seconds: Annotated[int, Field(ge=30, le=86400)] = 1800
    job_time_limit_seconds: Annotated[int, Field(ge=60, le=90000)] = 2100

    # --- Crawling (Phase 2) ---------------------------------------------------
    # Path to the approved-source allowlist. A missing file means an EMPTY
    # allowlist, so nothing is crawlable — never "allow everything".
    crawl_allowlist_path: Path = Path("./config/approved_sources.yaml")
    crawl_user_agent: str = "AUraBot/0.2 (+https://www.aubank.in; AU Bank knowledge ingestion)"
    crawl_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 20.0
    crawl_connect_timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 5.0
    crawl_max_redirects: Annotated[int, Field(ge=0, le=10)] = 3
    crawl_max_response_bytes: Annotated[int, Field(ge=1024, le=268_435_456)] = 10_485_760
    # Minimum gap between two fetches of the same domain, in seconds.
    crawl_min_interval_seconds: Annotated[float, Field(ge=0, le=3600)] = 2.0
    crawl_respect_robots: bool = True
    crawl_default_frequency_hours: Annotated[int, Field(ge=1, le=8760)] = 24
    # Rendering is a separate, explicit capability. `disabled` is the default;
    # Playwright is a large install and a headless browser is extra attack
    # surface, so it is opt-in per deployment.
    web_render_provider: Literal["disabled", "playwright"] = "disabled"
    web_render_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 30.0

    # --- Retrieval (Phase 3) --------------------------------------------------
    # Text-search configuration baked into `chunks.search_vector`. Changing it
    # requires a migration, not a restart: the stored tsvectors must be
    # rebuilt for a new value to mean anything. Declared here so application
    # queries build their tsquery with the same configuration the column was
    # written with — a mismatch silently returns nothing.
    retrieval_fts_config: str = "english"
    # How many candidates each retriever contributes before fusion. Wider than
    # the final count on purpose: fusion can only rank what it is given, and a
    # chunk that neither retriever surfaced is unrecoverable downstream.
    retrieval_keyword_candidates: Annotated[int, Field(ge=1, le=500)] = 50
    retrieval_dense_candidates: Annotated[int, Field(ge=1, le=500)] = 50
    # RRF's k. Larger values flatten the contribution of rank position, so a
    # result ranked 1st by one retriever counts less decisively. 60 is the
    # value from the original Cormack et al. paper and a reasonable default;
    # it has not been tuned against an AU Bank corpus, because there is none.
    retrieval_rrf_k: Annotated[int, Field(ge=1, le=1000)] = 60
    # How many fused candidates are handed to the reranker. Reranking is the
    # expensive stage — a cross-encoder scores every (query, chunk) pair — so
    # this bounds latency directly.
    retrieval_rerank_candidates: Annotated[int, Field(ge=1, le=200)] = 20
    # How many results the caller actually gets.
    retrieval_top_k: Annotated[int, Field(ge=1, le=100)] = 10
    retrieval_max_query_chars: Annotated[int, Field(ge=1, le=4096)] = 512

    # --- Reranking (Phase 3) --------------------------------------------------
    # `disabled` is the default because the weights are a separate ~2.2 GB
    # download that is not present on a fresh machine. An absent model must
    # never silently degrade into "RRF scores relabelled as reranker scores";
    # with `disabled`, results carry no reranker score at all and say so.
    reranker_provider: Literal["disabled", "cross_encoder"] = "disabled"
    reranker_model_name: str = "BAAI/bge-reranker-v2-m3"
    # Pin for the same reason embeddings are pinned: scores from different
    # revisions are not comparable across a re-index.
    reranker_model_revision: str | None = None
    reranker_device: Literal["cpu", "cuda"] = "cpu"
    reranker_batch_size: Annotated[int, Field(ge=1, le=128)] = 8
    reranker_max_length: Annotated[int, Field(ge=64, le=8192)] = 512
    # Never download inside the API or a worker. Fetch deliberately with
    # `python scripts/download_model.py --reranker`.
    reranker_allow_download: bool = False

    # --- Evidence sufficiency (Phase 3) ---------------------------------------
    # UNCALIBRATED. These are structural defaults, not measured thresholds:
    # no authorised AU Bank corpus exists to calibrate them against, and a
    # number tuned on synthetic fixtures would be a number tuned on nothing.
    # They are deliberately permissive so that abstention is driven by the
    # absence of evidence rather than by an invented cut-off. See
    # docs/retrieval.md before changing them.
    evidence_min_results: Annotated[int, Field(ge=0, le=100)] = 1
    # Minimum fused score for a result to count as evidence at all.
    evidence_min_rrf_score: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0
    # Minimum cosine similarity for a dense hit to count as strong evidence.
    evidence_min_dense_similarity: Annotated[float, Field(ge=-1.0, le=1.0)] = 0.35
    # Below this, evidence exists but is reported as weak rather than treated
    # as an answer.
    evidence_weak_dense_similarity: Annotated[float, Field(ge=-1.0, le=1.0)] = 0.50

    # --- Answer generation (Request N) ----------------------------------------
    # disabled | extractive | mock.
    #
    # `disabled` is the default: generation off, retrieval still works, and the
    # response says so rather than composing anything.
    #
    # `extractive` answers by quoting the highest-scoring evidence sentences
    # verbatim. It cannot fabricate a figure because it has no mechanism for
    # emitting a token that is not already in an approved, active document.
    #
    # `mock` is a test fixture that can be scripted to fabricate on demand, and
    # is refused in production below.
    #
    # There is deliberately no hosted-LLM provider: sending retrieved bank
    # documents to a third party is a data-exposure decision that needs a named
    # provider and a documented position. See docs/answers.md.
    answer_provider: Literal["disabled", "extractive", "mock"] = "disabled"
    # Bound on one request's question. Also bounds what reaches a provider.
    answer_max_question_chars: Annotated[int, Field(ge=1, le=4096)] = 512
    # Evidence passages handed to the provider. Bounds prompt size for a
    # future LLM provider and inference cost for any provider.
    answer_max_evidence: Annotated[int, Field(ge=1, le=50)] = 8
    # Claims one answer may contain, after verification.
    answer_max_claims: Annotated[int, Field(ge=1, le=20)] = 5
    # Minimum shared terms between question and sentence for the extractive
    # provider to consider it. UNCALIBRATED; see docs/answers.md.
    answer_min_term_overlap: Annotated[int, Field(ge=1, le=10)] = 1
    # Wall-clock ceiling for one generation call. Applies to every provider,
    # so a future network-backed one cannot hold a request open indefinitely.
    answer_timeout_seconds: Annotated[float, Field(gt=0.0, le=120.0)] = 30.0
    # Attempts for a provider that fails transiently. 0 means no retry, which
    # is correct for the local providers: they are deterministic, so a retry
    # would reproduce the same failure at twice the cost.
    answer_max_retries: Annotated[int, Field(ge=0, le=5)] = 0

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #

    @field_validator("cors_origins", "admin_subjects", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept a comma-separated string from the environment."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("admin_subjects")
    @classmethod
    def _require_issuer_and_subject(cls, value: list[str]) -> list[str]:
        """Reject an administrator entry that names a subject with no issuer.

        A bare subject would match that subject under *any* issuer. Two Clerk
        tenants can both mint `user_abc`; treating them as one administrator is
        the SEC-02 collapse again, in the one place where it grants privilege.
        """
        for entry in value:
            issuer, separator, subject = entry.partition("|")
            if not separator or not issuer.strip() or not subject.strip():
                raise ValueError(
                    f"admin_subjects entry {entry!r} must be 'issuer|subject' "
                    "with both parts non-empty"
                )
        return value

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        """Reject a sync driver early.

        SQLAlchemy's async engine fails with an obscure error when handed a
        psycopg2 URL. Catching it here produces a message that names the fix.
        """
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "database URL must use the asyncpg driver "
                "(postgresql+asyncpg://...); got a non-async or non-PostgreSQL URL"
            )
        return value

    @model_validator(mode="after")
    def _validate_chunking(self) -> Settings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError(
                f"chunk_overlap ({self.chunk_overlap}) must be smaller than "
                f"chunk_size ({self.chunk_size}); equal or larger values make "
                "chunking non-terminating"
            )
        return self

    @model_validator(mode="after")
    def _validate_production_safety(self) -> Settings:
        """Refuse to start in production with a development-grade configuration.

        Each of these has a Phase 0 antecedent. The point of raising here rather
        than warning is that a warning in a startup log is not a control.
        """
        if self.env is not Environment.production:
            return self

        problems: list[str] = []

        if self.auth_test_override_enabled:
            problems.append(
                "auth_test_override_enabled=true is forbidden in production "
                "(it bypasses JWT verification entirely)"
            )
        if not self.clerk_issuer:
            problems.append(
                "clerk_issuer is required in production; without it every "
                "protected route would fail closed and the API would be unusable"
            )
        if "*" in self.cors_origins:
            problems.append("cors_origins must not contain '*' in production (Phase 0 SEC-08)")
        if self.log_bodies:
            problems.append("log_bodies=true is forbidden in production (Phase 0 SEC-10)")
        if self.log_level == "DEBUG":
            problems.append("log_level=DEBUG is forbidden in production (Phase 0 SEC-10)")
        if self.asr_provider == "mock":
            problems.append(
                "asr_provider='mock' is a test fixture and returns fabricated "
                "transcripts; it must never be enabled in production"
            )
        if self.embedding_provider == "fake":
            problems.append(
                "embedding_provider='fake' produces deterministic nonsense "
                "vectors and must never be enabled in production"
            )
        if self.job_queue == "inline":
            problems.append(
                "job_queue='inline' runs extraction, transcription and "
                "embedding inside the HTTP request; it is forbidden in "
                "production (Phase 2 Step 2)"
            )
        if self.answer_provider == "mock":
            problems.append(
                "answer_provider='mock' is a test fixture that can be "
                "scripted to fabricate banking figures; it must never be "
                "enabled in production"
            )

        if problems:
            raise ValueError(
                "refusing to start in production with an unsafe configuration:\n  - "
                + "\n  - ".join(problems)
            )
        return self

    @model_validator(mode="after")
    def _validate_retry_backoff(self) -> Settings:
        if self.job_retry_backoff_max_seconds < self.job_retry_backoff_seconds:
            raise ValueError(
                f"job_retry_backoff_max_seconds ({self.job_retry_backoff_max_seconds}) "
                f"must be >= job_retry_backoff_seconds ({self.job_retry_backoff_seconds})"
            )
        if self.job_time_limit_seconds <= self.job_soft_time_limit_seconds:
            raise ValueError(
                f"job_time_limit_seconds ({self.job_time_limit_seconds}) must exceed "
                f"job_soft_time_limit_seconds ({self.job_soft_time_limit_seconds}); "
                "the soft limit exists to let a task clean up before the hard kill"
            )
        return self

    @model_validator(mode="after")
    def _validate_test_override(self) -> Settings:
        """A test override with no shared secret is just an open door."""
        if self.auth_test_override_enabled and not self.auth_test_override_secret:
            raise ValueError(
                "auth_test_override_enabled=true requires "
                "auth_test_override_secret to be set to a non-empty value"
            )
        return self

    # ------------------------------------------------------------------ #
    # Derived properties
    # ------------------------------------------------------------------ #

    @property
    def effective_jwks_url(self) -> str:
        """JWKS endpoint, derived from the issuer when not given explicitly."""
        if self.clerk_jwks_url:
            return self.clerk_jwks_url
        if not self.clerk_issuer:
            return ""
        return f"{self.clerk_issuer.rstrip('/')}/.well-known/jwks.json"

    @property
    def auth_configured(self) -> bool:
        """True when real JWT verification is possible.

        When this is False, protected routes return 503 rather than falling
        back to trusting the caller — the single most important inversion of
        Cook_GPT's behaviour (Phase 0 SEC-01).
        """
        return bool(self.clerk_issuer and self.effective_jwks_url)

    @property
    def is_production(self) -> bool:
        return self.env is Environment.production

    @property
    def effective_broker_url(self) -> str:
        """Celery broker URL, defaulting to the shared Redis URL."""
        return self.celery_broker_url or self.redis_url

    @property
    def effective_result_backend(self) -> str:
        return self.celery_result_backend or self.redis_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton.

    Cached so that validation runs once. Tests clear the cache via
    `get_settings.cache_clear()` to construct alternative configurations.
    """
    return Settings()
