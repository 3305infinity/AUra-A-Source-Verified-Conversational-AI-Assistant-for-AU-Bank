# AUra — final submission status

**As of 20 December 2026.** Written for AU Bank AI Discovery Challenge judges
and for whoever records the demo.

**Verdict in one line:** AUra is **ready to record and ready to submit as an
MVP**. It is **not** ready to be called accurate on AU Bank content, and
nothing in this repository claims that.

---

## 1. Requirement-to-implementation matrix

Four statuses, meaning exactly what they say:

- **VERIFIED** — implemented, and a named test or artefact proves the row.
- **PARTIALLY VERIFIED** — implemented and tested, but some part of the claim
  is unproven or depends on content we do not have.
- **BLOCKED** — cannot be completed from here; the blocker is named.
- **NOT IMPLEMENTED** — absent.

Per-requirement detail, line by line, is in
[`ps-traceability.md`](ps-traceability.md). This is the summary.

### 1. Website crawling, ingestion and refresh — PARTIALLY VERIFIED

Discovery, classification, allowlisting, robots, extraction, versioning,
change detection and a 24-hour Celery beat schedule are all built and tested:
`apps/api/app/services/ingestion/`,
`apps/api/app/services/ingestion/jobs/scheduler.py`;
`tests/unit/test_url_discovery.py`, `tests/integration/test_refresh_runs.py`,
`tests/unit/test_change_detection.py`. 3,394 URLs discovered, 820 in scope,
195 approved, visible at `GET /api/v1/admin/crawl/overview`.

**Unproven:** the crawler has never successfully fetched AU Bank at scale —
`au.bank.in` returns 403 — so refresh has never run against a site that
allows it. See item 14.

### 2. Approved-content-only retrieval — VERIFIED

`visible_chunk_predicate` is the single gate: a chunk is retrievable only if
its source is approved and active and its version is current. Defined once in
`apps/api/app/services/retrieval/filters.py` and applied by both
`retrieval/dense.py` and `conversations/revalidation.py`, so a stored answer
is re-checked against the same rule a fresh query uses.
Submission mode (`AURA_CORPUS_MODE=submission`) additionally excludes every
synthetic fixture. Proven by `tests/integration/test_corpus_isolation.py` and
re-verified live on 20 Dec: a question naming the fixture bank returned
`insufficient_evidence` with no fixture text in the body.

### 3. Grounded conversational answers and citations — VERIFIED

Hybrid retrieval (BM25 + pgvector, RRF-fused), claim extraction, and a
verifier that drops any claim whose text — including every number and date —
is not present verbatim in the chunk it cites.
`apps/api/app/services/answers/`,
`apps/api/app/services/retrieval/fusion.py`;
`tests/unit/test_answer_grounding.py`, `tests/integration/test_answer_service.py`.
`every_claim_cited` scores **40/40** on the synthetic benchmark.

Demonstrated on real content: `docs/screenshots/final-02-grounded-answer.png`
— *"What are the debit card annual charges?"* returns **5 claims, every one
cited** to page 4 of AU Bank's consolidated savings schedule of charges, one
carrying the figure `₹2,000/- plus GST`.

### 4. Abstention and conflict handling — VERIFIED (conflict: PARTIALLY)

Abstention: `apps/api/app/services/answers/service.py`; **13/13** correct
abstentions on the hand-authored tier with nothing indexed, and live
abstention on the credit-card question today
(`docs/screenshots/final-04-abstention.png`).

Conflict detection: `apps/api/app/services/answers/conflicts.py`,
`tests/unit/test_answer_conflicts.py`, 2/2 on synthetic with
`no_false_conflict` 41/41. **Partially verified** only because two genuinely
disagreeing AU Bank documents have never been indexed together, so the
display has never been exercised on real content.

### 5. English, Hindi and Hinglish — PARTIALLY VERIFIED

Detection, lexicon normalisation, cross-language reference resolution and
per-message language checks:
`apps/api/app/services/assistant/multilingual.py`,
`apps/web/src/lib/i18n.ts` (all three interface languages);
`tests/unit/test_multilingual.py`, `scripts/evaluate_multilingual.py`.
Hinglish understanding demonstrated live
(`docs/screenshots/final-06-hinglish.png`).

**Unproven:** answer *fluency* in Hindi. `answer_language` scores 38/40 on
synthetic, but two cross-lingual examples answer in the wrong language without
disclosing it. Listed as a known gap below.

### 6. Voice input — VERIFIED

Local `faster-whisper` through `POST /api/v1/voice/transcribe`;
`GET /api/v1/voice/capability` reports `{"available": true, "max_bytes":
8388608, "max_duration_seconds": 90}` on the live stack.
`tests/integration/test_voice_input.py` runs against real recorded audio.
**No external ASR service is called** — Google's unauthenticated Web Speech
endpoint is deliberately not used. The transcript lands in the composer for
the user to check before anything is sent.

### 7. Banking safety and prompt-injection protection — VERIFIED

`apps/api/app/services/answers/harm.py`, `answers/credentials.py`,
`answers/sanitise.py`;
`tests/security/` — **340 passed**, plus a 23/23 adversarial control tier
(`docs/adversarial-evaluation.md`). Retrieved content is treated as data, not
instructions. Credentials (OTP, PIN, CVV, full card number) are stripped
before the message is stored, logged, or echoed.

**Scope limit:** our own suite, no external red-team or pen-test.

### 8. Human / official-channel handoff — VERIFIED

`account_handoff` intent routes account-specific and credential-bearing
questions to AU Bank's authenticated channels and **invents no contact
details** (`official_urls` stays empty rather than guessing).
`tests/integration/test_assistant_workflows.py`;
`docs/screenshots/final-07-otp-redaction.png`.

### 9. Calculators — VERIFIED

EMI and FD computed in Python, never by a model, and **no input is ever
defaulted or inferred** — a missing rate produces `needs_input`, not an
assumption. `apps/api/app/services/assistant/calculators/` (`emi.py`,
`fd.py`); `tests/unit/test_emi_independent_arithmetic.py`.
Live: ₹5,00,000 at 10% over 36 months → ₹16,133.59/month
(`docs/screenshots/final-05-emi.png`).

### 10. Embeddable widget and integration — VERIFIED

> **Corrected during this pass.** The existing `ad-16-widget-embed.png` was
> captioned as the widget on a third-party page; it is not. It was captured at
> `/embed`, which is not a route — the catch-all redirected it to `/`, so the
> image is the React app and no widget call was made. `final-08` replaces it
> with a real host page and a recorded `GET /widget/{public_id}/config -> 200`.

`packages/widget`, vanilla TS, zero runtime dependencies, Shadow DOM, one
script tag. Appearance, allowed origins and rate limits are **server-owned**
via `GET /widget/{id}/config` — the embedding page cannot widen them.
**128 tests passing**; builds to 35.47 kB (12.59 kB gzip).
`docs/widget-integration.md`, `docs/widget-security.md`.

### 11. Admin dashboard — VERIFIED

Crawl inventory, run history, failure breakdown, source approval and manual
refresh: `apps/web/src/features/admin/`, `/api/v1/admin/crawl/*`,
`POST /api/v1/admin/sources/{id}/approval`;
`tests/security/test_admin_crawl_security.py`,
`apps/web/src/features/admin/AdminDashboard.test.tsx`.

### 12. Evaluation and monitoring — PARTIALLY VERIFIED

A versioned 61-example dataset with **provenance separation and no overall
score by design**, plus retrieval-mode baselines, an adversarial tier, and
structlog-based analytics with per-answer feedback.
`evaluation/`, `scripts/evaluate*.py`, `docs/analytics.md`.

**Partially** because the `au_bank` provenance holds **0 examples**. Full
figures, including the weak ones, in
[`FINAL_EVALUATION_AND_LIMITATIONS.md`](FINAL_EVALUATION_AND_LIMITATIONS.md).

Since added: a second, **live** benchmark that does run against the real
approved corpus over HTTP —
[`evaluation/run_benchmark.py`](../evaluation/run_benchmark.py), 38 questions
across 18 categories, results in
[`evaluation/benchmark_report.md`](../evaluation/benchmark_report.md). It
scores safety, answer coverage and citation correctness **separately and never
averages them**, because the honest result is that the first is perfect
(17/17 abstentions, 0 unsupported answers, 29/29 claims cited) and the second
is not (**47.6%** of answerable questions answered). A single combined figure
would have hidden that, and it found two real defects — see
[`FINAL_AURA_RELEASE_AUDIT.md`](FINAL_AURA_RELEASE_AUDIT.md) §2.

### 13. Scalability and deployment architecture — PARTIALLY VERIFIED

What exists **as code**: `deploy/Dockerfile`, `docker-compose.prod.yml` (with
real container healthchecks for Postgres, Redis and the API),
`nginx.conf.template`, `bootstrap.sh`, `release.sh`, `backup.sh`,
`restore.sh`, `teardown.sh`, and `scripts/aws_cost_model.py`. Local load
measured to 12 concurrent users with zero errors.

What exists **as design only**: the monitoring and alarm plan in
`docs/deployment.md` §6 — nine alarms and five budget notifications, with
**no CloudWatch definition, no Terraform, no CDK and nothing in `deploy/`
that creates them.** Corrected during this audit, where it had been described
as "monitoring config".

**Nothing is deployed.** No AWS resource was created, by instruction. No alarm
has ever fired. No production capacity claim is made anywhere.

### 14. Cost and limitations disclosure — VERIFIED

`docs/limitations-and-disclosure.md`, the in-product Limitations note on every
answer card, `scripts/aws_cost_model.py`, and
[`FINAL_EVALUATION_AND_LIMITATIONS.md`](FINAL_EVALUATION_AND_LIMITATIONS.md).
The product states its own uncalibrated thresholds on screen rather than
hiding them.

### Nothing is marked NOT IMPLEMENTED

Every one of the fourteen has working code behind it. The honest shortfalls
are the BLOCKED corpus, the unmeasured accuracy, and the specific quality gaps
listed below.

---

## 2. The blocker

`www.au.bank.in` returns **HTTP 403** to this repository's HTTP client. The
crawler honours robots.txt, sends an honest user agent, paces at 8 seconds and
halts permanently on a host's first block — and that is why the corpus is
small. We did not retry, spoof, proxy, or reuse anyone's cookies.

**Corpus today: 3 retrievable documents, 84 chunks** (5 imported, 2 withdrawn), all from `au.bank.in`, all
collected by hand. Enough to answer some real fee questions with real
citations. Not a corpus.

**A second blocker surfaced on 20 Dec: the PDFs are scans.** Of 22 AU Bank
PDFs downloaded by hand, **13 have zero extractable text** — including every
current-account charge sheet. OCR is disabled, so they cannot be ingested at
all. Measured with `pypdf`, listed per family in
[`FINAL_EVALUATION_AND_LIMITATIONS.md`](FINAL_EVALUATION_AND_LIMITATIONS.md)
§5. This caps how far the corpus can grow by hand, independently of the 403.

**No organiser-supplied corpus exists in this repository** — a search for
HackerEarth resources, `.docx` files and problem-statement attachments
returned nothing. If one is supplied, it imports through the documented route
in [`MANUAL_CORPUS_IMPORT_CHECKLIST.md`](MANUAL_CORPUS_IMPORT_CHECKLIST.md).

---

## 3. Known quality gaps

In priority order, with the evidence:

1. **Workflow routing** — `routed_correctly` 1/3 synthetic, 6/7 hand-authored.
   Recurring-deposit questions reach the FD calculator.
2. **Over-abstention** — 4 synthetic examples refuse where evidence existed;
   retrieval returned nothing relevant in each. Erring toward refusal is the
   failure direction we chose; it is still a failure.
3. **Cross-lingual answer language** — 2 examples answer in the wrong language
   without disclosing the switch.
4. **Citation precision 0.640** — over-citation, not mis-citation.
5. **Off-target claims when nothing better was retrieved** — found on the real
   corpus, 20 Dec. `What is the charge for a duplicate account statement?`
   returns `completed` with debit-card claims: the relevance guard admits
   sentences sharing "charge" and "account". Every claim is cited and
   verbatim, so nothing is invented, but it does not answer what was asked.
   The right fix is an evidence-relevance floor before the answer state is set
   to `answered`; it was not attempted today because lowering or raising a
   threshold without a real evaluation corpus would be guesswork.
6. **Chunk truncation mid-token** — a claim on the service-fee question reads
   "5th Apr 202". The truncation marker declares it and the source panel shows
   the undamaged sentence, so it is honest, but it looks like a bug on camera.
7. **Conflict display unexercised on real content.**
8. **"Awaiting content" is also the error state.** `useCorpusStatus` treats a
   failed `GET /corpus/status` exactly like an empty corpus, so a user whose
   status call timed out is told *"No approved source documents have been
   indexed yet"* when the truth is *"we could not check"*. The cautious
   direction is right — the alternative is inventing starter questions — but
   the sentence is false in that case. Seen live on 20 Dec against a
   cold-started API; the fix is a third copy variant, not a behaviour change.
9. **Starter-question quality.** The headings-derived suggestions include
   near-duplicates (*"10 free transactions in a month"* and *"10 free
   transactions per month"*) and fragments (*"Account"*, *"Parameters
   particulars"*). They are honestly derived and verified against retrieval,
   but they read poorly. Visible in `final-01-welcome.png`.

---

## 4. Changes made in this final pass

| File | Change |
|---|---|
| `README.md` (root) | Rewritten front matter: problem, what AUra does, architecture diagram, technology table, local setup, widget snippet, evaluation table. Stale "not yet implemented" rows corrected. |
| `docs/ppt-outline.md` | Completed as 12 judge-oriented slides with visuals, ≤4 points, speaker notes and a named supporting screenshot each. |
| `docs/FINAL_DEMO_RUNSHEET.md` | **New.** 3-minute runsheet, every step executed live first. |
| `docs/FINAL_VIDEO_VOICEOVER.md` | **New.** 2:45 voiceover with timings and reading notes. |
| `docs/FINAL_EVALUATION_AND_LIMITATIONS.md` | **New.** Every measured number with its command, plus what is not claimed. |
| `docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md` | **New.** Prioritised collect → manifest → register → import → verify path. |
| `docs/FINAL_SUBMISSION_STATUS.md` | **New.** This file. |
| `scripts/capture_final_demo.mjs` | **New.** Captures the 8 `final-*` screenshots against the real corpus; fails on fixture leakage or a surviving OTP. |
| `apps/web/public/widget-host.html` | **New.** A plain third-party host page so the widget can be photographed where it actually runs. `public/aura-widget.js` beside it is a copy of `packages/widget/dist/aura.js`. |
| `var/supplied/pack-01/` | 3 AU Bank PDFs collected, `extras.csv` and `manifest.csv` updated, corpus imported. |
| `docs/screenshots/README.md` | Two eras separated; stale corpus statements corrected; `final-*` set documented. |
| `docs/ps-traceability.md` | "Zero AU Bank documents" corrected to 2; import row updated. |
| `apps/web/src/features/chat/useChat.ts` | **Defect fix** — adopt the server's stored user text, so a redacted credential stops being displayed as typed. |
| `apps/web/src/App.test.tsx`, `src/test/conversationApi.ts` | Test pinning that fix. |
| `apps/api/app/main.py` | **Defect fix** — the 1 MB JSON body ceiling was being applied to the authorised-content import route, which has its own 25 MB limit. |
| `tests/api/test_supplied_import.py` | Two tests pinning that fix: a document over the JSON ceiling imports, and an oversized JSON body is still refused. |

### Three defects this pass found

Capturing `final-07` failed its own check: `123456` was on screen. The server
was correct throughout — it stored and returned `my OTP is [redacted]` — but
the browser's optimistic bubble kept the typed text for the rest of the
session, directly under a notice saying the credential had been removed. A
reload showed the redacted form, so the two views disagreed.

One line in `useChat.ts` now adopts `turn.user_message.content`. Re-captured
clean. **This is why screenshots are taken by a script that asserts, rather
than by hand.**

**The second: the import route could not accept a document over 1 MB.**

`request_context` in `main.py` rejects any body over `max_request_bytes`
(1 MB) before routing, exempting upload routes because they enforce their own
`max_upload_bytes` (25 MB). The exemption matched `POST /documents` only — so
`POST /admin/sources/{id}/import`, the authorised-content path a bank's own
PDFs arrive through, inherited the JSON ceiling.

It surfaced the moment a real document was tried: AU Bank's consolidated
savings schedule of charges is 4.3 MB and came back
`413 Request body is too large.` Every document imported before then happened
to be under 1 MB, so nothing had caught it. **The feature the whole corpus
story depends on was capped at a twenty-fifth of its documented limit.**

Fixed by matching `/import` as well, pinned by two tests — one that a large
document imports, and one that an oversized *JSON* body is still refused, so
the exemption cannot quietly widen into a hole.

**The third: a screenshot that was not of the thing it claimed.** See item 10
above. Not a code defect, but the same failure mode as the other two — an
artefact nobody had checked against what the server actually did.

All three were found the same way: by making a script assert on the API
responses behind an image, instead of trusting the image.

---

## 5. Tests executed, with exact results

| Suite | Result |
|---|---|
| Backend `pytest -q`, final | **2,625 passed, 2 skipped, 0 failed, 0 errors** (25m 50s). |
| The setup errors, resolved | Earlier runs reported 1–6 setup errors. The hypothesis — contention, not code — was tested by re-running the suite with **no competing database load**: **zero errors, three times running**. Every one of those errors was an `asyncpg` connection timeout in a fixture while screenshot captures and corpus imports hit the same Postgres container; none was ever an assertion. The suite is clean and the earlier ambiguity is withdrawn. |
| Frontend `vitest run` | **341 passed**, 22 files |
| Widget `vitest run` | **128 passed**, 6 files |
| Security `pytest tests/security/` | **340 tests** (inside the 2,625) |
| Adversarial control tier | **23/23** |
| `tsc -b` / `eslint .` | clean |
| `ruff check` | All checks passed |
| `vite build` (web) | 16.46 s |
| `npm run build` (widget) | `aura.js` 35.47 kB / 12.59 kB gzip |
| `pytest tests/api/test_supplied_import.py` | **23 passed** (21 existing + 2 new) |
| Screenshot capture | **8 flows, 8 ok, 0 leaked, 0 failed** |
| Corpus import | 3 documents imported, **3 authorised documents / 84 chunks** live (5 imported, 2 withdrawn) |
| Submission-mode isolation | verified live — fixture question abstains, no fixture text |
| API exposure | `netstat` shows the API on **127.0.0.1:8000 only**; Vite on `[::1]:5173` only |
| Secrets | only `*.env.example` tracked; `.env` git-ignored; no key material in any report |

Nothing is still running.

---

## 6. What only the user can do

1. **Download the PDFs.** The 15 links in
   [`MANUAL_DOWNLOADS.md`](MANUAL_DOWNLOADS.md) need a browser. Priority:
   `e01` savings SOC, `e04` debit card SOC, `e05` personal loan SOC.
2. **Save the credit-card pages as PDF** (`06`–`14` in
   [`PAGES_TO_SAVE.md`](PAGES_TO_SAVE.md)) — the only route to the demo's
   headline question.
3. **Record the video.** [`FINAL_DEMO_RUNSHEET.md`](FINAL_DEMO_RUNSHEET.md)
   and [`FINAL_VIDEO_VOICEOVER.md`](FINAL_VIDEO_VOICEOVER.md).
4. **Build the deck** from [`ppt-outline.md`](ppt-outline.md).
5. **Commit.** Nothing in this pass was committed or pushed, by instruction.
6. **Ask the organiser** whether an authorised corpus exists, and whether
   AU Bank will allowlist the crawler's user agent — see
   [`access-request.md`](access-request.md).

### Exact commands

```bash
cd aura
AURA_CORPUS_MODE=submission ./scripts/dev_up.sh     # the demo stack
node scripts/capture_final_demo.mjs                 # re-take screenshots
.venv/Scripts/python.exe scripts/pack_helper.py --collect   # after downloading
```

Then Parts B and C of
[`MANUAL_CORPUS_IMPORT_CHECKLIST.md`](MANUAL_CORPUS_IMPORT_CHECKLIST.md).

---

## 7. Ready to record? Ready to submit?

**Ready to record: yes.** The stack runs, the corpus returns genuinely
grounded cited answers over real AU Bank content — including a real rupee
figure from the bank's own schedule of charges — the abstention is correct and
demonstrable, and EMI, Hinglish, voice, injection handling, credential
redaction and the widget all work live. Every step of the runsheet was
executed before it was written down.

**Ready to submit: yes, as an MVP, with the limitations stated.** The code,
tests, evaluation framework, security controls and documentation are complete
and honest.

**Not ready, and must not be claimed:** AU Bank answer accuracy, production
readiness, or production load capacity. The authorised corpus is 5 documents.
Until that changes, the correct description of AUra is *a working grounded
retrieval assistant whose accuracy on AU Bank content has not been measured* —
and the submission says exactly that, in the README, the deck, the voiceover
and this file.
