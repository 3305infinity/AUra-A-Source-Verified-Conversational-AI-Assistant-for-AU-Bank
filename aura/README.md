# AUra — API

Backend foundation for AUra, a conversational banking-information assistant
built for the AU Bank AI Discovery Challenge.

**Phases 1 and 2 are complete**, and so are hybrid retrieval, grounded answer
generation and workflow orchestration. That is the foundation (authentication,
tenant isolation, PostgreSQL + pgvector), the knowledge ingestion and indexing
engine (PDF, web crawling, audio/video transcription, chunking, embeddings,
versioning, background jobs), hybrid retrieval over that index (`POST
/api/v1/retrieval/search`), a grounded answer endpoint (`POST
/api/v1/answers`) that verifies every claim against its cited evidence, and a
LangGraph-orchestrated assistant endpoint (`POST /api/v1/assistant/query`)
that routes a question to one of nine banking workflows. Conversations are now
**persistent**: `/api/v1/conversations` stores each thread against the signed-in
account, with the full structured answer — citations, calculator figures,
abstentions and all — so a reopened thread renders what the user actually saw.

A React frontend lives in [apps/web/](apps/web/) and runs against this API end
to end; its README covers starting all four processes and setting up Clerk.

**Follow-up questions work.** A thread is now a context window as well as a
record: "what about its fees?" is rewritten into a standalone question using
earlier turns, then answered through the ordinary pipeline with freshly
retrieved evidence. Referents come from earlier *user* turns only, so a wrong
answer in one turn cannot steer retrieval in the next.

An **AWS Bedrock provider** exists but **has never made a real call** — this
environment has no AWS credentials and no model identifier was supplied, and
no model id is guessed at anywhere in the codebase. The shipped answer
providers are `disabled` (default), `extractive` (quotes evidence verbatim),
`bedrock` (opt-in, unconfigured) and `mock` (test-only). The workflow layer
adds no model of its own: routing is keyword matching and the calculators are
`Decimal` arithmetic. See "Not implemented" below for the full list.

This is a greenfield project. It does not share code, configuration,
dependencies or credentials with the `Cook_GPT-main/` prototype; that repository
was read as reference and left byte-for-byte unchanged.

---

## Round 3 runs entirely locally — no AWS, no accounts

The AUreka 2026 organisers confirmed infrastructure is **not provided by
default** in Round 3 (available on justified request or at the Finale, and
decommissioned 31 December 2026). AUra is therefore local-first.

**Nothing below requires an AWS account, an SSO login, EC2, Bedrock
credentials, or any hosted API key.** Retrieval, grounding, citations,
multilingual answering, the widget and the admin plane all run on this machine.

| Piece | Local default | Needs AWS? |
|---|---|---|
| Embeddings | **BGE-M3**, 1024-d, on CPU | no |
| Answer generation | **`extractive`** — quotes approved evidence verbatim | no |
| Vector store | PostgreSQL 16 + pgvector (Docker) | no |
| Queue / cache | Redis + Celery (Docker) | no |
| Transcription / OCR | on-device or disabled | no |
| Bedrock | optional, opt-in, **off** | yes — deferred |

AWS deployment is **DESIGNED FOR FINALE — NOT DEPLOYED**. No AWS account or
sandbox has been requested, no AWS credential exists on this machine, no AWS
API has ever been called and no charge has been incurred. The cloud
architecture, deployment, backup, rollback and alarm configuration are a
*design*; the Bedrock provider, deploy scripts, production compose, SSM wiring,
backup/restore and cost model are all intact and preserved for that phase.
**Every cost figure in those documents is an ESTIMATE from the public AWS
price list, never a measured bill.** See [docs/deployment.md](docs/deployment.md),
[REQUEST_Y_AWS_PREFLIGHT_REPORT.md](REQUEST_Y_AWS_PREFLIGHT_REPORT.md) and
[REQUEST_ZR_ROUND3_LOCAL_FIRST_REPORT.md](REQUEST_ZR_ROUND3_LOCAL_FIRST_REPORT.md).

**Authorised AU Bank content is not indexed.** Discovery works against the
bank's live sitemaps (3,394 URLs classified), but every content fetch is
refused at the edge with HTTP 403 while `robots.txt` permits the crawl. The
assistant reports `awaiting_content` and abstains rather than inventing
answers. Performance figures that exist are **LOCAL MEASUREMENTS** on a
laptop against a labelled sample corpus — see
[docs/load-testing.md](docs/load-testing.md) and
[docs/access-request.md](docs/access-request.md).

### Local quickstart

One-time setup:

```bash
cd aura
python3.11 -m venv .venv && source .venv/bin/activate   # Windows: .venv/Scripts/activate
pip install -e ".[dev]"
cp .env.example .env                 # ships AURA_ANSWER_PROVIDER=extractive
(cd apps/web && npm install)
pip install -e ".[embeddings-local]" # sentence-transformers + torch
python scripts/download_model.py     # BGE-M3 once, ~2.2 GB. Never at startup.
```

**Then set `AURA_EMBEDDING_PROVIDER=bge_m3` in `.env`.** It ships as `fake` so
that a clone starts and the test suite runs without the 2 GB download, but fake
vectors are deterministic nonsense — retrieval returns results and they mean
nothing. Switch it *before* indexing anything, because every vector written
under `fake` has to be recomputed afterwards
(`python scripts/reprocess_document.py --all-for-owner <uuid>`). Production
refuses to start on `fake`, so this can only mislead a local evaluation.

Then, to start everything:

```bash
./scripts/dev_up.sh
```

That brings up PostgreSQL + pgvector and Redis from `docker-compose.yml`
(waiting on their real healthchecks, not just "container running"), applies
migrations to both the `aura` and `aura_test` databases, starts the API and
**waits for `/health/ready`**, then starts the Celery worker and Vite. Each
step gates on the previous one, and every failure names the file to look in.

```bash
./scripts/dev_down.sh              # stop; database volumes are kept
./scripts/dev_down.sh --volumes    # also delete the data, with confirmation
```

The script is not a second deployment architecture — it drives the Compose
file that already existed and host-runs the app services, which is the layout
this project already chose. Logs land in `var/log/{api,worker,web}.log`.

The first start is slow: the embedding model takes roughly **60–80 s** to
load, and `dev_up.sh` waits for readiness rather than handing you a server that
is not yet able to answer. Vite may bind IPv6 only — if `localhost:5173` does
not load, try `http://[::1]:5173`.

`dev_up.sh` refuses to start a service onto a port that is already occupied,
rather than launching into the clash and reporting success. If you see

```
FAILED: Port 5173 is already in use (pid 41180), so web cannot start.
```

run `./scripts/dev_down.sh` to clear a server left behind by an earlier run, or
pick different ports with `AURA_DEV_API_PORT` / `AURA_DEV_WEB_PORT`. The check
exists because "something answers on 5173" cannot tell a freshly started dev
server from a stale one, and a demo served by yesterday's build is a worse
failure than a refusal to start.

**The one setting that matters.** `AURA_ANSWER_PROVIDER` defaults to
`disabled` in code, which returns retrieved evidence with *no composed answer*
and reads like a broken product. `.env.example` sets `extractive` for exactly
this reason. The provider that produced any answer is always reported in the
response's `answer.provider` field and in the startup log, so a configured
Bedrock that silently degraded to `extractive` is visible rather than assumed.

## Requirements

- Python **3.11** (3.12 is not supported — `requires-python = ">=3.11,<3.12"`)
- Docker, for PostgreSQL 16 + pgvector, and Redis for Celery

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

`pip install -e ".[dev]"` brings in **`langgraph==1.3.4`**, which the assistant
endpoint uses as a typed state machine. No extra download, service or account
is needed: LangGraph runs entirely in-process. It does pull `langsmith`, a
*hosted* tracing client — AUra forces that off at import and **refuses to start
in production** if any `LANGSMITH_*` / `LANGCHAIN_*` tracing variable was set,
so no configuration is required to keep document text on the host. See
[docs/workflows.md](docs/workflows.md#langsmith).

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
| `GET` | `/api/v1/corpus/status` | Corpus readiness and starter questions already verified against retrieval |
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
| `GET` | `/api/v1/admin/crawl/overview` | **Admin.** Corpus and crawl status; every figure a live query |
| `GET` | `/api/v1/admin/crawl/inventory` | **Admin.** The URL inventory, paginated and filterable |
| `GET` | `/api/v1/admin/crawl/inventory/{id}` | **Admin.** One URL's crawl status and reasons |
| `GET` | `/api/v1/admin/crawl/runs` | **Admin.** Crawl-run history with observed counts |
| `GET` | `/api/v1/admin/crawl/runs/{id}` | **Admin.** One run in detail |
| `GET` | `/api/v1/admin/crawl/changes` | **Admin.** Detected content changes |
| `POST` | `/api/v1/admin/crawl/refresh` | **Admin.** Trigger a full or selected refresh |
| `POST` | `/api/v1/admin/crawl/retry` | **Admin.** Reset failure counters |
| `POST` | `/api/v1/retrieval/search` | Hybrid search; citation-ready evidence and abstention metadata |
| `POST` | `/api/v1/answers` | Grounded answer with claim-level citations, conflicts and abstention |
| `POST` | `/api/v1/assistant/query` | Routes a question to one of nine banking workflows; grounded answer, comparison table, EMI/FD calculation, handoff or refusal |
| `POST` | `/api/v1/conversations` | Open a thread |
| `GET` | `/api/v1/conversations` | List threads, live or archived |
| `GET` | `/api/v1/conversations/{id}` | A thread and its stored turns |
| `PATCH` | `/api/v1/conversations/{id}` | Rename, archive or restore |
| `DELETE` | `/api/v1/conversations/{id}` | Permanent deletion, cascading to every message |
| `POST` | `/api/v1/conversations/{id}/messages` | Ask inside a thread; runs the workflow and stores both turns in one transaction |
| `PUT` | `/api/v1/messages/{id}/feedback` | Mark an answer helpful or not; one record per answer, correctable and withdrawable |
| `GET` | `/api/v1/messages/{id}/feedback` | Feedback already given on an answer |
| `DELETE` | `/api/v1/messages/{id}/feedback` | Withdraw feedback; it stops counting everywhere |
| `GET` | `/api/v1/feedback/summary` | This tenant's feedback totals |
| `GET` | `/api/v1/admin/feedback/summary` | **Admin.** Feedback totals across tenants; counts only |
| `GET` | `/api/v1/analytics/answers` | Aggregates over this tenant's stored answers |
| `GET` | `/api/v1/admin/analytics/answers` | **Admin.** The same across tenants; counts and percentiles only |
| `GET` | `/api/v1/voice/capability` | Whether the microphone can work here, and within what limits |
| `POST` | `/api/v1/voice/transcribe` | One clip in, an editable draft out. Stores nothing; never auto-submits |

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
| Voice input end to end | A real recording through the real model to an editable draft: `detected_language=en`, `duration_seconds=8.626`, `provider=local_whisper`, `model=tiny`. `tests/integration/test_voice_input.py -m "asr_local and ffmpeg"` |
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
- Workflow orchestration: a LangGraph `StateGraph` of eleven nodes routing to
  nine banking workflows — FAQ, product discovery, comparison, EMI, FD,
  eligibility and documents, official page lookup, account handoff and
  out-of-scope refusal. The graph is acyclic, so it cannot loop; only one node
  performs retrieval; routing is deterministic keyword matching with no model.
  See [docs/workflows.md](docs/workflows.md).
- EMI and FD calculation: exact `Decimal` arithmetic, never a model, with the
  rate a required input that is never looked up or defaulted. EMI figures are
  cross-checked against published values. Assumptions (reducing balance,
  fixed rate, charges excluded; for FD, gross of TDS) are returned with every
  result. See [docs/workflows.md](docs/workflows.md#calculations).
- Hindi and Hinglish understanding: language detection, lexicon normalisation
  that **appends** canonical English terms rather than translating, intent
  routing in all three registers, and reference resolution that survives a
  language change mid-conversation. Refusals, abstentions and limitations are
  delivered in the question's language from a hand-written table; quoted
  claims keep the source's own wording and figures.
  See [docs/multilingual.md](docs/multilingual.md).
- Voice input: microphone in the composer, recording and transcription states,
  permission handling, magic-byte format validation, size and duration limits,
  and a transcript that lands in the textarea for review. **Nothing is ever
  auto-submitted and no audio leaves the host.**

### Starter questions are derived and verified, never written

`GET /api/v1/corpus/status` tells the welcome screen what the corpus can
actually answer. It derives candidate questions from the section headings of
indexed documents, then puts each one through the **real hybrid retrieval
path** and keeps only those that reach non-abstaining evidence. A question the
corpus cannot answer is never offered.

A document counts towards that only if its source is APPROVED *and* its
canonical URL still passes the live approved-source allowlist. Test fixtures
and uploads with no provenance are reported separately as `provisional` and
are never counted as knowledge — so a synthetic fixture cannot become a
demonstrated banking fact.

With nothing authorised indexed, the state is `awaiting_content`, the
suggestion list is empty, and the UI says the knowledge base is awaiting
authorised content. There is deliberately no hand-written fallback list: the
previous build shipped six hard-coded chips, and against the corpus that
actually existed five of them returned `insufficient_evidence`.

### Implemented but unverified

- **OCR** — implemented; the tesseract binary is absent on this machine.
- **GPU execution** — both models accept `cuda`; neither has been run on one.
- **Whisper models above `tiny`** — configurable, never executed here.

### Not implemented

- **A verified hosted LLM call** — the `bedrock` provider is implemented and
  tested against a scripted AWS SDK stand-in, but **no real Bedrock call has
  ever been made**. The AWS CLI (v2.44.3) is now installed and a profile
  template exists, but **no SSO session was ever established**, there are no
  credentials, and no model identifier has been supplied. `bedrock_model_id`
  has no default because model availability is per-account and per-region —
  `Settings` refuses to construct with `answer_provider=bedrock` and an empty
  model id rather than guessing one. Nothing here is evidence about real model
  output. Round 3 does not need it. See [docs/answers.md](docs/answers.md).

  Verified instead (this is what "no silent degradation" means in practice):
  with no credentials present, `bedrock` raises
  `AnswerProviderUnavailableError: no AWS credentials could be resolved`, and
  with `AURA_ANSWER_FALLBACK_PROVIDER=extractive` the substitution logs at
  **warning** level and the response reports `answer.provider = "extractive"`
  — never `"bedrock"`.
- **Translation** — and deliberately so. There is no translation provider and
  no plan for one: the normaliser *appends* canonical English banking terms to
  a Hindi or Hinglish question so retrieval can cross the script boundary, and
  the user's own words are never replaced. A consequence is that, with the
  extractive provider, a Hindi question over an English corpus comes back as
  English claims — the answer carries an explicit limitation in Hindi saying
  so rather than shipping English text under a Hindi label. See
  [docs/multilingual.md](docs/multilingual.md).
- **Measured speech accuracy** — voice input is verified working end to end
  against real recorded audio, but no transcription accuracy figure is
  published, because that needs a labelled set of real Hindi and Hinglish
  recordings that does not exist for this project. English on `tiny` is
  verified working end to end; Hindi and Hinglish accuracy is **unmeasured**
  and no figure is claimed for either. Not knowing is precisely why the
  transcript is always shown for review and never submitted automatically.
- **Conversation summarisation** — follow-up references resolve against recent
  turns within a fixed budget, but a long thread is truncated, not summarised,
  and resolution is a bounded substitution over a product vocabulary rather
  than general coreference. A pronoun with no product in recent history is
  reported as unresolved rather than guessed at.
- **Entailment checking** — grounding verifies that every number and date in a
  claim appears in a cited chunk. It does not verify that the prose faithfully
  represents the evidence, so a paraphrasing provider can preserve every figure
  and still misattribute one.
- **A verified live Clerk sign-in** — the integration is wired through a
  single token-provider seam and the development proxy path is tested end to
  end, but no publishable key was available, so sign-in, sign-out and token
  refresh across a real lapse have not been run against a Clerk instance. See
  [docs/provider-decisions.md](docs/provider-decisions.md).
- **Conversation retention policy** — threads are kept until their owner
  deletes them. No expiry window, no purge job.
- **Cross-encoder reranking against the real model** — implemented, default
  disabled, weights not present on this machine. Ordering, tie-breaking and
  failure paths are tested with a stub; relevance quality is not claimed.
- **Entailment checking of generated prose** — numeric grounding catches a
  changed figure, not a correct figure attributed to the wrong product. A
  blocker for adding a paraphrasing provider.
- **Hosted ASR** — deliberately absent, not merely disabled.
- **Section-level incremental updates** — change detection is whole-document;
  only chunk-level vector reuse exists.
- **Localised framing text** — AUra's own workflow messages, refusals and
  assumption notes are English only, whatever language the question was in.
  Quoted claims keep the source's script. Localising this is a
  translation-review task, not a code change, and is not faked.
- **Workflow behaviour against real AU Bank content** — every workflow test
  uses synthetic documents describing a fictional bank. Routing and
  calculation correctness are tested; answer quality on AU Bank's own material
  cannot be known until an authorised corpus exists.

### Partial

- **The AU Bank corpus — 5 documents imported by hand, 3 retrievable (84 chunks).** Two printed web pages had approval withdrawn because their extracted text was site navigation, not a schedule of charges. The
  crawler has still fetched nothing (see *Blocked* below). What is in the
  corpus got there this way, and only this way:

  1. **Hand-saved pages.** `scripts/render_pack.mjs` drives a headless
     Chromium with the repo's declared User-Agent, robots.txt honoured and an
     8-second gap between pages, and **stops at the first 403 instead of
     retrying**. It saved `/service-fee` and `/fincare-service-fee` before the
     host refused the third page, and the run ended there.
  2. **The import route.** Those two PDFs were imported through
     `POST /api/v1/admin/sources/{id}/import` — the same endpoint an
     officially supplied corpus would use — with the supplier, delivery
     method and an `effective_date` read out of each document's own text
     ("W.e.f 5th Apr 2026…"). Nothing was inferred from a file timestamp or a
     sitemap date.

  3. **PDFs collected in a browser.** The fee tables are not in those two
     pages — both are wrappers, and the numbers live in PDFs they link to.
     Three were downloaded by hand on 20 Dec and imported the same way:
     AU Bank's **consolidated savings schedule of charges** (58 chunks), the
     FCRA utilisation savings SOC and the government current account SOC
     (13 each). Their URLs came from the recorded link extraction, not from
     guesswork.

  That is enough to answer a real fee question with a real citation:
  *"What are the debit card annual charges?"* → `completed` / `answered`,
  **5 claims, every one cited** to page 4 of the savings schedule, one of them
  reading *"Annual Maintenance Charge of ₹2,000/- plus GST will be levied…"*.

  **Why it stops at five, for two separate reasons.** Reading the saved page's
  DOM found 277 PDF links, all on `www.au.bank.in`; the next request to that
  host returned 403 and fetching stopped. Separately, of the 22 PDFs
  downloaded by hand, **13 have zero extractable text** — they are scanned
  images, including every current-account charge sheet. OCR is disabled, so
  `pack_helper.py --collect` rejects them rather than importing an empty
  document. The 15 most useful links are listed in
  [`docs/MANUAL_DOWNLOADS.md`](docs/MANUAL_DOWNLOADS.md) as clickable links
  for a person with a browser. `scripts/pack_helper.py --collect` files what
  they save, under the right name, rejecting any file with no text layer;
  `scripts/register_extras.py` registers each PDF against **its own URL**, so
  a citation points at the document holding the figure rather than at the page
  that linked to it.

  Consequence, stated plainly: four of the ten demo cases
  ([`docs/DEMO_RUNSHEET.md`](docs/DEMO_RUNSHEET.md)) end in an abstention,
  because no approved document states the answer.

### Blocked

- **AU Bank crawling** — **zero pages fetched.** The full ingestion
  pipeline is built, migrated and tested: a persistent URL inventory (re-run
  against the bank's live sitemaps on 19 Dec 2026: 3,394 discovered / 820
  relevant / 2,574 excluded, each exclusion with a stored reason), batch
  refresh runs with a database-enforced single-run lock, change detection, a
  24-hour scheduler, and an admin control plane and dashboard. Discovery now
  also links each inventory row to the approved source registered for that
  URL — without that join every refresh reported zero eligible URLs no matter
  how many sources an operator had approved, so the corpus could not have
  filled even with access.
  What it cannot do is read the site. AU Bank's edge returns `403`
  ("Just a moment…", Cloudflare managed challenge) to every content URL, while
  its own `robots.txt` returns `200` and *permits* those paths; the identical
  request from `curl` with the same User-Agent succeeds. That is TLS client
  fingerprinting, and passing it would be bot-detection evasion, so no bypass
  was attempted. The system waits on crawler allowlisting or an officially
  supplied corpus, both of which it is built and tested to accept. See
  [`docs/crawl-operations.md`](docs/crawl-operations.md),
  [`docs/corpus.md`](docs/corpus.md) and
  [`docs/access-request.md`](docs/access-request.md).
- **Hindi transcription** — no Hindi text-to-speech voice is installed on this
  machine (only `Microsoft David` and `Microsoft Zira`, both `en-US`), so no
  genuine Hindi audio fixture could be produced. Reported as blocked, never as
  passing. Note that *embedding* Hindi text is verified; only Hindi **speech**
  is untested.

## Current test state

Measured 20 December 2026. [`docs/test-results.md`](docs/test-results.md) is
the authoritative record; this block is the summary.

```
pytest tests/ -q                         2625 passed, 2 skipped, 0 failed   (25m 50s, exit 0)
pytest tests/security/ -q                 340 collected (inside the 2625)
ruff check .                             All checks passed!
ruff format --check .                    347 files already formatted
mypy apps/api/app                        Success: no issues found (194 checked)
alembic upgrade head (empty database)    0001_initial -> 0009_discovery_depth, exit 0
alembic check                            No new upgrade operations detected.
npm test (apps/web)                      341 passed, 22 files
npm test (packages/widget)                128 passed,  6 files
tsc --noEmit / eslint src / vite build   exit 0 / exit 0 / built in 24.3s
widget tsc / eslint / build              exit 0 / exit 0 / aura.js 35.47 kB (12.59 kB gzip)
```

The 2 skips are skipped by their own conditions, not by configuration, and are
never counted as passes. Of the tests that run, 15 are `redis`-marked and 129
are model-gated (`real_embeddings`, `asr_local`, `ffmpeg`) — all of which
**do** run here, because the BGE-M3 and faster-whisper weights are cached
locally.

An earlier run on **19 December 2026** printed `2268 passed, 2 skipped` with
298 frontend tests in 18 files. The growth since is new tests, not new
features: +34 page-furniture tests and +26 stopword-parity tests on the
backend, +4 on the frontend. Full run history, including two runs that
reported database setup errors under load and the clean re-runs that
disproved the flakiness hypothesis, is in
[`docs/FINAL_EVALUATION_AND_LIMITATIONS.md`](docs/FINAL_EVALUATION_AND_LIMITATIONS.md).

Two entries above are not clean, and are reported rather than rounded off:

- **`ruff format --check`** flags 4 files, all committed files this work did
  not touch and that were already unformatted (`test_corpus_isolation.py`,
  `test_host_validation.py`, `test_corpus_suggestions.py`,
  `test_harm_classification.py`). Every file this work did touch is formatted.
  The figure will go to 0 when those 4 are formatted deliberately.
- **`mypy`** reports one error, in `app/services/corpus/suggestions.py:355` — a
  `BooleanClauseList` assigned to a `BinaryExpression[bool] | None` variable.
  It is pre-existing, in an unmodified file, and is a type-annotation
  narrowness rather than a runtime fault. It was left alone rather than patched
  as a drive-by in an unrelated change.

Both skips name their own reason and are guards for the *absence* of an
optional extra, so installing the extra makes them unreachable.

**Model-gated tests are skipped, not deselected.** The 129 tests marked
`real_embeddings`, `asr_local` or `ffmpeg` are collected by a plain `pytest`
and run whenever their dependency is present — on this machine the BGE-M3 and
faster-whisper weights are cached, so they execute as part of the 2268. When a
dependency is absent they **skip with a message naming the remedy**: the
fixture checks the local Hugging Face cache and never downloads, and never
silently falls back to the fake embedding provider, which would report hash
similarity as retrieval quality.

Measured separately: `pytest -m "real_embeddings or asr_local or ffmpeg"` →
**129 passed**.

### Evaluation scripts

These are not tests and do not run under pytest. They write real rows and are
run by hand.

```
python scripts/evaluate.py               the versioned dataset: answers, retrieval,
                                         citations and multilingual behaviour, reported
                                         per provenance and never averaged across them
python scripts/evaluate_retrieval.py     synthetic retrieval metrics
python scripts/evaluate_answers.py       grounding, conflicts, abstention
python scripts/evaluate_multilingual.py  Hindi / Hinglish / English, voice excluded
python scripts/evaluate_security.py      prompt injection and adversarial controls
```

`scripts/evaluate.py` is the one to start from. It runs
`evaluation/datasets/v1/` — 61 examples, 48 synthetic, 13 hand-authored and
**0 AU Bank**, because no authorised corpus has been ingested. The AU Bank
group prints `NOT RUN` rather than being omitted. There is no overall score in
the report, by design. See [docs/evaluation.md](docs/evaluation.md).

Every one of them prints a banner saying its figures describe invented
documents about a bank that does not exist. See
[docs/multilingual.md](docs/multilingual.md) §7 for which of those numbers
transfer to real use and which do not.

---

## Documentation

### Submission set

| Document | Contents |
|---|---|
| [docs/test-results.md](docs/test-results.md) | **The authoritative test record.** Every suite, check, build, migration and live API probe with the command that produced it, and what these numbers are explicitly *not* |
| [docs/limitations.md](docs/limitations.md) | **Read before believing anything else.** Corpus, language, external integrations, operations, security and technical limits in one place |
| [docs/security.md](docs/security.md) | Threat model, every control with where it is enforced, data handling, and what is explicitly not claimed |
| [docs/ppt-traceability.md](docs/ppt-traceability.md) | Every submission-deck claim mapped to code and test, with the corrections the audit forced |
| [docs/FINAL_SUBMISSION_STATUS.md](docs/FINAL_SUBMISSION_STATUS.md) | The 14-requirement matrix, tests executed with exact results, known gaps, what only the user can do, and the ready-to-record / ready-to-submit judgement |
| [docs/FINAL_EVALUATION_AND_LIMITATIONS.md](docs/FINAL_EVALUATION_AND_LIMITATIONS.md) | Every number with its command: test counts, synthetic benchmark per provenance, adversarial tiers, local load. Plus the explicit not-claimed list |
| [docs/FINAL_DEMO_RUNSHEET.md](docs/FINAL_DEMO_RUNSHEET.md) | The 3-minute demo: exact browser actions, exact questions, expected backend state, recovery plan, what must never happen on camera |
| [docs/FINAL_VIDEO_VOICEOVER.md](docs/FINAL_VIDEO_VOICEOVER.md) | The 2:45 voiceover with timings, reading notes, and a demonstrated-vs-not table |
| [docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md](docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md) | Growing the AU Bank corpus: priority order, exact filenames, collect → manifest → register → import → verify, and the two failure modes that have actually bitten us |
| [docs/ppt-outline.md](docs/ppt-outline.md) | 12 slides with visual, ≤4 points, speaker notes and a named supporting screenshot each |
| [docs/PS_COMPLIANCE_AUDIT.md](docs/PS_COMPLIANCE_AUDIT.md) | **Start here for compliance.** Audited against the *actual* problem statement, bullet by bullet: all 5 Must Have tasks, 10/10 minimum expectations, 7/7 benchmark categories, 11/11 test scenarios, 5/9 result metrics — and the five obligations the older matrix missed |
| [docs/ps-traceability.md](docs/ps-traceability.md) | Requirement-by-requirement, with the implementing file and the test behind every row. Built from a transcription — read `PS_COMPLIANCE_AUDIT.md` alongside it |
| [docs/screenshots/README.md](docs/screenshots/README.md) | What each image shows, which corpus it was taken against, and which ones are superseded |

### Reference

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, schema, data flow, what is verified |
| [docs/security-model.md](docs/security-model.md) | Auth, tenancy, uploads, logging, adversarial defence, security-relevant configuration, limitations |
| [docs/threat-model.md](docs/threat-model.md) | 24 threats: asset, attacker capability, attack path, control, gap, severity, remediation |
| [docs/adversarial-evaluation.md](docs/adversarial-evaluation.md) | Attack results by evidence tier, the nine defects found and fixed, known bypasses, monitoring |
| [docs/api-contract.md](docs/api-contract.md) | Endpoints, schemas, error codes |
| [docs/ingestion-contract.md](docs/ingestion-contract.md) | Extraction, chunking, status semantics |
| [docs/provider-decisions.md](docs/provider-decisions.md) | Why each provider was chosen, deferred or refused, and what has actually been run |
| [docs/media-ingestion.md](docs/media-ingestion.md) | FFmpeg and Whisper setup, formats, limits, worker startup |
| [docs/retrieval.md](docs/retrieval.md) | Hybrid pipeline, RRF, reranking, citations, abstention, synthetic evaluation |
| [docs/answers.md](docs/answers.md) | Grounded generation, claim verification, conflicts, injection handling, provider decision |
| [docs/workflows.md](docs/workflows.md) | The LangGraph graph, the nine banking workflows, routing order, calculation assumptions, the LangSmith decision |
| [docs/evaluation.md](docs/evaluation.md) | The versioned dataset, provenance rules, methodology, confidence intervals, known failures and the defects evaluation found |
| [docs/analytics.md](docs/analytics.md) | Metric definitions, latency and cost measurement, feedback workflow, tenancy and query cost |
| [docs/load-testing.md](docs/load-testing.md) | **LOCAL MEASUREMENTS** — reproducible concurrent-user test, machine and service configuration, what the numbers do and do not show |
| [docs/tunnel-demo.md](docs/tunnel-demo.md) | Demonstrating the local stack over Cloudflare Tunnel or ngrok: the one setting that matters, and every origin surface |
| [ROUND3_SUBMISSION_READINESS.md](ROUND3_SUBMISSION_READINESS.md) | What is verified, estimated, designed-but-not-deployed, and blocked — including the AU Bank content limitation stated plainly |
| [docs/multilingual.md](docs/multilingual.md) | Hindi and Hinglish: detection, normalisation (not translation), answering, multi-turn across languages, voice input, measured quality, limitations |
| [docs/widget-integration.md](docs/widget-integration.md) | Embedding the assistant on another site: script tag, npm, configuration reference, isolation, accessibility, CSP, CORS, CDN, local demo, troubleshooting |
| [docs/widget-security.md](docs/widget-security.md) | The public widget boundary: session model, tenant isolation, rate limiting, origin handling, enumeration, and the risks that remain open |
| [docs/api-versioning.md](docs/api-versioning.md) | What `/api/v1` guarantees, what counts as a breaking change, how one would arrive, and what is pinned mechanically |
| [docs/openapi/v1.json](docs/openapi/v1.json) | The generated OpenAPI document, checked against the implementation on every test run |

## Layout

```
aura/
├── apps/api/app/
│   ├── core/            config, auth, security, logging, errors
│   ├── db/              models, session
│   ├── dependencies/    auth, db, storage, config
│   ├── repositories/    owner-scoped data access
│   ├── schemas/         Pydantic request/response models
│   ├── api/v1/routes/   health, sources, documents, admin, retrieval,
│   │                    answers, assistant, conversations, feedback,
│   │                    analytics, voice, widget, widget_admin
│   └── services/        storage, upload validation, ingestion, embeddings,
│                        retrieval, answers, assistant (graph, nodes,
│                        calculators), conversations, widget
├── apps/web/            the AUra web application (React)
├── packages/widget/     the embeddable widget: npm package + script tag build
├── migrations/          Alembic
├── tests/               unit, security, api, integration, contract
├── evaluation/          the versioned benchmark
├── docs/
└── scripts/
```

The widget is a separate package with its own build, its own tests and no
runtime dependencies. A customer's page loads it and never loads `apps/web`.
See [docs/widget-integration.md](docs/widget-integration.md).

## Security notes

Full detail in [docs/security-model.md](docs/security-model.md). The headline
points:

- No endpoint anywhere accepts an owner identifier from a client. Schemas set
  `extra="forbid"`, so sending one is a `422`.
- The test-only auth override is guarded four ways, all of which must hold, and
  the application **refuses to start** if it is enabled while
  `AURA_ENV=production`.
- JWTs, API keys, PAN, Aadhaar, card and account numbers, and document content
  are redacted from logs regardless of log level.
- `.env` is gitignored. No real secret belongs in a tracked file.
- Administrator status lives in configuration, never in a database column, so
  no API request can grant it. An ordinary user cannot approve their own
  source; `tests/api/test_source_management.py` attacks that claim from five
  directions.
- Nothing is crawlable by default. An empty allowlist means no URL passes, and
  there is no wildcard and no implicit allowance for the bank's own domain.
- **Transcription and embedding run on-device**; no audio and no document ever
  leaves the host for either. When Bedrock answer generation is configured, the
  question and the retrieved passages *do* cross to AWS — that boundary is
  documented in [docs/security-model.md](docs/security-model.md) §8c, and no
  tenant id, conversation id or message history crosses it. Conversation
  history is structurally incapable of reaching a provider: `draft()` takes no
  history parameter, and follow-ups are resolved into a standalone question
  before retrieval.
- **PII is redacted before external transmission, not merely before logging.**
  PAN, Aadhaar, IFSC, email, mobile, UPI VPA and JWTs are stripped from the
  question before any provider call; only the kind labels are logged.
- LangGraph's hosted tracing client (`langsmith`) would post retrieved document
  text off-host, so it is force-disabled at import **and** a production start is
  refused if any of its environment variables were set — a default is not a
  control.
- Workflow routing reads the question by pattern *before* any document is
  fetched, so retrieved content cannot re-route a request or talk the router
  out of an account-specific refusal.
- Retrieved content is untrusted **structurally**, not just by filtering: the
  system prompt is a separate Converse parameter, evidence sits in id-matched
  delimited blocks, citations are validated against the actually-retrieved
  chunk ids, and **the model has no tools** — it cannot act, transact or read a
  database. Content, titles, section headings and source URLs are all
  sanitised; Hindi and Hinglish injection patterns are covered.
- **No Bedrock call has ever been made from this repository.** There are no AWS
  credentials here, so every claim about how the model itself resists injection
  is unverified and labelled as such in
  [docs/adversarial-evaluation.md](docs/adversarial-evaluation.md).
