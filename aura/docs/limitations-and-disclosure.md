# Known limitations and model disclosure

Written for: AU Bank AI Discovery Challenge judges, and anyone deciding how
much weight to put on a figure produced by this system.

Everything below is observed from the running system — the API's own startup
log, its health endpoint and its responses — not copied from a configuration
file. Where something is an estimate rather than a measurement, it says so.

---

## 1. What actually runs

| Layer | What runs | How this was established |
|---|---|---|
| **Answer generation** | `extractive` — a deterministic quoting provider. **No language model generates answer text.** | `answer.provider` on every live response |
| **Embeddings** | `BAAI/bge-m3`, 1024 dimensions, normalised, running locally on CPU | `embedding_provider_selected … model=BAAI/bge-m3 dimension=1024 normalized=True` in the API startup log |
| **Reranking** | **Disabled.** Fusion is Reciprocal Rank Fusion only; results carry no reranker score and say so rather than relabelling RRF scores | `AURA_RERANKER_PROVIDER` default; `docs/retrieval.md` |
| **Speech to text** | `local_whisper`, running locally. No audio leaves the machine. | `/health/ready` → `transcription.provider` |
| **Arithmetic** | Ordinary Python `Decimal`. **No model is involved in any calculation.** | `app/services/assistant/calculators/`; `tests/unit/test_emi_independent_arithmetic.py` |
| **Corpus mode** | `submission` for the demo | `corpus_mode_selected configured=submission` in the startup log |

### The disclosure that matters most

**The shipped configuration answers by quoting indexed documents. It does not
write sentences.** A claim in an AUra answer is a span of text lifted out of a
source, which is why every claim carries `verbatim: true` and why a quote cut
off at a chunk boundary is *flagged* rather than finished.

A Bedrock provider exists in the codebase and is wired up
(`app/services/answers/providers/bedrock.py`, tested in
`tests/unit/test_bedrock_provider.py` and
`tests/integration/test_bedrock_generation.py`). **It is not enabled**, no AWS
resource was created, and no Bedrock call has been made from this deployment.

---

## 2. The limitation that governs everything else

### AU Bank's corpus is not indexed

`robots.txt` on `au.bank.in` permits crawling (`User-agent: * / Allow: /`).
The edge nonetheless returns **HTTP 403 to the application's HTTP client while
returning 200 to `curl`** for identical headers seconds apart — bot management
keyed on TLS client characteristics rather than on anything in the request.

Matching another client's TLS fingerprint would **defeat that control rather
than satisfy it**, so it was not attempted.

**Re-verified 19 Dec 2026**, because a claim this specific should not be
carried forward on trust. Identical `User-Agent`, same URLs, seconds apart:

| URL | `curl` | `httpx` |
|---|---|---|
| `https://www.au.bank.in/` | **200**, 708,206 bytes | **403**, 5,340 bytes |
| `https://www.au.bank.in/premium-banking` | **200**, 564,852 bytes | **403**, 5,404 bytes |

Two details worth keeping, both from that run:

* The User-Agent is *not* what is being blocked. The same declared bot UA
  passes over curl and fails over httpx, which is what points at the client
  fingerprint rather than at the request.
* curl's **own default** UA is also refused (403). So the edge is filtering on
  more than one signal, and a declared, honest bot identity is not the problem.

`robots.txt` itself still returns 200 — static files are served while HTML
pages are not.

What exists as a result:

| | |
|---|---|
| URLs discovered from the sitemap | 3,394 |
| URLs in scope after classification | 820 |
| Sources approved by an operator | 195 |
| **Documents successfully fetched and indexed** | **0** |
| Crawl outcome | `failure_breakdown: {'403': …}` |

### What follows from it, stated plainly

- **AUra abstains on AU Bank questions.** That is the system working as
  designed. In the demo it will say so.
- **AU Bank answer accuracy is NOT TESTED.** No number anywhere in this
  repository claims it. `evaluation/datasets/v1/au_bank.jsonl` holds zero
  examples and explains why in its own header.
- **Language quality on AU Bank content is NOT TESTED** for the same reason.
  The multilingual report measures the *understanding* layer on real
  Hindi/Hinglish sentences — those numbers transfer — and measures the answer
  pipeline over invented documents, where they do not. Its own header says
  which is which.

### What would unblock it

One of: an allowlist entry for a named client, a content feed, or a set of
authorised PDF/HTML exports. The import path that accepts the third is built
and tested (`POST /admin/sources/{id}/import`,
`tests/api/test_supplied_import.py`), so supplied documents can be indexed
without any code change.

---

## 3. Figures that are estimates, not measurements

| Figure | Status | Why |
|---|---|---|
| AWS running cost | **Estimate** | `scripts/aws_cost_model.py` applies published unit prices to a modelled workload. No AWS resource was created and no bill exists. |
| Production throughput and latency | **Local measurement only** | `scripts/local_load_test.py` on one developer machine (Windows 11, 20 logical CPUs, 15.6 GB RAM). It says what this laptop does, not what a deployment would do. |
| Backup and restore | **Scripts exist, untested at scale** | `deploy/backup.sh`, `deploy/restore.sh` are written and documented. No restore has been rehearsed against a production-shaped dataset. |

---

## 4. Other limitations worth stating

**Reranking is off.** Retrieval quality is RRF over keyword and dense search.
A cross-encoder reranker is implemented and would likely improve precision;
it is disabled because enabling it means downloading weights, and weights are
never downloaded during API startup.

**Embeddings in the default development configuration are fake.** The `fake`
provider hashes text deterministically. It proves plumbing, ranking,
deduplication and isolation; it proves nothing about semantic quality. Tests
that assert on meaning are marked `real_embeddings` and run against BGE-M3.
The submission deployment runs BGE-M3.

**Suggested questions depend on an indexed corpus.** With none indexed, the
welcome screen shows the honest empty state rather than invented prompts.

**The widget publishes its tenant's corpus.** Registering a widget exposes
that tenant's indexed documents to anyone who can load the page. This is a
deliberate publishing decision, documented under that heading in
`docs/widget-security.md`.

**Accessibility is not formally audited.** The UI is built from native
controls with explicit ARIA relationships and is driven by role-based queries
throughout the test suite, but no axe or contrast audit has been run.

**Historical transcripts predate some current controls.** Turns stored before
submission mode existed are re-checked at read time and withheld where their
evidence is no longer authorised (`app/services/conversations/revalidation.py`).
Nothing is deleted — restoring a source's approval restores the transcript.

**Some stored chunks are cut mid-word.** Chunk overlaps now snap to a word
boundary, but chunks written before that fix keep the damage, and a claim
quoted from one can begin or end part-way through a sentence. These are
*flagged* — `[the source sentence starts earlier…]`, `[…continues in the
source]` — and never repaired, because completing a source sentence would
mean showing model-generated text under a citation. Re-ingesting a document
produces clean chunks; no re-ingestion has been run over the existing
fixtures, so the markers are still visible in development mode.

**Both truncation flags are heuristics, and deliberately conservative in
opposite directions.** `is_truncated` reads terminal punctuation, so a source
sentence that simply has no full stop is flagged as continuing when it is
whole — on the 244 stored claims it fires on 55, some of which are false
positives of exactly that kind. `begins_mid_sentence` reads a lowercase first
letter and so says nothing at all about uncased scripts: a cut Hindi sentence
is never flagged. Both choices prefer an extra indicator over a severed
sentence presented as a complete statement, and in the Hindi case prefer a
missed indicator over marking every whole sentence. Measured on the same 244
claims, the head flag fires on 2 distinct texts and both are genuinely
severed.

---

## 5. What AUra will never do

These are enforced in code and covered by tests, not merely intended:

- It does not execute transactions. No such route exists.
- It does not collect account numbers, PINs, passwords, OTPs or card data.
  Credentials are redacted before retrieval and before storage
  (`answers/credentials.py`).
- It does not invent a rate, fee, eligibility rule or policy. A calculation
  with a missing input returns `needs_input` rather than assuming a value,
  and **no default exists anywhere on that path**.
- It does not present a user-supplied interest rate as an AU Bank rate. Every
  calculation carries "It is NOT an AU Bank rate and was not read from any AU
  Bank document."
- It does not answer from a document nobody approved. One SQL predicate
  decides visibility, shared by both retrievers, by hydration and by
  conversation replay.
