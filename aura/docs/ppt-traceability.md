# PPT-to-code traceability

Every technical claim made in the submission deck (`docs/ppt-outline.md`),
mapped to the code that implements it and the test that exercises it.

**How to read the status column.**

| Status | Meaning |
|---|---|
| **IMPLEMENTED AND TESTED** | Code exists, and a test in this repository exercises the behaviour. |
| **IMPLEMENTED, NOT FULLY VERIFIED** | Code exists and runs; no test pins the specific claim. |
| **PARTIALLY IMPLEMENTED** | Some of the claim holds; the rest is named in the gap column. |
| **BLOCKED BY EXTERNAL DEPENDENCY** | Built, but cannot be exercised without access we do not have. |
| **PROPOSED / NOT IMPLEMENTED** | Designed and documented; no running code. |

The rule applied throughout: **a slide may not say more than the code does.**
Where a draft claim outran the implementation, the claim was narrowed — the
"Correction applied" column records those, and they are already reflected in
`docs/ppt-outline.md`.

Test counts quoted here are from the run recorded in
[`docs/test-results.md`](test-results.md). Nothing in this file is an AU Bank
answer-accuracy figure; see the standing limitation in §4.

---

## 1. Architecture and retrieval claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 1 | BGE-M3 multilingual embeddings, 1024-d, L2-normalised, pinned revision | `apps/api/app/services/embeddings/bge_m3.py`, `factory.py`; dimension and revision asserted at load | `tests/integration/test_bge_m3_real.py` | IMPLEMENTED AND TESTED |
| 2 | PostgreSQL 16 + pgvector for dense search | `apps/api/app/services/retrieval/dense.py`; `migrations/` | backend `tests/integration/` retrieval suite | IMPLEMENTED AND TESTED |
| 3 | Hybrid retrieval — Postgres full-text **and** dense | `services/retrieval/keyword.py`, `dense.py`, `service.py` | backend retrieval tests | IMPLEMENTED AND TESTED |
| 4 | Reciprocal Rank Fusion over the two result sets | `services/retrieval/fusion.py` | backend retrieval tests | IMPLEMENTED AND TESTED |
| 5 | Reranking | `services/retrieval/rerank/cross_encoder.py`, `factory.py` | backend rerank tests | **PARTIALLY IMPLEMENTED** — a cross-encoder reranker ships, but `AURA_RERANKER_PROVIDER` defaults to `disabled` and `.env.example` leaves it disabled. The deck must not imply reranking is on by default. |
| 6 | LangGraph orchestration of the assistant workflow | `services/assistant/graph.py`, `state.py`, `nodes.py` | backend assistant suite | IMPLEMENTED AND TESTED |
| 7 | One SQL visibility predicate guards every retrieval path | `services/retrieval/filters.py` — `visible_chunk_predicate`, used by both retrievers | backend filter + tenancy tests | IMPLEMENTED AND TESTED |
| 8 | Evidence sufficiency check can abstain before drafting | `services/retrieval/evidence.py` | backend abstention tests | IMPLEMENTED AND TESTED |

## 2. Grounding and verification claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 9 | "No LLM writes our answers" — the shipped provider quotes source sentences | `services/answers/providers/extractive.py`; `.env.example` sets `AURA_ANSWER_PROVIDER=extractive` | backend answer-provider suite | IMPLEMENTED AND TESTED |
| 10 | A drafted claim must pass grounding, facts, citation and relevance, or be discarded | `services/answers/grounding.py`, `facts.py`, `relevance.py`, `entailment.py`, `service.py`; surfaced as `rejected_claim_count` | backend answer-verification suite | IMPLEMENTED AND TESTED |
| 11 | Claim-level citations with document and page | `schemas/answer.py` → `CitationRead`; rendered by `apps/web/src/features/answer/ClaimItem.tsx` | web `AnswerCard.test.tsx`, `groupCitations.test.ts` | IMPLEMENTED AND TESTED |
| 12 | Conflicting approved sources are shown, not resolved | `services/answers/conflicts.py`; `features/answer/ConflictPanel.tsx` | backend conflict tests; web `AnswerCard.test.tsx` | IMPLEMENTED AND TESTED |
| 13 | Stored answers are re-validated on read; an answer that could not be produced today is withdrawn | `services/conversations/revalidation.py`; `evidence_status` on the wire; `MessageBubble.tsx` withdrawn state | backend revalidation tests; web `App.test.tsx` | IMPLEMENTED AND TESTED |
| 14 | Citation URL validation — no composed URLs | `features/answer/groupCitations.ts` (`viewSourceUrl` rejects non-http, never overwrites a fragment); `features/sources/registry.ts` (`isSafeHttpUrl`) | web `groupCitations.test.ts` | IMPLEMENTED AND TESTED |
| 15 | Bedrock provider exists but is **never invoked** | `services/answers/providers/bedrock.py`; selected only by explicit config | — (deliberately unexercised) | IMPLEMENTED, NOT FULLY VERIFIED — correct as stated, *because* the deck says it is never invoked |

## 3. Ingestion, approval and refresh claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 16 | Sitemap discovery; every URL classified, every exclusion keeps its reason | `services/ingestion/web/`, `discovered_urls` table | backend crawl suite | IMPLEMENTED AND TESTED |
| 17 | Nothing is retrievable until an administrator approves it | `ApprovalStatus` on `sources`; checked at **read** time in `retrieval/filters.py` | backend approval + filter tests | IMPLEMENTED AND TESTED |
| 18 | Document versioning; a superseded version stops being retrievable without deletion | `repositories/source_versions.py`; `SourceVersionStatus.ACTIVE` in the visibility predicate | backend version tests | IMPLEMENTED AND TESTED |
| 19 | Incremental reprocessing — content-hash deduplication | `services/ingestion/`; vectors keyed by `(content_hash, model_name, model_revision)` | backend ingestion tests | IMPLEMENTED AND TESTED |
| 20 | 24-hour refresh job | `services/ingestion/jobs/scheduler.py` → `beat_schedule()`; wired in `apps/api/app/worker.py` | backend scheduler tests | **IMPLEMENTED, NOT FULLY VERIFIED** — the schedule is built and unit-tested, but no Celery Beat process has been observed completing a real 24-hour cycle in this repository. See `docs/limitations.md` §5. |
| 21 | An ingestion failure does not deactivate the last valid version | version promotion happens only after successful processing (`repositories/source_versions.py`) | backend version tests | IMPLEMENTED AND TESTED |
| 22 | Five documents obtained by hand, imported through the same route an official corpus would use | `POST /admin/sources/{id}/import`; `docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md` | backend import tests | IMPLEMENTED AND TESTED |
| 23 | Crawler receives HTTP 403 from the bank's edge; no bypass attempted | `docs/access-request.md`, `docs/crawl-operations.md`; honest user agent in `services/ingestion/web/fetcher.py` | `tests/unit/test_fetcher_headers.py` | **BLOCKED BY EXTERNAL DEPENDENCY** — accurately stated on slide 2 |

## 4. Multilingual and voice claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 24 | Answer comes back in the language asked | `services/answers/language.py`; `Answer.language` on the wire | backend language suite | IMPLEMENTED AND TESTED |
| 25 | Language detection 18/18, intent 16/16, referent resolution 16/16, multi-turn across a language switch 11/11 | `evaluation/` | the suites named in `docs/multilingual.md` | IMPLEMENTED AND TESTED — **these are understanding metrics on a small, repository-authored set, not AU Bank answer accuracy.** Sample sizes are stated because they are small. |
| 26 | An English quotation is never labelled a Hindi answer | `apps/web/src/features/answer/answerScript.ts`; `LanguageMismatchNotice.tsx` | web `answerScript.test.ts` | IMPLEMENTED AND TESTED |
| 27 | Voice: `faster-whisper` locally; no audio leaves the host; no external ASR | `services/ingestion/transcription/local_whisper.py`, `registry.py`; production refuses `asr_provider='mock'` | backend transcription tests | IMPLEMENTED AND TESTED |
| 28 | Transcript is always placed in the text box, never auto-sent | web composer voice flow | web composer tests | IMPLEMENTED AND TESTED |
| 29 | Hindi/Hinglish **answer quality** | — | — | **NOT CLAIMED.** No authorised Hindi corpus exists; slide 9's final bullet states this. |
| 30 | Voice **output** (TTS) | — | — | **PROPOSED / NOT IMPLEMENTED** — must not appear as a shipped feature. |

## 5. Security claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 31 | Retrieved content is data, never instruction | `services/answers/sanitise.py`, `scope.py`; `Evidence.untrusted` is always true | `tests/security/` prompt-injection suite | IMPLEMENTED AND TESTED |
| 32 | OTP, PIN, CVV, card and account numbers stripped before storage, before logging, and from the echoed question | `services/answers/credentials.py`; user bubble adopts the server's stored text | backend credential tests; web `App.test.tsx` | IMPLEMENTED AND TESTED |
| 33 | Account questions are handed off to authenticated channels; no transaction is performed | `services/assistant/intent.py` → `account_handoff`; `features/answer/SafeHandoff.tsx` | backend intent tests | IMPLEMENTED AND TESTED |
| 34 | Tenancy: history is owner-scoped before it reaches retrieval | `retrieval/filters.py` tenant predicate; composite foreign keys | backend tenancy tests | IMPLEMENTED AND TESTED |
| 35 | SSRF: every redirect hop re-validated against the allowlist | `services/ingestion/web/fetcher.py` | backend SSRF tests | IMPLEMENTED AND TESTED |
| 36 | JWT verification and admin role separation | `core/auth.py`; `AURA_ADMIN_SUBJECTS` | `tests/security/` auth suite | IMPLEMENTED AND TESTED |
| 37 | "Jailbreak-proof" | — | — | **NOT CLAIMED, and must never be.** The deck's own wording: we have not tested whether a *hosted* model resists an injection that evades these filters, because no hosted model has been invoked from this repository. |
| 38 | Regulatory compliance | — | — | **NOT CLAIMED.** No regulatory review has been performed. |

## 6. Widget and API claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 39 | One `<script>` tag, Shadow DOM, zero runtime dependencies, no CSS leakage | `packages/widget/src/widget.ts`, `styles.ts`; `package.json` has no runtime deps | widget suite (128 tests) incl. Playwright | IMPLEMENTED AND TESTED |
| 40 | Appearance, allowed origins and rate limits are server-owned | `apps/api/app/api/v1/routes/widget.py`, `widget_admin.py` | backend widget tests | IMPLEMENTED AND TESTED |
| 41 | A request from an unregistered origin is refused at the API, not hidden in the browser | widget session route origin check | backend widget-origin tests; live E2E (`127.0.0.1:4173` CORS-rejected while `localhost:4173` succeeded) | IMPLEMENTED AND TESTED |
| 42 | The widget uses the same versioned public API as the web app — no second answer path | `packages/widget/src/api.ts` targets `/api/v1/...` | widget + backend suites | IMPLEMENTED AND TESTED |
| 43 | No credentials in browser code | widget source carries no secret; session is server-minted | widget suite | IMPLEMENTED AND TESTED |
| 44 | API versioning | all routes under `/api/v1`; `docs/api-versioning.md` | backend route tests | IMPLEMENTED AND TESTED |
| 45 | **"89 widget tests"** (slide 11) | — | actual count is **128** | **Correction applied** — figure refreshed; see `docs/test-results.md`. |

## 7. Operations and cloud claims

| # | PPT claim | Code evidence | Test evidence | Status |
|---|---|---|---|---|
| 46 | Stateless API, horizontally scalable | no in-process session state; Redis-backed rate limiting | — | IMPLEMENTED, NOT FULLY VERIFIED — never run multi-instance |
| 47 | Celery on Redis for background jobs | `services/ingestion/jobs/celery_app.py`, `worker.py` | backend job tests | IMPLEMENTED AND TESTED |
| 48 | Health and readiness endpoints | `/health/live`, `/health/ready`; `services/health/probes.py` | backend health tests | IMPLEMENTED AND TESTED |
| 49 | Structured logging with no secret leakage | `structlog` config; `tests/unit/test_fetcher_headers.py` asserts a bearer token never reaches the log | backend logging tests | IMPLEMENTED AND TESTED |
| 50 | Local load figures | `docs/load-testing.md` | the runs recorded there | IMPLEMENTED AND TESTED — **explicitly labelled as one laptop, not production capacity** |
| 51 | AWS architecture, deploy scripts, cost model | `deploy/`, `docs/deployment.md` | — | **PROPOSED / NOT IMPLEMENTED.** No AWS resource has been provisioned. Slide 12 says "designed for the Finale, not deployed", which is the only acceptable phrasing. |
| 52 | Docker reproducibility | `docker-compose.yml`, `deploy/` | — | IMPLEMENTED, NOT FULLY VERIFIED — compose is used daily for Postgres and Redis; the production image has not been built in CI |
| 53 | **"2,477 backend · 305 frontend · 89 widget tests"** (slide 12) | — | actual counts in `docs/test-results.md` | **Correction applied** — all three figures were stale. |

---

## 8. Corrections this audit required

1. **Stale test counts** on slides 11 and 12, and in five documents under
   `docs/`. Refreshed from an executed run and centralised in
   `docs/test-results.md` so there is one number to update next time.
2. **Reranking** (claim 5) reads as a shipped, active capability. It ships but
   is **off by default**. Any slide or document mentioning it must say so.
3. **24-hour refresh** (claim 20) is built and unit-tested but has never been
   observed completing a real cycle. Recorded as a limitation rather than
   downgraded, because the code and schedule are real.

## 9. Claims deliberately absent from the deck

Listed so a reviewer can confirm the omissions are intentional:

- AU Bank answer accuracy — no authorised corpus, so no figure exists.
- Hindi/Hinglish answer quality — understanding is measured; answering is not.
- Production capacity, uptime or latency SLOs — never measured off one laptop.
- Any deployed cloud environment.
- Voice output / text-to-speech.
- Jailbreak resistance or regulatory compliance.
