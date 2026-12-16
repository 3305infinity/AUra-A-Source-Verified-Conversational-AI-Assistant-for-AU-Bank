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

A warning in a startup log is not a control. Each is tested in
`tests/unit/test_config_safety.py`.

---

## 9. Known limitations in Phase 1

Stated so nobody infers more than was built:

1. **No rate limiting.** Phase 0 SEC-16 is **not** addressed. Add per-tenant and
   per-IP limits at the edge before public exposure.
2. **No audit log.** Deletions are logged but there is no immutable,
   queryable audit trail.
3. **Synchronous ingestion.** A large media file occupies a worker for its whole
   duration. The pipeline is queue-shaped, so Phase 2 moves it to a worker.
4. **No soft delete.** Deletion is immediate and irreversible.
5. **No row-level security policies.** Isolation is enforced by repository
   predicates plus composite FKs. RLS would add defence in depth against a
   future raw-SQL path.
6. **Parsers run in-process.** pypdf and Pillow handle attacker-influenced bytes
   in the request worker. Phase 2 should isolate extraction with resource limits.
7. **Local filesystem storage.** No encryption at rest beyond the host's. S3
   with SSE-KMS is a later phase.
8. **No secrets manager integration.** Configuration comes from the environment.
