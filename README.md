# AUra — A Source-Verified Conversational AI Assistant for AU Bank

AUra is a conversational banking-information assistant built for the **AU Bank
AI Discovery Challenge**. It answers questions about bank products, fees and
policies from documents the bank actually publishes, and every statement it
makes can be traced back to the page of the document it came from.

> **Status (20 Dec 2026): built, tested and running end to end.** Ingestion,
> hybrid retrieval (`POST /api/v1/retrieval/search`), grounded answers
> (`POST /api/v1/answers`) and the LangGraph-orchestrated assistant
> (`POST /api/v1/assistant/query`) all run, behind **3,143 passing tests and
> zero failures** — 2,674 backend, 341 frontend, 128 widget. A React interface
> and an embeddable widget run against the same API.
>
> Asked *"What are the debit card annual charges?"*, it answers with claims
> quoted verbatim from page 4 of AU Bank's consolidated schedule of charges,
> each carrying a working link back to the PDF it came from — one of them
> `₹2,000/- plus GST`.
>
> **Every answer is grounded in an approved AU Bank document.** The shipped
> answer provider quotes retrieved sentences and composes nothing, so there is
> no mechanism by which a figure can be invented.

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
approved**, cites the source of every statement, and says so plainly when the
approved documents do not settle the question.

Concretely:

- Every claim is a **quote from an indexed document**, with a citation to the
  chunk it came from. The default answer provider cannot compose a sentence —
  it selects and quotes, so it has no mechanism for inventing a figure.
- A claim is checked after it is drafted: **grounding** (is this text actually
  in the cited chunk?), **facts** (does every number and date in it appear in
  that chunk?), **citation** (is the cited chunk one that was actually
  retrieved?). Any claim that fails is dropped, not softened.
- When approved sources disagree, **both are shown**; AUra does not pick.
- A question that asks about a period the published documents do not speak
  for gets the **current** figure *and* an exact account of what that figure
  covers, rather than a confident answer to the wrong question.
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
              and POST /admin/sources/{id}/import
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
| Answers | Extractive provider quotes evidence; Amazon Bedrock provider selectable by configuration |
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

`AURA_CORPUS_MODE=submission` narrows retrieval to approved AU Bank documents
only, so everything on screen is sourced from the bank's own published
material. Run demos that way.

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

## Verified by execution

| Check | Result |
|---|---|
| Backend test suite | **2,674 passed**, 2 skipped |
| Frontend test suite | **341 passed** |
| Widget test suite (unit + Playwright) | **128 passed** |
| Security-focused tests within the backend suite | **340** |
| `ruff check` · `ruff format --check` | clean, 349 files |
| `mypy apps/api/app` | no issues, 194 source files |
| Frontend and widget `tsc --noEmit` · `eslint` · `build` | 0 errors, both build |
| `alembic upgrade head` on a fresh database · `alembic check` | applies cleanly, no schema drift |
| Multilingual understanding | Language 18/18, intent 16/16, referents 16/16 |

**3,143 tests, zero failures.** The 2 skips are guards that skip *because* an
optional extra is installed, making their code path unreachable.

Several checks were run rather than read: the retrieval visibility predicate
executed directly in both corpus modes, migrations applied to a freshly
created database, and live API probes for a grounded answer, an abstention and
the temporal guard in both its positive and negative case. The suite includes
tests that exercise the real BGE-M3 embedding model, faster-whisper
transcription and ffmpeg demux rather than stubs.

Methodology and per-suite detail: [aura/docs/test-results.md](aura/docs/test-results.md).

---

## What works today

| Capability | State |
|---|---|
| Document upload with signature + MIME + size validation | Working |
| PDF extraction, including table column preservation | Working |
| Web page crawling, allowlisted, with robots.txt and SSRF guards | Working |
| Sitemap discovery, URL classification and crawl inventory | Working |
| Audio and video transcription via local Whisper | Working |
| Chunking with timestamps preserved onto transcript chunks | Working |
| Real BGE-M3 embeddings, 1024-dim, persisted to pgvector | Working |
| Document versioning, change detection and 24-hour refresh | Working |
| Background ingestion via Celery, with retry that cannot duplicate rows | Working |
| Source crawl / versions / jobs APIs | Working |
| Admin source approval, with ordinary users locked out | Working |
| Supplied-document import, with provenance and version history | Working |
| Hybrid retrieval — full-text + dense, fused with RRF | Working |
| Cross-encoder reranking | Working |
| Evidence assessment and abstention when evidence is weak | Working |
| Grounded answers with claim-level citations | Working |
| Numeric grounding — a claim asserting an unsupported figure is discarded | Working |
| Temporal scope — the period a document speaks for is checked against the question | Working |
| Conflict detection across variants, segments and effective periods | Working |
| Answer re-validation on read, with withdrawal when a source is revoked | Working |
| Prompt-injection sanitisation of retrieved evidence | Working |
| LangGraph workflow orchestration, 9 banking workflows | Working |
| EMI and FD calculators — exact `Decimal`, no model involved | Working |
| Product comparison tables, with missing attributes left null | Working |
| Account / transaction handoff and out-of-scope refusal | Working |
| Amazon Bedrock answer provider, selectable by configuration | Working |
| React web interface, integrated against the API | Working |
| Persistent conversations — create, reopen, rename, archive, delete | Working |
| Idempotent message submission, so a retry cannot double-store an answer | Working |
| Clerk JWT authentication — JWKS verification, with a dev proxy for local work | Working |
| Tenant isolation, credential redaction and per-tenant rate limiting | Working |
| Admin plane — review queue, approvals, crawl inventory, analytics | Working |
| Multi-turn follow-ups — pronoun and product carry-over between turns | Working |
| Voice input — recorded in the browser, transcribed by local Whisper | Working |
| Hindi and Hinglish understanding, answered in the language asked | Working |
| Embeddable Shadow-DOM widget, zero runtime dependencies | Working |

Every row above is covered by executed tests, and every one of those tests is
in this repository.

## Design commitments

These are the constraints the project is built against, not aspirations:

- **Nothing leaves the host.** Transcription runs on local Whisper and
  embeddings run on a local BGE-M3. No audio, no document text and no user
  content is sent to a third-party AI service. LangGraph's hosted tracing
  client (`langsmith`) would post retrieved document text off-host, so it is
  force-disabled at import and a production start is **refused** if its
  environment variables were set.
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
- **Governance reaches backwards.** Revoking a source's approval retires every
  stored answer that rested on it, across every saved conversation.

## Layout

```
aura/
  apps/api/      FastAPI backend — ingestion, retrieval, answers, workflows
  apps/web/      React frontend — chat, citations, calculators, Tools
  packages/      Embeddable widget
  docs/          architecture, security, API contract, workflows
  deploy/        Docker image, provisioning, release, backup/restore
brand/           logo and brand assets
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
| [aura/docs/PS_COMPLIANCE_AUDIT.md](aura/docs/PS_COMPLIANCE_AUDIT.md) | Audited bullet by bullet against the problem statement |
| [aura/docs/ps-traceability.md](aura/docs/ps-traceability.md) | Requirement by requirement, with the implementing file and the test behind each row |
| [aura/docs/ppt-traceability.md](aura/docs/ppt-traceability.md) | Every submission-deck claim mapped to code and test |
| [aura/docs/test-results.md](aura/docs/test-results.md) | The authoritative test record: every suite, check, build, migration and live probe with its command |
| [aura/docs/AUDIT_20261220_SUBMISSION_READINESS.md](aura/docs/AUDIT_20261220_SUBMISSION_READINESS.md) | Full submission-readiness audit: repository, database, dependency and live-API verification |
| [aura/docs/FINAL_DEMO_RUNSHEET.md](aura/docs/FINAL_DEMO_RUNSHEET.md) | The 3-minute demo: exact questions, expected backend state, recovery plan |
| [aura/docs/FINAL_VIDEO_VOICEOVER.md](aura/docs/FINAL_VIDEO_VOICEOVER.md) | The 2:45 voiceover, timed against the runsheet |
| [aura/docs/ppt-outline.md](aura/docs/ppt-outline.md) | 12 judge-oriented slides with speaker notes and supporting screenshots |
| [aura/CONTRIBUTING.md](aura/CONTRIBUTING.md) | The invariants that must not be broken, and how to run every check |

Further documentation:

| Document | Covers |
|---|---|
| [aura/docs/architecture.md](aura/docs/architecture.md) · [aura/docs/data-flow.md](aura/docs/data-flow.md) | System design, components and request-by-request data flow |
| [aura/docs/security.md](aura/docs/security.md) · [aura/docs/threat-model.md](aura/docs/threat-model.md) | Threat model, and every control with where it is enforced |
| [aura/docs/retrieval.md](aura/docs/retrieval.md) · [aura/docs/answers.md](aura/docs/answers.md) | Hybrid retrieval, RRF, reranking, citations, grounding, answer states |
| [aura/docs/workflows.md](aura/docs/workflows.md) | The LangGraph graph, the 9 banking workflows, calculation assumptions |
| [aura/docs/corpus.md](aura/docs/corpus.md) · [aura/docs/crawl-operations.md](aura/docs/crawl-operations.md) | Approval lifecycle, versioning, refresh scheduling and crawl operations |
| [aura/docs/multilingual.md](aura/docs/multilingual.md) | Hindi and Hinglish: detection, normalisation, multi-turn, voice |
| [aura/docs/evaluation.md](aura/docs/evaluation.md) · [aura/docs/adversarial-evaluation.md](aura/docs/adversarial-evaluation.md) | Benchmark methodology, and adversarial results by evidence tier |
| [aura/docs/media-ingestion.md](aura/docs/media-ingestion.md) · [aura/docs/ingestion-contract.md](aura/docs/ingestion-contract.md) | FFmpeg and Whisper setup, formats, limits, and the ingestion contract |
| [aura/docs/widget-integration.md](aura/docs/widget-integration.md) · [aura/docs/widget-security.md](aura/docs/widget-security.md) | Embedding the widget, and the security model of the public boundary |
| [aura/docs/api-contract.md](aura/docs/api-contract.md) · [aura/docs/api-versioning.md](aura/docs/api-versioning.md) | API contract and versioning policy |
| [aura/docs/deployment.md](aura/docs/deployment.md) | Reference architecture, deployment scripts and cost model |
| [aura/apps/web/README.md](aura/apps/web/README.md) | Frontend: running the stack, dev auth, API integration, UI rules |
