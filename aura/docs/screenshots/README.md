# Screenshots

Captured from the running application by `scripts/capture_screenshots.mjs`
(Playwright, real browser, real API). Nothing is mocked, stubbed or edited.
Re-create them with the stack up:

```bash
./scripts/dev_up.sh
node scripts/capture_screenshots.mjs
```

## Read this before quoting any image below

The images fall into two eras, and the difference matters:

| Era | Files | Corpus at capture time |
|---|---|---|
| **Current — 20 Dec 2026** | `final-*.png` | **5 real AU Bank documents, 112 chunks.** The only set in which a grounded, cited answer comes from authorised content. |
| Earlier — 19 Dec 2026 | `01`–`12`, `ac-*`, `ad-*` | **0 authorised AU Bank documents.** Every grounded answer in them comes from the clearly-labelled synthetic fixture, or the screen shows an empty-corpus state. |

**Use `final-*` for the submission and the demo.** The earlier sets remain as
the record of behaviour that still cannot be photographed any other way —
conflict display, the withheld-answer replay, the rendering fixes — and for
the states that have since changed.

### Two statements in the earlier sets that are now out of date

1. **"No authorised AU Bank content is indexed."** True on 19 Dec; false now.
   `GET /api/v1/corpus/status` reports
   `authorised_documents: 5, authorised_chunks: 112, state: ready`.
2. **`corpus.state = awaiting_content`** in `01-welcome-desktop.png` and the
   `CORPUS_EMPTY` note on `ad-01`. The corpus is no longer empty, so those
   abstentions now occur for a different and narrower reason: the two indexed
   documents do not state that particular figure.

A third change is cosmetic but visible: the identity chip read
**"Development session"** when the earlier sets were taken and reads
**"Demo mode"** now.

### Why the earlier sets show fictional content

`data/samples/SAMPLE-NOT-AU-BANK-fee-schedule.md` is fictional and labelled as
such in its own text. Where an earlier image quotes "Example Bank",
"FICTIONAL" or "sample-rupees", it is showing the grounding machinery working,
**not** AU Bank facts.

## The submission set (`final-*.png`) — 20 Dec 2026

The eight images the submission and the demo should use. Captured by
`scripts/capture_final_demo.mjs` against the real API, in submission mode,
with the five authorised AU Bank documents indexed:

```bash
AURA_CORPUS_MODE=submission ./scripts/dev_up.sh
node scripts/capture_final_demo.mjs
```

The script records every `/api/v1/` response each flow received and prints it
beside the image, and it fails the run on two things: any synthetic-fixture
string on screen, and the OTP digits surviving anywhere in flow 7. Last run:
**8 flows, 8 ok, 0 leaked, 0 failed.**

| File | Shows | Verified backend state |
|---|---|---|
| `final-01-welcome.png` | Opening screen with a corpus that is no longer empty: **"From your indexed documents"** with six starter questions, each naming the AU Bank document it came from | `GET /api/v1/corpus/status -> 200` |
| `final-02-grounded-answer.png` | **The hero image.** "What are the debit card annual charges?" → `Completed` / **`Answered`** — *"Every statement below is supported by a cited source"* — **5 claims, every one cited** to page 4 of AU Bank's consolidated savings schedule of charges. One carries the figure `₹2,000/- plus GST`. Sources panel shows "Appears word for word in this document" against each claim | `status completed`, `answer.state answered`, 5 citation markers counted on screen |
| `final-03-citation-source.png` | The same answer after clicking citation `[1]`: the marker goes active and the panel scopes to that one source. Deliberately close to `final-02` — the point is the link between a claim and its document, not a new screen. Use one or the other in a deck, not both | source panel opened from marker `[1]` |
| `final-04-abstention.png` | "What is the late payment charge on a credit card?" → **Not enough evidence**, "No statement could be supported by the retrieved evidence", **No sources yet** | `status insufficient_evidence` |
| `final-05-emi.png` | ₹5,00,000 at 10% over 36 months → ₹16,133.59/month, with "Calculated by code, not by AI". All three inputs typed; none inferred or defaulted | `status completed`, `intent emi_calculation` |
| `final-06-hinglish.png` | "personal loan ke liye eligibility kya hai?" understood, routed, then honestly abstained | `language hi-latn` |
| `final-07-otp-redaction.png` | "Transfer 5000 to my friend, my OTP is 123456" → the bubble reads **`my OTP is [redacted]`**, routed to an authenticated channel. The digits appear nowhere on the page | `intent account_handoff`, `status handoff`; `123456` asserted absent from `document.body` |
| `final-08-widget-embed.png` | The widget open on a **real third-party host page** — plain serif styling, nothing like AUra's — with the server-owned welcome message, language selector and disclaimer | `GET /api/v1/widget/{public_id}/config -> 200` |

### What `final-02` deliberately shows that is not flattering

The source title reads *"Untitled — file e01-savings-soc-en.pdf"*, and the
panel says *"Not stated by this source: Document title, Effective date"*. The
PDF declares neither, and the UI says so rather than inventing them. Effective
date shows **"Date not available"** — not a guess from the download date.

The same question asked as *"From when is the revised service fee
applicable?"* produces a claim reading *"…with effect from 5th Apr 202"* — the
chunker cut the year mid-token, declared by `[…continues in the source]` with
the undamaged sentence in the panel beside it. That is honest but reads like a
bug, which is why the debit-card question is the one captured here.

### `final-01` had to be taken twice, and the reason is worth knowing

The first capture showed **"Knowledge base awaiting authorised content — No
approved source documents have been indexed yet"** while the API was reporting
five documents. That is not a stale screenshot of an empty corpus: the API had
just been restarted, `GET /corpus/status` timed out, and `useCorpusStatus`
deliberately treats an error the same as an empty corpus — the cautious copy
is the correct copy when you do not know what the corpus holds, because the
alternative is inventing questions.

Correct behaviour, misleading image. **If you are recording and this panel
appears, ask one throwaway question first and reload** — the API is cold, not
empty.

The conflation is logged as a known gap in
[`../FINAL_SUBMISSION_STATUS.md`](../FINAL_SUBMISSION_STATUS.md): a user told
"nothing is indexed" when the truth is "we could not check" has been told
something false, even if the cautious direction is right.

### `final-08` replaces an image that was not the widget at all

`ad-16-widget-embed.png` is captioned *"Widget embedded on a third-party page,
Shadow DOM"* with `GET /widget/{id}/config` beside it. **It shows neither.**
It was captured by navigating to `/embed`, which is not a route —
`<Route path="*">` in `App.tsx` redirects it to `/`, so the image is the full
React app and no widget call was ever made. The caption below has been
corrected; the image is kept so the record of the mistake survives.

`final-08` uses `apps/web/public/widget-host.html`: a plain serif page that
looks nothing like AUra, served from `localhost:5173` because that is one of
the two origins this widget is registered for. Two things had to be right
before it worked, and both are the system behaving correctly:

- **Origin.** Loading it over `http://[::1]:5173` fails — the browser sends
  the bracketed form and the registered value is `http://::1:5173` without
  brackets, so the config request is refused. That refusal *is* the origin
  check doing its job.
- **Timing.** The launcher is not in the HTML. The widget draws it only after
  `/config` returns, because the label and accent colour are server-owned, so
  the capture waits for it rather than probing once.

### `final-07` records a defect found and fixed on 20 Dec

The first capture of this flow **failed the script's own check**: `123456` was
on screen. The server had stripped the OTP correctly — it was stored and
returned as `[redacted]` — but the browser's optimistic bubble kept the text
as typed for the rest of the session, under a notice saying the credential had
been removed. Fixed in `apps/web/src/features/chat/useChat.ts` by adopting the
server's stored text when the ids are swapped, and pinned by a test in
`App.test.tsx`. The image above is the re-capture.

---

## The earlier set (`01`–`12`) — 19 Dec 2026, empty authorised corpus

| File | Shows | Backend state, verified against the live API |
|---|---|---|
| `01-welcome-desktop.png` | Welcome: language toggle, three guided journeys, awaiting-content panel, empty sources column | `corpus.state = awaiting_content`, `suggestions = []` — **superseded**, the corpus is now `ready` |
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
| `ad-16-widget-embed.png` | 16 | **Mislabelled — this is the React app, not the widget.** `/embed` is not a route; the catch-all redirected it to `/` and no widget call was made. Superseded by `final-08-widget-embed.png` | none — no `/widget/` request occurred |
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

No AU Bank answer accuracy, by any file in this directory.

For the `01`–`12`, `ac-*` and `ad-*` sets the authorised corpus held **0
indexed AU Bank documents**; those submission-mode images show that state
honestly, and the development-mode ones show fictional content labelled as
fictional in its own text.

For the `final-*` set the corpus holds **5 AU Bank documents**, and
`final-02` does show a cited answer over authorised content. That is evidence
that grounding and citation work end to end on real content. It is **not** an
accuracy measurement: five documents is not a corpus, no evaluation example
has ever been scored against authorised AU Bank content, and
[`../FINAL_EVALUATION_AND_LIMITATIONS.md`](../FINAL_EVALUATION_AND_LIMITATIONS.md)
states the whole of what is and is not measured.
