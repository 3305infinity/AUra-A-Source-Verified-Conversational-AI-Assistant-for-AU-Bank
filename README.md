# AUra — A Source-Verified Conversational AI Assistant for AU Bank

AUra is a conversational banking-information assistant built for the **AU Bank
AI Discovery Challenge**. It answers questions about bank products, fees and
policies from documents the bank actually publishes, and it is built so that
every answer can be traced back to the source it came from.

> **Status (20 Dec 2026): the system is built and tested end to end; the
> corpus it answers from is five documents.** Ingestion, hybrid retrieval
> (`POST /api/v1/retrieval/search`), grounded answers (`POST /api/v1/answers`)
> and the LangGraph-orchestrated assistant (`POST /api/v1/assistant/query`)
> all run, with 2,417 backend tests, 301 frontend tests and 89 widget tests
> passing. A React interface and an embeddable widget run against it.
>
> Asked *"What are the debit card annual charges?"*, it returns five claims,
> every one quoted verbatim from page 4 of AU Bank's consolidated schedule of
> charges, one of them carrying `₹2,000/- plus GST`. Asked for a credit-card
> late payment charge, it abstains — because no credit-card document could be
> obtained.
>
> What is missing is **AU Bank's content**, not the machinery, and for two
> separate reasons: the bank's edge answers this crawler `403`, and of the 22
> PDFs that could be downloaded by hand, **13 are scanned images with no
> extractable text**. Questions the corpus cannot support are answered with an
> abstention, which is the behaviour this project is built around.
>
> **No hosted LLM writes any answer.** The shipped provider quotes retrieved
> sentences and composes nothing. The AWS Bedrock provider in this repo has
> never been invoked. Nothing is deployed to any cloud.

---

## The problem

AU Bank publishes thousands of pages: product terms, fee schedules, interest
rate tables, MITC documents, FAQs. A customer with one question — *what is the
minimum balance on this account?* — has to find the right page, then the right
table, then work out whether the row applies to them.

The obvious fix is a chatbot, and the obvious chatbot is dangerous. A fluent
model asked for a fee will produce a fee. It will be confident, it will be
formatted like a real answer, and it may be a number the bank never published.
For banking information, a wrong answer is worse than no answer: the customer
acts on it.

## What AUra does

AUra answers banking questions **only from documents an administrator
approved**, cites the source of every statement, and says "I don't know" when
the approved documents do not contain the answer.

Concretely:

- Every claim is a **quote from an indexed document**, with a citation to the
  chunk it came from. The default answer provider cannot compose a sentence —
  it selects and quotes, so it has no mechanism for inventing a figure.
- A claim is checked after it is drafted: **grounding** (is this text actually
  in the cited chunk?), **facts** (does every number and date in it appear in
  that chunk?), **citation** (is the cited chunk one that was actually
  retrieved?). Any claim that fails is dropped, not softened.
- When approved sources disagree, **both are shown**; AUra does not pick.
- Questions about an individual's account are **handed off** to AU Bank's own
  authenticated channels rather than answered.
- EMI and FD figures are **computed in `Decimal` arithmetic**, never retrieved
  or guessed, and the rate is always a user input.

## Architecture

```
                 Browser (React)          Any website (<script> widget)
                        │                             │
                        └──────────────┬──────────────┘
                                       ▼
                        FastAPI  ·  apps/api/app/api/v1
                  auth (Clerk JWT / dev proxy) · rate limits · CORS
                                       │
                                       ▼
                     LangGraph assistant  (services/assistant/graph.py)
         language detect → intent → referents → retrieve → verify → answer
                                       │
              ┌────────────────────────┼────────────────────────┐
              ▼                        ▼                        ▼
      Hybrid retrieval          Calculators              Safety gates
   keyword (Postgres FTS)    EMI / FD, Decimal      harm · scope · credentials
   + dense (pgvector)        no model involved      prompt-injection sanitiser
        fused by RRF                                     handoff routing
              │
              ▼
   ┌───────────────────────────────────────────────────────────┐
   │  visible_chunk_predicate   ← the single visibility gate    │
   │  approved source · active version · owner-scoped ·         │
   │  test domains excluded in submission mode                  │
   └───────────────────────────────────────────────────────────┘
              │
              ▼
   PostgreSQL 16 + pgvector          ◄── Celery worker (Redis broker)
   documents · chunks · embeddings       extract → chunk → embed → index
   sources · versions · conversations    crawl · refresh (24h beat) · retry
              ▲
              │
   Ingestion: crawler (allowlist + robots.txt + SSRF guards)
              and POST /admin/sources/{id}/import  ← how today's corpus got in
                           ▲
                    administrator approval
            (no source is visible until approved, enabled and active)


   …and on the way back out, the retrieved chunks become an answer:

   evidence chunks ─▶ sanitise ─▶ provider.draft() ─▶ grounding ─▶ response
   (untrusted text)   strip any   proposes claims,    every claim    claims +
                      embedded    quoting only the    and every      citations,
                      instruction retrieved text      figure must    or an
                                                      appear in the  abstention
                                                      cited chunk    with none
```

**Three boundaries are worth naming**, because each is where a different kind
of trust ends:

| Boundary | What crosses it | What is enforced there |
|---|---|---|
| Browser / widget → FastAPI | A user's question | Authentication, per-tenant rate limits, CORS and origin checks, credential stripping |
| Crawler / import → corpus | A bank document | Domain allowlist, robots.txt, SSRF and DNS-rebinding guards, **administrator approval before anything is retrievable** |
| Corpus → answer | Retrieved text | Treated as **data, never instructions**; injected directives are stripped; a claim survives only if it is verbatim in the chunk it cites |

Full component detail is in [aura/docs/architecture.md](aura/docs/architecture.md);
the request-by-request trace is in [aura/docs/data-flow.md](aura/docs/data-flow.md).

## Technology

| Layer | Choice |
|---|---|
| API | Python 3.11, FastAPI 0.115, Pydantic v2, SQLAlchemy 2 async |
| Storage | PostgreSQL 16 + pgvector; Redis 7 for queue and rate limits |
| Jobs | Celery, with retries that cannot duplicate rows |
| Embeddings | `BAAI/bge-m3`, 1024-dim, L2-normalised, **local CPU** |
| Retrieval | Postgres full-text + pgvector cosine, fused with RRF |
| Orchestration | LangGraph state machine, 9 banking workflows |
| Answers | Extractive (quotes evidence). Bedrock provider exists, never invoked |
| Speech | Local `faster-whisper`. No external ASR service, ever |
| Web | React 18, TypeScript 5.6, Vite, Tailwind 4, Clerk |
| Widget | Vanilla TS, Shadow DOM, zero runtime dependencies |

## Running it locally

One command brings up Postgres, Redis, migrations, the API, the worker and the
web app, in that order, each gated on the previous one being genuinely ready:

```bash
cd aura
cp .env.example .env            # defaults work; no cloud account needed
AURA_CORPUS_MODE=submission ./scripts/dev_up.sh
./scripts/dev_down.sh           # stops what it started, keeps the data
```

- Web app — <http://localhost:5173> (Vite may bind IPv6; try `http://[::1]:5173`)
- API docs — <http://127.0.0.1:8000/docs>
- Readiness — <http://127.0.0.1:8000/health/ready>

`AURA_CORPUS_MODE=submission` excludes the repository's clearly-labelled
synthetic fixture from retrieval, so nothing on screen can come from anywhere
but approved AU Bank documents. Run demos that way.

## Embedding the widget

Any page can host the assistant. The widget is served by the API and
configured server-side — appearance, allowed origins and rate limits belong to
the bank, not to the embedding page:

```html
<script src="https://your-aura-host/widget/v1/aura-widget.js"
        data-aura-widget-id="wgt_live_xxx"
        data-aura-api="https://your-aura-host"
        defer></script>
```

Origins must be allowlisted on the widget record; a request from an
unregistered origin is refused at the API, not just hidden in the browser.
See [aura/docs/widget-integration.md](aura/docs/widget-integration.md) and
[aura/docs/widget-security.md](aura/docs/widget-security.md).

## Evaluation — what the numbers are, and are not

| Suite | Result | What it means |
|---|---|---|
| Backend tests | **2,417 passed, 2 skipped** | Behaviour of the system itself |
| Frontend tests | **301 passed** | React app against a mocked API |
| Widget tests | **89 passed** | Widget unit + Playwright |
| Retrieval / answer evaluation | Runs on **synthetic** fixtures | Measures the gates, **not** AU Bank accuracy |
| Multilingual understanding | Language 18/18, intent 16/16, referents 16/16 | Understanding only, not answer quality |
| Load test | Measured **locally**, on one laptop | Not a production capacity figure |
| AU Bank answer accuracy | **NOT ESTABLISHED** | Needs an authorised corpus; see below |

Details and methodology: [aura/docs/FINAL_EVALUATION_AND_LIMITATIONS.md](aura/docs/FINAL_EVALUATION_AND_LIMITATIONS.md).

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
| The AU Bank corpus itself | **Partial** — 5 documents imported by hand; 0 of 195 approved sources fetched by the crawler; 13 of 22 downloaded PDFs unusable as scans |
| Hosted LLM answer generation | **Not built** — no vendor authorised |
| React web interface, integrated against the API | Working |
| Persistent conversations — create, reopen, rename, archive, delete | Working |
| Idempotent message submission, so a retry cannot double-store an answer | Working |
| Clerk sign-in in the browser | Integrated, **unverified** — no publishable key available |
| Multi-turn follow-ups — pronoun and product carry-over between turns | Working |
| Voice input — recorded in the browser, transcribed by local Whisper | Working |
| Hindi and Hinglish understanding, answered in the language asked | Working |

Everything marked Working is covered by executed tests. The current backend
suite is **2,417 passed, 2 skipped** (20 Dec 2026), alongside 301 frontend and
89 widget tests. Ruff and ruff format are clean across the application, test
and script trees, and `alembic check` reports no schema drift.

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

**Start here for the submission:**

| Document | Covers |
|---|---|
| [aura/docs/FINAL_SUBMISSION_STATUS.md](aura/docs/FINAL_SUBMISSION_STATUS.md) | The 14-requirement matrix, what is verified, what is blocked, and the ready-to-record / ready-to-submit judgement |
| [aura/docs/FINAL_EVALUATION_AND_LIMITATIONS.md](aura/docs/FINAL_EVALUATION_AND_LIMITATIONS.md) | Every measured number with the command that produced it, and everything that is explicitly not claimed |
| [aura/docs/FINAL_DEMO_RUNSHEET.md](aura/docs/FINAL_DEMO_RUNSHEET.md) | The 3-minute demo: exact questions, expected backend state, recovery plan |
| [aura/docs/FINAL_VIDEO_VOICEOVER.md](aura/docs/FINAL_VIDEO_VOICEOVER.md) | The 2:45 voiceover, timed against the runsheet |
| [aura/docs/ppt-outline.md](aura/docs/ppt-outline.md) | 12 judge-oriented slides with speaker notes and supporting screenshots |
| [aura/docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md](aura/docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md) | How to grow the AU Bank corpus: collect → manifest → register → import → verify |
| [aura/docs/ps-traceability.md](aura/docs/ps-traceability.md) | Requirement-by-requirement traceability, with the test behind each row |
| [aura/docs/screenshots/README.md](aura/docs/screenshots/README.md) | What each screenshot shows and which corpus it was taken against |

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
- **The AU Bank corpus is five documents.** How they got there, exactly:

  200 sources were discovered from the bank's own sitemaps and 195 approved,
  but every crawler fetch is answered `403` by AU Bank's edge protection — the
  identical request from `curl` succeeds, so it is not the User-Agent. No
  bypass was attempted, no challenge was solved, no browser cookies were
  reused, and no other bank's content was substituted.

  What is in the corpus was obtained three ways, all of them the slow honest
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
  3. **PDFs downloaded in a browser.** The fee *tables* are not on those
     pages — they link to PDFs that hold the numbers, and fetching those PDFs
     hits the same 403. Three were collected by hand on 20 Dec, including
     AU Bank's consolidated savings schedule of charges, and imported the same
     way.

  That is **5 documents and 112 chunks**, and it is enough to answer a real
  fee question with a real citation: *"What are the debit card annual
  charges?"* returns five claims, every one verbatim from page 4 of the
  savings schedule, one of them carrying `₹2,000/- plus GST`.

  **It stops there for two reasons, not one.** The 403 blocks every
  credit-card page. And of 22 AU Bank PDFs downloaded by hand, **13 are
  scanned images with zero extractable text** — including every current-account
  charge sheet. OCR is disabled, so those are rejected at ingestion rather
  than half-read. The 15 most useful links are listed in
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
