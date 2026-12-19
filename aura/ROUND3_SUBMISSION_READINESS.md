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

### Conversation history — fixed, no longer a manual step

**This section previously told you to delete the chat history before a demo.
Do not do that. It is no longer necessary, and deleting it was always the
wrong fix.**

Stored answers *were* a hole: retrieval was filtered, but replay was not, so
an old thread reopened from the sidebar re-served a snapshot taken under the
previous policy. A live scan of this database through the submission-mode API
found **19 leaking messages across 49 conversations**.

Two root causes, both now fixed:

1. **Replay never re-checked evidence.** `conversations/revalidation.py` now
   re-checks every cited chunk, through the same `visible_chunk_predicate`
   retrieval uses, on every read — conversation fetch, thread switch, and both
   branches of `run_turn`. An answer whose evidence is no longer visible is
   returned as `evidence_status: withheld`: the response is dropped, the
   content is replaced by an explicit withdrawal notice, and **the question is
   kept**.

2. **A schema change had silently broken 124 of 129 stored payloads.** Request
   AC made `CitationRead.document_filename` and `indexed_at` required, so
   older payloads no longer parsed; `stored_response()` degraded them to
   `None` and the transcript fell through to raw `content` prose — the one
   path with no evidence check at all. Both fields now default to `None`, and
   in submission mode an assistant turn with no readable structured response
   is withheld rather than shown as prose.

Re-scanned after both fixes: **0 leaking messages**, status distribution
`{not_applicable: 90, withheld: 24}`. Photographed as `ad-19a` → `ad-19b`.

Nothing was deleted to achieve this, and nothing should be.

**One thing submission mode still does not cover:**

- **The synthetic documents are still in the dev database.** They are not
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

**Re-verified 19 Dec 2026.** Identical `User-Agent`, same URLs, seconds apart:
`curl` → **200** (708,206 and 564,852 bytes); `httpx` → **403** (≈5 KB error
page). The User-Agent is not the trigger — the same declared bot identity
passes over one client and fails over the other. `robots.txt` still returns
200, so static files are served while HTML pages are not.

Consequently: the chat correctly answers `insufficient_evidence` for AU Bank
questions. That is the system working as designed, not a bug. The
`au_bank.jsonl` evaluation set contains **0 examples** and says so in its own
header; synthetic (57) and hand-authored (29) sets are kept strictly separate
and **no synthetic result is presented as AU Bank answer accuracy**.

## 9b. Defects found and fixed in the final pass

Four reported symptoms. Three were real defects with causes elsewhere than
where they appeared; one was not a defect at all, and saying so mattered as
much as fixing the others.

| Symptom reported | What it actually was | Fix | State |
|---|---|---|---|
| Synthetic banking content still reaching answers | **Two compounding causes.** (a) Conversation replay re-served snapshots without re-checking evidence. (b) A required-field change in Request AC had silently broken 124/129 stored payloads, dropping them onto a raw-prose path with no evidence check. | `conversations/revalidation.py`; both citation fields default to `None`; unreadable assistant turns withheld in submission mode | VERIFIED — 19 → **0** leaking messages across 49 conversations |
| Duplicated messages and Sources panels | **Not a duplication bug.** The EMI follow-up resends the original question verbatim, so the thread genuinely holds it twice. One POST per submission, one row per message, one render per row — confirmed in the DB and in a full browser trace. The doubled GETs are React StrictMode. | Presentational: the follow-up now shows the figures it supplied instead of repeating the question | VERIFIED — `ad-18`, 4 counting tests |
| Malformed claims, run-on tables, severed sentences | Claims were joined with a single space, and a sentence cut by a chunk boundary looked like corrupt data | `answers/presentation.py` — block layout, plus markers at **both** ends (`is_truncated`, `begins_mid_sentence`). Separators and indicators only; claim text is never altered | VERIFIED — 69 unit tests; both markers photographed in `ad-19a` |
| EMI "asks, then calculates ₹50,00,000 at 10.5%" — hidden default? | **No hidden default.** The stored turn recorded `inferred_fields: []` with all three values present, proving each came from the user's explicit form submission | None needed. 72 independent arithmetic tests added, verifying by amortisation simulation rather than re-deriving the same formula | VERIFIED |

The second row is the one worth reading twice. The reported symptom was real
and visible, and the correct response was to establish that the system was
behaving correctly and fix the *presentation* that made it look otherwise —
not to "fix" a deduplication bug that did not exist.

## 10. Test results

Run 19 December 2026, after every change in §9b. Exit codes are reported, not
inferred.

| Suite | Command | Result | Exit |
|---|---|---|---|
| Backend | `pytest tests/ -q` | **2268 passed, 2 skipped, 0 failed** (1150.73 s / 19:10) | **0** |
| Frontend | `npx vitest run` | **298 passed**, 18 files (25.62 s) | **0** |
| Widget | `npx vitest run` | **89 passed**, 4 files (5.77 s) | **0** |
| TypeScript | `npx tsc -b --force` | clean | **0** |
| ESLint | `npx eslint .` | clean | **0** |
| Ruff lint | `ruff check apps/api/app tests scripts` | All checks passed | **0** |
| Web prod build | `npx vite build` | 611.10 kB JS / 43.55 kB CSS (15.55 s) | **0** |
| Widget build | `npm run build` | ESM 38.24 kB · CJS 31.09 kB · IIFE 31.93 kB | **0** |
| `npm pack` | `npm pack --dry-run` | 17 files, 139.3 kB packed / 440.2 kB unpacked — **not published** | **0** |
| Browser regression | `node scripts/capture_request_ad.mjs` | 19 flows, **19 ok, 0 with a 4xx/5xx, 0 leaked or failed** | **0** |
| Migrations | `alembic check` | No new upgrade operations detected | **0** |
| Dependencies | `pip check` | No broken requirements found | **0** |
| Evaluation | `scripts/evaluate.py` | 61 examples, 12 failing — **identical set to the previous run; no regression** | 1 *(by design: non-zero whenever any example fails, so it works as a CI gate)* |

**The 2 backend skips are skips, not passes.** Both are guards for the
*absence* of an optional extra (`embeddings-local`, `media`); because the extra
*is* installed here, the guarded path is unreachable and the test says so.

Two checks are **not** clean and are reported as such rather than omitted:

| Check | Result | Assessment |
|---|---|---|
| `mypy apps/api/app` | **1 error** in 187 files — `services/corpus/suggestions.py:355` | **Pre-existing**, in a file this work did not modify. A type-annotation narrowness, not a runtime fault. Left alone rather than patched as a drive-by. |
| `ruff format --check .` | **11 of 322** files would be reformatted | 5 are committed files this work did not touch and were already unformatted; the files changed here were formatted and are clean. |

No test was weakened, skipped-as-passed, padded, or counted twice. No figure
in this table is carried forward from an earlier run.

---

## Verdict

**Ready to submit as a local-first Round 3 entry**, reproducible from the public
repository, with an optional tunnel-based live demo.

The one thing a reviewer must be told plainly, because it would otherwise look
like a failure during a demo: **AUra abstains on AU Bank questions, because AU
Bank content could not be lawfully retrieved.** The retrieval, grounding,
citation and abstention machinery is built and tested — it has an empty
authorised corpus, which is an access problem, not an engineering one.
