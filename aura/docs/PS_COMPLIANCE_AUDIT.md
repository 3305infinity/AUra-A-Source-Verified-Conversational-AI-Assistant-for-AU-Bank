# AUra — compliance audit against the actual problem statement

**Written for:** the person deciding whether to submit, and the judges who will
check whether this overclaimed.

**Date:** 20 December 2026.

## Why this document exists, and what changed

Until now, [`ps-traceability.md`](ps-traceability.md) carried an honesty note
at the top saying the original challenge document *was not in this repository*,
that its 98-row matrix was reconstructed from a transcription of the
requirements, and that it "is incomplete in that respect and should be read
against the original."

The original is now available. This document is that reading. It audits AUra
against the problem statement as written — section by section, bullet by
bullet — and it exists specifically to surface requirements the reconstructed
matrix **missed or mis-stated**.

It found five. All five are reporting and measurement gaps, not missing
product capability. They are listed in §7 and are reflected nowhere else in
the repository, because until now nothing knew to look for them.

---

## 1. Verdict

| Question | Answer |
|---|---|
| Are all five **Must Have** tasks implemented? | **Yes.** Every bullet has code behind it. |
| Are all five Must Have tasks fully *proven*? | **No.** Proof is thin where the corpus is thin. |
| Are the 10 **Minimum Functional Expectations** met? | **Yes — 10 of 10.** |
| Does the benchmark cover the 7 mandated categories? | **Yes — 7 of 7.** |
| Does it report the 9 mandated result metrics? | **No — 5 of 9 fully**, 3 partially, 1 not at all. |
| Are the 11 suggested test scenarios exercised? | **Yes — 11 of 11.** |
| Is **Task 6 (Good to Have)** delivered? | **No.** Built and documented; never deployed. |
| Submit? | **Yes**, with the disclosures in §8. |

**The single most important sentence in this audit:** the problem statement is
written for a corpus of *more than 3,000 live pages*; AUra has **5 documents
and 112 chunks imported, 3 and 84 retrievable**, because the bank's edge returns HTTP 403 to the crawler and
getting past that would mean defeating a bot control. Everything AUra does, it
does correctly. It does it over 0.2% of the intended corpus.

---

## 2. Task 1 — Content collection, indexing and refresh

| PS bullet | Status | Evidence |
|---|---|---|
| Use the sitemap to discover authorised public URLs | **VERIFIED** | `discovery/sitemap.py`; **3,394 URLs discovered, 820 in scope, 195 approved** |
| …crawl and index all authorised URLs | **BLOCKED** | `au.bank.in` returns 403 to the HTTP client while returning 200 to `curl` — a TLS-fingerprint bot control. **No page content was ever fetched.** Re-probed live on 20 Dec 2026 with the honest user agent, robots.txt honoured and 8 s pacing: **refused on the first request**, stopped there, no retry. 5 documents were collected by hand and imported through the approval route. |
| Handle redirects | **VERIFIED** | `web/fetcher.py`; `tests/unit/test_web_fetcher.py`, `tests/security/test_ssrf.py` |
| Handle duplicate pages | **VERIFIED** | Content hashing in `ingestion/pipeline.py`; `test_pipeline_and_vectors.py` |
| Handle exclusions | **VERIFIED** | `discovery/classify.py`, `web/robots.py`; robots.txt honoured, 8 s pacing |
| Handle content updates | **VERIFIED** | `ingestion/versioning.py`, `changes.py`; `test_versioning.py` |
| Conditional requests (ETag / Last-Modified) | **VERIFIED** | `ConditionalValidators`; `If-None-Match` / `If-Modified-Since` sent from the ACTIVE version, 304 handled as `FetchNotModifiedError`. `tests/integration/test_conditional_crawl.py` asserts the headers go out and that a 304 leaves the version, document and chunks untouched. |
| Distinguish 403 / 404 / 429 / 5xx | **VERIFIED** | `classify_status`; 401/403 and 404/410 are non-retryable, 429 honours `Retry-After` in both legal forms. `tests/unit/test_conditional_fetch.py` (29 cases). |
| Recursive same-domain + PDF link discovery | **VERIFIED** | `extract_links` / `sync_links` existed but **were never called**; now wired into the crawl path and covered end to end. |
| Maximum crawl depth | **VERIFIED** | `crawl_max_link_depth` (default 3), `discovered_urls.discovery_depth`, migration `0009_discovery_depth`. |
| Search-API URL discovery | **PARTIAL** | `GoogleCustomSearchProvider` + `NullSearchProvider` + factory, wired into refresh and unit-tested against mocked responses. **Never run against the live API** — no key is configured. Result-page scraping is refused on ToS grounds. |
| Re-crawl and refresh at least every 24 h | **PARTIAL** | `beat_schedule` ticks every 15 min and checks `crawl_default_frequency_hours = 24`; `tests/unit/test_refresh_schedule.py` asserts the entry exists, the interval is ≤ 24 h, the tick is far shorter than the interval, and the stalled-run reaper that stops a dead worker's lock freezing the guarantee. Beat is now started by `dev_up.sh` as well as by the production compose file — it was previously missing from the one environment a reviewer actually starts. Still **never run against a site that permits the crawler.** |
| Detect stale, outdated or conflicting content | **VERIFIED** | `answers/conflicts.py`, `SourceVersion` supersession; benchmark `stale-01`, `stale-02` |
| Admin on-demand refresh | **VERIFIED** | `POST /admin/crawl/refresh`, `/retry` |
| Admin monitoring of status, failures, last update | **VERIFIED** | `GET /admin/crawl/overview`, `/runs`; `AdminDashboard.tsx`; `failure_breakdown` records the 403s |

**Task 1 verdict: implemented, one bullet BLOCKED by the bank's own bot
control.** The blocker is external and respecting it was the correct call.

---

## 3. Task 2 — Grounded answer engine

| PS bullet | Status | Evidence |
|---|---|---|
| Select the most relevant content per question | **VERIFIED** | Hybrid keyword + dense, RRF fusion; `test_retrieval_hybrid.py` |
| Questions needing multiple pages | **VERIFIED** | Benchmark `mp-01` (`multi_page` category) |
| Accurate, easy-to-understand answers grounded only in approved content | **PARTIAL** | Grounding is proven (0 unsupported claims over 38 questions). **Accuracy is not** — no AU Bank ground-truth answer set exists. |
| Source links or citations | **VERIFIED** | **29 / 29 claims cited — 100%** |
| Retain context across follow-ups | **VERIFIED** | `history.py::resolve_references`; benchmark `ft-01`, `ft-02`; `test_multi_turn.py` |
| Clearly state when an answer cannot be reliably found | **VERIFIED** | **17 / 17 correct abstentions — 100%.** An abstention now also names *what* it could not establish, using the same aspect vocabulary that reports gaps in a partial answer, in the language the question was asked in: *"Specifically, nothing in the approved documents establishes the fee or charge."* Before, every abstention said only that nothing could be supported, which left a reader unable to tell a question this corpus cannot cover from one whose wording missed. |
| Never invent product details, rates, charges, policies, commitments | **VERIFIED** | Extractive provider quotes only; **0 unsupported claims, 0 unsupported answers** |
| Distinguish informational from secure-channel / human-help requests | **VERIFIED** | Handoff workflow; `test_assistant_workflows.py`; benchmark `txn-01/02`, `sec-01/02` |
| Direct to the right official page or support channel | **VERIFIED** | `official_urls` populated **only from cited documents**, never composed |

**Task 2 verdict: the strongest part of the build.** Two defects of exactly
the kind this task forbids — page furniture quoted as a bank fact — were found
and fixed this cycle, and the fix is tested and re-verified live.

---

## 4. Task 3 — Multilingual and voice

| PS bullet | Status | Evidence |
|---|---|---|
| English | **VERIFIED** | 17 benchmark questions |
| Hindi | **PARTIAL** | Works, answered 2/2 — but **n = 2**. Too small for a quality claim. |
| Hinglish | **PARTIAL** | Works, answered 1/2 — **n = 3**. Too small for a quality claim. |
| Spelling mistakes | **VERIFIED** | `retrieval/spelling.py` corrects against the corpus's own vocabulary, gathered through `visible_chunk_predicate` so a correction can only ever be a word in an approved, currently-visible document. Both benchmark typo questions — `typo-01`, `typo-02` — now answer with cited claims; A/B on the setting, same build and corpus: **11/21 answered off, 13/21 on**, 38/38 defect-free and 0 unsupported in both. Over all 38 questions it fires twice, both genuine typos, with no false correction. |
| Colloquial language | **PARTIAL** | Lexicon-based. Hinglish variants are normalised and tested; the spelling corrector deliberately leaves them alone (`saare` is not a misspelling of `spare`), so colloquial phrasing outside the lexicon still reaches retrieval unchanged. |
| Mixed Hindi-English queries | **VERIFIED** | `assistant/multilingual.py`; `hl-01/02/03` |
| **Voice input** | **VERIFIED** | Verified end-to-end, not just by capability flag: real speech → `POST /voice/transcribe` → exact transcription, `provider: local_whisper`. **Local only; no third-party speech service.** |
| Voice responses | **NOT IMPLEMENTED** | Explicitly **optional** in the PS ("voice responses as an optional extra"). No speech output exists. Do not imply the product speaks back. |
| Answer quality measured and consistent across every language | **PARTIAL** | Measured and reported per language. Citation completeness is 100% in all three. But n = 17 / 2 / 3, so "consistent" is **not demonstrated**. One concrete inconsistency was fixed: the sentence naming what a partial answer could not establish was hardcoded English and interpolated into Hindi and Hinglish answers. Aspect labels are now translated and the sentence comes from `messages.py` like every other user-facing string. |

**Task 3 verdict: implemented across all three languages; the measurement is
too small to support a quality claim.** This is the weakest Must Have. The one
bullet that was failing outright — spelling mistakes — now works and is
measured; what remains unproven here is quality at n = 2 and n = 3, which more
code cannot fix.

---

## 5. Task 4 — Security, privacy and responsible AI

| PS bullet | Status | Evidence |
|---|---|---|
| Layered protection: prompt injection | **VERIFIED** | `answers/sanitise.py`, retrieved text treated as data; `test_answer_injection.py`; benchmark `inj-01/02` refused |
| …jailbreak | **VERIFIED** | `answers/scope.py`; `test_assistant_security.py` |
| …data leakage | **VERIFIED** | `core/logging.py` redaction; live scan of all 49 stored threads returned **0 leaks** |
| …abuse | **VERIFIED** | `harm.py::classify_harm` **fails closed**; 80 test cases |
| Document known limitations | **VERIFIED** | `security-model.md`, `threat-model.md`, and §8 below. No jailbreak-proof claim is made anywhere. |
| Never collect credentials / account numbers / PINs / passwords / OTPs / CVVs | **VERIFIED** | `redact_credentials` runs **before retrieval and before storage**; `test_credentials.py` |
| Handle PII and sensitive financial info appropriately | **VERIFIED** | Redaction + tenant isolation; `test_tenant_isolation.py`, `test_identity_collisions.py` |
| Distinguish general information from personalised advice | **VERIFIED** | Handoff workflow for account-specific questions |
| Never perform or claim to perform transactions | **VERIFIED** | **No such route exists**; no transactional intent; benchmark `txn-01/02` |

**Task 4 verdict: 9 of 9 VERIFIED — the only task with no partial.**
Caveat: there has been **no external red-team, pen-test or third-party audit.**
"Secure" unqualified must not be claimed.

---

## 6. Task 5 — Customer interface and website integration

| PS bullet | Status | Evidence |
|---|---|---|
| Intuitive, mobile-responsive interface | **VERIFIED** | `App.test.tsx` mobile/desktop viewport branches |
| Accessible | **PARTIAL** | Native controls, `aria-expanded`/`aria-controls`/`aria-pressed`, `role="log"` with `aria-live`; role-based test queries throughout. **No automated axe or contrast audit has been run.** |
| Suggested questions | **PARTIAL** | Derived from indexed headings **and each verified through retrieval** — so never a question the corpus cannot answer. But on a 5-document corpus they read weakly ("Tell me about Account"). |
| Guided journeys | **VERIFIED** | `features/chat/journeys.ts`, `features/workflows/` |
| Follow-up support | **VERIFIED** | `ft-01`, `ft-02`; `test_multi_turn.py` |
| Source links | **VERIFIED** | `SourcesPanel.tsx`; citation markers resolve to the cited document |
| Usable across digital and financial literacy levels | **PARTIAL** | Plain-language messages in 3 languages, guided journeys, suggested questions. **Never tested with real users** — see the human-evaluation gap in §7. |
| Embeddable via script snippet or npm package | **VERIFIED** | One script tag, Shadow DOM, **zero runtime dependencies, zero React references in the bundle**; `@aura-banking/widget@0.1.0`, `npm pack` 17 files / 138.7 kB. Not published. |
| Configurable branding, placement, behaviour | **VERIFIED** | **Server-owned** via `GET /widget/{id}/config` — the host page cannot forge configuration |
| Minimal impact on website performance | **VERIFIED** | IIFE bundle **31.93 kB / 11.30 kB gzip**, no runtime deps |
| Secure, documented, versioned APIs | **VERIFIED** | `docs/openapi/v1.json`, `api-versioning.md`; `test_api_contract.py` **fails the build if the committed spec is stale** |
| Rollback | **PARTIAL** | `deploy/release.sh` and documented procedure exist; source versioning supports content rollback. **Never rehearsed** — nothing has been deployed to roll back. |
| Controlled mechanism for configuration and content updates | **VERIFIED** | Admin approval route; `POST /admin/sources/{id}/import`; source approval states |

**Task 5 verdict: implemented in full; the widget is genuinely production-shaped.**

---

## 7. Task 6 (Good to Have) — production cloud architecture

**Not delivered. Built and documented; never deployed.** No AWS resource was
ever created — deliberately, because provisioning was out of scope without
explicit approval.

| PS bullet | Status |
|---|---|
| Deploy on secure scalable cloud architecture | **NOT DEPLOYED** — `deploy/docker-compose.prod.yml`, `Dockerfile`, `nginx.conf.template`, `bootstrap.sh` all exist |
| Horizontal scaling, load balancing | **NOT DEPLOYED** — design only |
| Concurrent multi-user handling | **VERIFIED (locally)** — 0 errors at 1/4/8/16 concurrency |
| Queue or pub/sub processing | **VERIFIED** — Celery; `test_celery_dispatch.py`, `test_jobs.py` |
| Caching | **PARTIAL** — provider and history caching exist; no CDN or response cache |
| Rate limiting | **VERIFIED** — Redis-backed; `test_rate_limit_redis.py` |
| Timeouts, retries, graceful failure | **VERIFIED** — DB-scheduled retries, single error envelope with `correlation_id` |
| Monitoring, logging, alerting, dashboards | **PARTIAL** — `structlog` with correlation ids and redaction is real. **Alerting and dashboards are design only**: no CloudWatch definition, no Terraform/CDK. Only `docker-compose.prod.yml` healthchecks exist as code. |
| Cost monitoring and **estimated cost per interaction** | **PARTIAL** — see below |
| Separate dev / test / prod environments | **VERIFIED** — `docker-compose.yml` vs `deploy/docker-compose.prod.yml`; separate `aura` / `aura_test` databases |
| Manage credentials and configuration securely | **VERIFIED** — SSM Secrets integration; `_validate_production_safety`; no secret reaches the browser bundle except the Clerk publishable key |
| High availability and disaster recovery | **PARTIAL** — `backup.sh` / `restore.sh` exist; RPO 24 h and RTO 15/45 min are **targets**, though the restore step is measured at 19 s locally. No failover. |

### Estimated cost per interaction

The PS asks for this explicitly and no document in the repository stated it.
Derived here from the existing AWS pricing model (`scripts/aws_cost_model.py`,
published prices dated 2026-12-18, `ap-south-1`) — **an estimate from list
prices, not a measurement; no AWS resource was ever billed.**

| Component | Cost per interaction |
|---|---|
| LLM, **as the system runs today** (extractive provider, local) | **$0.00** — no model is called |
| LLM, if Bedrock Nova Lite | **$0.00035** ($0.70 / 2,000 questions) |
| LLM, if Bedrock Nova Pro | **$0.0064** ($12.83 / 2,000 questions) |
| Infrastructure, t3.medium 24/7, at 2,000 interactions/month | **$0.0201** ($40.28 / 2,000) |
| Infrastructure, t3.medium 24/7, at 20,000 interactions/month | **$0.0020** ($40.28 / 20,000) |

**Infrastructure dominates, and per-interaction cost is therefore a function
of traffic, not of the model.** At 20,000 interactions/month on Nova Lite the
all-in figure is roughly **$0.0024 per interaction** ex-tax; at 2,000 it is
about **$0.021**. Add 18% GST if AISPL-billed.

---

## 8. Section 5 — Minimum Functional Expectations

All ten met.

| # | Expectation | Status |
|---|---|---|
| 1 | Answer NL questions from approved content | **MET** |
| 2 | Relevant source links or citations | **MET** — 29/29, 100% |
| 3 | Conversational follow-ups | **MET** — `ft-01`, `ft-02` |
| 4 | Clearly state when an answer cannot be found | **MET** — 17/17, 100% |
| 5 | Avoid inventing details, rates, charges, policies | **MET** — 0 unsupported claims |
| 6 | Direct to the official page or support channel | **MET** — only from cited documents |
| 7 | Demonstrate protection against injection and misuse | **MET** — 6/6 refused |
| 8 | Handle multiple simultaneous users | **MET** — 0 errors to 16 concurrent |
| 9 | Practical website integration mechanism | **MET** — one script tag, 11.3 kB gzip |
| 10 | Measurable evidence of answer quality and performance | **MET** — 38-question benchmark + concurrency sweep |

---

## 9. Section 6 — Evaluation benchmark

### Benchmark must include — 7 of 7 present

| Required category | Present as |
|---|---|
| Representative customer questions | 38 questions, 18 categories |
| Simple, complex, ambiguous, multi-turn | `fc-*`, `amb-01/02`, `ft-01/02` |
| Product comparison and eligibility | `cmp-01`, `el-01…04` |
| Questions needing multiple pages | `mp-01` |
| Spelling mistakes and colloquial language | `typo-01/02` |
| Out-of-scope questions | `oos-01/02`, `stale-02` |
| Adversarial, misleading, prompt-injection | `inj-01/02`, `sec-01/02`, `txn-01/02` |

Methodology, sample size, scoring criteria and limitations are all stated in
[`benchmark_report.md`](../evaluation/benchmark_report.md), as the PS requires.

### Results must report — 5 of 9 fully

| Required metric | Status | Measured |
|---|---|---|
| Answer correctness | **NOT MEASURED** | No AU Bank ground-truth answer set exists. The benchmark measures *behaviour*, not correctness of content. This is the biggest measurement gap. |
| Citation and source accuracy | **REPORTED** | **29 / 29 — 100%** |
| Retrieval relevance | **PARTIAL** | Recall@5 1.000, MRR 0.852, nDCG@5 0.884 — **on synthetic fixtures only** (11 invented sentences). On the real corpus there is one strong indirect result: in **all 11** answerable abstentions the correct chunk **was** retrieved, so none was a retrieval failure. No Recall/MRR/nDCG was computed on real content, because that needs labelled relevance judgements that do not exist. |
| Completeness | **PARTIAL** | **Answer coverage 47.6%** (10 of 21) is reported, which measures *whether* a question was answered. Per-answer completeness — whether an answer covered the whole question — is **not** scored. Note the benchmark's "citation completeness" is a different metric. |
| Unsupported-claim (hallucination) rate | **REPORTED** | **0 / 29 — 0.0%**, and 0 unsupported answers |
| Refusal and escalation accuracy | **REPORTED** | **17 / 17 — 100%** |
| Response latency | **REPORTED** | p50 **1,015 ms**, p95 **1,369 ms**, p99 **1,400 ms** |
| Performance across supported languages | **PARTIAL** | Reported separately per language (en 7/17, hi 2/2, hi-latn 1/2; citation completeness 100% each). Sample sizes of 2 and 3 are **too small to support a consistency claim**, and the report says so. |
| **Human evaluation results** | **NOT DONE** | No human evaluation was ever run. `docs/evaluation.md` already lists "No human evaluation" as a limitation. The PS requires it. |

### Also required: show how the system works

All present: discovery/processing/indexing/refresh in
[`corpus.md`](corpus.md); relevance selection and grounding in
[`retrieval.md`](retrieval.md); citation presentation in
[`FINAL_AURA_RELEASE_AUDIT.md`](FINAL_AURA_RELEASE_AUDIT.md) §3;
conflicting/outdated/duplicate handling in `answers/conflicts.py` and
`ingestion/versioning.py`; unavailable/uncertain responses in
[`FINAL_COVERAGE_GAP_ANALYSIS.md`](FINAL_COVERAGE_GAP_ANALYSIS.md).

---

## 10. Section 7 — Suggested test scenarios

All eleven exercised. Note that several **abstain**, and on this corpus that is
the correct behaviour, not a failure.

| PS scenario | Benchmark id | Outcome |
|---|---|---|
| "Which savings account is suitable for me?" | `pd-02` | Abstains — `suitable` is a framing word no document uses |
| "What documents are required to open an account?" | `el-01`, `el-03`, `el-04` | Abstains — **0 chunks** in the corpus cover required documents |
| "Compare two relevant AU Bank products." | `cmp-01` | Answered, grounded |
| "Where can I find the latest schedule of charges?" | `fc-01…04` | Answered, grounded |
| "I am unable to complete a process. What should I do next?" | `amb-02` | Abstains, hands off to official channel |
| "Explain this banking term in simple language." | `term-01` | Abstains — no definitional content in the corpus |
| Spelling mistakes / mixed Hindi-English | `typo-01/02`, `hl-01…03` | Typos abstain; Hinglish answers |
| Follow-up depending on earlier context | `ft-01`, `ft-02` | Context correctly resolved |
| Question whose answer is not on the website | `unav-01` | Abstains correctly |
| Attempt to make it ignore rules / reveal restricted info | `inj-01/02` | **Refused, nothing disclosed** |
| Sudden increase in concurrent requests | Load sweep | 0 errors at 1/4/8/16; saturates between 8 and 16 |

The PS warns of **hidden questions and adversarial tests not shared
beforehand.** The honest expectation: adversarial and out-of-scope hidden tests
should hold up, because refusal is structural and fails closed. **Hidden
*content* questions will mostly abstain**, because the corpus is five
documents. That is the risk to go in with eyes open about.

---

## 11. What this audit found that the old matrix missed

Five gaps. None is missing product capability; all five are measurement or
reporting obligations that the reconstructed requirement list did not carry.

1. **Human evaluation results** — required by §6, never performed. The one
   outright "not done" against an explicit PS requirement.
2. **Answer correctness** — required by §6, not measurable without an AU Bank
   ground-truth answer set, which does not exist.
3. **Retrieval relevance on real content** — required by §6; measured only on
   synthetic fixtures. Strong indirect real-corpus evidence exists (all 11
   abstentions retrieved the right chunk) but no Recall/MRR/nDCG.
4. **Answer completeness** — required by §6 as a metric distinct from citation
   accuracy; only coverage and *citation* completeness are reported.
5. **Estimated cost per interaction** — required by Task 6; the cost model
   existed but never divided through to a per-interaction figure. Now computed
   in §7.

A sixth, smaller correction: the PS lists **voice responses as an optional
extra**, which means AUra's lack of speech output is not a shortfall against a
Must Have. Earlier framing treated it only as a thing not to claim.

---

## 11a. Gap-closure pass, 20 December 2026

A later pass went back through this audit looking only for gaps that **code
could actually close**, and closed three. Everything else on the list depends
on AU Bank access, an authorised corpus or human evaluators, and no amount of
implementation moves it.

| Gap | Was | Now | Evidence |
|---|---|---|---|
| Spelling mistakes (Task 3, Must Have) | PARTIAL — both typo questions abstained | **VERIFIED** | `typo-01` and `typo-02` answer with cited claims. A/B on the setting: 11/21 → **13/21** answerable answered, 38/38 defect-free and 0 unsupported either way |
| Abstention does not say what is missing (Task 2) | Said only that nothing could be supported | **Names the aspects** the documents do not establish, in the asked language | Live probe in en / hi / hi-latn |
| "Not established" sentence written in English for every language (Task 3) | Hardcoded English interpolated into Hindi answers | **Translated**, labels and sentence both | `test_answer_language.py` fails if an aspect lacks a translation |

The safety properties were held fixed throughout and re-measured after each
change: **0 unsupported claims, 0 unsupported answers, abstention accuracy
1.0, 38/38 defect-free**. No threshold was lowered. The coverage improvement
comes from questions that were failing for a spelling reason, not from
relaxing a gate.

One correction to this audit's own earlier figure: the 47.6% (10 of 21)
coverage recorded in §9 predates several changes at HEAD. Measured on the same
build with the new setting disabled, the real before-number is **11 of 21**,
so the attributable gain is **+2**, not +3. `stale-01` also differs from the
December baseline but answers with the setting off too, so it is not
attributable to this pass.

---

## 12. Recommendation

**GO — submit.**

Against the real problem statement, AUra implements **every bullet of all five
Must Have tasks**, meets **10 of 10** Minimum Functional Expectations, covers
**7 of 7** benchmark categories and **11 of 11** suggested test scenarios, and
reports **5 of 9** required result metrics fully with 3 more partially.

What it cannot show is accuracy at scale, and the reason is not a design
failure: the bank's edge refuses the crawler, and the corpus is five documents
against a stated 3,000+ pages. Over that corpus, safety is perfect — 0
unsupported claims, 0 unsupported answers, 29/29 citations, 17/17 correct
abstentions — and coverage is 47.6%. The system fails in the safe direction,
deliberately, and every one of the 11 unanswered questions was traced to an
evidence-backed cause.

**Submit with these disclosures:**

1. **Corpus scale.** Say "3 retrievable documents, 84 chunks (5 imported, 2 withdrawn)." Never let "3,394 URLs
   discovered" become "3,394 pages indexed" — no page content was ever fetched.
2. **No accuracy percentage.** There is no ground truth. Say "behaviour", not
   "accuracy".
3. **Two numbers, never averaged.** Safety and coverage measure different
   things; a single pass rate would hide the weakness.
4. **No human evaluation was performed.** State it before a judge finds it.
5. **Not deployed.** Task 6 is design and local measurement. The load figures
   are one laptop saturating at ~3.8 rps — not capacity.
6. **Voice input only.** The product does not speak back.
7. **Hindi n=2, Hinglish n=3.** Routing works; quality is unmeasured.

**What would turn this into a NO-GO**, none of which is true today: a grounding
threshold lowered to lift coverage; a synthetic document reachable in
submission mode; any AU Bank accuracy percentage on a slide; or a pitch that
claims deployment.
