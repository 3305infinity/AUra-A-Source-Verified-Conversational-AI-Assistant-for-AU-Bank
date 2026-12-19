import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  // `.vite` is Vite's dependency pre-bundle cache — 8.7 MB of generated,
  // already-bundled third-party code. It is gitignored, but ESLint's flat
  // config does not read .gitignore, so without naming it here `eslint .`
  // reports errors inside react-router-dom's bundle and exits non-zero. A lint
  // command that cannot pass on a clean tree is one people stop running.
  { ignores: ['dist', 'coverage', 'node_modules', '.vite'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': [
        'warn',
        { allowConstantExport: true },
      ],
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],
      // An empty catch is used deliberately where a failure is genuinely not
      // actionable (localStorage in private mode, URL parsing). Each one
      // carries a comment saying why.
      'no-empty': ['error', { allowEmptyCatch: true }],
    },
  },
  {
    // Node context, not browser.
    files: ['vite.config.ts', 'eslint.config.js', 'dev/**/*.ts'],
    languageOptions: { globals: globals.node },
  },
)
