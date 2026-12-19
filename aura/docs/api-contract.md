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

### What an error never contains

`message` is a fixed string chosen from a closed set. None of the following
reaches a client, at any status code:

- Raw exception text, stack traces or file paths.
- Database errors, SQL, or constraint names.
- AWS or botocore error messages. Provider failures are translated at the
  thread boundary and surface as `provider_unavailable` or
  `GENERATION_FAILED` with no vendor detail attached.
- The system prompt or any fragment of it.
- Whether a resource exists, when it belongs to someone else.

Retrieved document text is a separate matter and is *not* covered by that list:
an answer carries its evidence and citations by design, and a `GENERATION_FAILED`
answer still returns the retrieved passages in its `200` payload so the user
gets the sources even when drafting failed. That is the user's own
owner-scoped retrieval, not a leak — but it is why the rule is stated about the
error envelope specifically rather than about responses in general.

The `correlation_id` is the only handle a user gets, and it is the intended
one: it links a support request to a log line without putting anything
sensitive in the response.

### Ownership is never a parameter

No endpoint accepts an owner, tenant or user identifier from a client, in a
path, query, body or header. Ownership is taken from the verified JWT subject.
Request schemas set `extra="forbid"`, so sending one is a `422` rather than
being silently ignored — the distinction matters, because silently ignoring it
is how an attacker learns the field name is right but the value is dropped.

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

A PDF is additionally bounded by `AURA_PDF_MAX_PAGES` (default 2000). Over the
cap, the upload still succeeds and extraction **truncates** rather than
failing: the result carries a `TRUNCATED` warning naming the real page count,
and `metadata.page_count` stays the declared total while
`metadata.pages_extracted` and `metadata.pages_truncated` record what actually
happened.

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

## Corpus

### `GET /api/v1/corpus/status` → `200`

What the caller's corpus can answer, and the starter questions it has been
shown to answer. Asked by the welcome screen before it offers anything.

Always `200`. "Nothing is indexed" is a state the client renders, not an
error — a `404` would make an honest empty corpus indistinguishable from a
missing endpoint.

```json
{
  "state": "awaiting_content",
  "authorised_documents": 0,
  "authorised_chunks": 0,
  "provisional_documents": 0,
  "provisional_chunks": 0,
  "last_indexed_at": null,
  "approved_domains": ["www.au.bank.in"],
  "suggestions": []
}
```

| Field | Meaning |
|---|---|
| `state` | `awaiting_content` — nothing authorised is indexed. `indexed_without_suggestions` — authorised content exists, but no derived question survived verification. `ready` — both. |
| `authorised_*` | From a source that is APPROVED **and** whose canonical URL still passes the live approved-source allowlist. |
| `provisional_*` | Indexed but not demonstrable: fixtures, and uploads with no source provenance. Reported, never counted as knowledge. |
| `suggestions[]` | `text` (sent verbatim to the answer endpoint), `label`, `source_title`, `source_url`. |

Each suggestion is **derived** from the section headings of indexed documents
and then **verified**: it is put through the same hybrid retrieval path the
answer endpoint uses, and is returned only if it reaches non-abstaining
evidence. If verification cannot run — the embedding provider is down — the
list is empty rather than unverified. There is no hand-written fallback.

Headings only; chunk body text is untrusted retrieved content and must never
become a question the user is invited to click.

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
        "aspect": null, "verbatim": true, "facts": ["199 rupees"],
        "continues_in_source": false, "continues_from_source": false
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
- **`continues_in_source` / `continues_from_source` mean the quoted sentence
  was cut by a chunk boundary** at the end or the start. Render an indicator —
  the shipped clients use `[…continues in the source]` and `[the source
  sentence starts earlier…]`. **Do not complete the sentence.** The server
  will not either: generated text under a citation is the one thing a grounded
  client must never produce. Both default to `false`, so an older client that
  ignores them is wrong only by omission.
- **`unanswered_aspects` is never filled in by inference.** A missing waiver
  condition stays missing.

`503` with code `provider_unavailable` when retrieval's embedding provider
cannot be reached.

---

## Assistant workflows

### `POST /api/v1/assistant/query` → `200`

Routes one question to one of nine banking workflows and returns a structured
result. Design notes in [workflows.md](workflows.md).

```json
{"question": "Compare the savings and current account fees", "top_k": 5}
```

| Field | Bounds | Default |
|---|---|---|
| `question` | 1–512 chars, required | — |
| `language` | `en` \| `hi` \| `hi-latn` | detected from the question |
| `top_k` | 1–20 | `AURA_RETRIEVAL_TOP_K` |
| `calculation` | object, see below | `null` |
| `include_assessment` | boolean | `false` |

`calculation` supplies calculator inputs explicitly instead of relying on the
question text. Every field is optional and every field is bounded:

| Field | Bounds |
|---|---|
| `principal` | > 0, ≤ 1,000,000,000 |
| `annual_rate_percent` | ≥ 0, ≤ 100 |
| `tenure_months` | 1–600 |
| `compounding` | `simple` \| `annually` \| `half_yearly` \| `quarterly` \| `monthly` |

**There is no `owner_id` and no `evidence` field**, for the same reason as on
`/answers`: the tenant is the authenticated caller and the evidence comes from
running retrieval server-side. `extra="forbid"` makes either a `422`.

**No rate is ever defaulted or looked up.** A calculation missing the rate
returns `needs_input` and asks for it, because a figure computed against a
guessed rate looks authoritative and is wrong.

#### Response

Shaped so a client can render a result without knowing which workflow ran:
`status` says what happened, `message` is the prose, and the workflow-specific
payloads are `null` or empty unless that workflow produced them.

```json
{
  "question": "EMI on 10 lakh at 9% for 10 years",
  "intent": "emi_calculation",
  "route_reason": "loan repayment calculation",
  "status": "completed",
  "message": "On a principal of 1,000,000.00 at 9% a year over 120 months, the equated monthly instalment is 12,667.58. Total repayment is 1,520,109.60, of which 520,109.60 is interest.",
  "notes": [
    "Reducing-balance interest, compounded monthly.",
    "A fixed interest rate for the whole tenure; a floating rate would change the instalment.",
    "Equal instalments, each paid on schedule, with no prepayment or default.",
    "Excludes processing fees, insurance, statutory charges and taxes.",
    "The interest rate used is the one supplied in the request. It is NOT an AU Bank rate and was not read from any AU Bank document.",
    "Total payment is the rounded monthly instalment multiplied by the tenure, which is what is actually debited; lenders commonly adjust the final instalment by a few paisa."
  ],
  "answer": null,
  "emi": {
    "principal": "1000000.00", "annual_rate_percent": "9", "tenure_months": 120,
    "monthly_emi": "12667.58",
    "total_payment": "1520109.60", "total_interest": "520109.60"
  },
  "fd": null,
  "calculation_inputs": {
    "principal": "1000000", "annual_rate_percent": "9", "tenure_months": 120,
    "compounding": null,
    "inferred_fields": ["principal", "annual_rate_percent", "tenure_months"]
  },
  "products": [],
  "comparison": [],
  "official_urls": [],
  "retrieval_assessment": null,
  "resolved_question": null,
  "referents": [],
  "unresolved_reference": false
}
```

An evidence-backed workflow instead fills `answer` with the same `AnswerRead`
object `POST /api/v1/answers` returns, carrying its per-claim citations, and
leaves `emi` / `fd` null. A comparison additionally fills `comparison`:

```json
{
  "intent": "product_comparison",
  "status": "completed",
  "products": ["savings account", "current account"],
  "comparison": [
    {"attribute": "the fee or charge", "values": [
      {"product": "savings account", "value": "The annual fee on the savings account is 250 rupees."},
      {"product": "current account", "value": "The annual fee on the current account is 750 rupees."}
    ]},
    {"attribute": "the applicable limit", "values": [
      {"product": "savings account", "value": "The savings account requires a minimum balance of 5000 rupees."},
      {"product": "current account", "value": null}
    ]}
  ]
}
```

One row per aspect the evidence touched; a row whose every cell would be
`null` is omitted rather than rendered empty. A cell is filled when a
*verified* claim names both the product and the aspect, so its `value` is the
claim text — already citation-backed through `answer.claims`.

#### Intents

`faq`, `product_discovery`, `product_comparison`, `emi_calculation`,
`fd_calculation`, `eligibility_documents`, `official_link`, `account_handoff`,
`out_of_scope`.

`route_reason` names the rule that selected the workflow. It never quotes the
question back, so a reason is safe to log and to show.

#### Statuses

| `status` | Meaning |
|---|---|
| `completed` | The workflow produced a result. |
| `insufficient_evidence` | Nothing could be supported, or nothing could be cited. |
| `needs_input` | A calculation was asked for without enough numbers; `message` names what is missing. |
| `handoff` | Account-specific or transactional. Directed to an official channel. |
| `refused` | Outside what AUra covers. |
| `failed` | Timed out or errored. Any evidence already gathered is still returned. |

Every outcome is a `200`, for the same reason as on `/answers`: the request was
well-formed and this is the honest response to it.

#### Notes a client must not ignore

- **A `null` comparison cell means the documents did not state that attribute
  for that product.** It is not zero, not an empty string, and not inferred
  from the other product — each of which would read as a fact.
- **`notes` is always present and is part of the answer.** A figure rendered
  without its assumptions is a figure presented as more certain than it is.
- **`official_urls` carries only addresses stored on a cited document.** No URL
  is composed, guessed or pattern-completed; a plausible-looking application
  URL is a phishing vector.
- **`calculation_inputs.inferred_fields`** names what was parsed out of free
  text rather than supplied, so a misparse is visible before anyone acts on the
  figure.
- **`status` is not `answer.state`.** `answer.state` describes what the
  *evidence* supported; `status` describes what the *workflow* did. A
  calculator run has no evidence at all and still completes.

#### Follow-up resolution (Request T)

Three fields report what a pronoun was taken to mean. They are only meaningful
inside a conversation, where earlier turns exist.

| Field | Meaning |
|---|---|
| `resolved_question` | The question actually retrieved for, when it differs from what was typed. `null` means the question was used as-is. |
| `referents` | Products carried in from earlier turns to fill the reference. |
| `unresolved_reference` | A reference was detected but nothing in recent history resolved it. |

- **A client should display `referents`.** An answer about credit card fees in
  reply to "what about its fees?" is only trustworthy if the reader can see
  which product was assumed, and re-ask when the guess was wrong.
- **`unresolved_reference` changes how an abstention should be explained.** The
  question ran unresolved and almost certainly abstained; rendering that as
  "the documents do not cover this" would be a false explanation of a true
  outcome. The honest message is that the reference was the problem.
- **Referents come from earlier *user* turns only.** A product named only by a
  previous assistant answer is never inherited, so a wrong answer in one turn
  cannot steer retrieval in the next.
- **Resolution does not change retrieval's authority.** The resolved question
  goes through the same scope check, the same retrieval and the same grounding
  as a first question. Evidence is retrieved fresh every turn; nothing is
  carried between them.

---

## Conversations

Persistent threads. Six routes, all authenticated, all scoped to the verified
caller. `POST /api/v1/assistant/query` is unchanged and still works
standalone — these add storage around the same workflow run, they do not
replace it.

**Tenancy.** Every query filters on the owner derived from the token, *and*
`conversation_messages` carries a composite foreign key
`(conversation_id, owner_id) → conversations(id, owner_id)`, so a message
cannot be attached to another tenant's thread even by code that forgets its
`WHERE`. A thread that is not yours is a `404`, never a `403`: a `403` would
confirm that the id names something real.

### `POST /api/v1/conversations` → `201`

```json
{"title": "Savings account fees"}
```

`title` is optional (1–200 chars). Omit it and the thread is called
`New conversation` until its first question renames it — from the question
text, truncated at a word boundary. **No model is involved**; this phase adds
no summarisation.

Returns a `ConversationRead`:

```json
{
  "id": "0f3b…",
  "title": "New conversation",
  "created_at": "2026-12-18T09:00:00Z",
  "updated_at": "2026-12-18T09:00:00Z",
  "archived_at": null,
  "message_count": 0
}
```

### `GET /api/v1/conversations` → `200`

| Query | Bounds | Default |
|---|---|---|
| `limit` | 1–100 | 20 |
| `offset` | 0–100 000 | 0 |
| `include_archived` | boolean | `false` |

`include_archived=true` returns archived threads **instead of** live ones, not
as well as them. Response: `{items, total, limit, offset}`, newest update
first.

### `GET /api/v1/conversations/{id}` → `200` / `404` / `422`

| Query | Bounds | Default |
|---|---|---|
| `limit` | 1–200 | 100 |
| `offset` | 0–100 000 | 0 |

```json
{
  "conversation": { "...": "ConversationRead" },
  "messages": [
    {
      "id": "…", "role": "user", "content": "What is the annual fee?",
      "created_at": "2026-12-18T09:00:01Z",
      "intent": null, "status": null, "response": null,
      "evidence_status": "not_applicable", "withheld_claims": 0
    },
    {
      "id": "…", "role": "assistant", "content": "The annual fee is …",
      "created_at": "2026-12-18T09:00:04Z",
      "intent": "faq", "status": "completed",
      "response": { "...": "the full AssistantResponse, as returned" },
      "evidence_status": "supported", "withheld_claims": 0
    }
  ],
  "total_messages": 2, "limit": 100, "offset": 0
}
```

`response` is the stored `AssistantResponse`, **re-validated against the
current corpus policy before it is returned** — not replayed blindly. A
reopened thread renders what the user saw *only while the evidence behind it
is still authorised*. Claims, citations, comparison cells, calculator figures,
handoff text and abstention states are all included when it is.

Two companion fields say what happened:

| Field | Values |
|---|---|
| `evidence_status` | `not_applicable` · `supported` · `partially_withheld` · `withheld` |
| `withheld_claims` | how many claims were dropped (`0` unless withheld) |

* **`supported`** — every chunk the answer cites is still visible. The stored
  object is returned unchanged.
* **`partially_withheld`** — some citations are gone. Those claims are
  removed; the rest are returned, and `withheld_claims` counts the removals.
* **`withheld`** — nothing it cited is visible any more, *or* the stored
  payload no longer validates and the server is in submission mode. `response`
  becomes `null`, `status` becomes `"withheld"`, and `content` is replaced by
  an explicit withdrawal notice in the answer's language. **The user's question
  is preserved; only the answer is withdrawn.** Nothing is deleted — restoring
  the source's approval restores the turn.
* **`not_applicable`** — a user turn, or an assistant turn with no claims to
  check.

Visibility is decided by the same `visible_chunk_predicate` that filters
retrieval, so there is no way for a reopened thread to show an answer the
system would decline to produce today.

`response` is also `null` on a user turn, and in *development* mode on an
assistant turn whose stored payload no longer validates against the current
response shape — `content` still carries the prose in that case, so schema
drift does not become data loss on a developer's machine.

Ordering is `created_at`, then `role`. The role tiebreak is load-bearing:
`created_at` defaults to `clock_timestamp()` rather than `now()` precisely
because `now()` is transaction-start time and would give a question and its
answer the same timestamp.

### `PATCH /api/v1/conversations/{id}` → `200` / `404` / `409` / `422`

```json
{"title": "Renamed", "archived": true}
```

Both fields optional, at least one required — an empty patch is a `409` rather
than a silent success. `archived` is a boolean, not a timestamp, so a client
cannot backdate when something was put away.

### `DELETE /api/v1/conversations/{id}` → `204` / `404`

Permanent, and it cascades to every message in the thread. Archiving is the
ordinary lifecycle and is what the UI offers; this exists because a user who
asks for their history to be destroyed is entitled to that.

### `POST /api/v1/conversations/{id}/messages` → `201` / `200` / `404` / `409` / `422`

```json
{
  "question": "Calculate the EMI on 500000 at 10.5% for 60 months",
  "language": "en",
  "client_message_id": "7c1e…",
  "include_assessment": true
}
```

| Field | Bounds | Default |
|---|---|---|
| `question` | 1–512 chars, required | — |
| `language` | `en` \| `hi` \| `hi-latn` | detected |
| `top_k` | 1–20 | `AURA_RETRIEVAL_TOP_K` |
| `calculation` | same object as `/assistant/query` | `null` |
| `client_message_id` | 1–64 chars | `null` |
| `include_assessment` | boolean | `false` |

Runs the same `AssistantService` the standalone route runs, then stores the
question and the answer **in one transaction with one commit**. If anything
raises, the session rolls back and the thread is left exactly as it was — no
question stranded without a reply, and the idempotency key is released with
it. A workflow *refusal* is not a failure: `insufficient_evidence`,
`needs_input` and `handoff` are ordinary results and are stored.

`409` when the thread is archived. Restore it first; appending to something
the user has put away would resurrect it silently.

Returns both stored turns plus the thread's new state:

```json
{
  "conversation": { "...": "ConversationRead" },
  "user_message": { "...": "ConversationMessageRead" },
  "assistant_message": { "...": "ConversationMessageRead" },
  "idempotent_replay": false
}
```

**Idempotency.** A resubmitted `client_message_id` returns `200` with
`idempotent_replay: true` and the turn already stored, instead of asking the
workflow the same question twice and keeping two differently-worded answers to
it. The check runs before any work, so a replay costs no retrieval. The
database constraint behind it is
`UNIQUE (conversation_id, client_message_id, role)` — `role` is part of the
key because one submission legitimately writes two rows.

#### API change in this phase

`include_assessment` was added to `MessageCreate`. It already existed on
`/assistant/query`; it is offered here because this response is *stored*, and
without it a reopened thread would silently lose the evidence diagnostics the
user was shown live. The flag defaults to `false` on both routes, so no
existing client sees a different response. Nothing was removed or renamed.

#### What is deliberately not stored

Tokens, headers, credentials, correlation ids, and any account or transaction
detail. `payload` is a projection of a response AUra composed from approved
documents; account-specific questions never reach a workflow that produces
one. Monetary values inside it are JSON **strings** — the API serialises
`Decimal` that way, and nothing parses them to a float on the way in or out.

#### Retention and deletion

Threads are kept until the owner deletes them. There is no automatic expiry
and no background purge. Archiving sets `archived_at` and hides the thread
from the default listing; it deletes nothing. `DELETE` removes the row and
cascades to its messages. Deleting the user cascades to everything they own.

---

## Crawl control plane (admin)

Eight endpoints under `/api/v1/admin/crawl`, all behind `require_admin`.
Administrator status comes from `settings.admin_subjects` — server
configuration, not a database column and not a hardcoded identity. Nothing a
client sends can grant it; an attempt returns `403`.

Operational detail is in [`crawl-operations.md`](crawl-operations.md).

| Method | Path | Success | Notes |
|---|---|---|---|
| `GET` | `/api/v1/admin/crawl/overview` | `200` | Headline figures, freshness, running run |
| `GET` | `/api/v1/admin/crawl/inventory` | `200` | Paginated; `limit` ≤ 200 |
| `GET` | `/api/v1/admin/crawl/inventory/{id}` | `200` / `404` / `422` | Plain `404`; never says whose it is |
| `GET` | `/api/v1/admin/crawl/runs` | `200` | `limit` ≤ 100 |
| `GET` | `/api/v1/admin/crawl/runs/{id}` | `200` / `404` | |
| `GET` | `/api/v1/admin/crawl/changes` | `200` | Optional `source_id` filter |
| `POST` | `/api/v1/admin/crawl/refresh` | `200` | Asynchronous; see below |
| `POST` | `/api/v1/admin/crawl/retry` | `200` | Resets failure counters only |

### Tenancy

These reads are **tenant-scoped** — an administrator sees their own corpus.
This differs deliberately from `GET /api/v1/admin/sources`, which crosses
tenants because an approval queue showing only your own sources would be
useless. An inventory has no such need, and a cross-tenant one would be a way
to enumerate another tenant's sources.

### `GET /api/v1/admin/crawl/overview`

Every field is a live database read. There are no defaults and no cached
values: on an empty corpus the counts are `0` and
`last_successful_refresh_at` is `null`.

The five populations are reported separately and must not be conflated:
`discovered` ⊇ `relevant` ⊇ `approved_sources` ⊇ `crawled` ⊇
`indexed_documents`. `awaiting_approval` is the gap between `relevant` and
what AUra is permitted to fetch.

`next_scheduled_refresh_at` is `null` when nothing has succeeded yet — the
next refresh is "as soon as the scheduler notices", and a timestamp there
would be a guess.

### `POST /api/v1/admin/crawl/refresh`

```jsonc
{ "url_ids": [], "discover": true }   // empty url_ids = full refresh
```

`url_ids` is capped at 500 entries. Unknown body fields are rejected with
`422` (`extra="forbid"`), so a stray `owner_id` is refused rather than
silently ignored.

Always `200`; the body says what happened:

```jsonc
{ "dispatched": true,  "already_running": false, "running_run_id": null, "detail": "…" }
{ "dispatched": false, "already_running": true,  "running_run_id": "…",  "detail": "A refresh is already running." }
{ "dispatched": false, "already_running": false, "running_run_id": null, "detail": "Could not submit … Nothing was started." }
```

A refresh is never reported as started when the broker refused the message.
Concurrent refreshes are refused by a partial unique index in PostgreSQL, so
the check is not advisory.

### `POST /api/v1/admin/crawl/retry`

```jsonc
{ "url_ids": [], "all_failed": true }
```

Fetches nothing. It clears failure counters so URLs skipped after repeated
failures become eligible on the next refresh.

---

## Voice input

Two endpoints, both authenticated like everything else. Neither creates nor
stores anything: the audio is deleted in a `finally` block and the transcript
exists only in the response body.

There is deliberately **no endpoint that asks a question from audio.** A
transcript comes back as a draft, the user reads and corrects it, and submits
it through `POST /api/v1/conversations/{id}/messages` like any typed question.

### `GET /api/v1/voice/capability` → `200`

Whether the microphone should be offered, and within what limits. Called
before the control is drawn, so an unconfigured deployment never spends a
browser permission prompt to discover that voice does not work.

```json
{
  "available": true,
  "reason": null,
  "max_bytes": 8388608,
  "max_duration_seconds": 90.0
}
```

| field | meaning |
|---|---|
| `available` | True only when voice input is enabled, an approved ASR provider is available and the decoder is installed. |
| `reason` | Why not, when `available` is false. Names a missing capability — never a path or a credential. |
| `max_bytes`, `max_duration_seconds` | Client-side courtesy limits. The server enforces both regardless. |

This never returns an error for a misconfigured provider. An unbuildable or
unapproved provider reads as `available: false` with a reason, not as a 500.

### `POST /api/v1/voice/transcribe` → `200`

`multipart/form-data`:

| field | | |
|---|---|---|
| `audio` | file, required | One short spoken question. |
| `language` | string, optional | Hint passed to the model, **not** a promise about the output. Unset means the model detects — the right default for someone who switches between Hindi and English. The web UI deliberately sends nothing; see [multilingual.md](multilingual.md) §6. |

```json
{
  "text": "What is the annual debit card fee",
  "detected_language": "en",
  "duration_seconds": 8.626,
  "provider": "local_whisper",
  "model": "tiny"
}
```

`provider` and `model` are returned so a client can be honest about
transcription quality rather than presenting every transcript as equally
reliable.

**Errors.** The envelope is the standard one; `detail` carries a machine
`reason` and a human `message`.

| status | `reason` | when |
|---|---|---|
| `400` | `empty`, `too_long`, `no_audio_track`, `decode_failed` | The clip is unusable. |
| `413` | `too_large` | Over `max_bytes`. Applied to the read itself, so the body is never fully buffered. |
| `415` | `unsupported_format` | Not one of `.webm .ogg .oga .wav .mp3 .m4a .mp4`, checked by **magic bytes, not filename**. |
| `503` | `disabled`, `provider_unavailable`, `transcription_failed`, `timeout` | The request was fine; the capability is not there. |

---

## Answer feedback

Five endpoints. Feedback is attached to one stored assistant message and is
owned by the tenant that asked the question.

| Method | Path | Success | Notes |
|---|---|---|---|
| `PUT` | `/api/v1/messages/{message_id}/feedback` | `201` / `200` | `201` created, `200` updated |
| `GET` | `/api/v1/messages/{message_id}/feedback` | `200` / `404` | |
| `DELETE` | `/api/v1/messages/{message_id}/feedback` | `204` | Withdraws; does not delete the row |
| `GET` | `/api/v1/feedback/summary` | `200` | This tenant's totals |
| `GET` | `/api/v1/admin/feedback/summary` | `200` / `403` | Across tenants; admin only |

### Request

```json
{
  "rating": "not_helpful",
  "reason": "missing_information",
  "comment": "The second-year fee is not stated."
}
```

`rating` is required: `helpful` or `not_helpful`. `reason` is optional and one
of `incorrect_answer`, `missing_information`, `irrelevant_result`,
`incorrect_citation`, `wrong_language`, `other`. `comment` is optional, at most
1000 characters. `extra="forbid"`: an unknown key is a `422`.

### Why PUT

One answer carries one opinion. A unique constraint on
`(message_id, owner_id)` means a double-click cannot create two rows however
the client behaves. Resubmitting replaces what was said.

### Comment screening

The comment is screened by `find_credentials` **before** the row is written. A
comment carrying something credential-shaped is a `422` and nothing is stored
— not redacted and stored, because redacting means the value reached disk
first. The error names the kind of credential found and **never echoes the
value**.

### Ownership

A `message_id` belonging to another tenant is a **`404`**, byte-identical to
the response for an id that does not exist. A `403` would confirm the message
exists. Only assistant turns can be judged; a user turn is also a `404`.

### Response

Carries a snapshot of the answer as it was judged — `answer_status`,
`answer_intent`, `answer_language` and `cited_source_version_ids` — rather than
a join. A later re-crawl can change what the cited source says; it must not
change the record of what the user was complaining about.

Feedback is never treated as banking content and never becomes training data
on its own. See [analytics.md](analytics.md).

---

## Analytics

| Method | Path | Success | Notes |
|---|---|---|---|
| `GET` | `/api/v1/analytics/answers` | `200` | This tenant's own answers |
| `GET` | `/api/v1/admin/analytics/answers` | `200` / `403` | Across tenants; admin only |

`days` is optional, `1` to `365`, default `30`. Out of range is a `422`: there
is no "all time" option, because an unbounded aggregate over a table that
grows with every answer is the query that gets slower every week.

Everything returned is a count or a percentile — no question text, no answer
text, no conversation id, no user identity. That is what makes the admin
variant safe to compute across tenants.

Two field conventions worth knowing before rendering them:

* **`null`, not `0`, for "nothing to divide".** `citation_coverage` is `null`
  when no claim was made. 0.0 would read as "nothing is cited" rather than
  "nothing was claimed".
* **`tokens.available` is `false` with a reason**, and `estimated_cost_usd` is
  `null`. Token usage and cost are never estimated; see
  [analytics.md](analytics.md) for the metric definitions and for what
  `retrieval_failures` does and does not mean.

---

## Widget registration (tenant-scoped)

| Method | Path | Success | Notes |
|---|---|---|---|
| `POST` | `/api/v1/widgets` | `201` | Register a widget |
| `GET` | `/api/v1/widgets` | `200` | This tenant's widgets, paginated |
| `GET` | `/api/v1/widgets/{widget_id}` | `200` | |
| `PATCH` | `/api/v1/widgets/{widget_id}` | `200` | Name, origins, appearance |
| `DELETE` | `/api/v1/widgets/{widget_id}` | `204` | **Revokes**, does not delete |

Ordinary first-party routes using `CurrentUser`, scoped by `owner_id` like
everything else. A widget session cannot reach them.

`public_id` is generated by the server with `secrets.token_urlsafe(24)` and is
not a request field; sending one is a `422`. `DELETE` sets `revoked_at` rather
than deleting the row: a revoked widget stops working immediately and still
answers `404` like an unknown one, while the conversations it produced remain
attributable.

`allowed_origins` are matched exactly on scheme, host and port. No wildcards.

---

## Public widget boundary

The only part of the API an anonymous stranger can reach. It is mounted only
when `AURA_WIDGET_SESSION_SECRET` is configured; without it every route below
answers `404`, which is also what an unknown, revoked or
origin-refused widget gets.

| Method | Path | Auth | Success |
|---|---|---|---|
| `GET` | `/api/v1/widget/{widget_id}/config` | none | `200` |
| `POST` | `/api/v1/widget/{widget_id}/session` | none | `201` |
| `POST` | `/api/v1/widget/{widget_id}/conversations` | session token | `201` |
| `POST` | `/api/v1/widget/{widget_id}/conversations/{conversation_id}/messages` | session token | `201` |
| `PUT` | `/api/v1/widget/{widget_id}/messages/{message_id}/feedback` | session token | `200` / `201` |

The widget id is in the path rather than a body or a header because a CORS
preflight carries no body, and the per-widget origin decision has to be made
from the preflight alone.

`POST .../session` returns `{ "token", "expires_in", "config" }`. The token is
HS256, issued by AUra itself — not Clerk — and carries a capability, not an
identity. `config` is included so the widget does not need a second round
trip.

`POST .../messages` takes the same body as the first-party
`/conversations/{id}/messages`: `question`, optional `language`
(`en`, `hi`, `hi-latn`), optional `client_message_id` for idempotent replay.
It returns the same `MessageTurnRead`. Both routes call one shared service;
there is no second answering path.

`PUT .../feedback` takes the same body as the first-party feedback route, and
screens the comment for credentials before storing it.

Two extra failure modes exist here and nowhere else:

* **`429 rate_limited`**, with `Retry-After`. The message does not say which
  limit was hit.
* **`404`** for a widget id that is unknown, revoked, unconfigured, or whose
  allowlist does not contain the request's `Origin` — all four the same, so a
  prober learns nothing. Preflights always answer `200` for the same reason.

See [widget-security.md](widget-security.md) for the session model and
[widget-integration.md](widget-integration.md) for embedding.

---

## Versioning and the generated specification

`docs/openapi/v1.json` is generated from the application object and checked
for staleness on every test run. Contract tests in `tests/contract/` pin the
route inventory, the public/internal split, the error envelope and the
response field names that integrations bind to.

What counts as a breaking change, and how one would arrive, is in
[api-versioning.md](api-versioning.md).

---

## Not implemented

No conversation *summarisation*. A thread is stored turn by turn; nothing
condenses it and no model reads it back. The title is derived from the first
question by truncation.

Earlier turns are used for **reference resolution only** — working out what
"it" or "iska" refers to — never as evidence. A previous assistant answer is
never cited and never fed to a provider; see `resolved_question` and
`referents` above. Evidence is retrieved fresh for every question.

No hosted LLM provider is configured. `AURA_ANSWER_PROVIDER` defaults to
`disabled`; the `extractive` provider quotes evidence verbatim rather than
composing prose. See [answers.md](answers.md). The workflow layer adds no model
of its own: routing is keyword matching and the calculators are `Decimal`
arithmetic.

AUra's own user-facing text — refusals, abstentions and `limitations` — is
written in the question's language (English, Hindi or Hinglish), from a
hand-written table in `services/answers/messages.py`. Quoted claims always keep
the source's own script and wording: nothing translates, reformats or rounds a
figure. `route_reason` stays English, because it names an internal rule for
logs rather than addressing the user.

**There is no translation provider.** With `answer_provider=extractive`, a
Hindi question over an English corpus returns English claims, and the response
carries an explicit `limitations` entry — in Hindi — saying so. See
[multilingual.md](multilingual.md) §4.

No language other than English, Hindi (Devanagari) and Hinglish (Hindi in
Latin script) is handled. Another Indian script is detected as English and will
abstain rather than guess.
