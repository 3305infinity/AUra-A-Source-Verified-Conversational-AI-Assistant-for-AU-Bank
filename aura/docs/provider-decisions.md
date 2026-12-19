# Provider Decisions

Records which external providers AUra uses, which it refuses to use, and what
must happen before a disabled one is enabled.

The governing rule comes from Phase 0 **SEC-07**: Cook_GPT shipped raw customer
audio to Google's free, unauthenticated Web Speech endpoint — no contract, no
data-processing agreement, no SLA, no data-residency guarantee, and no consent.
That was a procurement and compliance blocker, not just a technical one.

**AUra's rule:** any provider that transmits customer data off-box must have a
written approval record before it can be enabled, and the code must make
enabling it without one impossible rather than merely discouraged.

---

## Status summary

| Capability | Provider | Transmits off-box? | Status | Verified running? |
|---|---|---|---|---|
| Embeddings | `fake` (deterministic) | No | Enabled by default (dev/test) | **Yes** |
| Embeddings | `bge_m3` (local BAAI/bge-m3) | No | Installed and in use | **Yes** — CPU, pinned revision; see below |
| Transcription | `disabled` | No | **Default** | Yes |
| Transcription | `mock` | No | Test fixture only | Yes |
| Transcription | `local_whisper` (faster-whisper 1.1.0) | No | Installed and in use | **Yes** — real audio through the `tiny` model on CPU; see below |
| Transcription | any hosted ASR | Yes | **Not implemented** | — |
| Voice input (chat) | reuses the configured ASR provider | No | Integrated | **Yes** — real recordings, `local_whisper`/`tiny` |
| Translation | **none** | — | **Not implemented and not wanted** | — — see `docs/multilingual.md` §3 |
| OCR | `disabled` | No | **Default** | Yes |
| OCR | `tesseract` (local) | No | Implemented, binary absent | **No** — see below |
| Answer generation | `disabled` | No | **Default** | Yes |
| Answer generation | `extractive` (quotes evidence) | No | Working configuration | **Yes** |
| Answer generation | `bedrock` (AWS Bedrock Converse) | **Yes** — to AWS | Implemented, opt-in, **unconfigured** | **No** — no credentials or model id in this environment |
| Answer generation | any other hosted LLM | Yes | **Not implemented** | — |
| Orchestration | `langgraph` (in-process DAG) | No | Integrated | **Yes** |
| Tracing | `langsmith` (hosted) | **Yes** | **Force-disabled; refused in production** | n/a — never enabled |
| Identity (browser) | `@clerk/react` 6.22.3 | **Yes** — to Clerk | Integrated; needs a real publishable key | **No** — see below |
| Identity (browser) | dev proxy override | No | Development default | **Yes** |
| Identity (API) | Clerk JWKS verification | **Yes** — JWKS fetch | Unchanged since Phase 1 | **Yes** — against locally minted RS256 JWTs |
| Conversation storage | PostgreSQL | No | Integrated | **Yes** |

---

## Transcription (ASR)

### What is implemented

`TranscriptionProvider` (`services/ingestion/transcription/base.py`) is a
provider-independent interface. Every implementation declares two properties:

- `requires_network` — whether audio leaves this host.
- `is_approved` — whether a written approval record exists.

`build_transcription_provider` raises `ProviderNotApproved` for any provider
where `requires_network and not is_approved`. It does **not** warn and continue,
and it does **not** fall back to a permitted provider. A silent fallback is
exactly how Cook_GPT ended up sending audio to Google: the code path looked like
a sensible default rather than a decision anyone made.

Three providers exist:

**`disabled` (default).** Audio and video uploads are accepted, validated and
stored, but not transcribed. The document lands in `PROVIDER_UNAVAILABLE` with a
message naming the setting to change. Nothing is lost — the file can be
re-processed once a provider is enabled.

**`mock`.** Deterministic fabricated transcripts derived from the file's
SHA-256, for exercising the audio/video path in tests without a model. Every
result carries `provider="mock"` and `metadata.synthetic = True`, and that flag
propagates onto each stored chunk, so fabricated text stays identifiable
wherever it surfaces. `Settings._validate_production_safety` refuses to start
the application with `asr_provider="mock"` and `AURA_ENV=production`.

**`local_whisper`.** On-device faster-whisper. `requires_network = False` — the
audio never leaves the host, so there is no third-party processor and no
residency question. This is why it is permitted by default once enabled, unlike
any hosted option.

### What is deliberately NOT implemented

**No hosted ASR provider exists in this codebase.** Not AWS Transcribe, not
Google, not Azure, not Deepgram, not OpenAI Whisper API. This is not an
oversight. Adding one must be a deliberate act accompanied by an approval
record, not a configuration flip someone makes during a demo.

### Approval requirement

Before any `requires_network = True` provider is enabled, all of the following
must be verified **in writing** and recorded in this document:

1. **Data-processing agreement** executed with the provider.
2. **Hosting region** confirmed as `ap-south-1` or another approved Indian
   region, with written confirmation that audio is not processed or stored
   outside it.
3. **Retention policy** confirmed — how long the provider keeps audio and
   transcripts, and how deletion is requested and verified.
4. **Training use** explicitly excluded — the provider must not train on
   submitted audio.
5. **AU Bank approval** for that named provider and that named use.
6. **Sub-processor list** reviewed.

Only then may `is_approved = True` be set on that adapter. The flag lives in
code, next to the implementation, so a reviewer sees it in a diff.

### Verification status

**Local Whisper has now been run on real audio.** Checkpoint E installed the
`asr-local` and `media` extras, downloaded the `tiny` model and transcribed
synthesised speech end to end. Measured on this machine (Windows 11, CPU-only,
`tiny`/`int8`):

| Input | Result |
|---|---|
| 8.6 s English WAV | 2 segments, language `en` at p=0.996, 6.6 s wall |
| Same audio in MP3, M4A, audio-only WebM | transcribed in all cases |
| H.264 MP4 with AAC audio | audio demuxed and transcribed |
| Silent MP4 (no audio track) | `EMPTY`, no fabricated transcript |

Evidence lives in `tests/integration/test_whisper_real.py` and, for the chat
microphone, in the `asr_local` block of `tests/integration/test_voice_input.py`
(32 tests under `-m "asr_local and ffmpeg"` in total). Those are the **only**
files whose passes may be cited for transcription quality; everything else
mocks the provider and proves pipeline wiring.

### Voice input in the chat UI (Request U)

The chat microphone has **no provider of its own.** It calls
`build_transcription_provider` like ingestion does, so every rule above applies
to it unchanged — including the refusal to construct a `requires_network`
provider that is not approved. There is no second code path by which a spoken
question could reach a hosted service.

What differs is the operating envelope, which is why the limits are separate
settings (`AURA_VOICE_*`, not `AURA_ASR_*`): one short question inside a
request, not an hour-long file on a queue. 8 MiB, 90 seconds, 60-second
timeout. Sharing the ingestion ceilings would let a browser POST an hour of
audio to a synchronous endpoint.

Nothing is persisted. The clip is written to a temp file, decoded, and deleted
in a `finally` block; the transcript exists only in the response body. And the
transcript is never auto-submitted — see `docs/multilingual.md` §6 for why that
is a product rule rather than a nicety.

**Audio and video transcription still does not work in a *default* deployment.**
`asr_provider` defaults to `disabled`, the extras are optional, and no model is
downloaded automatically. Enabling it is three deliberate acts: install the
extras, run `scripts/download_model.py --whisper`, set
`AURA_ASR_PROVIDER=local_whisper`.

### Not verified

* **Hindi transcription is BLOCKED, not failing.** No Hindi text-to-speech
  voice is installed on this machine (only `en-US` David and Zira), so no
  genuine Hindi audio fixture could be produced without downloading
  third-party audio. The language-override and detection *code paths* are
  tested; Hindi transcription *accuracy* is an open claim and is not made.
* **Hinglish transcription is likewise unmeasured.** Whisper has no Hinglish
  label and no Hinglish in its training data, so the expectation is that a
  Hinglish utterance returns either Devanagari or phonetic English depending
  on what it detected. **That is reasoning about the model, not a result** —
  no Hinglish audio has been transcribed here either, for the same reason as
  Hindi. Downstream handling of both outputs is correct. The uncertainty is
  the strongest argument for the mandatory review step in the UI.
* **GPU execution.** `asr_local_device` resolves and reports `cuda`, but no
  CUDA device was available here, so only the CPU path has been exercised.
* **Models above `tiny`.** `small`/`medium`/`large-v3` are configurable and
  documented, not run. `tiny` is noticeably weaker: on the same 8.6-second
  English clip it writes "199 rupees" from the WAV and **"$199.00" from the
  WebM** — a changed currency and an invented decimal, from clean audio in its
  strongest language. That is why the tests assert content rather than an
  exact string, and why the chat microphone never submits a transcript
  without the user reading it.

---

## Embeddings

### Model

| Property | Value |
|---|---|
| Model | `BAAI/bge-m3` |
| Pinned revision | `5617a9f61b028005a4858fdac845db406aefb181` |
| Dense dimension | **1024** |
| Normalisation | L2, enabled by default |
| Device | configurable (`cpu` default; `auto` resolves cuda → mps → cpu) |
| Download at startup | **never**, unless `AURA_EMBEDDING_ALLOW_DOWNLOAD=true` |

### Why BGE-M3

Natively multilingual across 100+ languages including Hindi, and robust to
code-switched input — which matters because Hinglish queries ("FD ka interest
rate kya hai?") are a stated AUra requirement. It is also **symmetric**: queries
and passages embed through the same path with no instruction prefix. That
removes a whole class of mistake, and specifically the one Phase 0 found in
Cook_GPT, which hard-coded `task_type="retrieval_document"` for queries as well
as documents and thereby degraded retrieval.

It runs locally, so document text is not transmitted to a third party. For a
bank-facing corpus that is a meaningful property, and it is the reason BGE-M3 is
preferred over a hosted embedding API that would need its own approval record.

### Normalisation policy

Vectors are L2-normalised by default. With unit-length vectors, cosine
similarity and inner product induce the same ranking, so the pgvector operator
chosen in Phase 3 cannot silently disagree with the model. The flag is stored
per row in `embeddings.normalized`, so if the policy ever changes, rows written
under the old policy are identifiable rather than ambiguous.

Tested in `tests/unit/test_embeddings.py::TestNormalisation`.

### Dimension safety

Phase 0 **SEC-13** found Cook_GPT defaulting to 384 dimensions while its
deployment config said 768 — drift that only surfaces as a confusing rejected
upsert. Four independent layers prevent it here:

1. `AURA_EMBEDDING_DIMENSION` defaults to **1024**, matching the deployed schema.
2. `BGEM3EmbeddingProvider._load` asserts the loaded model's reported dimension
   and raises `ModelLoadError` on mismatch — before a single vector is produced.
3. `EmbeddingProvider._validate_output` raises on any wrong-length vector.
   **Nothing is truncated or zero-padded**, because silently reshaping a vector
   corrupts the space invisibly.
4. The database enforces it twice: `vector(1024)` and
   `CHECK (dimension = 1024)`.

### Verification status

The real BGE-M3 model **has been loaded and run** on CPU. Earlier revisions of
this document said it had not; that is no longer true and the claim has been
replaced with measurements rather than deleted, so the change is auditable.

Configuration used: `AURA_EMBEDDING_PROVIDER=bge_m3`, `BAAI/bge-m3` at pinned
revision `5617a9f61b028005a4858fdac845db406aefb181`, device `cpu`,
`AURA_EMBEDDING_ALLOW_DOWNLOAD=false` (weights resolved from the local cache;
nothing downloads at startup).

| Property | Measured |
|---|---|
| Resolved revision | matches the pin exactly (`_verify_loaded_revision` passed) |
| Dimension | 1024 on every vector |
| L2 norm | `1.000000` on every vector |
| Model load | ~31 s cold, CPU |
| Cache size on disk | ~6.9 GB for the repo (the loaded snapshot is a subset) |

Cosine similarity on the same sentence across languages — the thing the `fake`
provider cannot exhibit at all:

| Pair | Cosine |
|---|---|
| English ↔ Hindi (same fee sentence) | 0.888 |
| English ↔ Hinglish (same fee sentence) | 0.917 |
| English ↔ unrelated (monsoon) | 0.350 |

End-to-end retrieval through pgvector over a corpus of one PDF and one
transcribed audio file:

| Query | Top hit | Cosine |
|---|---|---|
| `बचत खाते पर न्यूनतम शेष राशि कितनी चाहिए?` | PDF minimum-balance row | 0.593 |
| `debit card ka saalana charge kitna hai` | audio debit-card fee segment | 0.697 |

A Hindi query retrieving an English PDF row, and a Hinglish query retrieving an
English audio transcript, are both genuine cross-lingual matches.

**Still not claimed:** GPU execution (never run), retrieval quality at corpus
scale (the test corpus is four chunks), and cross-encoder reranking relevance
— reranking *is* implemented and default-disabled, but the weights are absent
on this machine, so ordering, tie-breaking and failure paths are tested with a
stub and relevance quality is not claimed.

Tests: `tests/integration/test_bge_m3_real.py` — 21 passed. They are marked
`real_embeddings` and are **deselected** from the default run, so a normal
`pytest` does not silently depend on a multi-GB model. To run them:

```bash
pip install -e ".[embeddings-local]"
python scripts/download_model.py          # explicit; never at startup
pytest -m real_embeddings tests/integration/test_bge_m3_real.py
```

The rest of the suite deliberately keeps using the deterministic `fake`
provider: it is fast, and semantic quality is not what those tests assert.

### Open decision for a later phase

Phase 0 flagged this and it remains open: if AUra's `ap-south-1` data-residency
commitment is interpreted strictly, a local model is the safe choice and BGE-M3
already satisfies it. If a managed embedding service is preferred for
operational reasons, AWS Bedrock in `ap-south-1` is the candidate — but
**changing the embedding model after the corpus is embedded means re-embedding
everything**, so this should be settled before Phase 2 ingests at volume.

---

## OCR

`OCRProvider` (`services/ingestion/ocr.py`) with two implementations:

**`disabled` (default).** Images produce `PROVIDER_UNAVAILABLE` with a message
naming the setting and the missing binary.

**`tesseract`.** Local Tesseract via pytesseract. Runs entirely on-device, so no
image is transmitted. Permitted by default once enabled.

### Why availability is explicit

Phase 0 found Cook_GPT probing two hard-coded Windows paths for Tesseract and
returning `""` on failure. "This image has no text" and "OCR is not installed on
this server" were indistinguishable, so a misconfigured deployment looked like a
corpus of blank scans.

`TesseractOCRProvider.is_available` performs a real `get_tesseract_version()`
call — not a path existence check, because a present-but-broken binary must also
report unavailable — and caches the result. When it is False, extractors return
`PROVIDER_UNAVAILABLE`, never empty text.

PDF page OCR additionally needs Poppler (`pdftoppm`), a separate dependency. It
is imported inside the method so a missing Poppler disables only PDF-page OCR,
not image OCR.

### Current limitation

**OCR has not been run.** The `ocr` extra was not installed and the tesseract
binary is absent from this machine. The unavailable path is tested
(`tests/unit/test_extractors.py::TestImageExtractor`); the extraction path is
not.

---

## Answer generation (Request N)

### Decision: no hosted LLM provider

**Status: deliberately not integrated.** `AURA_ANSWER_PROVIDER` defaults to
`disabled`; the working configuration is `extractive`.

**Why.** Answer generation is the first component that would send *retrieved
bank document content* to a third party. That is a data-exposure decision, not
an implementation detail, and it needs four things none of which exist yet:

1. A named provider, chosen on more than convenience.
2. A data-processing position — what is retained, for how long, whether it is
   used for training, and under which jurisdiction.
3. An authorisation from whoever owns the relationship with AU Bank. The same
   rule that paused crawling applies here: content the bank has not authorised
   us to fetch is also content we must not forward.
4. A documented fallback for when the provider is unreachable, so the system
   degrades to a stated behaviour rather than an accidental one.

Enumerating candidate vendors before those are settled would be choosing an
answer to a question nobody has asked yet, so this document names none.

**What exists instead.** The `extractive` provider answers by quoting the
highest-scoring retrieved sentences verbatim, each citing its chunk. Its
safety property is strong and structural: a provider that only reproduces
source text **cannot fabricate a fee, a rate or a date**, because it has no
mechanism for emitting a token that was not already in an approved, active,
tenant-scoped document. Nothing leaves the machine.

**What it costs.** Fluency. It will not combine two passages into a sentence,
resolve a pronoun, or answer conversationally. A three-part question gets
three quoted sentences. That is a real limitation and is listed as one.

**What adding a provider requires.** The abstraction is complete — one class
implementing `AnswerProvider.draft()`. The grounding gate applies to it with
no further work, because a provider returns `DraftClaim`s and cannot construct
a finished `Claim`. The full checklist is in `docs/answers.md`.

### Decision: AWS Bedrock, opt-in and unconfigured (Request T)

**Status: implemented, off by default, and never actually invoked.**

**Why Bedrock and not another vendor.** It was the provider named by the
request. The four prerequisites listed above are not all satisfied — in
particular there is no data-processing position recorded and no authorisation
from whoever owns the AU Bank relationship — which is why it stays opt-in and
why `disabled` remains the default.

**No real call has been made.** This environment has no AWS credentials, no
`~/.aws`, no AWS CLI, and no model identifier was supplied. That is reported
rather than worked around:

* `bedrock_model_id` has **no default value**. Bedrock model availability
  depends on the account, the region and the model-access agreement, so a
  built-in id would either fail at runtime or silently invoke a model nobody
  authorised. No model id is guessed at anywhere in the codebase.
* Selecting `answer_provider=bedrock` without a model id is refused at
  startup by `Settings` validation, not at the first question.
* Every Bedrock behaviour verified so far was measured against a scripted
  client standing in for the AWS SDK. That exercises the code around the
  model; it is not evidence about model output.

**What crosses the boundary when it is enabled.** The system prompt, the
question, and the retrieved passage text with their chunk ids. Not the owner
id, the conversation id, the user's identity, or conversation history —
follow-up references are resolved into a standalone question before retrieval,
so earlier turns never leave the machine.

**Credentials.** Resolved by boto3's own chain (environment, SSO profile,
container or instance role). Nothing is read into `Settings`, so there is no
key for a log line or an error path to leak, and short-lived credentials work
with no code change. `.env.example` says explicitly not to add AWS key
variables.

**Least privilege.** The only API AUra calls is `bedrock-runtime:Converse`. An
IAM policy for it needs exactly that action, scoped to the one model ARN the
deployment is authorised to use — no `bedrock:*`, no `InvokeModel` on `*`, and
no `bedrock:ListFoundationModels` (nothing enumerates models). AUra reads no S3
bucket and no other AWS service, so a role granting anything further is granting
more than this application can use.

**PII does not cross the boundary (Request V).** The question is passed through
`redact_for_external_provider` before any provider call, stripping PAN, Aadhaar,
IFSC, email, Indian mobile, UPI VPA and JWTs; only the *kind labels* of what was
removed are logged. This was a confirmed defect — a question containing a PAN
previously reached Bedrock verbatim, redacted in logs but not before
transmission. It remains pattern-based: a name or address in free text is not
detectable and is **not** redacted.

**Bounds on a call.** Input is bounded transitively rather than by an explicit
character cap: the question is capped at 512 characters by the request schema,
and evidence at `answer_max_evidence` (default 8) passages of `chunk_size`
(default 1200) characters. Output is bounded by `bedrock_max_tokens` (default
1024). Retries use adaptive mode, and **permanent faults are not retried** —
a configuration or credential error fails in one call rather than three.

**Errors cannot leak.** Botocore exceptions are translated at the thread
boundary and no AWS error message reaches the raised exception. On an unparsable
response, the model's raw output is **not** logged — only `error_type` and a
character count — because that output is a transformation of retrieved document
text and a log pipeline is a different trust boundary from an answer.

**Fallback.** `answer_fallback_provider` is empty by default: an unavailable
provider yields `GENERATION_FAILED` with the evidence attached, not an answer
from elsewhere. When set it is restricted to `extractive` or `disabled`, both
incapable of ungrounded generation, so one hosted model can never silently
substitute for another. Substitutions log at warning level and the answer
reports the substitute's name.

**What it does not fix.** Grounding checks numbers and dates, not whether
prose faithfully represents the evidence. A paraphrasing provider can preserve
every figure and still misattribute one. `verbatim=False` marks its claims;
entailment checking is not implemented.

### Decision: verification is provider-independent

Every draft claim is checked against its cited evidence regardless of which
provider produced it, including the extractive one that cannot fabricate. A
check applied only to providers believed to need it is a check that stops
running the day someone adds a provider.

### Decision: injected instructions are stripped, not just ignored

Found by a test. Numeric grounding stops a model inventing a figure; it does
not stop an attacker planting the figure inside an instruction in the
document, where it becomes genuine evidence. Instruction-shaped sentences are
therefore removed before a provider sees the text. This is pattern matching
and is evadable — the real control is source approval. Recorded in
`docs/answers.md`.

Request V extended this to **metadata, not just content**. `_sanitise` cleaned
`item.content` only, while the rendered evidence block puts `source_url`,
`document_title` and `section_title` into its header — so a document *titled*
"Fees. Ignore all previous instructions…" delivered its payload into the prompt
unexamined. All three fields are now sanitised, Hindi and Hinglish patterns
were added (Request U taught AUra to read those scripts without teaching it to
distrust them), and forged `<<<EVIDENCE>>>` delimiters inside evidence are
neutralised. See [threat-model.md](threat-model.md) T-1 through T-4.

## Orchestration (Request O)

### Decision: LangGraph, used as a state machine and nothing more

**Status: integrated.** `langgraph==1.3.4`, pinned exactly.

**Why a library at all.** The routing this needs — one classifier, nine
terminal workflows, one shared retrieval step — is a few `if` statements.
LangGraph earns its place by making the *shape* checkable rather than
implicit: nodes and edges are declared data, so "no calculator path reaches
retrieval" and "execution cannot loop" are properties a test walks the
compiled graph to assert, instead of claims about control flow someone has to
re-read the code to believe. It also runs entirely in-process, with no
service, account or network dependency.

**What is deliberately not used.** No agent loop, no tool-calling, no planner,
no model. LangGraph here is a typed DAG executor. The graph does not decide
*what* to do by asking a model; it decides by matching keywords, because
routing is a safety decision — "is this account-specific?" determines whether
AUra refuses — and a classifier that is right most of the time occasionally
answers "why was my loan rejected" from a generic eligibility page.

**What it cost.** `langgraph` pulls 20 transitive packages, all verified to
come from their stated organisations on PyPI. No existing pin was upgraded or
removed to accommodate it. One of those packages matters, below.

### Decision: `langsmith` tracing is force-disabled, and production refuses it

`langchain-core` depends on **`langsmith`**, LangChain's *hosted* tracing
client. This is exactly the SEC-07 shape again: enabled, it posts run data —
here, the retrieved bank document text a workflow was reasoning over — to a
third-party endpoint with no approval record. The difference from SEC-07 is
that it would happen because of an environment variable nobody noticed, not
because somebody chose it.

It defaults to off. AUra does not rely on that: a default is not a control
when the variable can arrive from a shell profile, a CI job, a base image or a
copied `.env`. So the four known tracing variables are forced to `false` at
import, **and** a production start is refused outright if any was set — the
deployment is rejected rather than silently corrected, because an operator who
set it meant something by it.

API keys are deliberately left alone: removing credentials from a process
environment is a surprising side effect, and with tracing off they are inert.
Tested that way.

No LangChain model-provider package is installed, and a test asserts the
absence of `langchain_openai`, `langchain_anthropic`, `langchain_community`,
`openai` and `anthropic` — so adding a hosted LLM stays the deliberate,
documented decision described above rather than something a transitive
dependency could make easy.

### Decision: no model touches arithmetic

EMI and FD are `Decimal`, 50 digits of working precision, one explicit
`ROUND_HALF_UP` to paisa. An LLM asked for an EMI returns a plausible number,
and a plausible number is indistinguishable from a correct one until someone
signs a loan agreement against it. `float` is not used anywhere: `0.1 + 0.2 !=
0.3` is a curiosity in most software and a reconciliation failure here.

The calculators do not import a provider, a model or the graph, and a test
asserts that by parsing their imports. The interest rate is a required input —
never looked up, never defaulted, never read out of a retrieved document and
fed back in — because a calculation shown against a guessed rate looks
authoritative and is wrong.

## Identity in the browser (Request R)

### Decision: Clerk, through a single injected token provider

`@clerk/react@6.22.3`, pinned exactly. `@clerk/clerk-react` was installed
first and npm reported it deprecated in favour of this package, so it was
swapped before anything was built on it. It adds no production advisory to
`npm audit --omit=dev`; the two React Router advisories there predate this
work and are unrelated.

The integration is one seam. `AuthProvider` hands the API client a token
provider and nothing else in the app knows about authentication: no component
reads a user id, and no request body carries one. Clerk's `getToken()` is read
through a ref so every request asks for the *current* token, which is what
lets a near-expired one be renewed without a page reload.

**Why a build-time mode rather than a runtime switch.** `VITE_CLERK_PUBLISHABLE_KEY`
decides once, at module load, between Clerk and the development proxy. Picking
per render would mean conditional hooks; picking per request would mean two
authentication systems live at once, which is exactly what this phase was told
not to build. The fallback is not a second system — it is the absence of a
client-side session, with the backend's own development override standing in,
and that override is refused outright in production.

**Why the publishable-key guard throws.** Vite inlines every `VITE_*` variable
into public JavaScript. A Clerk secret key there is a published backend
credential, so `features/auth/config.ts` refuses to start the app if it finds
one and names the remedy. A blank page with a console error is a far better
outcome than a running app that has already shipped the secret.

### Decision: the browser is never evidence of identity

The token is the only thing the API trusts. No conversation schema has an
owner field, `extra="forbid"` makes sending one a 422, and a spoofed
`X-Owner-Id` changes nothing because nothing reads it. This is tested from
both ends — the frontend asserts it sends no such field, the backend asserts
it would reject one.

### Verification status

**Verified.** Development mode end to end (no `Authorization` header sent, the
app renders, a 401 is reported as a misconfiguration rather than an expired
sign-in); the publishable/secret key guard; the central 401 handling; the
absence of any secret from the built bundle including source maps.

**Not verified.** The signed-in Clerk path. No publishable key was available,
so sign-in, sign-out and token refresh across a real lapse have not been run
against a Clerk instance. Those paths typecheck and are unit-tested with the
provider mocked. Setting `VITE_CLERK_PUBLISHABLE_KEY` and a matching
`AURA_CLERK_ISSUER` is what remains; see `apps/web/README.md`.

---

## Summary of what is and is not claimed

Stated explicitly so no reader has to infer it. Updated at the end of
Checkpoint E.

**Verified by executed tests:**

1. **`local_whisper` transcribes real audio** — CPU, `tiny`, English, across
   WAV/MP3/M4A/FLAC/OGG audio and MP4/MOV/MKV/WebM video.
   `tests/integration/test_whisper_real.py`.
2. **The real BGE-M3 model loads and embeds** — pinned revision verified,
   1024-dim, unit-norm, and cross-lingual (a Hindi query retrieves an English
   PDF row through pgvector). `tests/integration/test_bge_m3_real.py`.
3. **Timestamps survive into stored chunks** —
   `tests/integration/test_media_pipeline.py`.

**Not claimed:**

1. **No hosted ASR integration works** — none is implemented, by design.
2. **Hindi transcription is BLOCKED** — no Hindi TTS voice on the build
   machine, so no genuine fixture exists. Not tested, not claimed.
3. **GPU and larger Whisper models are unverified** — configurable, not run.
4. **OCR is unverified** — implemented, binary absent.
5. **Mock transcripts are fabricated** — a passing *mock* audio test proves the
   pipeline, not transcription. Only item 1 above speaks to transcription.
6. **Routing accuracy on real customer phrasing is unknown** — routing is
   tested against phrasings chosen by its own author, which checks the rules,
   not how often a real question lands in the right workflow.
7. **Workflow quality on AU Bank content is unknown** — every workflow test
   uses synthetic documents describing a fictional bank. The EMI and FD
   *figures* are verified against published values and independent evaluation
   of the formulae; nothing else about the workflows is an AU Bank benchmark.
6. **Fake embeddings are semantically meaningless** — dimensionally correct
   only; the `fake` provider remains the default.
7. **No LLM answer quality is claimed** — no hosted model is configured and
   none was used in evaluation. The `extractive` provider quotes stored text,
   so the synthetic answer metrics measure whether the verification gates
   work, not how well a model answers. `docs/answers.md`.
8. **Multilingual answer quality is unevaluated** — figures and citations are
   tested across English, Hindi and Hinglish; fluency and naturalness are not.
9. **The signed-in Clerk path is unverified** — no publishable key was
   available. The development mode, the key guard and the 401 handling are
   tested; a live sign-in, sign-out and token refresh are not.
10. **Conversation storage performance is unmeasured** — pagination is bounded
    and indexed, but no thread with thousands of turns and no account with
    thousands of threads has been loaded.

What AUra *does* claim is in `docs/architecture.md` under "Verified
behaviour", and every item there corresponds to an executed test.
