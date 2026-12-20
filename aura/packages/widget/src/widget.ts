/**
 * The widget: lifecycle, DOM, focus and conversation state.
 *
 * Instances are independent
 * -------------------------
 * Every piece of state on this class is per-instance — the shadow root, the
 * session, the conversation id, the language, the abort controller. There is
 * no module-level mutable state, so two widgets on one page share nothing,
 * including conversations. Each opens its own anonymous session, which the
 * server backs with its own synthetic tenant.
 *
 * Teardown is exhaustive by construction
 * --------------------------------------
 * Every listener this class adds is registered through `this.on(...)`, which
 * records the removal alongside it. `destroy()` replays that list. The
 * alternative — remembering to remove each listener individually — is the
 * thing that leaks, and in a single-page host that mounts and unmounts the
 * widget on navigation, a leak is a listener firing against a detached DOM.
 *
 * Host JavaScript errors
 * ----------------------
 * Request X §4 asks that host-page errors not crash the widget. They cannot,
 * in the direction that matters: the host's exceptions propagate through the
 * host's own call stack, not this one. The real risk is the reverse — the
 * widget throwing into a host callback — so every call into `onReady` and
 * `onError` is wrapped. A host whose error handler itself throws does not
 * take the widget down with it.
 */

import { AuraApi, AuraApiError } from './api';
import { resolveOptions, safeAccent, safeImageUrl, type ResolvedOptions } from './config';
import { bcp47, canonicalLanguage, knownLanguage, t, type StringKey } from './i18n';
import { el, renderAssistantTurn, renderUserTurn } from './render';
import { DEFAULT_ACCENT, stylesheet } from './styles';
import type {
  AuraLanguage,
  AuraWidgetInstance,
  AuraWidgetOptions,
  WidgetPublicConfig,
} from './types';

type Teardown = () => void;

/**
 * How long a pending answer may stay silent before the wait explains itself.
 *
 * Eight seconds is comfortably past a warm response and well short of the
 * cold-start case, where the server loads its search model before it can
 * answer at all. This changes what the user is told, never how long the
 * request is given: no timeout, here or on the server, is touched by it.
 */
const SLOW_RESPONSE_MS = 8_000;

const ERROR_STRINGS: Record<string, StringKey> = {
  offline: 'errorOffline',
  blocked: 'errorBlocked',
  rate_limited: 'errorRateLimited',
  not_found: 'errorConfig',
  unauthorised: 'errorConfig',
  server: 'errorServer',
  unknown: 'errorUnknown',
};

export class Widget implements AuraWidgetInstance {
  readonly widgetId: string;

  private readonly options: ResolvedOptions;
  private readonly api: AuraApi;
  private readonly host: HTMLElement;
  private readonly root: ShadowRoot;
  private readonly teardowns: Teardown[] = [];

  private config: WidgetPublicConfig | null = null;
  private language = 'en';
  private conversationId: string | null = null;
  private open_ = false;
  private busy = false;
  private destroyed = false;
  private turnCount = 0;

  private panel: HTMLElement | null = null;
  private log: HTMLElement | null = null;
  /**
   * The conversation's turns, owned by the instance rather than by the panel.
   *
   * The panel is rebuilt on every open, and on every language change, which
   * repaints the chrome in the new language while leaving answered turns in
   * the language they were answered in. That rebuild used to take the turns
   * with it: closing and reopening, or switching language, left a user
   * looking at the welcome message with their conversation apparently gone —
   * and took the feedback buttons with it, so an answer could no longer be
   * rated once the language picker had been touched.
   *
   * Holding the turns in one element that outlives the panel fixes both,
   * and because the *same* nodes are re-attached rather than re-rendered,
   * their listeners survive with them. Nothing is refetched and no second
   * conversation is started: `conversationId` is untouched by open/close.
   */
  private transcript: HTMLElement | null = null;
  private live: HTMLElement | null = null;
  private input: HTMLTextAreaElement | null = null;
  private launcher: HTMLButtonElement | null = null;
  /** Restored when the panel closes, so focus does not jump to the top. */
  private returnFocusTo: Element | null = null;

  constructor(options: AuraWidgetOptions) {
    this.options = resolveOptions(options);
    this.widgetId = this.options.widgetId;
    this.api = new AuraApi(this.options.apiBaseUrl, this.widgetId);

    if (this.options.container) {
      this.host = document.createElement('div');
      this.host.setAttribute('data-aura-inline', 'true');
      this.options.container.append(this.host);
    } else {
      this.host = document.createElement('div');
      document.body.append(this.host);
    }
    // A hyphenated custom-element-looking name makes the widget obvious in a
    // host page's devtools instead of being one more anonymous div.
    this.host.setAttribute('data-aura-widget', this.widgetId);
    this.root = this.host.attachShadow({ mode: 'open' });
  }

  get isOpen(): boolean {
    return this.open_;
  }

  get isDestroyed(): boolean {
    return this.destroyed;
  }

  // ---- lifecycle ------------------------------------------------------- //

  async start(): Promise<void> {
    try {
      this.config = await this.api.loadConfig();
    } catch (error) {
      // A widget that cannot load its configuration renders nothing at all.
      // A launcher that opens onto a permanent error is worse than no
      // launcher: it invites a customer to ask a bank a question and then
      // silently fails to deliver it.
      this.report(error as Error);
      this.destroy();
      return;
    }
    if (this.destroyed) return;

    this.language = this.pickLanguage();
    this.paint();

    const startOpen = this.options.startOpen ?? this.config.appearance.start_open;
    if (startOpen) this.open();

    this.safely(() => this.options.onReady?.(this.config as never));
  }

  private pickLanguage(): AuraLanguage {
    const available = (this.config?.appearance.available_languages ?? ['en']).map(
      canonicalLanguage,
    );
    const requested = this.options.language ? canonicalLanguage(this.options.language) : null;
    // A host page cannot switch the assistant into a language the tenant did
    // not enable; the request is ignored rather than honoured.
    if (requested && available.includes(requested)) return requested;
    return canonicalLanguage(this.config?.appearance.default_language);
  }

  /** Register a listener and its removal in one place. */
  private on<T extends EventTarget>(
    target: T,
    type: string,
    handler: EventListenerOrEventListenerObject,
    options?: AddEventListenerOptions,
  ): void {
    target.addEventListener(type, handler, options);
    this.teardowns.push(() => target.removeEventListener(type, handler, options));
  }

  /** Call into host-supplied code without letting it break the widget. */
  private safely(fn: () => void): void {
    try {
      fn();
    } catch {
      // A host callback that throws is the host's bug. Swallowing it here is
      // what keeps it from becoming ours. It is not logged, because logging
      // somebody else's exception into their console looks like our error.
    }
  }

  private report(error: Error): void {
    if (this.options.onError) {
      // The host has said it wants these. Logging as well would duplicate
      // every error into a console they are already forwarding somewhere.
      this.safely(() => this.options.onError?.(error));
      return;
    }

    // Nobody is listening, so say it out loud. Without this, a widget that
    // cannot load its configuration -- a wrong id, an origin that is not on
    // the allowlist, a CSP that blocks `connect-src` -- simply never appears,
    // and the integrator has nothing at all to go on. Found by a browser test
    // that asserted the console said *something*; it said nothing.
    console.warn(
      `[AuraWidget] ${this.widgetId}: ${error.message}\n` +
        'The widget did not start. Check that the widget id is correct, that ' +
        "this page's origin is on the widget's allowed-origins list, and that " +
        'your Content-Security-Policy permits connect-src to the AUra API.',
    );
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;

    this.api.destroy();
    for (const teardown of this.teardowns.splice(0)) {
      try {
        teardown();
      } catch {
        // Keep going: one failed removal must not strand the rest.
      }
    }
    this.root.replaceChildren();
    // Remove the host element whether or not we created it. When mounted into
    // a caller's container we still created the inner div, so this never
    // removes a node the host page owns.
    this.host.remove();
    this.panel = this.log = this.live = null;
    this.transcript = null;
    this.input = null;
    this.launcher = null;
  }

  // ---- painting -------------------------------------------------------- //

  private paint(): void {
    const appearance = this.config!.appearance;
    this.host.setAttribute('data-aura-position', appearance.position);
    this.host.setAttribute('data-aura-theme', appearance.theme);

    const style = document.createElement('style');
    style.textContent = stylesheet(safeAccent(appearance.accent_colour) ?? DEFAULT_ACCENT);

    this.launcher = this.buildLauncher();

    // One polite live region for the whole widget, created once. Announcing a
    // reply by inserting a fresh `aria-live` node does not work: the region
    // has to already be in the accessibility tree when its contents change.
    this.live = el('div', 'sr');
    this.live.setAttribute('role', 'status');
    this.live.setAttribute('aria-live', 'polite');

    this.root.append(style, this.launcher, this.live);
  }

  private buildLauncher(): HTMLButtonElement {
    const appearance = this.config!.appearance;
    const button = el('button', 'launcher');
    button.type = 'button';
    button.lang = bcp47(this.language);

    const icon = safeImageUrl(appearance.launcher_icon_url);
    if (icon) {
      const img = el('img', 'launcher__icon');
      img.src = icon;
      // Decorative: the button's own label already names the action, and a
      // screen reader repeating "AU Bank logo, Ask AUra" is noise.
      img.alt = '';
      button.append(img);
    }
    button.append(
      el('span', undefined, appearance.launcher_label || t(this.language, 'launcher')),
    );
    button.setAttribute('aria-expanded', 'false');
    this.on(button, 'click', () => this.toggle());
    return button;
  }

  // ---- open / close ---------------------------------------------------- //

  open(): void {
    if (this.destroyed || this.open_ || !this.config) return;
    this.open_ = true;
    // `document.activeElement` is `<body>` whenever nothing in particular is
    // focused, and focusing the body on close leaves a keyboard user nowhere.
    // Remember a genuinely focused element, or nothing -- `close()` falls back
    // to the launcher, which is where the user almost always came from.
    const focused = this.root.activeElement ?? document.activeElement;
    this.returnFocusTo =
      focused && focused !== document.body && focused !== document.documentElement
        ? focused
        : null;

    this.panel = this.buildPanel();
    this.launcher!.setAttribute('aria-expanded', 'true');
    this.launcher!.setAttribute('aria-label', t(this.language, 'launcherOpen'));
    this.root.append(this.panel);

    // Focus the input, not the panel: a chat widget that opens with the
    // cursor already where you type saves a keystroke for everyone and a
    // whole navigation for a screen-reader user.
    this.input?.focus();

    // Open on the newest turn, not the oldest. The transcript survives the
    // rebuild, but a restored conversation that opens scrolled to the welcome
    // message looks exactly like one that was lost: the user sees their own
    // question and no answer, and has to scroll to find out otherwise.
    this.scroll();
  }

  close(): void {
    if (!this.open_) return;
    this.open_ = false;
    this.panel?.remove();
    this.panel = null;
    this.log = null;
    this.input = null;

    if (this.launcher) {
      this.launcher.setAttribute('aria-expanded', 'false');
      this.launcher.removeAttribute('aria-label');
    }
    // Return focus where it was. Leaving it on a removed node drops the
    // keyboard user at the top of the host page.
    const target = this.returnFocusTo ?? this.launcher;
    if (target instanceof HTMLElement && target.isConnected) target.focus();
    else this.launcher?.focus();
  }

  toggle(): void {
    if (this.open_) this.close();
    else this.open();
  }

  setLanguage(language: AuraLanguage): boolean {
    const wanted = knownLanguage(language);
    const available = (this.config?.appearance.available_languages ?? []).map(canonicalLanguage);
    if (!wanted || !available.includes(wanted)) return false;
    this.language = wanted;
    if (this.open_) {
      // Repaint the chrome. Existing turns keep the language they were
      // answered in, which is correct: a Hindi answer does not become an
      // English one because the picker moved.
      this.close();
      this.open();
    }
    return true;
  }

  // ---- the panel ------------------------------------------------------- //

  private buildPanel(): HTMLElement {
    const config = this.config!;
    const appearance = config.appearance;

    const panel = el('div', 'panel');
    panel.setAttribute('role', 'dialog');
    // `aria-modal` is deliberately NOT set. The widget does not trap focus:
    // it floats over a page the user may still want to read, and a dialog
    // that will not let you tab back to the host page is a keyboard trap.
    panel.setAttribute('aria-label', appearance.assistant_name || t(this.language, 'panelLabel'));
    panel.lang = bcp47(this.language);

    if (appearance.show_header) panel.append(this.buildHeader());

    this.log = el('div', 'log');
    this.log.setAttribute('role', 'log');
    panel.append(this.log);

    // Always shown, with a default when the tenant set no message: the
    // first thing a stranger sees should say what this is. The condition
    // here used to read `welcome_message || true`, which lint caught as the
    // dead branch it was.
    {
      const welcome = el('div', 'msg msg--assistant');
      welcome.append(
        el('p', 'msg__text', appearance.welcome_message || t(this.language, 'welcome')),
      );
      this.log.append(welcome);
    }

    if (appearance.suggested_questions.length) this.log.append(this.buildSuggestions());

    // Re-attached, not rebuilt. See the field's comment for why that matters.
    this.log.append(this.ensureTranscript());

    panel.append(this.buildComposer());
    panel.append(this.buildFooter());

    // Escape closes, from anywhere inside the panel.
    this.on(panel, 'keydown', (event) => {
      if ((event as KeyboardEvent).key === 'Escape') {
        event.stopPropagation();
        this.close();
      }
    });
    return panel;
  }

  private buildHeader(): HTMLElement {
    const appearance = this.config!.appearance;
    const header = el('div', 'header');

    const logo = safeImageUrl(appearance.logo_url);
    if (logo) {
      const img = el('img', 'header__logo');
      img.src = logo;
      img.alt = '';
      header.append(img);
    }

    header.append(
      el(
        'div',
        'header__name',
        appearance.assistant_name || t(this.language, 'assistantName'),
      ),
    );

    if (appearance.available_languages.length > 1) {
      const select = el('select', 'header__select');
      select.setAttribute('aria-label', t(this.language, 'languageLabel'));
      for (const raw of appearance.available_languages) {
        const value = canonicalLanguage(raw);
        const option = el('option', undefined, value === 'hi' ? 'हिंदी' : value === 'hi-latn' ? 'Hinglish' : 'English');
        option.value = value;
        if (value === this.language) option.selected = true;
        select.append(option);
      }
      this.on(select, 'change', () => this.setLanguage(select.value as AuraLanguage));
      header.append(select);
    }

    const close = el('button', 'header__close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', t(this.language, 'close'));
    this.on(close, 'click', () => this.close());
    header.append(close);
    return header;
  }

  private buildSuggestions(): HTMLElement {
    const group = el('div', 'suggestions');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', t(this.language, 'suggestionsLabel'));
    for (const question of this.config!.appearance.suggested_questions) {
      const button = el('button', undefined, question);
      button.type = 'button';
      this.on(button, 'click', () => {
        group.remove();
        void this.ask(question);
      });
      group.append(button);
    }
    return group;
  }

  private buildComposer(): HTMLElement {
    const form = el('form', 'composer');

    const input = el('textarea');
    input.rows = 1;
    input.setAttribute('aria-label', t(this.language, 'inputLabel'));
    input.placeholder = t(this.language, 'inputPlaceholder');
    // The server's own ceiling. Stopping at the same number here turns a 422
    // into a key that simply does not type.
    input.maxLength = 512;
    this.input = input;

    const submit = el('button', undefined, t(this.language, 'send'));
    submit.type = 'submit';

    // Enter sends, Shift+Enter inserts a newline. The opposite trips everyone
    // who has used any other chat product.
    this.on(input, 'keydown', (event) => {
      const key = event as KeyboardEvent;
      if (key.key === 'Enter' && !key.shiftKey) {
        key.preventDefault();
        form.requestSubmit();
      }
    });
    this.on(form, 'submit', (event) => {
      event.preventDefault();
      const question = input.value.trim();
      if (question) void this.ask(question);
    });

    form.append(input, submit);
    return form;
  }

  private buildFooter(): HTMLElement {
    const footer = el('div', 'footer');
    // The platform disclaimer, from the server, on every panel. There is no
    // configuration that removes it.
    footer.append(el('p', undefined, this.config!.disclaimer));
    const note = this.config!.appearance.footer_note;
    if (note) footer.append(el('p', undefined, note));
    return footer;
  }

  // ---- asking ---------------------------------------------------------- //

  /** The turn container, created once per instance and reused thereafter. */
  private ensureTranscript(): HTMLElement {
    if (!this.transcript) this.transcript = el('div', 'transcript');
    return this.transcript;
  }

  private announce(message: string): void {
    if (this.live) this.live.textContent = message;
  }

  private scroll(): void {
    if (this.log) this.log.scrollTop = this.log.scrollHeight;
  }

  private async ask(question: string): Promise<void> {
    if (this.busy || this.destroyed) return;

    // The transcript, not the log: a question asked and then closed on must
    // still have its answer waiting when the panel is reopened. Guarding on
    // `this.log` used to drop the answer of anyone who closed the panel while
    // it was still being written.
    const transcript = this.ensureTranscript();

    if (this.turnCount >= this.config!.max_messages) {
      transcript.append(el('p', 'error', t(this.language, 'limitReached')));
      this.scroll();
      return;
    }

    this.busy = true;
    if (this.input) {
      this.input.value = '';
      this.input.disabled = true;
    }

    transcript.append(renderUserTurn(question, this.language));
    const status = el('div', 'status');
    const statusText = el('span', undefined, t(this.language, 'thinking'));
    status.append(el('span', 'status__dot'), statusText);
    transcript.append(status);
    this.announce(t(this.language, 'thinking'));
    this.scroll();

    // The first question after the server has been idle pays for loading the
    // search model, which takes appreciably longer than a warm request. Going
    // quiet for that long reads as a hang, so the wait explains itself rather
    // than leaving the user guessing whether it is broken.
    const slow = window.setTimeout(() => {
      if (this.destroyed || !statusText.isConnected) return;
      statusText.textContent = t(this.language, 'thinkingSlow');
      this.announce(t(this.language, 'thinkingSlow'));
    }, SLOW_RESPONSE_MS);

    // Stable per attempt, so pressing Retry replays the stored answer rather
    // than asking the bank the same question twice.
    const clientMessageId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

    try {
      if (!this.conversationId) this.conversationId = await this.api.startConversation();
      // Sent exactly as the API spells it. This used to re-spell `hi-latn` as
      // `hi_latn` on the way out, on the strength of a wrong comment in
      // `i18n.ts`, and every Hinglish question came back a 422.
      const turn = await this.api.ask(
        this.conversationId,
        question,
        this.language,
        clientMessageId,
      );
      if (this.destroyed) return;

      status.remove();
      const node = renderAssistantTurn(
        turn.assistant.content,
        turn.assistant.response,
        this.language,
      );
      node.append(this.buildFeedback(turn.assistant.id));
      transcript.append(node);
      this.turnCount += 1;
      this.announce(`${t(this.language, 'newMessage')}: ${turn.assistant.content}`);
    } catch (error) {
      if (this.destroyed) return;
      status.remove();
      transcript.append(this.buildError(error as AuraApiError, question));
      this.report(error as Error);
    } finally {
      window.clearTimeout(slow);
      this.busy = false;
      if (this.input && !this.destroyed) {
        this.input.disabled = false;
        // Only refocus when the panel still has focus, so a user who clicked
        // away mid-answer is not yanked back into the box.
        if (this.open_ && this.root.activeElement === null) this.input.focus();
      }
      this.scroll();
    }
  }

  private buildError(error: AuraApiError, question: string): HTMLElement {
    const box = el('div', 'error');
    const kind = error instanceof AuraApiError ? error.kind : 'unknown';
    let message = t(this.language, ERROR_STRINGS[kind] ?? 'errorUnknown');

    if (kind === 'rate_limited' && error.retryAfter) {
      message = `${message} (${error.retryAfter}s)`;
    }
    box.append(el('p', undefined, message));

    // No retry for a rate limit or a configuration failure: one would hammer
    // the limiter, the other cannot succeed.
    if (kind !== 'rate_limited' && kind !== 'not_found' && kind !== 'unauthorised') {
      const retry = el('button', undefined, t(this.language, 'retry'));
      retry.type = 'button';
      this.on(retry, 'click', () => {
        box.remove();
        void this.ask(question);
      });
      box.append(retry);
    }
    // Errors are assertive: a user staring at a spinner that has silently
    // become an error message has no way to know it changed.
    this.announce(message);
    return box;
  }

  private buildFeedback(messageId: string): HTMLElement {
    const row = el('div', 'feedback');
    const note = el('span', 'feedback__note');

    const make = (helpful: boolean, key: StringKey): HTMLButtonElement => {
      const button = el('button', undefined, t(this.language, key));
      button.type = 'button';
      button.setAttribute('aria-pressed', 'false');
      this.on(button, 'click', () => {
        void (async () => {
          try {
            await this.api.sendFeedback(messageId, helpful);
            if (this.destroyed) return;
            button.setAttribute('aria-pressed', 'true');
            for (const other of row.querySelectorAll('button')) {
              if (other !== button) other.setAttribute('aria-pressed', 'false');
            }
            note.textContent = t(this.language, 'feedbackThanks');
          } catch (error) {
            if (this.destroyed) return;
            note.textContent = t(this.language, 'feedbackFailed');
            this.report(error as Error);
          }
        })();
      });
      return button;
    };

    row.append(make(true, 'helpful'), make(false, 'notHelpful'), note);
    return row;
  }
}
