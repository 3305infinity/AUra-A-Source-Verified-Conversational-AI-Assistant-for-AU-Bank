# Hindi, Hinglish and voice input

How AUra handles a question that is not written in English, and how a question
can be spoken instead of typed.

The short version: **questions are normalised, not translated**, and **a
transcript is never submitted without the user reading it first**. Everything
below is the reasoning behind those two sentences and the measured
consequences of them.

---

## 1. What is actually supported

| | Reading the question | Answering in it | Voice input |
|---|---|---|---|
| **English** | yes | yes | yes |
| **Hindi (Devanagari)** | yes | partly — see §4 | accuracy unmeasured, §6 |
| **Hinglish (Hindi in Latin script)** | yes | partly — see §4 | accuracy unmeasured, §6 |
| anything else | no | no | no |

"Hinglish" here means Hindi written in Roman letters, usually mixed with
English nouns: *"Savings account ka minimum balance kitna hai?"* It is not a
dialect with a standard spelling, which is most of what makes it hard.

Nothing else is supported. There is no Marathi, Gujarati, Bengali, Tamil or
Telugu handling, and a question in one of those scripts will be detected as
English, searched as written and will almost certainly abstain. That is a
limitation, not a silent failure mode — it abstains rather than inventing.

---

## 2. Detecting the language

`app/services/answers/language.py`, `detect_language()`.

Two rules, in order:

1. **Any Devanagari character means Hindi.** A question mixing scripts —
   *"FD ki ब्याज दर kitni hai?"* — is still being asked in Hindi, and answering
   in Hindi is the right response.
2. Otherwise, count Romanised Hindi function words. **Two markers, or one in a
   question of six words or fewer**, means Hinglish.

The marker list is deliberately restricted to words with no English reading.
`kya`, `kitna`, `hai`, `banegi`, `saal`, `chahiye` are safe. `me`, `to` and
`par` would be constant false positives in English text, so they are absent —
as are `lakh` and `crore`, which Indian English uses freely.

A user who picks a language in the UI **overrides detection entirely**. Someone
who selected Hindi means it, even for a question that happens to look English.

> **Measured:** 18/18 on the evaluation set, 3/3 English, 6/6 Devanagari, 9/9
> Hinglish. See §7.

---

## 3. Normalisation — and why it is not translation

`app/services/assistant/multilingual.py`, `normalise_query()`.

The corpus is English. The questions often are not. Something has to bridge
that, and there are two ways to do it:

**Translate the question into English and search with the translation.** This
is the obvious approach and it is the wrong one here. It throws away the user's
words at the first step, so everything downstream — scope classification,
language detection, the stored message, the audit trail — sees a sentence the
user never wrote. When the translation is wrong, and it will sometimes be
wrong, there is no record of what was actually asked. It also means sending
every banking question to a translation service, which is a data-sharing
decision nobody authorised.

**Append canonical English terms to the question and search with both.** This
is what AUra does.

```
input       बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?
normalised  बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए? savings account minimum balance
mappings    बचत खाते → savings account   (devanagari)
            न्यूनतम बैलेंस → minimum balance (devanagari)
```

The original is untouched. The appended terms come from a fixed table of about
thirty banking terms (`BANKING_LEXICON`) plus the product table in
`assistant/topics.py`. Nothing is sent anywhere; there is no model and no
network call in this path.

Properties that follow from the design, rather than from testing:

- **Auditable.** `NormalisedQuery.mappings` records every term that
  contributed and which script it came from. The log line
  `answer_query_normalised` names the English terms added — generic banking
  vocabulary, never user content.
- **Lossless.** `original` is what is stored, displayed, scope-checked and
  language-detected. Only retrieval and sentence selection see the augmented
  form.
- **Inert on English.** An English question produces no mappings and comes
  through byte-identical.

### Where normalisation runs, and where it does not

It is **applied in exactly one place**: `AnswerService.answer()`, immediately
before the retrieval call. That is one layer below both entry points, so the
conversational `/v1/conversations/…/messages` path and the direct `/v1/answers`
path both get it — the same rule as the credential check, which is placed
there for the same reason. A capability that exists on only one of two entry
points is not a capability.

Nothing above that line sees the augmented string:

| reads | which form |
|---|---|
| language detection | the user's words |
| scope classification (account-specific, out-of-domain) | the user's words |
| intent routing | the user's words |
| credential detection | the user's words |
| **retrieval** | **augmented** |
| **sentence selection in the extractive provider** | **augmented** |
| the stored message, and everything displayed | the user's words |

`AssistantService` *computes* a normalisation without applying it, purely so
the response can report `normalised_query` and `term_mappings` for audit. It
deliberately does not substitute the result into the question the graph runs
on: an appended "loan" or "minimum balance" is vocabulary the user never
typed, and a routing decision — including the account-specific refusal —
must not turn on it.

### Matching rule

One rule, in `topics.phrase_position()`, shared by the normaliser and by
product extraction:

- **Devanagari** — plain containment. Hindi postpositions attach to the noun
  (*बचत खाते में*), and Python's `\b` is defined against `\w`, which excludes
  Devanagari combining marks, so a word-boundary assertion cannot match a word
  ending in a matra at all.
- **Short Latin forms** — bounded by non-alphanumerics, with an optional
  plural. The table contains `rd`, `fd` and `f.d.` because that is how people
  write them. Plain containment finds `rd` inside the word **card**, which made
  every debit-card question also a recurring-deposit question. `\b` is not
  usable either: `f.d.` ends in a non-word character.
- **Multi-word Latin phrases** — containment, so *savings accounts* still
  matches *savings account*.

---

## 4. Answering in the user's language

Two different things get produced, and they are governed by different rules.

### Claims are quoted, never rewritten

Every claim in an answer is a sentence lifted verbatim from an approved
document, with a citation to the chunk it came from. **No figure, rate, fee,
date, eligibility rule or condition is ever reformatted, rounded, converted or
translated**, in any language, because nothing in the pipeline has the ability
to rewrite a claim. The configured provider (`extractive`) selects sentences;
it does not compose them.

### System-authored text is localised

Refusals, abstentions and limitations are written by AUra, not by a document,
so they are delivered in the question's language. They live in
`app/services/answers/messages.py` — one `MessageKey` per message, each with
hand-written English, Devanagari and Hinglish wordings. Nothing is machine
translated. English is the fallback for any gap, because a correct sentence in
the wrong language beats a key name.

Field names inside those messages stay English on purpose: `effective_date`
names a column a reader may go on to look up, and a translated column name is
a dead end.

### The honest gap: a Hindi question over an English corpus

With `answer_provider=extractive`, AUra **cannot translate**. A Devanagari
question over English documents comes back as English sentences. Rather than
ship that under a `language=hi` label, the answer carries an explicit
limitation saying so, in Hindi:

> प्राप्त दस्तावेज़ आपके प्रश्न की भाषा में नहीं हैं। वर्तमान उत्तर प्रदाता स्रोत पाठ का अनुवाद नहीं
> करता, उसे ज्यों का त्यों उद्धृत करता है…

A reader who asked in Hindi and received English otherwise has no way to tell
whether the system failed to translate or whether the document itself said
something they should re-read. Naming it converts a silent mismatch into a
stated limitation.

The detection is made from the claims themselves, not assumed from the
provider name, so a provider that genuinely does translate (Bedrock, when a
model is configured — it is not, see `docs/provider-decisions.md`) will not
attract the caveat.

### Grounding is not relaxed for non-English questions

Scope classification, the credential refusal, grounding verification, conflict
detection and the citation requirement all run identically regardless of
language. There is no code path where asking in Hindi skips a check. The
account-specific and out-of-domain refusals have Hindi and Hinglish detection
patterns of their own, so *"मेरे खाते में कितना बैलेंस है?"* and *"Kal mausam kaisa
rahega?"* are refused for the right reason rather than abstaining for the
wrong one.

---

## 5. Multi-turn conversations that change language

`app/services/assistant/history.py`.

A follow-up is rewritten into a standalone question before anything else
happens. Three rules make this work across a language change:

1. **Referents are canonical English labels, not raw text.** "Debit card",
   "डेबिट कार्ड" and "debit kard" all resolve to the label `debit card`, so both
   sides of the comparison are in the same vocabulary regardless of script.
2. **Only user turns are read.** An earlier *assistant* answer is never a
   source of referents and never evidence. A system that could cite its own
   previous answer would compound its own mistakes.
3. **Evidence is retrieved fresh every turn.** Nothing is carried forward
   except the resolved topic.

Elliptical openers are recognised in all three registers — `what about`,
`and the`, `aur`, `toh`, `और`, `तो` — because a follow-up in Hindi frequently
has no verb phrase of its own.

A question that names its own product keeps it. *"Aur credit card ki fees?"*
after a debit-card question resolves to `credit card`, not to both.

Worked example, the three turns exactly as the request posed them:

| # | question | language | resolved topic |
|---|---|---|---|
| 1 | What is the annual debit card fee? | en | debit card |
| 2 | Iska eligibility kya hai? | hi-latn | debit card |
| 3 | और first year free hai kya? | hi | debit card |

When a reference is detected but history offers nothing to fill it, the answer
says *"I could not tell what that refers to"* rather than abstaining as though
the corpus were thin.

> **Measured:** 11/11 turns across five conversations, including 6/6 turns that
> changed language from the turn before.

---

## 6. Voice input

### Provider

**`local_whisper` — faster-whisper running on this host.** No audio leaves the
machine. The model is whatever `AURA_ASR_LOCAL_MODEL` names; this development
environment runs `tiny`, which is the smallest and least accurate of them.

**No external speech service is called, ever.** Phase 0 found that the
`Cook_GPT` baseline shipped raw microphone audio to Google's free,
unauthenticated Web Speech endpoint — no DPA, no SLA, no data residency, for
audio in which a customer may well say an account number out loud. AUra will
not call any external ASR service until its terms, hosting region and approval
are verified in writing. There is no hosted ASR adapter in the codebase to
enable.

### What is sent where

| | |
|---|---|
| Audio leaves the browser | to AUra's own API, same origin |
| Audio leaves the host | **no** |
| Audio is stored | **no** — written to a temp file, deleted in a `finally` block |
| Transcript is stored | **no** — it exists only in the response body |
| Third-party service involved | **none** |

A transcript becomes stored data only if the user edits it, accepts it and
sends it as an ordinary message, at which point it is a message like any other.

### The rule that shapes the UI

**A transcript is never submitted automatically.** It lands in the composer
textarea for the user to read and correct, with a visible notice asking them to
check it. There is no code path from a finished recording to a sent question.

That is not caution for its own sake. `tiny` renders *"do not transfer"* and
*"now transfer"* identically often enough that auto-submission would eventually
ask the bank something the user did not say.

### States the interface handles

| state | what the user sees |
|---|---|
| no ASR provider configured | microphone **hidden** — not disabled |
| browser cannot record | microphone hidden |
| permission denied | message naming browser settings, not a retry button |
| recording | timer, stop button, discard button |
| transcribing | spinner, disabled |
| transcript ready | text in the textarea, caret at the end, review notice |
| upload too large / too long / wrong format | the server's own reason, localised |
| nothing audible | "nothing could be heard in that recording" |

Capability is fetched before the button is drawn, so an unconfigured
deployment never spends a permission prompt to discover that voice does not
work. Recording stops client-side at the server's duration limit, so a long
question is kept rather than rejected after upload.

The microphone is an ordinary `<button>` in the form's tab order — no key
handlers, no `tabIndex`. The discard control during recording is a second real
button for the same reason.

### Validation

Format is checked by **magic bytes, not by filename**: `.webm`, `.ogg`, `.oga`,
`.wav`, `.mp3`, `.m4a`, `.mp4`. Size is bounded on the read itself, so an
oversized body is refused before it is in memory (413). Duration is read from
the container header before decoding (400). A file with no audio track, or one
the decoder cannot open, is refused rather than passed to the model.

### Transcription quality

**Measured:** English only. `tiny` on CPU transcribes a short recorded English
question end to end. The same 8.6-second utterance, in the two containers a
browser actually produces:

```
english.wav        "The annual debit card fee is 199 rupees.
                    Senior citizens are exempt from this charge."
english_audio.webm "The annual debit card fee is $199.00.
                    Senior citizens are exempt from this charge."
```

`detected_language=en` for both, duration correct to the millisecond, provider
and model reported.

**Read the second line again.** The speaker said "199 rupees". The model wrote
"$199.00" — it changed the currency and invented a decimal, in a banking
question, from clean audio, in the language it handles best. Nothing
downstream can catch that: it is a plausible sentence, and if it were
submitted it would become a perfectly well-formed question about the wrong
amount of the wrong currency.

This single observation is the entire argument for the review step.

**Not measured, and not claimed:** Hindi and Hinglish accuracy. No Hindi
text-to-speech voice is installed on this machine, so no genuine Hindi audio
fixture could be produced without downloading third-party recordings. No
labelled set of real Hindi or Hinglish speech exists for this project. **No
accuracy figure for either is published, because none has been measured.**

**Expected, by reasoning rather than measurement:** `tiny` is the smallest
Whisper model and is known to be weaker on Hindi than on English. Hinglish is
not a language Whisper has a label for and there is no Hinglish in its
training data, so a Hinglish utterance will come back as either Devanagari or
phonetic English depending on what it detected. Everything downstream handles
both correctly — the Devanagari path is simply the Hindi path — but the
transcript shown for review may not look like what the user said. **This
paragraph is an expectation about model behaviour, not a result.**

That uncertainty is exactly why the review step is not optional. The honest
design response to "we do not know how well this transcribes" is to put the
transcript in front of the user before anything is sent, which is what the UI
does.

No language hint is sent from the web UI. The interface language is a display
preference, usually left at its default, and pinning the decoder to `en` turns
a Hindi sentence into nonsense. `hi-latn` is not a language Whisper knows at
all. `POST /v1/voice/transcribe` accepts a `language` form field for callers
that do know better.

**No measured transcription accuracy figure is published here.** Producing one
needs a labelled set of real recordings by Hindi and Hinglish speakers, which
does not exist for this project. What is verified, against real recorded audio
in `tests/integration/test_voice_input.py` (marked `asr_local`, `ffmpeg`), is
that the pipeline works end to end: a real clip through a real model returns a
real transcript with a detected language and a duration.

---

## 7. Measured quality

`python scripts/evaluate_multilingual.py [--verbose] [--understanding-only]`

Read the two halves differently.

**Parts A and B measure code, and the numbers transfer.** They read the
question and nothing else — no corpus is involved — so a score here says how
often the understanding layer gets a question of that shape right. The
questions are realistic: Devanagari, Hinglish, code-mixed clauses,
misspellings, the abbreviations everybody actually types.

**Part C measures the answer pipeline over invented documents, and the numbers
do not transfer.** The passages describe a fictional bank. Part C establishes
that a non-English question can reach English evidence, that figures and
citations survive, and that abstention still fires in Hindi. It establishes
**nothing** about how accurately AUra answers a question about AU Bank.

Last run, 18 understanding cases, 5 conversations (11 turns), 9 answer cases:

```
A. Understanding the question (measures code; transfers to real use)
Language detection                    1.000  (18/18)
  ... en                              1.000  (3/3)
  ... hi                              1.000  (6/6)
  ... hi-latn                         1.000  (9/9)
Intent identification                 1.000  (16/16)
Product / reference resolution        1.000  (16/16)
Normalisation correctness             1.000  (18/18)

B. Multi-turn context (measures code; transfers to real use)
Referent correctness, all turns       1.000  (11/11)
... turns that changed language       1.000  (6/6)

C. Answering over SYNTHETIC documents (code only; not AU Bank accuracy)
Answer-state accuracy                 1.000  (9/9)
Numeric preservation                  1.000  (6/6)
Citation coverage                     1.000  (18/18)
Correct abstention                    1.000  (2/2)
Missing aspect named, not invented    1.000  (1/1)
System text in user's language        1.000  (7/7)
Language-mismatch disclosed           1.000  (6/6)
```

Nothing about speech appears in that report. Transcription is exercised only
against real audio under the `asr_local` marker.

### What this evaluation found

It was written to measure, and it found five defects that tests had not:

1. `products_in_text` used plain containment, so adding `rd` to the product
   table made **every** question containing the word "card" also a question
   about a recurring deposit.
2. Normalisation ran only in the assistant path, so `/v1/answers` gave a
   Devanagari question no cross-script help at all.
3. The extractive provider selected sentences by overlap with the *raw*
   question, so a Hindi question scored zero against English evidence and
   abstained over a passage that stated the figure outright.
4. The citation-metadata limitation was a hard-coded English string inside an
   otherwise fully localised answer.
5. The conflict detector had no branch-category segment terms, so the single
   most common legitimate pattern in Indian retail banking — one minimum
   balance for urban branches, another for rural — was reported as two sources
   contradicting each other.

---

## 8. Known limitations

- **The AU Bank corpus is not indexed.** Every answer figure in this document
  comes from synthetic fixtures describing a fictional bank. No statement here
  is a measurement of AUra's accuracy on AU Bank content.
- **No translation.** With the extractive provider a Hindi question over
  English documents returns English sentences with a stated caveat. A
  translating answer needs a configured LLM; `answer_provider=bedrock` has no
  model identifier and no AWS credentials in this environment.
- **Hinglish has no standard spelling.** The lexicon covers common forms
  (`byaj`/`byaaj`, `kagzat`/`kaagzaat`); an unlisted spelling contributes
  nothing and the question falls back to dense retrieval alone.
- **Vocabulary is a fixed table.** A product or term not in `BANKING_LEXICON`
  or `PRODUCT_LABELS` is invisible to normalisation. The failure is visible —
  a pronoun that does not resolve, a comparison column that does not appear —
  rather than silently wrong.
- **Transcription accuracy is unmeasured for Hindi and Hinglish**, and no
  figure is published for either. English on `tiny` is verified working but
  also carries no published accuracy number. See §6.
- **Only three languages.** Any other Indian language is detected as English
  and will abstain.
- **Language detection is a word-list heuristic**, not a model. A one-word
  Hinglish question with no marker word is read as English.

---

## See also

- `docs/answers.md` — grounding, citations, conflicts, abstention
- `docs/provider-decisions.md` — why each provider is or is not configured
- `docs/security-model.md` — the external-ASR prohibition in full
- `docs/media-ingestion.md` — transcribing uploaded media, a separate path
- `docs/workflows.md` — intent routing
