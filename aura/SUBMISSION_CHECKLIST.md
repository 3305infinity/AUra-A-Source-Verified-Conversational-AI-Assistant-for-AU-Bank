# AUra — final submission checklist

Everything that must be true, verified, or handed to a human before the Round 3
entry goes in. Each line is marked **VERIFIED**, **BLOCKED**, **NOT TESTED**, or
**HUMAN ACTION**.

Verified means a command was run and its output read. It does not mean a
document asserts it.

Last run: **19 Dec 2026**.

---

## A. Before you present — the five-minute preflight

| # | Check | How | Status |
|---|---|---|---|
| A1 | Docker containers up | `docker ps` shows `aura-postgres` (5433), `aura-redis` (6380) | VERIFIED |
| A2 | **API is in submission mode** | API log contains `corpus_mode_selected configured=submission` | VERIFIED |
| A3 | Frontend reachable | `http://localhost:5173` loads | VERIFIED |
| A4 | Ask "What are the fees and charges?" → **Not enough evidence** | by hand | VERIFIED (`ad-01`) |
| A5 | No synthetic text on screen | no `Example Bank`, `sample-rupees`, `FICTIONAL`, `Testbank`, `SAMPLE-NOT-AU-BANK` | VERIFIED — 0 leaks across 49 conversations |

**A2 is the one that ruins the demo if skipped.** In development mode the
synthetic fixtures are visible and the demo shows invented banking answers.

---

## B. Code and correctness

| # | Item | Status |
|---|---|---|
| B1 | Synthetic banking content cannot reach a submission-mode answer | VERIFIED — live scan, 49 conversations, 0 leaking messages (was 19) |
| B2 | Product discovery uses the same corpus restriction as FAQ retrieval | VERIFIED — single `visible_chunk_predicate`, no sixth path |
| B3 | Stored/replayed answers are re-validated against current policy | VERIFIED — `conversations/revalidation.py`, 15 integration + 13 unit tests |
| B4 | Empty authorised corpus produces an honest empty state | VERIFIED (`ad-01`, `ad-02`, `ad-03`) |
| B5 | Product discovery is **not** disabled to achieve B1 | VERIFIED — comparison still runs and declines for lack of evidence, not by a feature flag |
| B6 | One submission → one user message; one response → one assistant message | VERIFIED — browser trace, exactly one `POST .../messages` per submission |
| B7 | No duplication on reload, thread switch, retry or reopen | VERIFIED (`ad-18`, 4 counting tests) |
| B8 | Historical messages preserved, none deleted | VERIFIED — withheld turns keep the question and replace only the answer |
| B9 | Claims rendered as Markdown; table rows not run together | VERIFIED |
| B10 | Truncated claims flagged, never completed | VERIFIED — `[…continues in the source]`, `[the source sentence starts earlier…]` |
| B11 | Verbatim claims never relabelled as paraphrase or vice versa | VERIFIED |
| B12 | Source metadata: title, filename, URL, section, page, effective date, fetch date, index date, version — each shown or explicitly labelled unavailable | VERIFIED (`ad-15`, `ad-19a`) |
| B13 | No fabricated metadata anywhere | VERIFIED |
| B14 | Hindi/Hinglish Unicode preserved | VERIFIED (`ad-07`, `ad-08`) |
| B15 | EMI uses only user-supplied values; no hidden defaults | VERIFIED — `inferred_fields: []`, all three inputs from the form |
| B16 | EMI arithmetic independently checked | VERIFIED — 72 tests by amortisation simulation, not by re-deriving the formula |
| B17 | "Calculated by code, not by AI" + illustrative-only disclaimer present | VERIFIED (`ad-06`) |
| B18 | No user-entered rate displayed as an official AU Bank rate | VERIFIED — assumption list says "It is NOT an AU Bank rate" |
| B19 | Currency shown in Indian digit grouping, consistently in prose and card | VERIFIED |

---

## C. Tests and builds

All figures below are from the final run on 19 Dec 2026. None is carried
forward from an earlier run. Two checks are not clean and are listed at the
bottom rather than omitted.

| # | Suite | Command | Status |
|---|---|---|---|
| C1 | Backend | `pytest tests/ -q` | VERIFIED — **2268 passed, 2 skipped, 0 failed**, exit 0 (19:10) |
| C2 | Frontend | `npx vitest run` (from `apps/web`) | VERIFIED — **298 passed**, 18 files |
| C3 | Widget | `npx vitest run` (from `packages/widget`) | VERIFIED — **89 passed**, 4 files |
| C4 | TypeScript | `npx tsc -b --force` | VERIFIED — exit 0 |
| C5 | ESLint | `npx eslint .` | VERIFIED — exit 0 |
| C6 | Ruff | `ruff check apps/api/app tests scripts` | VERIFIED — all checks passed |
| C7 | Production web build | `npx vite build` | VERIFIED — exit 0, 611.10 kB JS / 43.55 kB CSS |
| C8 | Widget ESM/CJS/IIFE | `npm run build` | VERIFIED — exit 0; 38.24 / 31.09 / 31.93 kB |
| C9 | `npm pack` | `npm pack --dry-run` | VERIFIED — 17 files, 139.3 kB packed, **not published** |
| C10 | Browser regression | `node scripts/capture_request_ad.mjs` | VERIFIED — 19 flows, 19 ok, 0 errors |
| C11 | OpenAPI spec current | `python scripts/export_openapi.py` + `pytest tests/contract` | VERIFIED — 45 paths, 146 contract tests pass |

**No test may be marked passed if it was not completed.** Skips are reported
as skips; the 2 backend skips are both *"extra is installed; this path is not
reachable"* guards.

Two checks that are **not** clean, reported rather than omitted:

| Check | Result | Assessment |
|---|---|---|
| `mypy apps/api/app` | 1 error in 187 files (`corpus/suggestions.py:355`) | **Pre-existing**, unmodified file, annotation narrowness not a runtime fault |
| `ruff format --check .` | 11 of 322 files would reformat | 5 pre-existing and untouched; the files changed here are clean |

---

## D. Evaluation

| # | Item | Status |
|---|---|---|
| D1 | Three dataset families kept in separate files | VERIFIED — `au_bank.jsonl`, `hand_authored.jsonl`, `synthetic_testbank.jsonl` |
| D2 | **AU Bank accuracy** | **NOT TESTED** — `au_bank.jsonl` holds 0 examples, report prints `NOT RUN` |
| D3 | No synthetic figure presented as AU Bank accuracy | VERIFIED — the report refuses to print an overall score and says so |
| D4 | Benchmark re-run after all Request AD changes | VERIFIED — 61 examples, 12 failing, **identical to the prior run**: no regression |
| D5 | Adversarial security suite | VERIFIED — all CONTROL-tier cases pass |
| D6 | Multilingual understanding | VERIFIED — detection 18/18, intent 16/16, referents 11/11 |
| D7 | Model-tier injection resistance | **NOT TESTED** — no Bedrock invocation has ever been made |
| D8 | Retrieval thresholds calibrated | **BLOCKED** — needs an authorised corpus |

---

## E. Deliverables

| # | Deliverable | File | Status |
|---|---|---|---|
| E1 | Submission readiness report | `ROUND3_SUBMISSION_READINESS.md` | VERIFIED |
| E2 | Architecture diagram | `docs/architecture.md` | VERIFIED |
| E3 | Ingestion + retrieval flow diagram | `docs/data-flow.md` | VERIFIED |
| E4 | API documentation | `docs/api-contract.md`, `docs/openapi/v1.json` | VERIFIED |
| E5 | Widget integration documentation | `docs/widget-integration.md`, `docs/widget-security.md` | VERIFIED |
| E6 | Evaluation methodology and results | `docs/evaluation.md`, `evaluation/results/latest/` | VERIFIED |
| E7 | Evaluation dataset | `evaluation/datasets/v1/` | VERIFIED |
| E8 | Security threat model | `docs/threat-model.md`, `docs/security-model.md` | VERIFIED |
| E9 | Adversarial test report | `docs/adversarial-evaluation.md` | VERIFIED |
| E10 | Local load-test report | `docs/load-testing.md`, `evaluation/results/load/` | VERIFIED (local only) |
| E11 | Cost estimate with assumptions | `docs/deployment.md` §3 | VERIFIED as an **estimate**; no AWS resource created, no charge incurred |
| E12 | Limitations + model/provider disclosure | `docs/limitations-and-disclosure.md` | VERIFIED |
| E13 | Demo script | `docs/demo-script.md` | VERIFIED |
| E14 | Screenshot index | `docs/screenshots/README.md` | VERIFIED |
| E15 | PPT content outline | `docs/ppt-outline.md` | VERIFIED |
| E16 | This checklist | `SUBMISSION_CHECKLIST.md` | VERIFIED |
| E17 | PS requirement traceability matrix | `docs/ps-traceability.md` | VERIFIED |

---

## F. Mandatory disclosures — must appear in the deck *and* the demo

Each of these is required by Request AD §I. Tick only when it is actually on a
slide and actually said aloud.

| # | Disclosure | Where | Status |
|---|---|---|---|
| F1 | Current answer provider is **extractive**; no LLM writes answers | PPT slide 2 & 4 | VERIFIED |
| F2 | Embedding model is **BAAI/bge-m3**, 1024-d, CPU | PPT slide 4 | VERIFIED |
| F3 | Retrieval is **hybrid keyword + dense, RRF-fused**; reranker disabled | PPT slide 4 | VERIFIED |
| F4 | What is implemented vs. estimated | PPT slide 10 | VERIFIED |
| F5 | **AU Bank's authorised corpus is not indexed** | PPT slide 2, demo §0 | VERIFIED |
| F6 | **AU Bank answer accuracy is therefore not established** | PPT slide 2, demo §0 | VERIFIED |
| F7 | Bedrock exists but has never been invoked | PPT slide 2 & 9 | VERIFIED |
| F8 | AWS figures are estimates; nothing was provisioned | PPT slide 10 | VERIFIED |

---

## G. Repository safety

| # | Check | Status |
|---|---|---|
| G1 | No secrets committed; no `.env` value in any report | VERIFIED |
| G2 | `Cook_GPT-main/` untouched | VERIFIED |
| G3 | No Git history rewritten, reset, stashed or discarded | VERIFIED |
| G4 | Request AD work left **uncommitted**, as instructed | VERIFIED |
| G5 | No AWS API called, no cloud resource created | VERIFIED |
| G6 | No website access control bypassed | VERIFIED — fetch stopped at 403 and reported |
| G7 | No wildcard dependency versions | VERIFIED |
| G8 | Widget **not published** to npm | VERIFIED — `--dry-run` only |

---

## H. HUMAN ACTION — things no amount of code can finish

These are the only open items. Each needs a person, not a commit.

| # | Action | Who | Blocks |
|---|---|---|---|
| H1 | **Obtain authorised AU Bank content** — a document bundle, a feed, or an allowlisted crawl path. The import path (`ingestion/importing.py`) is built and waiting. | Organisers / AU Bank | D2, D8, and every AU Bank accuracy claim |
| H2 | **Obtain a question set written by someone who knows the real documents**, so thresholds can be calibrated and accuracy measured | Organisers / AU Bank | D8 |
| H3 | Decide whether an LLM provider is wanted in the loop; if so, supply credentials and a model id | Organisers | D7 |
| H4 | Send the access request in `docs/access-request.md` if it has not been sent | Team | H1 |
| H5 | Build the actual slide deck from `docs/ppt-outline.md` | Team | submission |
| H6 | Decide whether to commit the Request AD working tree (currently uncommitted by instruction) | Team | submission |

---

## Readiness classification

**READY WITH DISCLOSED LIMITATIONS.**

The system is built, tested and honest about what it cannot do. The single
blocker — no authorised AU Bank corpus — is an access problem owned by H1, not
an engineering gap, and the product's behaviour in its presence (abstain, say
why, do not improvise) is itself the thing being demonstrated.

It would be **BLOCKED** only if the entry were required to demonstrate AU Bank
answer accuracy. It is not READY without qualification, because that
accuracy is genuinely unestablished and no one should be allowed to infer
otherwise from a synthetic score.
