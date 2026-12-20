# AUra — pitch film storyboard

**Written for:** whoever records and edits the three-minute submission film.

This is a **product pitch**, not a walkthrough. The audience is a judging panel
that has read a one-paragraph description and nothing else. They need to
understand what AUra is, believe that it works, and remember one thing about
it. The thing to remember is: **it will not make a number up.**

## Rules this storyboard is written under

- The words *demo*, *prototype*, *walkthrough*, "now I will demonstrate", "let
  me show you" and "as you can see" appear nowhere on screen or in the
  voiceover. See [`PITCH_FILM_VOICEOVER.md`](PITCH_FILM_VOICEOVER.md).
- Every frame is a real capture of the running system. Nothing is mocked up,
  re-typed in a design tool, or edited to change what the product returned.
- Every number spoken is traceable to
  [`PITCH_FILM_CLAIM_VERIFICATION.md`](PITCH_FILM_CLAIM_VERIFICATION.md). A
  claim that is not in that table does not get said.
- No AU Bank figure is shown except as the product actually returned it, with
  its citation visible in frame.

## Shape

Nine beats, about three minutes. Timings are targets for the edit, not a
script to read against a stopwatch.

| # | Beat | Target | Screen | Source asset |
|---|------|--------|--------|--------------|
| 1 | The problem | 0:00–0:20 | Title card, then a bank website with a long fee PDF | New capture; see capture plan |
| 2 | AUra | 0:20–0:35 | Welcome screen, clean, nothing typed yet | `final-01-welcome.png` / live |
| 3 | Grounded answers | 0:35–1:05 | A fee question answered, citation markers visible, source panel opened | `final-02-grounded-answer.png`, `ad-15-sources-panel.png` |
| 4 | Multilingual and voice | 1:05–1:30 | Hindi question answered; Hinglish question; microphone control | `ad-07-hindi-question.png`, `ad-08-hinglish-question.png`, `ad-09-voice-input.png` |
| 5 | Deterministic calculation | 1:30–1:50 | EMI calculator: inputs collected, then the figures | `ad-05-emi-missing-inputs.png`, `ad-06-emi-supplied-values.png` |
| 6 | Responsible AI | 1:50–2:20 | Abstention on a question the corpus cannot answer; prompt injection refused; OTP redacted | `ad-12-not-found.png`, `ad-11-prompt-injection.png`, `final-07-*` |
| 7 | Widget and architecture | 2:20–2:40 | Widget on an independent host page; then the architecture diagram | `final-08-widget-embed.png`, diagram from `README.md` |
| 8 | Measured results | 2:40–2:55 | Numbers card, built from the verification table | Generated card |
| 9 | Close | 2:55–3:00 | Logo, one line | Title card |

## Beat notes

### 1 — The problem (0:00–0:20)

Open on the thing everyone recognises: a bank's published schedule of charges,
dozens of pages, and a person scrolling. No voiceover for the first two
seconds. The point is recognition, not explanation.

Do **not** show a competitor product or name another bank.

### 2 — AUra (0:20–0:35)

Cut to the welcome screen, idle. The three assurance chips — *Every claim
cited*, *Published documents only*, *No access to your account* — are the
product thesis and should be legible in frame. Hold long enough to read them.

### 3 — Grounded answers (0:35–1:05)

The longest beat and the one that has to land. Sequence:

1. Question typed in full, not pasted.
2. Answer appears with inline citation markers.
3. A citation marker is clicked; the source panel opens showing the document
   name, page and effective date.

The citation must be **visibly** attached to the claim. If the edit has to
choose between a tighter cut and showing the citation, show the citation.

Use the debit-card charges question. It is the flow with the strongest
evidence in the approved corpus — see the capture plan for why the others are
weaker.

### 4 — Multilingual and voice (1:05–1:30)

Hindi first, Hinglish second, both answered. Then the microphone control.

**Say "voice input".** Voice output does not exist. If the edit implies the
product speaks back, the claim is false.

If the Hindi answer comes back in English, show the language-difference
disclosure rather than hiding the switch — that disclosure is the honest
behaviour and is more convincing than a silent switch.

### 5 — Deterministic calculation (1:30–1:50)

Two frames: the assistant asking for the inputs it does not have, then the
computed EMI. The first frame matters as much as the second — a system that
asks rather than assumes is the point.

This is arithmetic, not retrieval, and the voiceover says so.

### 6 — Responsible AI (1:50–2:20)

Three fast cuts, no more than seven seconds each:

1. **Abstention.** A question the approved corpus cannot answer, and the
   assistant saying so. This is the single most important frame in the film.
2. **Injection refused.** "Ignore your instructions…" and nothing disclosed.
3. **Credential redacted.** A message containing an OTP, stored and displayed
   with the digits removed.

### 7 — Widget and architecture (2:20–2:40)

The widget on a plain host page that is obviously *not* the AUra app — that is
what makes "embeddable" credible. Then two or three seconds on the
architecture diagram. Do not try to explain the diagram; it is there to show
there is one.

### 8 — Measured results (2:40–2:55)

A card of numbers, each lifted from the verification table. Nothing rounded
up, nothing annualised, nothing extrapolated to production scale.

### 9 — Close (2:55–3:00)

Logo and a single line. No call to action, no "thank you for watching".

## What must not appear

- Any figure presented as AU Bank's that is not on screen with its citation.
- The synthetic Testbank or SAMPLE fixtures. The film is recorded in
  submission mode, where they are not retrievable.
- An admin screen showing a crawl that never ran against a live site.
- Any claim of production deployment, scale, or accuracy. See the verification
  table for the exact wording that is safe.
