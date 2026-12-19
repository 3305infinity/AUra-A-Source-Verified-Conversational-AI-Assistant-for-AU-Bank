/**
 * Two builds from one source tree.
 *
 * `aura-widget.js` / `.cjs` are the npm package: ESM and CommonJS, externals
 * respected, `sideEffects: false` in package.json so a bundler can tree-shake
 * anything the host does not import.
 *
 * `aura.js` is the script-tag build: a single self-executing file that
 * defines `window.AuraWidget` and auto-initialises from its own data
 * attributes. It is what goes on a CDN behind an immutable versioned path.
 *
 * There are no runtime dependencies to externalise -- the widget imports
 * nothing but the DOM -- which is the point. A customer's page pays for this
 * file and nothing else.
 */
import { defineConfig } from 'vite';

export default defineConfig(({ mode }) => {
  const iife = mode === 'iife';
  return {
    build: {
      target: 'es2019',
      emptyOutDir: !iife,
      sourcemap: true,
      minify: 'esbuild',
      // The script-tag build deliberately does NOT go through `build.lib`.
      //
      // `lib` requires a `name` for an iife, and rollup then wraps the bundle
      // in `var AuraWidget = (function(exports){...})({})`. That top-level
      // assignment runs *after* the bundle body, so it overwrote the
      // `window.AuraWidget` the bundle had just set with rollup's module
      // namespace object -- `window.AuraWidget.init` was undefined and
      // `AuraWidget.AuraWidget.init` was the real thing. Auto-initialisation
      // still worked, which is why the jsdom suite never saw it; the browser
      // suite did, on the first `destroyAll()` call.
      //
      // Driving rollup directly gives a bare `(function(){...})();` with no
      // name, so the only global is the one `src/iife.ts` assigns itself --
      // which is also what makes its refuse-to-overwrite guard meaningful.
      lib: iife
        ? false
        : {
            entry: 'src/index.ts',
            name: 'AuraWidget',
            formats: ['es', 'cjs'],
            fileName: (format) =>
              format === 'es' ? 'aura-widget.js' : 'aura-widget.cjs',
          },
      rollupOptions: iife
        ? {
            external: [],
            input: 'src/iife.ts',
            output: {
              format: 'iife',
              entryFileNames: 'aura.js',
              inlineDynamicImports: true,
            },
          }
        : { external: [] },
    },
    test: {
      environment: 'jsdom',
      globals: true,
      include: ['src/__tests__/**/*.test.ts'],
      setupFiles: ['src/__tests__/setup.ts'],
    },
  };
});
