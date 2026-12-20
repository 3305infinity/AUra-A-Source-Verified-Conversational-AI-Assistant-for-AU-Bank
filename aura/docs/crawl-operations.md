# Crawl operations

How AUra discovers, fetches, versions and refreshes the AU Bank corpus, and how
an operator drives it.

**Status as of 2026-12-18.** The pipeline is built, migrated and tested
end-to-end against a real database. **No AU Bank page has been fetched**:
every content URL returns HTTP 403 from the site's edge protection. Section 4
gives the evidence. Nothing in this document describes content AUra holds —
the corpus is empty, and every count the dashboard shows for it is zero.

---

## 1. The five populations

The single most important thing to understand about this pipeline is that
these are five different numbers and the system never lets them blur:

| Population | Where it lives | What it means |
|---|---|---|
| **Discovered** | `discovered_urls` | A URL exists. Nothing more. |
| **Relevant** | `discovered_urls.inclusion = INCLUDED` | The classifier wants it. |
| **Approved** | `sources.approval_status = APPROVED` | An administrator cleared it, and its domain is on the operator allowlist. AUra may now fetch it. |
| **Crawled** | `discovered_urls.last_successful_crawl_at` | It was actually fetched. |
| **Indexed** | `source_versions.status = ACTIVE` | Retrieval will actually serve it. |

Each step is strictly smaller than the one before, and a page can stop at any
of them. A URL can be relevant and never approved; approved and never fetched;
fetched and fail to extract. Reporting "3,403 URLs" as if it were a corpus
would be false in four separate ways, so the dashboard shows all five.

`discovered_urls` is deliberately a separate table from `sources`. A source is
permission; an inventory row is knowledge. Merging them would mean the act of
discovering a URL granted the right to fetch it.

---

## 2. Discovery

### Sitemaps

Discovery reads AU Bank's official sitemaps and nothing else. No URL is
invented, inferred from a search engine or guessed.

```
https://www.au.bank.in/sitemap-index.xml
  ├── sitemap.xml        1,336 URLs
  └── blog-sitemap.xml   2,067 URLs
                         ───────────
                         3,403 URLs
```

The index is traversed automatically (`discovery/sitemap.py`). Traversal is
bounded by depth and a seen-set, so a sitemap index that points at itself
terminates instead of recursing until the worker dies — a sitemap is remote,
untrusted input.

The XML parser has entity resolution, DTD loading and network access all
switched off explicitly. The stdlib parser would expand an entity bomb.

Sitemaps are read from `AURA_CRAWL_SITEMAP_DIR` (default `var/discovery/`).
They are read from disk rather than fetched because `sitemap.xml` is behind the
same edge protection as the rest of the site — see section 4. The captured
copies are dated 2026-12-16.

### Classification

`discovery/classify.py` holds one rule set, shared by the offline discovery
script and the running service. Precedence:

1. **Exclusion beats category.** A login page that mentions "savings-account"
   is still a login page.
2. First matching category wins; rules are ordered specific-first.
3. Anything matching nothing is excluded as `unmatched` — recorded, not
   silently dropped.

Every verdict carries its reason, and the database refuses an exclusion
without one:

```sql
CHECK (inclusion <> 'EXCLUDED' OR exclusion_reason IS NOT NULL)
```

**Actual results**, re-run 2026-12-18 against the captured sitemaps:

| | Count |
|---|---|
| Discovered | 3,403 |
| Relevant | 828 |
| Excluded | 2,575 |
| Invalid / unparseable | 0 |

| Exclusion class | Count | Why |
|---|---|---|
| blog | 2,063 | Opinion and marketing, not published policy |
| marketing | 236 | Campaign, offer and event pages |
| unmatched | 146 | Matched no priority category in the brief |
| corporate | 78 | Investor relations, careers, press |
| login-or-account | 31 | Login and customer-specific entry points |
| interactive-tool | 11 | Calculators — the numbers live in JavaScript |
| insurance-partner | 10 | Third-party products, not AU Bank terms |

828 + 2,575 = 3,403. The inventory reconciles exactly; no URL is unaccounted
for.

> The relevant count moved from the previously recorded 825 to 828. Two
> categories were added this phase — `digital-banking` and
> `grievance-redressal`, both named in the crawl-priority brief and both
> previously falling into `unmatched`. One URL moved the other way: see below.

**A rule that did not mean what it said.** Unifying the rule set exposed a
real miss. The offline script lower-cased a path before matching; the service
did not. AU Bank's sitemap contains
`/personal-banking/Future-Generali-Care-Plus`, and the `insurance-partner`
exclusion is written lower case — so the service did not exclude it and
classified a third-party insurance product as a relevant AU Bank account page.
Case is now folded in both entry points, the two paths agree on all 3,403 URLs,
and `tests/unit/test_url_discovery.py` pins it.

### Crawl priority

Priority is a 0–100 integer on each inventory row, lowest fetched first,
assigned by category following the order the brief gives: product pages,
accounts, deposits, loans, rates, fees, eligibility, cards, digital banking,
FAQs, policies, support. A PDF is pulled slightly forward within its category,
because rate cards and fee schedules are published as PDFs more often than as
HTML.

### PDF discovery

**AU Bank's sitemap contains zero PDFs.** Verified: every one of the 3,403
`<loc>` entries is an extensionless HTML path. The rate cards, fee schedules
and policy documents that answer most questions are PDFs linked *from* product
pages.

So PDFs are found the only way they can be — by reading the pages that link
them (`discovery/links.py`), during a crawl. Link extraction:

- keeps only `http`/`https` (so `javascript:`, `data:` and `file:` can never
  become a fetch target),
- resolves relative links and discards fragments (`#tab-2` is the same
  document),
- restricts to the same registrable domain, so a crawl cannot follow a link
  off-site and out of its allowlist,
- drops anything matching the customer-specific patterns.

**This means PDF discovery is blocked by the same 403 that blocks everything
else.** Zero PDFs have been discovered, and the pipeline reports zero rather
than a plan.

---

## 3. Crawling and ingestion

One registered source at a time, through the existing `CrawlService`, which is
unchanged by this phase. The refresh orchestrator (`ingestion/refresh.py`) sits
above it and handles the batch.

Per-source sequence: allowlist check → SSRF check → robots check → rate limiter
→ fetch → extract → normalise → hash → compare → (if changed) new `PENDING`
version → chunk → embed → promote to `ACTIVE`.

Guarantees carried over from earlier phases and still enforced:

- **Unchanged content creates nothing.** The hash is of normalised text, not
  raw bytes, so a page carrying a timestamp does not look like a change every
  night. No new version, no new document, no new embeddings.
- **A failed version never replaces a good one.** A new version is `PENDING`
  until extraction, chunking and embedding all succeed. The previous `ACTIVE`
  version keeps serving throughout. Enforced by a partial unique index, not by
  application code.
- **Only approved sources are fetched.** Approval *and* the operator's
  on-disk allowlist, two independent controls.

### Pacing across workers

The per-domain interval is **8 seconds** (`AURA_CRAWL_MIN_INTERVAL_SECONDS`),
measured against the site: connections reset at 1–2s spacing.

The original limiter was per-process, which is wrong once there is more than
one worker — four workers each honouring 8 seconds locally produce a request
every 2 seconds at the origin. `web/pacing.py` adds a Redis-backed limiter that
holds the interval across the whole fleet using `SET key … NX PX`, which is
atomic and has no read-then-write window.

If Redis is unreachable it **falls back to the in-process limiter**, not to no
limiter. Losing coordination should slow the crawl to the single-process
guarantee, never remove its pacing.

Enabled with `AURA_CRAWL_SHARED_PACING=true` (default).

---

## 4. The blocker: HTTP 403

### What was measured

Re-verified 2026-12-18 from this environment, through AUra's own fetcher with
its own allowlist, robots and pacing in force:

| Request | Result |
|---|---|
| `robots.txt` via AUra (httpx) | **200**, 6,458 bytes |
| `robots.txt` via curl | **200** |
| `/` via curl, AUraBot UA | **200**, 708,847 bytes |
| `/interest-rates` via AUra | **403** |
| `/service-fee` via AUra | **403** |
| `/faq` via AUra | **403** |
| `/sitemap.xml` via AUra | **403** |

The 403 body is Cloudflare's **"Just a moment…"** managed-challenge
interstitial. Response headers identify the edge: `server: cloudflare`,
`cf-ray: a6bb50b74fc20d14-DEL` (Delhi).

### What it is not

- **Not robots.txt.** The site's own `robots.txt` returns 200 and *permits*
  all three paths. AUra checked and was allowed before it was refused by the
  origin.
- **Not the User-Agent.** curl sends the identical `AUraBot/0.2` UA and gets
  200.
- **Not the headers.** httpx sending curl's exact `Accept: */*` still gets
  403.
- **Not rate limiting.** Requests were 8 seconds apart.
- **Not AUra's own policy.** The allowlist and SSRF checks passed; these are
  real responses from the origin.

What remains is TLS/HTTP client fingerprinting at the edge: Python's
ClientHello differs from curl's and from a browser's, and the WAF challenges
it.

### Why it is not worked around

Passing a "Just a moment…" challenge means executing Cloudflare's bot-detection
JavaScript, or presenting a TLS fingerprint that is not this client's. Both are
bot-detection evasion. The site is refusing this client deliberately, and
dressing AUra up as something else to overrule that is not a decision software
should take on its own — least of all for a bank-facing product whose corpus
needs to be defensible.

A headless browser (`web_render_provider=playwright`) would very likely pass
the challenge. It is deliberately left `disabled`.

### What is needed

One of:

1. **Allowlist the crawler** — the right answer for an official challenge
   entry. The exact request to send is in
   [`docs/access-request.md`](access-request.md). It needs either the
   `AUraBot/0.2` User-Agent allowlisted at the Cloudflare WAF, or the egress IP
   of the deployment allowlisted.
2. **A supplied corpus** — a data export or documents handed over directly.
   The importer for this is built and tested (`scripts/import_corpus.py`,
   `POST /api/v1/admin/sources/{id}/import`).
3. **An authorised sandbox egress IP** on the allowlist, if the organisers
   provide one.
4. **An issued header or token** that whitelists the crawler at the edge.
   `AURA_CRAWL_EXTRA_HEADERS_JSON` carries it without a code change — see
   §9. This is for a credential the site owner hands over; it is not a way to
   look like a browser, and the two headers that would make it one
   (`User-Agent`, `Cookie`) cannot be set through it.

### AWS Mumbai sandbox

Not attempted. No AWS credentials are configured in this environment
(`AURA_AWS_*` is unset) and provisioning AWS is out of scope for this phase. If
a sandbox is provided, the only change needed is deploying with the same
configuration and giving the organisers the sandbox's egress IP for option 3
above. Nothing in the pipeline is environment-specific.

---

## 5. Change detection

`ingestion/changes.py` decides *what kind* of change a re-crawl found, after
the content hash has already established *that* one occurred.

The design constraint is that most changes do not matter. A categoriser that
calls every edit a rate change produces a feed nobody reads, and the one night
the savings rate actually moves, it is buried. So:

> A change is `EDITORIAL` unless there is evidence for something stronger, and
> the evidence is stored with the verdict.

| Category | Evidence required |
|---|---|
| `RATE_CHANGED` | The set of percentages on the page changed |
| `FEE_CHANGED` | A rupee amount changed **on a line about fees/charges** |
| `EFFECTIVE_DATE_CHANGED` | A "w.e.f." / "with effect from" date changed |
| `ELIGIBILITY_CHANGED` | Lines mentioning eligibility wording changed |
| `TABLE_CHANGED` | The set of rendered table rows changed |
| `NEW_PAGE` | No previous version exists |
| `EDITORIAL` | Text differs, none of the above moved |

Normalisation that prevents false positives: `7.5%` and `7.50%` are the same
rate; `Rs. 250`, `₹250` and `INR 250` are the same amount; reflowed whitespace
in a table is not a table change; an edited example loan amount on a page with
no fee lines is not a fee change.

Change records store numbers, dates and counts — **never page text**. The row
points at two `source_versions` rows, so the evidence remains the version
history itself. Records are append-only and are never pruned: the brief
requires enough history to explain which source backed an answer.

`affects_retrieval` is true only when the new version reached `ACTIVE`. A
change detected on a version that failed to index changed the history but not
the answers.

---

## 6. The 24-hour refresh

### How it is guaranteed

Celery beat runs `aura.schedule_due_refresh` every 15 minutes. That task does
not fire a refresh on a timer — it *asks whether one is due*:

```
is the last SUCCEEDED/PARTIAL run older than crawl_default_frequency_hours?
```

Checking beats firing-on-schedule because a worker that was down at the
appointed minute catches up on its next tick, and a clock change does not skip
a day. A frequent tick does not increase crawl volume; the interval governs it.

### Run states

`refresh_runs` records every batch attempt.

| Status | Meaning |
|---|---|
| `RUNNING` | In flight. **Not an outcome.** |
| `SUCCEEDED` | Finished with no failures |
| `PARTIAL` | Crawled and indexed real pages, and also had failures |
| `FAILED` | Eligible URLs existed and none were crawled |
| `INTERRUPTED` | The worker stopped heartbeating; reaped |

`finish()` refuses to leave a run `RUNNING`, so there is no path by which an
unfinished run reports completion. **The freshness clock reads only
`SUCCEEDED` and `PARTIAL` runs**, so a night of failures never advances "last
successful crawl".

`PARTIAL` counts as successful on purpose: it did real work. Rounding it up
would hide failures; rounding it down would stall the clock on a working
corpus.

### No duplicate runs

The lock is a partial unique index, not an application check:

```sql
CREATE UNIQUE INDEX uq_refresh_runs_one_running
    ON refresh_runs (owner_id) WHERE status = 'RUNNING';
```

`begin_run` does not check-then-insert — it inserts and lets PostgreSQL reject
the loser. A check-then-insert has a window two workers can both pass through.

### Recovery from a dead worker

A run heartbeats every 10 URLs. `aura.reap_stalled_refreshes` runs every 5
minutes and marks runs whose heartbeat is older than
`AURA_CRAWL_RUN_STALE_AFTER_MINUTES` (default 60) as `INTERRUPTED`.

Without it, a worker killed mid-refresh leaves a `RUNNING` row holding the lock
and every later refresh is refused forever.

The reaper can only move a run **out of** `RUNNING`. It cannot produce a
success, so the worst a bug in it can do is release a lock early.

### Retries

Per-URL failures are counted on the inventory row. A URL that has failed 5
times consecutively is skipped by the crawl queue, so one permanently dead link
cannot consume every run's budget. It stays in the inventory with its reason
and its HTTP status, and an operator makes it eligible again with
**Retry eligible failures**. One success resets the counter.

---

## 7. Admin API

All under `/api/v1/admin/crawl`, all behind `require_admin`.

Administrator status is resolved from `settings.admin_subjects` — server
configuration, not a database column and not a hardcoded identity. Becoming an
administrator means editing the deployment and restarting it. Nothing a client
sends can grant it.

| Method | Path | Purpose |
|---|---|---|
| GET | `/overview` | Headline figures, freshness, running run, breakdowns |
| GET | `/inventory` | Paginated inventory; filters: `inclusion`, `category`, `content_kind`, `failed_only` |
| GET | `/inventory/{id}` | One URL's full crawl status and history |
| GET | `/runs` | Crawl-run history |
| GET | `/runs/{id}` | One run in detail |
| GET | `/changes` | Detected content changes |
| POST | `/refresh` | Trigger a full or selected refresh |
| POST | `/retry` | Reset failure counters |

Unlike the approval queue in `admin.py`, these reads are **tenant-scoped**: an
administrator sees their own corpus. The approval queue has to cross tenants to
be useful; an inventory does not, and a cross-tenant one would be a way to
enumerate another tenant's sources.

Bounds: inventory pages cap at 200 rows, a refresh may name at most 500 URLs,
and request bodies use `extra="forbid"` so a stray `owner_id` is a 422 rather
than a silently ignored field.

`POST /refresh` is asynchronous. It returns `dispatched: false` with a reason
when the broker refuses the message — it never reports a refresh as started
when none was. A refresh already in flight returns `already_running: true` with
the run id rather than queueing a second.

---

## 8. Admin dashboard

`/admin/crawl` in the existing React app. No second frontend.

Reachable by URL only; it is an operator surface. The route existing grants
nothing — every call behind it is refused by the API unless the caller's
subject is in `admin_subjects`.

Shows: last successful refresh, next scheduled refresh, current status, the
five populations, PDFs discovered and indexed, failed and stale sources,
exclusion breakdown, recent run history with per-run counts, and recent content
changes. Actions: trigger full refresh, refresh selected URLs, retry eligible
failures, inspect a row.

**Every figure is a live query.** There is no hardcoded count, no placeholder
total and no default. Before the first response the figures are `null` and the
UI says "loading" — a zero would be indistinguishable from a real empty corpus.

The inventory table is paginated at 25 rows; it is thousands of rows and
rendering it whole would hang the browser long before the API noticed. A row
with no approved source cannot be selected for a targeted refresh, because
clicking it could not do anything.

Run statuses are colour-coded so `running` and `interrupted` cannot be skimmed
as `succeeded`.

---

## 8b. Asking before downloading

A daily refresh of a corpus that mostly does not change should not transfer
the corpus every night. Every crawl of a source we already hold replays that
version's validators:

```
If-None-Match:     <etag from the ACTIVE version>
If-Modified-Since: <last-modified from the ACTIVE version>
```

A `304 Not Modified` is then a **success that costs no body**. It is handled
as `FetchNotModifiedError` rather than as an ordinary result, deliberately: a
304 carries zero bytes, and if it were returned as a normal `FetchResult` the
caller would see an empty page, conclude the document had been emptied, and
retire every chunk it owns. Raising makes that mistake impossible to make by
accident. The crawl records `SUCCESS_UNCHANGED`, advances the freshness clock,
and touches nothing else.

Only the **ACTIVE** version's validators are sent. A superseded version
describes a body we are no longer serving, and a 304 against it would confirm
the wrong content.

### Not every failure is the same failure

Before this, anything `>= 400` became one generic retryable error — which is
why an earlier version of this document could say that "403 and connection
reset are the same shape of failure". They are not.

| Status | Class | Retried? | Why |
|---|---|---|---|
| 401, 403 | `FetchBlockedError` | **No** | The site is declining. Retrying is the first step of evasion. Recorded so the coverage gap stays visible. |
| 404, 410 | `FetchGoneError` | **No** | Asking again will not make the page exist. |
| 429 | `FetchFailedError` | Yes | Honours the server's own `Retry-After`, in either legal form (delta-seconds or HTTP-date). |
| 5xx | `FetchFailedError` | Yes | Genuinely transient. |
| other 4xx | `FetchFailedError` | No | A malformed request does not fix itself. |

A non-retryable failure is committed and returned, so the `crawl_runs` row
survives the job runner's rollback and an operator can still see *why* a
source stopped updating. Transient failures still raise into the retry policy.

---

## 8c. Discovery through a licensed search API

The problem statement lists "publicly indexed official AU Bank URLs" as a
discovery source. There are two ways to get those and only one is acceptable
here.

**Scraping search result pages is not implemented and will not be.** Google,
Bing and DuckDuckGo all forbid it and all three enforce it with bot controls.
Defeating those would be the same act this crawler refuses to commit against
AU Bank's own edge, merely aimed at a different company. A crawler that
respects one site's access controls and evades another's is not principled.

So discovery goes through a licensed Search API — operator's key, provider
knows who is calling, quota is the one they sold. `GoogleCustomSearchProvider`
implements that; `NullSearchProvider` is the default and returns nothing.

Two rules it obeys:

* **URLs only.** `SearchHit` has no snippet field. A snippet is a search
  engine's paraphrase of a page, and storing one as bank content would put
  words in AU Bank's mouth that AU Bank never published.
* **Discovery is not authority.** A search hit lands in `discovered_urls` with
  `discovery_method = 'search'` and `source_id = NULL`. It is a candidate,
  subject to the same allowlist, robots and approval gates as a sitemap entry.

Search is **additive**: a provider outage, quota error or bad payload yields an
empty list and is logged, never raised, so a refresh whose sitemap and link
discovery both worked cannot be failed by an optional extra source.

**Known limitation.** `registrable_domain` strips `www.` and nothing else — it
is deliberately not a public-suffix implementation. A hit on a different
subdomain (`corporate.au.bank.in`) therefore does not match a search of
`www.au.bank.in` and is dropped. That is the safe direction: widening the
comparison would also widen which links the crawler follows. Subdomains the
bank wants crawled are added to the allowlist explicitly.

---

## 9. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AURA_CRAWL_USER_AGENT` | `AUraBot/0.2 (+https://www.au.bank.in; …)` | Identifies the crawler honestly |
| `AURA_CRAWL_MIN_INTERVAL_SECONDS` | `2.0` (set to `8.0`) | Per-domain gap |
| `AURA_CRAWL_SHARED_PACING` | `true` | Hold the interval across workers via Redis |
| `AURA_CRAWL_RESPECT_ROBOTS` | `true` | Never disabled for AU Bank |
| `AURA_CRAWL_ALLOWLIST_PATH` | `./config/approved_sources.yaml` | The operator's domain allowlist |
| `AURA_CRAWL_SITEMAP_DIR` | `./var/discovery` | Captured sitemap XML |
| `AURA_CRAWL_SITEMAP_ROOTS` | `https://www.au.bank.in/sitemap-index.xml` | Comma-separated roots |
| `AURA_CRAWL_DEFAULT_FREQUENCY_HOURS` | `24` | The refresh interval |
| `AURA_CRAWL_REFRESH_MAX_URLS` | `250` | URLs one run will attempt |
| `AURA_CRAWL_MAX_LINK_DEPTH` | `3` | Link-hops from a seed before harvesting stops |
| `AURA_CRAWL_RUN_STALE_AFTER_MINUTES` | `60` | When a silent run is reaped |
| `AURA_CRAWL_MAX_PDFS_PER_PAGE` | `300` | Ceiling on PDFs inventoried from one page |
| `AURA_CRAWL_AUTO_APPROVE_ALLOWLISTED_PDFS` | `false` | See the warning below |
| `AURA_CRAWL_MIN_HTML_TEXT_CHARS` | `200` | Below this, an HTML 200 is treated as a shell |
| `AURA_CRAWL_EXTRA_HEADERS_JSON` | *(empty)* | **Secret.** Extra request headers, as JSON |
| `AURA_ADMIN_SUBJECTS` | *(empty)* | `issuer\|subject`, comma-separated |

Requests are sent over HTTP/2 when the server offers it over ALPN, with
`Accept` and `Accept-Language: en-IN,en;q=0.9` alongside the honest user agent.
These are truthful statements about what the client accepts, not an attempt to
resemble a browser.

> **`AURA_CRAWL_AUTO_APPROVE_ALLOWLISTED_PDFS` skips human review.** Approval
> is the gate that decides what AUra will quote as the bank's own words. A link
> on a page is evidence that a document exists, not a reviewer's decision to
> accept it. Turning this on narrows the gate to "the allowlist already permits
> this path". Leave it off unless the allowlist is tight enough to be the whole
> review.

### Thin-page rendering (off by default)

Some pages return HTTP 200 with an empty body and fill themselves in with
JavaScript. To the fetcher that is a success; to the corpus it is a blank page.
When extracted text falls below `AURA_CRAWL_MIN_HTML_TEXT_CHARS` and a renderer
is configured, the page is re-fetched through a headless browser and extraction
runs again; `render_fallback_used` is recorded in the version metadata.

| Variable | Default | Meaning |
|---|---|---|
| `AURA_WEB_RENDER_PROVIDER` | `disabled` | `disabled` or `playwright` |
| `AURA_WEB_RENDER_TIMEOUT_SECONDS` | `30` | Per-page render budget |

Enabling it also needs the browser: `pip install playwright && playwright
install chromium`. **Playwright is not installed in this repository and the
fallback has never been exercised against a real browser.** Its decision logic
is tested with the renderer stubbed; that is evidence the crawl calls it at the
right moment, not that rendering works.

When rendering is unavailable, a thin page is logged and kept as-is. That is a
known gap, not a crawl failure — an optional enhancement must not become a
crawl-stopping dependency. A render that produces *less* text than the raw HTML
is discarded, so the stored content hash does not depend on whether a browser
happened to be installed.

### Storage backend

| Variable | Default | Meaning |
|---|---|---|
| `AURA_STORAGE_BACKEND` | `local` | `local` or `s3` |
| `AURA_STORAGE_ROOT` | `./var/storage` | Used when the backend is `local` |
| `AURA_S3_BUCKET` | *(empty)* | Required when the backend is `s3` |
| `AURA_S3_PREFIX` | *(empty)* | Optional key prefix |
| `AURA_S3_REGION` | *(empty)* | Falls back to `AURA_BEDROCK_REGION` |

Credentials come from the ambient AWS chain (instance role, container role,
SSO), never from a variable. **The S3 adapter has never been run against a real
bucket** — AWS provisioning is deferred for this project — so it has unit
coverage against a stubbed client and no runtime evidence. Treat it as untested
until someone has pointed it at one.

### Search-API discovery (off by default)

| Variable | Default | Meaning |
|---|---|---|
| `AURA_CRAWL_SEARCH_DISCOVERY_ENABLED` | `false` | Master switch |
| `AURA_CRAWL_SEARCH_PROVIDER` | `google_cse` | Only `google_cse` is implemented |
| `AURA_CRAWL_SEARCH_API_KEY` | *(empty)* | **Secret.** Never logged, never in git |
| `AURA_CRAWL_SEARCH_ENGINE_ID` | *(empty)* | Programmable Search Engine id |
| `AURA_CRAWL_SEARCH_MAX_RESULTS` | `50` | URLs taken from search per pass |

All three of enabled, key and engine id must be set. Any missing one yields
the null provider, which returns nothing without erroring — so a half-finished
configuration fails safe rather than half-working.

---

## 10. Running it locally

```bash
docker compose up -d postgres redis
alembic upgrade head

# API
python -m uvicorn app.main:app --app-dir apps/api --port 8000

# Worker and beat — the refresh will not run without both
celery -A app.worker.celery_app worker -l info -Q aura-ingestion
celery -A app.worker.celery_app beat   -l info
```

Or simply `./scripts/dev_up.sh`, which starts Postgres, Redis, the API, the
worker, **beat** and the frontend together and writes
`var/log/{api,worker,beat,web}.log`. Beat was previously missing from that
script, which meant the one environment a reviewer actually starts was the one
where the 24-hour guarantee could not be observed.

**Verifying the schedule is live**, without waiting a day:

```bash
# 1. Beat is registering the refresh check
grep schedule_due_refresh var/log/beat.log

# 2. What the API believes about the clock
curl -s localhost:8000/api/v1/admin/crawl/overview \
  | python -c "import json,sys; d=json.load(sys.stdin); \
print(d['last_successful_refresh_at'], d['next_scheduled_refresh_at'], \
d['refresh_interval_hours'])"

# 3. Force one now, rather than waiting for the tick
curl -s -X POST localhost:8000/api/v1/admin/crawl/refresh \
  -H 'content-type: application/json' -d '{"discover": true}'
```

All three need the admin headers; see §7.

To become an administrator, add your `issuer|subject` to `AURA_ADMIN_SUBJECTS`
and restart. Then open `/admin/crawl`.

A refresh needs: an approved source, `crawl_enabled`, and the source's domain
on the allowlist. Until all three hold, the inventory row shows "not approved"
and is counted under **awaiting approval**, not under failures.

---

## 11. Operational recovery

| Situation | What happens | What to do |
|---|---|---|
| Worker dies mid-refresh | Run stays `RUNNING` until reaped, then `INTERRUPTED` | Nothing; the reaper runs every 5 minutes. To force it, run `aura.reap_stalled_refreshes`. |
| API restarts during a crawl | No effect. The crawl runs in a worker. | Nothing |
| Redis goes away | Dispatch fails; `POST /refresh` returns `dispatched: false`. Pacing degrades to per-process. | Restore Redis; the next beat tick re-dispatches |
| PostgreSQL goes away | The run fails and is recorded as `FAILED` | Restore; the freshness clock was not advanced |
| Duplicate refresh requested | Refused with `already_running` and the run id | Wait |
| A page extracts to nothing | That version is `FAILED`; the previous one keeps serving | Inspect the row; the reason is recorded |
| One URL fails repeatedly | Skipped after 5 consecutive failures | **Retry eligible failures** once the cause is fixed |
| Corpus looks stale | Check **last successful refresh**, not "last run" | A `FAILED` run never advances it |

Recovery never produces duplicates: content is keyed by normalised hash, so a
re-run of an interrupted refresh re-fetches pages but creates no second
document for unchanged content.

---

## 12. Known limitations

1. **Almost no AU Bank content is held, and none of it was crawled.** The 403
   blocks every fetch. Five documents (112 chunks) were collected by hand and
   imported through the approval route; a live probe on 20 Dec 2026 was
   refused on its first request and stopped there. Section 4 and the access
   request are the path out.
2. **PDF discovery is not exercised against real AU Bank PDFs.** The link
   harvester now runs in the crawl path and its junction with the inventory
   *is* covered end to end — `tests/integration/test_conditional_crawl.py`
   crawls a synthetic page, finds a linked PDF and asserts the inventory row,
   its `PDF` content kind and its unpromoted `source_id`. What remains
   untested is the same path against the bank's own pages, which needs a
   successful HTML fetch and therefore needs the 403 lifted.
3. **Sitemaps are read from a captured copy**, dated 2026-12-16, because
   `sitemap.xml` is itself behind the 403. A refresh re-reads the file, not
   the site.
4. **Removed pages are not yet detected.** `REMOVED_PAGE` exists as a category
   but nothing currently sets it; doing so needs a successful full crawl to
   diff against.
5. **Conflicting content across pages** is surfaced at answer time by the
   existing conflict detection, not by the crawler.
6. **The in-process pacing fallback is per-worker.** If Redis is down and four
   workers crawl, the effective interval is 8s per worker, not fleet-wide.
7. **Search-API discovery has never returned a real result**, because no API
   key is configured. The provider, the factory, the inventory path and the
   failure handling are all unit-tested against mocked responses; what is
   unproven is the behaviour of the live Google quota and ranking. Supply
   `AURA_CRAWL_SEARCH_API_KEY` and `AURA_CRAWL_SEARCH_ENGINE_ID` to enable it.
8. **Conditional requests are unverified against AU Bank**, for the same
   reason as everything else here: the 403 arrives before any `ETag` can. The
   304 path is covered end to end against mocked responses.
9. **The Playwright fallback has never driven a real browser.** Playwright is
   not installed here and the provider is opt-in. The decision to call it —
   the text threshold, the unavailable case, the discard of an unhelpful
   render — is covered with the renderer stubbed. Whether Chromium renders
   AU Bank's pages correctly is unknown.
10. **The S3 storage backend has never seen a real bucket.** AWS provisioning
    is deferred. `tests/unit/test_storage_backends.py` exercises the adapter
    against a stub, and `tests/api/test_supplied_import.py` runs a full
    supplied-document import through it, which proves the *seam* holds — not
    that AWS works.
11. **Blog explainers are inventoried but are not authoritative.** The
    `banking-glossary-and-guides` carve-out readmits ~297 definitional blog
    URLs that the blog exclusion would drop, because "what is NEFT" is a
    question the bank answers only there. They are a separate category
    precisely so a reviewer can refuse them wholesale, and they must not be
    approved as sources for rates, fees or policy: an explainer's illustrative
    figure quoted as a published charge is the same defect class as the
    navigation-furniture bug.
