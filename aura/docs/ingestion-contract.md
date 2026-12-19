# Ingestion Contract

How a stored file becomes chunks and vectors, and — more importantly — what
every possible outcome means.

---

## 1. The status model

Phase 0 found two failure modes that this design exists to prevent:

- Cook_GPT's OCR returned `""` when Tesseract was missing, so *an image with no
  text* and *an image the server could not read* were indistinguishable.
- `ingest_file` caught every exception and returned `"Processed file "` — a
  failure that reads like success (SEC-18).

So extraction has four outcomes, and they never collapse into one another:

| Status | Meaning | Re-processable? |
|---|---|---|
| `COMPLETED` | Text was extracted | — |
| `EMPTY` | File read fine; it genuinely has no text | No, nothing to get |
| `PROVIDER_UNAVAILABLE` | A capability is off or a binary is missing | **Yes**, once enabled |
| `FAILED` | Corrupt, unparseable, or no extractor | Only after fixing the file |

`EMPTY` is a fact about the document. `PROVIDER_UNAVAILABLE` is a fact about the
deployment. Merging them loses the one piece of information an operator needs:
whether re-running will help.

A `PROVIDER_UNAVAILABLE` document keeps its stored file precisely so it can be
re-processed later.

---

## 2. Extractor interface

```python
class Extractor(ABC):
    extensions: frozenset[str]                     # {".pdf"}

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult: ...
```

**Extractors must not raise for expected conditions.** A corrupt file, a missing
binary and a disabled provider are all *return values*. Only genuine bugs
propagate, and the pipeline converts those into `FAILED` with the exception
*type name* only — never a success-sounding string, never document content.

```python
@dataclass(frozen=True, slots=True)
class ExtractionResult:
    status: ExtractionStatus
    source_filename: str
    segments: tuple[TextSegment, ...] = ()
    warnings: tuple[ExtractionWarning, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None               # operator-facing; no content
```

### Segments carry provenance

```python
@dataclass(frozen=True, slots=True)
class TextSegment:
    text: str
    page_number: int | None = None
    section_title: str | None = None
    start_time_seconds: float | None = None
    end_time_seconds: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
```

One segment per PDF page, per CSV row-block, per transcript cue. Provenance is
captured at extraction time rather than reconstructed later, which is what makes
a chunk citable.

### Warnings are structured

`WarningCode` is an enum — `SCANNED_PAGE_NO_TEXT`, `OCR_UNAVAILABLE`,
`ASR_UNAVAILABLE`, `ENCODING_FALLBACK`, `MALFORMED_ROW`, `MISSING_BINARY`,
`NO_AUDIO_TRACK`, `TRUNCATED`, `PARTIAL_EXTRACTION`, and others. Warnings are
returned to the operator, not swallowed. A partially-extracted document says so.

---

## 3. Registered extractors

Built by `build_registry(settings, ocr=..., transcription=...)` per-settings
rather than as a module global, so tests inject providers without patching
imports.

| Extensions | Extractor | Status in Phase 1 |
|---|---|---|
| `.pdf` | `PDFExtractor` (pypdf, + OCR fallback per page) | Working; OCR fallback `PROVIDER_UNAVAILABLE` |
| `.txt`, `.md` | `TextExtractor` (charset-normalizer) | Working |
| `.csv` | `CSVExtractor` | Working |
| `.png`, `.jpg`, `.jpeg`, `.webp` | `ImageExtractor` (OCR) | **`PROVIDER_UNAVAILABLE`** — tesseract not installed |
| `.wav`, `.mp3`, `.m4a` | `AudioExtractor` (ASR) | `mock` provider only |
| `.mp4` | `VideoExtractor` (demux → ASR) | **`PROVIDER_UNAVAILABLE`** — `av` not installed |

### PDF specifics

Text is extracted per page, so `page_number` is real rather than estimated. A
page yielding no text emits `SCANNED_PAGE_NO_TEXT` and falls through to OCR; if
OCR is unavailable the page contributes a warning rather than silently
vanishing. A PDF where *every* page is scanned and OCR is off returns
`PROVIDER_UNAVAILABLE` — not `EMPTY`.

### Text specifics

Encoding is detected with charset-normalizer rather than assumed. A fallback
decode emits `ENCODING_FALLBACK`. Devanagari round-trips through the full
pipeline, and there is a test for it — Hindi content is a product requirement,
not an edge case.

### CSV specifics

Rows are grouped into blocks with the header repeated per block, so a chunk
drawn from the middle of a table still knows its column names. Malformed rows
emit `MALFORMED_ROW` and are skipped; they do not abort the file.

---

## 4. Chunking

```python
@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    chunk_size: int = 1200          # AURA_CHUNK_SIZE
    chunk_overlap: int = 150        # AURA_CHUNK_OVERLAP
    min_chunk_chars: int = 50       # AURA_CHUNK_MIN_CHARS
    separators: tuple[str, ...] = DEFAULT_SEPARATORS
```

`chunk_overlap >= chunk_size` raises at construction — the window would never
advance.

Separators are tried in order, so a chunk breaks at a paragraph if it can, a
sentence if it must, and mid-word only as a last resort:

```
"\n\n"  "\n"  "। "  ". "  "! "  "? "  "; "  ", "  " "  ""
```

`। ` (Devanagari danda) sits with the sentence terminators deliberately — it is
the sentence end in Hindi, and without it Hindi text falls through to
word-splitting.

### Two guarantees, both tested

**Determinism.** Identical input and config produce byte-identical chunks. No
randomness, no dict-ordering dependence, no time or UUID in a boundary decision.
Re-ingesting must not silently move chunk boundaries, or embeddings drift
against vectors already stored.

**Provenance preservation.** Page number, section title and timestamps flow from
`TextSegment` onto every chunk derived from it.

**Segments are never merged across provenance boundaries.** Two short PDF pages
do not share a chunk, because a chunk spanning pages 6 and 7 cannot honestly
claim either number. That costs some chunk-count efficiency and buys citation
correctness — the right trade for an evidence-backed assistant.

---

## 5. Transcription (ASR)

```python
class TranscriptionProvider(ABC):
    name: str
    def transcribe(self, path: Path, *, language: str | None) -> TranscriptionResult: ...
```

| Provider | `AURA_ASR_PROVIDER` | State |
|---|---|---|
| Disabled | `disabled` (default) | Returns `PROVIDER_UNAVAILABLE` |
| Mock | `mock` | Deterministic fixed cues. **Test-only** |
| Local Whisper | `local_whisper` | Implemented; requires the `asr-local` extra. **Never executed in Phase 1** |

The registry raises `ProviderNotApprovedError` for any provider not on the
approved list. **No external ASR provider is reachable from this codebase.**

The Google unauthenticated Web Speech endpoint that Phase 0 found in Cook_GPT
(SEC-07) is not used, not configurable, and not reachable. Reasons and the
approval criteria are in [provider-decisions.md](provider-decisions.md).

`mock` is named `mock`. It is not presented as transcription, and no test treats
its output as evidence that transcription works.

---

## 6. Embeddings

```python
class EmbeddingProvider(ABC):
    def embed_documents(self, texts: list[str]) -> EmbeddingBatch: ...
    def embed_query(self, text: str) -> list[float]: ...
```

`EmbeddingBatch` carries `vectors`, `model_name`, `model_revision`, `dimension`
and `normalized` — all persisted, so a stored vector always records which model
produced it. Phase 0 SEC-13 found a 384/768 dimension mismatch between code and
config that nothing caught; here the dimension travels with the data and the
database enforces it.

| Provider | `AURA_EMBEDDING_PROVIDER` | State |
|---|---|---|
| Fake | `fake` (default) | Deterministic hash-derived 1024-d unit vectors. **Test-only; no semantic meaning** |
| BGE-M3 | `bge_m3` | Implemented; requires the `embeddings-local` extra (~2.2 GB download). **Never executed in Phase 1** |

Both emit **1024** dimensions — the native BGE-M3 dense width. The database
column is `vector(1024)` with `CHECK (dimension = 1024)`, so a mismatched
vector is rejected by Postgres, not just by application code.

The fake provider is named `fake` for the same reason `mock` is named `mock`.
It proves the plumbing — 1024-d vectors written to and read from pgvector,
distance search executing — and nothing about retrieval quality.

---

## 7. Pipeline

```python
IngestionPipeline(
    session=..., storage=..., registry=..., embedder=..., settings=...
).process(document_id, owner_id) -> IngestionOutcome
```

Scoped by `owner_id` like every other data path: the pipeline cannot be pointed
at another tenant's document.

```
EXTRACTING
   ├─ PROVIDER_UNAVAILABLE ─▶ status PROVIDER_UNAVAILABLE, file kept
   ├─ FAILED               ─▶ status FAILED, error recorded
   ├─ EMPTY / no segments  ─▶ status COMPLETED, 0 chunks, reason recorded
   └─ COMPLETED
         CHUNKING
           ├─ 0 chunks ─▶ COMPLETED, reason recorded
           └─ EMBEDDING
                 ├─ EmbeddingError ─▶ FAILED, chunks KEPT
                 └─ COMPLETED  (chunks + embeddings persisted)
```

On an embedding failure the chunks are deliberately kept: they are valid, and
re-embedding later is far cheaper than re-extracting. The status records that
embeddings are missing.

`IngestionOutcome` reports `chunks_created` and `embeddings_created` as actual
counts. Every terminal path sets an accurate status. There is no path that
reports success for work that did not happen.

### Queued, not inline

Phase 0 flagged synchronous ingestion as a real problem — a long video blocks a
worker for its duration — and Phase 2 fixed it. The structure was already
queue-shaped: `process()` takes a document ID and does everything behind one
call, so moving it onto a worker changed the caller, not the pipeline.

The upload route now **stores, records and enqueues**: it does not parse, and
it returns a job identifier with a `pending` status, saying plainly when
dispatch failed. `job_queue` defaults to `celery`; `inline` still exists for
local development and is refused in production by `Settings` validation.

---

## 8. What is proven, and what is not

Executed and passing:

- PDF, TXT, CSV extraction with correct page/section provenance
- Devanagari through extraction → chunking → embedding → pgvector → retrieval by distance
- Deterministic chunking; provenance preserved onto chunks
- OCR and ASR returning `PROVIDER_UNAVAILABLE`, distinct from `EMPTY`
- 1024-d vectors stored in and read back from `vector(1024)`
- Wrong-dimension vectors rejected
- Embedding failure leaves chunks intact and the document `FAILED`

Not exercised:

- Real BGE-M3 (model never downloaded or loaded)
- Real Whisper transcription
- Real OCR (tesseract binary absent)
- Video demux (`av` not installed)
- Any retrieval quality measure

Nothing in this document describes a capability as working on the basis that its
code exists.
