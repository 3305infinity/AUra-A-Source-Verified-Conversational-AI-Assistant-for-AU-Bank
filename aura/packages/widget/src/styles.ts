/**
 * The widget's stylesheet, scoped to its shadow root.
 *
 * Isolation strategy: Shadow DOM, closed-ish
 * ------------------------------------------
 * The widget mounts a single host element and attaches an **open** shadow
 * root to it. Open rather than closed: a closed root is not meaningfully more
 * secure — the host page runs the same JavaScript as the widget and can reach
 * anything it wants — and an open root means an integrator can inspect the
 * widget in devtools, which they will need to do.
 *
 * What the shadow root actually buys, and it is the whole reason for it:
 *
 * * **Host CSS does not reach in.** A `* { box-sizing: content-box }` reset,
 *   a `button { text-transform: uppercase }` rule, a Bootstrap grid — none of
 *   them cross the boundary. Without this, every customer site would break
 *   the widget in a different way.
 * * **Widget CSS does not reach out.** These rules cannot restyle the host
 *   page, which is what a customer's security review will ask about.
 *
 * What it does not buy: the host page can still remove the element, and host
 * JavaScript errors are handled separately (see `widget.ts`).
 *
 * `all: initial` on the host plus explicit values everywhere inside is belt
 * and braces for the few things that *do* inherit through a shadow boundary —
 * `font`, `color`, `line-height`, `direction` and `visibility` are inherited
 * properties, and a host page setting `font-size: 10px` on `html` would
 * otherwise shrink the widget.
 */

/** Default accent. Replaced per widget by the tenant's registered colour. */
export const DEFAULT_ACCENT = '#6d28d9';

/**
 * Build the stylesheet.
 *
 * `accent` is validated by `safeAccent` before it reaches here, so it is
 * known to be `#rrggbb` and cannot close the declaration and open a new rule.
 * The validation is at the call site rather than here because this function
 * returning a string makes it the wrong place to be throwing.
 */
export function stylesheet(accent: string): string {
  return `
:host {
  all: initial;
  --aura-accent: ${accent};
  --aura-bg: #ffffff;
  --aura-fg: #18181b;
  --aura-muted: #52525b;
  --aura-border: #e4e4e7;
  --aura-surface: #f4f4f5;
  --aura-danger: #b91c1c;
  --aura-radius: 12px;
  --aura-font: system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans Devanagari", sans-serif;

  position: fixed;
  z-index: 2147483000;
  font-family: var(--aura-font);
  color: var(--aura-fg);
  line-height: 1.5;
  direction: ltr;
}

:host([data-aura-inline="true"]) {
  position: relative;
  inset: auto;
  z-index: auto;
  display: block;
  width: 100%;
  height: 100%;
}

:host([data-aura-position="bottom-right"]) { right: 16px; bottom: 16px; }
:host([data-aura-position="bottom-left"])  { left: 16px;  bottom: 16px; }

:host([data-aura-theme="dark"]) {
  --aura-bg: #18181b;
  --aura-fg: #fafafa;
  --aura-muted: #a1a1aa;
  --aura-border: #3f3f46;
  --aura-surface: #27272a;
  --aura-danger: #fca5a5;
}

/* Honour the OS preference only when the tenant chose "auto". A tenant who
   explicitly picked light or dark gets that on every device. */
@media (prefers-color-scheme: dark) {
  :host([data-aura-theme="auto"]) {
    --aura-bg: #18181b;
    --aura-fg: #fafafa;
    --aura-muted: #a1a1aa;
    --aura-border: #3f3f46;
    --aura-surface: #27272a;
    --aura-danger: #fca5a5;
  }
}

*, *::before, *::after { box-sizing: border-box; }

button {
  font: inherit;
  color: inherit;
  cursor: pointer;
  border: 0;
  background: none;
  margin: 0;
}

/* A visible focus ring is not decoration: without it the widget is unusable
   by keyboard, which is most of the accessibility requirement in one rule. */
:is(button, a, textarea, select):focus-visible {
  outline: 3px solid var(--aura-accent);
  outline-offset: 2px;
  border-radius: 6px;
}

.launcher {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 12px 18px;
  border-radius: 999px;
  background: var(--aura-accent);
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
  transition: transform 120ms ease;
}
.launcher:hover { transform: translateY(-1px); }
.launcher__icon { width: 20px; height: 20px; border-radius: 4px; }

.panel {
  display: flex;
  flex-direction: column;
  width: 380px;
  height: 560px;
  max-height: calc(100vh - 32px);
  background: var(--aura-bg);
  border: 1px solid var(--aura-border);
  border-radius: var(--aura-radius);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.22);
  overflow: hidden;
}
:host([data-aura-inline="true"]) .panel {
  width: 100%;
  height: 100%;
  max-height: none;
  box-shadow: none;
}

.header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--aura-border);
  background: var(--aura-surface);
}
.header__logo { width: 24px; height: 24px; border-radius: 6px; object-fit: contain; }
.header__name { font-weight: 650; font-size: 15px; flex: 1; }
.header__select {
  font: inherit;
  font-size: 12px;
  padding: 4px 6px;
  border-radius: 6px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
  color: var(--aura-fg);
}
.header__close { padding: 4px 8px; font-size: 18px; line-height: 1; color: var(--aura-muted); }

.log {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  /* Long URLs and Devanagari compounds both overflow a 380px column
     otherwise, and a horizontal scrollbar inside a chat panel reads as a
     rendering bug. */
  overflow-wrap: anywhere;
}

/* The turn container outlives the panel, so it is a child of .log rather
   than the turns being children of it directly. It repeats .log's column
   layout and gap so that wrapping the turns changes nothing visually, and
   collapses when empty so a fresh panel has no stray gap under the
   suggestions. (No backticks in here: this file is a template literal.) */
.transcript {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.transcript:empty { display: none; }

.msg { max-width: 92%; font-size: 14px; }
.msg--user {
  align-self: flex-end;
  background: var(--aura-accent);
  color: #ffffff;
  padding: 9px 12px;
  border-radius: 12px 12px 2px 12px;
}
.msg--assistant {
  align-self: flex-start;
  background: var(--aura-surface);
  padding: 10px 12px;
  border-radius: 12px 12px 12px 2px;
}
.msg__text { white-space: pre-wrap; margin: 0; }

.claims { margin: 8px 0 0; padding: 0; list-style: none; display: grid; gap: 8px; }
.claim__text { margin: 0; font-size: 14px; }
.claim__continues { color: #6b6676; font-size: 12px; white-space: nowrap; }
.cites { margin: 4px 0 0; padding: 0; list-style: none; font-size: 12px; }
.cites__label { color: var(--aura-muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; }
.cite { margin-bottom: 6px; }
.cite a { color: var(--aura-accent); text-decoration: underline; }
/* The link label wraps as a unit. The filename fallback can be long and a URL
   has no spaces to break on, so it is allowed to break anywhere rather than
   pushing the panel wider than the viewport. */
.cite__label { display: inline; overflow-wrap: anywhere; }
.cite__title--filename { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
.cite__page { white-space: nowrap; }
.cite__sep { color: var(--aura-muted); }
.cite__meta { display: block; color: var(--aura-muted); font-size: 11px; margin-top: 2px; }
.cite__gap { font-style: italic; }

.block {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--aura-border);
  font-size: 13px;
}
.block--conflict { border-color: var(--aura-danger); }
.block__heading {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.block--conflict .block__heading { color: var(--aura-danger); }
.block ul { margin: 0; padding-left: 18px; }

.feedback { display: flex; gap: 8px; align-items: center; margin-top: 8px; }
.feedback button {
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--aura-border);
  color: var(--aura-muted);
}
.feedback button[aria-pressed="true"] {
  border-color: var(--aura-accent);
  color: var(--aura-accent);
  font-weight: 600;
}
.feedback__note { font-size: 12px; color: var(--aura-muted); }

.suggestions { display: flex; flex-wrap: wrap; gap: 6px; }
.suggestions button {
  font-size: 13px;
  padding: 6px 10px;
  border-radius: 999px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
}

.status { font-size: 13px; color: var(--aura-muted); display: flex; align-items: center; gap: 8px; }
.status__dot {
  width: 8px; height: 8px; border-radius: 50%;
  background: var(--aura-accent);
  animation: aura-pulse 1.1s ease-in-out infinite;
}
@keyframes aura-pulse { 0%, 100% { opacity: 0.35; } 50% { opacity: 1; } }

.error { font-size: 13px; color: var(--aura-danger); }
.error button {
  margin-top: 6px;
  font-size: 13px;
  padding: 5px 12px;
  border-radius: 8px;
  border: 1px solid var(--aura-danger);
  color: var(--aura-danger);
}

.composer {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  padding: 10px;
  border-top: 1px solid var(--aura-border);
}
.composer textarea {
  flex: 1;
  font: inherit;
  /* 16px, not 14px. Safari on iOS zooms the viewport when a text field under
     16px receives focus, and it does not zoom back out -- the host page is
     left scaled up and sideways-scrollable with the keyboard open. This is
     the only font size in the widget that is a functional requirement rather
     than a typographic choice. */
  font-size: 16px;
  resize: none;
  min-height: 40px;
  max-height: 110px;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
  color: var(--aura-fg);
}
.composer button[type="submit"] {
  padding: 9px 14px;
  border-radius: 8px;
  background: var(--aura-accent);
  color: #ffffff;
  font-weight: 600;
  font-size: 14px;
}
.composer button[disabled] { opacity: 0.55; cursor: not-allowed; }

.footer {
  padding: 8px 12px 10px;
  font-size: 11px;
  line-height: 1.45;
  color: var(--aura-muted);
  border-top: 1px solid var(--aura-border);
  background: var(--aura-surface);
}
.footer p { margin: 0 0 4px; }
.footer p:last-child { margin-bottom: 0; }

/* Screen-reader-only. Carries the live region and the "opens in a new tab"
   suffix on every external link. */
.sr {
  position: absolute;
  width: 1px; height: 1px;
  margin: -1px; padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

/* --- Responsive ------------------------------------------------------- */
/* Below 420px the floating panel becomes a full-bleed sheet. A 380px panel
   with 16px insets does not fit a 390px viewport, and at 320px it overflows
   the screen entirely. */
@media (max-width: 420px) {
  :host(:not([data-aura-inline="true"])) {
    right: 8px;
    left: 8px;
    bottom: 8px;
  }
  .panel {
    width: auto;
    height: min(72vh, 560px);
  }
  .launcher { width: 100%; justify-content: center; }
}

/* --- Reduced motion ---------------------------------------------------- */
@media (prefers-reduced-motion: reduce) {
  .launcher, .status__dot { transition: none; animation: none; }
  .status__dot { opacity: 0.8; }
}

/* --- High contrast ----------------------------------------------------- */
@media (forced-colors: active) {
  .panel, .block, .composer textarea { border: 1px solid CanvasText; }
  .launcher { border: 1px solid CanvasText; }
}
`;
}
