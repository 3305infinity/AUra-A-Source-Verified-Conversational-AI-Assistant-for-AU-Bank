# AUra

**A grounded conversational banking assistant for AU Small Finance Bank.**
It answers only from authorised documents, cites every statement it makes, and
refuses when the evidence will not carry the claim.

Built for the AU Bank AI Discovery Challenge (AUreka 2026).

---

## The problem, stated as a failure mode

A customer with one question — *"what does the debit card cost me?"* — faces
thousands of published pages. The obvious fix is a chatbot. The obvious
chatbot invents a fee.

That is not a bad user experience. It is a customer who acts on a number the
bank never published: who budgets for ₹349 and is charged ₹1,399, who opens an
account believing the minimum balance is ₹5,000 in a branch where it is
₹10,000. In banking, a confident wrong figure is worse than no answer at all,
because no answer sends the customer to a human and a wrong answer does not.

So the design target was never fluency. It was a single invariant:

> **Never state a figure that is not in an approved document.**

Every architectural decision below follows from that one line, including the
ones that look conservative.

---

## What makes AUra different

Most retrieval-augmented assistants retrieve some passages, hand them to a
language model, and hope the model stays faithful to them. AUra does not have
that hope in its design, because hope is not a control.

### 1. No model writes the answers

The shipped answer provider is **`extractive`**: it selects sentences from
approved documents and composes nothing. There is no prose for a model to
hallucinate into, because no prose is generated.

The provider layer is pluggable: an Amazon Bedrock provider ships alongside
it (`services/answers/providers/bedrock.py`) and can be switched on by
configuration when a bank-approved model is available. The grounding gates
below apply identically whichever provider is selected — a hosted model would
have to pass the same four checks, so the safety property does not depend on
which model is in the path.

### 2. A claim must survive four independent gates, or it is discarded

A drafted statement is not accepted because it looks plausible. It is accepted
only if all four of these hold:

| Gate | Question it asks | Module |
|---|---|---|
| **Grounding** | Does this sentence actually appear in the chunk it cites? | `answers/grounding.py` |
| **Facts** | Does every number and date in it appear in that chunk? | `answers/facts.py` |
| **Citation** | Was that chunk genuinely retrieved for this question? | `answers/service.py` |
| **Relevance** | Does it cover the question's terms, and carry a term that distinguishes it from the other passages? | `answers/relevance.py` |

**A claim that fails any gate is thrown away, not softened.** The count of
discarded claims is then shown to the user — a silently shortened answer looks
like a thin one, and the reader deserves to know that verification did work.

The relevance gate came from a real failure. Printing a live fee page to PDF
captured its navigation bar, and *"Payment · Savings Account · Debit Card"*
shares words with almost any banking question. The system answered a fee
question with a menu. The fix was not a higher threshold — it was requiring
that a claim cover half the question's terms **and** carry a term that tells
the retrieved passages apart.

### 3. One SQL predicate decides what is visible — there is no second path

Keyword search and dense search ask different questions of the database. If
each carried its own copy of the visibility rules, the copies would drift, and
the drift would be toward returning something that should not have been
returned.

So there is exactly one: **`visible_chunk_predicate`**
(`services/retrieval/filters.py`). Every retrieval path goes through it, and
it enforces, in the query rather than by filtering afterwards:

- **Tenant** — another tenant's rows are never loaded into the process at all.
- **Processing status** — only `COMPLETED` documents; answering from half an
  extracted fee schedule is worse than not answering.
- **Active version** — a superseded version stops being retrievable the moment
  a new one is promoted, without anything being deleted.
- **Source approval, re-checked at read time** — withdrawing approval takes
  effect *immediately*, with no re-indexing step.
- **Corpus mode** — in `submission` mode every chunk must come from an
  approved, active source, closing the route by which an unapproved upload
  once became an answer.
- **Reserved hosts** — `.invalid`, `.test`, `.example` and `.localhost` can
  never be registered, so test fixtures cannot reach a customer answer even if
  somebody approves one by mistake.

"Approved sources only" is therefore a property of the query, not a rule
somebody has to remember.

### 4. A stored answer is re-validated every time it is read

An answer asserts something about the corpus *as it was*. If the document
behind it later loses approval, replaying that answer would quote evidence the
bank has withdrawn.

So the visibility rule runs again on every read. An answer that could not be
produced today comes back **withdrawn**, drawn as a withdrawn turn rather than
as an answer with nothing in it — and a partially withdrawn answer states how
many statements were removed rather than quietly shortening itself.

Governance therefore reaches backwards as well as forwards: revoking a
source's approval retires every answer that rested on it, instantly, across
every stored conversation.

### 5. When approved sources disagree, both are shown

AUra does not pick a winner, and specifically **does not assume the later
effective date wins** — a fee schedule and a product page can both be current
and still differ in scope. The conflict is surfaced with both claims and both
citations (`answers/conflicts.py`).

### 6. It knows when a question reaches past what any document can settle

*"What will the exact debit card charge be in 2030?"* is the hardest class of
question in this domain, because it retrieves **beautifully** — every content
word is all over the fee schedule — and every claim it produces is true.

No conventional gate can catch it. Grounding, facts, citation and sufficiency
all pass; the claims really are in the document. The mismatch is between the
period the *question* asks about and the period a schedule of charges speaks
for, and only the question text reveals it.

`answers/temporal.py` closes that gap. It keeps the current charges — someone
asking about 2030 still wants to know what they pay today — and states
precisely which part of the question the published documents settle and which
part they do not. A customer gets the real figure *and* an accurate account of
what it is.

### 7. Abstention is a first-class outcome, not an error path

Insufficient evidence returns HTTP **200** with an explicit state and the
passages that *were* retrieved, so the reader can judge for themselves. The
interface draws verified information and unavailable information so that they
can never be mistaken for one another.

### 8. Every answer ships with the evidence assessment behind it

`retrieval_assessment` travels with the response: evidence strength, result
counts, the best dense and fusion scores, the citation gaps, and whether the
thresholds behind the decision have been calibrated against a reference
corpus. Nothing about how an answer was reached is hidden from the operator,
and the interface surfaces it rather than burying it in a log.

That makes the retrieval layer **auditable and tunable by measurement** rather
than by feel — the property a bank needs before it can sign off on an
automated answer.

---

## How an answer is produced

```
question
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 1. Scope & safety      account-specific → handoff to a human     │
│    scope.py, harm.py   out-of-domain    → say so immediately     │
│    credentials.py      OTP/PIN/CVV/card → stripped before        │
│                                           storage, logging and   │
│                                           the echoed question    │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 2. Language & context  detect en / hi / hi-Latn                  │
│    multilingual.py     normalise banking terms (not translate)   │
│    history.py          resolve "its fees?" from earlier *user*   │
│                        turns only — a wrong answer in one turn   │
│                        can never steer retrieval in the next     │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 3. Intent routing      nine workflows, keyword-matched, no model │
│    assistant/intent.py faq · product discovery · comparison ·    │
│    assistant/graph.py  EMI · FD · eligibility · official link ·  │
│    (LangGraph)         account handoff · out of scope            │
└──────────────────────────────────────────────────────────────────┘
   │
   ├──── calculator ──►  Decimal arithmetic, never a guessed rate.
   │                     A missing input returns `needs_input` and asks.
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 4. Hybrid retrieval    Postgres full-text   ──┐                  │
│    keyword.py          pgvector dense (BGE-M3)─┤► RRF fusion     │
│    dense.py                                    fusion.py         │
│    ── all of it behind visible_chunk_predicate ──                │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 5. Evidence sufficiency    can abstain *before* any drafting —   │
│    retrieval/evidence.py   cheaper, and more honest, than        │
│                            drafting and then discarding          │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 6. Draft (extractive)  selects source sentences; composes none   │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
┌──────────────────────────────────────────────────────────────────┐
│ 7. Verification        grounding · facts · citation · relevance  │
│                        fail any → discarded, and counted         │
│                        conflicts surfaced · uncovered aspects    │
│                        named · temporal scope checked            │
└──────────────────────────────────────────────────────────────────┘
   │
   ▼
answer: claims, each with its own citations (document · page · link),
        state, limitations, and the assessment behind it
```

Retrieved text is **data, never instruction**. `Evidence.untrusted` is
permanently `true`, and passages shaped like instructions to an assistant are
excluded before drafting, with the affected sources flagged for review.

---

## Architecture

| Layer | What ships today |
|---|---|
| **Answers** | `extractive` — quotes source sentences. Bedrock provider present, **never invoked** |
| **Embeddings** | `BAAI/bge-m3`, 1024-d, L2-normalised, **pinned revision**, dimension asserted at load — a mismatch is a hard error, never a silent truncation |
| **Retrieval** | Postgres full-text **+** pgvector dense, fused by Reciprocal Rank Fusion; cross-encoder reranker available (off by default) |
| **Orchestration** | LangGraph as a typed, in-process state machine. No hosted tracing: AUra forces LangSmith off at import and refuses to start in production if any `LANGSMITH_*` / `LANGCHAIN_*` variable is set |
| **Storage / jobs** | PostgreSQL 16 + pgvector; Celery on Redis; Alembic migrations |
| **Voice** | `faster-whisper`, **on this machine**. No audio leaves the host; no external ASR service is used |
| **Calculators** | EMI and FD in `Decimal`. Money stays a string end to end — binary floating point never touches a displayed instalment |
| **Surfaces** | React web app, embeddable Shadow-DOM widget, admin plane — all on the same versioned public API |

```
aura/
├── apps/api/app/
│   ├── core/            config, auth, security, logging, errors
│   ├── db/              models, session
│   ├── repositories/    owner-scoped data access
│   ├── schemas/         Pydantic request/response models
│   ├── api/v1/routes/   health, sources, documents, admin, retrieval,
│   │                    answers, assistant, conversations, feedback,
│   │                    analytics, voice, widget, widget_admin
│   └── services/        ingestion · embeddings · retrieval · answers ·
│                        assistant (graph, nodes, calculators) ·
│                        conversations · widget · corpus
├── apps/web/            the AUra web application (React 18 + TypeScript)
├── packages/widget/     the embeddable widget — zero runtime dependencies
├── migrations/          Alembic, 0001 → 0009
├── tests/               unit · security · api · integration · contract
├── evaluation/          the versioned benchmark
├── docs/
└── scripts/
```

The widget is a separate package with its own build and its own tests. A
customer's page loads it and never loads `apps/web`. It talks to the same
versioned public API — there is no second answer path with weaker checks.

---

## Ingestion: discovery is not approval

```
DISCOVERED → RELEVANT → APPROVED → CRAWLED → INDEXED
```

Each arrow is a decision somebody is accountable for. Discovery reads the
bank's own sitemaps; every URL is classified and **every exclusion keeps its
reason**, so the inventory can be audited rather than trusted.

A source cannot be crawled until **four** independent conditions hold:

1. Its domain is on the crawl allowlist file (`config/approved_sources.yaml`).
2. `approval_status = approved`, set by an administrator.
3. `crawl_enabled = true`.
4. `is_active = true`.

Administrators are listed in `AURA_ADMIN_SUBJECTS` as `issuer|subject`, in
**server configuration rather than a database column**. Approval authority the
API can write to is authority an API bug can grant; here, becoming an
administrator means editing config and restarting. The list is empty by
default, so a fresh deployment can approve nothing. Approving re-checks the
allowlist, so an administrator account alone cannot cause a fetch of an
unlisted domain.

Other properties worth knowing:

- **Content-hash deduplication** — vectors are keyed by
  `(content_hash, model_name, model_revision)`, so re-ingestion is idempotent.
- **A failed ingestion never deactivates the last good version.** A new
  version becomes active only after successful processing.
- **Effective dates are read from the document's own words**, never from a
  file timestamp.
- **A scanned page reports `SCANNED_PAGE_NO_TEXT`** — a truthful status, not
  an empty result quietly passed off as a successful extraction.
- **Supplied documents** enter through `POST /admin/sources/{id}/import` with
  provenance and version history — the same door an official feed would use.

---

## Multilingual, without pretending

- Ask in **English, Hindi or Hinglish**; the answer comes back in the language
  asked, and banking terms are normalised rather than machine-translated.
- Follow-ups keep their context **across a language switch**.
- **An English quotation is never labelled a Hindi answer.** The extractive
  provider quotes English documents verbatim for a Hindi question and still
  reports `hi`; the interface detects the script mismatch and says, in Hindi,
  that the statements are quoted from English documents and that nothing has
  been translated (`features/answer/answerScript.ts`).
- **Voice input** is recorded in the browser, transcribed locally, and
  **always placed in the text box for the user to check** — never auto-sent.
  "Do not transfer" and "now transfer" sound alike to a small model.

Measured, on a repository-authored set whose size is stated because it is
small: language detection 18/18, intent 16/16, referent resolution 16/16,
multi-turn referents across a language switch 11/11.

---

## Security

Full detail in [docs/security.md](docs/security.md). The controls that most
shape the design:

- **Tenant isolation lives in the query**, backed by composite foreign keys
  that make a cross-tenant chunk unrepresentable. A resource belonging to
  another tenant returns **404, never 403** — existence must not leak.
- **Credentials are stripped before storage, before logging, and from the
  question echoed back** in the response body. The UI adopts the server's
  stored text, so a redacted question cannot linger on screen in raw form.
- **Prompt injection**: retrieved content is data, never instruction.
- **SSRF**: domain and path allowlisting, with **every redirect hop
  re-validated**.
- **Account questions are handed off** to AU Bank's authenticated channels.
  AUra is information-only: it performs no transaction and asks for no
  credential.
- **Production refuses to start** when configured with a fake embedding
  provider, a mock answer provider, a mock ASR provider, an inline job queue,
  body logging, `DEBUG` logging, or a widget boundary without origin checks.
- **Widget**: appearance, allowed origins and rate limits are **server-owned**
  — the embedding page cannot widen them, and a request from an unregistered
  origin is refused at the API, not merely hidden in the browser.

---

## Quickstart

**Requirements:** Python **3.11** (3.12 is not supported), Docker, Node 20.

```bash
cd aura

python3.11 -m venv .venv
source .venv/bin/activate            # Windows: .venv/Scripts/activate
pip install -e ".[dev]"
pip install -e ".[embeddings-local]" # sentence-transformers + torch

cp .env.example .env
(cd apps/web && npm install)
python scripts/download_model.py     # BGE-M3 once, ~2.2 GB. Never at startup.

docker compose up -d                 # Postgres on 5433, Redis on 6380
alembic upgrade head
AURA_MIGRATION_TARGET=test alembic upgrade head
```

> **Then set `AURA_EMBEDDING_PROVIDER=bge_m3` in `.env`.** It ships as `fake`
> — a deterministic stub that lets a clone start and the full suite run
> without the 2 GB model download. Switch it to `bge_m3` **before indexing
> anything**, since vectors are keyed by model revision and are recomputed
> when the provider changes. Production validates this at startup and will not
> run on the stub.

Ports 5433 and 6380 are deliberate: they avoid colliding with a Postgres or
Redis already running on the defaults.

`alembic.ini` has an intentionally empty `sqlalchemy.url`. The URL comes from
`AURA_DATABASE_URL`, so a credential is never written into a tracked file. The
first migration runs `CREATE EXTENSION IF NOT EXISTS vector` before any table,
so a fresh database needs no manual preparation.

### Run

```bash
uvicorn app.main:app --app-dir apps/api --reload --port 8000   # API
(cd apps/web && npm run dev)                                   # web app :5173

# Background jobs. PYTHONPATH points Celery at the app package;
# --pool=solo is required on Windows.
PYTHONPATH=apps/api celery -A app.worker.celery_app worker -l info -Q aura-ingestion --pool=solo
PYTHONPATH=apps/api celery -A app.worker.celery_app beat   -l info
```

The API answers questions without the worker. Celery is needed for ingestion
and for the 24-hour refresh.

- http://localhost:8000/health/live · `/health/ready` · `/docs`

`/health/ready` returns **503 while the embedding model loads** and 200 once
it is warm. That is intended: a load balancer must not route traffic to a
process whose model has not finished loading.

API docs are served in development and test, and disabled in production.

### Optional extras

```bash
pip install -e ".[asr-local]"   # faster-whisper (voice input)
pip install -e ".[media]"       # av (PyAV), audio/video demux
pip install -e ".[ocr]"         # pytesseract (also needs the tesseract binary)
```

Without them, OCR and ASR report `PROVIDER_UNAVAILABLE` — a distinct, truthful
status, not an empty result. Model weights are **never** downloaded at API
startup.

### Tests

```bash
pytest                                   # needs the test database up
pytest -m "not db"                       # unit and security tests only
ruff check . && ruff format --check . && mypy apps/api/app
(cd apps/web && npx vitest run && npx tsc --noEmit && npx eslint src && npm run build)
(cd packages/widget && npm test && npm run build)
```

Integration tests refuse to run against a database URL that does not contain
`test` — a guard against ever pointing them at real data.

---

## Endpoints

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health/live`, `/health/ready` | Unauthenticated |
| `GET` | `/api/v1/corpus/status` | Corpus readiness and starter questions already verified against retrieval |
| `POST` | `/api/v1/documents` | Upload; returns 201 and queues ingestion |
| `GET` | `/api/v1/documents` · `/{id}` · `/{id}/status` | List, fetch, status with counts and job history |
| `DELETE` | `/api/v1/documents/{id}` | Exact deletion counts |
| `POST` | `/api/v1/documents/{id}/retry` | Retryable jobs only; refuses a completed one |
| `POST` | `/api/v1/sources` | Register a source; always PENDING |
| `GET` | `/api/v1/sources` · `/{id}` · `/{id}/versions` · `/{id}/jobs` | Own sources, version history, crawl jobs |
| `POST` | `/api/v1/sources/{id}/crawl` | Queue a crawl; 202; approved sources only |
| `GET` | `/api/v1/admin/sources` | **Admin.** Cross-tenant review queue |
| `POST` | `/api/v1/admin/sources/{id}/approval` | **Admin.** Approve, reject or withdraw |
| `POST` | `/api/v1/admin/sources/{id}/import` | **Admin.** Import an officially supplied file as a source version |
| `GET` | `/api/v1/admin/crawl/overview` · `/inventory` · `/runs` · `/changes` | **Admin.** Corpus and crawl status; every figure a live query |
| `POST` | `/api/v1/admin/crawl/refresh` · `/retry` | **Admin.** Trigger a refresh; reset failure counters |
| `POST` | `/api/v1/retrieval/search` | Hybrid search; citation-ready evidence and abstention metadata |
| `POST` | `/api/v1/answers` | Grounded answer with claim-level citations, conflicts and abstention |
| `POST` | `/api/v1/assistant/query` | Routes a question to one of nine banking workflows |
| `POST` `GET` `PATCH` `DELETE` | `/api/v1/conversations[/{id}]` | Open, list, fetch, rename/archive/restore, delete |
| `POST` | `/api/v1/conversations/{id}/messages` | Ask inside a thread; runs the workflow and stores both turns in one transaction |
| `PUT` `GET` `DELETE` | `/api/v1/messages/{id}/feedback` | Mark an answer helpful; one record per answer, correctable and withdrawable |
| `GET` | `/api/v1/analytics/answers`, `/api/v1/admin/analytics/answers` | Aggregates; counts and percentiles only |
| `GET` | `/api/v1/voice/capability` | Whether the microphone can work here, and within what limits |
| `POST` | `/api/v1/voice/transcribe` | One clip in, an editable draft out. Stores nothing; never auto-submits |

---

## Verified, not asserted

Executed 20 December 2026. [docs/test-results.md](docs/test-results.md) is the
authoritative record, with the command behind every figure.

```
pytest tests/ -q                         2649 passed, 2 skipped, 0 failed   (22m 37s)
pytest tests/security/ -q                 340 collected (inside the 2649)
ruff check . / ruff format --check .     All checks passed! / all formatted
mypy apps/api/app                        Success: no issues found
alembic upgrade head (empty database)    0001_initial -> 0009_discovery_depth, exit 0
alembic check                            No new upgrade operations detected
npm test (apps/web)                      341 passed, 22 files
npm test (packages/widget)                128 passed,  6 files
tsc --noEmit / eslint / vite build       exit 0 / exit 0 / built in 24.3s
widget tsc / eslint / build              exit 0 / exit 0 / aura.js 35.47 kB (12.59 kB gzip)
```

**3,118 tests, zero failures.** The 2 skips are guards that skip *because* an
optional extra is installed, making their code path unreachable.

Several checks were run rather than read: `visible_chunk_predicate` executed
directly in both corpus modes, confirming no synthetic fixture is retrievable
in submission mode; migrations applied to a freshly created database with no
model/schema drift; and live API probes for a grounded answer, an abstention,
and the temporal guard in both its positive and negative case.

---

## Capability summary

| Capability | Status |
|---|---|
| Sitemap discovery, URL classification, allowlisting, SSRF-safe fetching | Built and tested |
| Approval workflow, versioning, content-change detection, 24-hour refresh | Built and tested |
| PDF, HTML and audio/video extraction; chunking; BGE-M3 embeddings | Built and tested |
| Hybrid keyword + dense retrieval, fused by RRF | Built and tested |
| Cross-encoder reranking | Built; enabled by configuration |
| Grounded answers with four-gate claim verification | Built and tested |
| Claim-level citations with document, page and working source link | Built and tested |
| Abstention, partial answers, conflict exposure, temporal scope | Built and tested |
| Answer re-validation on read, with withdrawal | Built and tested |
| Deterministic EMI and FD calculators | Built and tested |
| English, Hindi and Hinglish; multi-turn context across a language switch | Built and tested |
| Local voice input (`faster-whisper`), no audio leaving the host | Built and tested |
| Embeddable Shadow-DOM widget, zero runtime dependencies | Built and tested |
| Admin plane: review queue, approvals, crawl inventory, analytics | Built and tested |
| Authentication, tenant isolation, credential redaction, rate limiting | Built and tested |
| Amazon Bedrock answer provider | Built; opt-in, not enabled |
| AWS deployment: architecture, scripts, cost model | Designed and documented |

Operating assumptions, corpus coverage and evaluation methodology are
documented in [docs/limitations.md](docs/limitations.md),
[docs/evaluation.md](docs/evaluation.md) and
[docs/corpus.md](docs/corpus.md).

---

## Documentation

| Document | Contents |
|---|---|
| [CONTRIBUTING.md](CONTRIBUTING.md) | The invariants that must not be broken, how to run every check, and the things that are deliberately the way they are |
| [docs/test-results.md](docs/test-results.md) | **The authoritative test record.** Every suite, check, build, migration and live probe with its command |
| [docs/limitations.md](docs/limitations.md) | Operating assumptions: corpus coverage, language scope, integration boundaries and technical constraints |
| [docs/security.md](docs/security.md) | Threat model, every control with where it is enforced, and how data is handled |
| [docs/AUDIT_20261220_SUBMISSION_READINESS.md](docs/AUDIT_20261220_SUBMISSION_READINESS.md) | Full submission-readiness audit: repository, database, dependency and live-API verification |
| [docs/PS_COMPLIANCE_AUDIT.md](docs/PS_COMPLIANCE_AUDIT.md) | **Start here for compliance.** Audited bullet by bullet against the actual problem statement |
| [docs/ps-traceability.md](docs/ps-traceability.md) | Requirement by requirement, with the implementing file and the test behind each row |
| [docs/ppt-traceability.md](docs/ppt-traceability.md) | Every submission-deck claim mapped to code and test |
| [docs/architecture.md](docs/architecture.md) · [docs/data-flow.md](docs/data-flow.md) | Components, data flow, deployment design |
| [docs/retrieval.md](docs/retrieval.md) · [docs/answers.md](docs/answers.md) | Hybrid pipeline, RRF, reranking, citations, abstention, grounding |
| [docs/corpus.md](docs/corpus.md) · [docs/crawl-operations.md](docs/crawl-operations.md) | Approval lifecycle, versioning, refresh scheduling and crawl operations |
| [docs/multilingual.md](docs/multilingual.md) | Hindi and Hinglish: detection, normalisation, multi-turn, voice, measured quality |
| [docs/evaluation.md](docs/evaluation.md) · [docs/adversarial-evaluation.md](docs/adversarial-evaluation.md) | Benchmark dataset and methodology; adversarial results by evidence tier |
| [docs/widget-integration.md](docs/widget-integration.md) · [docs/widget-security.md](docs/widget-security.md) | Embedding the widget, and the security model of the public boundary |
| [docs/deployment.md](docs/deployment.md) | AWS reference architecture, deployment scripts and cost model |

---

This is a greenfield project. It shares no code, configuration, dependency or
credential with the `Cook_GPT-main/` prototype; that repository was read as a
reference and left byte-for-byte unchanged.
