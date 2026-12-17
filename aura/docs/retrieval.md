# Hybrid retrieval

> **No authorised AU Bank content has been ingested.** Crawling is paused
> pending access (see [access-request.md](access-request.md) and
> [corpus.md](corpus.md)). Every number in this document was measured against
> synthetic fixtures describing a fictional institution called *Testbank*.
> None of them describes AU Bank retrieval accuracy, and none should be quoted
> as if it did.

## Why hybrid

Neither half works alone on this corpus, and the failures are not subtle.

**Keyword search alone misranks.** The fixtures contain a deliberate lexical
twin: asked *"Who does not have to pay the debit card annual fee?"*, the
highest-scoring passage by term overlap is the one about **replacement**
charges, which shares `debit`, `card`, `annual` and `fee` with the question
while answering a different one. The passage that actually answers it says
"waived for the first year on salary accounts" and shares fewer terms.

**Dense search alone is unfalsifiable.** It returns something for every query,
ranked by a similarity that is high for anything topically adjacent. Nothing
in a vector score distinguishes "this answers the question" from "this is
about banking".

**The decisive case is cross-lingual.** The fixture corpus holds a Hindi
passage on free ATM withdrawals. Measured directly against PostgreSQL, an
English query scores it **exactly 0** under `ts_rank_cd` — the `english`
configuration tokenises Devanagari verbatim, so there is no lexeme to match.
The integration test `test_an_english_query_reaches_a_hindi_passage` asserts
that the passage is retrieved *and* that `keyword_rank is None`, proving the
recall came entirely from the dense half. For a bank serving Hindi-speaking
customers with English-language documentation, that case is the whole
argument.

## Pipeline

```
query
  ├─ keyword  (PostgreSQL ts_rank_cd over a generated tsvector)  ─┐
  └─ dense    (BGE-M3, 1024-dim, pgvector cosine)                ─┴─ RRF
                                                                     │
                                            rerank (optional) ◄──────┘
                                                   │
                                            hydrate (shortlist only)
                                                   │
                                            assess sufficiency
```

The order is load-bearing:

| Stage | Why here |
|---|---|
| Embed, then query | The expensive part is model inference, done once before either SQL query. The two queries share one `AsyncSession`, which is **not** safe for concurrent use — `asyncio.gather` over both raises *"this session is provisioning a new connection"*. |
| Fusion before reranking | The cross-encoder is the costly stage. It should see a short, already-good list. |
| Reranking strictly after filtering | Every passage handed to a model has already passed `visible_chunk_predicate` in SQL. No path exists by which another tenant's text reaches a model, let alone a response. |
| Hydration after reranking | Chunk text and provenance are fetched for the final shortlist only, not for all fusion candidates. |
| Assessment last | Sufficiency is judged on what the caller actually receives. |

### Asymmetric failure handling

A **dense** failure fails the request (503). If the embedding provider is
down, returning keyword-only results would silently halve retrieval quality,
and the symptom — worse answers — looks exactly like a bad corpus and would be
diagnosed as one. Degraded operation must be a decision, not an accident.

A **reranker** failure does not fail the request. Fusion already produced a
usable ranking, so the response carries `reranking.applied: false` and a
`reason`, and the fused order stands.

## Keyword retrieval

`chunks.search_vector` is a **generated** column (`GENERATED ALWAYS AS ...
STORED`), not trigger- or application-maintained. Anything that writes a
chunk — the ingestion pipeline, a fixture loader, a backfill script, `psql` —
gets a correct vector without knowing the column exists. A trigger would be
equivalent; an application-side write would leave rows stale wherever someone
forgot it.

Headings are weighted above body text:

```sql
setweight(to_tsvector('english', coalesce(section_title, '')), 'A')
|| setweight(to_tsvector('english', content), 'B')
```

`coalesce` matters more than it looks: without it a NULL `section_title`
makes the whole concatenation NULL, and most chunks have no heading.

Ranking is `ts_rank_cd` (cover density) rather than `ts_rank`, so a passage
saying "the debit card annual fee is 199 rupees" outranks a long page
mentioning "debit card" in a header and "fee" four paragraphs later.

### The query is ORed, not ANDed

This was a measured correction, and it is worth recording why.

The first implementation used `websearch_to_tsquery`, chosen because it never
raises on malformed input. It also **ANDs** unquoted terms. *"What is the
annual fee on a debit card?"* becomes `'annual' & 'fee' & 'debit' & 'card'`,
demanding all four in one chunk. Users ask questions rather than keyword soup,
and the evaluation showed the cost plainly: keyword **Recall@5 of 0.22**.

The query is now lexemised and the lexemes ORed:

```sql
to_tsquery('english',
  nullif(array_to_string(tsvector_to_array(to_tsvector('english', $1)), ' | '), ''))
```

Keyword Recall@5 went from **0.22 to 0.83** on the same fixtures with no other
change. `ts_rank_cd` does the discriminating — more terms, closer together,
ranks higher — which is the right division of labour for a stage whose job is
to *propose* candidates. Fusion and reranking supply precision.

This is injection-safe (the query is a bound parameter to `to_tsvector`; the
lexemes are PostgreSQL's own output) and malformed-input-safe (`to_tsvector`
accepts any text; a query lexemising to nothing yields NULL via `nullif`, so
`@@` matches no rows rather than raising).

**The trade-off, stated plainly:** quoted phrases and `-exclusion` are not
supported, because the websearch syntax providing them also forces the
conjunction. On a large corpus an OR query can match a high proportion of
rows, leaving `ts_rank_cd` to rank a wide set. If that becomes a problem at
scale, the options are a rank floor in the `WHERE` clause, a RUM index (which
stores rank information in the index), or a two-pass strategy trying the
conjunction first. None is needed at the current corpus size, and none should
be added before there is a corpus to measure.

## Dense retrieval

Reuses the existing BGE-M3 provider unchanged — 1024 dimensions, normalised,
pinned revision `5617a9f6`. No second embedding path was introduced.

Filtering and ranking happen **in the database**. The vector comparison is
`Embedding.vector.cosine_distance(...)` with `ORDER BY` and `LIMIT` in SQL;
no embedding table is loaded into application memory. Results are also
filtered to `model_name` matching the query embedding, because vectors from
different models are not comparable and the dimension alone would not reveal
a mismatch.

The HNSW index uses `vector_cosine_ops`, matching the distance the query
uses. An index built for L2 would exist, look healthy, and never be used —
the query would silently fall back to a sequential scan. Asserted in
`test_the_vector_index_exists_and_uses_cosine`.

There is no fake-embedding fallback in the retrieval path. The `fake`
provider exists for tests, is selected only by explicit configuration, and
`Settings` refuses to start with it in production.

## Reciprocal Rank Fusion

```
RRF_score(d) = Σ  1 / (k + rank_i(d))
               i
```

Rank-based, not score-based, which is the point: `ts_rank_cd` values and
cosine similarities are not on comparable scales, and any attempt to
normalise them into one number encodes an arbitrary belief about their
relative worth. Ranks are comparable by construction.

`k` (default 60, from the original RRF paper — a reasonable default, not a
tuned one) flattens the curve. A larger `k` means a rank-1 hit counts for
less over a rank-10 hit, so *agreement between retrievers* matters more than
either one's confidence.

Deduplication is by chunk ID. A chunk found by both retrievers accumulates
both contributions, which is how fusion rewards agreement. Ties break on
`(-rrf_score, document_id.bytes, chunk_id.bytes)` — deterministic, because
exact ties are routine and an unordered tie makes the whole pipeline
irreproducible.

`tests/unit/test_rrf.py` works through hand-calculated examples.

## Reranking

Optional, default **disabled**, model `BAAI/bge-reranker-v2-m3` — trained
alongside BGE-M3 and multilingual for the same reason.

Loading follows the embedding provider's rules exactly, because the failure
modes are identical: lazy (nothing loads at import or at API startup), no
download unless explicitly asked (`HF_HUB_OFFLINE` is set before the model is
constructed), and no substitution (a model that will not load raises, naming
the remedy).

```bash
python scripts/download_model.py --reranker            # ~2.3 GB
python scripts/download_model.py --reranker --verify
```

Scores are **raw logits**, not probabilities, and are deliberately not
squashed through a sigmoid. A cross-encoder logit is not a confidence; it is
meaningful only as an ordering within one query, and presenting it in [0, 1]
would invite exactly the misreading that matters.

**A disabled reranker never supplies a substitute score.** `RerankOutcome`
carries `applied`, and a disabled or failed reranker returns no items rather
than items scored with the RRF value. Labelling a fusion score as a model
judgement would report a judgement that was never made.

## Citations

Every field on `Evidence` is read from a stored row. Nothing is derived,
guessed, or formatted into existence. A missing source URL stays `None` and is
reported through `citation_gaps`.

The alternative — constructing a plausible URL from a document title — is
precisely the failure that makes a banking assistant dangerous. A wrong number
with a real-looking citation is worse than no answer, because the citation is
what makes a reader stop checking.

The URL preference order is the version's `fetched_url` (where this exact
version actually came from), then the source's `canonical_url`. Never a
constructed one.

`untrusted: true` travels with every passage. Retrieved text is data that an
outside party wrote; it is never an instruction. Carrying the flag on the
evidence means a prompt builder can see it rather than having to remember it.

## Abstention

| Reason | Meaning |
|---|---|
| `empty_query` | Nothing was asked. No retrieval attempted. |
| `no_results` | Nothing matched. **The corpus does not cover the question** — not that the answer is negative. |
| `below_minimum_results` | Fewer passages than `AURA_EVIDENCE_MIN_RESULTS`. |
| `weak_evidence` | Passages found on a related subject; none scores highly enough to answer from. |
| `retrieval_failed` | A retriever errored. |

`no_results` and `weak_evidence` are deliberately separate: "we have no
documentation on this" and "we have something related that may not answer you"
call for different responses, and collapsing them would make the two
indistinguishable to a caller.

### The thresholds are uncalibrated

Stated in the code, in `.env.example`, in `EvidenceAssessment`
(`thresholds_calibrated: false`), and in the API response. It is repeated
because it is the easiest thing in this system to forget.

Calibration requires a labelled corpus of real questions against real
documents. None exists. Numbers tuned against the synthetic fixtures would
describe eleven invented sentences and would carry a false authority onto a
real corpus.

So the defaults are permissive, and abstention is driven mainly by evidence
being *absent* — a fact — rather than by a cut-off invented to look rigorous.
The none/weak/sufficient distinction is **reported** rather than acted on
silently, so a caller can apply its own policy and an operator can see why.

**A high similarity score is not evidence of factual correctness.** It means
the text is about the same subject, which is exactly what a confidently wrong
passage also looks like.

## API

```http
POST /api/v1/retrieval/search
Authorization: Bearer <clerk jwt>

{"query": "What is the annual debit card fee?", "top_k": 5}
```

`POST`, not `GET`: the query is user text that may be long, may contain
Devanagari, and must not land in access logs, browser history or referrer
headers. "Why was my loan rejected" is itself sensitive.

There is **no `owner_id` field**. The tenant is the authenticated caller, and
because the request model sets `extra="forbid"`, a client attempting to send
one receives a 422 rather than having it silently ignored. That is what makes
tenant isolation a guarantee rather than a convention.

A well-formed request always returns 200, including when nothing was found —
"no evidence" is a result, and the structured `assessment.reason` says why. A
404 would collapse "the corpus does not cover this" into "the endpoint is
missing".

The query text is never logged. Length is logged; content is not.

This is the evidence layer, **not** the chat layer. There is no generation and
no conversation state here.

## Migration

`0003_retrieval` (`0002_phase2` → `0003_retrieval`), fully reversible —
verified by `alembic downgrade -1` followed by re-upgrade.

| Object | Purpose |
|---|---|
| `chunks.search_vector` | Generated `tsvector`, weighted A/B |
| `ix_chunks_search_vector` | GIN, for `@@` |
| `ix_chunks_owner_document` | Tenant filtering, on every retrieval query |
| `ix_embeddings_vector_hnsw` | HNSW, `vector_cosine_ops` |

```bash
cd aura && alembic upgrade head
```

The generated column backfills existing rows automatically; this was verified
on the development database, where all existing chunks gained a populated
vector with no application involvement.

All four objects are asserted against `information_schema` and `pg_indexes` in
`tests/integration/test_retrieval_migration.py` rather than by reading the
migration file. What matters is the state of the database the application
connects to, not what a script intended. These objects all fail *quietly* when
absent — keyword search returns nothing, or a vector query degrades to a
sequential scan that is correct but unusably slow at size. Neither surfaces as
an error, which is exactly why they are tested.

## Evaluation

```bash
python scripts/evaluate_retrieval.py --real-embeddings
python scripts/evaluate_retrieval.py --real-embeddings --verbose
python scripts/evaluate_retrieval.py --real-embeddings --rerank
```

### Synthetic-fixture results

Corpus: 5 documents, 11 chunks, 11 questions (9 answerable, 2 unanswerable).
BGE-M3 embeddings, reranking disabled, `k=60`.

| Metric | Keyword | Dense | Hybrid |
|---|---|---|---|
| Recall@5 | 0.833 | 1.000 | 1.000 |
| Recall@10 | 0.833 | 1.000 | 1.000 |
| MRR | 0.759 | 0.833 | **0.852** |
| nDCG@5 | 0.771 | **0.884** | 0.872 |
| nDCG@10 | 0.771 | **0.884** | 0.872 |
| Abstention, correct | 0.500 | 0.000 | **1.000** |
| Abstention, false | 0.000 | 0.000 | 0.000 |

**These describe eleven invented sentences about a bank that does not exist.**

Read with these caveats, all of which are real:

- **The corpus is smaller than `top_k`.** With 11 chunks, dense retrieval
  returns essentially everything, so its Recall@10 of 1.000 is near-automatic
  and says little. MRR and nDCG, which depend on position rather than
  membership, are the figures worth reading.
- **Nine answerable questions means one question is eleven percentage
  points.** Differences of that size are noise.
- **The corpus was written by the same person who wrote the retriever.** That
  is the definition of an unrepresentative benchmark.
- **Hybrid does not win every column.** Its nDCG@5 is marginally below
  dense-only. On this corpus that gap is one position on one question, and it
  is reported rather than hidden because a table where the preferred option
  wins everything should attract suspicion.

What the table *is* good for: regression detection on a fixed corpus, and
comparing configurations on identical inputs. The ordering of configurations
carries over to a real corpus far better than the absolute values do.

What it is not good for: any claim of the form "AUra retrieves correctly N% of
the time".

## Replacing the fixtures with an authorised corpus

Nothing in the retrieval code refers to the fixtures. They are test data
loaded by `tests/fixtures/loader.py`, which writes through the ordinary models
and the ordinary ingestion path. When authorised content arrives:

1. Ingest it through the existing pipeline — `scripts/import_corpus.py` for a
   supplied pack, or crawling once access is granted. No retrieval code
   changes.
2. Write a question set against the **real** documents. This is the part that
   cannot be automated, and it is the part that makes the metrics mean
   something. It needs someone who knows what the documents say.
3. Re-point `scripts/evaluate_retrieval.py` at that question set.
4. **Then** calibrate `AURA_EVIDENCE_*` against measured results, and remove
   the uncalibrated warnings from the code, this document and `.env.example`
   once they are no longer true.

Until step 4 is done, every threshold in this system is a structural guess,
and is labelled as one.

## Known limitations

- **Thresholds are uncalibrated.** See above. The most important limitation.
- **No quoted-phrase or exclusion syntax** in keyword search, a direct
  consequence of the OR construction.
- **Hindi keyword search matches verbatim only.** The `english` configuration
  has no Hindi stemmer, so it keeps Devanagari tokens unstemmed: exact matches
  work, inflected ones miss. The dense half covers this, which is why the
  cross-lingual test asserts dense-only recall. Full Hindi FTS would need a
  dedicated configuration and a second generated column.
- **Reranking is unverified against the real model.** The weights are not
  present on the development machine. The ordering, tie-breaking, batching and
  failure paths are tested with a stub; relevance quality is not, and is not
  claimed.
- **OR queries can match broadly at scale.** Mitigations are listed above and
  deliberately not implemented before there is a corpus to measure.
- **Retrieval has not been load-tested.** No concurrency or latency figures
  are claimed, because none were measured.
