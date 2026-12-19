# AUra — A Source-Verified Conversational AI Assistant for AU Bank

AUra is a conversational banking-information assistant built for the **AU Bank
AI Discovery Challenge**. It answers questions about bank products, fees and
policies from documents the bank actually publishes, and it is built so that
every answer can be traced back to the source it came from.

> **Status: backend through orchestrated banking workflows, with persistent
> conversations.** Ingestion and indexing, hybrid retrieval (`POST
> /api/v1/retrieval/search`), a grounded answer endpoint (`POST
> /api/v1/answers`) and a LangGraph-orchestrated assistant endpoint (`POST
> /api/v1/assistant/query`) all exist and are tested, on top of the
> authentication and tenancy foundation. `/api/v1/conversations` stores each
> thread against the signed-in account, with the full structured answer, so a
> reopened thread renders what the user actually saw.
>
> A React web interface runs against it end to end, with Clerk wired in
> through a single token-provider seam.
>
> Still absent: **multi-turn reasoning** — a thread is a record of what was
> asked, not a context window, so a follow-up cannot refer back by pronoun —
> and any hosted LLM provider. The shipped answer providers quote retrieved
> evidence or refuse; none generates prose, and the workflow layer adds no
> model of its own: routing is keyword matching and the calculators are
> `Decimal` arithmetic. The Clerk sign-in path has not been run against a real
> Clerk instance; no publishable key was available.

---

## What works today

| Capability | State |
|---|---|
| Document upload with signature + MIME + size validation | Working |
| PDF extraction, including table column preservation | Working |
| Web page crawling, allowlisted, with robots.txt and SSRF guards | Working |
| Audio and video transcription via local Whisper | Working |
| Chunking with timestamps preserved onto transcript chunks | Working |
| Real BGE-M3 embeddings, 1024-dim, persisted to pgvector | Working |
| Document versioning and change detection | Working |
| Background ingestion via Celery, with retry that cannot duplicate rows | Working |
| Source crawl / versions / jobs APIs | Working |
| Admin source approval, with ordinary users locked out | Working |
| Supplied-document import, with provenance and version history | Working |
| Hybrid retrieval — full-text + dense, fused with RRF | Working |
| Evidence assessment and abstention when evidence is weak | Working |
| Grounded answers with claim-level citations | Working |
| Numeric grounding — a claim asserting an unsupported figure is discarded | Working |
| Conflict detection across variants, segments and effective periods | Working |
| Prompt-injection sanitisation of retrieved evidence | Working |
| LangGraph workflow orchestration, 9 banking workflows | Working |
| EMI and FD calculators — exact `Decimal`, no model involved | Working |
| Product comparison tables, with missing attributes left null | Working |
| Account / transaction handoff and out-of-scope refusal | Working |
| OCR | Implemented, **unverified** (tesseract absent here) |
| Cross-encoder reranking | Implemented, **unverified** — weights absent, stub-tested only |
| Hindi *speech* transcription | **Blocked** — no Hindi TTS voice to build a fixture |
| The AU Bank corpus itself | **Partial** — 2 documents imported by hand; 0 of 195 approved sources fetched by the crawler |
| Hosted LLM answer generation | **Not built** — no vendor authorised |
| React web interface, integrated against the API | Working |
| Persistent conversations — create, reopen, rename, archive, delete | Working |
| Idempotent message submission, so a retry cannot double-store an answer | Working |
| Clerk sign-in in the browser | Integrated, **unverified** — no publishable key available |
| Multi-turn reasoning (follow-ups, pronoun carry-over), voice UI | **Not built** |

Everything marked Working is covered by executed tests. The current suite is
**1126 passed, 2 skipped, 6 deselected** out of 1134 collected, plus **6
passed** under the `redis` marker — the 6 deselected *are* those redis tests.
Ruff, ruff format and mypy are clean, `alembic check` reports no drift and
`pip check` finds no broken requirements.

That total includes **122 tests that run against the real models** (BGE-M3
embeddings, faster-whisper transcription, ffmpeg demux), not stubs. Where a
model or binary is absent they skip with a message naming the remedy rather
than falling back to a fake provider.

`aura/README.md` carries the full breakdown, split by evidence strength:
verified with real models, tested with mocked providers, implemented but
unverified, not implemented, and blocked.

## Design commitments

These are the constraints the project is built against, not aspirations:

- **Nothing leaves the host.** Transcription runs on local Whisper and
  embeddings run on a local BGE-M3. No audio, no document text and no user
  content is sent to a third-party AI service. External ASR is implemented as
  *disabled* and stays that way until terms, hosting region and approval are
  verified in writing. LangGraph's hosted tracing client (`langsmith`) would
  post retrieved document text off-host, so it is force-disabled at import and
  a production start is **refused** if its environment variables were set.
- **Only approved sources are crawled.** Four independent conditions must all
  hold before a fetch: the domain is on an operator-maintained allowlist file,
  an administrator approved the source, the crawl is enabled, and the source is
  active. The crawler honours robots.txt, refuses private/internal addresses,
  and re-checks policy on every redirect hop.
- **Approval authority lives outside the database.** Administrators are named
  in server configuration, not in a `users` column, so no API request can grant
  it. An ordinary user cannot approve their own source.
- **Retrieved web content is untrusted data.** It is never treated as
  instructions.
- **Fail closed.** Missing auth configuration returns 503, never anonymous
  access. A failed reprocess never destroys the version currently serving.
- **Tenant isolation is structural**, enforced by composite foreign keys rather
  than by remembering to filter.

## Layout

```
aura/
  apps/api/    FastAPI backend — ingestion, retrieval, answers, workflows
  apps/web/    React frontend — chat, citations, calculators, Tools
  docs/        architecture, security, API contract, workflows
brand/         logo and brand assets
```

`Cook_GPT-main/` — an earlier third-party prototype — was read as a reference
baseline during the Phase 0 audit and left byte-for-byte unchanged. It is not
part of what AUra ships and is not published here. AUra shares no code,
configuration, dependencies or credentials with it.

## Getting started

Backend setup, configuration and the full endpoint list live in
**[aura/README.md](aura/README.md)**. The frontend, and the order to start the
four processes in, are in **[aura/apps/web/README.md](aura/apps/web/README.md)**.

Further documentation:

| Document | Covers |
|---|---|
| [aura/docs/architecture.md](aura/docs/architecture.md) | System design and verified behaviour |
| [aura/docs/security-model.md](aura/docs/security-model.md) | Threat model and controls |
| [aura/docs/provider-decisions.md](aura/docs/provider-decisions.md) | Which AI providers are used, and what has actually been run |
| [aura/docs/media-ingestion.md](aura/docs/media-ingestion.md) | FFmpeg and Whisper setup, formats, limits |
| [aura/docs/ingestion-contract.md](aura/docs/ingestion-contract.md) | Ingestion pipeline contract |
| [aura/docs/retrieval.md](aura/docs/retrieval.md) | Hybrid retrieval, RRF, reranking, abstention |
| [aura/docs/answers.md](aura/docs/answers.md) | Grounded answers, citations, conflicts, answer states |
| [aura/docs/workflows.md](aura/docs/workflows.md) | The LangGraph graph, the 9 banking workflows, calculation assumptions |
| [aura/docs/corpus.md](aura/docs/corpus.md) | Corpus status and why AU Bank crawling is paused |
| [aura/docs/api-contract.md](aura/docs/api-contract.md) | API contract |
| [aura/apps/web/README.md](aura/apps/web/README.md) | Frontend: running the stack, dev auth, API integration, UI rules |

`provider-decisions.md` is worth reading first if you want to know what has
been *measured* versus what is merely implemented — it keeps an explicit list
of things that are **not** claimed.

## Known gaps

Recorded here rather than left for a reader to discover:

- **Hindi transcription is untested.** The build machine has no Hindi
  text-to-speech voice, so no genuine Hindi audio fixture could be produced.
  Reported as blocked, not as passing.
- **GPU execution is unverified.** Both models are configurable for CUDA; both
  have only been run on CPU.
- **OCR is implemented but unverified** — the tesseract binary is absent here.
- **Retrieval and answer quality are measured only on synthetic fixtures.**
  `scripts/evaluate_retrieval.py` and `scripts/evaluate_answers.py` run against
  invented documents about a bank that does not exist. They measure whether the
  ranking and verification gates behave as designed — not how accurately AUra
  answers questions about AU Bank, which cannot be known until an authorised
  corpus exists. No figure from them is an AU Bank benchmark.
- **Evidence and answer thresholds are uncalibrated.** They are structural
  defaults, deliberately not tuned on synthetic data, and every answer carries
  that limitation in its payload.
- **Generated prose is not entailment-checked.** Numeric grounding catches a
  changed figure, not a correct figure attributed to the wrong product. This is
  a blocker for adding any paraphrasing provider.
- **Workflow routing is keyword-based**, not learned, and will mis-route an
  unusually phrased question. It falls back to the FAQ workflow, which abstains
  rather than guessing. Product names are a fixed vocabulary.
- **The calculators do not know AU Bank's rates.** The interest rate is a
  required input and is never looked up or defaulted, because a calculation
  shown against a guessed rate looks authoritative and is wrong.
- **The AU Bank corpus is two documents.** How they got there, exactly:

  200 sources were discovered from the bank's own sitemaps and 195 approved,
  but every crawler fetch is answered `403` by AU Bank's edge protection — the
  identical request from `curl` succeeds, so it is not the User-Agent. No
  bypass was attempted, no challenge was solved, no browser cookies were
  reused, and no other bank's content was substituted.

  What is in the corpus was obtained two ways, both of them the slow honest
  ones:

  1. **Hand-saved pages.** A headless Chromium, the repo's declared
     User-Agent, robots.txt honoured and an 8-second gap, run from
     `scripts/render_pack.mjs` — which stops dead at the first 403 rather than
     retrying. It saved two pages before the host refused and the run stopped:
     `/service-fee` and `/fincare-service-fee`.
  2. **The import route.** Those two PDFs went in through
     `POST /api/v1/admin/sources/{id}/import`, the same endpoint an officially
     supplied corpus would use, with provenance and an effective date read out
     of each document's own text.

  That is 2 documents and 28 chunks. The fee *tables* are not in them: those
  pages link to PDFs that hold the numbers, and fetching those PDFs hits the
  same 403. The 15 most useful links are listed in
  `aura/docs/MANUAL_DOWNLOADS.md` for a person with a browser to collect;
  `scripts/pack_helper.py --collect` files them and
  `scripts/register_extras.py` registers them against their own URLs so a
  citation points at the PDF rather than the page that linked it.

  Four of the ten demo cases therefore end in an abstention. That is the
  corpus being thin, reported rather than papered over. See
  `aura/docs/corpus.md`, `aura/docs/MANUAL_DOWNLOADS.md` and
  `aura/docs/access-request.md`.

- **Nothing is deployed.** The AWS deployment scripts, Docker production
  configuration, SSM secrets integration, cost model and monitoring
  configuration in this repo are **designed for the Finale and not deployed**.
  No AWS account was used, no infrastructure was provisioned, and no figure in
  the cost model is a bill anyone has paid. Everything demonstrated runs
  locally.
