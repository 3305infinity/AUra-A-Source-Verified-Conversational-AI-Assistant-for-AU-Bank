# Local load testing

> ## 📍 LOCAL MEASUREMENTS — not a production benchmark
>
> Every number here was measured on one developer laptop, with the API, the
> Celery worker, the Vite dev server, both containers and the load generator
> all competing for the same CPU. There is no network between tiers, nothing
> was warmed or isolated, and the corpus is four chunks.
>
> These figures describe **this machine under this load**. They are not
> capacity, they do not extrapolate, and they must never be presented as
> production performance. The separate plan for measuring a *deployed* stack
> is [§9 of deployment.md](deployment.md) — **that plan has not been run,
> because nothing has been deployed.**

---

## 1. How to reproduce

```bash
./scripts/dev_up.sh
python scripts/local_load_test.py --concurrency 8 --rounds 5 --json out.json
```

Each request is a **complete grounded turn**: query embedding (BGE-M3 on CPU),
hybrid retrieval over pgvector plus PostgreSQL full-text, reciprocal-rank
fusion, evidence sufficiency assessment, extractive answer generation, claim
verification and entailment checking. Nothing is mocked and nothing is cached.
Concurrency here is concurrency in the expensive path.

The question set deliberately mixes answerable and unanswerable questions. An
abstention costs the same embedding and retrieval work as an answer, so a set
of only-answerable questions would not be more honest — just slower.

---

## 2. Machine and configuration

Captured automatically into every result file.

| | |
|---|---|
| Platform | Windows 11 (10.0.26200) |
| CPU | Intel64 Family 6 Model 186 (Raptor Lake mobile), **20 logical cores** |
| RAM | **15.6 GB** host |
| Python | 3.11.9 |
| Docker | 20 CPUs, 7.57 GiB available to the VM |
| PostgreSQL | `pgvector/pgvector:pg16`, `shared_buffers=128MB`, `max_connections=100`, no CPU/memory limit set |
| Redis | `redis:7.4-alpine`, `maxmemory=256mb`, `noeviction` |
| API | uvicorn, single process, no `--workers` |
| Worker | Celery, `--pool=solo` (Windows has no `fork()`) |
| Embedding | BGE-M3, 1024-dim, **CPU**, loaded in the API process |
| Answer provider | `extractive` — no hosted model, no network call |
| Corpus | 4 chunks / 4 embeddings (SAMPLE data — see §5) |

---

## 3. Results

5 rounds per simulated user, measured 2026-12-19.

| Users | Requests | Duration (s) | Throughput (req/s) | p50 (ms) | p90 (ms) | p95 (ms) | max (ms) | Errors | API RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 2.26 | 2.21 | 274 | 434 | 434 | 434 | 0% | 1254 |
| 4 | 20 | 3.77 | 5.31 | 558 | 637 | 697 | 697 | 0% | 1255 |
| 8 | 40 | 7.66 | 5.22 | 1236 | 1626 | 1727 | 1829 | 0% | 1261 |
| 12 | 60 | 10.94 | 5.49 | 1893 | 2463 | 2895 | 2922 | 0% | 1282 |

Raw JSON: `evaluation/results/load/c{1,4,8,12}.json`.

### What this shows

**Throughput plateaus at roughly 5.3 req/s from 4 users onward, while latency
grows linearly with concurrency.** That is saturation, and the shape is the
interesting part: beyond 4 concurrent users nothing goes faster, requests just
queue. p50 roughly doubles from 4 → 8 users and again from 8 → 12, which is
what a fully-occupied server looks like.

The bottleneck is CPU-bound query embedding in a single uvicorn process. BGE-M3
runs on CPU here, and every request pays for it before retrieval can start.

**Zero errors at every level**, including 12 concurrent users. Nothing timed
out, nothing 5xx'd, and the database stayed at 7 of 100 connections. The worker
queue stayed at depth 0 throughout, which is expected: answering a question
does no background work, so the worker is idle during this test and these
numbers say nothing about ingestion throughput.

**API memory is flat** — 1254 MB to 1282 MB across a 12× increase in load. The
~1.2 GB baseline is the BGE-M3 model resident in the API process, not a
per-request cost. Concurrency adds about 28 MB total.

### What this does not show

- **Ingestion capacity.** The worker was idle. Crawl and embed throughput is a
  different measurement and has not been made.
- **Anything about a hosted model.** The `extractive` provider does no network
  I/O. A Bedrock-backed provider would add a network round trip and its own
  rate limits, and no real Bedrock call has ever been made from this project.
- **Behaviour on a real corpus.** Four chunks means retrieval touches a trivial
  index. A corpus of thousands of chunks would change both latency and memory.
- **Production capacity.** A laptop sharing 20 cores between every tier and the
  load generator is not a deployment topology.

---

## 4. Dependency-failure behaviour

Not yet measured locally. The planned case — stop Redis, confirm the API
degrades with a clear error rather than hanging — is described in
[§9 of deployment.md](deployment.md) and has not been executed. Reported as
**not measured**, not as passing.

---

## 5. A note on the corpus used

The four chunks are from
`data/samples/SAMPLE-NOT-AU-BANK-fee-schedule.md`, which is **fictional test
data, clearly labelled as such, describing a bank that does not exist**. It
exists to prove the infrastructure path end to end.

**No authorised AU Bank content is indexed**, so no figure in this document
reflects performance against a real AU Bank corpus, and none of it may be
reported as AU Bank answer quality or accuracy. See
[access-request.md](access-request.md) for why.
