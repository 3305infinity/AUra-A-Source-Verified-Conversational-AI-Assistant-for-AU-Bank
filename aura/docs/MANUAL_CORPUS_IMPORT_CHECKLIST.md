# Manual corpus import — the complete checklist

**Read this if the AU Bank corpus needs to grow.** It is the single path from
"nothing is indexed" to "the assistant cites an authorised AU Bank document",
and every command in it has been run against this repository.

## Why this is manual

`www.au.bank.in` returns **HTTP 403** to this repository's HTTP client on most
paths. The crawler is correct and the site refuses it. Project rule: on a
host's first 403, "Just a moment", or challenge page, we stop on that host —
no retry, no user-agent change, no proxy, no cookies from anyone's browser, no
challenge solving. That rule is not negotiable and is the reason a person with
a browser has to fetch these files.

What the machine *did* establish: one successful request to
`https://www.au.bank.in/service-fee` returned 200 and its HTML listed **277
PDF links**, all on `www.au.bank.in` — a domain already on the approved
allowlist, so no new domain approval is needed for any of them. The next
request, to `/fincare-service-fee`, returned 403 and
`scripts/find_pdf_links.mjs` halted itself.

## Is there an organiser-supplied corpus?

**No file in this repository is one.** A search across the whole tree for
HackerEarth resources, `.docx` attachments, or a problem-statement bundle
returned nothing. If the organiser supplies an authorised corpus by any
channel, it imports through exactly the same route below — drop the files into
`var/supplied/pack-01/`, name them per the manifest, and run steps 3–6.
**Do not assume a resource document contains a corpus without opening it.**

## What must never happen

- **Never create a substitute document.** Do not type out a fee table, do not
  reconstruct a rate from memory, do not export an AI-written "sample"
  schedule of charges. An empty corpus producing an honest abstention is a
  correct system. A corpus with one invented figure is a broken one.
- **Never promote a synthetic fixture.** The Testbank / Example Bank fixtures
  exist for tests. In submission mode they are excluded from retrieval, and
  they must never be imported as AU Bank content.
- **Never edit, crop, merge or re-export a downloaded PDF.** It is the
  evidence.

---

# Priority order

Work top-down. Each tier is independently useful — stopping after tier 1 still
improves the demo.

| Tier | Subject | Why it is this high | Where it comes from |
|---|---|---|---|
| **1** | **General fees and service charges** | Already imported. The two documents the demo's working answer cites. | `01`, `02` below — **done** |
| **2** | **Savings accounts** | The consolidated schedule of charges answers minimum balance, shortfall penalty and most "what does X cost" questions at once. | `e01`, `e02`, `e03`, pages `15`–`21`, `27` |
| **3** | **Debit card charges** | Small document, high question volume (annual fee, replacement, ATM limits). | `e04`, pages `46`, `47` |
| **4** | **Credit card charges** | The demo's headline question. **Partly blocked** — see below. | pages `06`–`14`, MITC `08` |
| **5** | **Personal loan eligibility and charges** | Pairs with the EMI calculator: the calculator does the arithmetic, the document supplies eligibility and the processing fee. | `e05`, page `38` |
| **6** | **Fixed deposits** | Rate tables and premature-withdrawal penalties. | pages `28`, `29`, `32`–`37` |

### The credit-card blocker, stated honestly

Every credit-card page on the site returns 403 to our client, and no
credit-card charge PDF appeared among the 277 links readable from
`/service-fee`. Tier 4 therefore has **no machine-readable URL list** — it has
to come from a browser, from the pages listed as `06`–`14` and `08` in
[`PAGES_TO_SAVE.md`](PAGES_TO_SAVE.md), saved as PDF by hand. Until that
happens, the question *"What is the late payment charge on a credit card?"*
will correctly abstain, and the demo should present that as a feature, not
paper over it.

---

# Part A — Collect the files

## A1. Direct PDFs (fast, preferred)

Fifteen official PDFs with their real URLs are listed in
[`MANUAL_DOWNLOADS.md`](MANUAL_DOWNLOADS.md), including the full savings,
debit-card and personal-loan schedules of charges. Each row gives the document
title, its **own** address taken from the page's HTML (nothing constructed),
and the target filename the scripts expect.

The five that matter most, in priority order:

| Target filename | Document | Tier |
|---|---|---|
| `e01-savings-soc-en.pdf` | Savings accounts — consolidated schedule of charges (English) | 2 |
| `e02-casa-service-fee.pdf` | CASA service fee | 2 |
| `e03-savings-soc-hindi.pdf` | Savings accounts — consolidated SOC (Hindi) — *also the only real-content Hindi demo material* | 2 |
| `e04-debit-card-soc.pdf` | Debit card schedule of charges | 3 |
| `e05-personal-loan-soc.pdf` | Personal loan schedule of charges | 5 |

**Steps:**

1. Open the link in Chrome, signed out.
2. `Ctrl+S` → save to your Downloads folder. **Do not rename it.** The helper
   matches on the link's original filename, never on "newest file".
3. Repeat for as many as you want. Skipping one simply leaves that subject
   unanswerable.
4. Then:

   ```bash
   cd aura
   .venv/Scripts/python.exe scripts/pack_helper.py --collect
   ```

   It moves each matched PDF into `var/supplied/pack-01/` under the target
   name, rejects a 0-byte file, an image-only scan and anything under 200
   characters of extractable text, and appends the row to
   `var/supplied/pack-01/extras.csv` without ever rewriting a row you edited
   by hand.

   It prints `collected N / already N / rejected N / missing N`. **`missing`
   is not an error** — it is the count you have not downloaded yet.

   **`rejected … no extractable text -- an image-only scan` is the one to pay
   attention to.** On the 20 Dec run, **13 of 22** downloaded AU Bank PDFs
   were image-only scans: 5-page documents with zero extractable characters.
   OCR is disabled (`GET /health/ready` → `ocr: disabled`), so those files
   cannot be used at all — not partially, not degraded. The rejection is
   correct and must not be overridden.

   This is worth knowing before you spend an hour downloading: **a large share
   of AU Bank's published charge PDFs are scans.** Verify one before
   collecting its whole family:

   ```bash
   .venv/Scripts/python.exe -I -c "from pypdf import PdfReader; import sys; r=PdfReader(sys.argv[1]); print(sum(len((p.extract_text() or '').strip()) for p in r.pages), 'chars')" "path/to/file.pdf"
   ```

   Zero characters means skip it. The consolidated schedules of charges (the
   `Consolidated-SOC-*` and `consolidated-SOC-*` family) do carry text and are
   the highest-value documents available.

   Point it elsewhere if your browser saves somewhere unusual:

   ```bash
   .venv/Scripts/python.exe scripts/pack_helper.py --collect --downloads "C:/Users/<you>/Downloads"
   ```

## A2. HTML pages saved as PDF (for anything without its own PDF)

Fifty pages with exact target filenames are listed in
[`PAGES_TO_SAVE.md`](PAGES_TO_SAVE.md). Use this for **tier 4 (credit cards)**
and for product pages that carry eligibility text rather than a fee table.

```bash
mkdir -p var/supplied/pack-01
```

1. Open the URL in Chrome, signed out.
2. **Let the page finish loading.** Fee and rate tables render late; a PDF
   taken too early loses them silently.
3. `Ctrl+P` → Destination **Save as PDF**.
4. More settings → **uncheck "Headers and footers"**; leave **"Background
   graphics" on**, or table shading vanishes and columns run together.
5. A4, scale Default.
6. Save into `var/supplied/pack-01/` under the **exact** target filename from
   the list. `build_manifest.py` matches on the `NN-` prefix and slug and
   refuses to guess.

If a page offers an official PDF, take that instead of printing the page —
a publisher's own document is better evidence than a print of the page linking
to it — and still save it under the target filename.

## A2b. A PDF that is not on either list

If you have downloaded an AU Bank PDF that neither `MANUAL_DOWNLOADS.md` nor
`PAGES_TO_SAVE.md` names, **do not guess its URL**. The citation is the URL,
and a guessed one is a fabricated source.

There is an honest way to recover it. `var/supplied/pdf-links.json` holds all
277 `.pdf` anchors read out of `/service-fee`'s own HTML, each with its parent
page. Match by filename:

```bash
.venv/Scripts/python.exe -I - <<'PY' "AU-Some-Document.pdf"
import json, sys, urllib.parse
name = sys.argv[1]
for link in json.load(open('var/supplied/pdf-links.json')):
    if urllib.parse.unquote(link['pdf'].rsplit('/', 1)[-1]) == name:
        print(link['pdf'], '\n  linked from', link['parent_page'])
        break
else:
    print('No recorded link for', name, '— do not import it.')
PY
```

A hit gives you the document's real address. Copy the file into the pack under
an `eNN-` name, add a row to `extras.csv` with that URL, and continue from B1.
**A miss means the file has no provenance we can stand behind — leave it out.**

This is how `e16` and `e17` entered the corpus on 20 Dec.

## A3. Record effective dates (optional, but it is what makes a citation sharp)

`var/supplied/pack-01/effective_dates.csv`, one row per file:

```csv
# filename,effective_date (YYYY-MM-DD) — read it off the document itself
01-service-fee-schedule-of-charges.pdf,2026-04-05
e01-savings-soc-en.pdf,2026-04-05
```

Take the date **from the document's own text**. Do not infer it from the
download date, and leave the row out if the document does not state one.

---

# Part B — Import

All of Part B assumes the stack is up in submission mode:

```bash
cd aura
AURA_CORPUS_MODE=submission ./scripts/dev_up.sh
```

The banner must print `Corpus mode submission`. If it does not, stop — an
import into the wrong mode mixes the corpus with test fixtures.

Every script below authenticates with the local test-override identity. Set it
once per shell. **These lines read the values into variables and never print
them; do not echo them, and do not paste them into a report.**

```bash
SEC=$(grep -m1 '^AURA_AUTH_TEST_OVERRIDE_SECRET=' .env | cut -d= -f2-)
ADM=$(grep -m1 '^AURA_ADMIN_SUBJECTS=' .env | cut -d= -f2-)
FIRST=${ADM%%,*}; ISS=${FIRST%%|*}; SUB=${FIRST#*|}
export AURA_TEST_SECRET="$SEC" AURA_TEST_IDENTITY="$SUB" AURA_TEST_ISSUER="$ISS"
```

## B1. Build the manifest

```bash
.venv/Scripts/python.exe scripts/build_manifest.py --pack var/supplied/pack-01
```

What it does: pairs every file in the pack with the URL it came from, folds in
`effective_dates.csv` and `extras.csv`, and **checks each extras URL against
the server's own allowlist** (`config/approved_sources.yaml`, loaded through
`app.services.ingestion.web.allowlist` — not a second copy of the rule).

Reading the output:

- `matched` — will be imported.
- `rejected` — a filename the script could not pair with a URL. **Rename the
  file to the exact target name; do not force it through.**
- `blocked` — the URL's domain is not approved. The file is excluded and no
  request is ever sent for it. Do not add a domain to make it pass.
- **Exit status 1 when anything is rejected or blocked.** That is the gate;
  fix the cause rather than ignoring the status.

Output: `var/supplied/pack-01/manifest.csv`.

## B2. Register and approve the extra PDFs

Only needed if `extras.csv` has rows — i.e. if you used A1.

```bash
.venv/Scripts/python.exe scripts/register_extras.py --pack var/supplied/pack-01 --dry-run
.venv/Scripts/python.exe scripts/register_extras.py --pack var/supplied/pack-01
```

Each PDF gets its own source record (`source_type=pdf_publication`, its own
canonical URL), then an approval with `crawl_enabled: false` — these are
documents we hold, not pages we will re-fetch. A source that already exists
returns 409 and is resolved rather than duplicated. **Any URL not already on
the server allowlist is refused and nothing is sent for it.**

Run `--dry-run` first and read what it intends to register. Always.

## B3. Import

```bash
.venv/Scripts/python.exe scripts/import_corpus.py \
  --pack var/supplied/pack-01 \
  --manifest var/supplied/pack-01/manifest.csv \
  --supplied-by "manual-download-2026-12-20" \
  --dry-run

.venv/Scripts/python.exe scripts/import_corpus.py \
  --pack var/supplied/pack-01 \
  --manifest var/supplied/pack-01/manifest.csv \
  --supplied-by "manual-download-2026-12-20"
```

Per file it reports `imported`, `unchanged` (identical content hash — already
there) or `failed`. Upload hands off to Celery; extraction, chunking,
chrome-stripping and embedding happen in the worker.

### Three failure modes that have actually bitten us

**`413 Request body is too large.`** — fixed on 20 Dec 2026, recorded here
because the symptom is so misleading. The 1 MB ceiling on JSON bodies was
being applied to this route, which has its own 25 MB limit; a 4.3 MB schedule
of charges was refused before the route that would have accepted it was ever
reached. If this returns, check the upload exemption in
`apps/api/app/main.py::request_context` — it must match `/import` as well as
`/documents`.

**"The stored file is missing."** — the Celery worker was started from the
wrong directory. `AURA_STORAGE_ROOT=./var/storage` is relative. The worker
**must** start from the repo root:

```bash
cd aura
PYTHONPATH=apps/api .venv/Scripts/python.exe -m celery -A app.worker.celery_app worker -l info -P solo
```

Also check no stale worker from an earlier day is still consuming the queue —
one silently ate tasks for hours:

```bash
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { \$_.CommandLine -like '*celery*' } | Select-Object ProcessId, CreationDate"
```

**`unchanged` for a file you know changed** — a `source_versions` row survived
a document deletion. Use the purpose-built script rather than touching the
database:

```bash
.venv/Scripts/python.exe scripts/reprocess_document.py --document-id <id>
```

## B4. Wait for processing, then check corpus state

```bash
curl -s localhost:8000/api/v1/corpus/status
```

Expect `state: ready` and `authorised_documents` / `authorised_chunks` to have
grown. `provisional_*` counts documents awaiting approval; they are not
retrievable. If `state` is `awaiting_content`, nothing approved is indexed yet.

---

# Part C — Verify, before you believe it

## C1. The documents are approved, active and chunked

```bash
docker exec aura-postgres psql -U aura -d aura -c "
SELECT d.id, d.title, d.processing_status, s.approval_status, s.is_active,
       (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunks
FROM documents d JOIN sources s ON s.id = d.source_id
ORDER BY d.created_at DESC;"
```

The psql user is **`aura`**, not `postgres`.

Every row you expect to be answerable must read `processing_status=completed`,
`approval_status=approved`, `is_active=true`, and `chunks > 0`. A document with
0 chunks was accepted and then extracted to nothing — usually a scanned PDF.
OCR is disabled (`GET /health/ready` reports `ocr: disabled`), so a scan
cannot be used. Find a text PDF of the same document instead.

## C2. Submission mode is really isolating

In the UI at <http://localhost:5173>, ask a question that names the synthetic
fixture bank explicitly — the fixtures use an invented bank name, so a
question using it can only be answered from them.

The answer must be `insufficient_evidence`, and no fixture sentence may appear
anywhere in the response. If any does, **stop**: the stack is not in
submission mode, and nothing may be recorded or demonstrated until it is.

The automated form of the same check:

```bash
.venv/Scripts/python.exe -m pytest tests/integration/test_corpus_isolation.py -q
```

## C3. Prove each answer cites the right source

This is the step that decides whether the import is actually usable. For each
tier you imported, ask a question whose answer is in that document, and check
**four** things in the response — not just that text appeared:

1. `status` is `completed` (not `insufficient_evidence`).
2. Every claim carries a citation. `claims[].citations` is non-empty for all.
3. Each citation's `source_url` is the AU Bank URL the document came from —
   the real one, not a parent page.
4. The figure in the claim **appears verbatim in the cited chunk**. Open the
   source panel in the UI and read it. The verifier enforces this, but read it
   once yourself after an import; it is the only check that catches a
   correctly-cited claim pointing at the wrong document.

Questions to use per tier:

| Tier | Question | Must cite |
|---|---|---|
| 1 | `From when is the revised service fee applicable?` | `/service-fee`, `/fincare-service-fee` |
| 2 | `What is the minimum balance for a savings account?` | `e01-savings-soc-en.pdf` |
| 3 | `What is the debit card annual fee?` | `e04-debit-card-soc.pdf` |
| 4 | `What is the late payment charge on a credit card?` | a credit-card SOC or MITC |
| 5 | `What is the processing fee on a personal loan?` | `e05-personal-loan-soc.pdf` |
| 6 | `What is the penalty for premature FD withdrawal?` | the FD page or rate table |

Record the result honestly. A tier that still abstains after import has not
been delivered, whatever the file count says.

## C4. Nothing regressed

```bash
.venv/Scripts/python.exe -m pytest tests/integration/test_corpus_isolation.py -q
.venv/Scripts/python.exe -m pytest tests/integration/test_answer_service.py -q
```

---

# Quick reference — the whole sequence

```bash
cd aura
AURA_CORPUS_MODE=submission ./scripts/dev_up.sh

SEC=$(grep -m1 '^AURA_AUTH_TEST_OVERRIDE_SECRET=' .env | cut -d= -f2-)
ADM=$(grep -m1 '^AURA_ADMIN_SUBJECTS=' .env | cut -d= -f2-)
FIRST=${ADM%%,*}; ISS=${FIRST%%|*}; SUB=${FIRST#*|}
export AURA_TEST_SECRET="$SEC" AURA_TEST_IDENTITY="$SUB" AURA_TEST_ISSUER="$ISS"

# ... download PDFs in a browser first ...
.venv/Scripts/python.exe scripts/pack_helper.py --collect
.venv/Scripts/python.exe scripts/build_manifest.py --pack var/supplied/pack-01
.venv/Scripts/python.exe scripts/register_extras.py --pack var/supplied/pack-01 --dry-run
.venv/Scripts/python.exe scripts/register_extras.py --pack var/supplied/pack-01
.venv/Scripts/python.exe scripts/import_corpus.py --pack var/supplied/pack-01 \
    --manifest var/supplied/pack-01/manifest.csv --supplied-by "manual-2026-12-20"
curl -s localhost:8000/api/v1/corpus/status
```

Then Part C. Do not skip Part C.
