// Flat config (ESLint 9). The package declared a `lint` script and the
// dependencies to run it, but shipped no configuration, so `npm run lint`
// failed rather than linting anything.
import js from '@eslint/js';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: ['dist/**', 'node_modules/**', 'test-results/**', 'playwright-report/**'],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.ts'],
    languageOptions: {
      globals: { ...globals.browser },
    },
    rules: {
      // The widget talks to an API whose response shapes are declared in
      // `types.ts`; casts at that boundary are deliberate and reviewed.
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-non-null-assertion': 'off',
      eqeqeq: ['error', 'always'],
      'no-console': ['error', { allow: ['warn', 'error'] }],
      // The one rule that matters most here: the widget renders untrusted
      // text onto someone else's page and must never do it through HTML.
      'no-restricted-properties': [
        'error',
        {
          object: 'document',
          property: 'write',
          message: 'The widget never writes HTML.',
        },
      ],
      'no-restricted-syntax': [
        'error',
        {
          selector:
            "MemberExpression[property.name=/^(innerHTML|outerHTML|insertAdjacentHTML)$/]",
          message:
            'Use createElement and textContent. Rendering configuration or an answer ' +
            'through innerHTML is how a citation URL becomes script execution.',
        },
      ],
    },
  },
  {
    files: ['**/__tests__/**/*.ts', 'e2e/**/*.ts', '*.config.ts', '**/*.mjs'],
    languageOptions: {
      globals: { ...globals.node },
    },
    rules: {
      'no-restricted-syntax': 'off',
      '@typescript-eslint/no-unused-expressions': 'off',
    },
  },
);
