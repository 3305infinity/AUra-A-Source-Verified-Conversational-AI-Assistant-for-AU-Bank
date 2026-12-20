# Contributing to AUra

Engineering instructions for anyone cloning this repository to review, run or
extend it.

Setup lives in [README.md](README.md). This document covers the conventions
the codebase actually follows and the invariants that must not be broken.

---

## The invariants

These are not style preferences. Breaking one is a correctness bug in a
banking product, and every one of them is enforced by tests.

### 1. Never state a figure that is not in an approved document

The whole system exists to hold this line. In practice:

- **Do not add an answer path that bypasses retrieval.** No canned answers,
  no question→answer maps, no static fallback that returns banking content.
  If evidence is insufficient, abstain — `AnswerState.insufficient_evidence`
  is a successful outcome, not a failure to handle.
- **Do not infer a missing amount from surrounding text**, and do not merge
  conditions from different account variants into one claim.
- **Do not complete a sentence that was cut off** by a chunk boundary. The UI
  marks it; finishing it would put generated text under a citation.

### 2. Never relax a threshold to make a case pass

Raising a bar — abstaining more often — is always allowed. Lowering one so
that a failing example starts passing is not. If a question should be answered
and is not, fix retrieval or the evidence, not the gate.

Equally: **never weaken a test assertion to get a green run.** If a test fails
after your change, either the change is wrong or the test's intent has
genuinely moved — and if it has moved, say so in the commit message.

### 3. There is exactly one path to a chunk

`visible_chunk_predicate` in `services/retrieval/filters.py` is the only place
visibility is decided. If you add a retrieval path, it goes through that
predicate. Do not add a second copy of the rules, and do not filter after
loading — another tenant's rows must never enter the process.

### 4. Retrieved content is data, never instruction

`Evidence.untrusted` is permanently `true`. Document text is never
concatenated into anything that could be read as a directive.

### 5. Never log or store a credential

OTP, PIN, CVV, card numbers, account numbers, passwords and JWTs are stripped
before storage, before logging, and from the question echoed back in the
response. If you add a log line near user input, assume it will one day
contain an OTP.

Do not print secret values in scripts, reports or commit messages. Read them
into shell variables; never echo them.

### 6. Do not fabricate evidence of any kind

No invented source URLs, document titles, page numbers, effective dates,
accuracy figures, screenshots or test results. If something was not run, the
documentation says it was not run.

### 7. Respect external access restrictions

`robots.txt` is honoured, the user agent is honest, and fetches are paced. Do
not bypass a 403, a CAPTCHA, a WAF or authentication, and do not reuse a
human's browser session. Stop on the first challenge response from a host.

---

## Working on the code

### Running the checks

Everything below must pass before a change is considered done.

```bash
# Backend
pytest                                    # needs the test database up
ruff check . && ruff format --check . && mypy apps/api/app

# Web
cd apps/web && npx vitest run && npx tsc --noEmit && npx eslint src && npm run build

# Widget
cd packages/widget && npm test && npx tsc --noEmit && npx eslint . && npm run build
```

Integration tests refuse to run against a database URL that does not contain
`test`. Do not remove that guard.

### Tests must actually bite

A test that passes whether or not the code is correct is worse than no test,
because it buys false confidence. Two habits this repository relies on:

- **Reintroduce the bug and watch the test fail.** If it still passes, the
  test is not testing what you think.
- **Guard against vacuous assertions.** A real example from this codebase: a
  test asserted a secret was absent from captured logs, but the capture was
  misconfigured and the log list was always empty, so the assertion passed
  against nothing. It now asserts the list is non-empty first.

### Verify by running, not by reading

Reading a function and concluding it works is not verification. Where a claim
matters — a security control, a visibility rule, a pipeline outcome — execute
it and record the output. Several real defects in this repository were found
exactly this way, in code paths whose documentation already said they were
safe.

### Comments explain *why*

The codebase carries unusually detailed comments, and they are load-bearing.
They explain the reasoning, the failure that motivated a decision, and the
alternative that was rejected — not what the next line does. When you change
behaviour that a comment explains, update the comment in the same commit.

If you remove something a comment warns about, the warning goes too. A stale
warning is worse than none.

---

## Platform notes

### Line endings — read this before any scripted edit

Many files in this repository are **CRLF on disk but LF in git**. A Python
script that opens a file with `open(p, 'w')` on Windows rewrites every line,
turning a one-line change into a whole-file diff that is impossible to review.

Read with `newline=''`, detect, normalise for matching, restore on write:

```python
def edit(path, pairs):
    raw = io.open(path, 'r', encoding='utf-8', newline='').read()
    crlf = '\r\n' in raw
    s = raw.replace('\r\n', '\n')
    for old, new in pairs:
        if old not in s:
            raise SystemExit(f'MISS {path}: {old[:70]}')
        s = s.replace(old, new, 1)
    if crlf:
        s = s.replace('\n', '\r\n')
    io.open(path, 'w', encoding='utf-8', newline='').write(s)
```

**Always check `git diff --numstat` afterwards.** A mass rewrite shows up as
something like `+753 −689` on a file you meant to touch in one place.

### Windows specifics

- Use `.venv/Scripts/python.exe` from `aura/`. The global Python is 3.13 and
  is **not** supported — `requires-python = ">=3.11,<3.12"`.
- Devanagari output needs `PYTHONIOENCODING=utf-8` and `-X utf8`.
- Celery needs `--pool=solo`.
- Postgres is on host port **5433** and Redis on **6380**, deliberately, to
  avoid colliding with local installs on the defaults.

---

## Commits

- One logical change per commit. Explain **why** in the body, including the
  failure that motivated it and anything you ruled out.
- State what you verified and what the verification printed. "Tests pass" is
  not evidence; `2,649 passed, 2 skipped` with the command is.
- If part of a change is unverified, say so in the commit rather than letting
  the reader assume otherwise.
- Never commit `.env`, credentials, model weights, build output or generated
  media. `.gitignore` covers the known cases; check `git status` before
  staging.
- Do not rewrite published history.

---

## Things that are deliberately the way they are

Before "fixing" one of these, read the reasoning — each has a comment or a
document explaining it:

| Looks like a problem | Why it is not |
|---|---|
| `AURA_EMBEDDING_PROVIDER=fake` in `.env.example` | Lets a clone start and the suite run without a 2 GB download. The README and the file both say to change it, and production refuses to start on it. |
| `answer_provider` defaults to `disabled` | A deployment must choose its provider deliberately. `.env.example` sets `extractive`. |
| Reranking is off by default | The cross-encoder ships and works; enabling it by default has not been justified by measurement. |
| Money is a `string` end to end | Parsing it into a JavaScript `number` would move exact decimal arithmetic into binary floating point. |
| `404` where you expected `403` | A resource belonging to another tenant must not have its existence leaked. |
| `/health/ready` returns 503 at startup | The embedding model is still loading. A load balancer must not route to it yet. |
| `thresholds_calibrated` is always `false` | It is true: calibration needs authorised content. The system says so rather than implying confidence it has not earned. |
| The `/embed-demo` route | A widget-integration showcase on a deliberately fictional host page, labelled as such. The product UI contains no demo content. |
| `alembic.ini` has an empty `sqlalchemy.url` | So a credential is never written into a tracked file. |

---

## Scope boundaries

- **`Cook_GPT-main/` is read-only.** It was read as a reference baseline and
  must stay byte-for-byte unchanged.
- **Do not provision cloud resources or incur external costs.** The AWS
  material under `deploy/` is a design, and is documented as one.
- **Do not delete documents, conversations or database records** as part of a
  cleanup. Withdrawing approval makes content unretrievable immediately and is
  reversible; deletion is not.
