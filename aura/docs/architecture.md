# Architecture

AUra Phase 1 — the backend foundation: authentication, tenant isolation,
PostgreSQL + pgvector, ingestion and embedding.

Retrieval, LangGraph orchestration, evidence verification and the chat
experience are **not** in this phase.

---

## Component map

```
                      ┌──────────────────────────────┐
  Bearer JWT  ───────▶│  FastAPI (apps/api/app)      │
                      │                              │
                      │  main.py    app factory,     │
                      │             lifespan, CORS,  │
                      │             error handlers   │
                      └──────────────┬───────────────┘
                                     │
          ┌──────────────────────────┼──────────────────────────┐
          ▼                          ▼                          ▼
  ┌───────────────┐        ┌──────────────────┐      ┌──────────────────┐
  │ dependencies/ │        │   api/v1/routes  │      │    services/     │
  │  auth  (JWT→  │        │  health          │      │  storage         │
  │   tenant)     │        │  sources         │      │  upload_validation│
  │  db, config,  │        │  documents       │      │  ingestion       │
  │  storage      │        │                  │      │  embeddings      │
  └───────┬───────┘        └────────┬─────────┘      └────────┬─────────┘
          │                         │                         │
          │                         ▼                         │
          │                ┌──────────────────┐               │
          └───────────────▶│  repositories/   │◀──────────────┘
                           │  owner-scoped    │
                           │  queries only    │
                           └────────┬─────────┘
                                    ▼
                        ┌───────────────────────┐
                        │ PostgreSQL 16         │
                        │ + pgvector            │
                        │ users / sources /     │
                        │ documents / chunks /  │
                        │ embeddings(vector1024)│
                        └───────────────────────┘
```

## Responsibilities

| Module | Owns | Explicitly does not |
|---|---|---|
| `core/config.py` | Env-driven settings, production safety validation | Read anything at request time |
| `core/auth.py` | JWT verification, `AuthenticatedIdentity` | Touch the database |
| `core/security.py` | JWKS fetch, cache, rotation | See token contents (only `kid`) |
| `core/logging.py` | Structured logging, PII redaction | Decide what to log |
| `core/errors.py` | Error taxonomy, safe responses | Leak internals |
| `dependencies/auth.py` | Identity → `User` row | Accept identity from a body |
| `repositories/` | Owner-scoped queries | Expose un-scoped accessors |
| `api/v1/routes/` | HTTP shape, status codes | Contain business logic |
| `services/ingestion/` | Extract → chunk | Know about HTTP or auth |
| `services/embeddings/` | Text → 1024-d vectors | Choose a provider implicitly |
| `services/storage/` | Blob write/read/delete | Derive paths from user input |
| `services/retrieval/` | Keyword + dense search, RRF, reranking, evidence | Generate prose, or trust an unfiltered chunk id |
| `services/answers/` | Claim verification, conflicts, abstention, scope | Query chunks itself, or let a provider emit a finished claim |

The dependency direction is strictly inward: routes depend on repositories and
services; services do not import routes; `core/` imports nothing from `app/`
except `core/`.

### Retrieval and answer layering

```
POST /api/v1/answers
  └─ AnswerService
       ├─ scope check            (refuses before any retrieval)
       ├─ RetrievalService       ← the ONLY retrieval pipeline
       │    ├─ KeywordRetriever  (tsvector + ts_rank_cd)
       │    ├─ DenseRetriever    (BGE-M3 + pgvector)
       │    ├─ RRF fusion
       │    └─ optional reranker
       ├─ sanitise evidence      (strip injected instructions)
       ├─ AnswerProvider.draft() (proposes DraftClaims only)
       ├─ grounding              (every number must be in a cited chunk)
       └─ conflicts → state
```

Two invariants hold this together:

* **`services/answers/` never queries chunks.** It invokes
  `RetrievalService`, so tenant, approval and active-version filtering happen
  once, in SQL, with no second path in. A client cannot supply evidence;
  attempting to is a 422.
* **A provider cannot construct a `Claim`.** It returns `DraftClaim`s and the
  service verifies them. That is what makes the safety properties hold for a
  provider that has not been written yet.

---

## Authentication flow

```
Client                    AUra                        Clerk
  │                         │                           │
  │ Authorization: Bearer   │                           │
  ├────────────────────────▶│                           │
  │                         │ 1. read kid/alg (header)  │
  │                         │    reject non-RSA         │
  │                         │ 2. key by kid ────────────┤ JWKS (cached)
  │                         │◀──────────────────────────┤
  │                         │ 3. verify sig, exp, nbf,  │
  │                         │    iat, iss, aud          │
  │                         │ 4. require non-empty sub  │
  │                         │ 5. (iss, sub) → User row  │
  │                         │    verbatim, no folding   │
  │◀────────────────────────┤                           │
```

Full detail, including the fail-closed and rotation behaviour, is in
[security-model.md](security-model.md).

---

## Database schema

```
users
  id (uuid, pk)
  auth_issuer, auth_subject      UNIQUE(auth_issuer, auth_subject)  ← case-sensitive
  created_at, updated_at
    │
    ├──< sources
    │     id (pk), owner_id → users.id CASCADE
    │     canonical_url, title, source_type, approval_status (default PENDING)
    │     UNIQUE(owner_id, canonical_url)
    │
    └──< documents
          id (pk), owner_id → users.id CASCADE
          source_id → sources.id SET NULL
          original_filename, storage_key (UNIQUE), mime_type,
          file_size, content_hash (sha256), version, processing_status
          UNIQUE(id, owner_id)                    ← composite FK target
          UNIQUE(owner_id, content_hash, version)
            │
            └──< chunks
                  id (pk), (document_id, owner_id) → documents(id, owner_id) CASCADE
                  chunk_index, content, page_number, section_title,
                  start_time_seconds, end_time_seconds, metadata (jsonb)
                  UNIQUE(id, owner_id)            ← composite FK target
                  UNIQUE(document_id, chunk_index)
                    │
                    └──< embeddings
                          id (pk), (chunk_id, owner_id) → chunks(id, owner_id) CASCADE
                          model_name, model_revision, dimension, normalized,
                          vector  vector(1024)
                          UNIQUE(chunk_id, model_name)
                          CHECK (dimension = 1024)
```

**Why `owner_id` is denormalised onto chunks and embeddings.** It is derivable
through `documents`, but carrying it directly means every query can filter on
`owner_id` without a join — so a tenant predicate is never omitted because the
join made it look unnecessary. The composite foreign keys then make a
cross-tenant row *unrepresentable* rather than merely unlikely.

**Why no ANN index yet.** IVFFlat needs representative data to choose `lists`,
and HNSW build parameters should be tuned against a real corpus. Retrieval is
Phase 3; exact search is correct and fast at Phase 1 volumes. Adding the index
now would be guessing.

---

## Upload lifecycle

```
POST /api/v1/documents
  1. verify JWT → User                       401 / 503 on failure
  2. validate filename + declared MIME       415 (before any write)
  3. verify source ownership, if given       404
  4. stream to temp file, counting bytes     413 as soon as the cap is passed
     fsync → os.replace (atomic)
  5. magic-byte check on stored bytes        415  ← blocks evil.exe.pdf
  6. INSERT document row (PENDING)
  7. COMMIT
     on any failure in 4-7: delete the blob
```

Blob before row, deliberately: a committed row pointing at a missing file is a
corrupt catalogue; an orphaned blob is reclaimable garbage.

Deletion runs the other way — row, commit, then blob — so a rolled-back
transaction never leaves a row pointing at nothing.

## Ingestion pipeline

```
Document ──▶ registry.get(ext) ──▶ Extractor.extract()
                                        │
                   ┌────────────────────┼────────────────────┐
                   ▼                    ▼                    ▼
              COMPLETED              EMPTY        PROVIDER_UNAVAILABLE / FAILED
                   │                    │                    │
                   ▼                    ▼                    ▼
            chunk_extraction()   COMPLETED,          status recorded,
                   │             0 chunks            file retained for reprocessing
                   ▼
            embed_documents()  ──▶ 1024-d vectors
                   │
                   ▼
            INSERT chunks + embeddings  ──▶ COMPLETED
```

`PROVIDER_UNAVAILABLE` is a first-class outcome, distinct from `FAILED`: a
capability being switched off is not a document being broken, and the file can
be re-processed once the capability is enabled. Contract detail in
[ingestion-contract.md](ingestion-contract.md).

Phase 1 runs this synchronously. The entry point takes a document ID and does
all its work behind one call, so Phase 2 moves it onto a worker by changing the
caller, not the pipeline.

---

## Verified behaviour

Every item below corresponds to a test that was **executed**. Nothing here is
inferred from code reading.

| Behaviour | Evidence |
|---|---|
| App starts, migrations apply, pgvector enabled | `alembic upgrade head` on live PG |
| Liveness + readiness, readiness checks DB and pgvector | `tests/api/test_health.py` |
| Invalid/expired/wrong-issuer/wrong-audience/unsigned tokens rejected | `tests/security/test_authentication.py` |
| `alg:none` and wrong-key signatures rejected | same |
| Protected routes 503 when Clerk unconfigured | same |
| The four SEC-02 identity cases stay distinct | `tests/security/test_identity_collisions.py` |
| Cross-tenant read and delete blocked at the API | `tests/security/test_tenant_isolation.py` |
| Cross-tenant chunk rejected by the database | same |
| Path traversal, filename collision, oversized, wrong-type uploads | `tests/security/test_upload_security.py` |
| `evil.exe.pdf` rejected by magic bytes | same |
| PDF / TXT / CSV extraction with provenance | `tests/unit/test_extractors.py` |
| Devanagari round-trips through the full pipeline | `tests/integration/` |
| OCR and ASR report `PROVIDER_UNAVAILABLE`, not empty | `tests/unit/test_extractors.py` |
| Deterministic chunking, provenance preserved | `tests/unit/test_chunking.py` |
| 1024-d vectors stored in and read from `vector(1024)` | `tests/integration/` |
| Wrong-dimension vectors rejected | same |
| pgvector distance search executes | same |
| PII redaction patterns | `tests/unit/test_logging_redaction.py` |

## Not verified in Phase 1

- Real BGE-M3 embeddings (model never loaded)
- Real transcription (`local_whisper` never run)
- Real OCR (tesseract binary absent)
- Video demux (`av` not installed)
- Retrieval quality of any kind

See [provider-decisions.md](provider-decisions.md).

## Known limitations

See [security-model.md](security-model.md) §9. The ones that most affect
planning: no rate limiting, no audit log, synchronous ingestion, parsers run
in-process, local filesystem storage.
