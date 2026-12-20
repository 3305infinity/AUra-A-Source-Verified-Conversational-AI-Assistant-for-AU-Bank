# Demo video voiceover — 2 minutes 45 seconds

Spoken over the screen recording described in
[`FINAL_DEMO_RUNSHEET.md`](FINAL_DEMO_RUNSHEET.md). The screen shows the
product doing the thing; the voice explains it. **Do not add captions, title
cards, arrows or promotional text to the video** — anything on screen should be
something a real user would see.

Read at a normal pace, not fast. Pause where marked; the silences are where the
screen does the work.

---

## 0:00 – 0:22 · The problem

> AU Bank publishes thousands of pages — product terms, fee schedules, rate
> tables, FAQs. A customer with a single question has to find the right page,
> then the right table, then work out whether that row applies to them.
>
> The obvious fix is a chatbot. The obvious chatbot is dangerous: ask a
> language model for a fee and it will give you one, confidently, whether or
> not the bank ever published it. In banking, a wrong number isn't a bad
> experience — the customer acts on it.

*[Screen: the AUra welcome screen, idle.]*

---

## 0:22 – 0:40 · What AUra is

> This is AUra. It answers only from documents an administrator has approved,
> it cites the source of every sentence it says, and when the approved
> documents don't contain the answer, it says so.

*[Screen: begin typing the first question.]*

---

## 0:40 – 1:08 · A real answer, and where it came from

> Here's a real one: what are the debit card annual charges?
>
> *[pause while the answer renders]*
>
> Every line here is a quotation. The default engine doesn't write prose at
> all — it selects sentences from indexed documents and shows them, so it has
> no way to invent a figure. Each claim carries a citation, and the panel on
> the right is the document they came from — AU Bank's consolidated schedule
> of charges, page four, with "appears word for word in this document" beside
> every claim.
>
> Behind that, the question went through hybrid retrieval — keyword search and
> vector search, fused — and then through verification. A claim is only shown
> if its text is actually present in the chunk it cites, and if every number
> and date in it appears there too. Anything that fails is dropped, not
> softened.

*[Screen: click a citation marker; the source opens.]*

---

## 1:08 – 1:35 · The refusal

> Now the harder case. Late payment charge on a credit card.
>
> *[pause]*
>
> Nothing. And that's correct. We have five of AU Bank's documents indexed,
> and none of them states that charge — so AUra says no statement could be
> supported, and stops. No sources, because nothing it found supports an
> answer.
>
> This is the behaviour the whole project is built around. It is also the part
> that took the most work: an earlier build answered this question by quoting
> the page's navigation menu, because a menu shares words like "card" and
> "payment" with almost any banking question. We found the cause and fixed it,
> rather than quietly raising a threshold until the screen looked better.

*[Screen: the abstention — "Not enough evidence", and an empty sources panel.]*

---

## 1:35 – 1:55 · Calculation, language, voice

> Some questions don't need documents at all. An EMI is arithmetic, so AUra
> computes it exactly, in code, and never assumes an interest rate it hasn't
> read — the rate is always something you give it.
>
> Questions can be asked in Hindi or Hinglish. Here it understands the
> Hinglish, routes it to the eligibility workflow, and then abstains, because
> the eligibility document isn't in the corpus either. You can also speak a
> question: it's transcribed on this machine, by a local model, and the text
> lands in the box for you to check before anything is sent.

*[Screen: EMI result, then the Hinglish question, then the microphone.]*

---

## 1:55 – 2:20 · Safety

> Banking brings its own risks. Instructions hidden inside a retrieved page are
> treated as data, never as commands. A request for the system's own
> configuration gets nothing.
>
> And if a message contains a credential — here, an OTP — AUra doesn't answer
> it. The credential is stripped before the message is stored, before anything
> is logged, and out of the response body itself. The question is handed off to
> AU Bank's authenticated channels, because AUra is an information assistant
> and performs no transactions.

*[Screen: injection attempt, then the OTP handoff showing "[redacted]".]*

---

## 2:20 – 2:33 · Integration

> The same assistant drops into any AU Bank page with one script tag. It runs
> in a shadow DOM with no runtime dependencies, and its appearance, its
> allowed origins and its rate limits are owned by the server — the embedding
> page can't widen them.

*[Screen: the widget open on a host page.]*

---

## 2:33 – 2:45 · What we are not claiming

> One thing to be clear about. AU Bank's site returns a 403 to our crawler, so
> five documents is all we could collect by hand — and more than half of the
> bank's published charge sheets turn out to be scanned images with no text in
> them at all. Everything you've seen — ingestion, retrieval, grounding,
> citations, abstention, the safety controls — is built and tested, with over
> two thousand four hundred backend tests passing. But accuracy on AU Bank's
> own content is not something we can claim, and we don't. Give us the
> authorised documents and the same system answers from them.

*[Screen: the sources panel, or the corpus status response.]*

---

## Reading notes

- **Say "five of AU Bank's documents", never "a small corpus".** Specific
  numbers sound like confidence; vague ones sound like evasion.
- The 1:08 pause before "Nothing." is the most important silence in the video.
  Let the empty answer sit for a beat.
- Do not say "powered by AI", "revolutionary", "seamless", or any variant.
  Nothing in the script needs them.
- If a take produces a different on-screen result than the runsheet predicts,
  stop and re-check the corpus state. Do not narrate over a screen that
  disagrees with the voiceover.

## Demonstrated vs. not demonstrated

| Shown working in this video | Mentioned, not demonstrated | Deliberately absent |
|---|---|---|
| Grounded cited answer from real AU Bank pages | Crawler + 24-hour refresh (blocked by the 403) | Any hosted LLM — none is invoked |
| Abstention with evidence shown | Admin approval dashboard | Any AWS deployment — nothing is deployed |
| EMI calculation | Conflict display (needs two disagreeing sources) | Any synthetic document — excluded in submission mode |
| Hinglish understanding, voice input | Hindi *answer* quality — unmeasured | Any accuracy claim for AU Bank content |
| Credential redaction and handoff | | |
| Widget embed | | |
