import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { beforeAll, describe, expect, it } from 'vitest';

/**
 * Tests the built script-tag bundle, not the source.
 *
 * Every other test in this directory imports `src/`, so none of them can see
 * a defect introduced by the bundler. One was: with `build.lib` and a `name`,
 * rollup wrapped the output in `var AuraWidget = (function(exports){...})({})`
 * and that trailing assignment replaced the `window.AuraWidget` the bundle
 * had just set with rollup's module namespace. `window.AuraWidget.init` was
 * undefined on every real page. Auto-initialisation still worked, so nothing
 * failed visibly -- a browser test calling `destroyAll()` is what found it.
 *
 * These assertions are about the shape of the artefact a customer loads.
 */

const DIST = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  'dist',
  'aura.js',
);

const built = existsSync(DIST);

describe.skipIf(!built)('the built script-tag bundle', () => {
  let code = '';

  beforeAll(() => {
    code = readFileSync(DIST, 'utf8');
  });

  it('defines the public API on the global it claims to define', () => {
    // Run it the way a <script> tag would: top-level, in this realm.
    new Function(code).call(globalThis);

    const api = (globalThis as any).AuraWidget;

    expect(typeof api?.init, 'window.AuraWidget.init must be callable').toBe('function');
    expect(typeof api?.destroyAll).toBe('function');
    expect(typeof api?.count).toBe('number');
    // Not rollup's namespace object pretending to be the API.
    expect(api.AuraWidget).toBeUndefined();
    expect(api[Symbol.toStringTag]).toBeUndefined();
  });

  it('is a bare self-executing bundle that names no other global', () => {
    const before = new Set(Object.keys(globalThis));
    new Function(code).call(globalThis);
    const added = Object.keys(globalThis).filter((key) => !before.has(key));

    expect(added).toEqual([]);
    expect(code.startsWith('(function()'), code.slice(0, 60)).toBe(true);
  });

  it('ships no reference to a build-time secret or local path', () => {
    expect(code).not.toContain('AURA_WIDGET_SESSION_SECRET');
    expect(code).not.toMatch(/C:\\Users/i);
    expect(code).not.toContain('localhost:800');
  });
});
