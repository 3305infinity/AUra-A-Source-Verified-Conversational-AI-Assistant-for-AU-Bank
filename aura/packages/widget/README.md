# @aura-banking/widget

The embeddable AUra banking assistant. Answers questions from published
banking documents, with a citation on every claim, in English, Hindi and
Hinglish.

**Not published to npm.** This package builds and tests locally; nothing has
been pushed to a registry or a CDN. See `docs/widget-integration.md` for what
publishing would involve.

## What it does and does not do

AUra answers from indexed documents only. It **cannot** see an account, move
money, or give financial advice, and it says so on every panel in a disclaimer
you cannot turn off. When the documents do not answer a question, it declines
rather than guessing — an abstention is a correct answer here, not a failure.

It is also only as good as what has been indexed for your tenant. With an
empty corpus it will decline every question, which is the honest behaviour.

## Install

```bash
npm install @aura-banking/widget
```

No runtime dependencies and no peer dependencies. It does not need React, and
it works the same in a React app, a Vue app, or a static HTML page.

## Two integrations, one API

### Script tag

```html
<script
  src="https://cdn.example.com/aura-widget/v1/aura.js"
  data-aura-widget="YOUR_WIDGET_ID"
  data-aura-api="https://api.example.com"
  data-aura-language="en"
></script>
```

That is the whole integration. The script defines one global,
`window.AuraWidget`, and mounts a launcher.

Data attributes: `data-aura-widget` (required), `data-aura-api` (defaults to
the origin the script was served from), `data-aura-language`,
`data-aura-container`, `data-aura-open`.

If `window.AuraWidget` is already taken by something else, the script warns
and does nothing rather than overwriting it.

### npm

```ts
import { AuraWidget } from '@aura-banking/widget';

const widget = AuraWidget.init({
  container: '#aura-container',
  widgetId: 'YOUR_WIDGET_ID',
  apiBaseUrl: 'https://api.example.com',
  language: 'en',
});

widget.destroy();
```

Named export only — there is no default export, so a CommonJS consumer never
has to write `.default`.

## Options

| Option | Type | Notes |
|---|---|---|
| `widgetId` | `string` | **Required.** From your AUra dashboard. Public, not a secret. |
| `apiBaseUrl` | `string` | **Required.** Absolute `https://` URL. `http://` is accepted for local development only. |
| `container` | `string \| HTMLElement` | Mount inline. Omit to float in a corner. |
| `language` | `'en' \| 'hi' \| 'hi-latn'` | Ignored if your tenant has not enabled it. |
| `startOpen` | `boolean` | Overrides the registered default. |
| `onReady` | `(config) => void` | Fires once the launcher is on the page. |
| `onError` | `(error) => void` | Every error the widget handled, for your telemetry. |

Bad options throw `AuraConfigError` **synchronously**, with a message naming
the field. Network and server failures do not throw — they reach `onError`,
and a widget that cannot load its configuration removes itself rather than
leaving a launcher that opens onto a permanent error.

## Instance API

```ts
widget.open();
widget.close();
widget.toggle();
widget.setLanguage('hi');   // false if the tenant has not enabled it
widget.destroy();           // removes DOM, listeners, timers, in-flight requests
widget.isOpen;
widget.widgetId;

AuraWidget.count;           // live instances
AuraWidget.destroyAll();
```

`init` always creates a new instance. Calling it twice gives you two
launchers; hold the handle you were given rather than calling `init` again.

## Appearance

Appearance is configured **on the widget registration**, not in the host page,
and is delivered by the API. A page that embeds your widget id cannot restyle
the assistant, change its disclaimer, or make it look like it says something
different.

Configurable: theme (light/dark/auto), accent colour, position, assistant
name, welcome message, launcher label and icon, logo, header visibility,
footer note, initial open state, default and available languages, suggested
questions.

**Not configurable, by anyone:** citations, grounding, abstention behaviour,
conflict disclosure, scope refusals, credential screening, and the platform
disclaimer. There are no fields for these. Sending one is a `422`.

## Isolation

The widget renders inside a **shadow root**, so:

- your CSS resets, frameworks and `!important` rules do not reach it;
- its styles cannot restyle your page;
- it adds exactly one element to your DOM, and `destroy()` removes it.

`examples/plain-html.html` is a deliberately hostile host page — aggressive
reset, 9px root font, forced-uppercase buttons — for checking this yourself.

Two instances on one page share nothing, including conversations: each opens
its own anonymous session.

## Accessibility

Keyboard-operable throughout, with visible focus rings. Focus moves into the
input on open and returns to the launcher on close. Escape closes. Replies are
announced through a polite live region, and each message carries the `lang` it
was written in so a screen reader pronounces Hindi correctly.

It is **not** a focus trap and sets no `aria-modal`: it floats over a page you
may still want to read.

Honours `prefers-reduced-motion` and `forced-colors`.

## Content Security Policy

The widget needs:

```
script-src  https://cdn.example.com;
connect-src https://api.example.com;
style-src   'unsafe-inline';
img-src     https:;
```

`style-src 'unsafe-inline'` is needed because the widget injects a `<style>`
element into its shadow root. If your policy cannot allow it, use a
`style-src` nonce — see `docs/widget-integration.md`.

What a block looks like depends on which request was blocked, and both cases
are checked in a real browser in `e2e/resilience.spec.ts`:

- **The configuration request** — the widget cannot start, so it removes
  itself rather than leaving a launcher that opens onto a permanent error. If
  you passed `onError` it goes there; otherwise it is logged as a console
  warning naming the three things that cause it (wrong id, origin not on the
  allowlist, CSP blocking `connect-src`). It is never silent.
- **A question** — an error with a retry button, inside the panel.

The widget cannot tell a CSP block from a CORS refusal or a dead network: the
browser does not say. The message names the possibilities instead of guessing.

## Size

| Build | Raw | Gzip |
|---|---|---|
| `aura.js` (script tag) | 33.2 kB | 11.2 kB |
| `aura-widget.js` (ESM) | 39.5 kB | 12.4 kB |
| `aura-widget.cjs` (CJS) | 32.4 kB | 10.9 kB |

Measured by `npm run build`. The widget does not load the AUra web
application; those are separate bundles with nothing in common.

## Development

```bash
npm install
npm test           # 86 tests, jsdom
npm run test:browser  # 47 tests, real Chromium (see below)
npm run typecheck
npm run build
```

The browser suite drives the built bundle on a plain HTML page against a real
local backend, so it needs both running first:

```bash
# from the repository root
AURA_ANSWER_PROVIDER=extractive \
  .venv/Scripts/python.exe -m uvicorn app.main:app --app-dir apps/api --port 8001
.venv/Scripts/python.exe scripts/widget_demo.py --setup --api-port 8001

# then, in packages/widget
npx playwright install chromium   # once
npm run test:browser
```

`npm test` alone cannot see a bundling defect, a shadow-DOM style leak, or a
panel that overflows a 320px viewport — jsdom has no layout engine. Both of
the bugs listed in `src/__tests__/bundle.test.ts` and the Hinglish wire-format
bug were found by the browser suite after the jsdom suite passed.
