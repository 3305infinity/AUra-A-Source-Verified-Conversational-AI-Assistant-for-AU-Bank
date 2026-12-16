# AUra — A Source-Verified Conversational AI Assistant for AU Bank

AUra is a conversational banking-information assistant built for the **AU Bank
AI Discovery Challenge**. It answers questions about bank products, fees and
policies from documents the bank actually publishes, and it is built so that
every answer can be traced back to the source it came from.

> **Status: Phase 2 (knowledge ingestion and indexing).** There is no chat
> interface and no retrieval API yet — those are Phase 3. What exists today is
> the ingestion and indexing engine underneath them, plus the authentication
> and tenancy foundation from Phase 1.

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
| Chat, retrieval, reranking, frontend | **Not built** — Phase 3 |

Everything in that table is covered by executed tests. The current suite is
**586 passed, 2 skipped**.

## Design commitments

These are the constraints the project is built against, not aspirations:

- **Nothing leaves the host.** Transcription runs on local Whisper and
  embeddings run on a local BGE-M3. No audio, no document text and no user
  content is sent to a third-party AI service. External ASR is implemented as
  *disabled* and stays that way until terms, hosting region and approval are
  verified in writing.
- **Only approved sources are crawled.** The crawler works from an explicit
  allowlist, honours robots.txt, refuses private/internal addresses, and
  re-checks policy on every redirect hop.
- **Retrieved web content is untrusted data.** It is never treated as
  instructions.
- **Fail closed.** Missing auth configuration returns 503, never anonymous
  access. A failed reprocess never destroys the version currently serving.
- **Tenant isolation is structural**, enforced by composite foreign keys rather
  than by remembering to filter.

## Layout

```
aura/          the product — API, ingestion pipeline, workers, tests, docs
brand/         logo and brand assets
```

`Cook_GPT-main/` — an earlier third-party prototype — was read as a reference
baseline during the Phase 0 audit and left byte-for-byte unchanged. It is not
part of what AUra ships and is not published here. AUra shares no code,
configuration, dependencies or credentials with it.

## Getting started

Setup, configuration and the full endpoint list live in **[aura/README.md](aura/README.md)**.

Further documentation:

| Document | Covers |
|---|---|
| [aura/docs/architecture.md](aura/docs/architecture.md) | System design and verified behaviour |
| [aura/docs/security-model.md](aura/docs/security-model.md) | Threat model and controls |
| [aura/docs/provider-decisions.md](aura/docs/provider-decisions.md) | Which AI providers are used, and what has actually been run |
| [aura/docs/media-ingestion.md](aura/docs/media-ingestion.md) | FFmpeg and Whisper setup, formats, limits |
| [aura/docs/ingestion-contract.md](aura/docs/ingestion-contract.md) | Ingestion pipeline contract |
| [aura/docs/api-contract.md](aura/docs/api-contract.md) | API contract |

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
- **Retrieval quality is unmeasured.** The test corpus is a handful of chunks.
