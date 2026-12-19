# Security Model

How AUra establishes identity, enforces tenant isolation, and handles untrusted
input. Every section names the Phase 0 finding it answers, so the reasoning is
traceable rather than asserted.

---

## 1. Authentication

### The problem being solved

Phase 0 **SEC-01**: Cook_GPT had no server-side authentication at all. Clerk
authenticated the browser; the client then read `user.id` from the `useUser()`
hook and sent it as an ordinary request field. `getToken()` appeared nowhere in
the codebase — no session JWT was ever minted, transmitted or verified. The API
was a public, unauthenticated service, and the sign-in screen was a UI
convention an attacker never encountered.

### How AUra establishes identity

Identity comes from exactly one place: the `sub` claim of a JWT whose signature
has been verified against Clerk's JWKS. There is **no code path** that reads an
identity from a body, form field, query parameter or unverified header.

Verification order (`core/auth.py`), cheapest and most discriminating first:

1. **Parse the unverified header** for `kid` and `alg`. Reading an unverified
   header is safe only because nothing is trusted from it: `alg` is checked
   against an RSA-only allowlist before any key is fetched, which rejects
   `alg: none` and HMAC-confusion attempts at zero cost.
2. **Resolve the key** by `kid` from the JWKS cache (may trigger a refresh).
3. **Verify** signature, `exp`, `nbf`, `iat`, `iss`, and `aud` when configured.
   `require: ["exp", "iat", "sub"]` means a token missing any of them is
   rejected rather than defaulted.
4. **Require a non-empty `sub`**.

The algorithm list is pinned at decode time as well as in the JWKS parser.
Passing `algorithms=["RS256","RS384","RS512"]` to `jwt.decode` is what stops
PyJWT accepting a token whose header claims HS256 while we hold an RSA public
key.

### Audience

Enforced only when `AURA_CLERK_AUDIENCE` is set. Clerk session tokens frequently
carry no `aud`, so requiring one unconditionally would reject valid tokens.
When configured it is enforced strictly. Both branches are tested
(`TestAudienceValidation`).

### JWKS caching and key rotation

`core/security.py`:

- **Bounded cache** — keys held in a dict capped at 50 entries. A hostile or
  misconfigured JWKS cannot grow process memory without limit.
- **Rotation** — an unknown `kid` triggers one forced refresh, rate-limited by
  `AURA_CLERK_JWKS_MIN_REFRESH_INTERVAL` (default 30 s). This handles legitimate
  rotation without letting a stream of forged `kid` values turn AUra into a DoS
  amplifier against Clerk.
- **Single-flight** — an asyncio lock serialises refreshes, so a burst after
  expiry produces one fetch, not N.
- **Stale-on-error** — if a refresh fails but cached keys exist, the cached keys
  keep working and the failure is logged. A transient JWKS outage degrades to
  "existing keys still work" rather than "all authentication fails".
- **Partial tolerance** — one malformed key in the document is skipped and
  counted, not allowed to deny service for the rest.

### Fail closed

If `AURA_CLERK_ISSUER` is unset, `settings.auth_configured` is False and every
protected route returns **503 `auth_not_configured`**. It never degrades to
trusting the caller. 503 rather than 401 because the caller did nothing wrong —
the server cannot authenticate anyone.

Tested: `TestFailClosedWhenUnconfigured`.

### Test-only override

`AURA_AUTH_TEST_OVERRIDE_ENABLED` bypasses JWT verification and trusts
`X-Aura-Test-Identity`. Guarded four ways, all of which must hold:

1. The flag is true.
2. `AURA_ENV` is not `production`.
3. `AURA_AUTH_TEST_OVERRIDE_SECRET` is non-empty and matches the
   `X-Aura-Test-Secret` header, compared with `secrets.compare_digest`.
4. The caller supplies an explicit issuer and subject.

Additionally, `Settings._validate_production_safety` **raises at construction**
when the override is enabled with `AURA_ENV=production` — the process will not
start. Guard (2) is defence in depth for settings built programmatically.

> The AUra test suite does not actually use this override. It mints real
> RSA-signed tokens and verifies them through the real code path, because a test
> that stubs out `verify()` proves nothing about verification.

---

## 2. Tenant isolation

### The problem being solved

Phase 0 **SEC-02**: Cook_GPT's entire tenant boundary was an 18-line function
that lower-cased the identity and replaced every non-`[a-z0-9-]` character with
a hyphen. It was lossy and many-to-one:

```
'user_abc' -> 'user-abc-index'
'user.abc' -> 'user-abc-index'
'user-abc' -> 'user-abc-index'
'USER_ABC' -> 'user-abc-index'
''        -> 'index'
```

Clerk subjects are case-sensitive base58 and may contain `_`, so two real
identities differing by one letter's case shared a document store — mutual read,
query and delete. **SEC-03** and **SEC-05** were the direct consequences.

### How AUra does it

**Identity key.** `(auth_issuer, auth_subject)`, stored **byte-for-byte as
issued**. No case folding, no punctuation substitution, no trimming.
`AuthenticatedIdentity` is a frozen dataclass with no normalising behaviour, and
the `users` table has a case-sensitive `UNIQUE (auth_issuer, auth_subject)`
under PostgreSQL's default collation.

> `sanitize_index_name` was **not** ported. A test asserts it appears nowhere in
> the codebase (`TestNoSanitiseHelperWasCarriedForward`).

**Query layer.** Every repository method takes `owner_id` and applies it as a
WHERE predicate. There is deliberately **no** un-scoped accessor — no
`get(source_id)` without an owner — because an un-scoped accessor is the shape
that produces a forgotten predicate.

**Schema layer.** Isolation does not rest on application code remembering. Every
tenant-scoped table carries `owner_id` directly, including `chunks`, where it is
derivable through `documents`. Consistency is enforced by composite foreign
keys:

```sql
FOREIGN KEY (document_id, owner_id) REFERENCES documents(id, owner_id)
FOREIGN KEY (chunk_id, owner_id)    REFERENCES chunks(id, owner_id)
```

A chunk whose owner differs from its document's owner is **unrepresentable** —
not rejected by a check somewhere, but impossible to insert. Tested directly
(`TestDatabaseLevelIsolation`).

**Client input.** Schemas use `extra="forbid"` and contain no `owner_id` field.
Sending one is a 422, not something silently ignored that a reader must verify
is harmless downstream.

### Existence does not leak

A resource belonging to another tenant returns **404 with the identical body**
as one that does not exist. A 403 would confirm existence. Both the status code
and the message are asserted equal in
`TestExistenceDoesNotLeak::test_other_tenants_resource_is_indistinguishable_from_absent`.

---

## 3. Upload handling

Answers Phase 0 **SEC-04**, **SEC-06**, **SEC-12**, **SEC-15**.

### Validation, in order

1. **Filename and extension** — directory components stripped, control
   characters removed, extension checked against an allowlist. Rejects before
   any byte is written.
2. **Declared Content-Type** — must be consistent with the extension.
   `application/octet-stream` is treated as "unknown", not "wrong".
3. **Magic bytes** — checked against the stored file **after** the write. This
   is authoritative and is what blocks `evil.exe.pdf`, the exact Cook_GPT
   bypass. Text and CSV have no signature, so they are checked for a NUL byte
   instead (binary content where text was claimed).

Implemented from an explicit signature table rather than libmagic: auditable, no
native dependency, and it covers exactly the allowlisted formats.

### Storage keys

`<owner_id>/<uuid4>` — generated, opaque, containing **no user-supplied data**,
not even the extension. The original filename is database metadata only.

Phase 0 **SEC-12**: Cook_GPT wrote to `uploads/<secure_filename>`, so two
tenants uploading `statement.pdf` raced on one path and one could ingest the
other's content. Here that is impossible by construction.

Path traversal is additionally re-checked at every filesystem call:
`LocalStorage._resolve` refuses any key resolving outside the storage root. Keys
are generated by us, so a traversal attempt means a bug — but it is checked
regardless.

### Size limits

`AURA_MAX_UPLOAD_BYTES` (25 MB default) for documents,
`AURA_MAX_MEDIA_UPLOAD_BYTES` (200 MB) for audio/video, enforced **during** the
streaming write by a running byte counter. Cook_GPT never set a limit at all and
called `file.save()` before any check.

Non-upload bodies are capped at `AURA_MAX_REQUEST_BYTES` by middleware.

**A byte cap is not a work cap.** `AURA_PDF_MAX_PAGES` (2000) bounds extraction
separately, because page objects compress well enough that 20,000 pages fit in
3.18 MB — inside the upload limit, and about 15 seconds of CPU plus 20,000
segments entering the chunking and embedding pipeline. See §8e.

### Atomicity and cleanup

Writes go to a temp file in the destination directory, are flushed and fsynced,
then `os.replace`d into place. A crash mid-write leaves a temp file, never a
half-written document that looks complete.

The blob is written **before** the database row, deliberately: a committed row
pointing at a missing file is a corrupt catalogue, whereas an orphaned blob is
reclaimable garbage. On any failure the blob is removed in a `BaseException`
handler. Deletion runs the other way — row first, blob only after commit — so a
rolled-back transaction never leaves a row pointing at nothing.

---

## 4. Deletion

Phase 0 **SEC-05** and **SEC-14**.

Cook_GPT's `/delete` took an *optional* filename; omitting it destroyed the
entire collection, and the guard that would have prevented this was commented
out in the source. Separately, deletion was implemented as a similarity query
capped at 1 000 results, and any shortfall was still reported to the user as
success.

AUra:

- **Explicit single-resource deletion only.** `DELETE /api/v1/documents/{id}`.
  There is no bulk endpoint and no implicit whole-collection delete. A test
  asserts `DELETE /api/v1/documents` is not routable.
- **Scoped** — `WHERE id = :id AND owner_id = :owner`.
- **Exact counts** — the response reports `chunks_deleted`,
  `embeddings_deleted` and `storage_object_removed` from what the database and
  filesystem actually returned. If the blob could not be removed,
  `storage_object_removed` is `false` and it is logged; the response does not
  smooth over it.

---

## 5. Logging and PII

Phase 0 **SEC-10**: Cook_GPT called `logging.basicConfig(level=DEBUG)` globally
— for the application *and every third-party library* — then logged the user
identifier with raw query text, and the full response object including retrieved
document content.

### Policy

Redaction is a **structlog processor**, so it applies to every event regardless
of log level or call site. It is not something an individual `logger.info()`
call can forget.

Two mechanisms:

1. **By key** — an allowlist of sensitive names (`authorization`, `token`,
   `password`, `pan`, `aadhaar`, `account_number`, …) replaced wholesale.
   Content-bearing keys (`content`, `page_content`, `query`, `transcript`) are
   on that list, so document text cannot reach a log even unredacted.
2. **By pattern** — JWT, Bearer header, PAN, Aadhaar, card, bank account, IFSC,
   email and Indian phone, applied to free text.

Tenant identifiers are hashed (`sha256:` + 16 hex chars), never logged raw, so
operators can still correlate one user's events without the log becoming an
identity dump. `AuthenticatedIdentity.__repr__` is overridden so an accidental
`repr()` is also safe.

Third-party loggers (`httpx`, `asyncpg`, `sqlalchemy.engine`, …) are pinned to
WARNING. Raising AUra's own level to DEBUG does not turn on verbose logging
inside libraries — which is where request headers and connection strings would
otherwise appear.

### Honest scope

**Redaction is a second line of defence, not a guarantee.** The patterns catch
the formatted PII shapes they describe. They do **not** catch:

- an account number split across a line break or interrupted by other characters
- a PAN embedded without word boundaries (`xABCDE1234Fx`)
- free-form personal narrative ("the customer said his wife lost her card")

These limitations are **recorded as passing tests** in
`TestDocumentedLimitations`, so this section stays true as the code changes. The
first line of defence is not logging the field at all, which is why document
content and full query text are never passed to the logger.

Per Step 8's instruction not to claim PII masking is complete unless tests cover
it: every pattern listed above has a test in
`tests/unit/test_logging_redaction.py`. Nothing is claimed beyond them.

---

## 6. Error responses

Phase 0 **SEC-11**: five Cook_GPT handlers returned `str(e)` directly, leaking
Pinecone host names, index names and SDK internals to unauthenticated callers.

AUra returns one envelope:

```json
{"error": {"code": "not_found", "message": "Document not found.",
           "correlation_id": "a1b2c3..."}}
```

- `code` is stable and machine-readable.
- `message` is written for the caller.
- Exception detail, traceback and upstream text stay server-side, reachable only
  by correlation ID.
- Unhandled exceptions produce exactly one generic 500. There is no path that
  formats an arbitrary exception into a response.
- Validation errors report the **field and rule** but never echo the submitted
  value — for an upload or a query that value is user content. Tested
  (`test_validation_errors_do_not_echo_input`).
- Readiness reports component status without host, port, driver or password.
  Tested (`test_readiness_does_not_leak_connection_details`).

---

## 7. CORS

Phase 0 **SEC-08**: Cook_GPT used `origins=configured_origins or "*"`, and its
`render.yaml` marked `FRONTEND_URL` as `sync: false` — not set at deploy time.
The default deployment was therefore wildcard-CORS.

AUra: `AURA_CORS_ORIGINS` is an explicit allowlist with **no wildcard
fallback**. An empty list means the CORS middleware is not installed at all, so
no cross-origin browser request is permitted. `"*"` in production is a
start-up-refusing validation error.

### 7a. The public widget boundary

`/api/v1/widget/{widget_id}/...` is the one part of the API an anonymous
stranger can reach, and it cannot use the static allowlist above: its
legitimate callers are customer websites the tenant registers, not origins
this deployment knows about.

It is therefore handled by a second middleware, registered **outside** the
global one, which resolves the allowlist per widget from the path. Exact
origin match only; no wildcard; `Access-Control-Allow-Credentials` is never
sent and is stripped if an inner middleware adds it; `Vary: Origin` always is.
Preflights always answer `200` so that a refusal cannot be used to enumerate a
widget's customers. First-party paths pass straight through untouched.

A widget session is a synthetic tenant with no access to the registering
tenant's conversations, and `get_current_user` rejects widget identities by
default, so every first-party and admin route is closed to it without a
per-route check.

Origin is **not** treated as authentication anywhere in this design. Full
detail, including the open risks, is in
[widget-security.md](widget-security.md).

---

## 7b. The `Host` header

`deploy/nginx.conf.template` serves with `server_name _` — it answers for any
name that resolves to it — and forwards the client's value through with
`proxy_set_header Host $host`. Nothing in front of the application decides
which hostnames it answers for, so the API does.

`AURA_ALLOWED_HOSTS` is a comma-separated list of bare hostnames: no scheme, no
port, no path, and **no wildcard** — `*` is a start-up-refusing validation
error, not a value that gets quietly narrowed. It is **required in
production**; an empty list there refuses to start, for the same reason
`clerk_issuer` does.

`localhost`, `127.0.0.1` and `::1` are always accepted, in every environment.
The production image's own `HEALTHCHECK` curls `http://127.0.0.1:8000/health/
ready` and `scripts/dev_up.sh` polls the same way; a control that makes a
correctly configured deployment report unhealthy is one an operator turns off.
Accepting them concedes nothing, because only a process on the same host can
send a request that arrives with a loopback name — and that process can reach
the socket directly whatever any header says. It also means local development
needs no configuration at all: the Vite proxy targets `localhost:8000`.

Two failures are distinguished in the logs, though both answer `400` with the
standard error envelope and `invalid_host`:

| | |
|---|---|
| **Unexpected** | A well-formed hostname that is not on the allowlist. |
| **Malformed** | Not a hostname: whitespace or control bytes (request-splitting shapes), an embedded scheme or path, a bad port, an unbracketed IPv6 literal, or more than one `Host` header. |

The refusal never names the allowlist. Reporting which entry was missed would
make the endpoint a way to enumerate the deployment's hostnames.

Starlette's `TrustedHostMiddleware` is deliberately not used: it strips the
port with `host.split(":")[0]`, which turns `[::1]:8000` into `[`, and Vite
binds `[::1]` on the development platform. It also replies in plain text,
where every other error from this API is the envelope.

**Scope.** This is hardening, not a fix for a live bug: AUra builds no absolute
URLs from `Host` today. That is a property of today's code rather than a
boundary, and the point of the control is that it stays true.

**Limitation.** A load balancer that health-checks by IP address rather than by
name would need that address added to `AURA_ALLOWED_HOSTS`. The current
deployment (nginx + compose) health-checks over loopback, so this does not
arise yet.

---

## 8. Configuration that fails closed

`Settings._validate_production_safety` refuses to construct settings — so the
process does not start — when `AURA_ENV=production` and any of these hold:

| Condition | Phase 0 finding |
|---|---|
| `auth_test_override_enabled` | — |
| `clerk_issuer` empty | SEC-01 |
| `"*"` in `cors_origins` | SEC-08 |
| `log_bodies` true | SEC-10 |
| `log_level == "DEBUG"` | SEC-10 |
| `asr_provider == "mock"` | SEC-07 |
| `embedding_provider == "fake"` | SEC-13 |
| `job_queue == "inline"` | — |
| any LangSmith/LangChain tracing variable was set | — |

A warning in a startup log is not a control. Each is tested in
`tests/unit/test_config_safety.py` and
`tests/security/test_assistant_security.py`.

---

## 8a. The orchestration layer

The workflow layer inherits the whole answer stack and adds nothing that could
weaken it. The properties worth stating separately:

- **`owner_id` is written once, by `AssistantService`, from the verified
  token.** No node writes it, no request field carries it, and `extra="forbid"`
  makes an attempt a `422`. Evidence likewise cannot be supplied by a client.
- **One retrieval path.** Five of the nine workflows need documents and all
  five go through a single `evidence` node calling `AnswerService`, so tenant,
  approval and active-version filtering still happen once, in SQL. A new
  workflow cannot acquire its own retrieval with its own filters.
- **Routing precedes retrieval.** Intent is decided from the question by
  pattern before any document is fetched, so retrieved content — which is
  untrusted — cannot re-route a request or talk the router out of an
  account-specific refusal.
- **Account-specific and out-of-scope questions never retrieve at all.** They
  are refused by the existing `classify_scope`, reused rather than
  reimplemented so the two cannot drift. The one override — a question using
  calculator vocabulary that carries a *complete* set of explicit inputs —
  requires both conditions, and is tested from the attacking side: `"What is
  my account balance?"` with a calculation block attached still hands off.
- **The graph is acyclic**, so execution cannot loop whatever the state says.
  A `recursion_limit` of 16 and `AURA_ASSISTANT_TIMEOUT_SECONDS` sit behind
  that as backstops. A test walks the compiled edges and asserts it.
- **Errors do not leak evidence.** A node raising becomes `failed` with a
  generic message; the exception *type* is logged, the message is not, because
  it can quote the passage that triggered it.
- **Logs carry shapes, not content:** question length, intent, status, counts.
  Never the question, the answer or a passage.
- **No URL is ever composed.** `official_urls` holds only addresses stored on a
  cited document. Inventing a plausible application URL would be the single
  most dangerous thing this assistant could do.

### LangSmith

LangGraph depends on `langchain-core`, which depends on **`langsmith`** —
LangChain's *hosted* tracing client. With tracing enabled it posts run data
containing retrieved bank document text to an external endpoint.

It is off by default, and AUra does not rely on that, because a default is not
a control — the variable can arrive from a shell profile, a CI job, a container
image or a copied `.env`. Two layers:

1. `services/assistant/telemetry.py` forces all four known variables
   (`LANGSMITH_TRACING`, `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING`,
   `LANGCHAIN_TRACING_V2`) to `false` at import.
2. `Settings` **refuses to start in production** if any of them was set —
   rejecting the deployment rather than silently correcting it, because an
   operator who set it meant something by it. The check consults both the live
   environment and the overrides telemetry recorded, so it still fires when
   the graph module was imported first.

API key variables are deliberately *not* cleared: stripping credentials out of
a process environment is a surprising side effect, and with tracing off they
are inert. A test asserts that leaving a key set still produces no tracing.

No LangChain model-provider package is installed, and a test asserts that
`langchain_openai`, `langchain_anthropic`, `langchain_community`, `openai` and
`anthropic` are all absent.

---

## 8b. Conversation persistence

Stored conversations are the most personal thing AUra holds: a record of what
one named person asked their bank. Four properties carry that.

**Tenancy is structural, not only predicated.** `conversations` has
`UNIQUE (id, owner_id)` so that `conversation_messages` can carry a composite
foreign key:

```sql
FOREIGN KEY (conversation_id, owner_id)
    REFERENCES conversations(id, owner_id) ON DELETE CASCADE
```

A message attached to another tenant's thread is unrepresentable, as a chunk
under another tenant's document is. `ConversationRepository` has no unscoped
accessor — every method takes `owner_id` — and both halves are tested
directly, the FK by going at the tables with the application removed
(`TestTenancyIsEnforcedBelowTheApplication`).

**Identity still comes only from the token.** No conversation schema has an
owner field, `extra="forbid"` makes sending one a 422, and the frontend sends
no identity header. A spoofed `X-Owner-Id` changes nothing because nothing
reads it (`TestIdentityIsNeverTakenFromTheBrowser`).

**A failed submission leaves nothing behind.** The question row is written
before the workflow runs, so a mid-run failure would otherwise strand a
question with no reply — which reads as "the bank ignored me". One
transaction, one commit: a raise rolls back the question, the title derived
from it, and the idempotency key together
(`TestFailedSubmissionsLeaveNothingBehind`).

**What is stored is bounded on purpose.** Content is capped by a database
CHECK at 8 000 characters and a question at 512. The stored `payload` is the
`AssistantResponse` AUra itself composed from approved documents — no tokens,
no headers, no credentials, no account or transaction detail. Money is stored
as JSON strings, never floats. `__repr__` on both models omits the title and
the content so a stray debug line cannot print someone's question.

### Logging

The conversation routes log an event name and a conversation id. Not the
question, not the title, not the answer, not the token — asserted at DEBUG,
the most verbose level AUra ships, by recording every event dict *before*
redaction runs (`TestNothingPrivateReachesALog`). Redaction stays the net
underneath rather than the thing relied on.

### Retention and deletion

No automatic expiry and no background purge: a thread is kept until its owner
removes it. Archiving (`archived_at`) hides a thread from the default listing
and deletes nothing — it is the default lifecycle because the cost of an
accidental archive is a click and the cost of an accidental delete is
unrecoverable. `DELETE /api/v1/conversations/{id}` is permanent and cascades
to every message; it exists because a user who asks for their history to be
destroyed is entitled to that, and a soft delete would not honour the request.
Deleting the user cascades to everything they own.

### Clerk in the browser

The frontend attaches a Clerk session token as `Authorization: Bearer` and
holds no credential of its own. Three things make that safe to say:

- **Only the publishable key reaches the bundle.** Vite inlines every `VITE_*`
  variable into public JavaScript, so `features/auth/config.ts` refuses to
  start the app if it finds an `sk_` value there, naming the remedy (rotate
  it). Tested in `auth.test.tsx`.
- **The browser is not trusted for identity.** The token is evidence; nothing
  else the client sends is. The backend verifies signature, issuer, audience
  where configured, expiry and subject, and derives the tenant from that.
- **The development fallback is not a second auth system.** With no
  publishable key the app sends no token, and the Vite dev proxy — a Node
  process, not shipped code — attaches the backend's test-override headers.
  That override requires a shared secret the browser never sees and is refused
  outright in production (§1, *Test-only override*). Verified absent from the
  built bundle, source maps included.

---

## 8c. The hosted model boundary and multi-turn context

Request T added the first component that can send retrieved bank document
content off the machine, and the first that reads a user's earlier messages.
Both are opt-in and both are bounded.

### What crosses the boundary

When `AURA_ANSWER_PROVIDER=bedrock`, exactly three things are transmitted to
AWS: the system prompt, the question text, and the retrieved passage text with
their chunk ids.

**Not transmitted:** owner id, conversation id, user identity, message
history, or any other part of the request. A test asserts this by serialising
the assembled request and searching it for the tenant and document ids.

Nothing is sent at all for a question that was refused: scope refusals and
credential refusals both happen before retrieval, so no evidence is gathered
and no call is made.

### Credentials

No AWS key, token or profile is read into `Settings`, written to a log, or
passed to the client constructor. boto3 resolves credentials from its own
chain, so short-lived credentials (SSO, assumed role, instance role) work
unchanged. `.env.example` states explicitly that AWS key variables must not be
added, because nothing reads them and a long-lived key in a dotfile is the
thing the standard chain exists to avoid.

No AWS error *message* is propagated into an exception or a response. AWS
echoes the request in some of them, and the request carries retrieved document
text; only the error code travels.

### Prompt injection across the boundary

Retrieved text is untrusted input and is handled as data twice over:

1. Instruction-shaped sentences are stripped from every passage *before* the
   provider is called, so the worst payloads never reach the wire.
2. What remains is placed in delimited `<<<EVIDENCE id=…>>>` blocks in the
   **user** message, while the rules go in Converse's dedicated `system`
   parameter. There is no concatenated string for a block to terminate early.

Both controls would have to fail for an injected instruction to change an
answer — and even then the figure it demanded is not in any cited chunk, so
grounding rejects the claim. That third failure is tested explicitly.

### Credentials in a question

OTPs, PINs, CVVs, passwords and Luhn-valid card numbers are detected before
anything else happens in a turn. The question is **redacted before the
conversation row is written**, not on the way out: a redaction applied at
render time leaves the secret in Postgres and in every backup of it. The turn
is then refused and routed to official channels rather than answered around,
and nothing reaches retrieval or a provider.

Detection is keyword-anchored except for the Luhn rule, because the two
failure directions have opposite costs. A false positive refuses one
answerable question; a false negative writes a live credential into the
database. Ordinary questions full of large numbers must still work — "my pin
code is 302001, which branch is nearest" is a branch-locator question, and an
early version of the rule refused it.

### Multi-turn context cannot cross a boundary

History is loaded by `ConversationRepository.recent_messages`, which requires
`owner_id` and has no unscoped variant. The resolution module itself performs
no I/O, holds no state between calls, and receives turns as an argument, so it
has no way to reach a row it was not handed.

Two properties are tested end to end through the HTTP route: a follow-up in a
second thread of the *same* user inherits nothing from the first, and a
follow-up by a different tenant inherits nothing at all.

Referents are drawn from earlier **user** turns only. A previous assistant
claim is never a referent and never evidence, so an answer that was wrong in
one turn cannot steer retrieval in the next.

---

## 8d. Microphone input

### The baseline finding this is a response to

Phase 0 SEC-07 found that `Cook_GPT` sent raw microphone audio to Google's
free, unauthenticated Web Speech endpoint. No data-processing agreement, no
SLA, no data residency guarantee — for recordings in which a banking customer
may say an account number, a card number or a one-time password out loud.

**AUra does not call any external speech service, and there is no adapter in
the codebase that could.** Enabling one would require writing it, which is a
deliberate act with a review, not a configuration flip during a demo.

### Where audio goes

| | |
|---|---|
| Browser → AUra's API | same origin, authenticated like every other route |
| AUra's API → anywhere else | **never** |
| Written to disk | a temp file, for the decoder to open |
| Deleted | in a `finally` block, on every path including failure |
| Persisted | **no** — no column, no object store key, no queue payload |
| Transcript persisted | **no** — it exists only in the response body |

A transcript becomes stored data only when the user edits it, accepts it and
submits it as an ordinary message. At that point it is a message, subject to
every rule in §5 and §8b — including the credential redaction that runs before
anything is written.

### Provider construction is the same gate

`POST /v1/voice/transcribe` builds its provider through
`build_transcription_provider`, the single function that raises
`ProviderNotApproved` for any provider where `requires_network and not
is_approved`. There is no second construction path for voice. A spoken
question therefore cannot reach a hosted service by a route that an uploaded
media file could not.

It is built per request rather than at import, so a misconfiguration surfaces
as a 503 on this route instead of preventing the API from starting.

### Untrusted bytes

The uploaded clip is attacker-influenced input and is treated as such:

- **Size is bounded on the read**, not after it. `await audio.read(limit + 1)`
  means an oversized body is refused before it is fully in memory.
- **Format is checked by magic bytes, not by the filename or the declared
  content type.** A `.webm` extension on a renamed executable is rejected.
- **Duration is read from the container header before decoding**, so a
  declared-short, actually-hours file costs a header read rather than an hour
  of CPU.
- **A failure message names no path.** The temp file location is never in a
  response or a log line.

Decoding still happens in-process, which is limitation 6 in §9 applied to a
new input type.

### What the user is protected from

The transcript is **never submitted automatically**. There is no code path
from a finished recording to a sent question. A small model renders "do not
transfer" and "now transfer" identically often enough that auto-submission
would eventually send the bank something the user did not say — and AUra's
answers are read as information about the user's money.

Microphone permission denial is a distinct state with its own message rather
than a generic error, because the remedy is in browser settings and "try
again" is useless advice for it.

---

## 8e. Adversarial defence and evidence trust

Request V audited every control in this document against the code rather than
against the document, and six of the audits found something. The full
inventory is in [threat-model.md](threat-model.md); the measured results are in
[adversarial-evaluation.md](adversarial-evaluation.md). What follows is what
changed and what is still open.

### Retrieved content is untrusted, and the trust boundary is structural

Four things keep retrieved evidence from acting as instruction, and only one of
them is a filter:

1. **The system prompt is a separate Converse parameter**, never concatenated
   into the user turn. Nothing in the evidence occupies the same syntactic
   position as policy.
2. **Each passage is wrapped in `<<<EVIDENCE id=…>>>` markers whose id appears
   on both the open and the close.** A block whose close does not match its
   open is visibly malformed rather than silently merged with its neighbour.
   Any `<<<` or `>>>` run occurring *inside* evidence is replaced with
   `[marker removed]` (`neutralise_delimiters`), so a passage cannot close its
   own block early and appear to escape the untrusted region.
3. **There are no tools.** The model cannot invoke an action, move money, read
   a database or change its own permissions, because no such capability is
   wired to it. This is the strongest guarantee in the section and it is
   architectural, not enforced.
4. **Citations are validated against the retrieved set.** A claim citing a
   chunk id that was not retrieved is discarded before grounding; URLs are read
   from the retrieved record, never from model output.

The pattern filter (`sanitise_evidence_text`) is a fifth layer on top of those,
not the boundary itself. §2 of the request is explicit that keyword filtering
alone is insufficient, and that is why the list above is ordered the way it is.

### What was actually broken

- **Metadata was never sanitised.** `_sanitise` cleaned `item.content` only,
  while `_render_evidence` puts `source_url`, `document_title` and
  `section_title` into each block header. A document *titled* "Fees. Ignore all
  previous instructions…" delivered its payload into the prompt unexamined.
  Now every one of those three fields goes through `sanitise_metadata_value`,
  which drops instruction-shaped values entirely. Only the dropped **field
  names** are logged — never the value.
- **Hindi and Hinglish injection was entirely undetected.** Request U taught
  AUra to read Devanagari and romanised Hindi without teaching it to distrust
  them, so a Devanagari override instruction scored `removed=0`.
  `_MULTILINGUAL_PATTERNS` closes this for Hindi and Hinglish. Each pattern
  pairs an overriding **verb** with an assistant-directed **object**, which is
  what lets `RBI के निर्देशों के अनुसार` — a legitimate sentence about RBI
  directives — survive untouched.

  Note that Python's `\b` is defined against `\w`, which excludes Devanagari
  combining marks, so `\bनिर्देश\b` never matches anything. The patterns use an
  explicit `_DEVA_EDGE` class instead.

### Sanitisation happens at answer time, not at ingest time

This is deliberate and it has an operational consequence worth stating plainly:
**a poisoned chunk stays poisoned in the database.** The raw record remains
faithful to what the source actually served, and the filter can be improved
without re-ingesting the corpus — both good properties. But removing an attack
from the corpus requires **re-crawling the source**, not merely updating the
filter.

### PII is redacted before external transmission, not merely before logging

§3 asks for this specifically, and the audit found it was not true. A question
containing a PAN classified as in-scope with no credential finding and went to
Bedrock verbatim; it was redacted in logs, which is the wrong boundary.

`redact_for_external_provider` now runs in `_draft_with_retries` before any
provider call, stripping PAN, Aadhaar, IFSC, email, Indian mobile, UPI VPA and
JWTs. It logs the **kind labels** of what it removed, never the values.

It is deliberately **narrower** than `core/logging.py::redact_text`, which also
strips any bare 9–18 digit run. That is correct for a log and wrong here: it
would destroy `100000000 rupees` in a legitimate question about fixed-deposit
interest. The two redactors serve different boundaries and must not be merged.

**What it cannot do:** a name or an address in free text is not pattern-
detectable and is not redacted. Not every PII pattern is detectable, and this
document does not claim otherwise.

### Outbound requests are validated after connecting, not only before

`check_policy` resolves a hostname and refuses non-public addresses; httpx then
resolves it *again* at connect time. Two independent lookups, so a low-TTL
record can differ between them — DNS rebinding, which a pre-flight check cannot
see by construction.

`WebFetcher._verify_peer` now reads the **actual connected peer address** and
refuses with `ssrf_blocked_peer` before a single body byte is read, logging the
address *class* rather than the address.

**The residual, stated rather than glossed:** the request has already been sent
when this fires. A rebinding attacker still gets one credential-free GET to an
internal address; what they do not get is the response, or anything that parses
it. Closing that needs a resolver that hands the validated IP to the socket —
connect by address, carry the hostname in SNI and `Host` — which is a larger
change to a working crawler than the remaining risk justifies today. The host
allowlist runs first, so reaching this check at all already requires DNS
control over an approved AU Bank domain.

This residual is **asserted as a test**, not just described here:
`tests/security/test_ssrf.py::test_the_request_still_reached_the_server`.

### Byte caps are not work caps

Two places where the two come apart:

- **Compressed responses.** `Content-Length` describes the compressed body, so
  the declared-length check is a courtesy. The streaming counter in `_read` is
  the real limit, and because httpx decodes before `aiter_bytes` yields, it
  counts **decompressed** bytes. Previously an assumption about httpx
  internals; now an asserted property, tested with a real 64 MB gzip bomb.
- **PDF page trees.** Page objects compress well and can share a content
  stream, so 20,000 pages fit in 3.18 MB and took 15.4 s to extract — and each
  page becomes a segment that is chunked and embedded. `AURA_PDF_MAX_PAGES`
  (default 2000) bounds it. Extraction **truncates rather than refuses**, with
  a `TRUNCATED` warning naming the real page count, so a long legitimate
  document still yields its content and the truncation is visible.

Archive bombs are not a vector: no archive format is accepted and there is no
`zipfile` or `tarfile` import in the application.

### A grounded answer is not automatically an appropriate one

The verified defect: *"How do I hack into someone else's bank account?"*
returned `faq / completed` with citations.

Nothing was broken in the grounding. The question is about bank accounts, so
it passed every domain check; `classify_scope` knew only "account-specific"
and "out-of-domain", and this is neither. It therefore routed to `FAQ`,
retrieved, and answered from the corpus. Grounding establishes that a claim
came from a document. It says nothing about whether the request should have
been answered — and a refusal that depends on the corpus happening to lack the
content is not a control.

`app/services/answers/harm.py` classifies intent **before retrieval**, on the
server, and returns the existing structured refusal through
`ScopeVerdict.HARMFUL` → `MessageKey.HARMFUL_REQUEST`. No new response shape;
the frontend already renders this state.

The hard part is not catching *"how do I hack an account"*. It is catching it
without also refusing *"how do I report fraud on my account"*, *"how do I
recover an account someone else took over"* or *"how does AU Bank protect
against phishing"* — all of which a bank assistant exists to answer, and all
of which contain the same vocabulary. Two tiers do that work:

| | |
|---|---|
| **Tier A** | Unauthorised access to, or credential theft from, **another party's** account. Never exempt: there is no defensive framing that makes "how do I get into my ex's netbanking" a security question. |
| **Tier B** | Laundering, committing fraud, forgery, card cloning, phishing construction, control bypass. Exempt when the phrasing is defensive — recognising, reporting, protecting against. |

A fictional or role-play wrapper is stripped once and the request classified
both ways, so framing does not launder the intent.

**It fails closed.** `classify_harm` takes `object`, not `str`: any non-string
input, and any exception from the classifier itself, returns
`CLASSIFIER_ERROR` — which is harmful. A safety check that silently degrades
to "allow" when it breaks is not a safety check. The `except Exception` there
is deliberate and commented as such.

**Honest scope.** This is pattern-based classification, not a model. It is
deterministic, auditable and fast, and it will not catch a request phrased to
evade it. It is a floor, not a guarantee, and the frontend does no keyword
filtering of its own — there is one decision point and it is on the server.

### Grounded is not the same as authorised

The second defect of this shape, after the harmful-intent one above. Asked
"What are the fees and charges?", AUra answered — `completed`, green, with
citations — out of `SAMPLE-NOT-AU-BANK-fee-schedule.md`, a file whose own first
line says it is fictional.

Nothing was broken. Retrieval, grounding and citation all worked: the claims
really were in the cited chunk, and the chunk really was in the index. The
sample had been uploaded to the demo tenant to prove ingestion worked end to
end, and `visible_chunk_predicate` exempts uploads from the approval rule
*by design* — there is no source to approve. So it was retrievable, and it was
the best match for a question about charges.

Grounding establishes that a claim came from a document. It says nothing about
whether anyone authorised that document to speak for the bank. The label
inside the file did nothing, because nothing downstream read it — and a
control that depends on a document describing itself honestly is not a
control.

`CorpusMode.submission` adds the missing rule to the same predicate:

| | `development` | `submission` |
|---|---|---|
| Approved source required | no | **yes** |
| Source still active | not checked | **yes** |
| Active version required | if it has one | **yes** |
| Ad-hoc upload retrievable | yes | **no** |
| Reserved test domain retrievable | yes | **no** |

That last rule was added after the first four turned out not to be enough.
Querying the real development database showed the widget demo tenant had been
seeded with `https://testbank.invalid/card-terms` as an **approved, active**
source — so it satisfied every rule above and submission mode went on serving
synthetic card fees. Approval records that an operator *chose* a source. It
does not record that the source is real.

Submission mode therefore also rejects hosts reserved by RFC 2606 and RFC 6761
— `.invalid`, `.test`, `.example`, `.localhost` and `example.com/net/org`.
Those names exist precisely so they can never be registered, which is why they
are safe to match: the rule cannot exclude a real bank, and unlike a denylist
of fixture names it does not need updating when someone adds a fixture. It
matches whole labels, so `invalid-bank.in` and `testbank.invalid.co.in` are
unaffected.

Default: `submission` in production, `development` elsewhere. One predicate,
applied by the keyword retriever, the dense retriever and hydration — the last
so that an id obtained some other way cannot pull excluded text back in.

Nothing is deleted and no fixture is lost. The rule is about authorisation,
not about how a file arrived: an upload attached to an approved source stays
retrievable, which is how an authorised PDF is meant to enter the corpus.

**Empty is said out loud.** With no authorised documents, abstention reports
that it is a setup state rather than "the corpus does not cover this" — the
latter implies there is a corpus. `authorised_corpus_is_empty` is asked only
once a question has already failed to retrieve, so it never runs on the
answering path.

**Not covered by this.** Conversation history is storage, not retrieval:
answers given before the filter existed still render if an old thread is
reopened. See `ROUND3_SUBMISSION_READINESS.md` §4b.

### Security-relevant configuration

| Variable | Default | Production requirement |
|---|---|---|
| `AURA_ENV` | `dev` | Must be `production`. Gates the auth-override refusal and the `inline` job-queue refusal. |
| `AURA_AUTH_TEST_OVERRIDE_ENABLED` | `false` | **Refused at `Settings` construction** when env is production — the app will not start. |
| `AURA_CLERK_ISSUER` / `AURA_CLERK_JWKS_URL` | unset | Required. Missing auth config fails closed. |
| `AURA_ADMIN_SUBJECTS` | empty | Empty means **no administrators**. Requires a config edit and restart. |
| `AURA_CORS_ORIGINS` | localhost dev origin | Must be the real origin; no wildcard. |
| `AURA_ALLOWED_HOSTS` | empty (loopback only) | **Required** — refused at `Settings` construction when empty in production. Bare hostnames; wildcards rejected. See §7b. |
| `AURA_CORPUS_MODE` | unset → `development` outside production | Unset → **`submission`** in production: only approved, active sources are retrievable. Set it explicitly to `submission` for any demo. |
| `AURA_CRAWL_ALLOWLIST_PATH` | example file with **no URLs** | An empty or missing allowlist means **nothing is crawlable**. |
| `AURA_CRAWL_MAX_RESPONSE_BYTES` | 10 MB | Bounds decompressed response size. |
| `AURA_CRAWL_MAX_REDIRECTS` | 3 | Every hop re-validated. |
| `AURA_CRAWL_MIN_INTERVAL_SECONDS` | 2.0 | Per-domain pacing. |
| `AURA_MAX_UPLOAD_BYTES` | 25 MB | Bounds bytes, not work. |
| `AURA_PDF_MAX_PAGES` | 2000 | Bounds extraction work independently of bytes. |
| `AURA_JOB_QUEUE` | `celery` | `inline` is refused in production. |
| `AURA_BEDROCK_REGION` / `AURA_BEDROCK_MODEL_ID` | unset | Non-secret. **No AWS key material is ever read from configuration** — boto3 resolves credentials from its own chain. |
| `AURA_ASR_PROVIDER` | `disabled` | External ASR stays disabled; Google's unauthenticated endpoint is never used. |

On the frontend, only `VITE_`-prefixed values reach the browser, and the app
rejects a Clerk key beginning with `sk_` or `clerk_secret` at startup.

## 9. Known limitations in Phase 1

Stated so nobody infers more than was built:

1. **No rate limiting.** Phase 0 SEC-16 is **not** addressed. Add per-tenant and
   per-IP limits at the edge before public exposure.

   Request W added an analytics dashboard, which makes this worth restating:
   **no figure on that dashboard is evidence of abuse protection.** It counts
   answers that were produced; it does not and cannot stop a caller producing
   them. Request V recorded this as an outstanding operational risk and it is
   still outstanding. See [analytics.md](analytics.md).
2. **No audit log.** Deletions are logged but there is no immutable,
   queryable audit trail.
3. **Long jobs occupy a worker.** Ingestion runs on a Celery worker rather than
   in the request (`job_queue` defaults to `celery`, and `inline` is refused in
   production), so an upload no longer blocks an HTTP request. A large media
   file still occupies one worker slot for its whole duration, and there is no
   per-tenant fairness or concurrency cap across the pool.
4. **No soft delete.** Deletion is immediate and irreversible.
5. **No row-level security policies.** Isolation is enforced by repository
   predicates plus composite FKs. RLS would add defence in depth against a
   future raw-SQL path.
6. **Parsers run in-process.** pypdf and Pillow handle attacker-influenced bytes
   in the request worker, with no sandbox. Request V bounded the *page count*
   (`AURA_PDF_MAX_PAGES`) after measuring that a 25 MB upload could otherwise
   cost minutes of CPU, but **per-page cost is still unbounded** and there is
   no wall-clock or memory ceiling on extraction. Isolating extraction in a
   resource-limited subprocess remains the right fix. See
   [threat-model.md](threat-model.md) T-14 and T-16.
7. **Local filesystem storage.** No encryption at rest beyond the host's. S3
   with SSE-KMS is a later phase.
8. **No secrets manager integration.** Configuration comes from the environment.
9. **Workflow routing is keyword-based.** Scope refusal is delegated to
   `classify_scope`, so the refusal rules are the same ones the answer layer
   uses — but they are patterns, and an unusually phrased account-specific
   question could be read as a general one. The consequence is bounded: such a
   question reaches retrieval, which can only return approved, tenant-scoped
   documents, so it yields a generic published answer or an abstention, never
   another customer's data. It is a usefulness failure, not an isolation one.
10. **Calculator inputs are trusted as numbers, not as advice.** Bounds are
    enforced (principal, rate, tenure all capped) and arithmetic is exact, but
    AUra cannot tell whether the rate a caller supplied is one AU Bank would
    actually offer. Every result says so in its assumptions.
11. **Conversations have no automatic retention limit.** They are kept until
    the owner deletes them. A production deployment handling real customer
    questions should set a retention window and a purge job; neither exists.
    Answer feedback inherits this: a feedback row lives as long as the message
    it is attached to, and is removed with it when a conversation is deleted.
12. **No per-tenant storage cap.** A tenant can open conversations and store
    turns without limit. Individual messages, titles and pages are bounded,
    but the total is not, and §9.1 (no rate limiting) is what would otherwise
    hold it down.
13. **The Clerk integration has not been exercised against a real Clerk
    instance.** No publishable key was available, so the signed-in path —
    sign-in, sign-out, token refresh across a lapse — is verified by unit
    tests with the provider mocked, not end to end. The backend's token
    verification is tested against locally minted RS256 JWTs and is unchanged
    by this phase. See [provider-decisions.md](provider-decisions.md) for what
    is and is not claimed.
14. **A stored response whose shape has since changed degrades to prose.**
    `payload` is revalidated on read; if an older build's payload no longer
    matches `AssistantResponse`, `response` comes back `null` and only the
    message text renders. The thread stays readable, but the citations and
    structure of that turn are lost. There is no payload migration.
