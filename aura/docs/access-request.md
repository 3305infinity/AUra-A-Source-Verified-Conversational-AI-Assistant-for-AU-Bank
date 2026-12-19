# Corpus access request — AU Bank

**Status:** prepared, not sent. Written for whoever carries it to AU Bank;
it is meant to be read by someone who has not seen this codebase.

**Prepared:** 16 December 2026

---

## 1. What is being asked for

Authorised access to the published, public-facing AU Bank content listed in
[`data/corpus/source-inventory.csv`](../data/corpus/source-inventory.csv) —
200 pages covering deposit and lending products, rates, fees, eligibility,
service procedures, FAQs and published terms.

Only public, published content is in scope. Nothing customer-specific, nothing
behind authentication, no account data, no internal material.

### Access methods, in order of preference

| | Method | Why it is preferred | What we need |
|---|---|---|---|
| 1 | **A supplied corpus** — PDF pack, HTML export or data feed | No load on AU Bank's web infrastructure at all. The bank chooses exactly what is shared and when it is refreshed. Already supported: see §5. | Files plus a manifest of which official URL each one represents, and the date each was produced |
| 2 | **Allowlisting our crawler** | Content stays current automatically | The edge/WAF rule described in §3 relaxed for an agreed identifier and source address |
| 3 | **A documented API or sitemap feed** | Structured, versioned, cheap to poll | Endpoint, auth method, rate limits |

Any one of these unblocks the project. The first is preferred and is the one
the system is now built around.

### Crawl behaviour we would commit to, if method 2 is chosen

- Only the 200 URLs in the inventory. No link discovery, no spidering.
- One request at a time, minimum 8 seconds between requests to the domain.
- `robots.txt` honoured on every request.
- A clearly identifying, non-impersonating User-Agent with a contact address.
- Conditional requests (`ETag`/`If-Modified-Since`) so unchanged pages cost a
  `304`. At most one check per URL per 24 hours.
- Immediate stop on request.

At that pacing the full corpus is ~27 minutes of traffic once per day, and far
less after the first pass.

---

## 2. The corpus requested

**Domain:** `www.au.bank.in`
(`www.aubank.in` 301-redirects every path to it; both appear in the inventory's
discovery trail for that reason.)

**Discovery method:** the bank's own published sitemaps — `sitemap.xml`,
`blog-sitemap.xml` and `sitemap-index.xml`, reached from `robots.txt`. No URL
was invented, and no search-engine result was used as content. 3,403 unique
URLs were found; 200 were selected and 2,578 were explicitly excluded with a
recorded reason.

### Selected, by category

| Category | Pages | | Category | Pages |
|---|---|---|---|---|
| Interest rates | 18 | | FAQs | 14 |
| Credit cards | 17 | | Service requests | 14 |
| Savings accounts | 15 | | Other accounts | 14 |
| Current accounts | 15 | | Fees and charges | 8 |
| Terms and policies | 15 | | Business loans | 6 |
| Fixed deposits | 14 | | Personal loans | 4 |
| Debit cards | 14 | | Other deposits | 2 |
| Home loans | 14 | | Other cards | 2 |
| Vehicle loans | 14 | | **Total** | **200** |

All 200 are HTML. **No PDFs were found in any published sitemap**, which is
itself part of the request: rate cards, fee schedules and terms documents are
normally published as PDFs, and if they exist they are not discoverable from
the sitemaps. A candidate PDF inventory was to be built from links in crawled
page bodies — that step is blocked along with everything else.

### Excluded, and why

| Reason | URLs |
|---|---|
| Blog posts — opinion and marketing, not published policy | 2,063 |
| Campaign or promotional pages | 236 |
| No match to any priority category | 149 |
| Corporate / investor-relations content | 78 |
| Login, application or customer-specific entry points | 31 |
| Interactive calculators (the numbers live in JavaScript, not in text) | 11 |
| Third-party partner products, not AU Bank published terms | 10 |

Full list with per-URL reasons:
[`data/corpus/excluded-urls.csv`](../data/corpus/excluded-urls.csv).

---

## 3. Why access is being requested — the crawl evidence

All 200 sources were registered and 195 were individually approved against an
operator-maintained allowlist. Crawling then failed, consistently, at the edge.

### What was observed

| | |
|---|---|
| Crawl attempts made | 92 |
| HTTP 403 responses recorded | 91 |
| Successful fetches | 0 |
| Source versions created | 0 |
| Documents ingested | 0 |

Recorded in the `processing_errors` table as
`FetchFailedError: Server returned HTTP 403.`, 91 rows between
`2026-12-16 14:30:50Z` and `2026-12-16 14:32:54Z`.

### What was ruled out

| Hypothesis | Test | Result |
|---|---|---|
| `robots.txt` forbids us | Read the live file | `User-agent: * / Disallow:` — nothing is disallowed |
| We were crawling too fast | Re-ran with 8 s between requests | Still HTTP 403 |
| Our User-Agent is blocked | `curl` sent the **same** User-Agent to the **same** URL at the same moment | **HTTP 200**, 622,876 bytes |
| Our own policy checks refused it | The 403s are origin responses, not AUra refusals | Confirmed |

The first attempt did run too fast — a defect in our rate limiter meant each
crawl job built its own limiter and so never paced itself. That was fixed and
the 8-second re-run still returned 403, so pacing was not the cause.

### Conclusion

The block is at the edge/WAF layer and keys on client characteristics other
than User-Agent, since an identical request from `curl` succeeds.

**We did not attempt to work around it.** No fingerprint impersonation, no
proxy rotation, no alternative HTTP client, no retry storm. Defeating a bank's
bot protection without permission is not something we will do, which is why
this request exists instead. All crawling is stopped — see §4.

---

## 4. Current state

### Re-verified 19 December 2026

The block was independently re-tested, because an edge rule can change and it
would be wrong to keep asking for access that is no longer needed. It has not
changed, and the shape of it is now clearer:

| Request | `curl` | AUra's HTTP client (httpx) |
|---|---|---|
| `GET /robots.txt` | 200 | **200** |
| `GET /sitemap.xml` | 200 | **403** |
| `GET /` | 200 | **403** |
| `GET /debit-card-services` | 200 | **403** |

Both clients sent the same User-Agent and the same `Accept` and
`Accept-Language` headers, over HTTP/1.1, seconds apart. Varying
`Accept-Encoding`, and dropping the extra headers entirely, changed nothing.
`robots.txt` is served to both — it is the only path that is.

The live `robots.txt` grants `User-agent: * / Allow: /`, with the only
site-wide exclusion being `/sample-homepage`; the many `Disallow: /` lines
belong to named scraper and email-harvester agents, not to us. **The site's
stated policy permits this crawl. A technical control at the edge prevents
it.** That gap is precisely what this request asks AU Bank to close.

Discovery was re-run the same day against the bank's live sitemaps: 3,394
URLs, of which 820 classify as relevant and 2,574 are excluded with a recorded
reason. Five eligible URLs were attempted at the committed pacing; all five
returned 403 and the run was stopped. Those five failures are visible on the
admin dashboard as `HTTP 403: 5`, with a note that retrying will not clear
them.

**No workaround was attempted.** Matching another client's TLS fingerprint
would defeat the control rather than satisfy it, and that is not something we
will do without the bank's permission.

### Standing state

- 195 sources approved, crawling **disabled** on every one of them.
- 5 sources left pending (support and premium-banking URLs the allowlist
  guard declined).
- All 195 crawl jobs cancelled, with retry timers cleared. Nothing will
  resume on its own.
- Approval has been **kept**. Resuming is a configuration change, not a
  re-approval exercise.

No third-party banking content has been ingested as a substitute. An assistant
that answered AU Bank questions from another bank's published terms would be
worse than one that declines to answer.

---

## 5. What happens when a corpus is supplied

Already built and tested; no further development is needed to accept a pack.

1. AU Bank supplies files plus a manifest: filename, the official URL each
   represents, and optionally the date the content takes effect.
2. `python scripts/import_corpus.py --pack <dir> --manifest <csv> --dry-run`
   resolves every row against the approved sources and reports problems
   before anything is uploaded.
3. The same command without `--dry-run` imports each file through
   `POST /api/v1/admin/sources/{id}/import`.

Per file, AUra records: who supplied it, the operator's reference, the date AU
Bank produced it, the date we imported it, the effective date, the official URL
it represents, its content hash, and its version number. Superseded versions
are retained, so a citation stays resolvable after the content changes.

Re-importing an unchanged file creates nothing. A quarterly refresh can be run
as the whole pack; only what actually changed produces a new version.

Accepted formats: PDF, HTML export, CSV, plain text, Markdown.

See [`docs/corpus.md`](corpus.md) for the full operator procedure.

---

## 6. Contact and handling

- Supplied content will be used to answer factual questions about AU Bank's
  published products and terms, with the source URL and effective date cited
  on every answer.
- Content is stored with tenant isolation and is not sent to any third-party
  service for processing. Embeddings are generated locally.
- A refresh cadence, a takedown route and a review contact can be agreed
  before any supplied content is used.

*Contact details to be completed by the AUra team before this is sent.*
