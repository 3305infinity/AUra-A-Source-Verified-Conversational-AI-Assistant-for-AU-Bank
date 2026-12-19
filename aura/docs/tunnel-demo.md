# Demonstrating AUra over a tunnel

**Status:** configuration documented and verified locally. **No tunnel has been
launched from this machine, and none should be without the owner's explicit
approval** — a tunnel publishes a development server, its database and whatever
corpus is loaded to anyone holding the URL.

Read §5 before starting one.

---

## 1. What you actually need to expose

One port: **the frontend, 5173.**

The browser's API base URL defaults to `/api`
([`client.ts`](../apps/web/src/lib/api/client.ts)), and Vite proxies `/api` to
the backend server-side. So every API call a visitor makes is **same-origin**
with the page. That has three consequences worth stating plainly:

- You do **not** need to tunnel port 8000.
- You do **not** need to add the tunnel domain to `AURA_CORS_ORIGINS`. CORS
  governs *cross*-origin browser requests, and there are none.
- The backend stays bound to localhost, reachable only through the proxy.

Exposing 8000 as well is possible but strictly worse: it doubles the attack
surface and forces a CORS entry that would otherwise never exist.

---

## 2. The one setting that is not optional

Vite refuses any request whose `Host` header it does not recognise. That check
is what stops a stranger's web page from using your dev server as a DNS
rebinding target, and it applies to tunnel domains:

```
$ curl -H "Host: aura-demo.trycloudflare.com" http://[::1]:5173/
Blocked request. This host ("aura-demo.trycloudflare.com") is not allowed.
HTTP 403
```

Name the domain through `AURA_DEV_TUNNEL_HOST`:

```bash
# apps/web/.env.local  (gitignored), or the shell that starts Vite
AURA_DEV_TUNNEL_HOST=aura-demo.trycloudflare.com
```

Verified behaviour ([`vite.config.ts`](../apps/web/vite.config.ts)):

| `AURA_DEV_TUNNEL_HOST` | Result |
|---|---|
| unset | only `localhost` / `127.0.0.1` / `[::1]` — the default |
| `aura-demo.trycloudflare.com` | that host `200`, every other host `403` |
| `*`, `true`, `all`, `*.foo.com` | **startup error** — wildcards are refused |
| `https://host/` | **startup error** — bare hostname wanted |

The wildcard refusal is deliberate. Under demo pressure `*` is exactly what
somebody reaches for, and it leaves the dev server answering for any hostname
that resolves to it.

---

## 3. Starting the tunnel

With the stack already up (`./scripts/dev_up.sh`):

### Cloudflare Tunnel (quick, no account)

```bash
cloudflared tunnel --url http://localhost:5173
```

It prints a `https://<random>.trycloudflare.com` URL. That hostname changes on
every run, so `AURA_DEV_TUNNEL_HOST` must be set to the new value and Vite
restarted — which is a nuisance, and the reason a named tunnel is better for a
scheduled demonstration.

### ngrok

```bash
ngrok http 5173 --host-header=rewrite
```

`--host-header=rewrite` makes ngrok send `Host: localhost:5173` upstream, so
Vite's check passes without `AURA_DEV_TUNNEL_HOST` at all. Convenient, but it
also means the host check stops protecting you; prefer naming the host.

---

## 4. The other origin surfaces, and when they matter

| Surface | Where | Applies to a 5173-only tunnel? |
|---|---|---|
| **Backend CORS** | `AURA_CORS_ORIGINS` | **No.** Same-origin via the proxy. Only needed if you tunnel 8000 separately. |
| **Widget allowed origins** | per-widget `allowed_origins` column | **Yes, if** you embed the widget in a page served from another domain. |
| **Widget origin enforcement** | `AURA_WIDGET_REQUIRE_ORIGIN` (default `true`) | Leave it `true`. |
| **Vite allowed hosts** | `AURA_DEV_TUNNEL_HOST` | **Yes — this is the one.** |
| **Clerk allowed origins** | Clerk dashboard | Only if Clerk sign-in is configured; see [§3 of the README](../README.md). |

### Adding a tunnel origin for the widget

The widget's allowlist is per-widget and lives in the database, not in a config
file. Add the exact origin — scheme and host, no trailing slash, no wildcard:

```bash
curl -X PATCH http://127.0.0.1:8000/api/v1/widgets/<widget_id> \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"allowed_origins": ["https://aura-demo.trycloudflare.com"]}'
```

`WidgetCORSMiddleware` echoes `Access-Control-Allow-Origin` only on an exact
match and always sends `Vary: Origin`. An empty list means **no** origin is
permitted — there is no wildcard fallback anywhere in this system.

### If you do tunnel the backend as well

```bash
AURA_CORS_ORIGINS=http://localhost:5173,https://aura-demo.trycloudflare.com
VITE_API_BASE_URL=https://aura-api-demo.trycloudflare.com
```

Explicit origins only. `allow_credentials=True` is set, so a wildcard would be
rejected by the browser anyway — and `Settings` refuses to start in production
with `*` in the list.

---

## 5. Before you expose anything

A tunnel makes a development machine reachable from the internet. Check:

- [ ] **The corpus.** Whatever is indexed becomes readable by anyone with the
      URL. Confirm with `GET /api/v1/corpus/status` that it holds what you
      intend — and nothing else.
- [ ] **Authentication.** If `AURA_AUTH_TEST_OVERRIDE_ENABLED=true`, anyone who
      learns the override secret can act as any identity. It is a
      development-only mechanism and `Settings` refuses to start with it under
      `AURA_ENV=production`, but on a tunnel it is still exposed. Prefer a real
      Clerk development instance for anything public, or keep the tunnel
      short-lived and unlisted.
- [ ] **`AURA_ENV`.** Should be `development` locally. Do not set `production`
      to "look professional": it disables `/docs` and activates checks that will
      refuse to start with a development configuration.
- [ ] **Secrets.** Only `VITE_*` variables reach the browser bundle. Nothing
      else in `.env` is served. Keep it that way — do not add a secret with a
      `VITE_` prefix.
- [ ] **Duration.** Stop the tunnel when the demonstration ends. A
      `trycloudflare.com` URL stays live until the process is killed.

---

## 6. Shutting down

```bash
# stop the tunnel process (Ctrl-C in its terminal), then
./scripts/dev_down.sh
```

`dev_down.sh` stops only the processes it started and keeps the database
volumes. `--volumes` deletes them, with a typed confirmation.
