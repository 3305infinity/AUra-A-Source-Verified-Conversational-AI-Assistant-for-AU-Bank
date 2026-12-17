# API Contract — v1

Base path `/api/v1`. The live OpenAPI schema is at `/openapi.json`, with Swagger
UI at `/docs` and ReDoc at `/redoc` (all three are disabled when
`AURA_ENV=production`).

Everything below was read off the implemented routes and schemas, not planned
ahead of them.

---

## Authentication

All routes except the health probes require:

```
Authorization: Bearer <Clerk JWT>
```

The token is verified — signature against Clerk's JWKS, plus `exp`, `nbf`,
`iat`, `iss` and (when configured) `aud`. The authenticated identity is the
verified `(iss, sub)` pair, stored **verbatim**.

**There is no request field anywhere in this API that names the owner of a
resource.** Not in a body, not in a form field, not in a query parameter.
Schemas set `extra="forbid"`, so sending `owner_id` is a `422`, not a silently
ignored field.

If Clerk is not configured, protected routes return `503 auth_not_configured`.
They never fall open.

---

## Error envelope

Every error — including validation errors and framework 404/405 — uses one
shape:

```json
{
  "error": {
    "code": "not_found",
    "message": "Document not found.",
    "correlation_id": "0f3c...",
    "details": null
  }
}
```

`correlation_id` also appears on the response as `X-Correlation-ID` and in the
server logs, so a user can quote it in a support request and an operator can
find the matching log line. The `message` is a fixed, safe string; raw exception
text is never returned (Phase 0 SEC-11).

### Codes

| HTTP | `code` | Meaning |
|---|---|---|
| 401 | `auth_required` | Missing or malformed `Authorization` header |
| 401 | `auth_invalid_token` | Signature, claims or algorithm rejected |
| 401 | `auth_expired_token` | `exp` is past |
| 401 | `auth_untrusted_issuer` | `iss` is not the configured issuer |
| 401 | `auth_invalid_audience` | `aud` mismatch |
| 503 | `auth_not_configured` | Clerk settings absent — fails closed |
| 403 | `forbidden` | Authenticated but not permitted |
| 404 | `not_found` | Absent **or** owned by another tenant |
| 409 | `conflict` | Uniqueness violation |
| 422 | `validation_error` | Request body/params failed validation |
| 415 | `unsupported_media_type` | Extension, declared MIME or magic bytes rejected |
| 413 | `payload_too_large` | Upload exceeded the cap |
| 503 | `provider_unavailable` | Capability installed but not reachable |
| 503 | `provider_not_approved` | Capability deliberately disabled |
| 500 | `internal_error` | Unhandled — details only in logs |
| 503 | `service_unavailable` | A dependency is down |

**404 vs 403 for another tenant's resource.** A `403` would confirm the resource
exists, letting an attacker enumerate IDs across tenants. Absent and
not-yours are deliberately indistinguishable.

---

## Health

Unauthenticated, mounted both at the root and under `/api/v1`.

### `GET /health/live`

```json
{ "status": "alive" }
```

Always `200` while the process is up. Consults no dependency, so a database blip
cannot make an orchestrator kill healthy containers.

### `GET /health/ready`

`200` when ready, `503` when not.

```json
{
  "status": "ready",
  "checks": {
    "database": { "status": "up" },
    "pgvector": { "status": "enabled" },
    "authentication": { "status": "configured", "test_override_enabled": false },
    "embeddings": { "provider": "fake", "dimension": 1024 },
    "transcription": { "provider": "disabled" },
    "ocr": { "provider": "disabled" }
  }
}
```

Database and pgvector failures set `not_ready`. Optional capabilities are
reported but never fail the probe — they are off by default on purpose. No
connection string, credential or stack trace appears in any state.

---

## Sources

### `POST /api/v1/sources` → `201`

```json
{ "title": "AU Bank Savings Account page",
  "source_type": "web_page",
  "canonical_url": "https://www.aubank.in/..." }
```

`source_type` ∈ `web_page | pdf_document | faq | policy | press_release | other`
(default `other`). `canonical_url` must be `http(s)` — `file://` and
`javascript:` are rejected at the boundary. `title` is 1–512 chars, non-blank
after trimming.

`approval_status` is **not** an input. Sources are always created `pending`; a
client cannot self-approve one. A duplicate `canonical_url` for the same owner
is `409`.

Response (also the shape of every other source response):

```json
{ "id": "...", "title": "...", "source_type": "web_page",
  "canonical_url": "...", "approval_status": "pending",
  "created_at": "...", "updated_at": "..." }
```

### `GET /api/v1/sources` → `200`

Query: `limit` (1–100, default 50), `offset` (0–100 000, default 0),
`approval_status` (`pending | approved | rejected`).

```json
{ "items": [ /* SourceRead */ ], "total": 3, "limit": 50, "offset": 0 }
```

`total` counts the caller's rows only.

### `GET /api/v1/sources/{source_id}` → `200` / `404`

---

## Documents

### `POST /api/v1/documents` → `201`

`multipart/form-data`:

| Field | Required | Notes |
|---|---|---|
| `file` | yes | The document |
| `source_id` | no | Must belong to the caller, else `404` |

Accepted (extension **and** magic bytes must agree):

| Family | Extensions | Cap |
|---|---|---|
| Document | `.pdf`, `.txt`, `.md`, `.csv` | `AURA_MAX_UPLOAD_BYTES` (default 25 MB) |
| Image | `.png`, `.jpg`, `.jpeg`, `.webp` | same |
| Audio | `.wav`, `.mp3`, `.m4a` | `AURA_MAX_MEDIA_UPLOAD_BYTES` (default 100 MB) |
| Video | `.mp4` | media cap |

Rejections:

- `415` — unknown extension, declared MIME inconsistent with it, or content that
  does not match its claimed type. `evil.exe.pdf` is rejected here, by bytes
  (Phase 0 SEC-04).
- `413` — size cap exceeded. Enforced *during* the stream, so an oversized
  upload is cut off rather than buffered first (SEC-06).
- `422` — empty file, or path traversal / control characters in the filename.

The filename is stored for display only. The storage key is
`<owner_id>/<uuid4>`, derived entirely server-side, so a filename can never
address another tenant's path (SEC-12).

```json
{
  "document": {
    "id": "...", "original_filename": "rates.pdf", "mime_type": "application/pdf",
    "file_size": 20480, "content_hash": "<sha256>", "version": 1,
    "processing_status": "pending", "processing_error": null,
    "source_id": null, "created_at": "...", "updated_at": "..."
  },
  "duplicate_of_existing_content": false
}
```

`storage_key` is deliberately not exposed — it is an internal locator and
publishing it would leak the storage layout.

Re-uploading identical bytes creates a **new version** (`version: 2`) and sets
`duplicate_of_existing_content: true`, rather than erroring or silently
discarding. Re-uploads are usually intentional and the history is worth keeping.

`processing_status` ∈ `pending | processing | completed | failed | provider_unavailable`.

### `GET /api/v1/documents` → `200`

Query: `limit`, `offset`, `processing_status`. Same `Page` envelope.

### `GET /api/v1/documents/{document_id}` → `200` / `404`

### `DELETE /api/v1/documents/{document_id}` → `200` / `404`

```json
{ "document_id": "...", "deleted": true,
  "chunks_deleted": 12, "embeddings_deleted": 12,
  "storage_object_removed": true }
```

Counts come from the database, not from an assumption (Phase 0 SEC-14, where
a capped query reported success while silently missing rows).
`storage_object_removed: false` means the row is gone but the blob was not
removed — reported truthfully rather than smoothed over.

**There is no bulk or whole-collection delete endpoint**, and no request shape
that can be made to mean "everything". Phase 0 SEC-05 found a `/delete` route
that destroyed an entire collection when a filename was omitted. A test asserts
that `DELETE /api/v1/documents` does not exist.

---

## Retrieval

### `POST /api/v1/retrieval/search` → `200`

Hybrid search over the caller's corpus: PostgreSQL full-text and BGE-M3 dense
retrieval, fused with Reciprocal Rank Fusion, optionally reranked. Returns
citation-ready evidence and an explicit sufficiency assessment. Full design
notes in [retrieval.md](retrieval.md).

`POST`, not `GET`: the query is user text that may be long, may contain
Devanagari, and must not land in access logs, browser history or referrer
headers.

```json
{"query": "What is the annual debit card fee?", "top_k": 5}
```

| Field | Bounds | Default |
|---|---|---|
| `query` | 1–512 chars, required | — |
| `top_k` | 1–50 | `AURA_RETRIEVAL_TOP_K` |
| `keyword_candidates` | 1–200 | `AURA_RETRIEVAL_KEYWORD_CANDIDATES` |
| `dense_candidates` | 1–200 | `AURA_RETRIEVAL_DENSE_CANDIDATES` |
| `rerank_candidates` | 1–100 | `AURA_RETRIEVAL_RERANK_CANDIDATES` |
| `rrf_k` | 1–1000 | `AURA_RETRIEVAL_RRF_K` |

Every bound is enforced because each one costs database work or model
inference; unbounded values would be a denial-of-service lever for any
authenticated user.

**There is no `owner_id` field.** The tenant is the authenticated caller.
Because the request model sets `extra="forbid"`, a client attempting to send
one receives `422`, not a silently ignored field.

```json
{
  "query": "What is the annual debit card fee?",
  "evidence": [
    {
      "chunk_id": "...", "document_id": "...",
      "content": "The annual maintenance fee is 199 rupees...",
      "document_title": "Debit Card Fees", "source_url": "https://...",
      "section_title": "Annual Fees", "page_number": null,
      "effective_date": "2026-04-01", "retrieved_at": "2026-12-17T09:00:00Z",
      "keyword_rank": 1, "keyword_score": 0.0607,
      "dense_rank": 2, "dense_score": 0.8123,
      "rrf_score": 0.0325,
      "reranker_score": null, "reranker_rank": null,
      "retrieved_by": ["keyword", "dense"],
      "citation_gaps": [], "untrusted": true
    }
  ],
  "assessment": {
    "strength": "sufficient", "should_abstain": false, "reason": "none",
    "explanation": "...", "result_count": 5, "strong_count": 2,
    "best_dense_score": 0.81, "best_rrf_score": 0.0325,
    "citation_gaps": [], "thresholds_calibrated": false
  },
  "reranking": {
    "applied": false, "provider": "disabled", "model_name": null,
    "reason": "Reranking is disabled (AURA_RERANKER_PROVIDER=disabled)..."
  },
  "stats": {"keyword_results": 7, "dense_results": 11,
            "fused_results": 11, "returned": 5}
}
```

Notes a client must not ignore:

- **`untrusted: true` on every passage.** Retrieved text is data an outside
  party wrote. It is never an instruction, and a prompt builder must treat it
  as content to quote.
- **`citation_gaps` names what is missing.** A `null` `source_url` is reported,
  never constructed from a title. See [retrieval.md](retrieval.md#citations).
- **`thresholds_calibrated` is always `false` today.** The sufficiency
  thresholds are structural defaults awaiting an authorised corpus.
- **`reranker_score` is `null` unless a cross-encoder actually ran.** An RRF
  score is never relabelled as a model score.
- **Finding nothing is a `200`,** with `assessment.reason` of `no_results` —
  meaning the corpus does not cover the question, *not* that the answer is
  negative. A `404` would collapse those two into one.

`503` with code `provider_unavailable` when the embedding provider cannot be
reached. Keyword-only results are deliberately **not** returned in that case:
silently halving retrieval quality looks like a bad corpus and would be
diagnosed as one.

---

## Answers

### `POST /api/v1/answers` → `200`

Answers a banking question using only retrieved, approved, active-version
evidence. Runs retrieval server-side and verifies every claim against its cited
passages. Design notes in [answers.md](answers.md).

```json
{"question": "What is the annual fee and when is it waived?", "top_k": 5}
```

| Field | Bounds | Default |
|---|---|---|
| `question` | 1–512 chars, required | — |
| `language` | `en` \| `hi` \| `hi-latn` | detected from the question |
| `top_k` | 1–20 | `AURA_RETRIEVAL_TOP_K` |
| `include_evidence` | boolean | `false` |

**There is no `owner_id` and no `evidence` field.** The tenant is the
authenticated caller and the evidence comes from running retrieval
server-side. Under `extra="forbid"` either is a `422`, not a silently ignored
field — accepting client-supplied evidence would bypass every filter that
makes it trustworthy.

```json
{
  "question": "What is the annual fee and when is it waived?",
  "answer": {
    "state": "partial",
    "text": "The annual fee on the Classic debit card is 199 rupees. The retrieved documents did not establish the waiver conditions; this has not been inferred.",
    "claims": [
      {
        "text": "The annual fee on the Classic debit card is 199 rupees.",
        "citations": [
          {
            "chunk_id": "...", "document_id": "...",
            "document_title": "Testbank Card Terms (synthetic)",
            "document_version": 1,
            "source_id": "...", "source_version_id": "...",
            "source_url": "https://testbank.invalid/card-terms",
            "section_title": "Annual Fees", "page_number": null,
            "effective_date": null,
            "retrieved_at": "2026-12-17T09:00:00Z",
            "missing_fields": ["effective_date"]
          }
        ],
        "aspect": null, "verbatim": true, "facts": ["199 rupees"]
      }
    ],
    "language": "en",
    "provider": "extractive",
    "model_name": null,
    "conflicts": [],
    "unanswered_aspects": ["the waiver conditions"],
    "limitations": ["Evidence sufficiency thresholds are uncalibrated ..."],
    "rejected_claim_count": 0
  },
  "retrieval_assessment": { "...": "as returned by /retrieval/search" },
  "evidence": null
}
```

#### Answer states

| `state` | Meaning |
|---|---|
| `answered` | Every requested aspect is supported by evidence. |
| `partial` | Some aspects supported; `unanswered_aspects` names the rest. |
| `insufficient_evidence` | Nothing could be supported. Not a negative answer. |
| `conflicting_evidence` | Approved sources disagree; `conflicts` carries both. |
| `out_of_scope` | Account-specific, or outside banking information. |
| `generation_failed` | Provider timed out, was unavailable, or returned something unusable. |

Every outcome is a `200`. The caller asked a question and this is the honest
response to it; an HTTP error would say the request was malformed, which it
was not.

#### Notes a client must not ignore

- **Each claim carries its own citations**, so a frontend can render a source
  inline next to one statement rather than as a bibliography.
- **`effective_date` is never inferred from `retrieved_at`.** A `null` means
  the document does not state one, and `missing_fields` says so.
- **`rejected_claim_count` > 0** means the provider proposed statements the
  evidence did not support. They were discarded; the figures they contained are
  deliberately not returned.
- **`conflicts` are shown, never resolved.** A later effective date does not
  win; `date_separated` reports that dates differ.
- **`unanswered_aspects` is never filled in by inference.** A missing waiver
  condition stays missing.

`503` with code `provider_unavailable` when retrieval's embedding provider
cannot be reached.

---

## Not implemented

No chat or comparison endpoint exists. `POST /api/v1/answers` is single-turn:
it holds no conversation state and no session history.

No hosted LLM provider is configured. `AURA_ANSWER_PROVIDER` defaults to
`disabled`; the `extractive` provider quotes evidence verbatim rather than
composing prose. See [answers.md](answers.md).
