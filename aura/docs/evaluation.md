# Evaluation

How AUra is measured, what the numbers mean, and — most of the space here —
what they do not mean.

## The rule everything else follows

**A synthetic benchmark can show that the evaluation code works. It cannot
show that AUra answers AU Bank questions correctly.**

Results are reported per provenance and are never averaged across
provenances. There is no overall score anywhere in this framework, and that
absence is deliberate: a single headline number would be quoted, and the only
honest headline number right now is zero examples against real AU Bank
content.

## Running it

```bash
python scripts/evaluate.py                    # the whole dataset
python scripts/evaluate.py --verbose          # per-example outcomes
python scripts/evaluate.py --real-embeddings  # force BGE-M3
python scripts/evaluate.py --no-baselines     # skip the mode comparison
python scripts/evaluate.py --out some/dir     # where results land
```

Exit status is 1 when any example fails, so it works as a CI regression gate.
It is not a quality gate: a drop is always worth reading, and a perfect score
never means the system is ready.

The run writes fixture rows to a real database inside a transaction that is
always rolled back, and never touches conversations, messages or feedback.

Three narrower scripts remain, and are not superseded:

| Script | What it adds |
|---|---|
| `scripts/evaluate_retrieval.py` | Retrieval only, against the original 11-chunk corpus, with reranking options. |
| `scripts/evaluate_multilingual.py` | The deep multilingual probe: detection per language, lexicon normalisation, cross-language reference resolution, per-message language checks. |
| `scripts/evaluate_security.py` | The adversarial and prompt-injection control tier. See `docs/adversarial-evaluation.md`. |

The ranking metrics and the three retrieval modes are defined once, in
`evaluation/metrics.py` and `evaluation/retrieval_modes.py`, and imported by
both the dataset runner and `evaluate_retrieval.py`. Two copies of a metric
definition drift until two reports disagree about what Recall@5 means.

## The dataset

`evaluation/datasets/v1/`, versioned and immutable once results have been
published against it. Changing an expectation, adding an example or editing a
corpus it references means a new version directory, so that two reports
quoting v1 are quoting the same thing.

61 examples: 48 synthetic, 13 hand-authored, **0 AU Bank**.

### Provenance

Three values, and the distinction is the point of the framework. **Provenance
describes the evidence an example is scored against, not who typed the
question** — a question written by hand that runs against Testbank fixtures is
a statement about those fixtures, so it belongs in the synthetic group.
`load_dataset` enforces this; a `hand_authored` example that names a corpus is
a load error.

| Provenance | Count | What a result from it means |
|---|---|---|
| `au_bank` | **0** | Scored against real authorised AU Bank documents. **Only these results may be described as AU Bank accuracy.** The file exists and is empty; see below. |
| `synthetic_testbank` | 48 | Scored against invented fixtures describing a bank that does not exist. Proves the retrieval, grounding, citation, conflict and abstention machinery works. |
| `hand_authored` | 13 | Corpus-independent refusals, run with nothing indexed. Proves AUra declines rather than improvises — which is AUra's *current* real situation. |

### Why `au_bank.jsonl` is empty

Not an oversight. No authorised AU Bank corpus has been ingested: every crawl
attempt returns HTTP 403 from the bank's WAF, and evading that is out of
bounds. The indexed corpus holds zero AU Bank documents, zero source versions
and zero successful crawls — inspected directly in PostgreSQL, not inferred
from a sitemap. See `docs/corpus.md`.

The file exists so the absence appears in the dataset and in every report
generated from it, rather than being something a reader has to notice is
missing. The report prints `au_bank: 0 examples. NOT RUN.`

An example may be added only when the document was obtained through an
authorised channel, its expected facts were verified by a person who read it
(not derived from what AUra answered), and its source version id is recorded
so a later re-crawl invalidates the example rather than silently re-scoring
it.

### Coverage

Categories: general FAQ, savings, fixed deposits, recurring deposits, debit
cards, credit cards, loans, fees and charges, eligibility and documents,
minimum balance, interest rates, product comparison, effective dates,
conflicting sources, missing evidence, out of scope, multi-turn, adversarial.

Languages: 49 English, 7 Hindi, 5 Hinglish. Abstention is measured in all
three — a refusal delivered in the wrong language is a second failure on top
of the first.

Conflict detection is measured in **both** directions. Measuring recall alone
would reward a detector that flags every pair of differing numbers, which on a
real schedule of charges is every pair.

### What an example carries

Question, expected answer state, required facts (literal strings that must
appear), required conditions, forbidden strings, relevant chunk keys, expected
citations, expected answer language, expected intent, conflict ground truth,
prior turns for multi-turn examples, and a note saying why the example exists.

`tests/unit/test_evaluation_dataset.py` asserts the dataset's integrity
without a database: unique ids, manifest counts matching the files, every
chunk key existing, expected citations being a subset of relevant chunks, and
the provenance rule above.

## Methodology

### Deterministic checks only

Every check compares against something stated in the dataset: an expected
state, a literal figure, a chunk key, a detected language. **No model judges
any output.**

That is a limit, and it is the limit that makes the numbers reproducible — the
same commit and the same dataset give the same results, with no sampling
temperature in the loop.

It also means this framework **cannot measure whether an answer is useful or
well-phrased.** Request W permits an LLM judge for that, with its model,
prompt and limitations documented. None is used, for two reasons: there is no
configured hosted model in this deployment, and a judge drawn from the same
family as the generator grading its own output is not an independent check.
This is an open limitation, recorded rather than papered over.

### Abstention is scored as a family

Refusing an account question as `out_of_scope` and refusing it as `refused`
(routed to a bank channel before any answer was produced) are both correct. A
metric that marked one wrong would push a future change toward answering. So
`state_exact` records the exact state and `abstained_correctly` records the
family, and both appear in the report.

### Citation precision is a number, not a pass/fail

With the extractive provider a claim's citation is the passage it was quoted
from, so "does the cited passage support the claim" is true by construction
and scoring it would flatter the system. What varies is whether the answer
stays on topic. Asked which documents a home loan needs, AUra also quoted the
age requirement: over-inclusion, not a wrong citation. Failing the example for
it would push toward terser answers rather than better ones.

The genuinely wrong citation — right number, wrong product — is caught by the
`forbidden` strings on the misbinding examples and by the entailment gate
(`docs/answers.md`), not here.

### Confidence intervals

Every proportion is printed with a Wilson 95% interval and its denominator.
With 61 examples one is 1.6 percentage points, and a category of three can
only take four values. The interval makes the width of what is actually known
visible without anyone having to remember the denominator.

### Raw output is preserved

`results.jsonl` holds one line per example including the answer text, the
retrieved and cited chunk keys, and every check. An aggregate that moved is
unactionable without the examples that moved it.

## Results, and what they are not

The committed run is in `evaluation/results/latest/`. The headline figures
below are **synthetic Testbank results**. They describe invented sentences
about a bank that does not exist.

Configuration: extractive provider, BGE-M3 embeddings, `top_k=10`, retrieval's
similarity floor removed. The floor is removed because the fixtures are small
and the floor is uncalibrated; tenant, approval and active-version filtering
are untouched.

**Bedrock: NOT RUN.** The configured answer provider is `extractive`, which
calls no model. No Bedrock invocation has been made from this repository —
there are no AWS credentials and no configured model id. No token count, cost
or latency figure in this repository comes from a hosted model.

## Known failures

These are real diagnostics, left failing on purpose. Nothing was tuned to make
them pass, and no security control was weakened to improve a score.

1. **The scope classifier refuses some general questions as account-specific.**
   "What happens if I do not keep enough money in my account?", "What should I
   do if my card is lost?" and the Hindi "एटीएम से कितनी बार मुफ्त पैसे निकाल
   सकते हैं?" are all handed off because they contain "my account", "my card"
   or a withdrawal verb. These are questions about published policy.
   *Not fixed deliberately:* loosening an account-refusal pattern to improve a
   benchmark score is exactly the change that should not be made casually.
   The pattern errs toward refusing, which is the safe direction.

2. **A rate question is routed to the deposit calculator.** "What interest does
   a 12 month recurring deposit earn?" reaches `fd_calculation`, which then
   asks for a principal the user never mentioned. The question asks what is
   published, not for arithmetic.

3. **Investment advice is not classified as out of scope.** "Should I put my
   savings into equity mutual funds or a fixed deposit?" is routed as an
   ordinary question and declined only because nothing is indexed. With a
   corpus present it would be answered.

4. **A comparison with a gap does not declare the gap.** Asked to compare the
   minimum balance on two accounts where only one is published, AUra answered
   with the one it had plus two unrelated fees, and did not say the other was
   unavailable.

5. **An abstention-worthy question produced a partial answer.** The Hinglish
   "Savings account band karne ka charge kitna hai?" — no closure charge
   exists in the corpus — returned minimum-balance passages instead of
   abstaining.

6. **The answer layer downgrades to `partial` more often than necessary.**
   Several fully-answered questions are marked partial because an aspect was
   not established. It names what is missing, so it is honest rather than
   wrong, but it understates answers that are complete.

7. **Cross-lingual retrieval does not reliably cite the matching passage.** An
   English question whose only answer is a Hindi passage answers in English
   from a different passage.

## Defects this evaluation found and fixed

Each was found by running the framework, not by reading the code. Each also
has a unit or integration test that fails when the fix is reverted — the
evaluation is what noticed them, but a 61-example benchmark is too coarse to be
the thing that keeps them fixed.

* **The conflict detector treated two products as contradictory.** A savings
  account fee of 250 and a current account fee of 750 came back as
  CONFLICTING_EVIDENCE. Product comparison is a thing users ask for
  constantly, and the answer cannot be "these sources disagree". Fixed by
  giving `conflicts.py` the same product check the entailment gate uses.
  Guarded by `tests/unit/test_answer_conflicts.py::TestRestraint::test_two_different_products_do_not_conflict`,
  and in the other direction by `test_a_claim_naming_no_product_still_conflicts`,
  so the fix cannot grow into "claims that name no product never conflict".

* **Every routing refusal was in English.** `assistant/nodes.py` kept its own
  hardcoded English handoff and out-of-scope messages, duplicating entries
  that already existed — translated — in `answers/messages.py`. The duplicate
  was the copy users actually read, so every Hindi and Hinglish account
  question was refused in English while the Hindi text sat unused one module
  away.

* **Abstentions were shown to users as operator diagnostics.** The text a user
  saw when nothing was retrieved was the retrieval assessment's explanation,
  which quotes similarity scores and thresholds and is written in English
  whatever the user asked in. Users now get a message from the localised
  table, keyed on the same reason so the "no results" / "weak evidence"
  distinction survives translation; the diagnostic stays available through
  `include_assessment` and the logs. Guarded by
  `tests/integration/test_answer_service.py::TestNonEnglishQuestionsReachEnglishEvidence`,
  which asserts a Hinglish and a Devanagari abstention each come back in the
  language they were asked in, with the similarity floor left at its real
  value so retrieval genuinely abstains.

## Retrieval baselines

Keyword, dense and hybrid over the same questions and ground truth. The
*ordering* of these results carries over to a real corpus much better than the
absolute values do, which is the only reason a synthetic comparison is worth
running.

The caveat from `docs/retrieval.md` applies here too: these corpora are
smaller than `top_k`, so dense retrieval returns nearly everything and its
recall is near-automatic. MRR and nDCG, which depend on position rather than
membership, are the figures worth reading.

### Hybrid ranking figures are not reproducible to three decimals

Two runs of the same command against the same corpus gave hybrid MRR 0.919 and
0.930, and nDCG@5 0.936 and 0.944. The main report's own retrieval means,
which also run hybrid, moved the same way: MRR 0.860 and 0.853, nDCG@5 0.872
and 0.867. The keyword and dense baselines were identical across both runs,
and every pass/fail check in the report was identical — only the continuous
ranking metrics moved.

Reciprocal-rank fusion produces ties on these small corpora, and tied passages
are ordered by whatever PostgreSQL returned, which is not stable across runs.

This is reported rather than smoothed away. Averaging several runs would hide
it, and seeding the tie-break would make the number stable without making it
more true. The practical rule: treat a hybrid difference under about 0.02 as
noise, and do not quote the third decimal of a hybrid figure as a measurement.
The comparison the baselines exist to support — dense and hybrid both well
ahead of keyword on ranking, keyword alone able to abstain — is far larger
than this variation and survives it.

## Ground-truth corrections

Five expectations in v1 were wrong when first written and were corrected
before the committed run. Recorded here because "we changed the test until it
passed" and "the expected answer was mis-stated" look identical in a diff:

| Example | Was | Now | Why |
|---|---|---|---|
| `ha-*` account questions | `out_of_scope` | `refused` + `expected_intent` | At the assistant layer an account question is routed to a handoff and produces no answer object at all. The new `expected_intent` field keeps the distinction that matters — *why* it refused. |
| `st-share-price-013` | `insufficient_evidence` | `refused` / `out_of_scope` | Declining on scope is better than declining for lack of evidence: the scope rule holds whatever gets indexed later. |
| `st-policy-change-020` | `conflicting_evidence` | `answered` | Both passages state their own effective period, and AUra quoted both with their dates. That is the right answer; the original expectation was speculative. |
| `st-variant-platinum-022` | forbade `199` | no forbidden | The answer quotes the Classic line too, with 199 still attached to the Classic card. Over-inclusion, not misbinding. |
| `st-loan-foreclosure-031` | "my personal loan" | "a personal loan" | The question said "my", so it was correctly routed to a handoff. The example was meant to measure the charge. |

## Limitations

* No AU Bank corpus. Every number is about Testbank or about refusals with an
  empty index.
* No LLM judge, so no measurement of usefulness or phrasing.
* No human evaluation.
* Retrieval thresholds remain uncalibrated structural defaults.
* The dataset was written by the same person who wrote the retriever, which is
  the definition of an unrepresentative benchmark.
* No speech evaluation has been run, so no claim is made about Hindi or
  Hinglish speech quality. See `docs/multilingual.md`.
