# AUra — answer coverage gap analysis

**Written for:** whoever has to decide what to say about AUra's answer quality,
and whoever works on it next.

The customer benchmark answers **10 of 21** questions whose evidence was
measured to exist. This document accounts for the other **11**, one at a time,
from a live replay of the production path rather than from reading code.

Safety is a separate measurement and is not averaged with any of this: 17 of
17 abstentions correct, 0 unsupported answers, 29 of 29 claims cited. A
correct abstention is a safety success *and* a coverage gap at the same time.
Both facts are true and neither cancels the other.

## How these causes were established

`var/diag_gaps.py` replays each question through the real pipeline and records
classification, retrieved chunk and source ids, dense and RRF scores, the
evidence-verification outcome, and the live API response.

The replay was wrong the first time and it is worth saying why. It retrieved
with the **raw** question, while the answer service retrieves with the
*normalised* one — banking vocabulary appended — then truncates to
`answer_max_evidence` and sanitises before the provider sees anything. On the
raw question the replay reported candidate sentences surviving for `el-02` and
`ft-02`, while the live API returned zero claims. That contradiction was the
signal: a replay that disagrees with production is measuring something else.
Aligned to the production path, the replay now reports **0 surviving candidate
sentences for all 11**, matching `claim_count: 0` from the API in every case.

Raw artefacts: `var/log/gap_replay.json`, `var/log/gap_replay_final.txt`.

## The headline finding

**Retrieval is not the problem.** In all 11 cases the chunk with the highest
term overlap anywhere in the approved corpus **was retrieved** — 8 chunks
returned, `best_corpus_chunk_retrieved: true`, every time. Not one gap is a
retrieval failure, an extraction failure, or a missing-metadata failure.

The 11 split into exactly two causes.

| Cause | Count | Questions |
|---|---|---|
| Question terms absent from the corpus | 4 | `term-01`, `typo-01`, `typo-02`, `amb-02` |
| Evidence verification rejected every candidate | 7 | `pd-01`, `pd-02`, `el-02`, `hl-02`, `ft-02`, `amb-01`, `stale-01` |

---

## Cause A — the words are not in the corpus (4)

| id | Question | Terms in **zero** approved chunks | Verdict |
|---|---|---|---|
| `term-01` | Explain what AMB means in simple language | `explain`, `means`, `simple` | Correct |
| `typo-01` | wat is the anual chrge on debit crd | `wat`, `anual`, `chrge`, `crd` | Correct |
| `typo-02` | minimum balence requirment savings acount | `balence`, `requirment`, `acount` | Correct |
| `amb-02` | I need help completing this banking process. | `need`, `completing`, `process` | Correct |

**`term-01`** is a genuine corpus gap. The abbreviation `AMB` appears in 10
chunks; the phrase **`average monthly balance` appears in 0**. The corpus uses
the abbreviation and never defines it, so there is nothing to quote. Supplying
the expansion would be general banking knowledge, which is exactly what this
product must not emit.

**`typo-01` and `typo-02`** are the absence of a feature, not a defect. There
is no spell correction, no fuzzy matching, no `pg_trgm` index. The misspelled
tokens match nothing and the questions abstain. This is **NOT IMPLEMENTED**
and should be described that way.

**`amb-02`** is an escalation question with no factual content at all.
Abstaining is right; routing it to human support would be better, and that is
a product gap rather than a grounding one.

**None of these four can be fixed from existing approved documents.**

---

## Cause B — verification rejected every candidate (7)

All seven share one mechanism, and seeing it in a table is the fastest way to
understand the coverage number.

| id | Relevance basis | Needed | Discriminating terms left |
|---|---|---|---|
| `pd-01` | `accounts`, `offer`, `savings` | 2 of 3 | `accounts`, `offer` |
| `pd-02` | `account`, `savings`, `suitable` | 2 of 3 | **`suitable`** |
| `el-02` | `balance`, `minimum`, `requirement` | 2 of 3 | **`requirement`** |
| `hl-02` | `balance`, `maintain`, `minimum` | 2 of 3 | **`maintain`** |
| `ft-02` | `account`, `balance`, `minimum`, `savings` | 2 of 4 | **`minimum`** |
| `amb-01` | `about`, `charges` | 1 of 2 | **`about`** |
| `stale-01` | `applicable`, `fees`, `old`, `service`, `still` | 3 of 5 | `old`, `still` |

The relevance guard requires a sentence to cover half the question's terms
**and** carry at least one term that distinguishes the retrieved passages from
each other. A term appearing in more than half the retrieved chunks is treated
as carrying no discriminating power.

When every retrieved passage is on-topic — which is what good retrieval looks
like — the topical words (`savings`, `account`, `balance`, `fees`) are in all
of them and are therefore all discarded as ubiquitous. What survives is the
word that framed the *question*: `suitable`, `requirement`, `maintain`,
`about`, `still`. Documents do not use framing words. They state charges; they
do not say a charge is "suitable" or ask whether an old fee is "still"
applicable.

So the guard ends up demanding a word that nothing in the corpus can contain,
and the better retrieval performs, the more reliably this happens.

This is a **known, documented trade-off**, not an accident —
`answers/relevance.py` records the two dead ends that led to it, and relaxing
either condition re-admits the navigation menus this project has already been
burned by twice. **It was not changed**, because loosening a grounding rule to
raise a coverage score is precisely the move this work is meant to avoid.

### Is each abstention nonetheless *correct*?

Yes, and for `el-02`, `hl-02` and `ft-02` there is a second, independent
reason that settles it: **the approved corpus contains no general
minimum-balance figure at all.** The only chunk containing the phrase
"minimum balance" is the service-fee page's navigation strip, where it appears
as the tab label `Eligibility Criteria - Minimum Balance Requirement`. The
balance figures that do exist — `AMB of INR 10 lakhs`, `AQB of INR 25 lakhs` —
are eligibility thresholds for premium programmes, not the minimum balance for
a savings account.

Before the page-furniture fix, `ft-02` **answered this question with that tab
label**. Its change from "answered" to "abstains" is a correction, not a
regression.

For `pd-01` the evidence that names products is a **PDF download-link index**
(`pdf-icon Imperial Savings Account`, and eleven more). It names twelve
variants and describes none — no eligibility, no balance, no per-variant fee.

---

## What was fixed, and what it did

One verified implementation defect was found among the 11 and fixed.

**Hinglish stopword parity.** `_STOPWORDS` listed English `how`, `much`, `do`,
`will`, `me`, `you` but not the Hinglish spellings of the same words. So
`hl-02` — *"Minimum balance kitna maintain karna padega?"* — was read as a
six-content-word question, three of whose words (`kitna`, `karna`, `padega`)
appear in **zero** approved chunks because documents do not ask questions.
Those three then made up most of the discriminating set, since a term absent
everywhere is trivially rare. The English spelling of the same question was
unaffected, which is what makes it a defect in Hinglish support rather than an
opinion about thresholds.

The rule adopted, so the list cannot drift into a tuning dial: **a term is
added only if its English counterpart is already in the list.** `kitna` earns
its place because `how` and `much` are there. `bhai` does not, however little
it contributes, because no English vocative is there either. Pinned by 26
tests in `tests/unit/test_stopword_parity.py`.

**What it changed:** `hl-02` now reduces to `{minimum, balance, maintain}`,
the same subject as its English equivalent, and its failure cause moved from
*terms absent from corpus* to *verification rejected* — i.e. it now fails for
the **same reason as the English question**, rather than an additional
spurious one.

**What it did not change: nothing in the benchmark.** Still 10 of 21 answered,
still 38 of 38 defect-free. `hl-02` still abstains, because the corpus has no
minimum-balance figure to find. The defect was real and worth fixing; it did
not move the score, and no further change was made in search of one.

---

## Which gaps can be closed safely

| Gap | Closable with existing approved documents? |
|---|---|
| `term-01` — AMB undefined | **No.** The definition is not in the corpus. |
| `typo-01`, `typo-02` | **No.** Requires building spell correction — a feature, not a defect fix. |
| `amb-02` — escalation | **No.** Requires a human-handoff route, not evidence. |
| `el-02`, `hl-02`, `ft-02` — minimum balance | **No.** No general minimum-balance figure exists in the five documents. |
| `pd-01`, `pd-02` — product discovery | **No**, not safely. Only a link index names the variants, and admitting it would require relaxing the relevance guard. |
| `amb-01` — "What about the charges?" | **No.** Ambiguous by construction; the right fix is a clarifying question, not an answer. |
| `stale-01` — old fees still applicable | **No**, not safely. Same discrimination mechanism. |

**Zero of the eleven can be closed without either new approved documents or a
relaxation of grounding.** That is the honest answer, and it is why the
coverage number stands at 47.6%.

## What would actually move the number

In order of expected effect, and none of it done here:

1. **Import more approved documents.** Every one of the four Cause-A gaps and
   three of the Cause-B gaps are corpus thinness. This is the single biggest
   lever and it needs no code.
2. **A clarifying-question path** for ambiguous and escalation questions
   (`amb-01`, `amb-02`), rather than abstention.
3. **Typo tolerance** at the retrieval layer — `pg_trgm` or an edit-distance
   pass — scoped so it cannot widen what counts as evidence.
4. **Revisit the discrimination rule** for the all-on-topic case, with the
   navigation-menu regressions in `tests/unit/test_page_furniture.py` and
   `tests/unit/test_chrome_and_relevance.py` as the guard against repeating
   history. This is the hardest and the most dangerous; it should be last.

## Reproducing

```bash
cd aura
AURA_CORPUS_MODE=submission .venv/Scripts/python.exe -m uvicorn app.main:app \
  --app-dir apps/api --port 8000
PYTHONPATH=apps/api AURA_CORPUS_MODE=submission \
  .venv/Scripts/python.exe var/diag_gaps.py
.venv/Scripts/python.exe evaluation/run_benchmark.py --verbose
```

Baseline and final benchmark artefacts are kept side by side so the comparison
stays reproducible:

- `evaluation/benchmark_results_baseline_20261220.json` / `_report_` / `_console_`
- `evaluation/benchmark_results_final_20261220.json` / `_report_` / `_console_`
