# AUra — pitch film claim verification

**Written for:** the person recording the film, and anyone checking afterwards
that it did not overclaim.

Every statement in [`PITCH_FILM_VOICEOVER.md`](PITCH_FILM_VOICEOVER.md) appears
here with the evidence behind it. **A claim that is not in the first table does
not go in the film.** The second table lists claims that must not be made, and
why — several of them are things a reasonable person would assume are true.

Numbers marked *pending* were not measured at the time of writing. They stay
out of the film until they are.

---

## 1 — Safe to say

| # | Claim in the film | Evidence | Status |
|---|---|---|---|
| 1 | "Reads only documents an administrator has approved" | Read-time visibility filter: tenant, `COMPLETED` processing, `ACTIVE` version, `APPROVED` source, non-reserved host — `apps/api/app/services/retrieval/filters.py`. Covered by `tests/integration/test_corpus_isolation.py` | Verified |
| 2 | "No access to anyone's account" | No account, balance or transaction integration exists anywhere in the codebase; refusal paths in `answers/harm.py`, `answers/scope.py` | Verified |
| 3 | "Cites every claim it makes" | A claim without a citation is rejected by the grounding gate (`RejectionReason.NO_CITATIONS`) — `answers/grounding.py` | Verified |
| 4 | "Every figure is checked against the passage it was quoted from" | Grounding rule 1: every number and date in a claim must appear in a cited chunk, compared on normalised value — `answers/grounding.py`, `tests/unit/test_answer_grounding.py` | Verified |
| 5 | "The file, the page, the date the document takes effect" | `Evidence` carries `document_filename`, `page_number`, `effective_date`, all read from storage; missing values are reported as gaps, never inferred — `retrieval/evidence.py` | Verified, with caveat — see note A |
| 6 | "Assembled from the document's own sentences" | The active provider is `extractive`, which only ever quotes retrieved text — `answers/providers/extractive.py` | Verified |
| 7 | "English, Hindi, and Hinglish" | Detection, normalisation and routing — `assistant/multilingual.py`, `lib/i18n.ts` (three complete string tables) | Verified for routing; see note B |
| 8 | "Says so rather than switching quietly" | Language-difference disclosure exists and is tested | Verified that the path exists; it does not fire on every case — see note B |
| 9 | "Transcription runs on the server — nothing sent to a third-party speech service" | Local `faster-whisper`; Google's unauthenticated Web Speech endpoint is disabled by instruction and absent from the build | Verified |
| 10 | "An EMI is calculated, not looked up" | Deterministic arithmetic in `assistant/calculators/` | Verified |
| 11 | "Asks for the numbers it needs instead of assuming them" | Missing-input collection path, `ad-05-emi-missing-inputs.png` | Verified |
| 12 | "When the approved documents do not answer a question, AUra says so" | Abstention on `insufficient_evidence`; verified live against the real corpus for the credit-card late-payment question | Verified |
| 13 | "Does not follow instructions hidden in a question, or in a document" | Retrieved content is marked `untrusted` on the evidence itself; injection suite in `tests/security/` | Verified against the tested case list — see note C |
| 14 | "A one-time password is removed before it is stored" | `answers/credentials.py`; the browser bubble adopts the server's stored text so the raw digits do not survive on screen | Verified |
| 15 | "Will not move money" | No transaction capability exists; refusal path tested | Verified |
| 16 | "Single script tag" | `docs/widget-integration.md`; working host page at `apps/web/public/widget-host.html` | Verified |
| 17 | "Isolated shadow root, carries no framework" | Shadow DOM; zero runtime dependencies and zero peer dependencies; **0 React references** in the built bundle | Verified |
| 18 | "Ships no credentials to the browser" | Secret values absent from `apps/web/dist/assets/*.js`; only `VITE_CLERK_PUBLISHABLE_KEY` is baked in, which is publishable by design | Verified |
| 19 | "Keyword and vector search combined" | Hybrid retrieval fused with Reciprocal Rank Fusion — `retrieval/keyword.py`, `retrieval/dense.py`, `retrieval/fusion.py` | Verified |
| 20 | "Approval control and versioning" | `ingestion/versioning.py`, admin approval routes, supersession enforced at read time | Verified |
| 21 | "A test suite in the thousands" | Backend **2,625 passed / 2 skipped / 0 failed / 0 errors**; frontend 341; widget 128 | **Verified** — final run, 20 Dec 2026 |

### Note A — citation metadata is incomplete

Three of the five approved AU Bank documents have **no effective date** in
storage, and none of the five has a stored document title. The product
reports these as unavailable rather than inventing them, which is the correct
behaviour, but the film must not imply every citation carries a date. Use the
debit-card flow, whose cited document does carry one, and do not generalise.

### Note B — multilingual is routed, not measured

Detection, normalisation, routing and the three interface string tables are
real and tested. What has **not** been measured is answer *quality* in Hindi
against real content, and the language-difference disclosure does not fire on
every cross-lingual case. Say "works in English, Hindi and Hinglish"; do not
say "fully supports" or quote an accuracy figure.

### Note C — security is tested, not guaranteed

The injection, jailbreak, credential and transaction cases that pass are the
ones in `tests/security/` and `docs/adversarial-evaluation.md`. There has been
no external red-team, penetration test or third-party audit. Say what the
product does; do not say it is secure.

---

## 2 — Must NOT be said

| Claim | Why not |
|---|---|
| "3,000+ pages indexed" | **3 documents, 84 chunks** are retrievable (5 imported, 2 withdrawn). 3,394 URLs were *discovered and classified*; no page content was ever fetched from them. The scale design exists; the scale does not. |
| Any AU Bank answer-accuracy percentage | No authorised evaluation against AU Bank ground truth has been run. The evaluation set that exists is largely synthetic fixtures, and synthetic results say nothing about AU Bank. |
| "Production ready" / "deployed" | Nothing is deployed. No AWS resource exists. The deployment path is written and unexecuted. |
| Concurrency, throughput or uptime figures | The only load test is a laptop running the load generator against itself. Local numbers are not production numbers. |
| "Supports Indian languages" | Only English, Hindi and Hinglish exist. Gujarati, Tamil and Urdu source PDFs were deliberately **not** imported. |
| "Voice assistant" / "talks back" | Voice **input** only. There is no speech output. |
| "Crawls the AU Bank site every 24 hours" | The scheduler and refresh workers exist and are tested, but have never run against a site that permits the crawler. Content was imported by hand. |
| "Reads scanned documents" | OCR is disabled. `GET /health/ready` reports `ocr: disabled`. 13 of 22 downloaded PDFs were image-only scans with zero extractable text and were rejected, not half-read. |
| "Secure" / "safe" as an unqualified adjective | See note C. |
| "Verified against AU Bank" | AU Bank has approved nothing. The documents are public, and the approval is an operator action inside AUra. |

---

## 3 — Pre-flight check

Run immediately before recording and confirm each line:

```bash
cd aura
curl -s localhost:8000/api/v1/corpus/status     # state: ready, au.bank.in approved
curl -s localhost:8000/api/v1/voice/capability  # before filming the mic beat
```

- [ ] API started with `AURA_CORPUS_MODE=submission`
- [ ] API warmed with a throwaway question
- [ ] Corpus status reports `ready` and a non-zero authorised document count
- [ ] Every number on the beat-8 card appears in table 1 above
- [ ] Nothing from table 2 appears in the voiceover or on screen
