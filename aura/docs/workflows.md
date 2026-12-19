# Banking workflows

`POST /api/v1/assistant/query` routes one question to one of nine workflows
and returns a structured result. The orchestration is a LangGraph
`StateGraph`; everything the workflows *do* — retrieval, grounding, citation,
conflict detection, arithmetic — is the existing code underneath.

> **What this is not.** There is no LLM anywhere in this layer. Routing is
> keyword matching, answers are quoted from approved documents by the
> `extractive` provider, and arithmetic is `Decimal`. Nothing here generates
> prose. Nothing here is conversational: each request is independent and there
> is no session history.

---

## The graph

```
START
  │
  ▼
classify ──────────────────────────────────────────────┐
  │  conditional on intent                             │
  ├─▶ emi ──────────────────────────────────────▶ END  │
  ├─▶ fd ───────────────────────────────────────▶ END  │
  ├─▶ handoff ──────────────────────────────────▶ END  │
  ├─▶ refusal ──────────────────────────────────▶ END  │
  │                                                    │
  └─▶ evidence                                         │
        │  conditional on the same intent              │
        ├─▶ faq ─────────────────────────────────▶ END │
        ├─▶ discovery ───────────────────────────▶ END │
        ├─▶ comparison ──────────────────────────▶ END │
        ├─▶ eligibility ─────────────────────────▶ END │
        └─▶ official_link ───────────────────────▶ END │
                                                       │
   no edge returns to an earlier node ─────────────────┘
```

Eleven nodes, two conditional edges, one shared retrieval step.

**Bounded by construction.** The graph is a directed *acyclic* graph, so
execution cannot loop whatever the state says. That is stronger than a step
budget, which only bounds a loop that already exists. A `recursion_limit` of
16 and a wall-clock `AURA_ASSISTANT_TIMEOUT_SECONDS` sit behind it as
backstops, so a future edit that introduces a cycle fails loudly instead of
hanging a request. `tests/unit/test_assistant_routing.py` asserts acyclicity
directly by walking the compiled edges.

**Why the second conditional repeats the first.** Both branch on `intent`,
which looks redundant. It is not: the calculator and refusal paths must skip
retrieval entirely, so they cannot sit downstream of `evidence`. Routing twice
on a value nothing mutates keeps "no document is fetched for an
account-specific question" visible in the shape of the graph rather than
buried inside a node — and there is a test that walks the edges to prove
`emi`, `fd`, `handoff` and `refusal` cannot reach `evidence`.

**One retrieval path.** Five workflows need documents and they all go through
the single `evidence` node, which calls the existing `AnswerService`. That is
deliberate: a future workflow cannot quietly acquire its own retrieval with
its own filters. Tenant, approval and active-version filtering happen in SQL
inside `RetrievalService`, exactly as they do for `/answers`.

---

## Routing

Deterministic, keyword-driven, no model. Routing is a *safety* decision —
"is this account-specific?" decides whether AUra refuses — and a classifier
that is right 97% of the time occasionally answers "why was my loan rejected"
from a generic eligibility page.

**Order is the contract.** First match wins:

1. **Scope refusals** — account-specific, then out-of-domain. Delegated to the
   existing `classify_scope`, not reimplemented, so the two cannot drift.
2. **Calculators**, which need an explicit arithmetic request.
3. **Comparison**, before discovery: it is the more specific product question.
4. **Eligibility and documents.**
5. **Links and forms.**
6. **Discovery.**
7. **FAQ** as the fallback.

An unmatched banking question lands on FAQ, which retrieves and abstains on
its own if the corpus has nothing. The failure mode is "I could not find
this", not a wrong workflow.

### Transaction instructions

Workflow H covers account *and transaction* requests, and the two are caught
differently. The account rules key on a possessive — "what is **my** balance" —
which is right for questions and misses instructions entirely: "transfer 5000
to my friend" attaches "my" to the recipient, not to an account.

So an instruction to move money is treated as account-specific on its own:
an imperative transactional verb ("transfer", "send", "pay", "withdraw",
"make a payment") carrying an amount, a money word or a possessive, or a
first-person intent to transact ("I want to transfer funds").

**Mood is the whole distinction.** "How do I transfer money?" and "What is the
NEFT transfer limit?" are policy questions the corpus should answer, so an
informational lead — how, what, when, where, which, can I, is there, do you,
explain, tell me — disqualifies the match. The guard is load-bearing in both
directions and is tested both ways: refusing these would withhold exactly the
published information AUra exists to provide, while answering a transfer
instruction with a page of fees invites a reader to believe something was
actioned.

### The one override, and why it is narrow

"Calculate my EMI" trips the account patterns on `my … emi`, because it can
mean "the instalment on the loan I already hold". When the **request itself**
carries a complete set of calculator inputs *and* the question uses calculator
vocabulary, routing goes to the calculator instead: no account is involved,
the calculator reads only the request's own numbers, performs no retrieval and
touches no customer data.

Both conditions are required. `"What is my account balance?"` with a
calculation block attached still hands off — otherwise the override would be a
way to talk the router out of a refusal. Tested both ways.

---

## The nine workflows

| # | Workflow | Intent | Retrieves? | What it adds |
|---|---|---|---|---|
| A | General FAQ | `faq` | yes | The grounded answer, passed through |
| B | Product discovery | `product_discovery` | yes | Products named in evidence; preference kept separate from fact |
| C | Product comparison | `product_comparison` | yes | Attribute rows, missing cells explicitly null |
| D | EMI calculator | `emi_calculation` | **no** | Exact `Decimal` instalment |
| E | FD calculator | `fd_calculation` | **no** | Exact `Decimal` maturity |
| F | Eligibility & documents | `eligibility_documents` | yes | Published-criteria caveat |
| G | Official page / form | `official_link` | yes | URLs read from citations only |
| H | Account / transaction | `account_handoff` | **no** | Refusal plus official channel |
| I | Out of scope | `out_of_scope` | **no** | Refusal |

### Statuses

| Status | Meaning |
|---|---|
| `completed` | The workflow produced a result |
| `insufficient_evidence` | Nothing could be supported, or nothing could be cited |
| `needs_input` | A calculation was asked for without enough numbers |
| `handoff` | Account-specific or transactional |
| `refused` | Outside what AUra covers |
| `failed` | Timed out or errored; evidence, if any, is still returned |

`status` is separate from the answer layer's `AnswerState` on purpose.
`AnswerState` describes what the *evidence* supported; `status` describes what
the *workflow* did. A calculator run has no evidence at all and still
succeeds, and a handoff is neither a success nor a failure of answering.

---

## Calculations

Arithmetic is the one part of a banking assistant that must never involve a
language model. An LLM asked for an EMI produces a plausible number, and a
plausible number is indistinguishable from a correct one until someone signs a
loan agreement against it.

So: ordinary Python, `Decimal` throughout, 50 digits of working precision and
one explicit rounding to paisa with `ROUND_HALF_UP` — half-up because that is
what Indian lenders quote and what a customer checking by hand will get.
`float` is not used anywhere; `0.1 + 0.2 != 0.3` is a curiosity in most
software and a reconciliation failure here.

### EMI

```
EMI = P × r × (1 + r)^n / ((1 + r)^n − 1)
```

`r` is the monthly rate, `n` the number of instalments. A zero rate is handled
separately as `P / n`, because the closed form is undefined there.

**Assumptions, returned with every result:** reducing balance compounded
monthly; a fixed rate for the whole tenure; equal instalments paid on
schedule with no prepayment or default; excludes processing fees, insurance,
statutory charges and taxes. Totals are derived from the **rounded**
instalment, because that is what is actually debited — lenders commonly adjust
the final instalment by a few paisa.

Verified against published figures: ₹10,00,000 at 9% over 120 months →
**₹12,667.58**; ₹5,00,000 at 10.5% over 60 months → **₹10,746.95**. Both
cross-checked against an independent evaluation of the formula rather than
against this implementation.

### Fixed deposit

```
A = P × (1 + r/f)^(f × t)
```

Frequencies: simple, annual, half-yearly, quarterly (default), monthly.

**Partial periods.** A 7-month deposit compounded quarterly completes two
quarters with one month left over. Indian banks conventionally compound the
completed periods and apply simple interest across the remainder, so that is
what this does — and it says so in the returned assumptions rather than
silently choosing. Raising the growth factor to a fractional power is
defensible mathematics and the wrong answer for a term deposit.

**Assumptions:** fixed rate held to maturity, no premature withdrawal,
interest reinvested rather than paid out, **gross of tax — TDS is not
deducted**.

### What the calculators refuse to do

They do not know AU Bank's rates. The rate is a **required input**, never
looked up, never defaulted, never read out of a retrieved document to feed
back in. A missing rate produces `needs_input` and a request for it, because a
calculation shown with a guessed rate looks authoritative and is wrong.

Free-text parsing is deliberately timid: units are required to claim a number
(`%` or "percent" for a rate, "year"/"month" for a tenure), and ambiguity
yields nothing — "EMI for 500000 and 300000 at 9%" returns no principal rather
than picking one. Whatever was parsed is reported in `inferred_fields` so a
misparse is visible before anyone acts on the figure.

---

## Comparison tables

A comparison table is the easiest place in a banking assistant to invent
something, because an empty cell looks like a defect and the temptation is to
fill it. Every cell is either a claim the grounding layer verified or an
explicit `null`.

`null` means "the retrieved documents did not state this attribute for this
product". It is not zero, not an empty string and not inferred from the other
product — each of which reads as a fact. The test corpus deliberately states a
minimum balance for one product and not the other, because a corpus where
every cell is fillable cannot catch this.

---

## Official URLs

URLs come only from the `source_url` of a citation on a verified claim — that
is, from a stored row belonging to an approved, active source. No URL is
composed, guessed or completed from a pattern.

A plausible-looking application URL is a phishing vector, and inventing one
would be the single most dangerous thing this assistant could do. When nothing
can be cited, no URL is offered and the response says so.

---

## Security

Everything from the answer layer still applies, unchanged:

- **Authenticated only.** No unauthenticated variant exists.
- **Tenant identity comes from the token.** `owner_id` is written once by
  `AssistantService` from the verified caller; no node writes it, no request
  field carries it, and `extra="forbid"` makes an attempt a 422.
- **Evidence cannot be supplied by a client**, for the same reason.
- **Retrieved content stays untrusted.** It is sanitised before drafting and
  before grounding, it is never concatenated into instructions, and it cannot
  re-route a workflow — routing reads the *question*, by pattern, before any
  document is fetched.
- **Logs carry shapes, not content:** question length, intent, status, counts.
  Never the question, the answer or a passage.
- **Errors do not leak.** A node raising becomes `failed` with a generic
  message; the exception type is logged, the message is not, because it can
  quote the evidence that triggered it.

### LangSmith

LangGraph depends on `langchain-core`, which depends on **`langsmith`** —
LangChain's *hosted* tracing client. With tracing enabled it posts run data to
an external endpoint, and here a "run" contains the retrieved bank document
text a workflow was reasoning over. That is approved content leaving the host.

It is off unless an environment variable turns it on, and AUra does not rely
on that default, because relying on a default is not a control — the variable
can arrive from a shell profile, a CI job, a container image or a `.env`
copied from a tutorial:

1. `app/services/assistant/telemetry.py` forces all four known variables
   (`LANGSMITH_TRACING`, `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING`,
   `LANGCHAIN_TRACING_V2`) to `false` on import.
2. `Settings` **refuses to start in production** if any was set — the
   deployment is rejected rather than silently corrected, because an operator
   who set it meant something by it.

API key variables are deliberately not cleared: removing credentials from a
process environment is a surprising side effect, and with tracing off they are
inert. A test asserts that leaving a key set still produces no tracing.

No LangChain model-provider package is installed, and a test asserts that
`langchain_openai`, `langchain_anthropic`, `langchain_community`, `openai` and
`anthropic` are all absent.

---

## Language

English, Hindi and Hinglish, to exactly the extent the answer layer supports —
see [answers.md](answers.md#language). Numbers, percentages and dates are
preserved and verified script-independently, and Devanagari digits normalise
before parsing, so `१००००० पर ७%` extracts as 100000 and 7.

**AUra's own framing text is English only.** Workflow messages, refusals,
handoff text, assumptions and notes are all English whatever `language`
reports. A Hindi question can return Hindi quoted claims wrapped in English
scaffolding. Localising that is a translation-review task, not a code change,
and is deliberately not faked.

No translation API is used. The `extractive` provider does not translate at
all — it quotes whatever script the source document used.

---

## Known limitations

- **No conversation.** Each request is independent; there is no session
  history, no follow-up resolution and no pronoun carry-over.
- **Routing is keyword-based** and will mis-route an unusually phrased
  question. The fallback is FAQ, which abstains rather than guessing. Two
  classes of miss were found by driving the real UI and have been fixed —
  transaction instructions without a possessive, and product questions phrased
  in the plural (`\b(?:account)\b` does not match "accounts") — which is a fair
  indication that others remain.
- **Product labels are a fixed vocabulary.** A product AU Bank names
  differently will not be recognised as a comparison column.
- **Comparison matching is lexical**: a claim is attributed to a product when
  the claim text contains the product's words. A document that discusses an
  attribute without naming the product yields an empty cell, which is the safe
  direction but not always the helpful one.
- **Calculator parsing** handles common Indian phrasings (lakh, crore, `%`,
  years, months) and will miss others — producing `needs_input`, not a wrong
  number.
- **Nothing here is verified against real AU Bank content.** Every figure in
  every test is synthetic and describes a fictional bank. These workflows have
  never run against an authorised AU Bank corpus, because there is not one.
