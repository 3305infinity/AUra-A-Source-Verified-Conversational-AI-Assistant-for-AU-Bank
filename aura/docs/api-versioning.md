# API versioning, compatibility and deprecation

What `/api/v1` promises, what counts as a breaking change, how a breaking
change would arrive, and what stops one arriving by accident.

---

## The version is in the path

Every API operation is under `/api/v1/`. The only exceptions are the health
probes, which are also mounted unversioned at `/health/live` and
`/health/ready` so an orchestrator's probe configuration does not have to
change when the API version does.

There is no `Accept` header negotiation and no `?version=` parameter. A path
is visible in a log, a proxy rule, a CDN cache key and a bug report; a header
is not.

`tests/contract/test_api_contract.py::test_every_api_operation_is_version_prefixed`
fails if an operation appears outside `/api/v1/` without being one of the
known exceptions.

---

## The three audiences

The contract is not the same for everyone, so the inventory records who each
operation is for. This is pinned in
`tests/contract/test_api_contract.py`, which fails when an operation is
added, removed or re-pathed until the inventory is updated on purpose.

| Audience | Reachable by | Stability |
|---|---|---|
| **Public widget** — `/api/v1/widget/{widget_id}/...` | anyone, from a browser, with a widget session token | Highest. Third-party sites depend on it and cannot be asked to redeploy. |
| **First party** — the rest of `/api/v1/` | a verified Clerk identity | Stable. Consumed by the AUra web application, which ships with the API. |
| **Admin** — `/api/v1/admin/...` | a verified Clerk identity on the operator allowlist | Internal. May change with the operator console. |

The split is enforced by issuing real requests, not by reading decorators:
every first-party and admin operation is called anonymously in a parametrised
contract test and must answer `401`, `403` or `503`. A `200` or a `422` would
mean the handler ran before the identity was checked.

---

## What is a breaking change

**Breaking** — needs a new version:

- removing an operation, or changing its path or method;
- removing or renaming a response field;
- narrowing a response field's type, or making a nullable field non-nullable
  in a way a client could not have handled;
- adding a required request field, or making an optional one required;
- narrowing accepted input — tightening a pattern, shortening a maximum,
  removing an enum value;
- changing the meaning of an existing value;
- changing a success status code, or moving an error from one code to
  another;
- changing the error envelope.

**Not breaking** — ships in the current version:

- adding an operation;
- adding an optional request field;
- adding a response field;
- adding an enum value to a **response** (clients must tolerate unknown
  values; the widget does — an unrecognised answer state renders as text
  rather than throwing);
- relaxing validation;
- fixing a response that did not match its documented schema. The schema is
  the contract; an implementation that disagreed with it was the bug. The
  `answer_language` fix in Request X was one of these.

### What is pinned mechanically

- **The route inventory**, including each operation's audience.
- **Response field names** for the schemas an integration binds to:
  `WidgetPublicConfig`, `WidgetSessionRead`, `WidgetAppearance`,
  `ConversationRead`, `ConversationMessageRead`, `MessageTurnRead`,
  `FeedbackRead`. Adding a field passes; removing or renaming one fails with
  a message naming the field.
- **The error envelope**, for framework 404s and 405s as well as application
  errors.
- **The generated OpenAPI document**, which must match the implementation.

Both mutations were checked by making them: renaming `max_messages` to
`maxMessages` failed the field test and the staleness test; editing the
committed specification failed the staleness test.

### What is deliberately not pinned

Response *values*, ordering, and anything the corpus affects. A contract test
asserting the text of an answer would fail on every re-crawl and teach people
to ignore the file.

---

## How a breaking change would arrive

1. The new shape goes up at `/api/v2/...`. `/api/v1/...` keeps working,
   unchanged, serving the old shape.
2. `/api/v1` responses gain `Deprecation` and `Sunset` headers
   ([RFC 8594](https://www.rfc-editor.org/rfc/rfc8594)) naming the date it
   stops.
3. The OpenAPI document marks the v1 operations `deprecated: true` with the
   replacement in the description.
4. After the sunset date, `/api/v1` returns `410 Gone` with an error message
   naming `/api/v2`. It does not quietly start serving v2's shape, and it does
   not 404 — a `410` tells an integrator what happened.

**No version is forwarded without validation.** A v2 route that simply called
the v1 handler and relabelled the response would be a version in name only;
each version validates its own request and response schemas.

### Notice periods

| Audience | Minimum notice |
|---|---|
| Public widget | 12 months, and not until usage telemetry shows the old version is unused by third-party sites |
| First party | 3 months |
| Admin | 1 month, or none if the operator console ships at the same time |

Security fixes are exempt. A vulnerability is closed immediately and the
change is documented after the fact.

**Nothing has been deprecated.** There is one version, nothing is scheduled
for sunset, and no `Deprecation` header is currently emitted anywhere. The
mechanism above is the policy, not a description of something running.

---

## Widget versioning is separate

The npm package and the CDN bundle carry their own semantic version
(`0.1.0`), independent of the API version. A `0.x` package may make breaking
changes to its own options between minors, as semver allows; from `1.0.0` it
will not.

The widget is forward-compatible with an API that adds fields, and it does not
require the host page to implement any AUra API itself — it only ever calls
the four public widget endpoints.

Assets are served from immutable versioned paths
(`/aura/v0.1.0/aura.js`), so a customer's page keeps running the build it was
integrated against until they change the tag. See
`docs/widget-integration.md`.

> Not published. No npm release, no CDN, no production deployment. The
> versioning scheme is in place; nothing has been versioned in public yet.

---

## The OpenAPI document

`docs/openapi/v1.json` is generated from the running application object, never
written by hand:

```bash
.venv/Scripts/python.exe scripts/export_openapi.py          # regenerate
.venv/Scripts/python.exe scripts/export_openapi.py --check  # verify
```

The export enables the widget boundary with a throwaway secret so those routes
appear; a contract test asserts that string never reaches the document.

A specification committed once and never regenerated is worse than no
specification, because an integrator trusts it. So
`TestTheCommittedOpenApiDocumentMatches::test_it_is_not_stale` regenerates and
compares on every test run. If it fails, read the diff before shipping: it is
telling you the contract moved.

The live document is also served at `/openapi.json`, with Swagger UI at
`/docs` and ReDoc at `/redoc`. All three are disabled when
`AURA_ENV=production`.

---

## Related documents

- `docs/api-contract.md` — endpoint-by-endpoint detail.
- `docs/widget-integration.md` — the public widget surface.
- `docs/widget-security.md` — what the public boundary is allowed to do.
