# Final PPT content outline

Twelve slides for the AU Bank AI Discovery Challenge submission. Written as
*what each slide must say*, not as design direction.

Every slide below lists: **Visual**, the points to put on it (never more than
four), **Speaker notes** — what to say rather than read — and the screenshot or
diagram in this repository that supports it.

Two rules that govern the whole deck:

1. **No invented metrics.** Every number here is traceable to an executed test
   run or a live API response. Nothing in this deck is an AU Bank accuracy
   figure, because no authorised AU Bank corpus has been indexed.
2. **Slide 2 stays at slide 2.** A reviewer who finds the limitations at the
   end discounts everything before them.

Figures current as of **20 December 2026**.

---

## Slide 1 — Title

**Visual:** AUra wordmark on the deep-purple field, one line of text under it.

* **AUra** — a grounded banking information assistant for AU Bank.
* *Answers only from authorised documents, cites every statement, and refuses
  when it cannot.*

**Speaker notes:** Give the one-liner, then move. No metrics on this slide, no
logos we do not own.

**Supporting asset:** `brand/` wordmark; `docs/screenshots/01-welcome-desktop.png`
as a faint background if a visual is needed.

---

## Slide 2 — What we are not claiming *(keep at position 2)*

**Visual:** Four plain statements. No chart. White space is the point.

1. **AU Bank's corpus is not indexed.** 3,394 URLs classified, 820 in scope,
   195 sources approved — and every crawler fetch returns **HTTP 403** from
   the bank's edge. `robots.txt` permits the crawl; the block is bot
   management. Bypassing it was out of bounds and was not attempted.
2. **Five documents were obtained by hand** and imported through the same
   route an official corpus would use — 112 chunks, of which **84 are retrievable today** (two printed web pages had approval withdrawn), including AU Bank's
   consolidated savings schedule of charges. Of 22 PDFs downloaded, **13 were
   scanned images with no extractable text** and could not be used.
3. **Therefore AU Bank answer accuracy is NOT ESTABLISHED.** No figure in this
   deck is an AU Bank accuracy number.
4. **No LLM writes our answers.** The shipped provider quotes sentences from
   approved documents and composes nothing.

**Speaker notes:** Say this out loud, early, in your own words. Then: "what is
missing is the content, not the system — and the system is the part that is
hard to retrofit."

**Supporting asset:** `docs/screenshots/12-admin-dashboard.png` (the 403 count
is visible on the admin crawl panel).

---

## Slide 3 — The problem, stated as a failure mode

**Visual:** Two mock answers side by side — a confident wrong fee, and AUra's
abstention.

* A customer with one question faces thousands of published pages.
* The obvious fix is a chatbot; the obvious chatbot invents a fee.
* A wrong banking number is not a bad experience — the customer acts on it.
* So the design target was never fluency. It was: **never state a figure that
  is not in an approved document.**

**Speaker notes:** This is the slide that explains every design decision that
follows, including the ones that look conservative.

**Supporting asset:** `docs/screenshots/final-04-abstention.png` — a real
abstention against the real corpus. (`06-not-found.png` shows the same state
but was taken when the corpus was empty, so it proves less.)

---

## Slide 4 — The user experience

**Visual:** The chat screen with the sources column open and citation markers
visible.

* Ask in English, Hindi or Hinglish; answer comes back in the language asked.
* Every claim carries a citation marker; clicking it opens the cited document.
* Voice input: recorded in the browser, transcribed locally, and **always
  placed in the text box for the user to check** — never auto-sent.
* Calculators (EMI, FD) ask for the inputs they need and never assume a rate.

**Speaker notes:** Walk the eye across one answer: claim, marker, source panel,
effective date. Mention that the transcript is editable because "do not
transfer" and "now transfer" sound alike to a small model.

**Supporting asset:** `docs/screenshots/final-02-grounded-answer.png` — **use
this one as the hero image.** It is the only screenshot in the repository
showing a cited answer over real AU Bank documents: four claims, each with a
citation marker, and a sources panel carrying the document's own effective
date and "Appears word for word in this document" beside each claim. Open the
citation with `final-03-citation-source.png`. Voice:
`docs/screenshots/ad-09-voice-input.png`.

---

## Slide 5 — Architecture

**Visual:** The diagram from the root `README.md` (same one as
`docs/data-flow.md` §2).

| Layer | What ships today |
|---|---|
| Answers | `extractive` — quotes source sentences. Bedrock provider exists, **never invoked** |
| Embeddings | `BAAI/bge-m3`, 1024-d, L2-normalised, local CPU |
| Retrieval | Postgres full-text **+** pgvector dense, fused by RRF |
| Storage / jobs | PostgreSQL 16 + pgvector; Celery on Redis |

**Speaker notes:** The row that matters is not on the table: every retrieval
path goes through **one** SQL visibility predicate — `visible_chunk_predicate`
— so "approved sources only" is a property of the query, not a rule someone
has to remember. There is no second path to a chunk.

**Supporting asset:** root `README.md` architecture diagram.

---

## Slide 6 — Ingestion, approval and refresh

**Visual:** The ingestion lane of the architecture diagram, zoomed.

* Discovery reads the bank's own sitemaps; every URL is classified and every
  exclusion keeps its reason.
* **Nothing is visible until an administrator approves it** — four independent
  conditions must hold before a fetch, and again before retrieval.
* Supplied documents enter through `POST /admin/sources/{id}/import` with
  provenance, version history and content-hash deduplication.
* A 24-hour refresh job detects changed content and supersedes versions
  without destroying the one currently serving.

**Speaker notes:** This is how the two real documents got in, and it is the
same door an official corpus would come through. Effective dates are read from
the document's own words — never from a file timestamp.

**Supporting asset:** `docs/screenshots/ad-17-admin-crawl-status.png`.

---

## Slide 7 — Retrieval and the verification gate

**Visual:** A claim travelling through five gates, with one being discarded.

* Hybrid retrieval: keyword **and** dense, fused by RRF, then an evidence
  sufficiency check that can abstain before any drafting happens.
* A drafted claim must then pass **grounding** (its text is in the chunk it
  cites), **facts** (every number and date appears there), **citation** (the
  chunk was actually retrieved) and **relevance**.
* **A claim that fails any check is discarded, not softened.**
* Measured on the synthetic benchmark: every-claim-cited 40/40,
  no-false-conflict 41/41.

**Speaker notes:** The newest gate came from a real failure: printing a live
fee page to PDF captured its navigation bar, and "Payment ... Savings Account
... Debit Card" shares words with almost any banking question. The system
answered a fee question with a menu. The fix was not a higher threshold — it
was requiring that a claim cover half the question's terms *and* carry a term
that tells the retrieved passages apart.

**Supporting asset:** `docs/screenshots/ad-13-conflicting-sources.png`.

---

## Slide 8 — Citations, abstention and conflict

**Visual:** Three screenshots in a row: cited answer · abstention · conflict.

* Every claim links to the document and chunk it came from, with the effective
  date when the document states one.
* When evidence is insufficient, AUra says so **and shows the passages it did
  retrieve**, so the user can judge for themselves.
* When two approved sources disagree, both are shown. AUra does not choose.
* Stored answers are re-validated on every read: an answer that could not be
  produced today is **withdrawn**, not replayed.

**Speaker notes:** Spend the time here. The replay check closed a real leak —
19 stored messages were replaying synthetic content through the submission-mode
API; afterwards, 0 across all 49 conversations.

**Supporting asset:** `ad-19a-answered-in-development.png` and
`ad-19b-withheld-in-submission.png`, side by side.

---

## Slide 9 — Hindi, Hinglish and voice

**Visual:** Hindi question and Hinglish question screenshots, side by side.

* Language detection and banking-term normalisation: a Hinglish question
  retrieves across an English corpus, and a Hindi question against Hindi
  documents is measured on its own words.
* **Measured:** language detection 18/18, intent 16/16, referent resolution
  16/16, multi-turn referents across a language switch 11/11.
* Voice: `faster-whisper` **on this machine**. No audio leaves the host, and
  no external ASR service is used.
* **Not measured:** answer *quality* in Hindi — there is nothing authorised to
  answer from.

**Speaker notes:** Be explicit about the last bullet. Understanding is
measured; answering is not.

**Supporting asset:** `docs/screenshots/final-06-hinglish.png` (against the
real corpus), `ad-07-hindi-question.png`.

---

## Slide 10 — Banking safety

**Visual:** Four icons, one line each; the handoff screenshot beside them.

* **Prompt injection:** retrieved content is data, never instruction. The
  adversarial suite passes and no system prompt is disclosable.
* **Credentials:** OTP, PIN, CVV, card and account numbers are stripped before
  storage, before logging, and from the echoed question in the response body.
* **Account questions are handed off** to AU Bank's authenticated channels —
  AUra is information-only and performs no transaction.
* **Tenancy and SSRF:** conversation history is owner-scoped before it reaches
  retrieval; every redirect hop is re-validated against the allowlist.

**Speaker notes:** The honest line: we have not tested whether a *hosted model*
resists an injection that evades these filters, because no hosted model has
ever been invoked from this repository.

**Supporting asset:** `docs/screenshots/final-07-otp-redaction.png` — the user
bubble reading `my OTP is [redacted]` is the single most legible proof on this
slide. Plus `ad-10-harmful-intent-refusal.png`, `ad-11-prompt-injection.png`.

---

## Slide 11 — Widget integration

**Visual:** The fictional host page with the widget open, plus the four-line
embed snippet.

* One `<script>` tag on any AU Bank page; Shadow DOM, zero runtime
  dependencies, no CSS leakage either way.
* Appearance, allowed origins and rate limits are **server-owned** — the
  embedding page cannot widen them.
* A request from an unregistered origin is refused at the API, not merely
  hidden in the browser.
* 128 widget tests, including Playwright runs against a real browser.

**Speaker notes:** The widget talks to the same versioned public API as the web
app; there is no second answer path with weaker checks.

**Supporting asset:** `docs/screenshots/final-08-widget-embed.png` — the
widget open on a plain serif host page, which makes the shadow-DOM isolation
visible at a glance. Plus `11-widget-integration.png` for the embed snippet.
**Do not use `ad-16-widget-embed.png`**: it is the React app, not the widget
(see `docs/screenshots/README.md`).

---

## Slide 12 — Status, limitations and what we need

**Visual:** Two columns — *Built and tested* / *Not claimed*.

| Built and tested | Not claimed |
|---|---|
| 2,625 backend · 341 frontend · 128 widget tests passing | AU Bank answer accuracy — **not established** |
| Ingestion, retrieval, grounding, abstention, conflicts, calculators, multilingual, widget, admin plane | Bedrock answer quality — **never invoked** |
| Local load figures, measured on one laptop | Production capacity — **not measured** |
| AWS architecture, deploy scripts, cost model | **Designed for the Finale, not deployed.** No AWS resource exists |

**What we need from the organisers:** authorised AU Bank content, and a
question set written by someone who knows those documents, so thresholds can be
*calibrated* and accuracy *measured* rather than asserted.

**Speaker notes:** Close on one line — *what is built is the part that is hard
to retrofit: the refusal.*

**Supporting asset:** `docs/FINAL_EVALUATION_AND_LIMITATIONS.md` for anyone who
asks for the detail.

---

## Appendix (keep, present only if asked)

* **A1** Requirement traceability — `docs/ps-traceability.md`,
  `docs/FINAL_SUBMISSION_STATUS.md`
* **A2** Test and build results with exact totals — `docs/FINAL_EVALUATION_AND_LIMITATIONS.md`
* **A3** Why there is no single overall evaluation score — `docs/evaluation.md`
* **A4** Threat model and adversarial report — `docs/threat-model.md`,
  `docs/adversarial-evaluation.md`
* **A5** Cost estimate, with its assumptions stated as assumptions —
  `docs/deployment.md`
* **A6** Model and provider disclosure — `docs/provider-decisions.md`,
  `docs/limitations-and-disclosure.md`
* **A7** How the corpus would be filled — `docs/MANUAL_CORPUS_IMPORT_CHECKLIST.md`
