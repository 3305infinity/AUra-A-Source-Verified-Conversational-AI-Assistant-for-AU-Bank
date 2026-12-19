/**
 * React integration.
 *
 * The important detail is the cleanup. `init` is synchronous and returns a
 * handle on the same tick, so the effect can return `widget.destroy` directly.
 * An async init would mean React's cleanup could run before the widget's DOM
 * existed, and a Strict Mode double-invoke would leave a second launcher on
 * the page.
 *
 * The dependency array is `[widgetId, apiBaseUrl]` and not `[]`: changing
 * either must tear the old widget down and mount a new one, because neither
 * can be changed on a live instance.
 */

import { useEffect, useRef } from 'react';
import { AuraWidget, type AuraWidgetInstance } from '@aura-banking/widget';

interface Props {
  widgetId: string;
  apiBaseUrl: string;
  /** Mount inline rather than floating. */
  inline?: boolean;
}

export function AuraAssistant({ widgetId, apiBaseUrl, inline = false }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const widget = useRef<AuraWidgetInstance | null>(null);

  useEffect(() => {
    if (inline && !container.current) return;

    widget.current = AuraWidget.init({
      widgetId,
      apiBaseUrl,
      ...(inline && container.current ? { container: container.current } : {}),
      onError: (error) => {
        // Route into whatever the host app already uses. The widget has
        // already handled the error for the user; this is for your telemetry.
        console.warn('[AUra]', error.message);
      },
    });

    return () => {
      widget.current?.destroy();
      widget.current = null;
    };
  }, [widgetId, apiBaseUrl, inline]);

  // A floating widget appends itself to <body>, so there is nothing to render.
  return inline ? <div ref={container} style={{ height: 560 }} /> : null;
}

/** Driving the widget from host-page UI. */
export function AskAboutFees({ widgetId, apiBaseUrl }: Props) {
  const widget = useRef<AuraWidgetInstance | null>(null);

  useEffect(() => {
    widget.current = AuraWidget.init({ widgetId, apiBaseUrl });
    return () => widget.current?.destroy();
  }, [widgetId, apiBaseUrl]);

  return (
    <button type="button" onClick={() => widget.current?.open()}>
      Questions about fees?
    </button>
  );
}
