# Test results

The single authoritative record of what was executed and what it returned.
Other documents link here rather than carrying their own copies of these
numbers, because six copies of a count is six chances to be stale — which is
exactly the state this file was created to end.

**Run date: 20 December 2026.** Machine: one Windows 11 laptop. Python 3.11.9
in `aura/.venv`, Node 20, PostgreSQL 16 + pgvector and Redis in Docker.

Every figure below came from the command shown in the same row. Nothing here
is estimated, extrapolated or carried over from an earlier run.

---

## 1. Automated suites

| Suite | Command | Result |
|---|---|---|
| Backend (unit, integration, API, contract, security) | `pytest -q -p no:randomly` | **2,625 passed, 2 skipped** — 25 min 50 s |
| Frontend | `cd apps/web && npx vitest run` | **341 passed**, 22 files — 35 s |
| Widget (incl. Playwright against a real browser) | `cd packages/widget && npm test` | **128 passed**, 6 files — 35 s |
| **Total** | | **3,094 passed, 2 skipped, 0 failed** |

The two skips are deliberate and self-describing: both are guards that skip
when an optional extra *is* installed, because the code path they cover is
then unreachable.

```
SKIPPED [1] tests/unit/test_embeddings.py:161: embeddings-local extra is installed
SKIPPED [1] tests/unit/test_extractors.py:240: the 'media' extra is installed; this path is not reachable
```

## 2. Static analysis, types and builds

| Check | Command | Result |
|---|---|---|
| Backend lint | `ruff check .` | **clean** |
| Backend format | `ruff format --check .` | **clean** (347 files) |
| Backend types | `mypy apps/api/app` | **clean** (194 source files) |
| Frontend types | `cd apps/web && npx tsc --noEmit` | **clean** |
| Frontend lint | `cd apps/web && npx eslint src` | **clean** |
| Frontend build | `cd apps/web && npm run build` | **success**, 1,981 modules, 24.3 s |
| Widget types | `cd packages/widget && npx tsc --noEmit` | **clean** |
| Widget lint | `cd packages/widget && npx eslint .` | **clean** |
| Widget build | `cd packages/widget && npm run build` | **success**, `aura.js` 35.47 kB (12.59 kB gzipped) |

The frontend build emits one warning — a chunk above 500 kB. It is
pre-existing, it is a code-splitting suggestion, and it is not an error.

## 3. Database

| Check | Command | Result |
|---|---|---|
| Migrations from an empty database | `alembic upgrade head` against a freshly created DB | **success**, `0001_initial` → `0009_discovery_depth`, all nine applied |
| Model/schema drift | `alembic check` | **"No new upgrade operations detected"** |

The throwaway database was created for the check and dropped afterwards. No
existing database was modified.

## 4. Live API verification

Against a locally running API in **submission** corpus mode, with the real
indexed corpus. These are live HTTP calls, not mocks.

| Check | Result |
|---|---|
| `GET /api/v1/corpus/status` | `state=ready`, **3 authorised documents / 84 chunks**, 3 provisional / 30 |
| Grounded answer — "What are the charges for a debit card?" | `status=completed`, `state=answered`, `provider=extractive`, 2 claims, each cited to `e01-savings-soc-en.pdf` page 4 |
| Future-period disclosure — "…charge in 2030?" | `state=answered`, 4 claims kept, limitation present: *"A charge for 2030 cannot be confirmed from the currently available published documents…"* |
| Future-period **negative** control — same question without a year | limitation correctly **absent** |

### Retrieval visibility, verified by running the predicate

`visible_chunk_predicate` was executed directly against the corpus in both
modes rather than read and believed:

```
development   e01 58 · e16 13 · e17 13 · card-partial.html 2 · SAMPLE-NOT-AU-BANK 2
submission    e01 58 · e16 13 · e17 13
```

This confirms the two claims that matter: the reserved-host rule keeps the
`testbank.invalid` fixture out of submission mode, and an upload with no
approved source is excluded there too. **No synthetic content is retrievable
in submission mode.**

## 5. Secrets

| Check | Result |
|---|---|
| Secret-shaped strings in tracked files (AWS keys, `sk-`, `ghp_`, private keys, JWTs) | **none** |
| `.env` committed | **no** — covered by `.gitignore` in both the repo root and `aura/` |
| Build artefacts, `__pycache__`, logs or `var/` committed | **none** — 683 tracked files |

## 6. What these numbers are *not*

- **Not an AU Bank answer-accuracy figure.** No authorised corpus is indexed;
  `evaluation/datasets/v1/au_bank.jsonl` holds **0 examples** and says so in
  its own header. See `docs/limitations.md` §1.
- **Not production capacity.** Load figures in `docs/load-testing.md` were
  measured on one laptop and are labelled as such.
- **Not a multilingual accuracy claim.** The multilingual results in
  `docs/multilingual.md` measure *understanding* on a small, repository-
  authored set; sample sizes are stated there because they are small.
- **Not a security guarantee.** The suites pass; see `docs/security.md` §5 for
  what is explicitly not claimed.

## 7. Reproducing this

```bash
cd aura
docker compose up -d                       # Postgres 5433, Redis 6380
pytest -q -p no:randomly                   # backend
(cd apps/web && npx vitest run && npx tsc --noEmit && npx eslint src && npm run build)
(cd packages/widget && npm test && npx tsc --noEmit && npx eslint . && npm run build)
ruff check . && ruff format --check . && mypy apps/api/app
```

Backend integration tests refuse to run against a database URL that does not
contain `test`, so they cannot be pointed at real data by accident.
