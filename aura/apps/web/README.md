# AUra — web frontend

React + TypeScript interface for AUra, the conversational banking-information
assistant. It talks to the FastAPI backend in `apps/api/`, which remains the
source of truth for retrieval, answer generation, citations and banking logic.

The frontend computes nothing. It renders what the API returns and is explicit
about what the API could not supply.

---

## Requirements

- Node 20 or newer (built and tested on Node 24)
- The AUra backend running locally, with its Postgres and Redis containers up

## Install

```bash
cd aura/apps/web
npm install
cp .env.example .env.local
```

## Development

### Running the whole stack

Four processes, in this order. Each block runs in its own terminal.

**1. Postgres and Redis** — from `aura/`:

```bash
docker compose up -d          # aura-postgres :5433, aura-redis :6380
docker compose ps             # both should report healthy
```

Host ports 5433 and 6380 are deliberate: they avoid colliding with a Postgres
on 5432 or a Redis on 6379 already running for something else.

**2. Database schema** — once, and after any migration:

```bash
alembic upgrade head
```

**3. The API** — from `aura/`:

```bash
uvicorn app.main:app --app-dir apps/api --reload --port 8000
```

Check it with `curl localhost:8000/health/ready`. That reports the database,
pgvector, and which embedding/transcription providers are live.

**4. Celery** — from `aura/`, only if you are ingesting documents:

```bash
celery -A app.worker.celery_app worker --loglevel=info -Q aura-ingestion --pool=solo
```

`--pool=solo` is for Windows; use the default pool on Linux or macOS. The
chat path does **not** need Celery — ingestion does. With no worker running,
an upload is accepted and its job stays queued; questions still answer from
whatever is already indexed.

**5. The frontend** — from `aura/apps/web/`:

```bash
npm run dev          # http://localhost:5173
```

### Ports

| Process | Port | Set by |
|---|---|---|
| Vite dev server | 5173 | `server.port` in `vite.config.ts` (`strictPort`) |
| FastAPI | 8000 | the `--port` you pass to uvicorn |
| Postgres | 5433 | `docker-compose.yml` |
| Redis | 6380 | `docker-compose.yml` |

The dev server proxies `/api` to **`AURA_API_URL`**, which defaults to
`http://localhost:8000`. If you run the API on another port, set `AURA_API_URL`
in `.env.local` — do not edit `src/`, which contains no port at all.

Port 5173 is fixed (`strictPort`). It is the port listed in the backend's
`AURA_CORS_ORIGINS`, and silently falling back to 5174 would produce a
confusing CORS failure.

None of these ports is a production assumption. In production the app is a
static bundle calling `VITE_API_BASE_URL`; there is no proxy and no localhost.

### Authentication

Two modes, chosen by one variable. `src/features/auth/config.ts` decides once
at module load; nothing switches at runtime.

| `VITE_CLERK_PUBLISHABLE_KEY` | Mode | What happens |
|---|---|---|
| set (`pk_test_…` / `pk_live_…`) | `clerk` | Clerk signs the user in. Every API call carries `Authorization: Bearer <session token>`. |
| unset | `dev-proxy` | No token is sent. The Vite dev server attaches the backend's override headers in Node. |

`dev-proxy` is **not** a second authentication system — it is the absence of a
client-side session, with the backend's own development override standing in.
That override needs a shared secret the browser never sees and is refused
outright when the backend runs in production.

#### Setting up Clerk

1. Create an application at [clerk.com](https://clerk.com) and copy its
   **publishable** key from *API keys*.
2. In `apps/web/.env.local`:

   ```bash
   VITE_CLERK_PUBLISHABLE_KEY=pk_test_…
   ```

3. In `aura/.env`, point the backend at the **same** Clerk instance:

   ```bash
   AURA_CLERK_ISSUER=https://<your-subdomain>.clerk.accounts.dev
   AURA_CLERK_JWKS_URL=https://<your-subdomain>.clerk.accounts.dev/.well-known/jwks.json
   # Optional; when set, the backend also checks `aud`.
   AURA_CLERK_AUDIENCE=
   ```

4. Add the frontend origin to `AURA_CORS_ORIGINS`, and the app's URL to
   Clerk's allowed origins.

Mismatch the issuer between the two and every request is a 401 — the token
will be real and verified against the wrong keys.

> **Never put a Clerk secret key (`sk_…`) in a `VITE_` variable.** Vite inlines
> those into the JavaScript every visitor downloads. The app refuses to start
> if it finds one, but the real protection is not putting one there. The
> backend reads its own Clerk configuration from `aura/.env` and never from
> anything the browser sends.

#### What a signed-in session does

`AuthProvider` registers the token provider with the API client once, reading
Clerk's `getToken` through a ref. Every request asks for the current token, so
Clerk renews a near-expired one without a page reload. On sign-out the
provider is cleared before the session is revoked.

`AuthGate` shows four states and keeps them distinct: *checking* while Clerk
decides, Clerk's own sign-in UI when signed out, the app when signed in, and a
blocking notice over the still-mounted app when the API answers 401. It covers
rather than replaces, because an expired token should not throw away an answer
someone is reading.

A 401 is reported once, centrally: the client calls `onUnauthenticated` and
the provider raises `sessionExpired` for the whole app, rather than each caller
recognising expiry separately and getting it slightly differently wrong.

#### The development override

The backend disables authenticated routes when `AURA_CLERK_ISSUER` is unset,
except through a test override gated on a shared secret. Set the secret in
`.env.local`:

```bash
AURA_DEV_AUTH_SECRET=<value of AURA_AUTH_TEST_OVERRIDE_SECRET in aura/.env>
```

The Vite dev server proxies `/api` and attaches the override headers in Node,
so the secret never reaches the browser. Two backend facts make this necessary,
and neither is the frontend's to change:

1. The API's CORS middleware allows only `Authorization` and `Content-Type` as
   request headers, so a browser may not send `X-Aura-Test-*` cross-origin.
2. Those headers carry a shared secret, and anything the browser sends is
   readable by the user.

Leave `AURA_DEV_AUTH_SECRET` empty and the API answers 401, which the UI shows
as its "session has ended" state. That is the honest result of a missing
credential, not a bug.

In production the proxy does not exist: the app calls `VITE_API_BASE_URL`
directly with a real `Authorization: Bearer` token, which CORS does allow.

## Environment variables

`VITE_`-prefixed variables are **inlined into the bundle and are public**.
Everything else is read only by `vite.config.ts` in Node.

| Variable | Public | Purpose |
|---|---|---|
| `VITE_API_BASE_URL` | yes | API origin. Defaults to `/api` (the dev proxy). Set to the real origin for production builds. |
| `VITE_API_TIMEOUT_MS` | yes | Client request timeout. Default `45000`. |
| `VITE_SUPPORT_CHANNELS` | yes | `Label\|https://url` pairs for the safe-handoff panel. Empty by default. |
| `VITE_CLERK_PUBLISHABLE_KEY` | yes | Clerk **publishable** key. Unset runs the dev proxy instead. A `sk_` value here stops the app at boot. |
| `AURA_API_URL` | no | Backend the dev proxy forwards to. Default `http://localhost:8000`. |
| `AURA_DEV_AUTH_SECRET` | no | Development auth override secret. |
| `AURA_DEV_AUTH_IDENTITY` | no | Override subject. Default `dev-user`. |
| `AURA_DEV_AUTH_ISSUER` | no | Override issuer. Default `https://dev.local`. |

No port number appears in `src/`. The base URL is always configuration.

## Scripts

```bash
npm run dev          # dev server
npm run build        # tsc -b && vite build
npm run preview      # serve the production build
npm run lint         # eslint
npm test             # vitest
```

Visual check against a running app (Playwright is not a saved dependency):

```bash
npm install --no-save playwright && npx playwright install chromium
node scripts/screenshot.mjs          # writes to shots/
```

---

## API integration

A single typed client in `src/lib/api/` owns every request. Nothing else calls
`fetch`.

| Endpoint | Used for |
|---|---|
| `POST /api/v1/conversations` | Opening a thread — on the first question, not on "New conversation". |
| `GET /api/v1/conversations` | The sidebar. `include_archived` switches the view. |
| `GET /api/v1/conversations/{id}` | Reopening a thread with its stored turns. |
| `PATCH /api/v1/conversations/{id}` | Rename, archive, restore. |
| `DELETE /api/v1/conversations/{id}` | Permanent deletion, behind a confirmation. |
| `POST /api/v1/conversations/{id}/messages` | Every chat turn. Runs the workflow and stores both turns. |
| `POST /api/v1/assistant/query` | Wrapped and typed; the stateless single-turn contract. No longer on the chat path. |
| `POST /api/v1/answers` | Wrapped and typed; the narrower grounded-answer contract. Not on the chat path. |
| `POST /api/v1/retrieval/search` | Wrapped and typed. Not currently on a screen. |

The document, source and admin routes are corpus administration, not part of
the assistant, and are deliberately not wrapped.

### Conversation persistence

History is an account record now, not a browser cache. `localStorage` is gone;
`src/features/chat/storage.ts` was deleted with it.

- **A thread is created on the first question**, not when "New conversation"
  is clicked. Creating a row per click would fill an account's history with
  empty threads nobody asked for.
- **Every submission carries a `client_message_id`**, and Retry resends the
  same one. The case it exists for is a request that reached the server and
  whose response was lost: without the key, retrying stores a second answer to
  one question.
- **Supplying missing calculator inputs appends a new turn** rather than
  rewriting the `needs_input` one. That exchange is already stored, so editing
  it in place would make the live transcript disagree with the one a reload
  returns — and the stored one is the real one.
- **Archive is the prominent control; delete is not.** Deletion is permanent,
  cascades to every message, lives in the archived view, and the confirmation
  names the thread.
- **A stored payload that no longer validates degrades to its prose.** The
  turn still renders its text instead of an empty bubble; its citations and
  structure are lost. There is no payload migration.

Decimals survive all of this as strings — see *Decimals are strings* below.
Nothing in this app parses one to a number.

### Supported workflows

Every chat turn goes to `/assistant/query`, which routes it to one of nine
workflows and reports which one ran in `intent`. The UI renders from that.

| Workflow | `intent` | Retrieves? | Rendered by |
|---|---|---|---|
| General FAQ | `faq` | yes | `AnswerCard` — claims and citations |
| Product discovery | `product_discovery` | yes | `AnswerCard` + `products` |
| Product comparison | `product_comparison` | yes | `ComparisonMatrix`; null cells print "Not stated in sources" |
| EMI calculator | `emi_calculation` | **no** | `CalculationResult`; `needs_input` → `CalculationInputForm` |
| FD calculator | `fd_calculation` | **no** | as above, plus compounding frequency |
| Eligibility and documents | `eligibility_documents` | yes | `AnswerCard` |
| Official page / form | `official_link` | yes | `OfficialLinks` — only URLs the backend cited |
| Account / transaction handoff | `account_handoff` | **no** | `SafeHandoff` |
| Out of scope | `out_of_scope` | **no** | refusal message |

The seven entries on the **Tools** screen come from
`src/features/workflows/registry.ts`, the single capability registry — a
workflow cannot render as a live button unless it is declared there. Handoff
and out-of-scope are not listed as tools because they are not things a user
picks; the Tools screen explains the handoff behaviour in its own section.

Each tool's `sampleQuestion` is verified to actually route to the workflow it
advertises. A sample that routed elsewhere would make the button a lie, which
is why "Find the official FD interest rates" is **not** the official-links
sample: it is a rates question and routes to the grounded FAQ.

Field names stay snake_case because that is what the API emits — renaming them
would make every type a claim about a mapping layer rather than about the API.

### Field names that are easy to get wrong

- `/assistant/query` and `/answers` take **`question`**.
- `/retrieval/search` takes **`query`**.
- All request models are `extra="forbid"`: an unexpected key is a 422, not a
  silently ignored field. The client sends only keys the caller actually set.

### Decimals are strings

Monetary and rate fields are `Decimal` on the backend and arrive as JSON
strings (`"10746.95"`). They stay strings through to the DOM. Parsing them into
a JavaScript number to format them would put binary floating point into a
figure a user may act on.

### Error handling

Every failure becomes an `AuraApiError` with a `kind` the UI switches on:
401 → sign in again; 403 → not permitted; 422 → named as an app bug with the
correlation ID, and **no retry offered**, since an identical malformed request
cannot succeed; 429 → wait and retry; 503 → provider down, retry; plus timeout,
network, cancelled and malformed. Requests carry a timeout and honour an
external `AbortSignal`; a user-initiated cancel is never shown as an error.

---

## Grounded answer presentation

The rule the interface is built around: **verified information and unavailable
information never look the same.**

- Every claim carries its own citations, rendered next to it rather than as a
  bibliography.
- Missing citation metadata is driven by the backend's `missing_fields` /
  `citation_gaps` arrays, never by a client-side null check. "Effective date
  not stated" is printed; it is never left blank.
- A source with no `source_url` renders as plain text. A link is only a link
  when there is a URL.
- Conflicting sources are shown side by side at equal weight. When they carry
  different effective dates the UI says explicitly that the later one is not
  assumed to win.
- `rejected_claim_count > 0` is surfaced: verification discarded statements the
  evidence did not support, and a silently shortened answer looks like a thin
  one.
- Backend `limitations` and `notes` are always rendered, including the standing
  one that evidence thresholds are uncalibrated — but never twice. The API
  copies `answer.limitations` into `notes` for every evidence-backed workflow,
  so `AssistantCard` prints only the notes the answer card has not already
  shown. Two identical sentences in one card read as two separate warnings.
  A calculator result has no answer card, so its assumptions always render.
- A null comparison cell prints "Not stated in sources". A blank cell would
  read as "no fee".
- Account-specific questions route to a handoff panel. **No contact details are
  hard-coded** — a wrong banking phone number is a social-engineering vector,
  not a cosmetic bug. Real channels come from `VITE_SUPPORT_CHANNELS`.

---

## Architecture

```
src/
  lib/api/        transport: types, decoders, client, endpoints, errors
  lib/i18n.ts     interface strings for en / hi / hi-latn
  features/
    chat/         conversation state, composer, transcript, errors
    answer/       grounded answer: claims, citations, conflicts, limits
    assistant/    workflow results: calculations, comparison, links, routing
    workflows/    availability registry + the Tools screen
    sidebar/      navigation, history, settings
    language/     language selector
  components/ui/  Button, Markdown, Spinner, Logo
  widget/         embeddable-widget seam (not deployed — see its README)
```

`ChatView` holds no state; everything arrives as props. That is what lets the
widget reuse the whole chat surface against its own shell.

The logo is drawn as inline SVG rather than loaded from `brand/aura-logo.png`.
The brand guide records that no SVG exists yet and that the bubble's three dots
are holes in the alpha channel — on any non-white surface the PNG shows the
background through them.

### Colour

Purple and orange are the measured values from the brand asset. The orange
(`#F68025`) scores 2.61:1 on white and **fails even AA-large**, so it is used
only for fills, borders, icons and focus rings. Where an orange-toned text
treatment is needed, `--color-accent-ink` (`#8A3D00`, 7.0:1) is used instead.

### Language

The selector offers English, हिंदी and Hinglish, matching the backend `Language`
enum (`en`, `hi`, `hi-latn`), and the choice is sent with each question. It
translates **the interface**. Whether the answer comes back in that language
depends on the corpus and provider — the shipped `extractive` provider quotes
source documents verbatim. When the answer's language differs from the one
requested, the UI says so rather than letting the selection appear ignored.

---

## Testing

```bash
npm test
```

136 tests covering chat input and submission, message rendering, API request
shaping, every mapped error status, loading and cancellation, citation
rendering, missing metadata, partial and conflicting answers, calculation
results and the `needs_input` round trip, comparison null cells, the responsive
sidebar, the language selector, authentication failure states, the Clerk key
guard, conversation persistence (create, reopen, rename, archive, restore,
idempotent retry) and decoder behaviour on a stored payload whose shape has
moved on.

Fixtures are built from real backend payloads, including the awkward parts:
null `document_title`, null `source_url`, and the `missing_fields` list that
comes with them. Tidy fixtures would pass while the UI rendered blanks for the
real thing.

`src/test/conversationApi.ts` is a routing fake for `/api/v1/conversations`:
it answers by method and path the way the server does and keeps what it
stored, so a test can reopen a thread and read back what is actually there. A
blanket `fetch` mock would answer the list, the create and the submission with
the same body and prove nothing. It enforces no tenancy rules — those are
tested where they are implemented, against a real database, in
`tests/security/test_conversation_security.py`.

---

## Known limitations

1. **No multi-turn context.** Each question is answered independently. A
   follow-up like "and for senior citizens?" is not resolved against the
   previous turn: the thread is a record of what was asked, not a context
   window fed back into the next question. Nothing summarises a conversation
   and no model reads one back.

2. **The signed-in Clerk path has not been run against a real Clerk
   instance.** No publishable key was available. The development mode, the
   key guard, the 401 handling and every conversation flow are covered by
   tests; sign-in, sign-out and token refresh across a real lapse are not.
   Setting `VITE_CLERK_PUBLISHABLE_KEY` and a matching backend issuer is what
   remains.

3. **Only the first page of a thread is loaded.** 200 messages, which is the
   server's cap for one request. A longer conversation is truncated in the UI
   with no "load earlier" control; `total_messages` reports the real count.

4. **The whole list is one page too.** 50 threads. There is no infinite scroll
   and no search over history.

5. **Answers depend on backend configuration.** With
   `AURA_ANSWER_PROVIDER=disabled` (the default) no prose is composed at all;
   the UI names the provider so an empty answer does not look like a failure.

6. **No dark theme.** The brand purples are AAA on white and unusable on dark;
   a dark theme needs its own tints, not an inversion.

7. **The widget is not deployable.** Style isolation, anonymous authentication
   and per-origin CORS are unsolved, and none of them is frontend work. See
   `src/widget/README.md`.

8. **`shots/` and Playwright are development-only.** Playwright is installed
   on demand and is not a saved dependency.
