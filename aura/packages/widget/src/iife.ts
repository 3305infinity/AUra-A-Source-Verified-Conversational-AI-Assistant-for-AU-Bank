/**
 * The script-tag build's entry point.
 *
 * Namespace discipline
 * --------------------
 * Request X §1A asks the widget not to pollute the host page's global
 * namespace. Exactly one global is defined, `window.AuraWidget`, and it is
 * the same object the npm package exports.
 *
 * If something already owns that name the script **refuses to overwrite it**
 * and warns instead. Clobbering an existing global is how two scripts on one
 * page break each other in a way nobody can diagnose from the outside, and a
 * banking page is exactly the kind of page that already has five vendor
 * scripts on it.
 *
 * Auto-initialisation
 * -------------------
 * A `data-aura-widget` attribute on the script tag mounts a widget with no
 * further code, which is what the paste-one-snippet integration wants. The
 * API base URL defaults to the origin the script itself was served from,
 * because that is nearly always right and saves an attribute that integrators
 * otherwise get wrong.
 *
 * Calling `AuraWidget.init` explicitly afterwards is still supported and
 * creates a second, independent instance -- it does not reconfigure the first
 * one. Re-initialisation producing a duplicate launcher is the §4 failure
 * this documents rather than hides: `init` means "make one", and a host that
 * wants exactly one should hold the handle it was given.
 */

import { AuraWidget } from './index';
import type { AuraLanguage } from './types';

declare global {
  interface Window {
    AuraWidget?: typeof AuraWidget;
  }
}

function currentScript(): HTMLScriptElement | null {
  if (document.currentScript instanceof HTMLScriptElement) return document.currentScript;
  // `currentScript` is null for a module script or a dynamically inserted
  // one. Fall back to the last script carrying the attribute we care about.
  const tagged = document.querySelectorAll<HTMLScriptElement>('script[data-aura-widget]');
  return tagged.length ? tagged[tagged.length - 1] : null;
}

function autoInit(script: HTMLScriptElement): void {
  const widgetId = script.dataset.auraWidget;
  if (!widgetId) return;

  const apiBaseUrl =
    script.dataset.auraApi ??
    (() => {
      try {
        return new URL(script.src, window.location.href).origin;
      } catch {
        return window.location.origin;
      }
    })();

  try {
    AuraWidget.init({
      widgetId,
      apiBaseUrl,
      language: script.dataset.auraLanguage as AuraLanguage | undefined,
      container: script.dataset.auraContainer,
      startOpen: script.dataset.auraOpen === 'true' ? true : undefined,
    });
  } catch (error) {
    // Auto-init failure must not throw out of a script tag: an uncaught
    // exception at the top level of a third-party script is attributed to
    // the host page and can stop *their* inline scripts from running.
    console.warn('[AuraWidget] auto-initialisation failed:', (error as Error).message);
  }
}

const script = currentScript();

if (window.AuraWidget && window.AuraWidget !== AuraWidget) {
  console.warn(
    '[AuraWidget] window.AuraWidget is already defined by something else. ' +
      'The AUra widget has not overwritten it and did not initialise.',
  );
} else {
  window.AuraWidget = AuraWidget;
  if (script) {
    // `DOMContentLoaded` has usually fired by the time a deferred script
    // runs, but not for a synchronous tag in `<head>`; mounting into a body
    // that does not exist yet throws.
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => autoInit(script), { once: true });
    } else {
      autoInit(script);
    }
  }
}

// Deliberately no exports.
//
// This entry point exists for its side effect: it assigns exactly one global
// and auto-initialises. Exporting anything would make rollup wrap the bundle
// in a named `var AuraWidget = (...)()`, whose assignment lands after the
// body and replaces the global above with a module namespace object. The npm
// entry point is `src/index.ts`; this file is only ever a `<script src>`.
