/**
 * Public types for the embeddable AUra widget.
 *
 * Two configuration objects exist and the split is deliberate.
 *
 * `AuraWidgetOptions` is what the host page supplies: where to mount, which
 * widget, which API. It is small on purpose — a host page should not be able
 * to describe the assistant's behaviour, only where to put it.
 *
 * `WidgetAppearance` comes back **from the server**, from the registration the
 * tenant made. The host page cannot override it. That is what stops a page
 * that embeds somebody else's widget id from restyling the assistant into
 * something that looks like it says different things.
 *
 * Neither type has a field for citations, grounding, abstention or the
 * disclaimer. Those are not configurable anywhere in this system; see
 * `apps/api/app/schemas/widget.py`.
 */

/** The three languages AUra answers in. BCP-47 on the wire. */
export type AuraLanguage = 'en' | 'hi' | 'hi-latn';

export type AuraTheme = 'light' | 'dark' | 'auto';
export type AuraPosition = 'bottom-right' | 'bottom-left';

/** Server-owned presentation, delivered by `GET /widget/{id}/config`. */
export interface WidgetAppearance {
  theme: AuraTheme;
  accent_colour: string | null;
  position: AuraPosition;
  assistant_name: string | null;
  welcome_message: string | null;
  launcher_label: string | null;
  logo_url: string | null;
  launcher_icon_url: string | null;
  show_header: boolean;
  footer_note: string | null;
  start_open: boolean;
  default_language: string;
  available_languages: string[];
  suggested_questions: string[];
}

export interface WidgetPublicConfig {
  widget_id: string;
  appearance: WidgetAppearance;
  /** Platform-enforced. Rendered on every panel; not switchable. */
  disclaimer: string;
  max_messages: number;
}

/** What the host page passes to `AuraWidget.init`. */
export interface AuraWidgetOptions {
  /** The embed id from the AUra dashboard. Public, not a secret. */
  widgetId: string;
  /** Origin of the AUra API, e.g. `https://api.example.com`. */
  apiBaseUrl: string;
  /**
   * Where to mount. A CSS selector or an element.
   *
   * Omit it and the widget appends its own host element to `document.body`
   * and floats, which is what the script-tag integration wants. Supply one
   * and it mounts inside, which is what a React or single-page host wants.
   */
  container?: string | HTMLElement;
  /**
   * Starting language. Must be one the tenant enabled, or it is ignored in
   * favour of their default — a host page cannot switch the assistant into a
   * language the tenant did not turn on.
   */
  language?: AuraLanguage;
  /** Open the panel immediately. Overrides the server's `start_open`. */
  startOpen?: boolean;
  /** Called once the config has loaded and the launcher is on the page. */
  onReady?: (config: WidgetPublicConfig) => void;
  /** Called for every error the widget handles, for host-page telemetry. */
  onError?: (error: Error) => void;
}

export interface AuraCitation {
  document_title: string | null;
  source_url: string | null;
  section_title: string | null;
  page_number: number | null;
  effective_date: string | null;
  /**
   * The document's own filename. Sent by the API alongside the fields above
   * and declared here because it is the only non-invented thing left to label
   * a citation with when `document_title` is null, which for the current
   * corpus is most of them. Optional so that a stored turn from before this
   * was read still parses.
   */
  document_filename?: string | null;
  /**
   * Which of the fields above the server could not fill, named by the server
   * rather than inferred from nulls here. The widget says so next to the
   * citation instead of quietly showing a filename as if it were a title.
   */
  missing_fields?: string[] | null;
}

export interface AuraClaim {
  text: string;
  citations: AuraCitation[];
  aspect: string | null;
  verbatim: boolean;
  /**
   * True when the quoted sentence stops mid-way: it spanned a chunk boundary
   * and only the retrieved part is here.
   *
   * Optional because an older API will not send it, and because the widget is
   * embedded on third-party pages that may be pinned to an older version for
   * a long time. Show an indicator when it is true; never complete the
   * sentence.
   */
  continues_in_source?: boolean;
  /**
   * True when the quoted sentence starts mid-way, for the same reason at the
   * other end of the chunk. Optional on the same terms.
   */
  continues_from_source?: boolean;
}

export interface AuraConflict {
  subject: string;
  explanation: string;
  claims: AuraClaim[];
  date_separated: boolean;
}

export interface AuraAnswer {
  state: string;
  text: string;
  claims: AuraClaim[];
  language: string;
  conflicts: AuraConflict[];
  unanswered_aspects: string[];
  limitations: string[];
}

export interface AuraComparisonCell {
  product: string;
  value: string | null;
}

export interface AuraComparisonRow {
  attribute: string;
  values: AuraComparisonCell[];
}

export interface AuraAssistantResponse {
  question: string;
  intent: string;
  status: string;
  message: string;
  notes: string[];
  answer: AuraAnswer | null;
  official_urls: string[];
  comparison: AuraComparisonRow[];
  products: string[];
  unresolved_reference: boolean;
}

export interface AuraTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  response: AuraAssistantResponse | null;
}

/** The handle returned by `init`. */
export interface AuraWidgetInstance {
  open(): void;
  close(): void;
  toggle(): void;
  /** Switch language, if the tenant enabled it. Returns whether it applied. */
  setLanguage(language: AuraLanguage): boolean;
  /** Remove every node, listener, timer and in-flight request. */
  destroy(): void;
  readonly isOpen: boolean;
  readonly widgetId: string;
}
