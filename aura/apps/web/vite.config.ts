/**
 * Vite configuration.
 *
 * ## Why the dev server proxies `/api` instead of calling the backend directly
 *
 * Two backend facts make a direct browser -> API call unworkable in development,
 * and neither is ours to change (backend security logic is out of scope here):
 *
 * 1. The API's CORS middleware allows exactly two request headers —
 *    `Authorization` and `Content-Type` (`apps/api/app/main.py`). The
 *    development auth override needs `X-Aura-Test-Identity`,
 *    `X-Aura-Test-Issuer` and `X-Aura-Test-Secret`, which a browser is
 *    therefore forbidden to send cross-origin.
 * 2. Those headers carry a shared secret. Anything the browser sends is
 *    readable by the user, so the secret must never reach client code.
 *
 * Proxying solves both. The browser makes a same-origin request to the Vite
 * dev server (no CORS preflight at all), and the proxy — a Node process, not
 * shipped to the client — attaches the development identity headers.
 *
 * The secret is read from `AURA_DEV_AUTH_SECRET`, deliberately *without* a
 * `VITE_` prefix: Vite only inlines `VITE_*` variables into the bundle, so an
 * unprefixed name cannot leak into client code even by accident.
 *
 * In production this proxy does not exist. The app calls `VITE_API_BASE_URL`
 * directly and authenticates with a real `Authorization: Bearer` token, which
 * CORS does allow.
 */
import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type ProxyOptions } from 'vite'

import { createProxyErrorHandler } from './dev/proxy'

/**
 * Extra hostnames the dev server may answer for, from `AURA_DEV_TUNNEL_HOST`.
 *
 * Comma-separated, host only — no scheme, no port, no path. A wildcard is
 * refused rather than quietly narrowed, because the one thing an operator
 * might reach for under demo pressure is `*`, and a dev server that answers
 * for every hostname is reachable by any page that can resolve it.
 */
function allowedTunnelHosts(env: Record<string, string>): string[] {
  const raw = (env.AURA_DEV_TUNNEL_HOST || '').trim()
  if (!raw) return []

  return raw
    .split(',')
    .map((host) => host.trim())
    .filter(Boolean)
    .map((host) => {
      if (host === '*' || host === 'true' || host === 'all' || host.startsWith('*.')) {
        throw new Error(
          `AURA_DEV_TUNNEL_HOST rejects wildcards, got ${JSON.stringify(host)}. ` +
            'Name the exact tunnel hostname, e.g. aura-demo.trycloudflare.com',
        )
      }
      if (host.includes('://') || host.includes('/')) {
        throw new Error(
          `AURA_DEV_TUNNEL_HOST wants a bare hostname, got ${JSON.stringify(host)}. ` +
            'Drop the scheme and any path: aura-demo.trycloudflare.com',
        )
      }
      return host
    })
}

/** Build the dev-only proxy that injects the local auth-override identity. */
function devAuthProxy(env: Record<string, string>): Record<string, ProxyOptions> {
  const target = env.AURA_API_URL || 'http://localhost:8000'

  // A typo here is otherwise only discoverable by reading proxy internals, so
  // fail at startup rather than turning every API call into a runtime error.
  try {
    new URL(target)
  } catch {
    throw new Error(
      `AURA_API_URL is not a valid URL: ${JSON.stringify(target)}. ` +
        'Expected something like http://localhost:8000',
    )
  }

  // Server-side only. Absent -> the proxy still forwards, the API answers 401,
  // and the UI shows its authentication-required state. That is the honest
  // outcome; silently faking a session would hide a misconfigured backend.
  const secret = env.AURA_DEV_AUTH_SECRET || ''
  const identity = env.AURA_DEV_AUTH_IDENTITY || 'dev-user'
  const issuer = env.AURA_DEV_AUTH_ISSUER || 'https://dev.local'

  return {
    '/api': {
      target,
      changeOrigin: true,
      configure: (proxy) => {
        proxy.on('proxyReq', (proxyReq) => {
          if (!secret) return
          // Never logged, never returned to the browser.
          proxyReq.setHeader('X-Aura-Test-Secret', secret)
          proxyReq.setHeader('X-Aura-Test-Identity', identity)
          proxyReq.setHeader('X-Aura-Test-Issuer', issuer)
        })

        // Without this, an unreachable backend becomes a bodiless 500 that the
        // UI reports as an unexpected application error. See `dev/proxy.ts`.
        proxy.on('error', createProxyErrorHandler(target))
      },
    },
  }
}

export default defineConfig(({ mode }) => {
  // `''` prefix loads every variable, including unprefixed ones. They stay in
  // this Node process; only `VITE_*` reach the client bundle.
  const env = loadEnv(mode, process.cwd(), '')

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      port: 5173,
      // 5173 is in the backend's AURA_CORS_ORIGINS allowlist. Letting Vite
      // silently pick 5174 when the port is busy would produce a confusing
      // CORS failure for any non-proxied call, so fail loudly instead.
      strictPort: true,
      // Vite rejects any request whose Host header it does not recognise, which
      // is what stops a stranger's page from using a developer's dev server as
      // a DNS-rebinding target. A tunnel (Cloudflare Tunnel, ngrok) arrives
      // under exactly such a Host, so a demo over one answers
      // `403 Blocked request` until its domain is named here.
      //
      // Named explicitly, one domain per run, and empty by default. `true` and
      // `'all'` are both accepted by Vite and both disable the check entirely;
      // neither is offered here, because "it works now" is a bad reason to
      // leave a dev server answering for any hostname on the internet.
      allowedHosts: allowedTunnelHosts(env),
      proxy: devAuthProxy(env),
    },
    build: {
      outDir: 'dist',
      // Not in production. A published source map hands over the readable
      // frontend source — every route, API shape and client-side check — to
      // anyone who opens devtools. It contains no secrets (nothing but
      // `VITE_*` reaches the bundle, and a Clerk secret key is rejected at
      // startup), so this is reconnaissance rather than disclosure, but there
      // is no reason to serve it.
      //
      // `'hidden'` rather than `false` for staging and dev builds: the map is
      // still emitted for an error reporter to consume, just not referenced
      // from the bundle.
      sourcemap: mode === 'production' ? false : 'hidden',
    },
    test: {
      globals: true,
      environment: 'jsdom',
      setupFiles: ['./vitest.setup.ts'],
      css: false,
      restoreMocks: true,
    },
  }
})
