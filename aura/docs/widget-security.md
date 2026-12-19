# Widget security

The public widget boundary is the only part of AUra that an anonymous stranger
can reach. This document describes how it is protected, what has been tested
and how, and what remains an open risk.

It is written to be checkable. Every claim either names the test that proves
it or is marked as untested.

---

## The shape of the problem

Everything else in AUra is behind Clerk. A request arrives with a verified
`(issuer, subject)` pair, every row is scoped by `owner_id`, and that one
predicate is the whole tenancy model.

A widget has none of that. It runs on a website AUra does not control, with no
signed-in user, with its identifier visible in the page source. The design
question is therefore not "how do we authenticate this person" — there is no
person — but "how little authority can this request be given".

The answer used here: **a widget session is a brand-new empty tenant**.

---

## The session model

### 1. Registration

A tenant creates a widget through `POST /api/v1/widgets` using their ordinary
Clerk identity. The server generates the public id with
`secrets.token_urlsafe(24)`. The caller cannot choose it — `public_id` is not
a field on the create schema, and `extra="forbid"` makes an attempt a `422`,
not a silently ignored key.

### 2. Handshake

`POST /api/v1/widget/{widget_id}/session` returns a short-lived token. The
widget id is in the **path**, not the body, because a CORS preflight carries
no body and the per-widget origin decision has to be made from the preflight
alone.

Checks, in order: the boundary is configured; the widget id exists and is not
revoked; the `Origin` is on the widget's allowlist; the per-widget and
per-client rate limits allow it.

### 3. The token

HS256, signed by this server with `AURA_WIDGET_SESSION_SECRET`. Claims:
`iss` (`aura:widget`), `sub` (a random session id), `wid` (the widget's public
id), `scp` (scopes — `ask`, `feedback`), `iat`, `exp`, `jti`.

It is a capability, not an identity. It proves the bearer completed a
handshake against a live widget from an allowed origin, within the TTL. It
proves nothing about who they are.

Verification pins the algorithm list, so an `alg: none` token is rejected
rather than accepted as unsigned — asserted in
`tests/security/test_widget_security.py::TestTokens`, along with an expired
token, a token signed with the wrong key, and a Clerk token offered at the
widget boundary.

### 4. The synthetic tenant

Each session gets its own `User` row with issuer `aura:widget-session` and
subject `{widget_id}:{session_id}`.

This is the part that does the work. Every existing `owner_id` predicate in
the codebase — written long before the widget existed — now isolates widget
sessions too, with no new mechanism to get wrong. A widget session's
conversations belong to the synthetic user; the tenant's real conversations do
not.

### 5. Reading the tenant's corpus, deliberately

One thing does cross: retrieval. A widget searches the **registering tenant's**
documents, because otherwise it would have nothing to answer from. This is the
one intentional asymmetry and it is implemented as an explicit parameter
(`corpus_owner_id`) on the shared turn service rather than as an implicit
behaviour.

> **Registering a widget publishes that tenant's indexed corpus.** Anyone who
> can load the page can ask questions against it. This is in
> `docs/widget-integration.md` too, because it is the sort of thing that has
> to be said where people will read it.

Writes stay scoped to the synthetic user. Reads of documents are scoped to the
owner. There is no path by which a widget session reads the owner's
conversations, feedback, analytics or document contents directly — only
retrieved passages, which is what the product is.

---

## Default-deny against the first-party API

`get_current_user` calls `reject_widget_identity` before anything else. Any
identity whose issuer is `aura:widget-session` is refused.

This is deliberately placed in the shared dependency rather than on each
route. An admin endpoint added next year will use `CurrentUser` like every
other route, and will therefore be closed to widget sessions without anyone
remembering to think about it.

`tests/security/test_widget_security.py::TestWidgetSessionsCannotEscalate`
parametrises over **eleven** first-party routes, offers each a valid widget
token, and asserts a `401`. It also pins the issuer constant, so renaming it
cannot quietly disable the check. Verified live as well: a widget token
against `GET /api/v1/conversations` on the running API returned `401`.

---

## Tenant isolation

| Property | How | Test |
|---|---|---|
| One widget session cannot read another's conversation | `owner_id` predicate; the conversation is owned by the synthetic user | `TestTenantIsolation` |
| A widget session cannot read the registering tenant's conversations | same predicate | `TestTenantIsolation` |
| A widget session cannot reach admin endpoints | `reject_widget_identity` | `TestWidgetSessionsCannotEscalate` |
| A token minted for widget A cannot be used on widget B's path | the `wid` claim is compared with the path parameter | `TestTokens` |
| Conversation ids are scoped to the session | every lookup is filtered by owner | `TestTenantIsolation` |

**No tenant id is ever accepted from the browser.** There is no request field
anywhere in the API that names the owner of a resource — not in a body, not in
a query parameter, not in a header. The owner is derived from the verified
token, always. This predates the widget and the widget did not weaken it.

---

## Rate limiting

Request W recorded rate limiting as unimplemented. Exposing an anonymous
public endpoint without it would have amplified that gap, so it is implemented
**for the widget boundary**, with tests.

| Limit | Default | Scope |
|---|---|---|
| `AURA_RATE_LIMIT_SESSION_PER_MINUTE` | 10 | handshakes per client |
| `AURA_RATE_LIMIT_MESSAGES_PER_MINUTE` | 12 | questions per session |
| `AURA_RATE_LIMIT_WIDGET_PER_MINUTE` | 120 | everything, per widget |

Token bucket, in-process by default, Redis optionally. A `429` carries
`Retry-After` and a message that deliberately does not disclose which limit
was hit. Also bounded: `widget_max_messages_per_session` (default 50) caps how
long one session can keep asking.

Verified live against the running API: seven consecutive session requests
returned `201`, the rest `429`.

**The first-party API remains unrated.** That is stated in `.env.example` and
in the settings comments rather than left for someone to discover. It is a
known gap, unchanged by this work.

### What the client key is, and what it is not

Per-client limits key on the socket peer address. `X-Forwarded-For` is **not**
trusted, because a header an attacker controls is a rate-limit bypass, not an
identifier. Behind a load balancer this means every request keys on the proxy,
so the per-client limit degrades to a global one and the per-widget limit is
what carries. Fixing that properly needs a trusted-proxy configuration, which
is not implemented. Documented rather than hidden.

---

## Origin validation

`AURA_WIDGET_REQUIRE_ORIGIN` defaults to true and cannot be turned off in
production — `Settings` refuses to construct. Matching is exact on scheme,
host and port. No wildcards, no subdomain matching, no suffix matching.

**Origin is not authentication**, and nothing here treats it as such. It is
enforced by the browser and ignored by `curl`. Its job is to stop a widget
being embedded on pages its owner did not authorise. The data is protected by
the session model above, not by this.

CORS specifics are in `docs/widget-integration.md`. The security-relevant
parts: no wildcard, `Access-Control-Allow-Credentials` is never sent on a
widget response and is actively stripped if an inner middleware adds it,
`Vary: Origin` is always sent, and the widget fetches with
`credentials: 'omit'` — verified in a browser with a cookie set on the host
page, in `e2e/conversation.spec.ts`.

---

## Enumeration

A widget id is 24 random bytes, URL-safe. Guessing one is not a realistic
attack. What is realistic is probing a known id to learn things, so the
boundary answers `404` for all of:

- an unconfigured deployment (no `AURA_WIDGET_SESSION_SECRET`),
- an id that does not exist,
- an id that exists but is revoked,
- an id that exists and is live, but the request's `Origin` is not allowed.

A preflight always returns `200` regardless. A preflight that answered `403`
for an unknown origin would be a free oracle for listing a widget's customer
domains.

So a `404` tells a prober nothing beyond "not usable from here". Asserted in
`TestOrigin`, `TestPublicConfig` and the contract test
`test_the_widget_boundary_is_inert_when_unconfigured`, and verified live.

---

## Configuration as an attack surface

Appearance values are stored as JSONB and **revalidated on the way out**, so a
row written by an older build, a migration or a direct database edit cannot
emit an unsafe value to a browser.

| Input | Rule |
|---|---|
| `accent_colour` | `^#[0-9a-fA-F]{6}$`. Nothing else. |
| `logo_url`, `launcher_icon_url` | `https://` only. `data:`, `javascript:` and `http:` refused. |
| all text | control characters refused |
| `suggested_questions` | at most 6 |
| unknown fields | `422`, via `extra="forbid"` |

Six unsafe values are parametrised in
`tests/security/test_widget_security.py::TestMaliciousConfiguration`, plus a
test that markup in a name stays text.

On the rendering side, the widget contains **no `innerHTML`**. Every node is
built with `createElement` and `textContent`. Links are built by one helper
that rejects anything that is not `http`/`https`, which is why a
`javascript:` citation URL renders as inert text — asserted in
`src/__tests__/render.test.ts`.

### No configuration can weaken an answer

There is no field — not in the API, not in the host page — for disabling
citations, grounding, abstention, conflict disclosure, scope refusals,
credential screening or the disclaimer. The strongest form of "cannot be
disabled" is "has no switch", and `extra="forbid"` turns an attempt into a
`422`.
`tests/contract/test_api_contract.py::TestSafetyFieldsAreNotConfigurable`
asserts their absence from the published schema.

---

## One answer path

The widget does **not** have its own answering code. Both the first-party
route and the widget route call the same `run_turn` service, which was
extracted verbatim from the existing route for this purpose. Scope checks,
grounding, citation, abstention, conflict detection, credential redaction and
the nine assistant workflows are shared, not reimplemented.

Verified live through the widget boundary: a grounded answer with a citation,
an account question handed off before retrieval, an out-of-scope question
declined with no claims and nothing invented, a Hinglish question answered,
and an OTP stored as `[redacted]` — the credential never reaches the database.

Feedback comments go through the same credential screen: a comment containing
a test card number was refused with a `422` before any row was written.

---

## Secrets

No Clerk secret key, JWT signing secret or Bedrock credential exists in any
browser artefact. The built bundle is asserted to contain no
`AURA_WIDGET_SESSION_SECRET` string, no local filesystem path and no hardcoded
localhost API in `src/__tests__/bundle.test.ts`.

`AURA_WIDGET_SESSION_SECRET` is server-side only. `Settings` refuses to start
in production with a secret shorter than 32 characters, with origin checking
disabled, or with rate limiting disabled while the boundary is enabled.

---

## Open risks

Stated plainly, because a security document that lists only solved problems is
marketing.

1. **The first-party API has no rate limiting.** Unchanged by this work. The
   widget boundary does not make it worse, but it is still true.
2. **Per-client rate limiting degrades behind a proxy**, as described above.
   No trusted-proxy configuration is implemented.
3. **In-process rate limiting does not span replicas.** With the default
   memory backend, N replicas allow N times the limit. The Redis backend
   exists for this and fails open to memory with a warning if Redis is
   unreachable — failing open was a deliberate choice for availability and is
   the wrong choice for a hard limit.
4. **Session rows accumulate.** Every handshake creates a `User` row. There is
   no reaper. At meaningful traffic this needs one.
5. **No CAPTCHA, no proof of work, no bot detection.** A determined script
   with a browser can still burn a tenant's corpus budget within the rate
   limits.
6. **Browser coverage is Chromium only.** Shadow DOM isolation, viewport
   behaviour and focus management were measured in the Chromium build
   Playwright ships. Safari and Firefox were not run.
7. **Nothing is deployed.** No CDN, no published package, no production
   environment. None of this has been exercised against real internet traffic,
   a real load balancer or a real WAF.
8. **The corpus is empty of AU Bank content.** 0 AU Bank documents are
   indexed; the crawler is blocked by a WAF. A widget deployed today would
   abstain from almost every real question. That is the correct behaviour and
   it is still not a useful product yet.

---

## Related documents

- `docs/widget-integration.md` — embedding, configuration, CSP, CORS, CDN.
- `docs/security-model.md` — the first-party authentication model.
- `docs/threat-model.md` — the wider threat model.
- `docs/api-versioning.md` — compatibility guarantees.
