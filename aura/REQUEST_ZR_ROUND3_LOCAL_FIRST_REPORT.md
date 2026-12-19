# Request Z-R — Round 3 Local-First Report

Dated 2026-12-19. Supersedes the AWS-first plan for Round 3 only; nothing from
Request Y or Z has been deleted.

Every capability below is labelled:

- **VERIFIED** — I ran it in this session and the evidence is quoted.
- **PARTIALLY VERIFIED** — it runs, with a stated limit on what that proves.
- **NOT VERIFIED** — implemented, never exercised against the real thing.
- **BLOCKED** — cannot proceed without something I do not control.

---

## 0. What changed, and what did not

The organisers confirmed Round 3 infrastructure is **not provided by default**
— available on justified request or at the Finale, and decommissioned on
**31 December 2026**.

**AWS authentication was stopped immediately.** No SSO session was ever
established: two browser logins expired unapproved, and the only artefact left
behind is a client-registration file carrying no credentials. `~/.aws/config`
holds an inert profile template with no account id, no role and no token.
**No AWS resource has ever been created and no paid model has ever been
invoked.**

**Nothing AWS-related was deleted.** Verified present:

| Asset | Lines |
|---|---|
| `deploy/bootstrap.sh`, `release.sh`, `teardown.sh`, `restore.sh`, `backup.sh` | 194 / 155 / 293 / 188 / 72 |
| `deploy/docker-compose.prod.yml`, `nginx.conf.template`, `Dockerfile`, `entrypoint.sh` | 203 / 216 / 106 / 207 |
| `deploy/.env.production.example` (SSM parameter names) | 126 |
| `scripts/aws_cost_model.py` | 296 |
| `apps/api/app/services/answers/providers/bedrock.py` | 599 |
| `docs/deployment.md` | 693 |

`docs/deployment.md` now opens with a **DEFERRED** banner rather than reading
as current.

---

## 1. Audit — what needed AWS, and what did not

**Result: nothing on the demonstration path needs AWS.** The coupling is
narrower than expected.

| Component | Local? | Evidence |
|---|---|---|
| Embeddings (BGE-M3, 1024-d, CPU) | ✅ | `application_starting … embedding_provider=bge_m3` |
| Answer generation (`extractive`) | ✅ | `answer.provider = 'extractive'` on live responses |
| PostgreSQL 16 + pgvector | ✅ | readiness `database up`, `pgvector up` |
| Redis + Celery | ✅ | `celery@cca7db1812a5: OK / pong`, **7 tasks registered** |
| Migrations | ✅ | readiness `migrations up 0008_widgets` |
| Frontend, admin, widget | ✅ | 200 + 86 tests pass; live endpoints 200 |
| Transcription / OCR | ✅ | on-device `local_whisper` / `disabled` |
| **Bedrock** | ❌ | the only AWS dependency, and it is **opt-in and off** |

### boto3 is not on the startup path — VERIFIED

`grep` for `boto3` in `core/config.py` matches **comments only**; there is no
import. The SDK is imported lazily inside the factory's `bedrock` branch, so a
machine with no AWS SDK configuration starts normally.

### No startup path fails for missing AWS credentials — VERIFIED

The API was restarted with **no `AURA_ANSWER_PROVIDER` override** to prove the
configuration stands alone, and came up clean.

### Does the local extractive provider produce grounded answers? — VERIFIED

Yes, and this audit found a defect that made the answers wrong. See §2.1.

---

## 2. Defects found and fixed

### 2.1 The amount was being deleted from the answer — FIXED, VERIFIED

Probing the extractive provider with a realistic passage returned:

```
claim: 'The annual debit card fee is Rs.'
```

The figure was gone. The cause was in `_SENTENCE_RE`:

```python
_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
```

It split after **any** period, so `"Rs. 199"` became `"…is Rs."` and `"199."`,
and the provider's 25-character floor then discarded `"199."` as a heading
fragment.

**Why this mattered more than it looks.** The output was a grammatically
complete sentence, correctly cited, quoted verbatim from a real document, and
it passed every grounding check — with the one fact the user asked for
removed. That is worse than abstaining. For an assistant whose questions are
almost entirely fees, rates, limits and charges, and whose corpus is Indian
banking text where `Rs.` precedes nearly every number, this sat on the main
path of nearly every answer.

**It existed in three places**, including `entailment.py` — the grounding
gate — with a comment in one explicitly justifying the duplication. Fixing
only the provider would have made things *worse*: the provider would quote a
sentence the gate could not find in the evidence, and a true claim would be
rejected as unsupported.

**Fix.** One shared `apps/api/app/services/answers/sentences.py`, used by the
provider, the grounding gate and the prompt-injection sanitiser. A period ends
a sentence unless the word before it is an abbreviation (`Rs.`, `No.`, `Pvt.`,
`i.e.`, single-letter initials). A period after digits is always a boundary,
so `"…is 199. The next…"` still splits.

The trade-off is deliberate and one-directional: a sentence genuinely ending
in `etc.` now joins the next one. Two sentences quoted together are still
verbatim, still cited and still true. A truncated amount is not.

**Verified on the live request path**, not just in a unit test:

| | Answer text |
|---|---|
| Before | `The annual debit card fee is $199. Annual debit card fee \| Rs.` |
| After | `The annual debit card fee is $199. Annual debit card fee \| Rs. 199` |

**20 regression tests** added in `tests/unit/test_sentences.py`, including the
cross-module invariant that the provider and the gate agree. **Mutation
check:** disabling the abbreviation rule makes **10 of 20 fail**; restoring it
returns 20/20. The tests pin behaviour rather than decorate it.

**No grounding or security gate was weakened.** The claim is now *longer* and
still verbatim from the cited chunk, so it is strictly more grounded. The
sanitiser still removes an injected instruction whole — covered by a test.

### 2.2 A fresh local checkout looked broken — FIXED, VERIFIED

`AURA_ANSWER_PROVIDER` was **absent from `.env`** and set to `disabled` in
`.env.example`, so a developer following the README got retrieval with **no
composed answer**. The project's own production template already calls that
state "reads as a broken assistant". The API only worked earlier because it
was started with an explicit shell override.

Fixed: `.env.example` and the local `.env` now set `extractive`, with the
reasoning written next to it. The **code default stays `disabled`** —
fail-closed is right for a library; a developer template is a different thing.

### 2.3 `.env.example` contradicted itself on five keys — FIXED

`AURA_ASR_PROVIDER`, `AURA_ASR_LOCAL_MODEL`, `AURA_ASR_LOCAL_DEVICE`,
`AURA_ASR_LOCAL_COMPUTE_TYPE` and `AURA_ASR_MAX_DURATION_SECONDS` were each
declared **twice**. A later assignment silently wins, so editing the first
block changed nothing. The duplicate block is gone; its SEC-07 rationale
(Cook_GPT shipping raw audio to Google's unauthenticated endpoint) was moved
into the surviving block rather than lost.

---

## 3. No silent fallback — VERIFIED by running it

The brief's requirement is that Bedrock must not quietly become extractive.
Tested with **zero AWS credentials present**:

| Configuration | Result |
|---|---|
| `extractive` | builds, `is_ready=True`, answers, `provider='extractive'` |
| `bedrock`, no credentials, **no fallback** | raises `AnswerProviderUnavailableError: no AWS credentials could be resolved for the Bedrock call` — **loud** |
| `bedrock` + `fallback=extractive` | logs **`[warning] answer_provider_fallback primary=bedrock substitute=extractive`**, and the draft reports `provider='extractive'` — **never `bedrock`** |
| `bedrock`, empty model id | `Settings` **refuses to construct**: "there is no default: Bedrock model availability depends on the account…" |

The model id is **not hard-coded** anywhere and has no default, by design.
Embedding dimensions are unchanged at **1024**.

---

## 4. Full-stack local demonstration — VERIFIED

Live HTTP against `127.0.0.1:8000`, no AWS, corpus = **3 synthetic documents /
6 chunks / 6 embeddings**.

| # | Check | Result |
|---|---|---|
| 1 | Unauthenticated `/api/v1/conversations` | **401** |
| 2 | English answer | `completed` / `answered`, `provider=extractive`, **2 citations** |
| 3 | Multi-turn Hinglish follow-up | resolved to `"Iska annual fee kitna hai? (referring to: debit card)"` |
| 4 | Hindi (Devanagari) | abstains **in Hindi**, no fabrication |
| 5 | Out-of-scope ("invest in Bitcoin?") | abstains, does not improvise |
| 6 | Retrieval | `strength=sufficient`, `should_abstain=False`, 3 results |
| 7 | Readiness | **`ready`** — database, pgvector, migrations `0008_widgets`, redis, embeddings `bge_m3/1024d` |
| 8 | `analytics/answers`, `feedback/summary` | **200** |
| 9 | `admin/sources`, `widgets`, `documents` | **200** authenticated, **401** anonymous |
| 10 | Celery worker | `pong`, 1 node online, **7 tasks registered** |

### Tenant isolation — VERIFIED, by accident and then on purpose

The first run abstained on a question the corpus *does* answer. The cause was
not a bug: the demo identity was new and owned nothing, and the documents
belong to `dev-user` and `widget_demo_tenant`. Re-running as the owning
identity returned the grounded answer with citations. **A tenant genuinely
cannot see another tenant's documents**, and the system abstains rather than
leaking.

### Corpus labelling

Everything above was answered from **invented fixtures describing a bank that
does not exist** (`$199`, `testbank.invalid`). **This is not AU Bank content
and no result here is evidence about AU Bank answer accuracy.** The synthetic
corpus is even internally inconsistent — one document says `$199`, another
`Rs. 199`, and the extractive provider quotes both — which is a property of
the fixtures, not of the retrieval.

---

## 5. Test results — VERIFIED

| Suite | Result |
|---|---|
| **Full backend suite (`pytest tests/`)** | **1813 passed, 2 skipped** (21:00) |
| `tests/unit` + answer-service integration | **875 passed, 2 skipped** |
| `tests/security` + widget API + Redis rate limiting | **290 passed** |
| `tests/contract` + worker entrypoint | **79 passed** |
| `tests/unit/test_sentences.py` (new) | **20 passed**; mutation → 10 fail |
| Frontend (`apps/web`) | **200 passed**, `tsc -b` clean, `eslint .` clean, production build **1964 modules** |
| Widget (`packages/widget`) | **86 passed**, typecheck clean |
| `ruff check apps/api/app` | clean |

The two skips are legitimate and declare their reason (optional extras
installed, so a fallback path is unreachable). **No test was marked passed
that did not run, and no duplicate tests were added to inflate counts.**

---

## 6. AU Bank corpus — BLOCKED

| | |
|---|---|
| AU Bank pages indexed | **0** |
| URLs enumerated from sitemaps | 3,403 |
| Approved source records | 200 |
| `processing_errors` | **91**, every one `FetchFailedError: Server returned HTTP 403` |

AU Bank's edge protection (Cloudflare managed challenge) answers this client
`HTTP 403`. **Not** rate limiting — requests were 8 seconds apart and still
refused. **Not** an AUra policy check — these are real upstream responses.

**No bypass was attempted and none will be.** No user-agent impersonation, no
proxy rotation, no retry storms, no challenge solving.

### Three authorised routes, in order of preference

1. **Organiser-brokered allowlisting** — AU Bank adds AUra's crawler
   (identified user-agent, published contact, declared egress IP) to its edge
   allowlist. Correct for an official assistant. Needs an egress IP, which
   needs hosting — currently deferred.
2. **An authorised corpus hand-off** — the bank supplies PDFs/HTML exports
   plus a manifest. **The workflow already exists and is tested**:
   `scripts/import_corpus.py` walks a CSV manifest and posts each file through
   `POST /api/v1/admin/sources/{id}/import`, so approval gating, upload
   validation and content-hash deduplication all still apply. Nothing writes
   to the database directly. Re-running is safe: unchanged content returns
   `unchanged`. **This is the fastest route and needs no infrastructure.**
3. **Public authorised documents** supplied by the organisers with written
   confirmation of their provenance.

`docs/access-request.md` holds the request text.

**Until one of these completes, AUra has no AU Bank content and no claim about
AU Bank accuracy will be made.**

---

## 7. Evaluation — 61 questions, and the gap

`evaluation/datasets/v1/` — VERIFIED by parsing:

| File | Questions | What a score there means |
|---|---|---|
| `synthetic_testbank.jsonl` | **48** | the evaluation and verification code works |
| `hand_authored.jsonl` | **13** | AUra declines rather than improvises |
| `au_bank.jsonl` | **0** | the only file whose results could be called AU Bank accuracy |

Languages: 49 `en`, 7 `hi`, 5 `hi_latn`. Categories span fees, interest rates,
minimum balance, eligibility, debit/credit card, recurring deposit, multi-turn,
missing evidence, out-of-scope and adversarial.

The manifest already refuses a headline score: *"Results are reported per
provenance and never averaged across them. A synthetic benchmark cannot prove
AU Bank answer accuracy."* That stays.

### Plan for ≥60 real AU Bank questions, once content is authorised

Written **now**, executed only after ingestion is verified. No results will be
fabricated in the meantime.

| Band | Questions | Drawn from |
|---|---|---|
| Fees and charges | 12 | the schedule-of-charges document |
| Interest rates (savings, FD, RD) | 10 | rate tables, with effective dates |
| Eligibility and documents | 8 | account/card opening pages |
| Cards | 8 | debit and credit card terms |
| Digital banking and limits | 6 | net/mobile banking pages |
| Multi-turn follow-ups | 6 | pairs built on the above |
| Hindi / Hinglish | 8 | translations of the above, same expected facts |
| Must-abstain | 6 | facts genuinely absent from the corpus |
| **Total** | **64** | |

Rules carried over: every question cites the source document and its effective
date; expected facts are recorded as values, not prose; abstention questions
are chosen because the corpus genuinely lacks the answer; the dataset version
is frozen once results are published against it.

---

## 8. Known limitations — stated, not minimised

1. **No AU Bank content.** Everything demonstrated runs on synthetic fixtures.
2. **The corpus is 3 documents / 6 chunks.** Retrieval quality and latency at
   real scale are **NOT VERIFIED**.
3. **No translation, deliberately.** A Hindi or Hinglish question over an
   English corpus returns the English sentence verbatim with a note saying so.
   The extractive provider cannot rephrase; it quotes.
4. **`extractive` gives up fluency.** It will not combine two passages into one
   sentence, so answers read as quotations. That is the cost of being unable
   to fabricate a fee.
5. **No real hosted LLM call has ever been made** from this repository.
6. **Cold start is 60–80 s** while BGE-M3 loads; readiness reports
   `initialising` and refuses traffic until a vector of the right width is
   produced.
7. **Concurrency ≤ 2** for acceptable latency on 2 vCPUs (p90 9.1 s at 4).
8. **The first-party API is not rate limited** — it sits behind authentication;
   the widget boundary *is* limited, through Redis.
9. **Clerk is not configured locally** (`auth_configured=False`); the
   test-override path is used, which is refused in production.

---

## 9. Third-party model and API disclosure

| Component | What it is | Where it runs | Data leaving the host |
|---|---|---|---|
| BGE-M3 embeddings | BAAI, open weights | **this machine**, CPU | none |
| Extractive answering | AUra's own code | **this machine** | none |
| faster-whisper (ASR) | open weights, optional | **this machine** | none |
| LangGraph | in-process state machine | **this machine** | none — LangSmith tracing forced off, and production refuses to start if any `LANGSMITH_*`/`LANGCHAIN_*` variable is set |
| AWS Bedrock | hosted (Nova/Titan/Llama/Mistral) | **not used** | none — never invoked |
| OpenAI / ChatGPT | **not implemented** | — | none |
| Clerk | hosted auth | not configured locally | none locally |

**No document text, question or audio leaves this machine in the Round 3
configuration.**

---

## 10. Status summary

| Capability | Status |
|---|---|
| Local full stack (API, DB, pgvector, Redis, Celery, web, widget) | **VERIFIED** |
| Grounded answers with citations | **VERIFIED** (synthetic corpus) |
| Conversation persistence and multi-turn | **VERIFIED** |
| Hindi / Hinglish understanding and abstention | **VERIFIED** (synthetic corpus) |
| Authentication and tenant isolation | **VERIFIED** |
| Rate limiting (widget, Redis-backed) | **VERIFIED** |
| Background ingestion + worker healthcheck | **VERIFIED** |
| Admin, analytics, feedback surfaces | **VERIFIED** |
| No silent Bedrock→extractive degradation | **VERIFIED** |
| Retrieval quality at real corpus scale | **NOT VERIFIED** |
| Real Bedrock invocation | **NOT VERIFIED** (deferred, not needed) |
| AU Bank answer accuracy | **BLOCKED** — 403, zero pages indexed |
| AWS deployment | **DEFERRED** — intact, awaiting approval or Finale |

### What I need from you

1. **Choose a corpus route** (§6). Route 2 — an authorised document pack — is
   the fastest and needs no infrastructure; the import workflow is already
   built and tested.
2. Nothing else. Round 3 runs locally today.
