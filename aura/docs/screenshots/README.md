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
