# Submission-readiness audit — 20 December 2026

Written for: engineering reviewers and challenge judges.

A full-repository audit against the problem statement, the submission deck and
the running product, followed by the fixes it produced. Scope was the whole of
`aura/`; `Cook_GPT-main/` is a read-only reference baseline and was not
touched.

The short version: **the repository was in better shape than the audit brief
assumed.** The things it told me to hunt for — hardcoded banking answers, fake
AI responses, fabricated citations, demo labels in customer-facing UI,
synthetic content reaching production retrieval — were, with one exception,
already absent or already guarded. What the audit did find was a
correctness bug no existing check could catch, a setup trap that would have
made an evaluator conclude retrieval was broken, and a documentation estate
that had drifted away from the code.

---

## A. Cleanup summary

### Removed

| What | Why |
|---|---|
| 650 MB of untracked pitch-film render output | Generated audio, frames and encodes at the repo root. Gitignored, not deleted; the scripts that produce it stay tracked. |

Nothing else was removed. No module was deleted, no migration was touched, no
API contract changed, no test was weakened, and no document or database record
was destroyed.

### Retained, after checking

| What | Why it stays |
|---|---|
| `/embed-demo` route and `EmbedDemo.tsx` | A widget-integration showcase on a deliberately fictional host page ("Northwind Bank"), labelled as such. The word "Demonstration" appears **once in the entire built bundle**, on that page, as a truthful disclaimer about the fictional host — not as a label on the product. The customer-facing chat UI contains the word zero times, and the widget bundle contains it zero times. |
| `MockAnswerProvider`, fake embeddings, mock ASR | Test fixtures, and `Settings._production_problems` refuses to start production with any of them. |
| `SAMPLE-NOT-AU-BANK-fee-schedule.md`, `card-partial.html` (`testbank.invalid`) | Development fixtures. Verified unreachable in submission mode — see §D. |
| `features/chat/journeys.ts` | Guided journeys that submit a real question through the ordinary send path. No canned result; a journey can only show what the backend returned, abstention included. |
| Every `FINAL_*`, `PITCH_FILM_*` and dated report under `docs/` | Point-in-time records. Their figures were refreshed where they described the *current* state and left alone where they described a past run. |

### Refactored

- `services/corpus/suggestions.py` — `predicate` annotated so both SQL
  expression branches type-check.
- Five files brought back under `ruff format`.

### Fixed

1. **A grounded answer to an ungroundable question** (see §B, the only
   functional defect found).
2. **The mypy error** that had been reported on every run.
3. **The setup trap**: `.env.example` ships `AURA_EMBEDDING_PROVIDER=fake` and
   nothing told a reader to change it. An evaluator following the README would
   have indexed real documents with deterministic nonsense vectors and
   concluded the retrieval pipeline was broken.
4. **Corpus figures in nine documents** — every one said 5 documents / 112
   chunks; the retrievable corpus is 3 / 84.
5. **Test figures in six documents**, including a README block still
   advertising one mypy error and four unformatted files that no longer exist.

---

## B. The one functional defect

Found by driving the live API, not by reading code.

**Question:** "What will be the exact debit card charge in 2030?"

**Before:** `state=answered`, four claims, each correctly cited to page 4 of
the consolidated schedule of charges, and no caveat of any kind. Every
individual claim was true and properly sourced. The answer as a whole implied
that AU Bank has published a figure for 2030.

**Why nothing caught it.** Grounding, facts and citation all pass — the claims
really are in the document. Evidence sufficiency passes — the retrieval was
good. Nothing is fabricated at the claim level. The mismatch is between the
period the *question* asks about and the period a schedule of charges speaks
for, and only the question text reveals it.

**Fix** (`services/answers/temporal.py`, wired in `answers/service.py`): the
claims stay, with their citations, and the answer carries an explicit
statement that no figure for that year is established. Refusing outright would
be the worse failure — someone asking about 2030 usually still wants to know
what is charged today, and the documents answer that precisely.

Detection is deliberately narrow: an explicit four-digit year later than the
year the question is asked in, with the current year read at call time. Not
"next year", not "in future", and not a bare "will" — "will I be charged if I
close the account?" is about a rule that is already published.

**Verified live, both halves:**

```
"...debit card charge in 2030?"       -> caveat present, 4 claims kept
"What are the charges for a debit card?" -> caveat absent
```

24 unit tests cover it, including every negative case and the clock boundary.

---

## C. PS compliance

`docs/PS_COMPLIANCE_AUDIT.md` remains the authority — it was built bullet by
bullet from the actual problem statement. `docs/ps-traceability.md` is the
per-requirement matrix. This audit changed one thing in them: the corpus
figures, which were overstated in both.

Status by task, unchanged by this audit except where noted:

| Task | Status |
|---|---|
| 1 — Discovery, ingestion, refresh | Implemented and tested, **except** that the 24-hour refresh has never been observed completing a real cycle, and crawling AU Bank is **blocked by HTTP 403** at the bank's edge. |
| 2 — Conversational search and answer engine | Implemented and tested. **Improved by this audit** — see §B. |
| 3 — Multilingual and voice | Understanding measured on a small set; **answer quality in Hindi/Hinglish is not measured and not claimed**. Voice input implemented and tested; voice output not implemented. |
| 4 — Security and responsible AI | Implemented and tested; see `docs/security.md` §5 for what is explicitly not claimed. |
| 5 — UI, widget, integration | Implemented and tested. No demo contamination found in customer-facing surfaces. |
| 6 — Cloud and operations | Local implementation real; **AWS is designed, not deployed.** No resource has been provisioned. |

---

## D. Testing report

Full detail and reproduction commands: [`test-results.md`](test-results.md).

| Suite | Result |
|---|---|
| Backend `pytest -q -p no:randomly` | **2,649 passed, 2 skipped, 0 failed** (22m 37s) — re-run after every change in this audit |
| Frontend `vitest run` | **341 passed**, 22 files |
| Widget `npm test` (incl. Playwright) | **128 passed**, 6 files |
| `ruff check` / `ruff format --check` / `mypy` | clean / clean / clean |
| `tsc --noEmit` / `eslint` / `build` (web and widget) | clean / clean / success |
| `alembic upgrade head` on an empty database | `0001_initial` → `0009_discovery_depth`, exit 0 |
| `alembic check` | no drift |

The two skips are self-describing guards that skip *because* an optional extra
is installed, making their code path unreachable.

### Verified by execution rather than by reading

`visible_chunk_predicate` was run directly against the corpus in both modes:

```
development   e01 58 · e16 13 · e17 13 · card-partial.html 2 · SAMPLE-NOT-AU-BANK 2
submission    e01 58 · e16 13 · e17 13
```

`GET /api/v1/corpus/status` independently agrees: 3 authorised documents, 84
chunks. **No synthetic content is retrievable in submission mode**, which is
what `_not_a_reserved_test_domain` claims and what this confirms.

### Live surfaces

| Surface | Result |
|---|---|
| `GET /health/live` | 200 |
| `GET /health/ready` | **503 while the embedding model loads, 200 once warm.** Correct: the log shows `readiness_not_ready failing=['embeddings']`, and a load balancer must not route to a process whose model has not loaded. Not a defect. |
| Web app (Vite, `:5173`) | 200 |
| Widget host page (`examples/au-bank.html`, `:4173`) | 200 |

---

## D2. Repository and database audit

Run after the fixes above. Every row is a query or a script that was executed,
not a file that was read.

### Database integrity

| Check | Result |
|---|---|
| Orphan chunks (no document) | **0** |
| Chunks whose owner differs from their document's | **0** |
| `COMPLETED` documents with no chunks | **0** |
| Sources with more than one `ACTIVE` version | **0** — no superseded version can compete with a live one |
| Duplicate `canonical_url` across sources | **0** |
| Documents sharing a `content_hash` | **0** — deduplication is holding |
| Chunks with no embedding | **0** of 116 |

### Embedding consistency

Two model identities exist in the table, which looked like a defect and is
not:

| Model | Revision | Dim | Normalised | Rows | Documents |
|---|---|---|---|---|---|
| `BAAI/bge-m3` | `5617a9f6…` (pinned) | 1024 | yes | 114 | every AU Bank document |
| `fake-deterministic-v1` | `fake-v1` | 1024 | yes | 2 | `SAMPLE-NOT-AU-BANK-fee-schedule.md` only |

Every real document is embedded with the one pinned revision. The only fake
vectors belong to the synthetic fixture, which submission mode already
excludes — so no retrievable chunk is embedded with a different model from
the query.

### Dead code and dependencies

| Check | Result |
|---|---|
| Python modules under `apps/api/app` with no inbound reference | **none** |
| Unreferenced frontend/widget modules | **none** (`vite-env.d.ts` and `iife.ts` are an ambient declaration and a build entry) |
| Runtime Python dependencies never imported | **none that are not deliberate**. `uvicorn` (CLI), `asyncpg` and `greenlet` (SQLAlchemy), `h2` (httpx ALPN), `kombu` and `python-dateutil` (direct pins that stop a transitive resolver picking an incompatible version), `python-multipart` (FastAPI form parsing) — each already carries its rationale in `pyproject.toml` |
| Frontend runtime dependencies unreferenced in source | **none** of 7 |
| Widget runtime and peer dependencies | **zero**, confirming the claim made for it |
| Tracked build artefacts, `__pycache__`, logs | **none** across 683 tracked files |

### Evaluation suite

`python scripts/evaluate.py --help` runs, and the documented flags in
`docs/evaluation.md` match the parser. Its own help text carries the
disclaimer that results are reported per provenance and are **not** an AU Bank
benchmark. The run writes fixture rows inside a transaction that is always
rolled back, and never touches conversations, messages or feedback.

---

## E. Security report

Full detail: [`security.md`](security.md).

**Verified controls:** answer grounding with claim-level discard; one SQL
visibility predicate on every retrieval path; approval checked at read time;
tenant isolation in the query rather than after it; credential stripping
before storage, before logging and in the echoed question; retrieved content
treated as data not instruction; SSRF allowlisting with every redirect hop
re-validated; origin enforcement for the widget at the API; production
configuration guards that refuse to start on any test provider; no secrets in
tracked files; `.env` gitignored in both the root and `aura/`.

**Residual risks:** uncalibrated abstention thresholds (needs authorised
content); the page-furniture detector needs a repeat across three documents,
so a printed web page appearing twice is quoted as evidence; pattern-based
credential and harm detection; `transformers` unpinned under a pinned model
revision.

**Not claimed:** jailbreak resistance, regulatory compliance, third-party
penetration testing, CI dependency scanning, deployed production hardening.

---

## F. Submission readiness

### READY WITH DOCUMENTED LIMITATIONS

The system installs from the documented instructions, migrates from an empty
database, builds reproducibly, starts, answers real questions from real
approved documents with claim-level citations, abstains when it should, and
passes 3,118 automated tests with zero failures. No secrets are committed, no
imports are broken, no fabricated citation or canned banking answer exists in
any customer-facing path, and the word "Demo" appears nowhere in the product
UI.

It is **not** "READY FOR SUBMISSION" without qualification, for one reason
that no amount of engineering here can remove: **AU Bank's corpus is not
indexed**, because the bank's edge returns HTTP 403 to the crawler and
bypassing a bot control was out of bounds. Three documents obtained by hand
are enough to prove grounding and citation end to end; they are nothing like
enough to measure accuracy. Every document in this repository says so, and no
number anywhere is an AU Bank accuracy figure.

That is a documented limitation, not a defect — and it is stated on slide 2 of
the deck rather than buried at the end.

---

## G. Remaining work

Genuine blockers and external dependencies only:

1. **Authorised AU Bank content.** The single thing that would change the
   assessment above. See `docs/access-request.md`.
2. **A question set written by someone who knows those documents**, so
   abstention thresholds can be *calibrated* and accuracy *measured*.
3. **AWS provisioning**, if a deployed environment is wanted. Deliberately not
   done: no resource has been created and no cost incurred.
4. **A full 24-hour refresh cycle observed end to end.** Code and schedule are
   built and unit-tested; the cycle has not been watched.
5. **The page-furniture detector** cannot recognise a printed web page whose
   navigation appears across fewer than three documents. Mitigated
   operationally by withdrawing approval; the detector gap is open.
6. **Pin `transformers`.**

---

## H. Git status

Seven commits, all local. Nothing pushed.

| Commit | Subject |
|---|---|
| `d865783` | Backend: fix the one mypy error and the unformatted files |
| `8cf5072` | Setup: say that the shipped embedding provider produces nonsense |
| `1265e45` | Docs: correct the corpus figures, and add the missing traceability |
| `df761b8` | Answers: say when a question asks about a year the documents cannot cover |
| `20951e0` | Docs: refresh every test figure from an executed run |
| `c787207` | Repo: keep the 650 MB pitch-film render out of git |
| `ce28937` | README: index the four new documents |

**New files:** `apps/api/app/services/answers/temporal.py`,
`tests/unit/test_temporal_scope.py`, `docs/test-results.md`,
`docs/limitations.md`, `docs/security.md`, `docs/ppt-traceability.md`, this
report.

**Deleted files:** none.

**Migration changes:** none. `20261218_1810_0006_feedback_answer_feedback.py`
was reformatted; its revision identifiers and operations are unchanged, and
`alembic check` reports no drift.

**Secrets:** none committed. A scan of all 683 tracked files for AWS keys,
`sk-`/`ghp_` tokens, private keys and JWTs returned nothing; `.env` is ignored
in both the repository root and `aura/`; `.env.example` holds placeholders
only.
