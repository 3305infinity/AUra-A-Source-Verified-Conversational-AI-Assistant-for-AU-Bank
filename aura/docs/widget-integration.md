# Embedding the AUra widget

How to put the AUra assistant on a website that is not AUra, what you can
change about it, what you cannot, and what to do when it does not work.

This describes what is implemented and tested today. Where something is
prepared but not performed — publishing, CDN hosting, production deployment —
it says so rather than describing the intention as if it were done.

---

## What it is

A self-contained JavaScript widget, about 33 kB (11 kB gzipped), that renders
a launcher and a chat panel inside a shadow root and talks to the AUra API.
It answers banking questions from AU Bank's published documents, cites what it
used, declines what it cannot support, and refuses anything that needs account
access.

It is **not** a copy of the AUra web application. It shares no bundle, no
route and no component with it. A customer's page loads the widget and nothing
else.

### What it will not do

- It will not answer from the model's own knowledge. Every claim is backed by
  a retrieved passage, or it abstains.
- It will not touch an account, a balance, a transaction or an application.
  Those questions are handed off to AU Bank's own channels.
- It will not accept a credential. A message containing something that looks
  like an OTP, PIN, CVV or full card number is refused, and the credential is
  stripped before the message is stored.

---

## Before you start

You need:

1. **A widget id.** Created by an AUra tenant through
   `POST /api/v1/widgets`. It is public — it appears in the page source of
   every site that embeds it — and it is not a credential.
2. **Your origins on its allowlist.** Exact origin matches only: scheme, host
   and port. `https://www.example.com` does not cover `https://example.com`.
3. **The API base URL** for the environment you are embedding against.

Registering a widget has one consequence that is easy to miss, so it is
stated plainly:

> **A widget publishes its owner's corpus.** Questions asked through a widget
> search the documents belonging to the tenant that registered it. Anyone who
> can load the page can ask questions against that corpus. Do not register a
> widget on a tenant that holds documents you would not publish.

---

## Script tag

The simplest integration. Works on any HTML page; no build step, no
framework, no bundler.

```html
<script
  src="https://cdn.example.com/aura/v0.1.0/aura.js"
  data-aura-widget="YOUR_WIDGET_ID"
  data-aura-api="https://api.example.com"
  data-aura-language="en"
></script>
```

The script defines exactly one global, `window.AuraWidget`, and refuses to
overwrite an existing one. It auto-initialises from its own attributes:

| Attribute | Required | Meaning |
|---|---|---|
| `data-aura-widget` | yes | The widget id. Its presence is what triggers auto-initialisation. |
| `data-aura-api` | no | API base URL. Defaults to the origin the script was served from. |
| `data-aura-language` | no | `en`, `hi` or `hi-latn`. Ignored if the tenant has not enabled it. |
| `data-aura-container` | no | A CSS selector to mount into, instead of floating in a corner. |
| `data-aura-open` | no | `true` to open the panel on load. |

Omit `data-aura-widget` and nothing initialises; you can then call
`window.AuraWidget.init({...})` yourself.

Auto-initialisation never throws out of the script tag. An uncaught exception
at the top level of a third-party script is attributed to your page and can
stop your own inline scripts from running, so failures are reported through
`console.warn` instead.

---

## npm

```bash
npm install @aura-banking/widget
```

> Not published. The package builds, tests and packs locally; nothing has been
> pushed to any registry. Until it is, install it from a tarball produced by
> `npm pack`, or from the path.

```ts
import { AuraWidget, AuraConfigError } from '@aura-banking/widget';

const widget = AuraWidget.init({
  widgetId: 'YOUR_WIDGET_ID',
  apiBaseUrl: 'https://api.example.com',
  language: 'en',
  onError: (error) => reportToYourTelemetry(error),
});
```

ESM and CommonJS are both built, with TypeScript declarations. There is a
named export only — no default — so a CommonJS consumer never has to write
`.default`. There are no runtime dependencies and no peer dependencies: the
widget imports nothing but the DOM.

`init` returns its handle **synchronously**; the network happens afterwards.
That matters in a framework, where an effect has to be able to return the
teardown immediately:

```tsx
useEffect(() => {
  const widget = AuraWidget.init({ widgetId, apiBaseUrl, container: boxRef.current! });
  return () => widget.destroy();
}, [widgetId, apiBaseUrl]);
```

`examples/react.tsx` is a complete component, including driving `open()` from
a button elsewhere in the page.

### The API is the same in both

`AuraWidget.init(options)` with the same option names, the same instance
methods and the same errors. The script tag build adds the data attributes and
the global; nothing else differs.

---

## Configuration reference

### Set in the host page

These are the only things the embedding page controls.

| Option | Type | Notes |
|---|---|---|
| `widgetId` | `string` | Required. |
| `apiBaseUrl` | `string` | Required. `https://` only, except `http://localhost` and `http://127.0.0.1` for development. |
| `container` | `string \| HTMLElement` | Mount inline instead of floating. |
| `language` | `'en' \| 'hi' \| 'hi-latn'` | Must be one the tenant enabled. |
| `startOpen` | `boolean` | Overrides the registered default. |
| `onReady` | `(config) => void` | Called once the launcher is on the page. |
| `onError` | `(error) => void` | Every error the widget handled. Suppresses the console warning. |

Invalid options throw `AuraConfigError` synchronously, naming the field. The
URL guards are not cosmetic: `javascript:`, `data:` and anything that is not
`http`/`https` are rejected before a request is made.

### Set on the widget registration, delivered by the API

Appearance belongs to the tenant, not to the page that embeds the widget.
A site that pastes in someone else's widget id cannot restyle the assistant or
change what it says.

| Field | Type | Notes |
|---|---|---|
| `theme` | `light \| dark \| auto` | `auto` follows `prefers-color-scheme`. |
| `accent_colour` | `#rrggbb` | Strictly six hex digits. Anything else is refused at registration. |
| `position` | `bottom-right \| bottom-left` | Ignored when `container` is set. |
| `assistant_name` | text | Shown in the header and used as the panel's accessible name. |
| `welcome_message` | text | The first bubble. |
| `launcher_label` | text | The launcher's visible text. |
| `logo_url`, `launcher_icon_url` | `https://` URL | `https` only. No `data:`, no `http:`. |
| `show_header` | boolean | |
| `footer_note` | text | Added **below** the platform disclaimer, never instead of it. |
| `start_open` | boolean | |
| `default_language` | `en \| hi \| hi-latn` | |
| `available_languages` | list | Which appear in the picker. |
| `suggested_questions` | up to 6 strings | |

All text is rendered as text. The widget contains no `innerHTML` anywhere, so
there is no configuration value that can introduce markup into the page — a
`<script>` in an assistant name appears as those literal characters.

### Platform-enforced: nobody can configure these

There is no field for any of the following, in the API or in the host page.
Sending one is a `422`, not a silently ignored key, because the schemas set
`extra="forbid"`.

- Citations on grounded answers.
- Grounding itself — the answer path is shared with the first-party
  application and has no alternative branch.
- Abstention when evidence is insufficient.
- Conflict disclosure when sources disagree.
- Scope refusals and the account handoff.
- Credential screening on questions and on feedback comments.
- The platform disclaimer, which is returned with every configuration
  response and rendered in the panel footer at all times.

`tests/contract/test_api_contract.py::TestSafetyFieldsAreNotConfigurable`
asserts the absence of those fields against the published schema, so one
cannot reappear as a convenience option without failing a test.

---

## Instance API

```ts
widget.open();
widget.close();
widget.toggle();
widget.setLanguage('hi');   // false if the tenant has not enabled it
widget.destroy();           // DOM, listeners, timers, in-flight requests
widget.isOpen;
widget.isDestroyed;
widget.widgetId;

AuraWidget.count;           // live instances
AuraWidget.destroyAll();
```

`init` always creates a new instance; calling it twice gives you two
launchers. Hold the handle you were given.

`destroy()` is complete: every listener is registered through one place and
replayed on teardown, in-flight requests are aborted, and the single element
the widget added to your DOM is removed. Verified in a browser in
`e2e/performance.spec.ts` and `e2e/isolation.spec.ts`, including that no
further network request is made afterwards.

---

## Isolation

The widget renders inside a shadow root with `:host { all: initial }`. In
Chromium, on a host page written to break it (`examples/plain-html.html`:
`box-sizing: content-box !important` on everything, a 9px root font, forced
uppercase buttons, rotated form controls, a click handler that throws), the
following were measured rather than assumed:

- the host's `!important` box-sizing reset does not apply inside the widget;
- the 9px root font does not shrink it;
- its own styles do not change the host's buttons, headings or lists;
- it adds exactly one element to the host DOM and no `<style>` to `<head>`;
- a host exception leaves it working;
- a host page that wraps `window.fetch` leaves it working;
- two instances keep separate conversations;
- `destroy()` then `init()` leaves exactly one launcher.

These are Chromium results on that page. No claim is made about browsers that
were not run. Shadow DOM is supported by every current browser; what is not
tested is tested nowhere, and this document will not pretend otherwise.

---

## Accessibility

Keyboard-operable throughout, with visible focus rings. Measured in Chromium:
the launcher is reachable by `Tab` and opens with `Enter`; opening moves focus
into the panel; `Escape` closes and returns focus to the launcher; focus
leaves the widget by tabbing (it is not a trap); every control has an
accessible name; replies are announced through a `role="status"` live region
that exists before the message arrives.

`prefers-reduced-motion` is honoured — no animation runs longer than a frame.
`forced-colors` is honoured. Each message carries the `lang` it was written in
so a screen reader pronounces Hindi correctly.

The panel is deliberately **not** a modal: it sets no `aria-modal` and does
not trap focus, because it floats over a page you may still want to read.

Viewports tested, with the panel fully on screen, the composer reachable and
no horizontal overflow added to the host document: 1440×900, 768×1024,
390×844 and 320×568.

The composer input is 16px. That is a functional requirement, not a
typographic choice: Safari on iOS zooms the viewport when a text field under
16px takes focus, and does not zoom back out.

---

## Content Security Policy

The widget needs four directives:

```
script-src  https://cdn.example.com;      # wherever you host aura.js
connect-src https://api.example.com;      # the AUra API
style-src   'unsafe-inline';              # the shadow root's <style>
img-src     https: data:;                 # logo and launcher icon
```

`frame-src` is not needed: there is no iframe. `font-src` is not needed: the
widget uses the system font stack and loads no webfont.

### About `style-src 'unsafe-inline'`

The widget injects one `<style>` element into its **shadow root**. A nonce
would be cleaner, but a nonce has to be minted per response by your server and
handed to the widget, which the script-tag integration has no way to do
today. If your policy cannot allow `'unsafe-inline'` for styles, the
supported option right now is to serve the widget from a page section whose
policy can, or to use the npm build and inject the stylesheet yourself. A
nonce option is not implemented; this document will say so until it is.

A policy that allows the script but blocks `connect-src` was tested: the
configuration request fails, the widget removes itself rather than showing a
launcher that cannot work, and the reason is reported — to `onError` if you
passed one, otherwise as a console warning naming the three usual causes.

---

## CORS

Browser access to the widget endpoints is governed per widget, not globally.

- Allowed origins live on the widget registration. Exact match on scheme,
  host and port.
- Preflights always answer `200` regardless of whether the origin matches.
  A preflight that returned `403` for an unknown origin would be an oracle
  for enumerating a widget's customers; the actual request is what gets
  refused.
- The `Access-Control-Allow-Origin` header echoes your origin only when it
  matches. There is no wildcard.
- `Access-Control-Allow-Credentials` is never sent on a widget response, and
  the widget always fetches with `credentials: 'omit'`. Your cookies are not
  sent to AUra; verified in a browser with a cookie set on the host page.
- `Vary: Origin` is always sent, so a shared cache cannot serve one customer's
  CORS headers to another.

The first-party API keeps its own static allowlist (`AURA_CORS_ORIGINS`) and
is unaffected by any of this.

**Origin is not authentication.** It is a browser-enforced hint that an
attacker with `curl` ignores. It is used to keep a widget off pages its owner
did not authorise; it is not what protects the data. See
`docs/widget-security.md`.

---

## Deploying the assets

Nothing below has been performed. There is no CDN, no published package and no
production deployment of this widget. This is the configuration that would be
needed.

**Immutable, versioned paths.** Serve `aura.js` from a path that contains the
version and never changes content:

```
https://cdn.example.com/aura/v0.1.0/aura.js
Cache-Control: public, max-age=31536000, immutable
```

Never serve a mutable `/aura/latest/aura.js` with a long cache lifetime: you
cannot invalidate it from a customer's browser, and you will have pages
running a build you cannot identify. If you want a moving pointer, serve it
with `max-age=300` and accept the request cost.

**Releasing a new version** means publishing a new path and asking integrators
to change their script tag. It does not mean overwriting a file.

**Integrity.** With immutable paths you can publish a Subresource Integrity
hash per release:

```html
<script src="https://cdn.example.com/aura/v0.1.0/aura.js"
        integrity="sha384-..." crossorigin="anonymous" ...></script>
```

Generate it from the artefact you actually ship, not from a local build.

**If the CDN is down**, the script does not load and no widget appears. The
host page is unaffected — the tag is not blocking unless you made it so, and
nothing in the page depends on the global existing. There is no fallback, and
a fallback that silently loaded a different build would be worse.

**HTTPS everywhere.** The widget refuses a non-`https` `apiBaseUrl` other
than `localhost`/`127.0.0.1`, so a page cannot be talked into sending
questions over plaintext.

---

## Running the whole thing locally

This is tested and does work.

```bash
# 1. The API, from the repository root so .env is read.
#    AURA_ANSWER_PROVIDER defaults to "disabled", which returns evidence but
#    composes no answer. "extractive" quotes retrieved evidence and cites it,
#    and needs no Bedrock credentials.
AURA_ANSWER_PROVIDER=extractive \
  .venv/Scripts/python.exe -m uvicorn app.main:app --app-dir apps/api --port 8001

# 2. Register a demo tenant and widget, load a synthetic corpus, write the
#    demo pages. Additive; it deletes nothing and prints every id it creates.
.venv/Scripts/python.exe scripts/widget_demo.py --setup --api-port 8001

# 3. Serve the example pages on the one port the demo widget allows.
.venv/Scripts/python.exe scripts/widget_demo.py --serve

# 4. Open http://localhost:4173/demo.html
```

Port 4173 is not arbitrary: it is the origin on the demo widget's allowlist.
Serving the page on another port is refused, which is the origin check working
rather than a broken demo.

> The demo corpus is **synthetic**. It describes a bank that does not exist,
> and the demo page says so above the fold. It demonstrates that retrieval,
> grounding, citation and abstention work end to end. **No AU Bank document is
> indexed** — the crawler is blocked by a WAF, which is recorded in
> `docs/corpus.md`. Nothing the demo answers is an AU Bank fact.

`demo-hostile.html` is the same widget on the deliberately hostile host page,
which is what the browser isolation tests drive.

---

## The verified AU Bank demonstration

Everything in this section was executed on 2026-12-20 against the real backend
and a real browser. Where a check did not pass, it says so.

### What was run

```bash
# 1. Build the three bundles.
cd packages/widget && npm install && npm run build

# 2. Serve the examples directory on the allowlisted port.
node e2e/static-server.mjs            # -> http://localhost:4173

# 3. The API, from the repository root so .env is read.
.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir apps/api --port 8000

# 4. Open:
#    http://localhost:4173/au-bank.html
```

### Build output

| Path | Raw | Gzipped |
|---|---|---|
| `packages/widget/dist/aura.js` | 33,513 B | 11,241 B |
| `packages/widget/dist/aura-widget.js` | 39,826 B | 12,399 B |
| `packages/widget/dist/aura-widget.cjs` | 32,681 B | 10,970 B |

`dist/` is gitignored, so the build is a prerequisite, not a checkout. The
IIFE bundle contains no rollup `var AuraWidget =` wrapper, assigns exactly one
global, and carries the refuse-to-overwrite guard.

### The widget

Widget id **`LNlkPNWiAJM_UcuRwsJLhKCrVSvw1wSA`**, created through
`POST /api/v1/widgets`. Publishing it here is safe for the same reason it is
safe in page source: a widget id is public by construction, is not a
credential, and is useless from an origin that is not on its allowlist.

| Setting | Value |
|---|---|
| `allowed_origins` | `["http://localhost:4173"]` — one exact origin, no wildcard |
| `assistant_name` | AUra |
| `theme` / `position` | `light` / `bottom-right` |
| `accent_colour` | `#54218a` |
| `default_language` | `en`, with `hi` and `hi-latn` available |
| `suggested_questions` | 4 |
| `launcher_label` | Ask AUra |

### The integration

```html
<script
  src="../dist/aura.js"
  data-aura-widget="LNlkPNWiAJM_UcuRwsJLhKCrVSvw1wSA"
  data-aura-api="http://localhost:8000"
  data-aura-language="en"
></script>
```

Host page: `packages/widget/examples/au-bank.html`. It is a plain HTML
page with no build step and no framework, and it shares nothing with the React
application. It carries **no rate, fee or eligibility figure of its own** —
every number a visitor sees comes from the widget, cited.

### End-to-end results

All fifteen boolean checks pass against the live backend.

| Check | Result |
|---|---|
| Host page loads | `200` |
| Launcher appears, panel opens | yes |
| Welcome message and 4 suggested questions render | yes |
| Session created | `POST /session -> 201` |
| Real question sent and answered | `POST /…/messages -> 201` |
| Citations render | 2 anchors, 2 claim blocks, `rel="noopener noreferrer"` |
| Follow-up stays in one conversation | yes, no second `POST /conversations` |
| Hindi UI applies | yes |
| Feedback submits | `PUT /…/feedback -> 201` |
| Feedback controls survive a language change | 2 before, 2 after |
| Close and reopen | yes |
| Transcript survives close and reopen | 3 messages before, 3 after |
| Console errors | none |
| Off-allowlist origin refused | `http://127.0.0.1:4173` blocked by CORS |
| Credentials in page or storage | none; `localStorage`, `sessionStorage` and `document.cookie` all empty |

The last two rows were failures when this page was first verified: the
transcript dropped to 1 message on reopen and the feedback controls dropped to
0 after a language change. Both are fixed, and
`packages/widget/src/__tests__/transcript.test.ts` pins them.

The answer quoted AU Bank's consolidated schedule of charges with a page
number. `127.0.0.1` and `localhost` are **different origins**: only the latter
is allowlisted, and the former is refused. That is the origin check working.

### Known limitations found while verifying this

1. **The first question after an API restart times out.** BGE-M3 takes about
   51 seconds to load on CPU and `assistant_timeout_seconds` is 45, so the
   first request loses the race — measured on this machine as
   `embedding_provider_selected` at 09:06:24 and `embedding_model_loaded` at
   09:07:15. Ask one throwaway question to warm the model before
   demonstrating. **The timeout was not raised to paper over this**, and no
   backend configuration was changed. What the widget does instead is explain
   the wait: after 8 seconds of silence the status line changes from "Looking
   through the documents…" to "Still looking. The first question after a quiet
   spell takes longer while the search model loads." That is a message beside
   the request, not a timeout on it, so it never shortens or lengthens how long
   the answer is given. It is translated in all three languages.
2. **`PATCH /api/v1/widgets/{id}` replaces the whole `appearance` object**; it
   does not merge. Send the complete appearance or the omitted fields revert
   to their defaults.
3. **Auto-initialisation gives the host page no handle.** `open()`, `close()`
   and `setLanguage()` live on the instance `init()` returns, and the
   attribute path discards it. A page that needs its own controls must skip
   `data-aura-widget` and call `init()` itself.
4. The pre-existing widget `CWpNy0…` has `http://::1:5173` in its allowlist,
   which is not a well-formed origin — the bracketed form is `http://[::1]:5173`.

### Local demonstration versus production

Everything above is **local**. Nothing here has been deployed.

| | Local (verified) | Production (not performed) |
|---|---|---|
| Bundle | `dist/aura.js` over `http://localhost:4173` | immutable, versioned CDN path over https |
| API | `http://localhost:8000` | `https://api.…`, behind TLS |
| Origins | `http://localhost:4173` | the customer's real https origins |
| Package | local build only | `npm publish` — **not done**, nothing is on any registry |

For production: build, upload `dist/aura.js` to a versioned immutable path
(`/aura/v0.1.0/aura.js`), serve it with a long `Cache-Control` and CORS
permitting the embedding origins, replace the customer's origins in the widget
allowlist, and point `data-aura-api` at the https API. Do not serve the bundle
from a mutable `latest` path: a customer's page would silently change
behaviour on your deploy schedule.

---

## Troubleshooting

**No launcher appears, and the console says nothing.**
The script did not load. Check the `src` URL and your `script-src`.

**No launcher appears, and the console has an `[AuraWidget]` warning.**
The widget started and could not load its configuration. In order of
likelihood: the widget id is wrong or revoked; this page's origin is not on
its allowlist; your CSP blocks `connect-src` to the API. All three produce a
`404` or a blocked request on purpose — see the note on enumeration in
`docs/widget-security.md`.

**`404` on `/api/v1/widget/{id}/config` for an id you know is right.**
The server has no `AURA_WIDGET_SESSION_SECRET` configured, so the widget
boundary is inert and every widget route answers `404`. This is deliberate:
an unconfigured deployment should not be distinguishable from one where your
id is simply unknown.

**The launcher is there but every question fails.**
Open the network tab. A `429` is rate limiting — the panel says so and does
not offer a pointless retry. A `401` after a while is an expired session; the
widget re-opens one and retries once by itself, so a persistent `401` means
the session could not be re-established. A `422` means the request body was
rejected: that is a bug in the widget, not in your page, and the response
names the field.

**The widget looks wrong on my site.**
It should not be possible for your CSS to reach it. If it happens, check
whether something on your page defines a `::part()` rule or injects into the
shadow root, and open an issue with the host page.

**`window.AuraWidget.init is not a function`.**
You are on a build older than this one. The IIFE wrapper used to replace the
global with rollup's module namespace, so the API was at
`window.AuraWidget.AuraWidget`. Fixed; `src/__tests__/bundle.test.ts` pins it.

**Two launchers.**
`init` was called twice. Hold the handle, or call `AuraWidget.destroyAll()`
first.

---

## Related documents

- `docs/widget-security.md` — the session model, tenant isolation, rate
  limiting, and the risks that remain open.
- `docs/api-versioning.md` — what `/api/v1` guarantees and how a breaking
  change would arrive.
- `docs/api-contract.md` — every endpoint, its schema and its errors.
- `docs/openapi/v1.json` — the generated specification.
