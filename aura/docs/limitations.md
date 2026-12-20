# Known limitations

The single place a reviewer should look before believing anything else in this
repository. Every item here is a limitation of the *shipped system*, not a
to-do list.

Detail for individual areas lives in `docs/limitations-and-disclosure.md`,
`docs/evaluation.md`, `docs/threat-model.md` and `docs/access-request.md`; this
document is the index and the summary, and it is authoritative where they
disagree.

---

## 1. AU Bank content — the limitation that governs all the others

**AU Bank's corpus is not indexed.** Discovery ran against the bank's own
sitemaps and classified 3,394 URLs, of which 820 were in scope and 195 sources
were approved. **Every crawler fetch returns HTTP 403 from the bank's edge.**

- `robots.txt` *permits* the crawl. The block is bot management, not a
  publisher's instruction.
- Bypassing it was out of bounds and **was not attempted**: no user-agent
  spoofing, no CAPTCHA or WAF evasion, no proxies, no reuse of a human's
  browser session. The crawler identifies itself honestly and paces itself.
- `docs/access-request.md` records the access that would unblock this.

**Five documents were obtained by hand** and imported through
`POST /admin/sources/{id}/import` — the same route an authorised feed would
use, with provenance, versioning and content-hash deduplication. Of 22 PDFs
downloaded, **13 were scanned images with no extractable text** and could not
be used.

### What follows from this

> **AU Bank answer accuracy is NOT ESTABLISHED.** No number anywhere in this
> repository, in the deck, or in any report is an AU Bank accuracy figure.

Thresholds are **uncalibrated structural defaults**. The API says so itself:
`retrieval_assessment.thresholds_calibrated` is `false` on every response, and
the UI surfaces it. Calibration needs authorised content and a question set
written by someone who knows those documents.

## 2. Corpus coverage

The indexed corpus is small enough to list. A question outside it will
correctly abstain, and that abstention is **not** evidence of a retrieval
defect.

- There is **no fixed-deposit rate card** in the corpus. FD interest and
  premature-withdrawal questions have no evidence to answer from.
- There are **no Hindi-language source documents**. A Hindi question retrieves
  English passages; the answer explains in Hindi and the quotations stay in
  English, labelled as such (`features/answer/answerScript.ts`). An English
  quotation is never presented as a Hindi answer.
- Two sources that were printed web pages (site navigation, menus and a footer
  sitemap rather than a published schedule) had their approval **withdrawn**,
  because they were being quoted as banking evidence. Nothing was deleted; the
  change is reversible by re-approving. The underlying detector
  (`services/ingestion/chrome.py`) needs a repeat across at least three
  documents to recognise page furniture, so two such documents could not
  trigger it. That gap is open.

## 3. Language evaluation

What is measured is **understanding**, on a small set authored in this
repository. Sample sizes are stated because they are small:

| Measured | Result |
|---|---|
| Language detection | 18/18 |
| Intent routing | 16/16 |
| Referent resolution | 16/16 |
| Multi-turn referents across a language switch | 11/11 |

What is **not** measured: Hindi or Hinglish **answer quality**, because there
is nothing authorised to answer from (§1, §2). Do not read the table above as
a multilingual accuracy claim.

Voice **input** is implemented and tested (`faster-whisper`, local, no audio
leaves the host, no external ASR service). Voice **output** is not implemented
and must not be claimed.

## 4. Unverified external integrations

| Integration | Status |
|---|---|
| AWS (any service) | **No resource has ever been provisioned.** `deploy/` and `docs/deployment.md` are a design and a cost model, not a deployment. |
| Amazon Bedrock | Provider code exists (`services/answers/providers/bedrock.py`) and has **never been invoked**. Its answer quality is unknown. |
| AU Bank systems of any kind | No integration exists, authorised or otherwise. |
| Hosted LLM of any kind | None has been called from this repository. |

The shipped answer provider is `extractive`: it quotes sentences from approved
documents and composes nothing. That is a deliberate design choice, not a
placeholder.

## 5. Operational gaps

- **The 24-hour refresh is built and unit-tested, but has never been observed
  completing a real cycle.** `beat_schedule()` is constructed and wired into
  `apps/api/app/worker.py`; a Celery Beat process has not been run long enough
  in this repository to watch a full period elapse.
- **Reranking ships but is off by default.** `AURA_RERANKER_PROVIDER` defaults
  to `disabled`, and `.env.example` leaves it disabled. The cross-encoder
  reranker exists and works; it is not in the default path.
- **Embeddings default to `fake`.** `.env.example` ships
  `AURA_EMBEDDING_PROVIDER=fake` so a clone starts and the test suite runs
  without a 2 GB download. Fake vectors are deterministic nonsense. The README
  and `.env.example` both say so in full, and **production refuses to start on
  `fake`** — so this can only mislead a local evaluation, never a deployment.
- **Horizontal scaling is a property of the design, not a measurement.** The
  API holds no in-process session state, but it has never been run
  multi-instance.
- **Load figures are from one laptop.** `docs/load-testing.md` labels them as
  such. They are not production capacity and must never be quoted as such.
- **The production Docker image has not been built in CI.** `docker-compose`
  is exercised daily for Postgres and Redis.
- Celery worker and Beat are not required for the web app to answer questions;
  they are required for ingestion and refresh.

## 6. Security limitations

Stated in full in `docs/security.md` and `docs/threat-model.md`. The two that
most need saying out loud:

- **AUra is not claimed to be jailbreak-proof.** The adversarial suite passes
  and retrieved content is treated as data rather than instruction, but no
  *hosted* model has been invoked from this repository, so whether a hosted
  model would resist an injection that evades these filters is untested.
- **No regulatory compliance review has been performed.** No claim of RBI, DPDP
  or any other compliance is made anywhere.

AUra is information-only. It performs no transaction, holds no account
credential, and routes account-specific questions to AU Bank's authenticated
channels.

## 7. Known technical limitations

- `transformers` is unpinned in `pyproject.toml` while the BGE-M3 model
  revision is pinned. A `transformers` release could change tokenisation
  behaviour without a version bump here.
- Chunk boundaries can split a sentence. The UI marks a quotation that starts
  or stops mid-sentence rather than completing it — completing it would mean
  putting generated text under a citation.
- `document_title` is `null` for every crawled PDF in the current corpus, so
  citation cards fall back to the filename, labelled as a filename.
- Effective dates are read from a document's own words, never from a file
  timestamp. A document that states none shows "Effective date not stated".

---

## What would remove these limitations

One thing, mostly: **authorised AU Bank content**, plus a question set written
by someone who knows those documents. With both, thresholds can be calibrated
and accuracy measured rather than asserted. Everything else on this page is
either a deliberate scope decision or a few days of work.
