# AUra — API

Backend foundation for AUra, a conversational banking-information assistant
built for the AU Bank AI Discovery Challenge.

**This is Phase 1.** It is the foundation only: authentication, tenant
isolation, PostgreSQL + pgvector, document ingestion and embedding. There is no
chat, no retrieval, no LangGraph and no frontend here. Those are later phases.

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

None of these are installed by default, and none is exercised in Phase 1.

```bash
pip install -e ".[ocr]"                # pytesseract (also needs the tesseract binary)
pip install -e ".[embeddings-local]"   # sentence-transformers + torch (~2.2 GB model)
pip install -e ".[asr-local]"          # faster-whisper
pip install -e ".[media]"              # av, for video demux
```

With none of them installed, OCR and ASR report `PROVIDER_UNAVAILABLE` — a
distinct, truthful status, not an empty result.

---

## What works

Each item below is covered by a test that was executed.

- Clerk JWT verification against JWKS, with caching and rotation handling
- Fails closed: protected routes return `503` when Clerk is unconfigured
- Identity is the verified `(iss, sub)` pair, stored **verbatim** — `user_abc`,
  `user.abc`, `user-abc` and `USER_ABC` remain four distinct users
- Tenant isolation at the query layer *and* enforced by composite foreign keys
- Another tenant's resource yields `404`, never `403`
- Uploads validated by extension, declared MIME **and** magic bytes
- Size cap enforced during the stream, not after
- Server-derived storage keys — a filename can never address a path
- PDF / TXT / CSV extraction with page and section provenance
- Deterministic, provenance-preserving chunking (Hindi included)
- 1024-dimension vectors in `vector(1024)` with a `CHECK` constraint
- Structured logging with PII redaction
- Explicit single-document deletion with exact counts; no bulk delete exists

## What does not work yet

Stated plainly, because a provider having an implementation is not the same as
a provider working:

- **Real BGE-M3 embeddings** — implemented, never loaded. The default provider
  is `fake`: deterministic 1024-d vectors with no semantic meaning.
- **Transcription** — `local_whisper` is implemented but never executed. The
  default is `disabled`. No hosted ASR provider is reachable from this code.
- **OCR** — implemented, but the tesseract binary is absent here.
- **Video** — needs the `media` extra, not installed.
- **Retrieval** — no endpoint, no ANN index, no quality measurement. Phase 3.

## Current test state

```
241 passed, 1 skipped
```

The skip is the real-BGE-M3 test, which requires the `embeddings-local` extra
and a ~2.2 GB model download. It is reported as skipped, not as passed.

---

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, schema, data flow, what is verified |
| [docs/security-model.md](docs/security-model.md) | Auth, tenancy, uploads, logging, limitations |
| [docs/api-contract.md](docs/api-contract.md) | Endpoints, schemas, error codes |
| [docs/ingestion-contract.md](docs/ingestion-contract.md) | Extraction, chunking, status semantics |
| [docs/provider-decisions.md](docs/provider-decisions.md) | Why each provider was chosen, deferred or refused |

## Layout

```
aura/
├── apps/api/app/
│   ├── core/            config, auth, security, logging, errors
│   ├── db/              models, session
│   ├── dependencies/    auth, db, storage, config
│   ├── repositories/    owner-scoped data access
│   ├── schemas/         Pydantic request/response models
│   ├── api/v1/routes/   health, sources, documents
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
