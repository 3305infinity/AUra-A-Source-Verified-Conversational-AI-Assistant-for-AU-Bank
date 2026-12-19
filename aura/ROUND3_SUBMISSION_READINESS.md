# AUra — Round 3 Submission Readiness

**Date:** 19 December 2026
**Strategy:** local-first. No AWS account was requested, created or used.

Every row below is one of five states, and the distinction is the point of this
document:

| State | Meaning |
|---|---|
| **VERIFIED** | Run on this machine; evidence recorded |
| **ESTIMATE** | Calculated, not measured |
| **DESIGNED** | Code exists, never executed against the real target |
| **BLOCKED** | Prevented by access we do not have |
| **NOT DONE** | Not attempted |

---

## 1. Answer provider

| Check | State | Evidence |
|---|---|---|
| Extractive is the local default | VERIFIED | `.env` and `.env.example` both set `AURA_ANSWER_PROVIDER=extractive` |
| Code default is safer still | VERIFIED | `answer_provider: Literal[...] = "disabled"` — an unconfigured deployment refuses to compose answers rather than guessing |
| Bedrock optional, off | VERIFIED | `bedrock_region`, `bedrock_model_id` all empty |
| OpenAI / Groq | NOT DONE | Not implemented. Providers present: bedrock, disabled, extractive, factory, fallback, mock |
| No AWS credential needed | VERIFIED | 0 `AWS_*` env vars; `~/.aws/credentials` absent; 0 SSO cache entries holding an access token |
| boto3 not imported at startup | VERIFIED | Lazy import at `factory.py:50` |
| Provider is reported, never assumed | VERIFIED | Live answer returned `provider=extractive`, `model_name=None` |
| No silent fallback | VERIFIED | `answer_fallback_provider` empty |

Retrieval, verification, citation and abstention logic were **not modified**.

## 2. One-command local startup — VERIFIED

```bash
./scripts/dev_up.sh      # start everything
./scripts/dev_down.sh    # stop it; database volumes are kept
```

Brings up PostgreSQL+pgvector and Redis from the **existing** `docker-compose.yml`
(no second deployment architecture), waits on their real healthchecks, migrates
both `aura` and `aura_test`, starts the API and waits for `/health/ready`, then
the Celery worker, then Vite.

Verified on a clean slate: containers created from scratch, both databases
migrated, API ready, worker `concurrency: 20 (solo)`, frontend HTTP 200, and an
end-to-end request through the Vite proxy returning corpus JSON. A full
down→up cycle was then run: volumes `aura_aura_pgdata` and `aura_aura_redisdata`
survived and the indexed document was still present.

**A defect was found and fixed during this verification.** `dev_down.sh` killed
the recorded pid, but under Git Bash `$!` is an MSYS pid unrelated to the
Windows process that owns the socket, so Vite's process tree survived and kept
port 5173. The next `dev_up.sh` then printed *"frontend serving on port 5173"*
and exited 0 — while its own Vite had died with `Port 5173 is already in use`
and a **stale build** was serving the page. A demo would have shown yesterday's
frontend with no indication anything was wrong.

Both halves are fixed: `dev_down.sh` resolves the real OS pid from the port and
kills the tree; `dev_up.sh` refuses to launch onto an occupied port instead of
waiting on a check ("does the port answer?") that cannot distinguish its own
server from a leftover. Both paths were tested — the refusal exits 1 and names
the blocking pid.

### Sample corpus

`data/samples/SAMPLE-NOT-AU-BANK-fee-schedule.md` exists only so infrastructure
can be smoke-tested. It is fictional, titled **SAMPLE — NOT AU BANK CONTENT**,
and its amounts are written in `sample-rupees` so they cannot be misread as real
charges. It is classified `provisional`, not `authorised`, so the corpus status
endpoint reports `state=awaiting_content` with **zero suggestions** — the sample
can never drive a demo or an evaluation claim.

## 3. Authentication

| Question | Answer |
|---|---|
| What works without Clerk keys? | The whole backend and the local dev workflow |
| Which routes require auth? | All first-party API routes. Without credentials, `/conversations`, `/documents`, `/admin/crawl/overview` and `/corpus/status` all return **401** — VERIFIED |
| Which pages load? | All of them; API calls are what gate |
| Does local dev support authenticated workflows? | **Yes** — VERIFIED |

Local authenticated use does **not** need Clerk keys, because a dev auth
override already existed in the codebase. It is not something added here, and no
bypass was implemented. Its safety properties were tested rather than assumed:

- Override without the secret → **401**; with a wrong secret → **401**
- Valid override + non-admin identity on an admin route → **403**. Admin comes
  from `settings.admin_subjects`, never from the override
- `config.py:581` **refuses to construct** with the override enabled while
  `AURA_ENV=production`; `:683` requires a non-empty secret
- Tenant isolation holds: cross-tenant answers return `insufficient_evidence`,
  and a cross-tenant `GET /documents/{id}` returns **404** rather than 403, so
  it does not leak existence
- Covered by `tests/security/`, `tests/unit/test_config_safety.py`

The secret is read as `AURA_DEV_AUTH_SECRET` — deliberately **without** a
`VITE_` prefix, since Vite only inlines `VITE_*` into the bundle, so it cannot
reach client code. The dev proxy is a Node process and does not exist in a
production build.

Live readiness currently reports authentication `not_configured` — accurate: no
Clerk instance is attached.

## 4. Tunnel support — VERIFIED

`docs/tunnel-demo.md`. The useful finding: **only port 5173 needs tunnelling.**
The browser's API base URL is `/api` and Vite proxies server-side, so requests
are same-origin and CORS never applies to the tunnel.

| Check | Result |
|---|---|
| Global CORS | Explicit allowlist, no wildcard; middleware not installed when empty |
| Preflight, unlisted origin | **400**, no `Allow-Origin` |
| Preflight, allowed origin | 200, exact origin echoed |
| Widget origins | Per-widget DB allowlist, exact match, `Vary: Origin`, `widget_require_origin=True` |
| `AURA_DEV_TUNNEL_HOST=<host>` | That host 200, `evil.example.com` **403** |
| `AURA_DEV_TUNNEL_HOST=*` | **Startup error** — wildcards refused, not narrowed |
| `AURA_DEV_TUNNEL_HOST=https://…` | **Startup error** — bare hostname required |

No tunnel was launched; nothing was exposed.

**Closed (Request AB).** The API now validates `Host` itself, matching the Vite
dev server's behaviour above: `AURA_ALLOWED_HOSTS`, bare hostnames only,
wildcards refused rather than narrowed, and required in production. Loopback is
always accepted so the container healthcheck and `scripts/dev_up.sh` keep
working without configuration. See `apps/api/app/core/hosts.py` and
`docs/security-model.md` §7b.

## 4b. Running the submission demo — corpus isolation

Start the API with:

```
AURA_CORPUS_MODE=submission
```

Retrieval is then restricted to documents belonging to an **approved and
active source, on a host that is not reserved for tests**. An ad-hoc upload
has no approved source, so it cannot be quoted; and a fixture source on
`.invalid` / `.test` / `.example` / `example.com` is rejected even though an
operator approved it. This is enforced in one SQL predicate shared by both
retrievers and by hydration (`app/services/retrieval/filters.py`), not in the
frontend.

The second rule exists because the first was not sufficient: the **widget demo
tenant** had been seeded with `https://testbank.invalid/card-terms` as an
approved, active source, and was still serving synthetic card fees after the
upload hole was closed. Both tenants now return nothing in submission mode.

With the authorised AU Bank corpus still empty, every banking question returns
the empty-corpus abstention — "No authorised documents are indexed yet" — and
the Sources panel shows "No sources yet". That is the honest state and it is
what the demo should show. See `docs/screenshots/ac-01-*.png`.

**Two things submission mode does not cover, both of which matter before a
live demo:**

1. **Conversation history is not retrieval.** Answers given *before* the
   filter existed are stored in `conversation_messages` and will still render
   if an old thread is reopened from the sidebar. At the time of writing this
   dev database holds 22 such messages. Either demo from a fresh database, or
   clear the history deliberately:

   ```sql
   -- Destructive. Deletes stored chat history for every tenant.
   DELETE FROM conversation_messages;
   DELETE FROM conversations;
   ```

2. **The synthetic documents are still in the dev database.** They are not
   deleted on purpose: they are how the ingestion pipeline is exercised
   locally, and submission mode already makes them unquotable. If a clean
   corpus is wanted, remove the documents rather than the fixture file —
   `data/samples/SAMPLE-NOT-AU-BANK-fee-schedule.md` is the reusable artefact.

Verified directly against the development database, both tenants, both modes:

| Tenant | `development` | `submission` |
|---|---|---|
| `dev-user` (main demo) | 2 passages | **0** |
| `widget_demo_tenant` | 2 passages | **0** |

## 5. Documentation honesty — done

- `docs/deployment.md` — **"DESIGNED FOR FINALE — NOT DEPLOYED"**; the load-test
  plan in §9 is explicitly marked unexecuted. Scripts preserved.
- `REQUEST_Y_AWS_PREFLIGHT_REPORT.md` — banner **"DEFERRED TO FINALE — nothing
  in this report was deployed"**. Original findings left intact.
- Cost figures labelled **ESTIMATE**, never billing measurements.
- `docs/load-testing.md` — labelled **LOCAL MEASUREMENTS** with full machine and
  service configuration.
- README states plainly that **authorised AU Bank content is not indexed**.

## 6. Local load test — VERIFIED (local only)

Full method and caveats in `docs/load-testing.md`; raw JSON in
`evaluation/results/load/`. 20 logical CPUs, 15.6 GB RAM, Docker VM 20 CPU /
7.573 GiB, extractive provider.

| Concurrency | Requests | Throughput | p50 | p90 | p95 | Errors | API RSS |
|---|---|---|---|---|---|---|---|
| 1 | 5 | 2.21 rps | 274 ms | 434 | 434 | 0% | 1254 MB |
| 4 | 20 | 5.31 rps | 558 ms | 637 | 697 | 0% | 1255 MB |
| 8 | 40 | 5.22 rps | 1236 ms | 1626 | 1727 | 0% | 1261 MB |
| 12 | 60 | 5.49 rps | 1893 ms | 2463 | 2895 | 0% | 1282 MB |

Postgres 7/100 connections, `shared_buffers=128MB`, 11.28% CPU / 95.76 MiB.
Redis 1.95 MB, **queue depth 0** — answering does no background work, so the
worker is idle under this load and these numbers say nothing about ingestion
throughput.

Throughput plateaus near 5.3 rps from concurrency 4 onward while latency grows
roughly linearly — the signature of a saturated resource, here CPU-bound
embedding on the request path. **This is a laptop measurement under contention
from Docker, the IDE and the browser. It does not predict production capacity**,
and no mocked answers were used — every request ran the real pipeline.

## 7. Repository safety — VERIFIED

| Check | Result |
|---|---|
| `.env`, `.env.local`, `apps/web/.env.local`, `.env.production` | All **ignored** |
| Tracked `.env*` | Only `.env.example`, `apps/web/.env.example`, `deploy/.env.production.example` |
| Secret-pattern scan (AKIA/ASIA/sk_live/sk_test/pk_live/PRIVATE KEY/xox/ghp_/gsk_/AIza) | 5 hits, **all benign** — 4 are prefix documentation or validators; `auth.test.tsx` holds `pk_test_…` that base64-decodes to `clerk.example.com$`, plus `sk_test_pretend_secret` |
| **Git history** across all commits | **0 matches** |
| `.env` ever committed | **Never** |
| Build artifacts / source maps tracked | **None** |
| Logs / credential-named tracked files | Only `credentials.py` and its test — the PII *detector* |
| PII scan | Placeholder UUIDs, and a test card number in `scripts/evaluate_security.py` that exists to assert cards are **refused** |
| README deployment claims | No misleading claims found |
| `Cook_GPT-main/` | **0 git entries — untouched** |

No secret values were printed at any point. **Nothing was committed or pushed.**

**Remaining manual review:** confirm the GitHub repo is created as public
deliberately; skim `var/log/` (gitignored, never staged) before archiving.

## 8. Deferred to Finale

AWS account setup, SSO, Bedrock invocation, cloud provisioning, deployment,
backups, rollback, alarms, cloud load testing, and real billing measurement.
All scripts and configuration are preserved and unexecuted.

## 9. The honest limitation

**Authorised AU Bank content is not indexed.** `robots.txt` permits crawling
(`User-agent: * / Allow: /`), but the edge returns **403 to httpx while
returning 200 to curl** for identical headers seconds apart — bot management
keyed on TLS client characteristics. Discovery works (3,394 URLs found, 820
in scope, 195 sources approved); the crawl returns `failure_breakdown: {'403': 5}`.

Matching another client's TLS fingerprint would **defeat the control rather than
satisfy it**, so it was not attempted. This needs an allowlist or a content feed
from AU Bank.

Consequently: the chat correctly answers `insufficient_evidence` for AU Bank
questions. That is the system working as designed, not a bug. The
`au_bank.jsonl` evaluation set contains **0 examples** and says so in its own
header; synthetic (57) and hand-authored (29) sets are kept strictly separate
and **no synthetic result is presented as AU Bank answer accuracy**.

## 10. Test results

| Suite | Result |
|---|---|
| Backend pytest | **1853 passed, 2 skipped**, exit 0 (917 s) |
| Frontend vitest | **204 passed** (12 files) |
| Widget vitest | **86 passed** (4 files) |
| `tsc -b --force` | Clean |
| `eslint .` | Exit 0 |
| `ruff check` | All checks passed |
| Web production build | 582.67 kB JS / 40.75 kB CSS |
| Widget build + `npm pack` | 137.8 kB tarball — **not published** |

No test was weakened, skipped-as-passed, or padded.

---

## Verdict

**Ready to submit as a local-first Round 3 entry**, reproducible from the public
repository, with an optional tunnel-based live demo.

The one thing a reviewer must be told plainly, because it would otherwise look
like a failure during a demo: **AUra abstains on AU Bank questions, because AU
Bank content could not be lawfully retrieved.** The retrieval, grounding,
citation and abstention machinery is built and tested — it has an empty
authorised corpus, which is an access problem, not an engineering one.
