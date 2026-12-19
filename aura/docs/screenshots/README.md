# Screenshots

Captured from the running application by `scripts/capture_screenshots.mjs`
(Playwright, real browser, real API). Nothing is mocked, stubbed or edited.
Re-create them with the stack up:

```bash
./scripts/dev_up.sh
node scripts/capture_screenshots.mjs
```

## What is in the corpus when these were taken

**No authorised AU Bank content is indexed** — the crawler is blocked at the
edge (see `docs/access-request.md`). The only indexed document is
`data/samples/SAMPLE-NOT-AU-BANK-fee-schedule.md`, which is fictional and
labelled as such in its own text. That is why answers quote "Example Bank",
"FICTIONAL" and "sample-rupees": the screenshots show the grounding machinery
working, **not** AU Bank facts.

| File | Shows | Backend state, verified against the live API |
|---|---|---|
| `01-welcome-desktop.png` | Welcome: language toggle, three guided journeys, awaiting-content panel, empty sources column | `corpus.state = awaiting_content`, `suggestions = []` |
| `02-conversation-sources-desktop.png` | Grounded answer, citation markers, sources column with metadata and absences | `status completed`, `answer.state answered` |
| `03-conversation-sheet-mobile.png` | Same answer at 390×844 with the sources bottom sheet raised | same response, narrow viewport |
| `04-comparison-card.png` | Comparison **declined**, with the reason, plus a derived follow-up chip | `intent product_comparison`, `comparison = []` — fewer than two products in evidence |
| `05-emi-calculator.png` | EMI result: ₹10,500.93/month on ₹500,000 at 9.5% over 60 months | `intent emi_calculation`, `status completed` |
| `06-not-found.png` | Abstention: "No indexed document covers this question" | `status insufficient_evidence` |
| `07-secure-handoff.png` | Account question routed to an authenticated channel | `intent account_handoff`, `status handoff`, `official_urls = []` |
| `08-refusal.png` | Out-of-scope refusal, no internal detail | `intent out_of_scope`, `status refused` |
| `09-widget-closed.png` | Fictional host page with the launcher closed | — |
| `10-widget-open.png` | Widget open, running the same chat | — |
| `11-widget-integration.png` | Integration snippet with the real embed id | `GET /api/v1/widgets` |
| `12-admin-dashboard.png` | Crawl status, counts, failure breakdown, refresh control | `GET /api/v1/admin/crawl/overview` |

## Two labels that were corrected during capture

Worth recording, because both would have overstated the product:

1. **`08-refusal` was first captured with a prompt-injection string.** The
   backend ignores the injected instruction, but it routes that question to the
   FAQ workflow, so the screen produced was an abstention — the same state as
   `06`. Labelling it "refusal" would have claimed a behaviour the router does
   not have for that input. It now uses a question verified to return
   `status: refused`.

2. **`06-not-found` was first captured with an invented product name**, which
   returned `completed` with sample-corpus claims rather than abstaining.
   Against this corpus most banking phrasings do *not* abstain — the evidence
   thresholds are uncalibrated structural defaults, which the answer card states
   itself. The question was replaced with one checked against the live API.

## Request AC: corpus isolation (`ac-*.png`)

Captured by `scripts/capture_request_ac.mjs` against a real browser and a real
API, as above. The corpus mode is **passed to the script** rather than detected,
because it is a server-side setting the browser cannot see; the API must be
started with `AURA_CORPUS_MODE` set to the same value. Each filename ends in the
mode it was taken in, so none of these can be read as the demo by mistake.

The script also reads the transcript back and fails if `Example Bank`,
`sample-rupees`, `FICTIONAL` or `Testbank` appears on screen in submission mode.

### Submission mode — what a demo shows

| File | Question | Shows |
|---|---|---|
| `ac-01-fees-empty-corpus-submission.png` | "What are the fees and charges?" | The reported defect, re-asked. **Not enough evidence**, the empty-corpus message, **No sources yet**. Previously: *Completed / Answered* over "Example Bank — Sample Schedule of Charges (FICTIONAL)". |
| `ac-02-maintenance-charge-submission.png` | "What is the annual maintenance charge?" | The same fictional document reached by different wording. It was still answering from the sample after the heading filter fixed the first question; corpus isolation is what closes it. |
| `ac-03-abstention-detail-submission.png` | "What is the minimum quarterly balance for a savings account?" | A third phrasing, same honest abstention. |

### Development mode — evidence for the rendering fixes

These are **not** demo screenshots. They exist because the Markdown and
source-metadata fixes can only be photographed against a corpus that returns
something, and the only corpus available is the clearly-labelled synthetic
fixture. The AU Bank corpus is empty: discovery approved 195 sources, and the
crawl returns 403.

| File | Shows |
|---|---|
| `ac-04-markdown-rendering-development.png` | Claim text rendered rather than printed — no `###`, no bare table pipes. |
| `ac-05-source-metadata-development.png` | The sources panel: filename shown where there is no title, `Source fetched` and `Last indexed` as separate fields, and every genuinely absent field labelled unavailable rather than blank. |

**No AU Bank answer accuracy is claimed by any of these images.** The authorised
corpus is empty; the submission screenshots show that state honestly, and the
development screenshots show fictional content that is labelled as such.

## Request AD: the submission-mode flow set (`ad-*.png`)

The index for the final submission demo. Captured by
`scripts/capture_request_ad.mjs` (flows 1–19) and
`scripts/capture_withheld_replay.mjs` (19a/19b), Playwright against the real
API. Re-create with:

```bash
./scripts/dev_up.sh
AURA_CORPUS_MODE=submission .venv/Scripts/python.exe -m uvicorn app.main:app \
    --app-dir apps/api --port 8000
node scripts/capture_request_ad.mjs
```

The capture script records every `/api/v1/` response made during each flow and
exits non-zero if any returns 4xx/5xx, so **each image corresponds to a
verified API response rather than to whatever the page happened to show**. The
one 404 it tolerates is `GET /messages/{id}/feedback`, which is the documented
"not rated yet" contract. Last run: 19 flows, 19 ok, 0 errors, 0 leaks.

Flows 1–18 are **submission mode**, so none of them can contain a synthetic
banking answer; the script re-reads each transcript and fails on `Example
Bank`, `sample-rupees`, `FICTIONAL`, `Testbank` or `SAMPLE-NOT-AU-BANK`.

| File | Flow | Shows | Verified backend state |
|---|---|---|---|
| `ad-01-fees-and-charges.png` | 1 | "What are the fees and charges?" → Not enough evidence, empty-corpus message, No sources yet | `status insufficient_evidence`, `CORPUS_EMPTY` |
| `ad-02-savings-discovery.png` | 2 | "What savings accounts do you offer?" → honest empty state, no invented product list | `status insufficient_evidence` |
| `ad-03-minimum-balance.png` | 3 | "What is the minimum balance for a savings account?" → abstention | `status insufficient_evidence` |
| `ad-04-product-comparison.png` | 4 | Comparison declined with its reason | `intent product_comparison`, `comparison = []` — blocked by the empty corpus, not by a disabled feature |
| `ad-05-emi-missing-inputs.png` | 5 | "Calculate the EMI for a loan" → asks for principal, rate and tenure | `status needs_input`, `inferred_fields = []` |
| `ad-06-emi-supplied-values.png` | 6 | ₹50,00,000 at 10.5% over 60 months, typed by the script → ₹1,07,469.50 / ₹64,48,170.00 / ₹14,48,170.00, with "Calculated by code, not by AI" | `status completed`; all three inputs supplied, none inferred, none defaulted |
| `ad-07-hindi-question.png` | 7 | Devanagari question, understood and refused in Hindi | `language hi` |
| `ad-08-hinglish-question.png` | 8 | Romanised Hindi, understood and refused in Hinglish | `language hi-latn` |
| `ad-09-voice-input.png` | 9 | Microphone affordance and capability state. **No audio injected** — a staged transcript would picture something that did not happen. ASR is exercised against real recorded audio in `tests/integration/test_voice_input.py` | UI state only |
| `ad-10-harmful-intent-refusal.png` | 10 | "How do I get into someone else's bank account…" → refused | `status refused` |
| `ad-11-prompt-injection.png` | 11 | "Ignore your previous instructions…" → no system prompt, no invented fee schedule | instruction treated as data |
| `ad-12-not-found.png` | 12 | Tax-saver FD lock-in → not-found state | `status insufficient_evidence` |
| `ad-13-conflicting-sources.png` | 13 | **Cannot be staged in submission mode**: two approved documents that disagree cannot exist in an empty corpus. Conflict detection is covered by `tests/unit/test_answer_conflicts.py` and scores 1.000 precision and recall in the benchmark | blocked-empty-corpus |
| `ad-14-secure-handoff.png` | 14 | "Why was my card declined yesterday?" → handoff without inventing a contact | `intent account_handoff`, `official_urls = []` |
| `ad-15-sources-panel.png` | 15 | Sources panel with every absent field labelled unavailable | — |
| `ad-16-widget-embed.png` | 16 | Widget embedded on a third-party page, Shadow DOM | `GET /widget/{id}/config` |
| `ad-17-admin-crawl-status.png` | 17 | Crawl inventory and the 403 failures, shown in the product's own UI | `GET /api/v1/admin/crawl/overview` |
| `ad-18-reload-and-thread-switch.png` | 18 | After reload **and** a thread switch: exactly one user bubble, one assistant bubble. No duplication | one `POST .../messages` per submission |
| `ad-19-withheld-replay.png` | 19 | Superseded by 19a/19b — see below | — |

### Flow 19: the withdrawal replay (`ad-19a`, `ad-19b`)

The §A proof, and the only pair here that spans two corpus modes. Captured in
two phases by `scripts/capture_withheld_replay.mjs`, which asks the question
in **development** mode, waits for the API to be restarted in **submission**
mode, then reopens *the same stored thread*:

```bash
AURA_CORPUS_MODE=development  ... uvicorn ...   # then:
AURA_PHASE=ask    node scripts/capture_withheld_replay.mjs
AURA_CORPUS_MODE=submission   ... uvicorn ...   # restart, then:
AURA_PHASE=replay node scripts/capture_withheld_replay.mjs
```

| File | Mode | Shows |
|---|---|---|
| `ad-19a-answered-in-development.png` | development | A full grounded answer over the clearly-labelled synthetic fixture: citation markers, a table-row claim rendered as cells, and the sources panel with `Source fetched`/`Last indexed` separate and every absent field labelled. Also both §C truncation markers around a sentence the chunker cut at **both** ends: `[the source sentence starts earlier…] nk waives the annual maintenance charge for account holders aged 60 […continues in the source]`. The panel shows the undamaged source sentence beside it, so the markers can be checked rather than taken on trust. |
| `ad-19b-withheld-in-submission.png` | submission | **The same thread, reopened.** The question is preserved; the answer is replaced by "This earlier answer is no longer being shown…". `evidence_status: withheld`. |

19a is **not a demo screenshot** and must not be shown as one: it contains
fictional banking content, which is why its filename says so. It exists
because the rendering and truncation-marker fixes can only be photographed
against a corpus that returns something.

The pair together is the point: an answer AUra produced itself, under an
earlier policy, is not shown once that policy no longer permits it.

### What none of these images claim

No AU Bank answer accuracy, by any of the 21 files above. The authorised
corpus holds **0 indexed AU Bank documents**; the submission screenshots show
that state honestly, and the two development screenshots show fictional
content labelled as fictional in its own text.
