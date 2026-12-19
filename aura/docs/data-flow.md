# Data ingestion and retrieval flow

Two pipelines, drawn end to end. The first turns a URL or an uploaded file into
searchable chunks; the second turns a question into a cited answer. They meet at
exactly one place — the `chunks` table — and the gate that stands between them is
the same gate in both directions.

Companion to [architecture.md](architecture.md), which draws the components.
This file draws the *data*. Where a box names a module, that module exists at
the path given; where a box names a state, it is a value of the enum named.

---

## 1. Ingestion — URL or file to chunk

```
                      ┌───────────────── DISCOVERY ─────────────────┐
                      │                                             │
  robots.txt ───▶ web/robots.py ──┐                                 │
                                  │  crawl permitted?               │
  /sitemap.xml ──▶ discovery/sitemap.py ──┐                         │
                                          │                         │
  page links ───▶ discovery/links.py ─────┼──▶ URL inventory        │
                                          │    (crawl_urls table)   │
                                          │                         │
                      discovery/classify.py                         │
                        ├─ in scope?   (web/allowlist.py)            │
                        ├─ excluded?   (login, customer-specific,    │
                        │               query-string noise)          │
                        ├─ duplicate?  (canonical URL, web/urls.py)  │
                        └─ redirect?   (resolved, every hop          │
                                        re-checked)                  │
                      └─────────────────────┬───────────────────────┘
                                            │
                                   status = DISCOVERED
                                            │
                              ┌─────────────▼─────────────┐
                              │  HUMAN APPROVAL           │
                              │  admin marks a source     │
                              │  APPROVED. Nothing is     │
                              │  fetched before this.     │
                              └─────────────┬─────────────┘
                                            │
                      ┌─────────────────────▼─────────────────────┐
                      │ FETCH  web/fetcher.py                     │
                      │  · SSRF policy re-checked per hop         │
                      │  · rate-paced (web/pacing.py)             │
                      │  · ETag / Last-Modified sent              │
                      └───────┬───────────────────────┬───────────┘
                              │ 200                   │ 403 / 5xx / timeout
                              │                       │
                              │                       ▼
                              │            failure recorded on the
                              │            refresh run; URL stays in
                              │            the inventory; NOTHING is
                              │            indexed and nothing is
                              │            reported as indexed.
                              │            ◀── AU Bank is here today.
                              │                See §4 and docs/corpus.md.
                              ▼
   upload ──▶ POST /documents ──▶ Document row (PENDING)
   (see architecture.md, "Upload lifecycle")
                              │
                              ▼
            ┌─────────────────────────────────────────┐
            │ EXTRACT   ingestion/registry.py          │
            │   → extractors/{pdf,html,docx,txt,…}     │
            │   → media.py / ocr.py / transcription/   │
            └──────────────────┬──────────────────────┘
                               │ text + per-span metadata
                               ▼
            ┌─────────────────────────────────────────┐
            │ NORMALISE  ingestion/normalization.py    │
            │   Unicode NFC, whitespace, Devanagari    │
            │   preserved byte for byte                │
            └──────────────────┬──────────────────────┘
                               ▼
            ┌─────────────────────────────────────────┐
            │ VERSION + CHANGE DETECT                  │
            │   ingestion/versioning.py  → version n+1 │
            │   ingestion/changes.py     → content     │
            │     hash unchanged ⇒ stop here, no       │
            │     re-embed, refresh run records        │
            │     "unchanged"                          │
            └──────────────────┬──────────────────────┘
                               ▼
            ┌─────────────────────────────────────────┐
            │ CHUNK   ingestion/chunking.py            │
            │   overlap snapped to a word boundary     │
            │   (a mid-word split is what produced     │
            │    "nk waives…" in older chunks — see    │
            │    answers/presentation.py)              │
            └──────────────────┬──────────────────────┘
                               ▼
            ┌─────────────────────────────────────────┐
            │ EMBED   services/embeddings              │
            │   BAAI/bge-m3, 1024-d, L2-normalised,    │
            │   CPU. Weights are never downloaded at   │
            │   API startup.                           │
            └──────────────────┬──────────────────────┘
                               ▼
                    INSERT chunks + embeddings
                    Document status = COMPLETED
```

Scheduled refresh re-enters at FETCH every 24 hours
(`ingestion/refresh.py`, Celery beat); an admin can trigger the same run by
hand. Either way a removed or now-unavailable source is marked, not deleted,
and its chunks stop being visible rather than being destroyed.

---

## 2. Retrieval — question to cited answer

```
   POST /api/v1/assistant/messages          (or /conversations/{id}/messages)
             │
             ▼
   ┌──────────────────────────────────────────────────────┐
   │ UNDERSTAND   assistant/graph.py (langgraph)          │
   │   multilingual.py  → en | hi | hi-latn               │
   │   intent.py        → faq | emi | fd | comparison |   │
   │                      handoff | out_of_scope          │
   │   history.py       → referents, from prior USER      │
   │                      turns only, owner-scoped query  │
   │   parse.py         → numbers the user actually typed │
   └───────────────┬──────────────────────────────────────┘
                   │
      ┌────────────┴────────────┐
      │                         │
      ▼                         ▼
 CALCULATOR path          RETRIEVAL path
 assistant/calculators    │
   Decimal arithmetic,    │
   no model, no corpus.   │
   Missing input ⇒        │
   needs_input, never     │
   a default rate.        │
   (§D)                   │
                          ▼
   ┌──────────────────────────────────────────────────────┐
   │ RETRIEVE   retrieval/service.py                      │
   │                                                      │
   │   keyword.py  ──┐                                    │
   │   (Postgres FTS)│                                    │
   │                 ├──▶ fusion.py (RRF) ──▶ rerank/     │
   │   dense.py    ──┘                        (disabled)  │
   │   (pgvector, cosine)                                 │
   │                                                      │
   │   BOTH branches are filtered in SQL by               │
   │   retrieval/filters.py :: visible_chunk_predicate    │
   │     · source APPROVED                                │
   │     · owner-scoped                                   │
   │     · in submission mode, reserved test domains      │
   │       excluded (_not_a_reserved_test_domain)         │
   │   ◀── THE GATE. Hydration re-applies it after        │
   │       fusion, so it is enforced twice. See §3.       │
   └───────────────┬──────────────────────────────────────┘
                   │ chunks, or none
                   ▼
   ┌──────────────────────────────────────────────────────┐
   │ IS THE EVIDENCE ENOUGH?   retrieval/evidence.py      │
   │   nothing visible ──▶ CORPUS_EMPTY, honest empty     │
   │   too weak        ──▶ EVIDENCE_TOO_WEAK, refuse      │
   └───────────────┬──────────────────────────────────────┘
                   │ sufficient
                   ▼
   ┌──────────────────────────────────────────────────────┐
   │ ANSWER   answers/service.py                          │
   │   providers/extractive  ← the shipped provider:      │
   │     quotes sentences, composes nothing               │
   │   providers/bedrock     ← exists, NOT enabled,       │
   │     never invoked (docs/limitations-and-disclosure)  │
   │                                                      │
   │   then, per claim:                                   │
   │     grounding.py  claim ⊆ a cited chunk?             │
   │     facts.py      every number present in it?        │
   │     entailment.py no unsupported inference?          │
   │     conflicts.py  do approved sources disagree?      │
   │     sanitise.py   strip instructions found in the    │
   │                   retrieved text (injection)         │
   │     harm.py / scope.py / credentials.py              │
   │   a claim failing any check is DISCARDED, not        │
   │   softened.                                          │
   └───────────────┬──────────────────────────────────────┘
                   ▼
   ┌──────────────────────────────────────────────────────┐
   │ PRESENT   answers/presentation.py                    │
   │   layout only — separators and indicators.           │
   │   Never rewrites a claim:                            │
   │     is_truncated        → "[…continues in the        │
   │                           source]"                   │
   │     begins_mid_sentence → "[the source sentence      │
   │                           starts earlier…]"          │
   │     is_table_row        → kept in one block          │
   └───────────────┬──────────────────────────────────────┘
                   ▼
          persist USER + ASSISTANT messages
          (conversations/turns.py)
                   │
                   ▼
   ┌──────────────────────────────────────────────────────┐
   │ RE-VALIDATE ON EVERY READ                            │
   │   conversations/revalidation.py                      │
   │                                                      │
   │   A stored answer is a snapshot taken under the      │
   │   policy of its day. Before any stored turn is       │
   │   served — on reload, thread switch, or idempotent   │
   │   replay — every chunk it cites is re-checked        │
   │   through visible_chunk_ids(), which calls THE SAME  │
   │   visible_chunk_predicate as retrieval.              │
   │                                                      │
   │     all cited chunks visible   → SUPPORTED           │
   │     some gone                  → PARTIALLY_WITHHELD  │
   │     all gone / unreadable      → WITHHELD:           │
   │          response dropped, content replaced by       │
   │          EVIDENCE_WITHDRAWN, question preserved      │
   │                                                      │
   │   ◀── This is why a synthetic answer stored in       │
   │       development mode cannot reappear in            │
   │       submission mode. (§A)                          │
   └──────────────────────────────────────────────────────┘
```

---

## 3. The one gate, stated once

`visible_chunk_predicate` in `retrieval/filters.py` is called by:

| Caller | Path |
|---|---|
| Keyword search | `retrieval/keyword.py:124` |
| Dense search | `retrieval/dense.py:153` |
| Chunk hydration (text + citation metadata) | `retrieval/service.py:296` |
| "Is this tenant's corpus empty?" | `retrieval/service.py:139` |
| Conversation replay | `conversations/revalidation.py:110` |

Product discovery and comparison reach chunks only through
`retrieval/service.py`, so they inherit rows 3 and 4 rather than holding a
query of their own; `retrieval/evidence.py` scores candidates that have already
passed the gate and never issues a chunk query itself.

There is no sixth path that reaches a chunk without it. That is the property
the §A regression tests assert — `tests/integration/test_conversation_replay.py`
has a class dedicated to it — rather than a property the code merely hopes for.

---

## 4. Where the AU Bank half of this diagram stops

Discovery runs and produces a real inventory. Counted from the live database
on 19 Dec 2026:

| | |
|---|---|
| URLs discovered | 3,394 |
| Classified in scope (`inclusion = INCLUDED`) | 820 |
| Classified out of scope (`EXCLUDED`) | 2,574 |
| AU Bank sources approved | 195 |
| Fetch attempts made | 5 |
| Fetches that succeeded | **0** |
| HTTP status returned | **403 on all 5** |

Attempts stopped at 5 deliberately. Retrying a WAF block 820 times is both
pointless and the kind of traffic that gets a crawler treated as an attack;
the policy is to stop and report, not to hammer.

The cause is bot management keyed on TLS fingerprint: `curl` receives 200 and
`httpx` receives 403 for byte-identical headers. `robots.txt` permits the
crawl; the block is not a robots decision. Working around it would mean
impersonating another client's TLS fingerprint, which is out of bounds and has
not been attempted.

So: **0 AU Bank documents are extracted, chunked, embedded or indexed.** Boxes
from EXTRACT onward have been exercised only by uploaded files and by clearly
labelled non-banking test fixtures. The authorised-content import path
(`ingestion/importing.py`) exists for the day the organisers supply the corpus
directly, and is the step that needs a human.

Nothing in this repository claims AU Bank content has been crawled or indexed,
and no evaluation figure in it describes AU Bank answer accuracy.
See [corpus.md](corpus.md) and
[limitations-and-disclosure.md](limitations-and-disclosure.md).
