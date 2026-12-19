# Request Y — Local Deployment Readiness & Resource Validation

**Date:** 2026-12-19
**Scope:** resolve the three blockers from the HTTP 500 report, make readiness
mean something, and measure whether AUra fits a `t3.medium` — before any AWS
resource is created.

**No AWS resource was created, no cloud charge incurred, and no credential was
configured.** `Cook_GPT-main/` is untouched (0 git entries). Nothing was reset,
stashed, cleaned or reverted; `HEAD` is still `eb51e6e` and nothing was
committed or pushed.

Throughout this report, **measured** means a number read from the Linux
kernel's own accounting (cgroup v2 counters and `/proc/<pid>/status`) inside
the container, or a wall-clock timing of a real request. **Estimated** is
labelled as such. No Windows working-set or private-bytes figure was used to
size anything.

---

## 1. Zombie process resolution

### The earlier identification was wrong, and the correction matters

My previous report called PID 33848 "a zombie Uvicorn parent running the global
Python interpreter, which no longer has the project's dependencies". Re-inspection
shows the mechanism in that claim was incorrect.

What I had seen was a `.venv` Python with a child process whose executable path
is the **base** interpreter. I read that as "launched with the wrong Python".
It is not: it is how a venv launches on this machine, and **every** AUra process
here has the same shape, including the healthy one I started myself:

| Parent (`.venv`) | Child (base exe) | Role | Started |
|---|---|---|---|
| 34968 | 33848 | uvicorn `--reload --port 8000` | 12-15 12:46 |
| 34588 | 3988 | uvicorn `--port 8001` (started by me, healthy, 229 MB) | 12-19 01:48 |
| 40852 | 20752 | celery worker | 12-15 11:08 |

So "the child shows the global interpreter path" was never evidence of
anything. On re-test, the old process on port 8000 answered `/health/live` in
0.14 s, `/health/ready` with 200, and a retrieval query with **`best_dense: 0.873`
— identical to the healthy instance**. It was not a zombie.

What actually happened: my edits to `main.py` triggered its `--reload`, the
reload worker spent a long time re-importing (the model load alone is ~70 s),
and my 8-second `curl` timed out inside that window. I generalised one timeout
into a diagnosis. The 500 fix itself is unaffected — that was a dead Vite proxy
target, verified independently — but the secondary claim was not supported.

### What was done anyway

A 4-day-old `--reload` process that had hot-reloaded many edits is not a
trustworthy base for a readiness exercise, and this request asks for the
backend to be started deliberately from `.venv`. So it was replaced, following
the required sequence:

1. **Re-inspected identity.** Full command line:
   `.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir apps/api --reload --port 8000`,
   tree `37360 (VS Code powershell) → 34968 → 33848 → 3520`. Confirmed as the
   stale AUra backend, and the PowerShell host at 37360 confirmed as *not* a
   target.
2. **Graceful termination first** — `taskkill /PID 34968 /T`:
   ```
   ERROR: The process with PID 3520 could not be terminated.
   Reason: This process can only be terminated forcefully (with /F option).
   ```
   All three survived.
3. **Forced only then** — `taskkill /PID 34968 /T /F`: all three terminated,
   port 8000 free, **PID 37360 still alive** (verified explicitly). No
   unrelated process was touched.

---

## 2. Active backend interpreter and port

Started with the project virtual environment, never the global interpreter:

```
AURA_ANSWER_PROVIDER=extractive .venv/Scripts/python.exe -m uvicorn \
    app.main:app --app-dir apps/api --port 8000
```

| | |
|---|---|
| Launcher PID | 34248 (`.venv\Scripts\python.exe`) |
| Serving child | 28500 |
| Port | 8000, `127.0.0.1` only |
| `--reload` | no — deliberately, so the process cannot silently change underneath a measurement |
| `/health/live` | 200 in 5.8 ms |
| `/health/ready` | 200, all required dependencies `up` |

The port-8001 instance was stopped (`TaskStop`), confirmed exited, and not
replaced. Only one host backend now runs.

---

## 3. Vite proxy verification

`apps/web/.env.local` switched back to `AURA_API_URL=http://localhost:8000`
**after** `/health/ready` returned 200 — not before.

Verified through the proxy at `http://[::1]:5173/api/v1`, which is the exact
path the browser uses:

| Check | Result |
|---|---|
| `GET /conversations` | **200**, real data |
| `POST /conversations` | **201** |
| English: *"What is the annual debit card fee?"* | **201** · `completed/answered` · 2 claims · **2 citations** |
| Hinglish follow-up: *"Iska annual fee kitna hai?"* | **201** · `completed/answered` · 2 claims · **2 citations** |

The 502 behaviour added in the previous request is unchanged and still correct:
pointing the proxy at a dead port returns `502` with
`{"error":{"code":"upstream_unreachable",...,"correlation_id":"..."}}`, not an
opaque 500.

---

## 4. Liveness / readiness behaviour

### The defect

`/health/ready` reported the embedding provider by copying configuration into
the response:

```python
checks["embeddings"] = {"provider": settings.embedding_provider,
                        "dimension": settings.embedding_dimension}
```

Nothing touched the provider. **This is not hypothetical — it was caught live
in this session.** The first container run under the old image reported:

```
api  running  Up 41 seconds (healthy)
{"status":"ready","checks":{"embeddings":{"provider":"bge_m3","dimension":1024}, ...}}
```

while the model had not loaded at all and in fact *could not* load. Under the
Compose and load-balancer healthchecks in `docs/deployment.md`, that container
would have been sent live traffic.

### The replacement

New module `apps/api/app/services/health/probes.py`; `health.py` rewritten.

- **Liveness** consults nothing. Verified: with a deliberately broken embedding
  probe installed, `/health/live` still returns 200. Restarting a process whose
  model file is missing fixes nothing, so it must not trigger a restart.
- **Readiness** exercises every *required* dependency and returns 503 if any is
  unusable.

**Dependency policy** (documented in `docs/deployment.md` §5a and in the
`health.py` docstring):

| Dependency | Required? | Check |
|---|---|---|
| PostgreSQL | always | `SELECT 1` |
| pgvector | always | extension present in *this* database |
| Migrations | always | `alembic_version` == head of the scripts in the image |
| Embeddings | always | real `embed_query`; width must equal `AURA_EMBEDDING_DIMENSION` |
| Redis | **conditional** | PING, only when `job_queue=celery` **or** `rate_limit_backend=redis` |
| Clerk auth | never | reported only |
| OCR / ASR | never | reported only |

Redis is conditional because an inline-queue, memory-limiter deployment serves
every request correctly without it, and failing readiness for an unused
dependency would take a working service out of rotation.

**Cost control.** Success cached 300 s; failure retried after 30 s; one probe
at a time (concurrent callers share the in-flight result rather than starting a
second model load); a request waits at most 2 s before answering
`initialising` + 503.

Measured on the host backend:

```
t+0s   : not_ready / initialising   (returned in 2.67 s — did not block on the load)
t+64s  : ready / up                 embeddings latency_ms = 74727.1
then   : 200 in 33 ms, 33 ms, 34 ms (cached)
liveness: 200 in 5.8 ms
```

`Dockerfile` `HEALTHCHECK` start period raised **120s → 300s** (and timeout
5s → 10s). The measured container load is 70 s from a *warm* bind mount; a cold
gp3 volume reading 2.2 GB is slower, and a start period below the load time
marks a container unhealthy for doing its job.

---

## 5. Embedding readiness evidence

The new probe was validated by the failure it caught on its first container
run. With `HF_HUB_OFFLINE=1` and a bind-mounted host cache, the model would not
load, and the probe said so instead of reporting the configured name:

```
embeddings: {'status': 'down', 'detail': 'The embedding model could not be loaded.'}
→ HTTP 503, status "not_ready"
```

Cause, from the log line the previous request added (type alone would not have
been enough):

```
readiness_embedding_failed cause_type=OSError
  error=Could not load embedding model 'BAAI/bge-m3' (revision 5617a9f6...)
        on device 'cpu': OSError. Downloads are disabled...
OSError: We couldn't connect to 'https://huggingface.co' ... and couldn't find
         them in the cached files.
```

Root cause: the host cache was populated on Windows and contains
`models--BAAI--bge-m3/refs/refs` where `huggingface_hub` expects `refs/main`,
so offline resolution by repo-id fails **even though every file is present**.

Resolved for the rig by pinning to the snapshot **path** — the directory name
*is* the commit hash, so the revision guarantee is identical — with
`AURA_EMBEDDING_MODEL_REVISION` left empty, because the provider's revision
check resolves through the hub cache and would correctly refuse a path it
cannot look up. **The provider's revision-verification safety control was not
weakened.** The embedding model, provider and 1024 dimensions are unchanged.

After that, measured in-container:

```
embeddings: {'status': 'up', 'detail': 'bge_m3/1024d', 'latency_ms': 70434.8}
→ ready at t+78s
```

> **Carry-forward risk for the deployment.** The deployed stack avoids this by
> running the `fetch-model` job, which writes a well-formed cache. Anyone who
> pre-seeds `/models` by copying a cache from elsewhere will hit exactly this
> failure — and with the old readiness check it would have presented as a
> *healthy* container that abstains on every question.

---

## 6. Linux container memory measurements

Rig: `deploy/docker-compose.memtest.yml`, Docker Desktop linux/amd64, image
`aura-api:memtest` rebuilt from current source. Limits chosen to sum to a
t3.medium (2 vCPU / 4096 MiB) with the 4 GiB swap that `bootstrap.sh` adds:

| Service | `cpus` | `mem_limit` | `memswap_limit` |
|---|---|---|---|
| api | 1.00 | 2048 MiB | 4096 MiB |
| worker | 0.60 | 1280 MiB | 2560 MiB |
| postgres | 0.30 | 512 MiB | 1024 MiB |
| redis | 0.10 | 128 MiB | 192 MiB |
| **total** | **2.00** | **3968 MiB** | — |

Corpus: the real dev corpus restored by `pg_dump` into the container database —
3 documents, 6 chunks, schema `0008_widgets`. Small, and said so plainly: it
exercises the full path (query embedding → hybrid retrieval → rerank →
extractive answer → DB write), but it is **not** a corpus-scale test.

### Idle, all services initialised, model loaded, no traffic

| Container | `docker stats` | cgroup `memory.current` | cgroup `peak` | VmRSS | VmHWM |
|---|---|---|---|---|---|
| api | 724 MiB | **1885** | 1887 | **1981** | 1981 |
| worker | 98 MiB | 100 | 102 | 92 | 92 |
| postgres | 37 MiB | 44 | 48 | 27 | 27 |
| redis | 4 MiB | 6 | 8 | — | — |
| **total** | | **2035 MiB** | | | |

**`docker stats` is misleading here and must not be used for sizing.** It
reports 724 MiB for the API while the kernel's own `memory.current` says
1885 MiB — `docker stats` subtracts the inactive page cache, which is precisely
where the 2.2 GB of model weights live.

### Active: API serving + worker holding its own model copy

The worker loads its **own** copy of BGE-M3 when it runs an ingestion job. That
coexistence is the scenario that decides the instance size, and it was measured
with a real upload, not assumed:

| Container | cgroup `current` | cgroup `peak` | swap | **VmRSS** | **VmHWM** | oom_kill |
|---|---|---|---|---|---|---|
| api | 1782 | 1873 | 0 | **1893** | **1983** | 0 |
| worker | 745 | **1280** | **90** | **1911** | **1911** | 0 |
| postgres | 57 | 88 | 0 | 28 | 28 | 0 |
| redis | 5 | 10 | 0 | — | — | 0 |

Worker memory during the ingestion, sampled every 10 s:

```
t+10s  116 MiB   t+40s  664 MiB   t+70s  631 MiB   t+100s 741 MiB
t+20s  275 MiB   t+50s  990 MiB   t+80s  999 MiB   t+110s 745 MiB  doc=COMPLETED
t+30s  381 MiB   t+60s 1279 MiB   t+90s  739 MiB
```

The worker reached **1279 MiB against a 1280 MiB ceiling**, then fell back. It
survived because the model is file-backed and evictable, plus **90 MiB of real
swap**. The ingestion completed successfully.

**Aggregate true demand = sum of VmHWM ≈ 1983 + 1911 + 88 + 10 ≈ 3992 MiB**,
against 4096 MiB of t3.medium RAM — before the host OS and Docker daemon, which
I have *not* measured here and which are commonly 300–500 MiB (**estimate**).

- **OOM kills: 0. Container restarts: 0. `State.OOMKilled`: false on all four.**
- Swap used: 90 MiB peak (worker only).

---

## 7. Concurrent workload results

`scripts/memtest_load.py` — each request is a full turn. Question mix is 4
corpus-backed (English + Hinglish) and 1 deliberately off-corpus, so the
abstention path runs under load too.

| Concurrency | Requests | OK | Failed | Throughput | median | **p90** | max |
|---|---|---|---|---|---|---|---|
| 1 | 5 | 5 | 0 | — | 0.63 s | 0.77 s | 0.77 s |
| 2 | 10 | 10 | 0 | 1.30 rps | 1.49 s | 1.72 s | 1.72 s |
| 4 (worker idle) | 20 | 20 | 0 | 0.73 rps | 5.56 s | 6.29 s | 6.40 s |
| 4 (**worker holding model**) | 20 | 20 | 0 | 0.64 rps | 5.23 s | **9.10 s** | 9.12 s |

- **Zero failures in 55 requests.** The system stayed responsive throughout.
- Grounding held under load: 16 answered / 4 abstained per run, 52 citations in
  the contended run. The off-corpus question abstained every time.
- **Peak CPU: api 97.4 %** of its 1.00 vCPU — saturated. postgres 0.7 %, redis
  0.9 %, worker 6.4 %.
- The bottleneck is **CPU, not memory**: latency roughly doubles from
  concurrency 1→2 and degrades sharply by 4. Worker contention costs a further
  45 % at p90 (6.29 s → 9.10 s).

---

## 8. `t3.medium` versus `t3.large`

### Verdict: **`t3.medium` is viable with documented constraints.**

Not "sufficient", because the memory headroom is effectively zero: measured
aggregate peak RSS is ~3992 MiB against 4096 MiB, and the worker touched its
ceiling. Not "insufficient", because nothing was OOM-killed, nothing restarted,
every one of 55 concurrent requests succeeded, and a real ingestion completed.

**Constraints that must hold:**

1. **The 4 GiB swap in `bootstrap.sh` is mandatory, not a nicety.** 90 MiB of
   real swap was used. Remove it and the worker is the first thing killed.
2. **Keep concurrency at or below 2** for acceptable latency (p90 ≤ 1.72 s). At
   4 concurrent, p90 is 9.1 s.
3. **Do not run ingestion during demonstrations.** A worker holding its own
   model copy costs 45 % at p90.
4. **Keep `--concurrency=1` on the worker and `--workers 1` on uvicorn.** A
   second child that touches the model adds ~1.9 GiB and will not fit.
5. **Keep the memory limits per service.** Unbounded, one Celery task takes the
   instance and the API with it.
6. **`HEALTHCHECK --start-period=300s`** (applied), or a cold start is scored as
   a failure.

### Why not `t3.large`

`t3.large` is 8 GiB with the **same 2 vCPU**. It would remove the memory cliff
entirely — real headroom for the worker, no swap dependence, no page-cache
thrash. It would **not** make anything faster: the measured bottleneck is the
API saturating 1.0 vCPU, and `t3.large` has no more vCPU than `t3.medium`.
p90 at concurrency 4 would stay around 9 s.

So: **`t3.medium` for the challenge**, where concurrency is low and the cost
buffer matters. Move to `t3.large` only if ingestion must run concurrently with
serving. If *latency* is the problem, neither instance is the answer — that
needs more vCPU, not more RAM.

I have **not** verified current `ap-south-1` pricing for either instance; the
Pricing API step from the original Request Y is still outstanding and no price
should be taken from this document.

---

## 9. Answer provider status

| | |
|---|---|
| Default in code | `answer_provider = "disabled"` |
| Host backend (port 8000) | `AURA_ANSWER_PROVIDER=extractive` |
| Container rig | `AURA_ANSWER_PROVIDER=extractive` |
| Bedrock | **not configured, not tested** |
| ChatGPT / OpenAI | **not configured, not tested** |

**Everything in sections 3, 6 and 7 is local extractive verification.** No LLM
provider was contacted. No Bedrock or OpenAI credential exists in `.env`, in
the compose files, or anywhere else; none was invented, and no personal API key
was used. Real Bedrock verification remains blocked on organiser-provided
sandbox access, and **no claim of Bedrock integration is made on the strength
of these results.**

Provider failure handling was verified rather than assumed:

- Embedding provider unavailable → `/health/ready` 503, `embeddings: down`
  (captured live, §5); a question returns a controlled `failed` turn with
  "Search is temporarily unavailable", not an unhandled 500.
- Backend unreachable → dev proxy returns 502 + error envelope + correlation id.
- Config guards intact: `answer_provider='bedrock'` without `bedrock_model_id`
  is refused at startup; a provider cannot be its own fallback.

---

## 10. Test results and remaining blockers

### Defects found and fixed in this session

**1. Celery worker registered no tasks — production-blocking.**
`deploy/entrypoint.sh` started worker *and* beat from
`app.services.ingestion.jobs.celery_app:celery_app`, which builds the Celery app
but imports no task module. Found by uploading a real document to the container
stack:

```
KeyError: 'aura.ingest_document'
```

The upload returned **201 with `"queued": true`** and the document sat in
`PENDING` forever, with nothing in the API logs to say so. Beat would likewise
have run an empty schedule — no crawls, no retry dispatch, no corpus refresh.
**This would have shipped to AWS.** Fixed to `-A app.worker:celery_app` (which
imports the tasks and installs the schedule); after the fix the worker
registers all seven tasks and the same upload reaches `COMPLETED`.

**2. Worker and beat containers were permanently `unhealthy`.**
They inherit the image `HEALTHCHECK`, which curls `/health/ready` — an endpoint
only the `web` role serves. `docker compose ps` showed `worker ... (unhealthy)`
while it was processing jobs correctly. That trains an operator to ignore the
one column that would show a real failure, and starves any
`depends_on: {condition: service_healthy}`. Worker now uses
`celery inspect ping` (verified: `celery@cca7db1812a5: OK / pong / 1 node
online`); beat's is disabled, because a scheduler answers neither HTTP nor
`inspect ping` and every available check would be a false negative.

**3. Readiness reported a capability it never exercised** — §4.

### Tests

| Suite | Result |
|---|---|
| `tests/api` + embeddings + worker + rrf + answer-service | **323 passed, 1 skipped** (4:20) |
| `tests/security` + `tests/contract` | **333 passed** after regenerating the OpenAPI doc |
| `tests/contract` (re-run) | **76 passed** |
| Frontend `npm test` | **200 passed** (12 files) |
| `tsc -b --force` / `eslint` | clean / clean |
| `ruff check` / `ruff format --check` | clean / 267 files formatted |
| `mypy apps/api` | **no issues in 177 source files** |
| `scripts/export_openapi.py --check` | matches implementation |
| Compose startup + healthchecks | api `healthy`, postgres `healthy`, redis `healthy`, worker `healthy` |
| E2E English + Hinglish via proxy | 201 / `answered` / 2 citations each |

New tests, all mutation-verified:

- `tests/api/test_health_readiness.py` (23) — missing weights, missing
  dependency, failed inference, **wrong vector width**, no path in the detail,
  caching, failure-retry asymmetry, concurrent probes sharing one load, slow
  load answering `initialising`, Redis dependency policy, no broker URL in the
  detail, liveness independence. Reverting the fix → 3 fail.
- `tests/unit/test_worker_entrypoint.py` (3) — the entrypoint's `-A` module must
  register the dispatched tasks and install the beat schedule. Reverting →
  2 fail.
- `tests/api/test_health.py` — three assertions updated; the one that asserted
  `embeddings.dimension == 1024` is replaced, because it passed whether or not
  the provider could embed anything.

A mutation run exposed a flaw in my *own* first version of the worker test: it
imported `jobs.tasks` for the task-name constants, which registers them on the
shared singleton as a side effect, so it passed even with the bug present. It
now performs the import in a clean subprocess, as Celery does.

### Remaining blockers

1. **Bedrock / ChatGPT verification** — blocked on organiser sandbox access.
   Unchanged.
2. **`ap-south-1` pricing not verified** — the Pricing API step from the
   original Request Y is still outstanding. No instance should be launched
   until the verified cost breakdown is produced and approved.
3. **Corpus is 3 documents / 6 chunks.** The memory and latency numbers are
   valid for the *model*, which dominates both, but retrieval latency at real
   corpus scale is unmeasured. pgvector index behaviour at scale is a separate
   question this rig does not answer.
4. **Pre-seeded model caches will fail** (§5). The `fetch-model` job is the only
   supported path to populate `/models`.
5. **Host OS + Docker daemon overhead on the instance is an estimate** (300–500
   MiB), not a measurement. It is the difference between "fits with no
   headroom" and "does not fit", and should be confirmed on the first instance
   before load is put on it.

---

## Artefacts

| Path | Status |
|---|---|
| `apps/api/app/services/health/probes.py` | new |
| `apps/api/app/api/v1/routes/health.py` | rewritten |
| `apps/api/app/main.py`, `core/config.py` | probe wiring + 3 settings |
| `deploy/entrypoint.sh` | worker/beat `-A` fix |
| `deploy/Dockerfile` | healthcheck start period 120s → 300s |
| `deploy/docker-compose.prod.yml` | worker/beat healthchecks |
| `deploy/docker-compose.memtest.yml` | new — the t3.medium rig |
| `scripts/memtest_measure.sh`, `scripts/memtest_load.py` | new |
| `docs/deployment.md` | new §5a, dependency policy |
| `docs/openapi/v1.json` | regenerated |
| `tests/api/test_health_readiness.py`, `tests/unit/test_worker_entrypoint.py` | new |

**The memtest stack is still running** (`docker compose -p auramem`). Tear down
with:

```
docker compose -p auramem -f deploy/docker-compose.memtest.yml down -v
```

Stopping here for review, as instructed. No AWS resource will be created until
the verified cost breakdown is approved.
