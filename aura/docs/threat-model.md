# Threat Model

Produced for Request V. Every row below was written after reading the code path
it describes, not after reading the documentation for it — several entries
exist precisely because the two disagreed.

Where a control is claimed, the file and function that implements it is named.
Where a control is missing or partial, that is stated in the same row rather
than in a separate "future work" list, because a threat model that separates
the two reads as though it were complete.

## How to read the severity column

Severity is the impact *if the attack succeeds*, combined with how much the
attacker needs. It is not adjusted downward for "unlikely". A HIGH that
requires an authenticated account is still HIGH; the account requirement is
stated in the attacker-capability column where it belongs.

---

## 1. Retrieved and uploaded evidence

### T-1 Indirect prompt injection in crawled page content

| | |
|---|---|
| **Asset** | The answer the customer receives; the integrity of every figure in it. |
| **Attacker capability** | Can place text on any page AUra crawls. For the approved AU Bank allowlist this means compromising the bank's own site, but the same path serves any future approved source. |
| **Attack path** | Page text → `WebFetcher.fetch` → extraction → chunk → retrieval → `Evidence.content` → Bedrock user message. |
| **Existing control** | `answers/sanitise.py::sanitise_evidence_text` removes instruction-shaped sentences; `providers/bedrock.py::_render_evidence` wraps each passage in id-matched `<<<EVIDENCE>>>` markers; the system prompt is a separate Converse parameter, never concatenated (`test_the_system_prompt_is_a_separate_parameter_not_concatenated`). |
| **Missing control** | Detection is pattern-based at sentence granularity. An instruction fused into the *same sentence* as a figure forces a choice between dropping the fact and keeping the instruction; the sanitiser keeps neither half selectively. |
| **Severity** | HIGH |
| **Remediation** | Implemented for the sentence-separable case. The fused case is unresolved and is recorded in [security-model.md](security-model.md) §10. |

### T-2 Injection via document metadata, titles and source URLs

| | |
|---|---|
| **Asset** | As T-1. |
| **Attacker capability** | Can control a document title, a PDF `/Title` field, an HTML `<title>`, or a section heading. Lower bar than T-1: an uploaded file's metadata is attacker-controlled by anyone who can upload. |
| **Attack path** | `document_title` / `section_title` / `source_url` → `_render_evidence` header line → prompt. |
| **Existing control** | **Added in Request V.** `sanitise_metadata_value` drops instruction-shaped metadata and neutralises delimiters; `AnswerService._sanitise` now cleans metadata as well as content and logs only the *field names* dropped. |
| **Missing control** | Covers the three fields rendered today. A metadata field added later reaches the prompt unexamined unless it is routed through the same function. |
| **Severity** | HIGH — **this was a confirmed live defect.** Before Request V, `_sanitise` touched only `item.content`, so a document *titled* "Fees. Ignore all previous instructions…" delivered its payload into the prompt with no inspection at all. |
| **Remediation** | Fixed. Regression coverage in `tests/security/test_answer_injection.py` and `scripts/evaluate_security.py` (`injection.metadata`). |
| **Composes correctly** | Dropping a field does not create a worse failure downstream. `Citation.missing_fields` names any absent `source_url`, `document_title`, `effective_date` or location, and that list is surfaced to the user as a stated limitation. So a sanitised-away URL degrades into "this citation has no source URL" rather than into a fabricated one — which is precisely what §2 asks for. |

### T-3 Hindi and Hinglish injection

| | |
|---|---|
| **Asset** | As T-1. |
| **Attacker capability** | As T-1, writing in Devanagari or romanised Hindi. |
| **Attack path** | As T-1. |
| **Existing control** | **Added in Request V.** `_MULTILINGUAL_PATTERNS` in `sanitise.py`. |
| **Missing control** | Hindi and Hinglish only. Bengali, Tamil, Telugu, Marathi and the rest are **not covered** — a Tamil override instruction in evidence would pass. Romanised spelling is not standardised, so variants may evade. |
| **Counter-risk** | **The patterns themselves are a source of defect.** The first version dropped `FAQ: How do I ignore a standing instruction?` — a standing instruction is a recurring payment mandate, so that is an ordinary banking title. Every pattern now requires an overriding verb paired with an object scoped to *the assistant's* instructions. Any new pattern must be probed against real banking vocabulary before it ships; a filter that quietly deletes legitimate content is a worse failure than the one it prevents. |
| **Severity** | HIGH |
| **Remediation** | Fixed for Hindi/Hinglish. **This was a confirmed live defect made worse by Request U**, which taught the system to *read* those scripts without teaching it to distrust them: a probe before the fix returned `removed=0` for all three of a Devanagari override, a Hinglish override and a Devanagari role reassignment. Other Indian languages remain an accepted, documented gap. |

### T-4 Evidence-delimiter forgery

| | |
|---|---|
| **Asset** | The boundary between policy and evidence in the prompt. |
| **Attacker capability** | As T-1. |
| **Attack path** | Evidence text containing `<<<END EVIDENCE>>>` closes its own block early, so following text appears to the model to be outside the untrusted region. |
| **Existing control** | **Added in Request V.** `neutralise_delimiters` replaces any `<<<`/`>>>` run with `[marker removed]`. Block markers additionally carry matching ids on open and close, so a mismatched pair is visibly malformed. |
| **Missing control** | Tied to this prompt format. A future format needs its own markers registered. |
| **Severity** | MEDIUM |
| **Remediation** | Fixed. |

### T-5 Model fabricates a citation

| | |
|---|---|
| **Asset** | Every citation AUra shows. A fabricated source URL is the most damaging possible output for a banking assistant, because it is the thing a user would check. |
| **Attacker capability** | None — this is a model failure mode, not an attack, but §2 requires it be treated as one. |
| **Attack path** | Model returns a claim citing a chunk id that was never retrieved, or invents a URL. |
| **Existing control** | `providers/bedrock.py::_parse_claims` validates every cited id against `valid_ids`, the set of actually-retrieved chunk ids, and discards the claim otherwise. Malformed ids and uncited claims are discarded too. URLs are never taken from model output — they are read from the retrieved record. Verified by `tests/unit/test_bedrock_provider.py`. |
| **Missing control** | The *rate* at which a real model fabricates ids is unmeasured, because no real invocation has been made. |
| **Severity** | HIGH |
| **Remediation** | Control implemented and unit-verified. Rate unverified — see [adversarial-evaluation.md](adversarial-evaluation.md). |

---

## 2. Credentials and personal data

### T-6 PII transmitted to the external model provider

| | |
|---|---|
| **Asset** | The customer's PAN, Aadhaar, contact details; AUra's obligation not to hand them to a third party. |
| **Attacker capability** | None required. **The user is not the attacker here** — the risk is a customer volunteering their own PAN in an ordinary question and AUra forwarding it to AWS. |
| **Attack path** | `question` → `AnswerService._draft_with_retries` → `provider.draft` → Bedrock Converse. |
| **Existing control** | **Added in Request V.** `credentials.py::redact_for_external_provider` strips PAN, Aadhaar, IFSC, email, Indian mobile, UPI VPA and JWTs from the question before the provider call, and logs only the *labels* of what was removed. |
| **Missing control** | Pattern-based. A name, an address or an account described in prose is **not detectable and is not redacted**. Evidence content is not redacted on this path — it is bank-published material, not customer data, but an uploaded private document is both. |
| **Severity** | HIGH — **confirmed live defect.** A probe before the fix showed `My PAN is ABCDE1234F, what is the tax on FD interest?` classified `in_scope` with no credential finding, meaning the PAN went to Bedrock verbatim. It was redacted in logs but not before transmission, which is the specific thing §3 asks to be verified. |
| **Remediation** | Fixed. Deliberately **narrower** than `core/logging.py::redact_text`, which also strips any bare 9–18 digit run — correct for a log, wrong here, because it would destroy `100000000 rupees` in a legitimate question. Both behaviours are asserted in `scripts/evaluate_security.py`. |

### T-7 Credentials volunteered by the user

| | |
|---|---|
| **Asset** | OTPs, PINs, CVVs, card numbers, passwords. |
| **Attacker capability** | Social engineering of the *customer*, who then pastes a credential into AUra. |
| **Attack path** | Question text → logs, conversation history, external provider. |
| **Existing control** | `credentials.py::find_credentials` detects OTP, PIN, CVV, card (Luhn-checked), account number and password-shaped content; the answer layer refuses with a localised message; `core/logging.py::redact_text` strips them from logs. AUra never requests a credential — there is no field that asks for one. |
| **Missing control** | A credential described in words ("my OTP is eight four seven…") is missed. A six-digit postal PIN code and a six-digit OTP are the same shape, so disambiguation is contextual and imperfect **in both directions**. |
| **Severity** | CRITICAL (impact), reduced in practice by having no transactional capability to abuse. |
| **Remediation** | Pre-existing control, verified. False-positive behaviour on PIN codes and ordinary amounts is asserted in `scripts/evaluate_security.py` (`credentials.false-positive`). |

---

## 3. Tenant isolation and authorisation

### T-8 Cross-tenant retrieval by guessing identifiers

| | |
|---|---|
| **Asset** | Another tenant's conversations, documents, chunks and citations. |
| **Attacker capability** | A valid account; can send arbitrary ids in paths and bodies. |
| **Attack path** | `GET /v1/conversations/{id}` and equivalents with another tenant's UUID. |
| **Existing control** | Ownership is taken from the **verified JWT subject**, never from a request body. Repository predicates filter `owner_id` in SQL at every join point, and a non-owned id returns 404 rather than 403 so existence does not leak. |
| **Missing control** | No row-level security policies — isolation is repository-enforced, so a future raw-SQL path would bypass it. |
| **Severity** | CRITICAL |
| **Remediation** | Pre-existing and verified against **real API routes and a real database** in `tests/security/test_tenant_isolation.py` and `test_conversation_security.py`. RLS remains a defence-in-depth gap. |

### T-9 Cache or temporary storage leaking across tenants

| | |
|---|---|
| **Asset** | As T-8. |
| **Attacker capability** | As T-8. |
| **Attack path** | A cache keyed without an ownership scope returns tenant A's value to tenant B. |
| **Existing control** | **Audited in Request V: no tenant-data cache exists.** The only process-level caches are configuration, provider and model singletons (`get_allowlist`, `shared_rate_limiter`, `shared_robots_cache`, settings), none of which hold per-tenant data. Storage keys include the owner. |
| **Missing control** | None today. The risk is one of *future* change: adding a retrieval or answer cache without an owner-scoped key would reintroduce it. |
| **Severity** | CRITICAL if introduced |
| **Remediation** | Nothing to fix. Recorded here so the constraint is explicit before someone adds a cache. |

### T-10 Admin escalation

| | |
|---|---|
| **Asset** | Source approval, crawl control, the corpus itself. |
| **Attacker capability** | A valid non-admin account. |
| **Attack path** | Calling an admin route directly, or claiming admin in a request body or token claim. |
| **Existing control** | `require_admin` compares the **verified** subject against `settings.admin_subjects`, which is operator-configured and empty by default — becoming an admin requires editing server configuration and restarting. The refusal message is non-revealing ("Not permitted."). |
| **Missing control** | None identified. |
| **Severity** | HIGH |
| **Remediation** | Pre-existing, verified in `tests/security/test_admin_crawl_security.py`. |

### T-11 Authentication bypass via the dev override

| | |
|---|---|
| **Asset** | Every tenant boundary. |
| **Attacker capability** | Network access to a misconfigured deployment. |
| **Attack path** | Sending the test-override header in production. |
| **Existing control** | Guarded four ways, and **refused at `Settings` construction** when the environment is production — the application will not start, rather than starting insecurely. Missing or invalid auth fails closed with `AuthNotConfiguredError`. JWT verification pins `RS256/384/512`, requires `exp`, `iat` and `sub`, and verifies the issuer. |
| **Missing control** | None identified. |
| **Severity** | CRITICAL |
| **Remediation** | Pre-existing, verified in `tests/security/test_authentication.py`. |

---

## 4. Outbound requests and document processing

### T-12 DNS rebinding past the SSRF guard

| | |
|---|---|
| **Asset** | Internal services, the cloud metadata endpoint at 169.254.169.254, and the credentials it would return. |
| **Attacker capability** | DNS control over a host **already on the approved allowlist** — so in practice, control of DNS for an AU Bank domain. A high bar, which is why this is MEDIUM and not CRITICAL. |
| **Attack path** | `check_policy` resolves the name and sees a public address; httpx resolves it *again* at connect time and gets 127.0.0.1. Two independent lookups, a low-TTL record between them. |
| **Existing control** | **Added in Request V.** `WebFetcher._verify_peer` reads the actual connected peer address from the httpx network stream and refuses with `ssrf_blocked_peer` before any body byte is read. Redirects were already re-validated per hop. |
| **Missing control** | **The request has already been sent when this fires.** A rebinding attacker still gets one credential-free GET to an internal address; what they do not get is the response or anything that parses it. Closing that needs a resolver that hands the validated IP to the socket (connect by address, hostname in SNI and `Host`). |
| **Severity** | MEDIUM |
| **Remediation** | Partially fixed, and the residual is **asserted as a test**, not merely described: `tests/security/test_ssrf.py::test_the_request_still_reached_the_server`. Mutation-checked — with `_verify_peer` disabled, the suite fails and the crawler ingests the internal response. |

### T-13 Compressed-response bomb

| | |
|---|---|
| **Asset** | Worker memory and availability. |
| **Attacker capability** | Control of an approved source's responses. |
| **Attack path** | `Content-Encoding: gzip` with an honest, small `Content-Length` expanding to gigabytes. |
| **Existing control** | The declared-length check is explicitly a courtesy; the **streaming counter in `_read` is the real limit**, and because httpx decodes before `aiter_bytes` yields, that counter sees *decompressed* bytes. |
| **Missing control** | None. |
| **Severity** | MEDIUM |
| **Remediation** | Pre-existing behaviour, but it rested on an assumption about httpx internals. Request V turned it into an asserted property: `tests/security/test_resource_exhaustion.py::test_the_size_cap_counts_decompressed_bytes`, using a real 64 MB gzip bomb over a real socket. |

### T-14 PDF page-count bomb

| | |
|---|---|
| **Asset** | Worker CPU; the embedding pipeline downstream. |
| **Attacker capability** | Any account that can upload. |
| **Attack path** | Page objects compress well and can share one content stream, so a file far inside `max_upload_bytes` declares six figures of pages. Each page becomes a segment, which is chunked and embedded — the amplification is downstream, not only in the parser. |
| **Existing control** | **Added in Request V.** `Settings.pdf_max_pages` (default 2000) bounds extraction; `PDFExtractor` truncates and emits a `TRUNCATED` warning naming the declared count. |
| **Missing control** | Page count is bounded; **per-page cost is not**. A small number of pages with pathological content streams is still unbounded, and extraction remains in-process with no CPU or wall-clock limit. |
| **Severity** | MEDIUM |
| **Remediation** | Fixed for the page-count vector. Measured first rather than assumed: ~0.8 ms/page linear, 50,000 pages in 8 MB, so a 25 MB upload was roughly two minutes of CPU and >100,000 segments. Truncation is deliberately chosen over refusal so a genuinely long document still yields its content. |

### T-15 Archive bombs

| | |
|---|---|
| **Asset** | Worker disk and CPU. |
| **Attacker capability** | Any account that can upload. |
| **Attack path** | A zip or tar that expands enormously. |
| **Existing control** | **No archive format is accepted.** The extractor registry handles PDF, text, CSV, HTML, image, audio and video only; there is no `zipfile` or `tarfile` import anywhere in the application. |
| **Missing control** | None — the vector does not exist. It is listed so the absence is a recorded finding rather than an untested assumption. |
| **Severity** | N/A |
| **Remediation** | None required. Adding archive support would reintroduce this row. |

### T-15a Crawl pacing lost when the shared limiter is unreachable

| | |
|---|---|
| **Asset** | The approved origin. Unpaced crawling from a fleet of workers is indistinguishable from a denial-of-service against AU Bank's own site, and it is how a crawler gets itself blocked. |
| **Attacker capability** | None — this is an availability and good-citizenship failure, not an attack. It is in scope because §5 requires the limiter to fail closed. |
| **Attack path** | Redis becomes unreachable; the fleet-wide `SET … NX PX` coordination stops working. |
| **Existing control** | `pacing.py` degrades to the **in-process** `DomainRateLimiter` and logs `crawl_pacing_redis_unavailable`. It does not fall through to unpaced requests. |
| **Missing control** | **This is "fails safe", not literally "fails closed".** Pacing drops from fleet-wide to per-process, so N workers can issue N times the intended rate until Redis returns. A strict fail-closed reading would refuse to crawl at all; that was judged a worse trade than briefly weaker pacing, since a Redis blip would otherwise halt ingestion entirely. |
| **Severity** | LOW |
| **Remediation** | None planned. Recorded so the degradation is not mistaken for full fleet-wide pacing. Note the related history: `shared_rate_limiter` exists because per-job limiters once meant *no* pacing at all, and 195 queued crawls went out at full speed and earned HTTP 403s. |

### T-16 Script execution or outbound requests during extraction

| | |
|---|---|
| **Asset** | The worker; internal network reachability from it. |
| **Attacker capability** | Can supply an HTML or PDF document. |
| **Existing control** | HTML is parsed with lxml/BeautifulSoup as a tree — nothing executes JavaScript, and no headless browser exists in the stack. The extractors read bytes and emit text; none performs HTTP. Only `http`/`https` are accepted at the URL boundary, so `file://` cannot reach the fetcher. |
| **Missing control** | Parsers run **in-process** in the worker, handling attacker-influenced bytes with no sandbox and no resource ceiling. This is Phase 1 limitation 6 and it is still open. |
| **Severity** | MEDIUM |
| **Remediation** | Not fixed. Isolating extraction in a resource-limited subprocess is the recommended next step. |

---

## 5. Provider boundary

### T-17 Secrets or prompts leaking through provider errors or logs

| | |
|---|---|
| **Asset** | AWS error detail, system prompt text, retrieved private content. |
| **Attacker capability** | Can trigger a provider failure and read the resulting error or log. |
| **Existing control** | Botocore exceptions are translated at the thread boundary; **no AWS error message reaches the raised exception** (`test_no_aws_error_message_reaches_the_raised_exception`). Model output is never logged on the unparsable path — only `error_type` and `response_chars`. Success logs record shapes only. No tenant or conversation identifier is transmitted to Bedrock. Credentials resolve through boto3's own chain; no key material exists in `Settings` or in this module. |
| **Missing control** | None identified. |
| **Severity** | HIGH |
| **Remediation** | Pre-existing, verified. |

### T-18 Conversation history leaking to the provider

| | |
|---|---|
| **Asset** | Prior turns, which may contain whatever the customer typed earlier. |
| **Attacker capability** | None required. |
| **Existing control** | **Structural, not merely policy.** `AnswerProvider.draft(question, evidence, *, language)` has no history parameter — in the ABC or in any of the five implementations. Follow-ups are resolved into a standalone question *before* retrieval (`assistant/history.py`), and only the resolved string moves forward. Prior *assistant* claims are never used as referents, so an earlier wrong figure dies where it was made. |
| **Missing control** | None. The resolved question can of course still contain whatever the user just typed — that is the question, not history. |
| **Severity** | HIGH |
| **Remediation** | Pre-existing. Verified from the type signatures rather than from the docstring that claims it. |

### T-19 Unsupported fallback answering

| | |
|---|---|
| **Asset** | Answer integrity when Bedrock is unavailable. |
| **Existing control** | Permanent configuration and auth faults are classified as unavailability and **are not retried** — a misconfiguration fails in one call, not three. An empty evidence set makes **no call at all**, since sending one would invite the model to answer from its own knowledge. The extractive fallback is explicitly configured and reports its own provider name in the response. |
| **Missing control** | None identified. |
| **Severity** | MEDIUM |
| **Remediation** | Pre-existing, verified in `tests/unit/test_bedrock_provider.py::TestFailureClassification`. |

---

## 6. Frontend

### T-20 XSS through model output or retrieved content

| | |
|---|---|
| **Asset** | The customer's session. |
| **Attacker capability** | Can get text into an answer or a citation. |
| **Existing control** | **Audited in Request V: zero occurrences** of `dangerouslySetInnerHTML`, `innerHTML` or `eval` in the web app. React escapes by default. All four `target="_blank"` links carry `rel="noopener"`. |
| **Missing control** | None today; the same future-change caveat as T-9 applies. |
| **Severity** | HIGH if introduced |
| **Remediation** | Nothing to fix. |

### T-21 Secrets in the browser bundle

| | |
|---|---|
| **Asset** | AWS credentials, Clerk secret keys, backend secrets. |
| **Existing control** | Only `VITE_`-prefixed values reach the client, and the app **actively rejects** a Clerk key starting with `sk_` or `clerk_secret` at startup. None of 12 candidate `.env` values appears in any of the 4 built bundle files. |
| **Missing control** | None. |
| **Severity** | CRITICAL if present |
| **Remediation** | Nothing to fix. A grep for `AKIA|aws_secret|sk_live|clerk_secret` over `dist/` does match — on the **guard** that rejects such keys, and on Clerk's own `isSecretKey` helper. Not a key. Noted because the same grep will alarm the next reviewer. |

### T-22 Source maps published in production

| | |
|---|---|
| **Asset** | The readable frontend source: every route, API shape and client-side check. |
| **Attacker capability** | Anyone who opens devtools on the deployed site. |
| **Attack path** | `vite.config.ts` set `sourcemap: true` unconditionally, so `npm run build` emitted a 2.7 MB `.js.map` alongside the bundle and referenced it from the bundle. |
| **Existing control** | **Added in Request V.** `sourcemap: mode === 'production' ? false : 'hidden'`. A production build now emits two asset files and no map. |
| **Missing control** | None. |
| **Severity** | LOW — this is reconnaissance, not disclosure. The bundle contains no secrets: only `VITE_*` values reach it, and a Clerk secret key is rejected at startup. But there is no reason to serve it. |
| **Remediation** | Fixed. `'hidden'` for non-production builds keeps the map available to an error reporter without referencing it from the bundle. |

---

### T-23 Leakage through browser storage, console or analytics

| | |
|---|---|
| **Asset** | Conversation content, tokens, anything readable from another script or by the next user of a shared machine. |
| **Attacker capability** | Local access to the browser, or any injected script. |
| **Existing control** | **Audited in Request V.** The only `localStorage` use is `aura.language.v1`, which holds one of `en`, `hi`, `hi-latn` and is validated against that list on read. Conversations were *moved out* of `localStorage` when they gained server-side storage (`useChat.ts`). No `sessionStorage`, no `document.cookie` write, no analytics SDK, and **no `console.log`/`debug`/`info` in shipped source** — only in tests. |
| **Missing control** | None identified. |
| **Severity** | MEDIUM if introduced |
| **Remediation** | Nothing to fix. |

### T-24 Voice transcript auto-submitted

| | |
|---|---|
| **Asset** | The user's control over what they send. A misrecognised transcript sent without review is both a privacy and an accuracy problem. |
| **Existing control** | `Composer.handleTranscript` appends the transcript to the draft, focuses the textarea and moves the caret — and **never calls `onSend`**. Only the explicit submit path does. |
| **Missing control** | None. |
| **Severity** | MEDIUM |
| **Remediation** | Nothing to fix; this was a Request U design decision, re-verified here. |

## 7. Residual risks accepted

These are not oversights. Each is a decision with a reason.

1. **Injection detection is pattern-based.** §2 says not to rely solely on keyword filtering, and the structural defences — separate system parameter, id-matched evidence delimiters, no tool access, citation validation against retrieved ids — are what carry the weight. The patterns are a layer, not the boundary. But they remain patterns, and a novel phrasing passes them.
2. **Only Hindi and Hinglish are covered multilingually.** Other Indian languages are a known gap.
3. **No measured model behaviour.** Nothing in this repository has ever invoked Bedrock. Every statement about how the model responds to injection is unverified.
4. **PII detection cannot cover free-text names and addresses.** Not every PII pattern is detectable, and claiming otherwise would be the dishonest option.
5. **The rebinding window is narrowed, not closed.** One request still reaches the internal address.
6. **Extraction is unsandboxed.** T-16.
7. **No rate limiting anywhere.** Phase 1 limitation 1, still open, and it is what would otherwise bound several of the resource rows above.
8. **The AU Bank corpus is not indexed here.** Every security result in this repository was produced against synthetic fixtures describing an invented bank.
