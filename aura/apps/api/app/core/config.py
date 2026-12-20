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

#: Always accepted as a `Host`, in every environment including production.
#:
#: The production image's own `HEALTHCHECK` curls `http://127.0.0.1:8000/
#: health/ready`, and `scripts/dev_up.sh` polls the same way. Leaving these to
#: configuration would mean a correct, fully specified deployment whose
#: container still reports unhealthy and gets restarted -- a control that
#: breaks the healthy path is one an operator disables under pressure.
#:
#: Accepting them concedes nothing: only a process on the same host can make
#: a request that arrives with a loopback name, and such a process can reach
#: the socket directly regardless of what any header says.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")

#: The ASGI test client's default `Host`. Not resolvable anywhere, so it can
#: only be sent by an in-process transport -- but it is still withheld from
#: production, where nothing legitimate sends it.
TEST_CLIENT_HOST = "testserver"


class Environment(str, enum.Enum):
    development = "development"
    test = "test"
    production = "production"


class CorpusMode(str, enum.Enum):
    """Which documents retrieval is allowed to see.

    The distinction exists because a developer machine and a submission demo
    want opposite things from the same database. Local work needs an uploaded
    file to be answerable the moment it finishes processing -- that is how the
    ingestion pipeline is exercised at all. A demo of a *bank's* assistant
    needs the opposite guarantee: that nothing can be quoted unless an
    operator approved the source it came from.

    `development` was the only behaviour before, and remains the default
    outside production, so the local workflow is unchanged.

    `submission` restricts retrieval to documents belonging to an approved,
    active source. An ad-hoc upload has no approved source by definition, and
    that is precisely the hole the fictional sample fee schedule came through:
    it was uploaded to the demo tenant to prove the pipeline worked, and then
    answered a question about AU Bank's charges.
    """

    development = "development"
    submission = "submission"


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

    # --- Corpus isolation ----------------------------------------------------
    # Unset means "derive from the environment": `submission` in production,
    # `development` everywhere else. See `effective_corpus_mode`, and
    # `CorpusMode` for what each one permits.
    corpus_mode: CorpusMode | None = None

    # --- Host header ---------------------------------------------------------
    # Hostnames this deployment answers for, comma-separated and bare: no
    # scheme, no port, no path, no wildcard. `LOOPBACK_HOSTS` is added to
    # whatever is configured; see `effective_allowed_hosts` for why.
    #
    # Required in production, where `_validate_production_safety` refuses an
    # empty value. There is no wildcard to fall back to, for the same reason
    # `cors_origins` has none: a default that accepts everything is the
    # setting nobody notices is wrong.
    allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Embeddable widget (Request X) ---------------------------------------
    # Signing key for widget session tokens. These are AUra-issued, symmetric
    # and short-lived; they are NOT Clerk tokens and are verified by a separate
    # code path (`app/services/widget/tokens.py`).
    #
    # Empty disables the public widget boundary entirely, which is the default
    # and the fail-closed position: no key, no sessions, no anonymous access.
    # It is never auto-generated. A key regenerated on each worker boot would
    # make tokens unverifiable across a multi-process deployment, and one
    # generated and persisted silently would be a credential nobody knew they
    # had to rotate.
    widget_session_secret: str = ""
    #: Short by design. The widget renews silently, so the ceiling on a stolen
    #: token matters more than the renewal cost.
    widget_session_ttl_seconds: Annotated[int, Field(ge=60, le=86400)] = 1800
    #: Hard ceiling on a conversation held by one anonymous session.
    widget_max_messages_per_session: Annotated[int, Field(ge=1, le=1000)] = 50
    #: Require an Origin header matching the widget's allowlist. Off only for
    #: local non-browser testing; `_validate_production_safety` forbids that in
    #: production.
    widget_require_origin: bool = True

    # --- Rate limiting (Request X) -------------------------------------------
    # Request V recorded the absence of rate limiting as an outstanding risk.
    # It is implemented here for the public widget boundary specifically,
    # because that boundary is anonymous and internet-facing. The first-party
    # API is still protected only by authentication; see docs/security-model.md
    # -- do not read these settings as covering it.
    rate_limit_enabled: bool = True
    #: Token-bucket capacity and refill for session creation, per client key.
    rate_limit_session_per_minute: Annotated[int, Field(ge=1, le=10000)] = 10
    #: Questions per minute within an established widget session.
    rate_limit_messages_per_minute: Annotated[int, Field(ge=1, le=10000)] = 12
    #: Per-widget ceiling across all sessions, so one embed cannot be used to
    #: amplify load by opening unlimited sessions.
    rate_limit_widget_per_minute: Annotated[int, Field(ge=1, le=100000)] = 120
    #: "memory" is per-process and therefore per-worker: correct for a single
    #: process, an undercount of the true limit across several. "redis" shares
    #: one counter across workers. Documented rather than defaulted to redis,
    #: because a limiter that fails closed when Redis is down would take the
    #: API with it.
    rate_limit_backend: Literal["memory", "redis"] = "memory"

    # --- Readiness probes ----------------------------------------------------
    #: How long a *successful* embedding probe is trusted. A provider that
    #: embedded 30 seconds ago has not lost its weights since; re-running real
    #: inference on every orchestrator poll would make readiness the most
    #: expensive endpoint in the service.
    health_embedding_ttl_seconds: Annotated[float, Field(ge=0, le=3600)] = 300.0
    #: How long a *failed* probe is trusted before retrying. Much shorter than
    #: the success TTL so a recovered dependency is noticed quickly, long
    #: enough not to hammer a broken one.
    health_embedding_failure_ttl_seconds: Annotated[float, Field(ge=0, le=600)] = 30.0
    #: How long a readiness request waits for an in-flight probe before
    #: answering `initialising`. The first probe loads a ~2.2 GB model; holding
    #: the response for that long makes the probe itself look like a hang.
    health_embedding_timeout_seconds: Annotated[float, Field(ge=0.1, le=60)] = 2.0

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
    #: Where uploaded and crawled bytes live. `local` is the default and the
    #: only backend with runtime evidence behind it; see `storage/s3.py`.
    storage_backend: Literal["local", "s3"] = "local"
    #: Required when `storage_backend` is `s3`. Not a secret — the bucket name
    #: is not what protects the objects; the bucket policy and the credential
    #: chain are.
    s3_bucket: str = ""
    #: Optional key prefix, so one bucket can hold more than one environment.
    s3_prefix: str = ""
    #: Falls back to `bedrock_region`, then to the ambient AWS configuration.
    s3_region: str = ""
    max_upload_bytes: Annotated[int, Field(ge=1024, le=1_073_741_824)] = 26_214_400
    max_request_bytes: Annotated[int, Field(ge=1024, le=67_108_864)] = 1_048_576
    max_media_upload_bytes: Annotated[int, Field(ge=1024, le=5_368_709_120)] = 209_715_200

    # A byte cap does not bound the work a PDF costs to parse. Page objects
    # compress extremely well, so a file comfortably inside `max_upload_bytes`
    # can declare six figures of pages: measured at ~0.8 ms/page, a 25 MB
    # upload is roughly two minutes of CPU and well over a hundred thousand
    # segments, each of which goes on to be chunked and embedded. The page
    # count is therefore bounded separately from the byte count.
    #
    # 2000 is far above any genuine AU Bank document — a Schedule of Charges
    # runs to tens of pages, an annual report to a few hundred — while costing
    # under two seconds. Extraction is truncated rather than refused, so a
    # legitimate document over the cap still yields its content with a
    # TRUNCATED warning instead of failing outright.
    pdf_max_pages: Annotated[int, Field(ge=1, le=100_000)] = 2000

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
    crawl_user_agent: str = "AUraBot/0.2 (+https://www.au.bank.in; AU Bank knowledge ingestion)"
    crawl_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 20.0
    #: Extra request headers, as a JSON object of string to string. Exists so
    #: that a header or token the site owner issues for an authorised sandbox
    #: can be supplied as configuration rather than as a code change.
    #:
    #: SECRET: the values may be credentials. They are never logged — only key
    #: names appear in logs, and only when a header is rejected.
    #:
    #: `User-Agent` and `Cookie` cannot be set here. The crawler identifies
    #: itself honestly and carries no session state, and a configuration knob
    #: that could quietly undo either of those is a knob for impersonation.
    crawl_extra_headers_json: str | None = None
    #: Ceiling on PDF links inventoried from a single page. A document-library
    #: page can link hundreds; this bounds one bad page's effect on the queue.
    crawl_max_pdfs_per_page: Annotated[int, Field(ge=0, le=5_000)] = 300
    #: Register allowlisted PDFs found on a crawled page as approved sources,
    #: skipping human review.
    #:
    #: Default False, and that default is the point. Approval is the gate that
    #: decides what AUra is willing to quote as the bank's own words; a link on
    #: a page is evidence that a document exists, not that a reviewer has
    #: accepted it. Turning this on narrows the gate to "the allowlist already
    #: permits this path", which is a deliberate trade, not a default.
    crawl_auto_approve_allowlisted_pdfs: bool = False
    crawl_connect_timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 5.0
    crawl_max_redirects: Annotated[int, Field(ge=0, le=10)] = 3
    crawl_max_response_bytes: Annotated[int, Field(ge=1024, le=268_435_456)] = 10_485_760
    # Minimum gap between two fetches of the same domain, in seconds.
    crawl_min_interval_seconds: Annotated[float, Field(ge=0, le=3600)] = 2.0
    crawl_respect_robots: bool = True
    crawl_default_frequency_hours: Annotated[int, Field(ge=1, le=8760)] = 24
    # Pace every worker through Redis rather than per-process. The in-process
    # limiter is correct for one worker and wrong for four: four workers each
    # honouring an 8-second gap locally produce a request every 2 seconds at
    # the origin. Falls back to the local limiter if Redis is unreachable, so
    # losing Redis slows the crawl down rather than removing its pacing.
    crawl_shared_pacing: bool = True
    # Where captured sitemap XML lives. Discovery reads these rather than
    # fetching, because the sitemap sits behind the same edge protection as
    # the rest of the site.
    crawl_sitemap_dir: Path = Path("./var/discovery")
    crawl_sitemap_roots: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["https://www.au.bank.in/sitemap-index.xml"]
    )
    # Upper bound on how many inventory URLs one refresh run will attempt.
    crawl_refresh_max_urls: Annotated[int, Field(ge=1, le=10_000)] = 250
    # A refresh whose heartbeat is older than this is assumed to have lost its
    # worker and is reaped as INTERRUPTED — never as a success.
    crawl_run_stale_after_minutes: Annotated[int, Field(ge=1, le=1440)] = 60
    # How many link-hops from a seed page recursive discovery may travel. The
    # per-run URL cap bounds total work, but it does not bound *shape*: without
    # a depth limit a single deep template can walk the crawler away from the
    # product pages it was pointed at. 3 reaches section and product pages from
    # the homepage without descending into paginated archives.
    crawl_max_link_depth: Annotated[int, Field(ge=0, le=10)] = 3

    # --- Search-API discovery (off by default) ---------------------------- #
    # Discovery through a *licensed* search API. Scraping search result pages
    # is not implemented and will not be: it violates the search engines' terms
    # and would mean defeating their bot controls, which is the same act this
    # crawler refuses to commit against AU Bank. See
    # `services/ingestion/discovery/search.py`.
    crawl_search_discovery_enabled: bool = False
    crawl_search_provider: str = "google_cse"
    #: Operator-supplied secret. Never logged. Empty disables search discovery.
    crawl_search_api_key: str = ""
    #: Programmable Search Engine id, scoped to the bank's domain.
    crawl_search_engine_id: str = ""
    #: Upper bound on URLs taken from search in one discovery pass.
    crawl_search_max_results: Annotated[int, Field(ge=1, le=100)] = 50
    # Rendering is a separate, explicit capability. `disabled` is the default;
    # Playwright is a large install and a headless browser is extra attack
    # surface, so it is opt-in per deployment.
    #: Below this many characters of extracted text, an HTML 200 is treated as
    #: a shell whose content arrived via JavaScript, and the renderer is tried
    #: if one is configured. Chosen well under the length of the shortest real
    #: AU Bank page so that a genuinely short page is not re-fetched.
    crawl_min_html_text_chars: Annotated[int, Field(ge=0, le=10_000)] = 200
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
    # Correct misspelled query words against the corpus's own vocabulary before
    # retrieving. On by default: without it a typo produces an abstention that
    # claims the corpus does not cover something it does, which is a worse
    # failure than the typo. It cannot invent vocabulary — only words present
    # in a currently-visible approved document can ever be suggested — and it
    # appends rather than substitutes, so it cannot change what was asked.
    # See `services/retrieval/spelling.py`.
    retrieval_spelling_correction: bool = True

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
    # `bedrock` (Request T) sends the question and the retrieved passages to
    # AWS Bedrock. That is a data-exposure decision, so it is opt-in, off by
    # default, and documented in docs/provider-decisions.md. It cannot
    # fabricate its way past verification: like every provider it returns
    # drafts, and grounding still rejects any figure absent from a cited chunk.
    answer_provider: Literal["disabled", "extractive", "mock", "bedrock"] = "disabled"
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

    # Provider used when the configured one is unavailable. EMPTY BY DEFAULT,
    # and that default is load-bearing: silently answering from a different
    # provider than the operator selected produces output that looks right and
    # came from something else. Only `extractive` or `disabled` may be named —
    # a fallback must be incapable of ungrounded generation, so one hosted
    # model can never stand in for another.
    answer_fallback_provider: Literal["", "extractive", "disabled"] = ""

    # ------------------------------------------------------------------ #
    # Request T — AWS Bedrock answer provider
    # ------------------------------------------------------------------ #
    #
    # Credentials are NOT here, by design. boto3 resolves them from its own
    # chain (environment, SSO profile, container or instance role), so
    # short-lived credentials work unchanged and no key is ever read into
    # Settings, serialised into a log line, or echoed by an error path.

    # Region hosting the Bedrock endpoint. Empty means "let boto3 decide from
    # AWS_REGION / the active profile" rather than a guessed default.
    bedrock_region: str = ""

    # The model to invoke. DELIBERATELY EMPTY: there is no correct default.
    # Model availability differs per account, per region and per agreement, so
    # a built-in id would either fail at runtime or silently invoke a model the
    # operator never authorised. Empty means unconfigured, which makes
    # `is_ready()` false and every call raise rather than guess.
    bedrock_model_id: str = ""

    # Ceiling on generated tokens. Bounds cost and response size; the answer is
    # a handful of sentences with citations, not an essay.
    bedrock_max_tokens: Annotated[int, Field(ge=64, le=8192)] = 1024

    # 0.0 for determinism. A banking answer should not vary between identical
    # questions over identical evidence, and sampling buys nothing when the
    # job is to restate retrieved text accurately.
    bedrock_temperature: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0

    # Per-call HTTP timeouts handed to botocore, kept at or under
    # `answer_timeout_seconds` so the SDK gives up before the service-level
    # wait_for cancels it — a cancelled coroutine leaves the socket to the
    # pool's discretion, while a botocore timeout closes it deterministically.
    bedrock_connect_timeout_seconds: Annotated[float, Field(gt=0.0, le=60.0)] = 5.0
    bedrock_read_timeout_seconds: Annotated[float, Field(gt=0.0, le=120.0)] = 25.0

    # Attempts botocore makes for throttling and transient faults, using its
    # adaptive mode (token-bucket client-side rate limiting). This is separate
    # from `answer_max_retries`, which re-runs the whole draft call.
    bedrock_max_attempts: Annotated[int, Field(ge=1, le=10)] = 3

    # ------------------------------------------------------------------ #
    # Request U — voice input for the chat composer
    # ------------------------------------------------------------------ #
    #
    # Separate from the `asr_*` settings above, which govern transcription of
    # uploaded *documents* in a background worker. A spoken question is a
    # different job with different limits: it runs inside an HTTP request, it
    # is seconds rather than hours long, and it must fail fast rather than
    # queue. Sharing `asr_max_duration_seconds` (3600 by default) would let a
    # one-hour upload occupy a request worker.
    #
    # The ASR *provider* is shared: there is exactly one transcription seam
    # and one approval rule, so voice cannot reach a provider that document
    # ingestion is not also allowed to use.

    # Whether the voice endpoint is mounted at all. On by default, but it
    # still refuses when the configured ASR provider is unavailable — being
    # enabled is not the same as being able to run.
    voice_input_enabled: bool = True

    # Ceiling on an uploaded voice clip. A spoken banking question is a few
    # seconds of Opus; 8 MB is generous for that and small enough that a
    # malicious upload cannot exhaust a request worker's memory.
    voice_max_bytes: Annotated[int, Field(ge=1024, le=52_428_800)] = 8_388_608

    # Ceiling on clip duration, checked after probing the container and before
    # any decoding. Long enough for a rambling question, short enough that the
    # synchronous transcription stays inside a reasonable request timeout.
    voice_max_duration_seconds: Annotated[float, Field(gt=0.0, le=600.0)] = 90.0

    # Wall-clock ceiling for one voice transcription. Distinct from
    # `asr_timeout_seconds` (1800 by default), which is sized for batch work.
    voice_timeout_seconds: Annotated[float, Field(gt=0.0, le=300.0)] = 60.0

    # ------------------------------------------------------------------ #
    # Request T — multi-turn conversation context
    # ------------------------------------------------------------------ #

    # Earlier turns loaded when answering inside a conversation. Bounds both
    # the database read and what can reach a hosted model. 0 disables
    # multi-turn context entirely.
    conversation_history_turns: Annotated[int, Field(ge=0, le=50)] = 8

    # Character ceiling on the assembled history. Applied after turn
    # selection, oldest dropped first, so a single enormous turn cannot
    # dominate the context window.
    conversation_history_max_chars: Annotated[int, Field(ge=0, le=20000)] = 4000

    # ------------------------------------------------------------------ #
    # Request O — assistant workflow orchestration
    # ------------------------------------------------------------------ #

    # Wall-clock ceiling for one whole workflow run, covering retrieval,
    # generation and verification together. Necessarily larger than
    # `answer_timeout_seconds`, which bounds only the generation call inside
    # it; a value at or below that one would cut the workflow off before the
    # step it contains could finish.
    assistant_timeout_seconds: Annotated[float, Field(gt=0.0, le=180.0)] = 45.0

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #

    @field_validator(
        "cors_origins", "admin_subjects", "crawl_sitemap_roots", "allowed_hosts", mode="before"
    )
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

    @field_validator("allowed_hosts")
    @classmethod
    def _require_bare_hostnames(cls, value: list[str]) -> list[str]:
        """Reject anything that is not a bare hostname.

        A wildcard is refused outright rather than quietly narrowed. `*` is
        what an operator reaches for when a deployment is not answering under
        demo pressure, and it turns the allowlist back into the absence of
        one. Naming the exact host is never much harder.

        A scheme, path or port is refused too: each would silently never match
        anything, because the header is compared as a hostname alone, and a
        rule that cannot match is worse than no rule -- it reads as coverage.
        """
        from app.core.hosts import normalise_allowed_host

        cleaned: list[str] = []
        for entry in value:
            host = entry.strip()
            if host in {"*", "all", "true"} or host.startswith("*."):
                raise ValueError(
                    f"allowed_hosts rejects wildcards, got {host!r}. Name each "
                    "hostname this deployment answers for, e.g. aura.example.com"
                )
            if "://" in host or "/" in host:
                raise ValueError(
                    f"allowed_hosts wants a bare hostname, got {host!r}. Drop the "
                    "scheme and any path: aura.example.com"
                )
            normalised = normalise_allowed_host(host)
            if normalised is None:
                # A bare IPv6 literal is accepted above, so a surviving colon
                # is a port -- by far the likelier mistake, and worth naming
                # rather than reporting as a generic malformed value.
                if ":" in host:
                    raise ValueError(
                        f"allowed_hosts wants a hostname without a port, got {host!r}. "
                        "The port is not part of the comparison; name the host alone."
                    )
                raise ValueError(
                    f"allowed_hosts entry {host!r} is not a valid hostname or IP literal"
                )
            cleaned.append(normalised)
        return cleaned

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
    def _validate_bedrock(self) -> Settings:
        """Refuse a Bedrock configuration that could only fail or guess.

        Selecting the provider without naming a model is the error worth
        catching at startup rather than on the first question: there is no
        default model id to fall back to, because availability is per-account
        and per-region, and inventing one would invoke something the operator
        never authorised.

        The fallback is constrained here too. It must differ from the primary
        provider — falling back to the thing that just failed is not a
        fallback — and `_validate_production_safety` separately refuses the
        combination that would matter most.
        """
        if self.answer_provider == "bedrock" and not self.bedrock_model_id.strip():
            raise ValueError(
                "answer_provider='bedrock' requires bedrock_model_id. There is "
                "no default: Bedrock model availability depends on the account, "
                "the region and the model-access agreement, so the identifier "
                "must come from the authorised environment."
            )
        if self.answer_fallback_provider and self.answer_fallback_provider == self.answer_provider:
            raise ValueError(
                f"answer_fallback_provider={self.answer_fallback_provider!r} is the "
                "same as answer_provider; a provider cannot be its own fallback"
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
        if not self.allowed_hosts:
            # Loopback alone would start, serve its own healthcheck, and refuse
            # every real request -- failing in a way that looks like a routing
            # fault rather than a missing setting. Naming the problem at
            # startup is the difference between a five-second fix and an
            # outage spent reading nginx logs.
            problems.append(
                "allowed_hosts is required in production: set AURA_ALLOWED_HOSTS "
                "to the hostname(s) this deployment serves, e.g. aura.example.com. "
                "There is no wildcard; the field validator rejects one."
            )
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
        if self.widget_session_secret and not self.widget_require_origin:
            problems.append(
                "widget_require_origin=false is forbidden in production while "
                "the widget boundary is enabled; it removes the only check "
                "that ties a session to a registered customer domain"
            )
        if self.widget_session_secret and not self.rate_limit_enabled:
            problems.append(
                "rate_limit_enabled=false is forbidden in production while the "
                "widget boundary is enabled; the widget is anonymous and "
                "internet-facing, and nothing else bounds request volume"
            )
        if self.widget_session_secret and len(self.widget_session_secret) < 32:
            problems.append(
                "widget_session_secret must be at least 32 characters in "
                "production; it signs anonymous session tokens"
            )

        # LangGraph pulls in `langsmith`, LangChain's HOSTED tracing client.
        # With tracing on, run data — which here includes retrieved AU Bank
        # document text — is posted to an external endpoint. AUra forces the
        # flags off at import, but an operator who set one meant something by
        # it and should be told, not quietly overruled in production.
        # Both the live environment AND what was already forced off, because
        # the graph module may have run first and cleaned the environment.
        from app.services.assistant.telemetry import (
            overridden_tracing_vars,
            tracing_env_enabled,
        )

        enabled_tracing = tuple(dict.fromkeys((*tracing_env_enabled(), *overridden_tracing_vars())))
        if enabled_tracing:
            problems.append(
                "LangSmith tracing is enabled via "
                + ", ".join(enabled_tracing)
                + "; this would send retrieved document text to an external "
                "service and is forbidden in production"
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
    def effective_corpus_mode(self) -> CorpusMode:
        """Which documents retrieval may see, after applying the default.

        Production defaults to `submission` rather than inheriting the
        permissive mode. A deployment serving the public should not be one
        configuration line away from quoting whatever happens to be in its
        database, and an operator who genuinely wants the permissive mode in
        production can still say so explicitly.
        """
        if self.corpus_mode is not None:
            return self.corpus_mode
        return CorpusMode.submission if self.is_production else CorpusMode.development

    @property
    def effective_allowed_hosts(self) -> tuple[str, ...]:
        """Every hostname the API will answer for, configuration plus defaults.

        Outside production the configured list may be empty and local work
        still succeeds: the Vite proxy forwards to `localhost:8000`, the dev
        scripts poll `127.0.0.1`, and this machine's Vite binds `[::1]`. All
        three are loopback, so none of them needs an operator to configure
        anything before the first request works.

        In production the list is never empty -- `_validate_production_safety`
        refuses to start without it -- so the loopback names are an addition
        to an explicit allowlist there, never a substitute for one.
        """
        hosts = set(LOOPBACK_HOSTS)
        if not self.is_production:
            hosts.add(TEST_CLIENT_HOST)
        hosts.update(self.allowed_hosts)
        return tuple(sorted(hosts))

    @property
    def widget_enabled(self) -> bool:
        """True when the public widget boundary can issue sessions.

        Keyed on the signing secret alone, so the boundary is off unless
        somebody deliberately configured a key. Every widget route checks this
        and returns 404 — not 503 — when it is false: an unconfigured
        deployment should look like it has no widget feature at all rather than
        advertise a disabled one.
        """
        return bool(self.widget_session_secret)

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
