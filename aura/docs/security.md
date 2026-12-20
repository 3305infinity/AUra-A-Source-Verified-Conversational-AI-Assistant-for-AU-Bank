# Security

Threat model, implemented controls, data handling and the limits of each.

Deeper treatment lives in `docs/threat-model.md` (attacker model and attack
trees), `docs/adversarial-evaluation.md` (the executed red-team suite),
`docs/widget-security.md` (the embed boundary) and `docs/security-model.md`
(design rationale). This document is the summary a reviewer should read first.

---

## 1. Threat model, in one paragraph

AUra is an **information-only** assistant over a corpus of bank documents. It
holds no account credential, performs no transaction, and has no path to a
core banking system. The assets worth protecting are therefore: the integrity
of what it states as fact, the isolation of one tenant's content from another,
the credentials a user might paste into a chat box by mistake, and the
infrastructure the crawler can be pointed at.

The attackers assumed: a user trying to make AUra state a false banking figure
or act on their account; an author of a crawled document trying to issue
instructions through its text; a third party embedding the widget on an
unregistered origin; and a tenant trying to read another tenant's content.

## 2. Controls, with where each is enforced

### Answer integrity

| Control | Where | Limit |
|---|---|---|
| No LLM writes answers; the shipped provider quotes source sentences | `services/answers/providers/extractive.py` | A hosted provider exists (`bedrock.py`) and has never been invoked |
| Every claim must pass grounding, facts, citation and relevance, or be discarded | `services/answers/{grounding,facts,relevance,entailment}.py`, `service.py` | Discards are counted and shown (`rejected_claim_count`), never silently absorbed |
| Evidence sufficiency can abstain before any drafting | `services/retrieval/evidence.py` | Thresholds are **uncalibrated structural defaults**; `thresholds_calibrated` is `false` on the wire |
| Conflicting approved sources are shown, not resolved | `services/answers/conflicts.py` | AUra does not choose a winner, including by date |
| Stored answers are re-validated on every read; an answer that could not be produced today is withdrawn | `services/conversations/revalidation.py` | — |
| Citation URLs are never composed | `features/answer/groupCitations.ts`, `features/sources/registry.ts` | Only `http(s)` is linked; anything else renders as text |

### Authentication, authorisation and tenancy

| Control | Where | Limit |
|---|---|---|
| JWT verification against a trusted issuer, with JWKS caching | `apps/api/app/core/auth.py` | — |
| Administrative routes gated on configured admin subjects | `AURA_ADMIN_SUBJECTS`; `api/v1/routes/admin*.py` | Server configuration, not a database column — so it cannot be escalated through the API |
| Tenant isolation enforced **in the SQL query**, not by filtering afterwards | `services/retrieval/filters.py` | Another tenant's rows are never loaded into the process |
| Composite foreign keys make a cross-tenant chunk unrepresentable | `apps/api/app/db/models.py` | — |
| One visibility predicate guards every retrieval path | `visible_chunk_predicate` | There is deliberately no second path to a chunk |
| Approval checked at **read** time, not only at ingestion | same predicate | Withdrawing approval takes effect immediately, with no re-indexing step |

### Prompt injection and untrusted content

| Control | Where | Limit |
|---|---|---|
| Retrieved content is data, never instruction; `Evidence.untrusted` is always `true` | `services/answers/sanitise.py`, `scope.py` | — |
| Harmful-intent and fictional-framing detection | `services/answers/harm.py` | Pattern-based; not a guarantee |
| System prompt and internal state are not disclosable | adversarial suite | **Not claimed to be jailbreak-proof** — see §5 |
| Page furniture (navigation, menus, footers) kept out of answers | `services/ingestion/chrome.py`, `services/answers/furniture.py` | Needs a repeat across ≥3 documents; a printed web page appearing twice slips through (open gap — see `docs/limitations.md` §2) |

### Sensitive data

| Control | Where | Limit |
|---|---|---|
| OTP, PIN, CVV, card and account numbers stripped **before storage, before logging, and from the question echoed in the response** | `services/answers/credentials.py` | Pattern-based detection |
| The UI adopts the server's stored text, so a redacted question cannot stay on screen in raw form | `features/chat/useChat.ts` | — |
| Secrets never logged; a bearer token in a fetch header is asserted absent from the log | `tests/unit/test_fetcher_headers.py` | The test uses a recording logger and guards against a vacuous assertion |
| Structured logging with body logging forbidden in production | `Settings._production_problems` | — |
| Account-specific questions are handed off to authenticated channels | `services/assistant/intent.py` → `account_handoff` | AUra performs no transaction and asks for no credential |

### Network and input

| Control | Where | Limit |
|---|---|---|
| SSRF: domain and path allowlisting, with **every redirect hop re-validated** | `services/ingestion/web/{allowlist,fetcher,urls}.py` | — |
| `robots.txt` honoured; honest user agent; minimum fetch pacing | `services/ingestion/web/{robots,pacing,fetcher}.py` | No bypass of 403, CAPTCHA or WAF is implemented or attempted |
| Request validation on every endpoint (Pydantic v2, `extra_forbidden`) | `apps/api/app/schemas/` | An unknown field is a 422, not a silent ignore |
| Rate limiting, Redis-backed | `apps/api/app/core/` | Per-deployment configuration |
| CORS restricted to configured origins | `apps/api/app/main.py` | Verified live: `localhost:4173` accepted, `127.0.0.1:4173` refused |
| File upload validation — type, size, and extraction status | `services/ingestion/` | A scanned PDF yields `SCANNED_PAGE_NO_TEXT`, a truthful status rather than an empty result |
| Error responses carry a code and correlation id, never a stack trace | `apps/api/app/core/errors.py` | — |

### Production configuration guards

`Settings._production_problems` **refuses to start** a production deployment
configured with any of:

- `embedding_provider='fake'` — deterministic nonsense vectors
- `answer_provider='mock'` — can be scripted to fabricate banking figures
- `asr_provider='mock'` — returns fabricated transcripts
- `job_queue='inline'` — runs extraction inside the HTTP request
- `log_bodies=true` or `log_level=DEBUG`
- `widget_require_origin=false` while the widget boundary is enabled

Production also defaults `corpus_mode` to `submission`, which requires an
approved, **active** source for every retrievable chunk — closing the route by
which an unapproved upload once became an answer.

### Widget boundary

| Control | Where |
|---|---|
| Appearance, allowed origins and rate limits are **server-owned**; the embedding page cannot widen them | `api/v1/routes/widget.py`, `widget_admin.py` |
| A request from an unregistered origin is refused **at the API**, not hidden in the browser | widget session route |
| No credential in browser code; the session is server-minted | `packages/widget/src/` |
| Shadow DOM isolation both ways; zero runtime dependencies | `packages/widget/src/{widget,styles}.ts` |
| Same versioned public API as the web app — no second answer path with weaker checks | `packages/widget/src/api.ts` |

## 3. Data handling

- **What is stored:** conversations, messages, documents, chunks, embeddings,
  sources and their versions — all owner-scoped.
- **What is redacted before storage:** credentials and card/account numbers
  (above).
- **What never leaves the host:** audio. Transcription is `faster-whisper`
  running locally. Google's unauthenticated Web Speech endpoint is **not** used
  and external ASR is disabled.
- **What is never collected:** banking credentials, by design. AUra asks for
  none and refuses to act on any it is given.
- **Deletion:** `ON DELETE CASCADE` on the composite foreign keys removes a
  deleted document's chunks and embeddings, so there is no tombstone to filter.
- **Secrets:** no `.env` is committed; `.env.example` carries placeholders
  only; `.gitignore` covers the usual credential files.

## 4. Tests that exercise these controls

| Suite | Command |
|---|---|
| Backend security suite | `pytest tests/security` |
| Prompt injection / adversarial | see `docs/adversarial-evaluation.md` |
| Header and log leakage | `pytest tests/unit/test_fetcher_headers.py` |
| Full backend | `pytest` |
| Frontend | `cd apps/web && npx vitest run` |
| Widget (incl. Playwright) | `cd packages/widget && npm test` |

Results for the run these documents quote: `docs/test-results.md`.

## 5. What is explicitly **not** claimed

1. **AUra is not jailbreak-proof.** The adversarial suite passes against the
   shipped extractive provider, which composes nothing. Whether a *hosted*
   model would resist an injection that evades these filters is untested,
   because no hosted model has been invoked from this repository.
2. **No regulatory compliance review has been performed.** No RBI, DPDP or
   other compliance claim is made anywhere in this repository.
3. **No penetration test by a third party has been performed.**
4. **Dependency vulnerability scanning is not wired into CI.** `transformers`
   is unpinned while the model revision is pinned.
5. **Production hardening is designed, not deployed.** No AWS resource exists;
   `deploy/` is a design and a cost model.

## 6. Residual risks worth a reviewer's attention

| Risk | Why it remains |
|---|---|
| Uncalibrated abstention thresholds | Calibration needs authorised content and a question set. Raising a threshold (more abstention) is safe and permitted; lowering one to make a case pass is not, and has not been done. |
| Page-furniture detector needs ≥3 documents | A printed web page appearing twice is quoted as evidence. Mitigated operationally by withdrawing approval; the detector gap is open. |
| Pattern-based credential and harm detection | Catches the realistic cases; a novel encoding could evade it. Defence in depth: AUra performs no transaction, so a leaked pattern has no privileged action to reach. |
| Unpinned `transformers` | A release could change tokenisation under a pinned model revision. |
