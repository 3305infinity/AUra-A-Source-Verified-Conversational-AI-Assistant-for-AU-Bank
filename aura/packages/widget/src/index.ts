/**
 * `@aura-banking/widget` — the npm entry point.
 *
 * The API is intentionally the same object the script-tag build exposes as
 * `window.AuraWidget`, so documentation, examples and support answers are
 * identical for both integrations. There is one API with two deliveries, not
 * two APIs.
 *
 * ```ts
 * import { AuraWidget } from '@aura-banking/widget';
 *
 * const widget = AuraWidget.init({
 *   container: '#aura-container',
 *   widgetId: 'YOUR_WIDGET_ID',
 *   apiBaseUrl: 'https://api.example.com',
 *   language: 'en',
 * });
 *
 * widget.destroy();
 * ```
 *
 * `init` is synchronous and returns a handle immediately; configuration
 * loading continues in the background. That matters for a React effect, which
 * must be able to return a cleanup function on the same tick — an async init
 * would mean an unmount racing a mount, and a widget whose teardown runs
 * before its DOM exists.
 */

import { Widget } from './widget';
import type { AuraWidgetInstance, AuraWidgetOptions } from './types';

export type {
  AuraAnswer,
  AuraAssistantResponse,
  AuraCitation,
  AuraClaim,
  AuraComparisonCell,
  AuraComparisonRow,
  AuraConflict,
  AuraLanguage,
  AuraPosition,
  AuraTheme,
  AuraTurn,
  AuraWidgetInstance,
  AuraWidgetOptions,
  WidgetAppearance,
  WidgetPublicConfig,
} from './types';
export { AuraConfigError } from './config';
export { AuraApiError, type AuraErrorKind } from './api';

/**
 * Every live instance, so `destroyAll` can reach them.
 *
 * Deliberately not keyed by widget id: two instances of the same widget on
 * one page is a supported arrangement (a floating launcher and an inline
 * panel, say), and keying by id would silently drop one.
 */
const instances = new Set<Widget>();

// Named export only. Mixing a default export with named ones makes a
// CommonJS consumer write `require('@aura-banking/widget').default`, which is
// a papercut nobody expects from a library this small.
export const AuraWidget = {
  /**
   * Mount a widget. Returns a handle synchronously.
   *
   * Throws `AuraConfigError` for bad options -- loudly and immediately,
   * because a misconfigured widget that fails silently is the most expensive
   * thing to debug from a customer's side. Network and server failures are
   * *not* thrown: they arrive at `onError` and the widget removes itself.
   */
  init(options: AuraWidgetOptions): AuraWidgetInstance {
    const widget = new Widget(options);
    instances.add(widget);

    // Configuration loads in the background. A widget that fails to load its
    // config destroys itself, so drop it from the registry either way rather
    // than leaving the set holding a dead instance.
    void widget.start().finally(() => {
      if (widget.isDestroyed) instances.delete(widget);
    });

    // Wrap `destroy` so the registry cannot leak an instance the caller has
    // already torn down.
    const handle: AuraWidgetInstance = {
      open: () => widget.open(),
      close: () => widget.close(),
      toggle: () => widget.toggle(),
      setLanguage: (language) => widget.setLanguage(language),
      destroy: () => {
        instances.delete(widget);
        widget.destroy();
      },
      get isOpen() {
        return widget.isOpen;
      },
      get widgetId() {
        return widget.widgetId;
      },
    };
    return handle;
  },

  /** Tear down every instance. For a host page unloading a whole view. */
  destroyAll(): void {
    for (const widget of instances) widget.destroy();
    instances.clear();
  },

  /** Number of live instances. Useful in tests and for host-page diagnostics. */
  get count(): number {
    return instances.size;
  },
};
