# AU Bank knowledge corpus

> **Updated 2026-12-18.** The full ingestion pipeline — persistent URL
> inventory, batch refresh runs, change detection, the 24-hour scheduler and an
> admin control plane — is now built, migrated and tested. The operational
> detail lives in **[`docs/crawl-operations.md`](crawl-operations.md)**; this
> document remains the record of the corpus itself and of the blocker.
>
> The blocker is unchanged and was re-verified on 2026-12-18: AU Bank's edge
> returns **HTTP 403** ("Just a moment…", Cloudflare managed challenge) to
> every content URL, while its own `robots.txt` returns 200 and *permits* the
> same paths. **Zero AU Bank pages have been retrieved.**
>
> Discovery was re-run against the captured sitemaps and now records **3,403
> discovered / 828 relevant / 2,575 excluded** in the database, each exclusion
> with a stored reason, reconciling exactly. The relevant count moved from 825
> because two categories named in the crawl-priority brief —
> `digital-banking` and `grievance-redressal` — were added, and because a
> case-sensitivity bug that let a third-party insurance product through was
> fixed.

Status as of **2026-12-16**: 200 sources discovered and registered, 195
individually approved. **Crawling is paused and will not resume on its own.**
AU Bank's edge protection returns HTTP 403 to AUra's HTTP client, so zero pages
were retrieved — details in section 1. Nothing was ingested, and no success is
claimed from the queued jobs.

The system is now waiting on an **officially supplied corpus**. Everything
needed to accept one is built and tested; see section 8 for the procedure and
[`docs/access-request.md`](access-request.md) for the request to send.

| Artefact | Path |
|---|---|
| Crawl operations guide | [`docs/crawl-operations.md`](crawl-operations.md) |
| Candidate inventory (200 rows) | [`data/corpus/source-inventory.csv`](../data/corpus/source-inventory.csv) |
| Excluded URLs with reasons (2,578 rows) | [`data/corpus/excluded-urls.csv`](../data/corpus/excluded-urls.csv) |
| Discovery script | [`scripts/discover_sources.py`](../scripts/discover_sources.py) |
| Supplied-pack importer | [`scripts/import_corpus.py`](../scripts/import_corpus.py) |
| Access request package | [`docs/access-request.md`](access-request.md) |
| Evaluation dataset (the empty AU Bank slot) | [`evaluation/datasets/v1/au_bank.jsonl`](../evaluation/datasets/v1/au_bank.jsonl) |

### Database state, inspected directly (2026-12-18)

Read from PostgreSQL, **not inferred from the sitemap inventory or the source
records** — the distinction matters, because 200 approved sources and 3,403
discovered URLs can read as a corpus if nobody checks what was actually
indexed.

| Table | Rows |
|---|---|
| `sources` | 200 (195 approved, 5 pending) |
| `source_versions` | **0** |
| `documents` | **2** — both local test uploads (`english.mp3`, `charges.pdf`), neither AU Bank content |
| `chunks` | **4** |
| `embeddings` | **4** |
| `crawl_runs` | **0** |
| `ingestion_jobs` | 197 (2 completed, 195 cancelled) |
| `processing_errors` | **91**, every one `FetchFailedError: Server returned HTTP 403` |

`last_successful_crawl_at` is NULL on every source. **Zero AU Bank documents
are indexed, and zero coverage exists for every banking product category.**

The evaluation dataset therefore carries an empty `au_bank` provenance group
that prints `NOT RUN` in every report rather than being omitted. No accuracy
figure anywhere in this repository describes AU Bank content. See
[`docs/evaluation.md`](evaluation.md).

---

## 1. Blocker: AU Bank's edge protection returns 403 to this client

The allowlist question from the previous revision is **resolved**:
`www.au.bank.in` was approved by the operator on 2026-12-16 and is now the only
entry in `config/approved_sources.yaml`. The former host `www.aubank.in` was
deliberately not kept — every inventory URL points at the new host, so no
redirect chain needs it.

Registration and approval then worked. Crawling did not.

### What happens

Every fetch AUra makes is answered `HTTP 403`. The same URL, with the same
`User-Agent`, fetched with `curl` from the same machine at the same moment,
returns `200`:

| Client | User-Agent | Result |
|---|---|---|
| `curl` | `AUraBot/0.2 (+https://www.au.bank.in; ...)` | **200**, 622 KB |
| AUra (`httpx`) | identical | **403** on 77 of 79 attempts |

### What it is not

Each of these was tested and ruled out:

- **Not robots.txt.** Both hosts publish `User-agent: * / Disallow:` — the site
  permits crawling.
- **Not the User-Agent.** curl sends the same one and succeeds.
- **Not rate limiting.** The first run did burst (see below), but after the
  pacing fix every request was 8 seconds apart and still received 403.
- **Not the allowlist or any AUra policy check.** These are real responses from
  the origin, arriving after our own checks passed.

What is left is client fingerprinting at the edge — the TLS/HTTP signature of
the Python client differs from a browser's, and the WAF rejects it.

### Why this is not worked around

Getting past it would mean impersonating another client's fingerprint. That is
bot-detection evasion: the site is refusing this client deliberately, and
dressing AUra up as something else to overrule that is not a decision software
should take on its own. It also makes the corpus legally and ethically murky
for a bank-facing product.

**This needs a human decision.** Reasonable options:

1. **Ask AU Bank to allowlist the crawler.** The right answer for an official
   challenge entry, and the only one that makes the corpus defensible.
2. **Obtain the content another way** — a data export, a feed, or documents
   supplied directly.
3. **Build the corpus from a different, unprotected official source.**

Until one is chosen, 195 approved sources sit ready and nothing is fetched.

### A real bug this exposed

The first crawl run failed differently, and the cause was ours. `CrawlService`
is constructed once per job and built its own `WebFetcher`, which built its own
`DomainRateLimiter`. All pacing state lives inside that limiter, so every job
believed it was the first request to the domain and fetched immediately. 195
crawls went out as fast as the worker could turn them around.

Fixed in `web/fetcher.py` with `shared_rate_limiter()` and
`shared_robots_cache()`, both process-wide and keyed so tests can still inject
their own. Four regression tests in `tests/unit/test_web_fetcher.py` cover it,
including one asserting that a freshly built fetcher inherits existing pacing
state rather than merely sharing an object.

The per-domain interval was also raised from 2.0s to 8.0s
(`AURA_CRAWL_MIN_INTERVAL_SECONDS`), measured against the site: connections
reset at 1-2s spacing and succeed at 4-8s.

---

## 2. Discovery

| | |
|---|---|
| Method | Official sitemaps only |
| Sources read | `sitemap.xml`, `blog-sitemap.xml` (both listed in `robots.txt`) |
| Crawl date | 2026-12-16 |
| URLs enumerated | 3,403 |
| Duplicates found | 0 |
| Classified as relevant | 825 |
| Excluded | 2,578 |
| **Selected for the corpus** | **200** |

No URL was invented, inferred from a search engine, or guessed. Every row in
the inventory came from a `<loc>` element in an official sitemap, with its
`<lastmod>` carried through.

The sitemaps contain **no PDF links**. AU Bank's PDF disclosures are linked
from within pages, so discovering them requires crawling — which is blocked.
This is a known coverage gap, recorded in section 5.

---

## 3. Category distribution

Selection is round-robin across categories rather than by priority rank. A
straight priority fill produced 68 credit-card pages and zero home-loan,
personal-loan, FAQ or terms pages — a corpus that answers one topic well and
the rest not at all.

| Category | Pages |
|---|---|
| interest-rates | 18 |
| credit-card | 17 |
| savings-account | 15 |
| current-account | 15 |
| terms-and-policies | 15 |
| fixed-deposit | 14 |
| debit-card | 14 |
| home-loan | 14 |
| vehicle-loan | 14 |
| faq | 14 |
| service-requests | 14 |
| accounts-other | 14 |
| fees-and-charges | 8 |
| business-loan | 6 |
| personal-loan | 4 |
| deposits-other | 2 |
| cards-other | 2 |

Seventeen pages are pinned as **must-include** regardless of the round-robin
budget — the rate cards, the fee schedule, the main product pages, `/faq` and
`/tnc`. If the site ever moves one, discovery fails loudly rather than
quietly shipping a corpus with a hole in it. All 17 were present on this run.

---

## 4. Exclusions

Reported rather than silently dropped. Full list with per-URL reasons in
`data/corpus/excluded-urls.csv`.

| Class | Count | Why |
|---|---|---|
| blog | 2,063 | Opinion and marketing, not published policy |
| marketing | 236 | Campaign, offer and event pages |
| unmatched | 149 | Matched no priority category in the brief |
| corporate | 78 | Investor relations, careers, press |
| login-or-account | 31 | Login, application and customer-specific entry points |
| interactive-tool | 11 | Calculators — the numbers live in JavaScript, not text |
| insurance-partner | 10 | Third-party products, not AU Bank published terms |

### Not yet determinable

| Category | Status |
|---|---|
| Inaccessible URLs | **Unverified** — determining this requires fetching |
| Redirected URLs | **Unverified** — same |
| Broken/404 pages | **Unverified** — same |

One data point exists: `https://www.au.bank.in/savings-account` returns `404`
while `/personal-banking/savings-account` returns `200`, so the sitemap is not
guaranteed to be free of stale entries. Expect some failures on the first
crawl; the pipeline records them per-source rather than aborting.

---

## 5. Known coverage gaps

- **No PDFs.** Not present in the sitemaps; they are linked from page bodies.
  Reaching them needs a crawl pass plus link extraction, which the current
  `CrawlService` does not do — it fetches a source's canonical URL, it does not
  spider. Adding PDF discovery is a change to ingestion, deliberately not made
  here.
- **Recurring deposits** are folded into `interest-rates` because AU Bank
  publishes them on `/interest-rates/recurring-deposits-interest-rates`. There
  is no standalone RD product page in the sitemap.
- **Personal loans are thin** (4 pages). The sitemap simply has few of them.
- **Hindi content** was not located. Everything discovered is English.
- **Freshness is the sitemap's claim**, not ours. `lastmod` is carried through
  unverified; AUra's own change detection only begins once a page is crawled.

---

## 6. Ingestion statistics

Measured from the database on 2026-12-16, after the crawl run was stopped.

### Pipeline stages

| Stage | Count |
|---|---|
| URLs discovered (sitemaps) | 3,403 |
| Selected into inventory | 200 |
| **Registered as sources** | **200** |
| **Approved via admin API** | **195** |
| Refused at approval | 5 |
| Crawl jobs queued | 195 |
| Crawl attempts actually made | 79 |
| **Successful crawls** | **0** |
| Jobs cancelled before attempting | 116 |

### Outcome of every crawl attempt

Final figures, counted from the database after both runs:

| Outcome | Count | Detail |
|---|---|---|
| HTTP 403 from origin | 91 | Edge protection; see section 1 |
| Attempted, no error row | 1 | In flight when the worker was stopped |
| Cancelled before attempting | 103 | Never reached the network |
| **Succeeded** | **0** | — |
| Redirected | 0 | No attempt got far enough to redirect |
| Stale / 404 | 0 | Unknown — 403 masks everything behind it |
| Inaccessible (DNS/TLS) | 0 | Connectivity itself is fine |

92 of the 195 jobs reached the network (`attempts > 0`); 91 recorded
`FetchFailedError: Server returned HTTP 403.` in `processing_errors`.

"Stale" and "inaccessible" cannot be separated from "blocked": a 403 is
returned before the origin reveals whether the page exists. The one stale URL
known from discovery (`/savings-account` → 404) was found with curl, not
through the pipeline.

### What landed in PostgreSQL

| Table | Rows | Note |
|---|---|---|
| sources | 200 | The corpus. Earlier local fixtures were removed — see below |
| documents | 2 | Local test fixtures, **no corpus content** |
| source_versions | **0** | No version was opened, because nothing was fetched |
| chunks | 4 | Both fixtures only |
| embeddings | 4 | Both fixtures only, `BAAI/bge-m3` |
| crawl_runs | **0** | A defect, not an absence of attempts — see below |

**Source approval states: 195 approved, 5 pending.** Two earlier figures were
reported during this work and both were correct about different things: 195
was the count of inventory sources approved by the loader; 196 was every
`APPROVED` row, which additionally included one leftover verification source
(`https://www.aubank.in/rates`) created during an approval demonstration. That
row and one other test fixture (`https://evil.example.org/x`) have been
deleted. The exact database count is now **195 approved, 5 pending** — the 5
being support and premium-banking URLs the allowlist guard declined.

#### Why `crawl_runs` is empty despite 92 attempts

A real defect, found while assembling this evidence. `CrawlService` recorded a
FAILED crawl run and then re-raised so the job could retry — but
`JobRunner._run_handler` rolls its transaction back on any exception, so every
one of those rows was discarded. The table that exists to answer "why has this
source not updated?" was empty at precisely the moment it was needed, and the
HTTP status codes had to be recovered from `processing_errors` instead.

Fixed: the run is committed before the exception is re-raised, covered by
`test_the_failed_run_survives_the_job_runners_rollback`, which fails without
the fix. The 0 above is historical — a re-run would now record all 92.

**No success is claimed from the 195 queued jobs.** They were cancelled, with
the reason recorded on each row and retry timers cleared, so a stray worker
restart cannot resume hammering the origin with requests it will refuse.

### PDF inventory

Not produced. PDFs were to be identified from crawled page bodies, and no page
body was ever retrieved. The task's own precondition — "identify official PDF
links from the crawled page bodies" — is unmet, so inventing one from URL
guesses would be exactly the fabrication the brief forbids.

## 7. Reproducing

```bash
# Discovery only. Fetches sitemaps; ingests nothing.
curl -s https://www.au.bank.in/sitemap.xml      -o var/discovery/sitemap.xml
curl -s https://www.au.bank.in/blog-sitemap.xml -o var/discovery/blog-sitemap.xml

python scripts/discover_sources.py --limit 200
```

The script is deterministic for a given pair of sitemaps, so re-running it
after a site change produces a reviewable diff of the inventory.

---

## 8. Paused state, and how to resume

### What is paused, exactly

| Control | State | Effect |
|---|---|---|
| `sources.approval_status` | 195 `APPROVED` | **Kept.** Resuming is not a re-approval exercise |
| `sources.crawl_enabled` | `false` on all 195 | The scheduler's `due_for_crawl` filter excludes every one |
| `ingestion_jobs` (SOURCE_CRAWL) | 195 `CANCELLED` | None can be picked up |
| `ingestion_jobs.next_retry_at` | `NULL` on all | No automatic retry can fire |
| Celery worker | Not running | — |

Verified by query after applying it:

```
crawl jobs not cancelled            | 0
cancelled jobs with retry timer     | 0
sources the scheduler would pick up | 0
approved sources (crawl disabled)   | 195
```

The split between `approval_status` and `crawl_enabled` is the design doing its
job: a pause is not a withdrawal of permission, and withdrawing permission is
not how you pause. Revoking approval *does* force `crawl_enabled` off — that
direction is one-way on purpose.

### What was deliberately not done

No WAF bypass, no browser fingerprint impersonation, no proxy rotation, no
alternative HTTP client. One such diagnostic was started — sending a
browser-like `User-Agent` to isolate the 403 — and abandoned: isolating the
cause and evading the control are the same action here, and the distinction
would not survive being described to AU Bank.

No third-party banking content has been ingested as a substitute. Answering AU
Bank questions from another bank's published terms would be worse than
declining to answer.

### Importing an officially supplied corpus

This is the intended route now. It needs no crawling and no allowlist change.

**1. The bank supplies** a directory of files plus a manifest:

```csv
file,url,effective_date,supply_reference
fees-and-charges.pdf,https://www.au.bank.in/fees-and-charges,2026-04-01,PACK-01
savings-account.html,https://www.au.bank.in/savings-account,,PACK-01
```

`url` is the canonical URL of an already-registered, already-approved source.
Accepted formats: PDF, HTML export, CSV, plain text, Markdown.

**2. Dry run first.** It resolves every manifest row against the approved
sources and reports problems before anything is uploaded:

```bash
export AURA_TEST_SECRET=... AURA_TEST_IDENTITY=... AURA_TEST_ISSUER=...
python scripts/import_corpus.py \
  --pack var/supplied/2026-Q1 \
  --manifest var/supplied/2026-Q1/manifest.csv \
  --supplied-by "AU Bank digital team" \
  --delivery-method pdf_package \
  --dry-run
```

The common failure is a manifest URL that was never registered or never
approved. Finding that out after half a pack is loaded is worse.

**3. Import.** Same command without `--dry-run`. Each file goes through
`POST /api/v1/admin/sources/{id}/import`, which:

- requires administrator identity (`AURA_ADMIN_SUBJECTS`) — the source's owner
  cannot supply their own content, or "approved source" would mean nothing;
- requires the source to be `APPROVED` and active, the same `precheck_source`
  the crawler uses;
- validates the filename, declared type and **magic bytes** — "officially
  supplied" describes the sender, not the bytes;
- hashes the content the same way a crawl would, so an identical file
  delivered by either route lands in one version lineage;
- returns `unchanged` and creates nothing if it matches the live version;
- opens a PENDING version and queues the ordinary ingestion pipeline.

**4. Verify.** A queued import is not an indexed document:

```bash
python scripts/load_corpus.py --status
```

The version becomes ACTIVE only after the worker has produced chunks and
embeddings. A file that extracts to nothing while a good version is live is
refused rather than promoted.

#### What is preserved per version

| Field | Source |
|---|---|
| `fetched_url` | The official URL the file represents |
| `effective_date` | Operator-stated, else parsed from the content |
| `metadata.retrieved_at` | When AU Bank produced or handed over the file |
| `metadata.imported_at` | When AUra loaded it — kept separately |
| `metadata.supplied_by` / `supply_reference` | Who provided it, and under what reference |
| `metadata.delivery_method` | `pdf_package`, `html_export` or `data_feed` |
| `content_hash` | Normalised text for HTML, raw bytes for PDF |
| `version_number`, `superseded_at` | Superseded versions are retained, so an old citation stays resolvable |

No `CrawlRun` row is written for an import. A crawl run means "we fetched this
URL and the server said X"; an import contacted no server, and recording an
invented HTTP outcome would corrupt the statistics an operator reads to judge
whether a source is healthy.

### Resuming crawling instead (only after authorisation)

If AU Bank allowlists the crawler rather than supplying files:

1. Confirm in writing what was allowlisted, and the agreed rate limit.
2. Set `AURA_CRAWL_MIN_INTERVAL_SECONDS` to the agreed value (currently `8.0`).
3. Re-enable crawling — approval is already in place:
   ```sql
   UPDATE sources SET crawl_enabled = true
   WHERE approval_status = 'APPROVED'
     AND canonical_url LIKE 'https://www.au.bank.in/%';
   ```
4. Crawl **one** source and confirm a 200 before queueing the rest:
   ```bash
   python scripts/load_corpus.py --crawl --limit 1
   python scripts/load_corpus.py --status
   ```
5. Only then queue the remainder. The cancelled jobs stay cancelled; `--crawl`
   creates fresh ones.

Step 4 is not optional. The last two attempts to queue 195 jobs produced 195
failures, and a third would be a choice rather than a surprise.
