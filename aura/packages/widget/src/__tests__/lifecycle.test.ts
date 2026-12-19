/**
 * Initialisation, teardown and multiple instances.
 *
 * These drive the real `Widget` against a fake `fetch`. The DOM assertions
 * are on the shadow root, which is where the widget actually lives.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuraWidget } from '../index';
import { AuraConfigError } from '../config';
import { API, WIDGET_ID, config, mockApi, settle, shadow } from './fixtures';

let api: ReturnType<typeof mockApi>;

beforeEach(() => {
  api = mockApi();
});

afterEach(() => {
  AuraWidget.destroyAll();
  api.restore();
  document.body.replaceChildren();
});

describe('init', () => {
  it('mounts a launcher inside a shadow root', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    const host = document.querySelector('[data-aura-widget]');
    expect(host).not.toBeNull();
    expect(host!.shadowRoot).not.toBeNull();
    expect(shadow().querySelector('.launcher')).not.toBeNull();
  });

  it('puts nothing in the light DOM beyond the single host element', async () => {
    // The host page's own DOM must be left alone apart from one node. This is
    // what "does not interfere with the host page" means concretely.
    const marker = document.createElement('p');
    marker.textContent = 'host content';
    document.body.append(marker);

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    expect(document.body.children).toHaveLength(2);
    expect(marker.textContent).toBe('host content');
    // No stylesheet leaked into the host document.
    expect(document.head.querySelector('style')).toBeNull();
  });

  it('returns a handle synchronously, before the config has loaded', () => {
    // A React effect must be able to return a cleanup on the same tick.
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    expect(widget.widgetId).toBe(WIDGET_ID);
    expect(typeof widget.destroy).toBe('function');
  });

  it('mounts into a supplied container', async () => {
    const container = document.createElement('div');
    container.id = 'aura-container';
    document.body.append(container);

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, container: '#aura-container' });
    await settle();

    expect(container.querySelector('[data-aura-widget]')).not.toBeNull();
    expect(
      container.querySelector('[data-aura-widget]')!.getAttribute('data-aura-inline'),
    ).toBe('true');
  });

  it('opens immediately when asked', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    expect(shadow().querySelector('.panel')).not.toBeNull();
  });

  it('removes itself when the configuration cannot be loaded', async () => {
    // A launcher that opens onto a permanent error invites a customer to ask
    // a bank a question and then silently fails to deliver it.
    api.restore();
    api = mockApi({ fail: { '/config': 404 } });
    const onError = vi.fn();

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, onError });
    await settle();

    expect(document.querySelector('[data-aura-widget]')).toBeNull();
    expect(onError).toHaveBeenCalledOnce();
  });
});

describe('configuration validation', () => {
  it.each([
    ['missing widgetId', { apiBaseUrl: API }],
    ['short widgetId', { widgetId: 'abc', apiBaseUrl: API }],
    ['widgetId with a slash', { widgetId: 'abcdefghijkl/mnopqrstuvwx', apiBaseUrl: API }],
    ['missing apiBaseUrl', { widgetId: WIDGET_ID }],
    ['relative apiBaseUrl', { widgetId: WIDGET_ID, apiBaseUrl: '/api' }],
    ['javascript apiBaseUrl', { widgetId: WIDGET_ID, apiBaseUrl: 'javascript:alert(1)' }],
    ['unknown language', { widgetId: WIDGET_ID, apiBaseUrl: API, language: 'fr' }],
    ['non-function onReady', { widgetId: WIDGET_ID, apiBaseUrl: API, onReady: 'x' }],
  ])('throws for %s', (_label, options) => {
    expect(() => AuraWidget.init(options as never)).toThrow(AuraConfigError);
  });

  it('throws a message naming the field, not a generic failure', () => {
    // An integrator reads this in a console on their own site, with no access
    // to AUra's source.
    expect(() => AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: 'nope' } as never)).toThrow(
      /apiBaseUrl must be an absolute URL/,
    );
  });

  it('throws when the container selector matches nothing', () => {
    expect(() =>
      AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, container: '#absent' }),
    ).toThrow(/matched no element/);
  });
});

describe('destroy', () => {
  it('removes the host element entirely', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    expect(document.querySelector('[data-aura-widget]')).not.toBeNull();

    widget.destroy();

    expect(document.querySelector('[data-aura-widget]')).toBeNull();
    expect(AuraWidget.count).toBe(0);
  });

  it('is idempotent', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    widget.destroy();
    expect(() => widget.destroy()).not.toThrow();
  });

  it('removes its listeners, so a later click cannot reopen it', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    const launcher = shadow().querySelector('.launcher') as HTMLButtonElement;

    widget.destroy();
    launcher.click();

    expect(widget.isOpen).toBe(false);
    expect(document.querySelector('[data-aura-widget]')).toBeNull();
  });

  it('leaves the host page untouched', async () => {
    const marker = document.createElement('p');
    document.body.append(marker);

    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    widget.destroy();

    expect(document.body.children).toHaveLength(1);
    expect(document.body.firstElementChild).toBe(marker);
  });

  it('does not remove a container the host page owns', async () => {
    const container = document.createElement('div');
    container.id = 'mount';
    document.body.append(container);

    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, container });
    await settle();
    widget.destroy();

    expect(container.isConnected).toBe(true);
    expect(container.children).toHaveLength(0);
  });
});

describe('multiple instances', () => {
  it('two widgets mount independently', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    expect(document.querySelectorAll('[data-aura-widget]')).toHaveLength(2);
    expect(AuraWidget.count).toBe(2);
  });

  it('destroying one leaves the other working', async () => {
    const first = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    const second = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    first.destroy();
    second.open();

    expect(document.querySelectorAll('[data-aura-widget]')).toHaveLength(1);
    expect(second.isOpen).toBe(true);
  });

  it('each instance opens its own session and conversation', async () => {
    // Two visitors on one page must not share a thread. The server backs each
    // session with its own synthetic tenant; this asserts the widget actually
    // asks for two.
    const first = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    const second = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    first.open();
    second.open();
    await settle();

    const roots = Array.from(document.querySelectorAll('[data-aura-widget]'));
    for (const host of roots) {
      const input = host.shadowRoot!.querySelector('textarea') as HTMLTextAreaElement;
      input.value = 'What is the annual fee?';
      host.shadowRoot!.querySelector('form')!.dispatchEvent(
        new Event('submit', { bubbles: true, cancelable: true }),
      );
    }
    await settle(12);

    const sessions = api.calls.filter((call) => call.endsWith('/session'));
    const conversations = api.calls.filter((call) => call.endsWith('/conversations'));
    expect(sessions).toHaveLength(2);
    expect(conversations).toHaveLength(2);
  });

  it('a second init does not reconfigure the first', async () => {
    const first = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    expect(first.isOpen).toBe(true);
    expect(AuraWidget.count).toBe(2);
  });
});

describe('host page interference', () => {
  it('a throwing onReady callback does not break the widget', async () => {
    // The host's bug must not become ours.
    const widget = AuraWidget.init({
      widgetId: WIDGET_ID,
      apiBaseUrl: API,
      onReady: () => {
        throw new Error('host page exploded');
      },
    });
    await settle();

    widget.open();
    expect(widget.isOpen).toBe(true);
  });

  it('a throwing onError callback does not break the widget', async () => {
    api.restore();
    api = mockApi({ fail: { '/config': 500 } });

    expect(() =>
      AuraWidget.init({
        widgetId: WIDGET_ID,
        apiBaseUrl: API,
        onError: () => {
          throw new Error('host handler exploded');
        },
      }),
    ).not.toThrow();
    await settle();
  });

  it('host CSS does not reach into the shadow root', async () => {
    const hostile = document.createElement('style');
    hostile.textContent = 'button { display: none !important; }';
    document.head.append(hostile);

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    // jsdom does not cascade across a shadow boundary any more than a browser
    // does; what this asserts is that the widget's buttons are real nodes in
    // a separate tree the host stylesheet does not select.
    const launcher = shadow().querySelector('.launcher');
    expect(launcher).not.toBeNull();
    expect(document.querySelector('.launcher')).toBeNull();

    hostile.remove();
  });
});

describe('language', () => {
  it('ignores a language the tenant did not enable', async () => {
    api.restore();
    api = mockApi({ configBody: config({ available_languages: ['en'], default_language: 'en' }) });

    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, language: 'hi' });
    await settle();

    expect(widget.setLanguage('hi')).toBe(false);
  });

  it('switches to an enabled language', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    expect(widget.setLanguage('hi')).toBe(true);
    expect(shadow().querySelector('.panel')!.getAttribute('lang')).toBe('hi');
  });
});

describe('a failure the host has not subscribed to', () => {
  /**
   * A widget that cannot start removes itself. Without a word in the console
   * the integrator is left with a blank corner of their page and no reason --
   * a wrong id, an origin that is not on the allowlist and a CSP that blocks
   * `connect-src` all look identical. A browser test asserted the console
   * said something; it said nothing at all.
   */
  it('warns in the console naming the three things that cause it', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    api.restore();
    api = mockApi({ fail: { '/config': 500 } });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    const said = warn.mock.calls.flat().join(' ');
    expect(said).toContain('AuraWidget');
    expect(said).toContain('widget id');
    expect(said).toContain('origin');
    expect(said).toContain('connect-src');
    warn.mockRestore();
  });

  it('stays quiet when the host passed an onError handler', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const onError = vi.fn();
    api.restore();
    api = mockApi({ fail: { '/config': 500 } });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, onError });
    await settle();

    expect(onError).toHaveBeenCalledTimes(1);
    // Reporting it twice would duplicate it into a console the host is
    // already forwarding somewhere.
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });
});
