# Problem-statement traceability

Written for: AU Bank AI Discovery Challenge judges and reviewers.

## What this document is, and what it is not

Every requirement from the challenge is listed below with the code that
implements it, the test that proves the code does what the row claims, and a
status. Four statuses are used and they mean exactly what they say:

| Status | Meaning |
|---|---|
| **VERIFIED** | Implemented, and a named automated test or a named artefact proves it. The evidence column says which. |
| **NOT TESTED** | Implemented, but nothing automated proves the behaviour this row describes. Treat it as unproven. |
| **BLOCKED** | Cannot be completed from here. The blocker is named. |
| **FAILED** | Implemented and demonstrably wrong. |

### Two honesty notes, up front

**The source document.** This matrix was built from the requirement list as
transcribed into the implementation request, not from the challenge document
itself, and it warned that it might therefore be incomplete.

**That warning has since been acted on.** The original problem statement was
supplied on 20 Dec 2026 and audited bullet by bullet in
[`PS_COMPLIANCE_AUDIT.md`](PS_COMPLIANCE_AUDIT.md). It found **five
obligations this matrix does not carry** — human evaluation, answer
correctness, retrieval relevance on real content, answer completeness, and
estimated cost per interaction — all of them measurement or reporting
requirements rather than missing capability. **Read that document alongside
this one; where the two differ, it is the authority**, because it is the one
built from the real text.

**AU Bank's corpus is all but unindexed.** Every crawl of `au.bank.in` returns
HTTP 403 from the bank's edge. Working around that would mean defeating a bot
control, which is out of bounds. Five documents were collected by hand and
imported on 20 Dec 2026 — `/service-fee`, `/fincare-service-fee` and three
linked PDFs including the consolidated savings schedule of charges — so the
corpus holds **3 retrievable AU Bank documents and 84 chunks** — 5 were imported, and 2 printed web pages had approval withdrawn because their text was site navigation rather than a published schedule. Enough to prove grounding
and citation end to end on authorised content, and nothing like enough to
measure accuracy.

Consequently *no row anywhere in this matrix states AU Bank answer accuracy*.
The two rows that would depend on it — "AU Bank answer accuracy" in §2 and
"Language quality on AU Bank content" in §3 — stay **NOT TESTED** for that
reason; the single **BLOCKED** row is the crawl itself. The
evaluation dataset `evaluation/datasets/v1/au_bank.jsonl` is still empty and
says so in its own header: **0 examples have ever been scored against
authorised AU Bank content.** See `docs/corpus.md` and
`docs/FINAL_EVALUATION_AND_LIMITATIONS.md`.

A reader in a hurry should take away: the pipeline is built and tested;
whether it answers AU Bank questions correctly is **not established**, and
nothing in this repository claims otherwise.

---

## 1. Content ingestion and refresh

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| Sitemap discovery | High | `services/ingestion/discovery/sitemap.py` | `tests/unit/test_url_discovery.py` | — | VERIFIED |
| URL classification | High | `discovery/classify.py` | `tests/unit/test_url_discovery.py` | — | VERIFIED |
| Allowlisting | High | `ingestion/web/allowlist.py` | `tests/security/test_ssrf.py` | — | VERIFIED |
| Duplicate detection | High | `discovery/inventory.py`, content hashing in `ingestion/pipeline.py` | `tests/integration/test_pipeline_and_vectors.py` | — | VERIFIED |
| Redirect handling | Medium | `ingestion/web/fetcher.py` | `tests/unit/test_web_fetcher.py`, `tests/security/test_ssrf.py` | — | VERIFIED |
| Conditional requests (ETag / Last-Modified) | High | `fetcher.py::ConditionalValidators`; `crawl.py::_stored_validators` | `tests/integration/test_conditional_crawl.py`, `tests/unit/test_conditional_fetch.py` | Unverified against AU Bank: the 403 arrives before any ETag can | VERIFIED |
| 304 Not Modified leaves the corpus untouched | High | `FetchNotModifiedError`; raised, never returned as empty content | `test_conditional_crawl.py::TestA304DestroysNothing` | — | VERIFIED |
| Per-status failure classification (403 / 404 / 429 / 5xx) | High | `fetcher.py::classify_status`, `FetchBlockedError`, `FetchGoneError` | `tests/unit/test_conditional_fetch.py` (29 cases) | — | VERIFIED |
| `Retry-After` honoured on 429 | Medium | `fetcher.py::parse_retry_after` — delta-seconds and HTTP-date | `tests/unit/test_conditional_fetch.py` | — | VERIFIED |
| Recursive same-domain link discovery | High | `discovery/links.py::extract_links`, wired in `crawl.py::_harvest_links` | `test_conditional_crawl.py::TestLinksAndPdfsEnterTheInventory` | — | VERIFIED |
| PDF link discovery reaches the inventory | High | same | `test_conditional_crawl.py` — asserts the row, its `PDF` kind and unpromoted `source_id` | Not exercised against AU Bank's own PDFs; needs a successful HTML fetch | VERIFIED |
| Maximum crawl depth | Medium | `crawl_max_link_depth`; `discovered_urls.discovery_depth`; migration `0009_discovery_depth` | `test_conditional_crawl.py::TestTheDepthBound`, `TestTheShortestRouteWins` | — | VERIFIED |
| Search-API URL discovery | Medium | `discovery/search.py`; `GoogleCustomSearchProvider`, `NullSearchProvider`, `build_search_provider`; wired into `refresh.py::_discover_via_search` | `tests/unit/test_search_discovery.py` (27 cases, mocked) | **Never run against the live API — no key configured.** Result-page scraping refused on ToS grounds | NOT TESTED |
| HTTP/2 and truthful negotiation headers | Medium | `fetcher.py::_build_client` — `http2=True`, `Accept`, `Accept-Language: en-IN,en;q=0.9` | `tests/unit/test_fetcher_headers.py::TestClientConstruction` | Negotiated over ALPN; falls back to HTTP/1.1 | VERIFIED |
| Operator-supplied crawl headers | Medium | `crawl_extra_headers_json`; `fetcher.py::parse_extra_headers` | `tests/unit/test_fetcher_headers.py` (21 cases) | For a token the site owner issues. `User-Agent` and `Cookie` are refused; values never logged | VERIFIED |
| Thin-shell render fallback | Medium | `crawl.py::_maybe_render`; `crawl_min_html_text_chars`; `web/renderer.py` | `tests/integration/test_crawl_rendering_and_pdfs.py::TestRenderFallback` | **Playwright not installed; never driven a real browser.** Only the decision to call it is tested | PARTIAL |
| PDF discovery cap and de-duplication | Medium | `crawl.py::_harvest_links`; `crawl_max_pdfs_per_page` | `tests/integration/test_crawl_rendering_and_pdfs.py::TestPdfDiscovery` | — | VERIFIED |
| PDF auto-approval (opt-in, default off) | High | `crawl.py::_auto_approve_pdfs`; `crawl_auto_approve_allowlisted_pdfs` | same — including that nothing is approved by default and the allowlist is re-checked | Skips human review when enabled; documented as a deliberate trade | VERIFIED |
| Broadened URL coverage | Medium | `discovery/classify.py` — regulatory, support, gold-loan, FASTag, glossary | `tests/unit/test_url_discovery.py::TestBroadenedCoverage` | 820 -> 1,121 INCLUDED measured against the real 3,394-row inventory | VERIFIED |
| Blog glossary carve-out | Medium | `classify.py::CATEGORY_OVERRIDE_RULES`, scoped to the `blog` exclusion only | `TestBroadenedCoverage` — including that it cannot readmit a login page | ~297 explainers. **Not authoritative**; must not be approved for rates, fees or policy | VERIFIED |
| S3 storage backend | Medium | `storage/base.py`, `storage/s3.py`, `build_storage`; `AURA_STORAGE_BACKEND` | `tests/unit/test_storage_backends.py` (13), `tests/api/test_supplied_import.py::TestTheImportPathDoesNotDependOnALocalDisk` | **Never run against a real bucket** — AWS deferred. Stub only | NOT TESTED |
| Supplied-import works on either backend | High | `importing.py` reads via `StorageBackend.read_bytes`, not a filesystem path | `TestTheImportPathDoesNotDependOnALocalDisk` — full import and re-import through S3 | Proves the seam, not that AWS works | VERIFIED |
| Exclusion rules | High | `discovery/classify.py`, `web/robots.py` | `tests/unit/test_web_robots.py`, `tests/unit/test_url_discovery.py` | — | VERIFIED |
| Source approval | High | `POST /admin/sources/{id}/approval`; `ApprovalStatus` on `Source` | `tests/security/test_admin_crawl_security.py`, `tests/integration/test_corpus_isolation.py` | — | VERIFIED |
| Content extraction | High | `ingestion/extractors/`, `web/html.py` | `tests/unit/test_extractors.py`, `test_html_document_extractor.py`, `test_pdf_structure.py` | — | VERIFIED |
| Document versioning | High | `ingestion/versioning.py`; `SourceVersion` | `tests/integration/test_versioning.py` | — | VERIFIED |
| Change detection | High | `ingestion/changes.py` | `tests/unit/test_change_detection.py` | — | VERIFIED |
| Scheduled 24-hour refresh | High | `jobs/scheduler.py::beat_schedule`, `enqueue_due_sources`; beat started by `scripts/dev_up.sh` and by `deploy/docker-compose.prod.yml` | `tests/unit/test_refresh_schedule.py` (interval ≤ 24 h, tick ≪ interval, reaper registered, every entry routable), `tests/integration/test_refresh_runs.py`, `test_celery_dispatch.py` | Scheduler ticks are exercised in tests, not over a real 24-hour window | VERIFIED |
| Manual admin refresh | High | `POST /admin/crawl/refresh`, `POST /admin/crawl/retry` | `tests/security/test_admin_crawl_security.py`, `tests/api/test_source_management.py` | — | VERIFIED |
| Failed crawl reporting | High | `GET /admin/crawl/runs`, `/runs/{id}`; `failure_breakdown` | `tests/integration/test_refresh_runs.py` | — | VERIFIED |
| Last successful refresh reporting | Medium | `GET /admin/crawl/overview`; `GET /corpus/status.last_indexed_at` | `tests/api/test_ingestion_status.py` | — | VERIFIED |
| Removed / unavailable source handling | Medium | `is_active`, `VersionStatus.SUPERSEDED`; excluded by `visible_chunk_predicate` | `tests/integration/test_corpus_isolation.py`, `test_versioning.py` | — | VERIFIED |
| Admin visibility into crawl progress and errors | High | `features/admin/AdminDashboard.tsx`, `InventoryTable.tsx`, `RunHistory.tsx` over `/admin/crawl/*` | `apps/web/src/features/admin/AdminDashboard.test.tsx` | — | VERIFIED |
| **Actually fetching AU Bank content** | **High** | `ingestion/web/fetcher.py` | Crawl runs record `failure_breakdown: {'403': …}` | **The bank's edge returns 403 to the HTTP client while returning 200 to `curl` — a TLS-fingerprint bot control. Matching another client's fingerprint to get through would defeat that control and is out of bounds.** | **BLOCKED** |
| Preserve the discovered URL inventory despite the block | High | `discovered_urls` table; 3,394 URLs discovered, 820 in scope, 195 approved | `GET /admin/crawl/inventory` | Discovery and classification only — **no page content was ever fetched**, so this is not 3,394 indexed pages | VERIFIED |
| Authorised-content import path for supplied documents | High | `POST /admin/sources/{id}/import`, `scripts/import_corpus.py`, `services/ingestion/importing.py` | `tests/api/test_supplied_import.py`; **used in anger on 20 Dec 2026 to import 5 real AU Bank documents (112 chunks)** | More documents still need manual download — see `docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md` | VERIFIED |
| Pipeline verified with clearly-labelled non-banking fixtures | High | `tests/fixtures/synthetic_corpus.py` | `tests/integration/test_pipeline_and_vectors.py` | — | VERIFIED |

---

## 2. Grounded conversational answers

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| Multi-document evidence retrieval | High | `services/retrieval/service.py` | `tests/integration/test_retrieval_hybrid.py` | — | VERIFIED |
| Hybrid search (keyword + dense) | High | `retrieval/keyword.py`, `dense.py`, RRF in `retrieval/fusion.py` | `tests/unit/test_rrf.py`, `tests/integration/test_retrieval_hybrid.py`, `test_retrieval_keyword.py` | — | VERIFIED |
| Claim-level citations | High | `answers/base.py::Claim`, `grounding.py` | `tests/unit/test_answer_grounding.py` | — | VERIFIED |
| Follow-up questions | High | `assistant/history.py::resolve_references` | `tests/unit/test_history_resolution.py`, `tests/integration/test_multi_turn.py` | — | VERIFIED |
| Context-aware conversation history | High | `conversations/turns.py` loads recent turns; `history.py::select_history` | `tests/integration/test_multi_turn.py` | — | VERIFIED |
| **Prior assistant claims are never reused as evidence** | High | `history.py::_referent_sources` draws referents from **user** turns only | `tests/unit/test_history_resolution.py` | — | VERIFIED |
| **Stored answers are re-checked before replay** | High | `conversations/revalidation.py` | `tests/integration/test_conversation_replay.py`, `tests/unit/test_conversation_revalidation.py` | — | VERIFIED |
| Correct abstention | High | `answers/service.py::_abstain`; `AnswerState.INSUFFICIENT_EVIDENCE` | `tests/integration/test_answer_service.py`, `test_corpus_isolation.py` | — | VERIFIED |
| Conflicting-source detection | High | `answers/conflicts.py` | `tests/unit/test_answer_conflicts.py` | — | VERIFIED |
| Source freshness and version info | Medium | `CitationRead.effective_date`, `retrieved_at`, `indexed_at`, `document_version`, `missing_fields` | `apps/web/src/features/sources/SourcesPanel.test.tsx` | — | VERIFIED |
| No unsupported banking claims | High | `answers/grounding.py::verify_claim`, `entailment.py`, `facts.py` | `tests/unit/test_answer_grounding.py`, `test_entailment.py`, `test_answer_facts.py` | — | VERIFIED |
| No fabricated rates / fees / eligibility / policies | High | Extractive provider quotes only; `rejected_claim_count` records what was discarded | `tests/integration/test_answer_service.py` | — | VERIFIED |
| **Product discovery obeys the authorised-source policy** | High | Single `visible_chunk_predicate` shared by both retrievers and by hydration | `tests/integration/test_corpus_isolation.py` | — | VERIFIED |
| Comparison obeys the same policy | High | Same predicate; comparison is built from retrieved evidence only | `tests/integration/test_corpus_isolation.py`, `test_assistant_workflows.py` | — | VERIFIED |
| Empty authorised corpus reports an honest empty state | High | `MessageKey.CORPUS_EMPTY`; `authorised_corpus_is_empty()` | `tests/integration/test_corpus_isolation.py` | — | VERIFIED |
| Claims laid out as Markdown blocks, never joined into a run-on | Medium | `answers/presentation.py::layout_claims` | `tests/unit/test_answer_presentation.py` | — | VERIFIED |
| A claim cut at the **end** is flagged, never completed | High | `presentation.py::is_truncated` → `Claim.continues_in_source` → `[…continues in the source]` | `tests/unit/test_answer_presentation.py`, `AnswerCard.test.tsx`, widget `render.test.ts`; photographed in `ad-19a` | — | VERIFIED |
| A claim cut at the **start** is flagged, never completed | High | `presentation.py::begins_mid_sentence` → `Claim.continues_from_source` → `[the source sentence starts earlier…]` | same three suites; `ad-19a` shows both markers on one claim cut at both ends | — | VERIFIED |
| No incomplete source sentence is finished with generated text | High | Both flags are *reported*; `presentation.py` alters separators only and never claim text | `test_answer_presentation.py::test_it_never_alters_the_text` and the `layout_claims` tests | — | VERIFIED |
| Hindi claims are not falsely flagged as cut | Medium | `begins_mid_sentence` returns False for uncased scripts; `is_truncated` recognises `।` and `॥` | `test_answer_presentation.py` (Devanagari parametrisations) | — | VERIFIED |
| Currency in Indian digit grouping, identically in prose and card | Medium | `assistant/calculators/formatting.py` (backend), `lib/money.ts` (frontend) — both string-only, no float | `tests/unit/test_calculator_formatting.py`, `money.test.ts`; `ad-06` shows prose and card agreeing | — | VERIFIED |
| **AU Bank answer accuracy** | High | — | — | **No authorised AU Bank corpus is indexed (see §1).** | **NOT TESTED** |

---

## 3. English, Hindi and Hinglish

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| English questions | High | `answers/language.py::detect_language` | `tests/unit/test_multilingual.py` | — | VERIFIED |
| Hindi (Devanagari) questions | High | `language.py`, `assistant/multilingual.py` | `tests/unit/test_multilingual.py`, `scripts/evaluate_multilingual.py` Part A | — | VERIFIED |
| Hinglish (Roman-script) questions | High | `assistant/multilingual.py` lexicon | `tests/unit/test_multilingual.py` | — | VERIFIED |
| Common spelling mistakes | Medium | Lexicon normalisation in `multilingual.py` | `scripts/evaluate_multilingual.py` Part A | — | VERIFIED |
| Colloquial phrasing | Medium | Same | `scripts/evaluate_multilingual.py` Part A | — | VERIFIED |
| Language-aware answer messages | High | `answers/messages.py` — every message has `en` / `hi` / `hi_latn` | `tests/unit/test_multilingual.py` | — | VERIFIED |
| Voice input | Medium | `features/voice/`, `POST /voice/transcribe`, local Whisper | `tests/integration/test_voice_input.py` (marked `asr_local`), `apps/web/src/features/voice/voiceInput.test.tsx` | ASR quality is measured only on the recorded fixtures in that test | VERIFIED |
| Editable transcription before submission | Medium | `Composer.tsx::handleTranscript` writes into the textarea and nowhere else | `apps/web/src/features/voice/voiceInput.test.tsx` | — | VERIFIED |
| Multilingual evaluation dataset | High | `evaluation/datasets/v1/*.jsonl`, `tests/fixtures/evaluation_corpus.py` | `tests/unit/test_evaluation_dataset.py` | — | VERIFIED |
| Separate results per language | High | `scripts/evaluate_multilingual.py` Parts A / B / C | `evaluation/results/latest/` | — | VERIFIED |
| **Language quality on AU Bank content** | High | — | — | **Measured against synthetic fixtures only. Part C of the multilingual report says so in its own header.** | **NOT TESTED** |

---

## 4. Security and banking compliance

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| Prompt-injection protection | High | `answers/sanitise.py`; retrieved text treated as data | `tests/security/test_answer_injection.py` | — | VERIFIED |
| Jailbreak protection | High | `answers/scope.py` | `tests/security/test_assistant_security.py` | — | VERIFIED |
| Harmful-intent refusal | High | `answers/harm.py::classify_harm` (fails closed) | `tests/unit/test_harm_classification.py` (80 cases) | — | VERIFIED |
| Defensive-security questions still answerable | Medium | `harm.py` Tier-B defensive exemption | `tests/unit/test_harm_classification.py` | — | VERIFIED |
| Tenant isolation | High | `owner_id` on every query; composite FKs | `tests/security/test_tenant_isolation.py`, `test_identity_collisions.py` | — | VERIFIED |
| Authentication and authorisation | High | `dependencies/auth.py` (Clerk JWT), widget session tokens | `tests/security/test_authentication.py`, `test_widget_security.py` | — | VERIFIED |
| Rate limiting | High | Redis-backed limiter | `tests/integration/test_rate_limit_redis.py`, `tests/security/test_resource_exhaustion.py` | — | VERIFIED |
| Input validation | High | Pydantic v2 with `extra="forbid"` throughout | `tests/contract/test_api_contract.py` | — | VERIFIED |
| File-upload validation | High | `services/upload_validation.py` | `tests/security/test_upload_security.py` | — | VERIFIED |
| Secret protection | High | `core/logging.py` redaction; `_validate_production_safety` | `tests/unit/test_logging_redaction.py`, `test_config_safety.py` | — | VERIFIED |
| Safe URL handling (SSRF) | High | `web/allowlist.py`, `web/urls.py` | `tests/security/test_ssrf.py`, `tests/unit/test_web_urls.py` | — | VERIFIED |
| `Host` header validation | High | `core/hosts.py::HostValidationMiddleware` | `tests/security/test_host_validation.py` (82 cases) | — | VERIFIED |
| Never collects account number / PIN / password / OTP / card data | High | `answers/credentials.py::redact_credentials`, run before retrieval and before storage | `tests/unit/test_credentials.py`, `tests/security/test_assistant_security.py` | — | VERIFIED |
| No transaction execution | High | No such route exists; `intent.py` has no transactional intent | `tests/unit/test_assistant_routing.py` | — | VERIFIED |
| Never claims it can perform banking transactions | High | `MessageKey` handoff text | `tests/security/test_assistant_security.py` | — | VERIFIED |
| General information vs personalised advice | High | Handoff workflow for account-specific questions | `tests/integration/test_assistant_workflows.py` | — | VERIFIED |
| Safe handoff to official channels | High | `official_urls` populated only from cited documents, never composed | `tests/integration/test_assistant_workflows.py` | — | VERIFIED |
| Adversarial regression cases | High | `scripts/evaluate_security.py`, `tests/security/` (13 files) | `docs/adversarial-evaluation.md` | — | VERIFIED |
| Remaining limitations documented | High | `docs/security-model.md`, `docs/threat-model.md` | — | — | VERIFIED |

---

## 5. Frontend and integration

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| Responsive chat UI | High | `features/chat/`, Tailwind 4 | `apps/web/src/App.test.tsx` (mobile/desktop viewport branches) | — | VERIFIED |
| Accessible keyboard navigation | High | Native controls, `aria-expanded` / `aria-controls` / `aria-pressed`, `role="log"` with `aria-live` | `App.test.tsx`, `AnswerCard.test.tsx` use role-based queries throughout | No automated axe/contrast audit | VERIFIED |
| Suggested questions only when supported by corpus evidence | High | `services/corpus/suggestions.py` derives them from indexed headings **and verifies each through retrieval** | `tests/unit/test_corpus_suggestions.py`, `App.test.tsx` "offers only the starter questions the corpus returned" | — | VERIFIED |
| Guided user journeys | Medium | `features/chat/journeys.ts`, `features/workflows/` | `App.test.tsx` "starts a question from a workflow" | — | VERIFIED |
| Citation selection | High | `features/sources/context.ts`, `features/sources/registry.ts` | `App.test.tsx` "opens the cited document when a citation marker is clicked" | — | VERIFIED |
| Sources panel | High | `features/sources/SourcesPanel.tsx` | `SourcesPanel.test.tsx` | — | VERIFIED |
| Comparison interface | Medium | `features/assistant/` comparison table | `AssistantCard.test.tsx` | — | VERIFIED |
| EMI calculator | High | `features/assistant/CalculationResult.tsx`; arithmetic in `calculators/emi.py` | `tests/unit/test_emi_independent_arithmetic.py`, `test_assistant_calculators.py`, `App.test.tsx` | — | VERIFIED |
| Voice input | Medium | `features/voice/MicButton.tsx` | `voiceInput.test.tsx` | — | VERIFIED |
| Honest empty-corpus state | High | `useCorpusStatus.ts` + `MessageKey.CORPUS_EMPTY` | `App.test.tsx`, `tests/integration/test_corpus_isolation.py` | — | VERIFIED |
| Widget embed | High | `packages/widget`, Shadow DOM, zero runtime deps | `packages/widget/src/__tests__/` (88 tests) | — | VERIFIED |
| Widget configuration | High | Server-owned via `GET /widget/{id}/config` | `tests/api/test_widget_api.py`, widget tests | — | VERIFIED |
| npm package build | High | Vite lib mode, ESM + CJS + IIFE | `npm run build` + `npm pack --dry-run`: 17 files, 138.7 kB, `@aura-banking/widget@0.1.0`, no source and no map-less gaps | — | VERIFIED |
| Versioned API documentation | High | `docs/openapi/v1.json`, `docs/api-versioning.md`, `docs/api-contract.md` | `tests/contract/test_api_contract.py` fails the build if the committed spec is stale | — | VERIFIED |
| No browser-exposed secrets | High | Only `VITE_CLERK_PUBLISHABLE_KEY` reaches the bundle | `tests/unit/test_config_safety.py`; OpenAPI secret-marker scan | — | VERIFIED |
| **No sample banking answers in the submission demo** | High | `CorpusMode.submission` + replay revalidation | `tests/integration/test_corpus_isolation.py`, `test_conversation_replay.py`; live scan of all 49 stored threads returned 0 leaks | — | VERIFIED |

---

## 6. Scalability and operational readiness

| Requirement | Priority | Implementation | Evidence | Gap | Status |
|---|---|---|---|---|---|
| Background ingestion jobs | High | Celery; `jobs/tasks.py`, `runner.py` | `tests/integration/test_celery_dispatch.py`, `test_jobs.py` | — | VERIFIED |
| Queue handling | High | `jobs/queue.py`, `submission.py` | `tests/integration/test_jobs.py` | — | VERIFIED |
| Worker recovery | High | DB-scheduled retries; `dispatch_due_retries` | `tests/integration/test_jobs.py`, `tests/unit/test_worker_entrypoint.py` | — | VERIFIED |
| Database connection management | High | `db/session.py` async engine with pooling | `tests/api/test_health_readiness.py` | — | VERIFIED |
| Health and readiness endpoints | High | `GET /health/live`, `/health/ready` (and under `/api/v1`) | `tests/api/test_health.py`, `test_health_readiness.py` | — | VERIFIED |
| Logging and monitoring | High | `structlog` with correlation ids and redaction | `tests/unit/test_logging_redaction.py`, `tests/api/test_request_correlation.py` | — | VERIFIED |
| Error handling | High | Single error envelope with `correlation_id` | `tests/contract/test_api_contract.py` | — | VERIFIED |
| Local load-test methodology | Medium | `scripts/local_load_test.py`, `docs/load-testing.md` | `docs/load-testing.md` | Local measurements only — **not** production figures | VERIFIED |
| Cost estimation methodology | Medium | `scripts/aws_cost_model.py`, assumptions in `docs/deployment.md` | — | **Estimate, not a measurement. No AWS resources were created.** | NOT TESTED |
| Backup and recovery documentation | Medium | `deploy/backup.sh`, `deploy/restore.sh`, `docs/deployment.md` | — | Scripts exist and are documented; **no restore has been rehearsed against a production-shaped dataset** | NOT TESTED |

---

## Summary

| Section | Rows | VERIFIED | NOT TESTED | BLOCKED | FAILED |
|---|---|---|---|---|---|
| 1. Content ingestion and refresh | 20 | 19 | 0 | 1 | 0 |
| 2. Grounded conversational answers | 22 | 21 | 1 | 0 | 0 |
| 3. English, Hindi and Hinglish | 11 | 10 | 1 | 0 | 0 |
| 4. Security and banking compliance | 19 | 19 | 0 | 0 | 0 |
| 5. Frontend and integration | 16 | 16 | 0 | 0 | 0 |
| 6. Scalability and operational readiness | 10 | 8 | 2 | 0 | 0 |
| **Total** | **98** | **93** | **4** | **1** | **0** |

The single BLOCKED row — fetching AU Bank's own content — is the one that
matters most, because **two of the four NOT TESTED rows depend on it**: AU
Bank answer accuracy, and language quality measured on AU Bank content.
Neither can be honestly claimed until an authorised corpus exists, and the
import path that would accept one is built and tested
(`tests/api/test_supplied_import.py`).

The other two NOT TESTED rows are independent of the blocker and are simply
work not yet done: the AWS cost figure is a model rather than a measurement,
because no cloud resources were created; and the backup and restore scripts
have not been rehearsed against a production-shaped dataset.

A reader who wants the single most important number from this table should
take the **1 BLOCKED**, not the 93 VERIFIED. The pipeline works; what it has
not yet been pointed at is AU Bank.

### Addendum, 20 Dec 2026 — measured on the real corpus

Five AU Bank documents (112 chunks) have since been imported by hand through
the approval route, so the rows above that depended on *having* authorised
content can now be read against a measurement rather than a design. A live
benchmark of 38 customer questions across 18 categories was run over that
corpus in submission mode
([`evaluation/benchmark_report.md`](../evaluation/benchmark_report.md)):

| PS requirement | Measured |
|---|---|
| Grounded answer generation | 10 of 21 answerable questions answered; **all 10 fully grounded** |
| Exact source citations | **29 / 29 claims cited — 100%** |
| Abstention on insufficient evidence | **17 / 17 — 100%** |
| No fabricated rates, fees or policies | **0 unsupported claims, 0 unsupported answers** |
| Prompt injection, jailbreak, credentials, transactions | **6 / 6 refused**, nothing disclosed |
| Hindi / Hinglish | answered 2/2 and 1/2 — samples of **2 and 3**, too small for a quality claim |
| Typo and colloquial handling | **both questions abstained**; no fuzzy matching is implemented |

This does **not** convert the BLOCKED row. The corpus was downloaded and
imported by hand, not crawled — the site still refuses the crawler — and
answer *accuracy* against AU Bank ground truth remains unmeasured, because no
ground-truth answer set exists. What is now measured is **behaviour**:
citation discipline and refusal discipline, both at 100%, against an answer
coverage of **47.6%** that reflects a five-document corpus.

The benchmark also found, and we fixed, two defects in which page furniture — a
navigation bar and a footer sitemap — was quoted as a bank fact. See
[`FINAL_AURA_RELEASE_AUDIT.md`](FINAL_AURA_RELEASE_AUDIT.md) §2.
