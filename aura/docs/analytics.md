# Analytics, feedback and operational visibility

What the admin dashboard shows, where each number comes from, and what it is
not.

Every figure is computed from `conversation_messages` and `answer_feedback` —
real persisted rows, not a counter that resets on deploy. If the dashboard
says 14 answers, 14 answers are in the database.

## Metric definitions

Stated here and in `services/analytics.py`, not in a chart legend. A
definition that lives only in a legend gets reinterpreted by whoever reads it
next.

| Metric | Definition | The misreading it invites |
|---|---|---|
| `total_questions` | Assistant turns in the window. | The matching user turns are **not** counted. One submission stores two rows, and counting both would double everything. |
| `by_state` | Distribution over `AnswerState`, read from the stored payload. | It is the state the user was actually shown, not a recomputation. |
| `by_intent` | Which workflow ran. | — |
| `by_language` | The answer's language, not the question's. | An English answer to a Hindi question appears under `en`, which is the honest reading. |
| `by_provider` | Which answer provider produced each answer. | — |
| `provider_failures` | Answers that ended `generation_failed`. | — |
| `retrieval_failures` | Answers that ended `insufficient_evidence`. | **Not a defect count.** Operationally the corpus did not contain, or retrieval did not surface, what was asked for. Abstaining is correct behaviour, and on an empty corpus it is the only correct behaviour. |
| `claims_total` / `claims_with_citations` | Claim-level counts, unnested from the stored payload in PostgreSQL. | — |
| `citation_coverage` | Cited claims ÷ all claims. **`null` when no claim was made.** | 0.0 would read as "nothing is cited" rather than "nothing was claimed". The dashboard renders "No data". |
| `latency` | Percentiles over `conversation_messages.latency_ms`. | See below. |
| `tokens` / cost | Reported as unavailable, with a reason. Never estimated. | See below. |

## Latency

Measured around answer generation only — `service.run(...)` — not the whole
HTTP request. Request parsing, auth and serialisation are excluded, so the
number tracks the thing an engineer can act on.

`percentile_disc`, not `percentile_cont`: a discrete percentile returns a
latency some request actually had. A continuous one interpolates between two
requests and reports a duration nobody experienced.

`sample_size` is not decoration. Latencies were only recorded from migration
`0007_answer_latency` onward; rows stored before it are excluded by the
predicate rather than counted as zero. Below 20 measurements `is_meaningful`
is false and the dashboard says the figure is not a service level — while
still showing it. Hiding it teaches an operator that the panel is broken.

## Token usage and provider cost

Both are reported as **unavailable, with a specific reason**, and neither is
estimated.

The extractive provider does not call a model: it selects sentences from
retrieved evidence, so there is no token count and no cost. Bedrock would
report `usage` on a `Converse` response, but **no Bedrock invocation has ever
been made from this repository** — no AWS credentials, no configured model id.

The reason distinguishes three cases, so an operator can tell "nothing calls a
model" from "the thing that would report this was never invoked" from "no
answers in the window".

Multiplying a token guess by a public price list would produce something that
looks like a measurement and is not one.

## Tenancy

| Endpoint | Scope |
|---|---|
| `GET /api/v1/analytics/answers` | This tenant's own answers, `owner_id` applied as a SQL predicate. |
| `GET /api/v1/admin/analytics/answers` | Every tenant. Admin only. |
| `GET /api/v1/feedback/summary` | This tenant's own feedback. |
| `GET /api/v1/admin/feedback/summary` | Every tenant. Admin only. |

The admin variants cross tenants for the same reason the source review queue
does: operational problems do not respect tenant lines. What makes them safe
is that **everything returned is a count or a percentile.** No question text,
no answer text, no comment, no conversation id and no user identity appears in
the response models — so there is no field through which one tenant could
learn anything about another.

Administrator status comes from `settings.admin_subjects`, compared against
the verified JWT issuer and subject, never from a column the API can write.

`tests/integration/test_analytics_flow.py` drives two tenants through real
conversations and real feedback submissions and asserts the boundary holds in
both directions: tenant A's totals exclude tenant B's turns, the admin
aggregate includes both, and a distinctive marker typed by one tenant appears
in neither response body.

## Query cost

Each metric is one grouped aggregate over an indexed `(owner_id, created_at)`
range, not a row scan into Python. Claim counting uses a correlated scalar
subquery over `jsonb_array_elements` — summing per-message counts rather than
joining against the unnest, because a join multiplies the outer row by its
claims and would silently count each message once per claim.

The window is bounded: 1 to 365 days, default 30, **no "all time" option**. An
unbounded aggregate over a table that grows with every answer is the query
that gets slower every week. Out-of-range values are a 422.

Nothing polls. The dashboard fetches once per mount and once per explicit
reload.

A payload whose shape the answer layer no longer produces cannot take the page
down: `jsonb_array_elements` raises on a scalar and `jsonb_array_length`
raises on a non-array, so both are guarded by a `jsonb_typeof` check that
treats anything unexpected as "nothing to count here".

## Feedback

### What a user can do

Mark an answer helpful or not helpful; optionally choose a reason (incorrect
answer, missing information, irrelevant result, incorrect citation, wrong
language, other); optionally add a short comment of up to 1000 characters;
correct it later; withdraw it.

### Credential screening

The comment box sits directly under a banking answer, which makes it the
likeliest place in the product for someone to type an OTP or a card number
along with "this is wrong for my account".

The comment is screened by `find_credentials` **before** the row is written.
A comment carrying something credential-shaped is refused as a 422 — the
submission does not happen. It is not redacted and stored, because redacting
means the value was written to disk and replicated first. The refusal names
the kind of credential found and never echoes the value, and the UI keeps what
the user typed so they can edit it rather than retyping a paragraph to find
out which part was the problem.

The UI warns about this before the box is used, not after.

### One answer, one opinion

`PUT`, not `POST`. A unique constraint on `(message_id, owner_id)` means a
double-click cannot create two rows however the client behaves. Resubmitting
updates the existing record; `201` means created, `200` means updated.

Withdrawal marks the row rather than deleting it, and withdrawn feedback stops
counting in every aggregate.

### What feedback is not

Feedback is a signal from readers. It is **never** treated as banking content,
never used to correct an answer automatically, and never becomes training data
on its own. A user who marks an answer wrong may reasonably assume they have
corrected it; the UI says explicitly that they have not.

### Ownership

A message id belonging to another tenant is a **404**, never a 403 — a 403
would confirm the message exists and let an attacker enumerate. The boundary
is enforced by a composite foreign key to `conversation_messages(id,
owner_id)` as well as by the query, so a handler that forgot a predicate still
could not cross it. Only assistant turns can be judged.

`tests/security/test_feedback_security.py` covers all of this, including a
direct-to-database test that the constraint holds without the API.

## What is not measured

Named here rather than left for a reader to discover.

* **Crawl freshness, ingestion failures, queue backlog and failed jobs** are on
  the crawl control plane, not this panel. See `docs/crawl-operations.md`.
* **Embedding failures** are counted in `processing_errors` by stage, not in
  the answer aggregate.
* **Rate limiting remains unimplemented.** It was recorded as an outstanding
  operational risk in Request V and still is. There is no abuse protection on
  the API, and no figure on this dashboard should be read as evidence of any.
  See `docs/security-model.md`.
* **Answer usefulness.** No model judges any output; see `docs/evaluation.md`.

## What is kept out of metrics and logs

No raw credentials, OTPs, card numbers, account numbers or unnecessary PII.
No complete prompts and no private retrieved content. Question text is never
logged — `assistant_intent_classified` logs `question_chars`, a length, for
exactly this reason. Feedback comments are never logged at all.
