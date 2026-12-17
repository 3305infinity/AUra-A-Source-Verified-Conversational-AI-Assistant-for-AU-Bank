# AUra — API

Backend foundation for AUra, a conversational banking-information assistant
built for the AU Bank AI Discovery Challenge.

**Phases 1 and 2 are complete.** That is the foundation (authentication, tenant
isolation, PostgreSQL + pgvector) plus the knowledge ingestion and indexing
engine (PDF, web crawling, audio/video transcription, chunking, embeddings,
versioning, background jobs). There is no chat, no retrieval endpoint, no
LangGraph and no frontend here. Those are Phase 3.

This is a greenfield project. It does not share code, configuration,
dependencies or credentials with the `Cook_GPT-main/` prototype; that repository
was read as reference and left byte-for-byte unchanged.

---

## Requirements

- Python **3.11** (3.12 is not supported — `requires-python = ">=3.11,<3.12"`)
- Docker, for PostgreSQL 16 + pgvector

## Setup

```bash
cd aura

python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv/Scripts/activate

pip install -e ".[dev]"

cp .env.example .env               # placeholders only; edit as needed

docker compose up -d               # Postgres on host port 5433
```

Port 5433 is deliberate — it avoids colliding with a Postgres already running
on the default 5432.

### Migrations

```bash
alembic upgrade head                              # the aura database
AURA_MIGRATION_TARGET=test alembic upgrade head   # the aura_test database
```

`alembic.ini` has an intentionally empty `sqlalchemy.url`. The URL comes from
`AURA_DATABASE_URL`, so a credential is never written into a tracked file.

The first migration runs `CREATE EXTENSION IF NOT EXISTS vector` before any
table, so a fresh database needs no manual preparation.

### Run

```bash
uvicorn app.main:app --app-dir apps/api --reload --port 8000
```

- http://localhost:8000/health/live
- http://localhost:8000/health/ready
- http://localhost:8000/docs

API docs are served in development and test, and disabled in production.

### Tests

```bash
pytest                                   # needs the test database up
pytest -m "not db"                       # unit and security tests only
pytest --cov=app --cov-report=term-missing
ruff check . && ruff format --check .
mypy apps/api/app
```

Integration tests refuse to run against a database URL that does not contain
`test` — a guard against ever pointing them at real data.

---

## Optional extras

Not installed by default. Without them, OCR and ASR report
`PROVIDER_UNAVAILABLE` — a distinct, truthful status, not an empty result.

```bash
pip install -e ".[embeddings-local]"   # sentence-transformers + torch (BGE-M3)
pip install -e ".[asr-local]"          # faster-whisper
pip install -e ".[media]"              # av (PyAV), for audio/video demux
pip install -e ".[ocr]"                # pytesseract (also needs the tesseract binary)
```

Model weights are **never** downloaded at API startup. Fetch them explicitly:

```bash
python scripts/download_model.py                              # BGE-M3
python scripts/download_model.py --whisper --whisper-model small
```

---

## Endpoints

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health/live`, `/health/ready` | Unauthenticated |
| `POST` | `/api/v1/documents` | Upload; returns 201 and queues ingestion |
| `GET` | `/api/v1/documents` | List, paginated |
| `GET` | `/api/v1/documents/{id}` | Fetch one |
| `DELETE` | `/api/v1/documents/{id}` | Exact deletion counts |
| `GET` | `/api/v1/documents/{id}/status` | Status, counts, `indexed`, job history |
| `POST` | `/api/v1/documents/{id}/retry` | Retryable jobs only; refuses a completed one |
| `POST` | `/api/v1/sources` | Register a source; always PENDING |
| `GET` | `/api/v1/sources` | List own sources |
| `GET` | `/api/v1/sources/{id}` | Fetch one |
| `POST` | `/api/v1/sources/{id}/crawl` | Queue a crawl; 202; approved sources only |
| `GET` | `/api/v1/sources/{id}/versions` | Version history |
| `GET` | `/api/v1/sources/{id}/jobs` | Crawl jobs for the source |
| `GET` | `/api/v1/admin/sources` | **Admin.** Cross-tenant review queue |
| `POST` | `/api/v1/admin/sources/{id}/approval` | **Admin.** Approve or reject |
| `POST` | `/api/v1/admin/sources/{id}/import` | **Admin.** Import an officially supplied file as a source version |
| `POST` | `/api/v1/retrieval/search` | Hybrid search; citation-ready evidence and abstention metadata |
| `POST` | `/api/v1/answers` | Grounded answer with claim-level citations, conflicts and abstention |

A resource belonging to another tenant returns `404`, never `403` — existence
must not leak.

### Source approval

A source cannot be crawled until **four** independent conditions hold:

1. Its domain is on the crawl allowlist file (`config/approved_sources.yaml`).
2. `approval_status = approved`, set by an administrator.
3. `crawl_enabled = true`.
4. `is_active = true`.

Administrators are listed in `AURA_ADMIN_SUBJECTS` as `issuer|subject`, in
server configuration rather than in a database column. Approval authority the
API can write to is authority an API bug can grant; here, becoming an
administrator means editing config and restarting. The list is empty by
default, so a fresh deployment can approve nothing.

Approving also re-checks the allowlist, so an administrator account alone
cannot cause a fetch of an unlisted domain.

---

## State of each capability

Split by how strong the evidence is, because "implemented" and "verified" are
different claims.

### Verified with real models

Executed against the actual model, not a stub.

| Capability | Evidence |
|---|---|
| Local Whisper transcription | CPU, `tiny`, English, across WAV/MP3/M4A/FLAC/OGG and MP4/MOV/MKV/WebM. `tests/integration/test_whisper_real.py` |
| BGE-M3 embeddings | Pinned revision verified on load, 1024-dim, L2 norm 1.000000, cross-lingual retrieval through pgvector. `tests/integration/test_bge_m3_real.py` |
| Timestamps surviving chunking | `tests/integration/test_media_pipeline.py` |
| Hybrid retrieval, semantic cases | Paraphrase recall, and an English query reaching a Hindi passage with `keyword_rank is None` — proving the recall came entirely from the dense half. `tests/integration/test_retrieval_hybrid.py -m real_embeddings` |

### Implemented and tested, with mocked providers

The pipeline is real; the AI provider is substituted. These prove wiring, not
model quality.

- Upload validation (extension, declared MIME, magic bytes), streamed size cap
- PDF / TXT / CSV / HTML extraction with page and section provenance
- Deterministic, provenance-preserving chunking
- Web crawling: allowlist, robots.txt, SSRF rejection, per-redirect re-checks
- Document versioning and change detection
- Celery background jobs; retry replaces rows rather than duplicating them
- Source approval and the admin mechanism
- Supplied-document import: provenance, effective dates, content-hash
  deduplication, version promotion only after the pipeline produces chunks
- Clerk JWT verification against JWKS, with caching and rotation
- Tenant isolation at the query layer and via composite foreign keys
- Structured logging with PII redaction
- Hybrid retrieval: PostgreSQL full-text search over a generated `tsvector`,
  pgvector dense search, Reciprocal Rank Fusion, cross-encoder reranking,
  citation-ready evidence and structured abstention. Tenant, approval and
  version filtering is applied in SQL before anything reaches a model.
  See [docs/retrieval.md](docs/retrieval.md).
- Grounded answer generation: claim-level citations, numeric grounding
  verification, conflict detection, partial answers, scope refusal and
  injection sanitisation. Every claim is checked against its cited evidence
  before it is returned, whatever the provider proposed.
  See [docs/answers.md](docs/answers.md).

### Implemented but unverified

- **OCR** — implemented; the tesseract binary is absent on this machine.
- **GPU execution** — both models accept `cuda`; neither has been run on one.
- **Whisper models above `tiny`** — configurable, never executed here.

### Not implemented

- **A hosted LLM provider** — the answer layer's provider abstraction is
  complete and `extractive` (quotes evidence verbatim) is the working
  configuration, but no vendor is wired in. Sending bank documents to a third
  party is a data-exposure decision nobody has authorised; adding one is
  implementing a single class. See [docs/answers.md](docs/answers.md).
- **Conversational chat / LangGraph / frontend** — `POST /api/v1/answers` is
  single-turn, with no session history.
- **Cross-encoder reranking against the real model** — implemented, default
  disabled, weights not present on this machine. Ordering, tie-breaking and
  failure paths are tested with a stub; relevance quality is not claimed.
- **Entailment checking of generated prose** — numeric grounding catches a
  changed figure, not a correct figure attributed to the wrong product. A
  blocker for adding a paraphrasing provider.
- **Hosted ASR** — deliberately absent, not merely disabled.
- **Section-level incremental updates** — change detection is whole-document;
  only chunk-level vector reuse exists.

### Blocked

- **The AU Bank corpus** — 200 sources discovered and registered, 195
  approved, **zero fetched**. AU Bank's edge protection answers this HTTP
  client `403` (the same request from `curl` succeeds). Crawling is paused
  and will not resume on its own; no bypass was attempted. The system now
  waits on an officially supplied corpus, which it is built and tested to
  accept. See [`docs/corpus.md`](docs/corpus.md) and
  [`docs/access-request.md`](docs/access-request.md).
- **Hindi transcription** — no Hindi text-to-speech voice is installed on this
  machine (only `Microsoft David` and `Microsoft Zira`, both `en-US`), so no
  genuine Hindi audio fixture could be produced. Reported as blocked, never as
  passing. Note that *embedding* Hindi text is verified; only Hindi **speech**
  is untested.

## Current test state

```
pytest -m "not redis"          784 passed, 2 skipped, 6 deselected
pytest -m redis                  6 passed, 786 deselected
ruff check apps/api/app tests scripts    All checks passed!
ruff format --check                      152 files already formatted
mypy apps/api/app                        Success: no issues found in 99 source files
alembic check                            No new upgrade operations detected.
```

Both skips name their own reason and are guards for the *absence* of an
optional extra, so installing the extra makes them unreachable. Tests marked
`real_embeddings`, `asr_local` and `ffmpeg` are deselected from a default run
and must be asked for explicitly — a plain `pytest` never silently depends on a
multi-gigabyte model.

---

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, schema, data flow, what is verified |
| [docs/security-model.md](docs/security-model.md) | Auth, tenancy, uploads, logging, limitations |
| [docs/api-contract.md](docs/api-contract.md) | Endpoints, schemas, error codes |
| [docs/ingestion-contract.md](docs/ingestion-contract.md) | Extraction, chunking, status semantics |
| [docs/provider-decisions.md](docs/provider-decisions.md) | Why each provider was chosen, deferred or refused, and what has actually been run |
| [docs/media-ingestion.md](docs/media-ingestion.md) | FFmpeg and Whisper setup, formats, limits, worker startup |
| [docs/retrieval.md](docs/retrieval.md) | Hybrid pipeline, RRF, reranking, citations, abstention, synthetic evaluation |
| [docs/answers.md](docs/answers.md) | Grounded generation, claim verification, conflicts, injection handling, provider decision |

## Layout

```
aura/
├── apps/api/app/
│   ├── core/            config, auth, security, logging, errors
│   ├── db/              models, session
│   ├── dependencies/    auth, db, storage, config
│   ├── repositories/    owner-scoped data access
│   ├── schemas/         Pydantic request/response models
│   ├── api/v1/routes/   health, sources, documents, admin
│   └── services/        storage, upload validation, ingestion, embeddings
├── migrations/          Alembic
├── tests/               unit, security, api, integration
├── docs/
└── scripts/
```

## Security notes

Full detail in [docs/security-model.md](docs/security-model.md). The headline
points:

- No endpoint anywhere accepts an owner identifier from a client. Schemas set
  `extra="forbid"`, so sending one is a `422`.
- The test-only auth override is guarded three ways and the application
  **refuses to start** if it is enabled while `AURA_ENV=production`.
- JWTs, API keys, PAN, Aadhaar, card and account numbers, and document content
  are redacted from logs regardless of log level.
- `.env` is gitignored. No real secret belongs in a tracked file.
- Administrator status lives in configuration, never in a database column, so
  no API request can grant it. An ordinary user cannot approve their own
  source; `tests/api/test_source_management.py` attacks that claim from five
  directions.
- Nothing is crawlable by default. An empty allowlist means no URL passes, and
  there is no wildcard and no implicit allowance for the bank's own domain.
- No document text, audio or user content is sent to any external AI service.
  Transcription and embedding both run on-device.
