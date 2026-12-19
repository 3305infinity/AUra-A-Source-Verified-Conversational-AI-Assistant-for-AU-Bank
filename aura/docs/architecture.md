# Architecture

The AUra backend: authentication, tenant isolation, PostgreSQL + pgvector,
ingestion and embedding, hybrid retrieval, grounded answer generation with
claim-level evidence verification, and a LangGraph workflow layer on top.

**The chat experience is not implemented**, nor is any hosted LLM provider.
Both `POST /api/v1/answers` and `POST /api/v1/assistant/query` are single-turn:
no session history, no follow-up resolution. The answer providers quote
retrieved evidence or refuse; none generates prose, and the workflow layer
adds no model of its own. See "Retrieval and answer layering" and
"Orchestration layer" below for what the request path actually is.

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
  │  storage      │        │  retrieval       │      │  embeddings      │
  │               │        │  answers         │      │  retrieval       │
  │               │        │  assistant       │      │  answers         │
  │               │        │  conversations   │      │  assistant       │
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
                        │ conversations /       │
                        │ conversation_messages │
                        └───────────────────────┘
```

The browser half is `apps/web` (React + Vite). Clerk signs the user in there,
and the session token is the only thing the API trusts about who is calling —
see [its README](../apps/web/README.md) for the two authentication modes and
what each one verifies.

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
| `services/assistant/` | Intent routing, the graph, workflow nodes | Retrieve outside its single evidence node, or accept an owner id from state |
| `services/assistant/calculators/` | Exact `Decimal` EMI and FD arithmetic | Import a provider, a model or the graph; look up or default a rate |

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

### Orchestration layer

```
POST /api/v1/assistant/query
  └─ AssistantService            (seeds owner_id from the verified token)
       └─ LangGraph StateGraph   (compiled once per process, acyclic)
            │
            ├─ classify ──▶ emi / fd         → Decimal arithmetic, no retrieval
            ├─ classify ──▶ handoff/refusal  → no retrieval at all
            └─ classify ──▶ evidence         ← the ONLY node that retrieves
                               └─ AnswerService (the stack above, unchanged)
                                    └─ faq / discovery / comparison /
                                       eligibility / official_link
```

Three invariants:

* **The graph is a DAG.** Execution cannot loop whatever the state says — a
  stronger guarantee than a step budget, which only bounds a loop that already
  exists. A `recursion_limit` of 16 and a wall-clock timeout sit behind it as
  backstops so a future edit that adds a cycle fails loudly. A test walks the
  compiled edges and asserts acyclicity.
* **One retrieval path, still.** Five workflows need documents and all five go
  through the single `evidence` node calling `AnswerService`. A new workflow
  cannot quietly acquire its own retrieval with its own filters.
* **Routing happens before retrieval.** Intent is decided from the question by
  pattern, so retrieved content cannot re-route a request or talk the router
  out of an account-specific refusal.

LangGraph is used here purely as a typed state machine — no agent loop, no
tool-calling, no model. See [workflows.md](workflows.md).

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

```
users
    │
    └──< conversations
          id (pk), owner_id → users.id CASCADE
          title, archived_at, created_at, updated_at
          UNIQUE(id, owner_id)                    ← composite FK target
          CHECK (length(title) > 0), CHECK (length(title) <= 200)
          INDEX (owner_id, archived_at, updated_at)   ← the sidebar query
            │
            └──< conversation_messages
                  id (pk)
                  (conversation_id, owner_id) → conversations(id, owner_id) CASCADE
                  role (enum: user | assistant), content, created_at
                  intent, status, payload (jsonb), client_message_id
                  CHECK (length(content) <= 8000)
                  UNIQUE(conversation_id, client_message_id, role)  ← idempotency
                  INDEX (conversation_id, created_at)
```

**Why `role` is part of the idempotency key.** One submission legitimately
writes *two* rows — the question and the answer — so a two-column
`(conversation_id, client_message_id)` constraint rejected the very pair it
exists to protect. With `role` included it still forbids what it should: a
second question, or a second answer, under one key.

**Why `created_at` defaults to `clock_timestamp()`.** PostgreSQL's `now()` is
transaction-*start* time, so a question and its answer — written in one
transaction — shared a timestamp, and the transcript could come back with the
answer above the question it replied to. `clock_timestamp()` is per-statement
wall clock. Ordering is `(created_at, role)`, with the role as a deterministic
tiebreak rather than the random UUID the ordering previously fell through to.

**Why the message role enum has no `system`.** AUra sends no system prompt,
because no model is prompted. A value for one would imply otherwise.

**Why both conversation models omit title and content from `__repr__`.** A
stray debug line must not print what someone asked their bank (SEC-10).

### Crawl inventory and refresh runs (migration `0005_crawl_inventory`)

```
discovered_urls                       the inventory: "this URL exists"
  id (pk), owner_id → users.id CASCADE
  original_url, final_url, canonical_url
  UNIQUE(owner_id, canonical_url)     ← re-discovery updates, never duplicates
  discovery_method, discovered_from_url
  page_category, content_kind, inclusion, priority (0..100)
  inclusion_reason, exclusion_class, exclusion_reason
  http_status, content_type, content_hash
  first/last_discovered_at, last_crawl_attempt_at, last_successful_crawl_at
  failure_reason, failure_count
  source_id → sources.id SET NULL     ← null until approved
  CHECK (inclusion <> 'EXCLUDED' OR exclusion_reason IS NOT NULL)

refresh_runs                          one batch crawl
  id (pk), owner_id → users.id CASCADE
  trigger, status, triggered_by
  started_at, finished_at, heartbeat_at
  urls_{discovered,eligible,crawled,changed,unchanged,failed}
  documents_indexed, pdfs_{discovered,indexed}, failure_summary
  UNIQUE INDEX (owner_id) WHERE status = 'RUNNING'   ← the concurrency lock

content_changes                       append-only history
  id (pk), owner_id, (source_id, owner_id) → sources(id, owner_id) CASCADE
  refresh_run_id, previous_version_id, new_version_id
  category, affects_retrieval, processing_status, detected_at, details (jsonb)
```

**Why `discovered_urls` is not merged into `sources`.** A source is
*permission* — an administrator approved it and its domain is on the operator
allowlist. An inventory row is *knowledge* — the URL exists. Merging them would
mean discovering a URL granted the right to fetch it, and would collapse five
distinguishable numbers (discovered, relevant, approved, crawled, indexed) into
one ambiguous "source" count.

**Why the exclusion CHECK exists.** The brief forbids silently discarding a
URL. An exclusion with no reason is that discard wearing a label, so the
database refuses to store one.

**Why `source_id` is `SET NULL`, not `CASCADE`.** De-registering a source must
not erase the knowledge that its URL exists.

**Why `refresh_runs` exists alongside `crawl_runs`.** `crawl_runs` records
*per-source* attempts. "Which page failed?" and "did last night's refresh
finish?" are different questions, and conflating them is how an incomplete run
gets reported as a success.

**Why the lock is a partial unique index.** `begin_run` inserts and lets
PostgreSQL reject the loser rather than checking first. A check-then-insert has
a window that two racing workers can both pass through, which is exactly the
duplicate concurrent crawl the brief forbids.

**Why `content_changes` stores no text.** It points at two `source_versions`
rows, so the evidence stays the version history. A change log that copied page
text would be a second, unversioned corpus.

**Why `owner_id` is denormalised onto chunks and embeddings.** It is derivable
through `documents`, but carrying it directly means every query can filter on
`owner_id` without a join — so a tenant predicate is never omitted because the
join made it look unnecessary. The composite foreign keys then make a
cross-tenant row *unrepresentable* rather than merely unlikely.

**The ANN index.** `ix_embeddings_vector_hnsw` is an HNSW index on
`embeddings.vector` using `vector_cosine_ops`, added with hybrid retrieval and
declared on the model so `alembic check` detects drift against it.

HNSW rather than IVFFlat because IVFFlat needs representative data to choose
`lists`, and there is no representative corpus yet. **Its build parameters are
left at pgvector's defaults and have not been tuned**, which needs a real
corpus to do honestly — so index *recall* is not claimed, only that the index
exists and is used instead of a sequential scan.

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

The entry point takes a document ID and does all its work behind one call. That
shape is what let ingestion move onto a Celery worker by changing the caller
rather than the pipeline: `job_queue` defaults to `celery`, and `inline` — which
runs extraction, transcription and embedding inside the HTTP request — is
refused in production by `Settings` validation.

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
| Intent routing order, including Devanagari phrasings | `tests/unit/test_assistant_routing.py` |
| The graph is acyclic and the calculator/refusal paths cannot reach retrieval | same |
| EMI and FD figures match published values, computed in `Decimal` | `tests/unit/test_assistant_calculators.py` |
| All nine workflows end-to-end over a synthetic corpus | `tests/integration/test_assistant_workflows.py` |
| A comparison attribute absent from the corpus stays `null` | same |
| Account-specific questions hand off, with and without supplied inputs | `tests/security/test_assistant_security.py` |
| A client cannot supply `owner_id` or evidence to the assistant | same |
| LangSmith tracing stays off, and production start is refused if it was set | same |
| No LangChain model-provider package is installed | same |
| A conversation round trips: create, ask, reopen, rename, archive, restore, delete | `tests/api/test_conversations_api.py` |
| A resubmitted `client_message_id` replays instead of asking twice | same |
| An exact instalment survives storage as a string, not a float | same |
| A question and its answer keep their order across several turns | same |
| Retrieval diagnostics are stored and returned unchanged on reload | same |
| One tenant cannot read, rename, archive, delete or write into another's thread | `tests/security/test_conversation_security.py` |
| The composite FK rejects a cross-tenant message insert *and* update | same |
| A crash mid-submission stores no question, no title and no burnt key | same |
| No question, title, answer or token reaches a log at DEBUG | same |
| A header or body claiming another identity changes nothing | same |
| The Clerk publishable-key guard rejects a secret key | `apps/web/src/features/auth/auth.test.tsx` |
| The built bundle contains no secret, including in source maps | `grep` over `dist/` (see report) |

## Verified against real models

122 tests marked `real_embeddings`, `asr_local` or `ffmpeg` execute against the
actual models rather than stubs — `pytest -m "real_embeddings or asr_local or
ffmpeg"` → **122 passed**. They cover:

- Real BGE-M3 embeddings (pinned revision, loaded from the local HF cache)
- Real transcription via `local_whisper` (faster-whisper)
- Video audio-track demux via `av` + the `ffmpeg` binary

These skip — never silently pass against a fake provider — when the model or
binary is absent.

## Still not verified

- **Real OCR.** The tesseract binary and `pytesseract` are both absent here.
- **GPU execution.** Both models accept `cuda`; neither has been run on one.
- **HNSW index recall.** The index exists and is used; its build parameters are
  pgvector defaults, untuned.
- **Retrieval and answer quality against real AU Bank content.** What has been
  measured runs against synthetic fixtures describing a bank that does not
  exist, and is not an AU Bank benchmark.
- **Routing accuracy on real customer phrasing.** Routing is tested against
  phrasings chosen by its own author, which is a check on the rules, not an
  estimate of how often real questions land in the right workflow.
- **The signed-in Clerk path.** No publishable key was available, so sign-in,
  sign-out and token refresh across a real lapse have not been run against a
  Clerk instance. The backend's token verification is unchanged by this phase
  and is tested against locally minted RS256 JWTs; the frontend's mode
  selection, key guard and 401 handling are unit-tested with the provider
  mocked. What remains unverified is the live round trip.
- **Conversation storage at scale.** Pagination is bounded and indexed, but no
  thread with thousands of turns and no account with thousands of threads has
  been measured.

See [provider-decisions.md](provider-decisions.md).

## Known limitations

See [security-model.md](security-model.md) §9. The ones that most affect
planning: no rate limiting, no audit log, parsers run in-process on the worker,
local filesystem storage.
