/**
 * jsdom does not implement everything the widget touches.
 *
 * Only genuinely missing browser APIs are shimmed here. Nothing belonging to
 * the widget is stubbed: these tests drive the real `Widget`, the real
 * renderer and the real API client, with only `fetch` replaced per test so
 * the responses are controlled.
 */

// jsdom has no layout, so scrolling is a no-op rather than an error.
if (!('scrollTo' in Element.prototype)) {
  Element.prototype.scrollTo = () => {};
}

// `requestSubmit` landed in jsdom late; the composer relies on it.
if (!HTMLFormElement.prototype.requestSubmit) {
  HTMLFormElement.prototype.requestSubmit = function requestSubmit(this: HTMLFormElement) {
    this.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  };
}

// `matchMedia` is used by the stylesheet only, but jsdom throws without it
// when anything queries it.
if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as typeof window.matchMedia;
}
