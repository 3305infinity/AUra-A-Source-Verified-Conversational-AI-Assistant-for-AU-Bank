# Request Y — AWS Preflight, SSO Setup & Deployment Preparation

> ## ⏸️ STATUS: DEFERRED TO FINALE — nothing in this report was deployed
>
> Re-stated 2026-12-19 for the Round 3 local-first submission.
>
> **No AWS account or sandbox has been requested.** AWS account setup, IAM
> Identity Center SSO, Bedrock invocation, cloud provisioning and deployment
> are all deferred to the Finale phase. No AWS credential exists on this
> machine (`~/.aws/credentials` absent, no SSO access token cached, zero
> `AWS_*` environment variables), no AWS API has been called, and no charge
> has been incurred.
>
> The preflight work below — pricing research, the cost model, the sizing
> analysis, the deployment scripts — remains **valid preparation** and is
> preserved unchanged. Read every figure in it as **ESTIMATE**, never as
> billing measurement.
>
> Round 3 runs entirely locally and needs none of this. See
> [README](README.md) and [docs/deployment.md](docs/deployment.md).

Updated 2026-12-19. Supersedes the earlier preflight report; all verified
findings from it are carried forward unchanged.

Every claim below is one of three things, and is labelled:

- **VERIFIED** — I ran the check in this session and this is its output.
- **ESTIMATE** — a quantity I chose, with the reasoning shown.
- **INACCESSIBLE** — it needs account access I do not have, and I have not
  guessed at it.

No AWS resource has been created. No paid model has been invoked. No personal
AWS account, payment method or API key has been used or looked for.

---

## Summary

| # | Item | Status |
|---|---|---|
| 1 | AWS CLI installation | ✅ **DONE** — v2.44.3 installed by me, no admin needed |
| 2 | SSO profile configuration | ⛔ **BLOCKED** — needs two values only you can supply |
| 3 | Authentication | ⛔ blocked by 2 |
| 4 | Account identity | ⛔ blocked by 3 |
| 5 | Resource region | ✅ decided: `ap-south-1`, not yet applied to a profile |
| 6 | Permissions | ⛔ blocked by 3 |
| 7 | Bedrock model access | ⚠️ **PARTIAL** — catalogue priced in Mumbai verified; *entitlement* blocked by 3 |
| 8 | ChatGPT API access | ✅ **RESOLVED** — nothing exists to use; no OpenAI provider in the code |
| 9 | Sandbox budget and credits | ⛔ blocked by 3 + needs organiser confirmation |
| 10 | Pricing and taxes | ✅ **DONE** — rates re-pulled live today; one missing cost line found |
| 11 | Architecture recommendation | ✅ **DONE** — `t3.medium`, with limitations stated plainly |
| 12 | Remaining blockers | ✅ listed below with exact actions |
| 13 | Deployment preparation | ✅ **DONE** — **4 defects found and fixed**, verified by running them |

**One thing blocks everything in the account column**, and it is two values:
the organiser's **SSO start URL** and **Identity Center region**. I searched
for them and they do not exist on this machine or in this repository. I will
not invent them.

---

## 1. AWS CLI installation status — ✅ DONE

I installed it myself. No manual step was needed from you.

**Before** (VERIFIED, re-inspected this session rather than trusted from the
previous report):

```
aws --version                                     -> bash: aws: command not found
/c/Program Files/Amazon/AWSCLIV2/aws.exe          -> absent
/c/Program Files (x86)/Amazon/AWSCLIV2/aws.exe    -> absent
$HOME/AppData/Local/Programs/Amazon/.../aws.exe   -> absent
~/.aws                                            -> exists, EMPTY
~/.aws/config, ~/.aws/credentials                 -> do not exist
~/.aws/sso/cache                                  -> does not exist
env | grep '^AWS_'                                -> none
winget --version                                  -> v1.30.320 (available)
```

**Install** (VERIFIED):

```
winget install --id Amazon.AWSCLI -e --accept-source-agreements \
  --accept-package-agreements --disable-interactivity

Found AWS Command Line Interface [Amazon.AWSCLI] Version 2.44.3
Downloading https://awscli.amazonaws.com/AWSCLIV2-User-2.44.3.msi
Successfully verified installer hash
Successfully installed
```

winget selected the **User-scope MSI**, so **no administrator approval was
required** and none was requested.

**After** (VERIFIED):

```
C:\Users\<user>\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe
aws-cli/2.44.3 Python/3.14.10 Windows/11 exe/AMD64
```

One operational note: the installer added the path to the **User** PATH, which
a shell started before the install does not see. Commands in this session use
the full path. A new terminal resolves `aws` normally.

---

## 2. SSO profile configuration status — ⛔ BLOCKED

**Nothing is configured.** `~/.aws` is empty: no `config`, no `credentials`,
no `sso/cache`. There is no profile named `aura-hackathon` and no other
profile either.

### I searched for the organiser's details before asking you

As instructed, I looked first rather than asking immediately (VERIFIED — all
of these returned nothing relevant):

| Where I looked | Pattern | Result |
|---|---|---|
| All `.md`, `.yml`, `.sh`, `.json`, `.example` in the repo | `awsapps.com/start`, `sso_start_url`, `identitystore`, `identity center`, `sso-session`, `d-[0-9a-z]{10}` | **none** |
| `docs/`, `deploy/`, root `*.md`, `.env.example` | `sso`, `start url`, `permission set`, `account id`, `role_arn`, `AWS_PROFILE` | only my own placeholder text |
| `docs/`, `deploy/`, root `*.md` | any 12-digit AWS account number | **none** |
| `~/.aws/` | prior configuration | **empty** |
| Process environment | `AWS_*` | **none** |

The only mentions of an SSO profile anywhere are the placeholders I wrote in
the previous report. **There is no organiser-provided SSO information on this
machine.**

### What I need from you — and it is only this

Two values, both of which only the organisers can give:

1. **SSO start URL** — looks like `https://d-xxxxxxxxxx.awsapps.com/start`
   or `https://<something>.awsapps.com/start`.
2. **Identity Center region** — the region the *directory* lives in (often
   `us-east-1` or `ap-south-1`). This is **not** necessarily the region the
   resources go in.

Optionally, if the organisers stated them: the **account ID** and the
**permission-set / role name**. If you do not have those, the SSO login flow
lists them and I will pick from what the account actually offers.

### Exactly what I will run once you give me those

```bash
aws configure sso --profile aura-hackathon
#   SSO session name           : aura-hackathon
#   SSO start URL              : <the value you give me>
#   SSO region                 : <the value you give me>
#   SSO registration scopes    : sso:account:access
#   CLI default client Region  : ap-south-1        <- resource region, fixed
#   CLI default output format  : json
```

Your part is one browser step: the CLI opens a page showing a short code, you
confirm it matches and approve the sign-in with your organiser credentials and
MFA. **I will never ask for your password or an MFA code, and I cannot see
them.** I will tell you the code to match and then wait.

No IAM user and no long-lived access key will be created. Every subsequent
command carries `--profile aura-hackathon` explicitly.

---

## 3. Authentication status — ⛔ BLOCKED

No session exists. `~/.aws/sso/cache` does not exist, so this is not an
expired token — nothing has ever been issued. `aws sso login --profile
aura-hackathon` runs immediately after §2.

---

## 4. Verified account identity — ⛔ BLOCKED

**INACCESSIBLE.** `aws sts get-caller-identity` has not been run because there
is no profile to run it against.

When it runs, I will check and report, with the account ID partially redacted:

- the **account ID** matches the organiser's sandbox;
- the ARN is an **`assumed-role`** from an SSO permission set — **not** an IAM
  user, **not** root;
- the session is valid and when it expires;
- `aws configure get region --profile aura-hackathon` is `ap-south-1`.

**If the identity cannot be shown to belong to the hackathon sandbox, I stop
and report, and create nothing.** I will not fall back to a default profile.

---

## 5. Resource region — ✅ DECIDED, not yet applied

**`ap-south-1` (Mumbai)** for every resource, set as the profile's default
region in §2 and passed explicitly as `--region ap-south-1` regardless.

This is separate from the Identity Center region, which may differ and which
only affects where the *login* happens.

Mumbai is correct for this workload on latency and on data residency for an
Indian banking audience — and it is the region every rate in §10 was priced in.

---

## 6. Permissions — ⛔ BLOCKED

**INACCESSIBLE.** Nothing can be enumerated without a session.

The permissions the deployment will need, so a mismatch is recognisable
immediately (this is the ask, not a claim about what is granted):

| Needed for | Actions |
|---|---|
| Preflight, read-only | `sts:GetCallerIdentity`, `bedrock:ListFoundationModels`, `bedrock:ListInferenceProfiles`, `ce:GetCostAndUsage`, `budgets:DescribeBudgets`, `ec2:Describe*` |
| Provisioning | `ec2:RunInstances`, `ec2:CreateSecurityGroup`, `ec2:AllocateAddress`, `ecr:CreateRepository`, `s3:CreateBucket`, `ssm:PutParameter`, `cloudfront:CreateDistribution`, `iam:CreateRole`, `iam:PassRole` |
| Runtime, via the instance profile | the table in `docs/deployment.md` §4 |

`iam:CreateRole` and `iam:PassRole` are the ones sandboxes most often withhold.
If they are denied, the instance cannot read SSM at boot, and the deployment
needs rework rather than a retry — worth knowing before provisioning anything.

---

## 7. Bedrock model access — ⚠️ PARTIAL

The distinction the brief insists on is the right one, so to be exact:
**I verified what AWS *offers and bills for* in Mumbai. I have NOT verified
what this account is *entitled to invoke*.** That second question is
`bedrock:ListFoundationModels` and it needs §3.

### Method

Not documentation. The **AWS Price List bulk API** — AWS's own machine-readable
billing data, retrieved unauthenticated. If a model carries a published
on-demand price for `ap-south-1`, AWS bills for it in that region.

### VERIFIED: Bedrock is live in `ap-south-1`

`AmazonBedrock` / `ap-south-1`: **836 rows, 92 distinct model/usage groups.**

### VERIFIED: no Anthropic/Claude model is priced in `ap-south-1`

```
grep -ci 'anthropic\|claude'  AmazonBedrock/current/ap-south-1/index.csv  ->  0
```

**Zero.** Claude is not on the Mumbai on-demand price list. Reaching Claude
from Mumbai needs a **cross-region inference profile** (an `apac.*` profile
billed at the destination region's rates), and no cross-region usage type
appears in the ap-south-1 list either. Whether such a profile exists *and is
permitted* is `bedrock:ListInferenceProfiles` — blocked by §3.

**If the plan assumed Claude in Mumbai, that assumption does not survive AWS's
own pricing data.**

### VERIFIED: text-generation models priced in `ap-south-1` (USD / 1K tokens)

| Model | Input | Output | Notes |
|---|---|---|---|
| **Nova Lite** | 0.0000710 | 0.0002840 | cheapest credible candidate |
| Nova Micro | 0.0000410 | 0.0001640 | text-only, smallest |
| **Nova Pro** | 0.0016450 | 0.0018800 | ~23× Nova Lite input |
| Nova 2.0 Lite | 0.0006125 | 0.0014750 | |
| Titan Text G1 Express | 0.0010000 | 0.0019000 | |
| Titan Text G1 Lite | 0.0004000 | 0.0005000 | |
| Llama 3 8B | 0.0003600 | 0.0007200 | |
| Llama 3 70B | 0.0031800 | 0.0042000 | |
| Mistral 7B | 0.0001800 | 0.0002400 | |
| Mistral Large | 0.0048000 | 0.0144000 | |

### VERIFIED: embedding models — priced, and deliberately not adopted

| Model | Price |
|---|---|
| Titan Embeddings V2 Text | $0.000024 / 1K tokens |
| Titan Embeddings G1 Text | $0.00012 / 1K tokens |

**BGE-M3 stays local at 1024 dimensions.** Switching embedding providers would
invalidate every stored vector and re-index the corpus. Out of scope, and not
done. Bedrock is wanted for **answer generation only**.

### VERIFIED: the existing provider already speaks the right API

`apps/api/app/services/answers/providers/bedrock.py:533` calls
`client.converse(modelId=...)` — the **Converse API**, not `InvokeModel`. Nova,
Titan Text, Llama and Mistral all support Converse, so **Nova Lite needs no
code change**: `AURA_BEDROCK_MODEL_ID` and `AURA_BEDROCK_REGION`, and flipping
`AURA_ANSWER_PROVIDER` from `extractive` to `bedrock`.

### Still blocked

- the account's actual catalogue (`list-foundation-models`);
- per-model **access grants** — Bedrock access is request-and-grant, and a
  model being priced says nothing about this account being allowed to call it;
- cross-region inference profile availability and permission;
- any `AccessDeniedException`, which I will report verbatim.

**No model was invoked. Nothing paid was called.**

---

## 8. ChatGPT API access status — ✅ RESOLVED (nothing to use)

| Check | Result |
|---|---|
| `OPENAI_*` / `CHATGPT_*` in `.env` | none |
| `OPENAI_*` in the environment | none |
| OpenAI provider in the codebase | **none** — `answer_provider` is `Literal["disabled","extractive","mock","bedrock"]` |
| Organiser-provided credential or endpoint | not present |

No organiser ChatGPT credential exists on this machine, so there is nothing to
verify. **No personal OpenAI key was used or looked for.** Note that even if a
credential arrived, AUra has **no OpenAI provider implemented** — adopting one
would be a code change, not a configuration change.

---

## 9. Sandbox budget and credits — ⛔ BLOCKED

**INACCESSIBLE**, every line:

| Item | API | Status |
|---|---|---|
| Budgets defined | `budgets:DescribeBudgets` | unverified |
| Promotional credit balance | Billing console / `ce:GetCostAndUsage` | unverified |
| Spend to date | `ce:GetCostAndUsage` | unverified |
| Forecast spend | `ce:GetCostForecast` | unverified |
| Service/region restrictions (SCPs) | `organizations:*` | unverified |

**I have not inferred that $100 remains available.** The $100 is an allocation
the organisers stated, not an observed balance. The account may already carry
setup spend, may hold a smaller grant, or may have SCPs that forbid parts of
this architecture outright. Credit balance is frequently **not exposed through
any API** even with access — it may need organiser confirmation regardless.

### Organiser confirmation needed

1. SSO **start URL** and **Identity Center region** *(this is the blocker)*.
2. Actual **credit balance** and expiry.
3. **Spend already incurred**.
4. **Billing entity** — AISPL or AWS Inc. (decides GST, §10).
5. Whether credits apply **before or after** tax.
6. Any **SCPs** on EC2, EBS, Bedrock, CloudFront or `ap-south-1`.
7. Whether **Bedrock model access** is granted, and for which models.

---

## 10. Updated pricing and taxes — ✅ DONE

### Rates re-pulled live today (VERIFIED)

Not reused from the earlier report — re-fetched from the Price List bulk API
during this session:

| Item | Rate | Confirmed unchanged |
|---|---|---|
| EC2 **t3.medium** Linux/Shared/No-License | **$0.0448 / hr** | ✅ |
| EC2 **t3.large** Linux/Shared/No-License | **$0.0896 / hr** | ✅ |
| EBS **gp3** | **$0.0912 / GB-mo** | ✅ |
| EBS **snapshot**, standard tier | **$0.05 / GB-mo** | ✅ |

### Correction: the snapshot rate was nearly wrong

A naive extraction returns **$0.0125/GB-mo** for "Storage Snapshot" in Mumbai.
That is `APS3-EBS:SnapshotArchiveStorage` — the **archive tier**, a different
product. The full row set:

| Usage type | Rate |
|---|---|
| `APS3-EBS:SnapshotUsage` ← **this one** | **$0.05 / GB-Mo** |
| `APS3-EBS:SnapshotArchiveStorage` | $0.0125 / GB-Mo |
| `APS3-EBS:SnapshotArchiveEarlyDelete` | $0.0125 / GB-Mo |
| `APS3-EBS:SnapshotArchiveRetrieval` | $0.03 / GB |
| `APS3-EBS:SnapshotUsage.outposts` | $0.027 / GB-Mo |

The model's $0.05 was already correct. Noted because taking the first match
would have understated snapshot cost by 4×, and the comment is now in
`scripts/aws_cost_model.py` so it cannot be "corrected" later by mistake.

### NEW: a cost line the model was missing entirely

**T3 surplus CPU credits — `APS3-CPUCredits:t3`, $0.05 / vCPU-hour (Linux).**
VERIFIED from the price list today.

T3 instances are **burstable**. Each vCPU earns credits at a baseline rate and
spends them above it. In **`unlimited` mode — which is the T3 default** —
running above baseline for longer than the accrued balance bills surplus
credits. The earlier model had no such line.

This matters here specifically because the measured profile is CPU-bound: the
API process sat at **97.4% of one vCPU** under load.

| Instance | Baseline | Surplus if run at 0.974 vCPU for the full 14 days | Against compute |
|---|---|---|---|
| t3.medium | 0.40 vCPU (2 × 20%) | **$9.64** | +64% on $15.05 |
| t3.large | 0.60 vCPU (2 × 30%) | **$6.28** | +21% on $30.11 |

That is an **upper bound** — idle time earns credits back and a demo is idle
most of the time. The scenarios below assume a more realistic **8 active
hours**, which costs $0.23. Both figures are in the model so the tail is
visible rather than discovered on the bill.

**Decision you may want to make:** launching with
`--credit-specification CpuCredits=standard` throttles to baseline instead of
charging. For a fixed $100 allocation that makes the bill predictable and the
latency worse. `unlimited` does the reverse. My recommendation is
**`unlimited`** — the surplus is small at realistic demo usage, and throttling
to 0.4 vCPU during a judged demo would be far more damaging than $9.

### Updated totals

| Scenario | Ex-tax | Incl. 18% GST |
|---|---|---|
| **t3.medium, 24/7, 14 days** | **$20.54** | **$24.24** |
| t3.medium, 6 h/day, 14 days | $8.22 | $9.70 |
| t3.large, 24/7, 14 days | $35.51 | $41.90 |
| t3.large, 6 h/day, 14 days | $11.91 | $14.05 |
| t3.medium, 30 days, 24/7 | $40.28 | $47.53 |
| t3.large, 30 days, 24/7 | $72.45 | $85.50 |
| **While EC2 is STOPPED, 14 days** | **$2.19** | **$2.59** |

Stopping the instance does **not** stop EBS, snapshots, ECR, S3 or alarms.

### Bedrock model choice is material

| Model | 2,000 questions | 10,000 questions |
|---|---|---|
| **Nova Lite** | **$0.70** | ~$3.48 |
| Nova Pro | $12.83 | ~$64 |

**18× difference.** Nova Pro alone would consume more of the $100 than the
entire t3.medium deployment. Nova Lite is the recommendation; Nova Pro is
affordable only if question volume stays low.

### Tax treatment — rate known, applicability INACCESSIBLE

AWS price-list rates are **exclusive of tax**.

- Billed by **AISPL** (Amazon Internet Services Pvt. Ltd.) → Indian **GST 18%**
  applies. Every total above shows this.
- Billed by **AWS Inc.** (common for organiser-sponsored, credit-funded
  sandboxes) → Indian GST generally does **not** apply to the account holder.

**I cannot determine which**, and whether credits apply before or after tax is
also unknown. Plan against the **GST-inclusive** figure until confirmed.

### What is deliberately NOT assumed

- No free-tier eligibility (`t3.medium`/`t3.large` are never free-tier).
- No promotional credits — every dollar treated as paid.
- No CloudFront 1 TB free tier (our ~5 GB would fall inside it).
- No CloudWatch 10-free-alarms or 5 GB free ingestion.
- No Reserved Instance, Savings Plan or Spot pricing.

The model is biased to **overstate**, which is the right direction.

### ESTIMATED quantities (the rates are verified; these are not)

| Assumption | Value | Risk if wrong |
|---|---|---|
| Questions over 14 days | 2,000 | 10,000 on Nova Lite is still ~$3.48 |
| Tokens per question | ~3,500 in / ~350 out | from local prompt shape, not measured against Bedrock |
| Active CPU hours | 8 | the 14-day bound is $9.64, shown above |
| CloudWatch log volume | 2 GB | 10 GB would add $5.36 |
| Snapshot storage | ~12 GB avg | incremental; first is larger |
| ECR storage | ~5 GB | image measured 2.2 GB; assumes 2 versions |
| CloudFront egress | 5 GB / 200k req | almost certainly inside the free tier |
| S3 backups | 5 GB | grows with corpus |

---

## 11. Final architecture recommendation — ✅ DONE

**`t3.medium`, 24/7, `ap-south-1`, Bedrock **Nova Lite** for answer generation,
**BGE-M3 retained locally** for embeddings at 1024 dimensions, `unlimited` CPU
credits.**

Projected: **$20.54 ex-tax / $24.24 incl. 18% GST** over 14 days — about
**27% of the $90 ceiling**, preserving the $10 buffer. `t3.large` at $41.90
also fits, so budget is not what selects the smaller instance; the measurements
are.

### t3.medium vs t3.large, from measurements

| Dimension | t3.medium (2 vCPU / 4 GiB) | t3.large (2 vCPU / 8 GiB) |
|---|---|---|
| Memory margin | peak RSS **3992 MiB** vs 4096 MiB | ~4 GiB spare |
| CPU | API saturates **97.4%** of one vCPU | **identical — same 2 vCPU** |
| Ingest + serve together | works; p90 **6.29 s → 9.10 s** | both model copies fit in RAM |
| OOM kills (measured) | **0** | not measured |
| Requests (measured) | **55/55** | — |
| 14-day cost | **$20.54 / $24.24** | $35.51 / $41.90 |

**t3.large buys memory safety, not speed.** Same 2 vCPUs; p90 at concurrency 4
would still be ~9 s. If latency is the problem the answer is a different
instance family, not a bigger `t3`.

### The memory margin, stated honestly

**3992 MiB peak against 4096 MiB is 104 MiB — 2.5%. That is not production
headroom and I will not present it as such.**

It is a *measured survival*, not a safety margin. Specifically:

- it held only because **90 MiB of swap** absorbed the overflow, so the 4 GiB
  swapfile in `bootstrap.sh` is **load-bearing, not a precaution**;
- the compose memory limits sum to **6.4 GB on a 4 GB instance**. Docker limits
  are ceilings, not reservations — they stop one container running away, they
  do **not** stop the instance exhausting memory;
- **host OS + Docker overhead on the real instance is an ESTIMATE (300–500 MiB),
  never measured.** 104 MiB of margin is smaller than the error bar on that
  estimate. It is entirely possible that t3.medium does not fit, and the first
  honest test is the first instance;
- the corpus is **3 documents / 6 chunks**. Retrieval memory at real corpus
  scale is unmeasured.

**So: t3.medium is the recommendation, and the first thing to check on the live
instance is free memory under load — before any demo depends on it.** If
`MemoryUsedPercent` exceeds ~85% or swap is in steady use, move to t3.large.
That costs **+$15 ex-tax / +$17.66 incl. GST** over 14 days and is well inside
budget. **Treat the upgrade as likely, not as a contingency.**

### Operating constraints (measured, not guessed)

1. Concurrency **≤ 2** for acceptable latency (p90 ≤ 1.72 s). At 4, p90 is 9.1 s.
2. **Do not ingest during a demo** — it costs ~45% at p90.
3. **`--workers 1` and `--concurrency 1` must not be raised.** A second child
   touching the model adds ~1.9 GiB and will not fit.
4. Claude is **not** available in Mumbai on-demand (§7). If Claude is required,
   this architecture needs a cross-region profile or a different region, and the
   cost model must be recomputed.

### Explicitly rejected, per the constraints

NAT Gateway, EKS, OpenSearch Serverless, SageMaker endpoints, any load
balancer. None is in the design; none will be created.

---

## 12. Remaining blockers and the exact action each needs

| # | Blocker | Exact action | Who |
|---|---|---|---|
| 1 | **No SSO start URL / Identity Center region** | Send me those two strings | **You** (from the organisers) |
| 2 | Browser sign-in with MFA | Approve the device code I will show you | **You** (one step) |
| 3 | Account identity unverified | `sts:GetCallerIdentity` | Me, after 1–2 |
| 4 | Bedrock entitlement unverified | `bedrock:ListFoundationModels`, `ListInferenceProfiles` | Me, after 1–2 |
| 5 | Credit balance / spend / forecast | `ce:*`, `budgets:*` + organiser confirmation | Me + organisers |
| 6 | Billing entity (GST applicability) | read the account's billing entity | Me, after 1–2 |
| 7 | Claude not priced in `ap-south-1` | **Decide**: Nova Lite, or confirm a cross-region profile is permitted | **You** |
| 8 | t3.medium memory margin is 2.5% | Measure free memory on the first live instance before relying on it | Me, after provisioning approval |

Blocker **1 is the only one standing between here and all the account checks.**

---

## 13. Deployment preparation — ✅ DONE (4 defects found and fixed)

Review-only: **no AWS resource was created and no charge was incurred.** But a
review that only reads files finds only the defects that are visible in files,
so where I could run something locally, I ran it.

### 13.1 Origin authentication was not authenticating — **FIXED**

`deploy/nginx.conf` claimed to reject any request without a shared secret. It
did not:

```nginx
map $http_x_aura_edge $from_edge {
    default  0;
    "~^.+$"  1;      # ANY non-empty value
}
```

`curl -H 'X-Aura-Edge: x'` passed. `deploy/release.sh` had been sending the
literal string `local` — which is itself proof no secret was being compared,
because **no secret was defined anywhere**: not in the repo, not in
`.env.production.example`, not in the SSM parameter list, not in the docs.

That left the security group as the only control, and it **cannot** be
sufficient alone: its allowlist is CloudFront's shared `origin-facing` prefix
list, which every other CloudFront customer can also originate from.

**Fix:** `deploy/nginx.conf` → `deploy/nginx.conf.template`, rendered at
container start by the nginx image's envsubst entrypoint, comparing against
`AURA_EDGE_SECRET` from SSM. `NGINX_ENVSUBST_FILTER=^AURA_` keeps substitution
away from nginx's own `$host`, `$uri` and `${request_time}`. Compose declares
`${AURA_EDGE_SECRET:?}` so an unset secret **stops the container** rather than
rendering `"" 1;`, which an absent header would match.

**VERIFIED by running a real `nginx:1.27-alpine` container:**

| Request | Result |
|---|---|
| no header | **403** |
| empty header value | **403** |
| `X-Aura-Edge: x` — the old bypass | **403** |
| `X-Aura-Edge: local` — what release.sh sent | **403** |
| wrong secret | **403** |
| correct secret | passes upstream |
| secret in proxy logs | **0 occurrences** |
| `nginx -t` on the rendered config | syntax ok, test successful |
| `${request_time}` after envsubst | intact |
| compose with the variable unset | **refuses to start** |

`release.sh` no longer handles the secret at all: it asks the API container for
readiness over the compose network, and separately **fails the release** if the
proxy does not answer 403 to an unauthenticated request.

### 13.2 The nightly backup would have failed from night one — **FIXED**

`deploy/backup.sh` requires `AURA_BACKUP_BUCKET` and exits non-zero without it.
It appeared in **no template, no doc and no parameter list**. The systemd timer
would have failed on its first run — and a backup that never ran is discovered
during the restore that needed it.

**Fix:** added to `.env.production.example` with its `put-parameter` command,
and to a new **required-name check in `bootstrap.sh`** that refuses to start the
stack if `POSTGRES_PASSWORD`, `AURA_EDGE_SECRET`, `AURA_WIDGET_SESSION_SECRET`
or `AURA_BACKUP_BUCKET` is missing or empty. Each of those has a failure mode
that looks like a working deployment.

### 13.3 There was a backup procedure but no restore procedure — **FIXED**

`docs/deployment.md` quoted an RTO of 45 minutes "with database restore" and
marked it *not yet measured*. It could not have been measured: no restore
procedure existed.

**Fix:** wrote `deploy/restore.sh` and **ran it against a real database.**

| Check | Result |
|---|---|
| restore a 134 KB dump into a scratch database | **19 s, exit 0** |
| rows recovered | 17 tables, 336 conversation messages, 201 sources, 7 chunks, 7 embeddings |
| schema revision | `alembic_version = 0008_widgets` |
| live database touched | **no** |
| `--into aura` without the override flag | **refused, exit 1** |
| **empty dump** | **rejected, exit 1** — not reported as success |

It restores to a **scratch** database by default; overwriting live needs
`--into aura --i-understand-this-destroys-the-live-database` typed out. It
verifies rather than trusting the exit code, including an explicit check that
documents without chunks or embeddings is a **failed** recovery point — that
combination restores cleanly, reports plenty of rows, and answers nothing.

A bug found by running it, not by reading it: the first version chose `sudo`
by testing the docker socket then `command -v sudo`, which on Windows found
the Windows 11 `sudo.exe` — present, disabled by default — and swallowed every
command's output. Now it asks the daemon directly.

### 13.4 The documented teardown script did not exist — **FIXED**

`docs/deployment.md` §10 has documented `deploy/teardown.sh` since before it
existed. For a cost-control mechanism that is the worst possible state: the
document that tells you how to stop spending money pointed at nothing.

**Fix:** wrote `deploy/teardown.sh`. **Dry-run by default**; deleting needs
`--confirm` *and* typing the account id back; refuses to run without an
explicit `--profile` (never the default profile); finds resources by the tag
`Project=aura`; keeps the S3 backup bucket unless `--include-backups` is
passed. Teardown order per the docs: CloudFront → EC2 → EIP → EBS + snapshots
→ ECR → CloudWatch → SSM → IAM → S3.

**Its destructive path has never been executed**, because no AWS resource
exists. That is stated in the script header and in the docs. Its guard rails
and dry run are verified; its deletions are not.

### 13.5 An IAM permission was missing — **FIXED (in the doc)**

`backup.sh` calls `aws s3api head-object` to confirm the dump is over 1 KB.
That read is **`s3:GetObject`**, which was absent from the instance-profile
table in `docs/deployment.md` §4. The upload would have succeeded and the
**verification** would have failed with `AccessDenied` every night — and since
`BackupSucceeded` is emitted after that check, the `BackupMissing` alarm would
have fired nightly with the dumps sitting intact in the bucket. `restore.sh`
needs the same permission.

### 13.6 Everything else reviewed, and what was confirmed good

| Area | Result |
|---|---|
| Compose: no host ports but the proxy | ✅ postgres/redis publish nothing |
| Compose: all five services memory-limited | ✅ — but limits total 6.4 GB on 4 GB RAM (§11) |
| Compose: valid after edits | ✅ `docker compose config` passes |
| Persistent volumes | ✅ `pgdata`, `redisdata`, `models`, `uploads`, `web` all named |
| Migrations | ✅ `alembic upgrade head` from the `web` entrypoint under an advisory lock; no automatic destructive migration; head `0008_widgets` confirmed in the restored database |
| API healthcheck | ✅ `/health/ready`, 300 s start period (model load measured at ~70 s) |
| Worker healthcheck | ✅ `celery inspect ping`, not the inherited HTTP check |
| Beat healthcheck | ✅ deliberately disabled — every probe would be a false negative |
| **Secrets in the image** | ✅ **VERIFIED by scanning the built image**: no `.env`, `.pem`, `credentials` or `.netrc` outside the CA trust store; no `Cook_GPT-main/`; no `.git`; no secret-looking build steps; runs as non-root uid 10001 |
| `.dockerignore` | ✅ excludes `.env*`, `.venv`, `.git`, `Cook_GPT-main/` |
| No long-lived AWS keys anywhere | ✅ instance profile + IMDSv2 only |
| Widget / auth / tenant isolation / rate limiting | ✅ **290 tests passed** (`tests/security`, `tests/api/test_widget_api.py`, `tests/integration/test_rate_limit_redis.py`) |
| HTTPS | ⚠️ browser→CloudFront is HTTPS with HSTS set at the origin; **CloudFront→origin is plain HTTP** — documented weakness, needs a domain name to fix (~$12/yr) |
| Deployment commands + rollback | ✅ written into `docs/deployment.md` §9a, including the **three things an image rollback does not roll back**: schema, frontend assets, SSM configuration |

### 13.7 One behaviour worth knowing

If the `web` volume is empty, nginx's SPA fallback returns **500**, not 404
("rewrite or internal redirection cycle"). A deployment where asset copying
failed therefore reads as an application crash. `release.sh` syncs assets
before restarting the stack, so the ordering is right — but if you ever see a
blanket 500 on the site root and a healthy API, check the `web` volume first.

---

## Stopping point — awaiting your approval

### What I completed myself, with no action from you

Installed AWS CLI v2.44.3 (no admin needed) · searched exhaustively for
organiser SSO details · re-validated four key AWS rates live · found and
corrected the snapshot archive-tier trap · found and added the missing T3
CPU-credit cost line · reviewed every deployment artefact · **found and fixed
5 defects, four of them verified by running the fixed code** · wrote and
tested a restore procedure that did not exist · wrote the missing teardown
script · ran 290 security/widget/auth/tenant/rate-limit tests · updated
`docs/deployment.md` and this report.

### What I need from you

1. **The organiser's SSO start URL and Identity Center region.** Nothing in
   the account column can proceed without these two strings, and I will not
   invent them.
2. **One browser approval** when I run `aws sso login` — I will tell you the
   device code to match. I never see your password or MFA code.
3. **A decision on blocker 7**: Nova Lite (recommended, $0.70 per 2,000
   questions) or pursue Claude via a cross-region inference profile.
4. **Explicit approval to provision**, after I show you the post-authentication
   verification.

### Resources that would be created after your approval — the complete list

| Resource | Spec | 14-day cost (ex-tax) |
|---|---|---|
| EC2 instance | 1 × `t3.medium`, Amazon Linux 2023, `unlimited` credits | $15.05 + up to $9.64 credits |
| EBS volume | 1 × 30 GB gp3 | $1.26 |
| EBS snapshots | ~2, ~12 GB avg | $0.28 |
| Elastic IP | 1, attached | $0 while attached |
| Security group | 1, inbound 80 from CloudFront prefix list only | $0 |
| ECR repository | 1 (`aura-api`), ~2 images | $0.23 |
| S3 bucket | 1, backups, SSE-KMS, public access blocked | $0.06 + $0.11 requests |
| CloudFront distribution | 1, India price class | $0.55 + $0.24 |
| CloudWatch log groups | 2 (`/aura/app`, `/aura/proxy`) | $1.37 |
| CloudWatch alarms | 8, incl. budget alarms at $15/$30/$50/$80/$90 | $0.37 |
| SSM parameters | ~12, SecureString | $0 (standard tier) |
| IAM role + instance profile | 1 each, scoped per `docs/deployment.md` §4 | $0 |
| Bedrock | no resource — on-demand invocation only | $0.70 (Nova Lite, 2,000 q) |
| **Total** | | **$20.54 ex-tax / $24.24 incl. 18% GST** |

**NOT created:** NAT Gateway, EKS, OpenSearch Serverless, SageMaker endpoint,
load balancer, RDS, ElastiCache, IAM user, access key.

**I will create nothing until you say so.**

### Artefacts

| Path | Purpose |
|---|---|
| `scripts/aws_cost_model.py` | the cost model, re-runnable; rates from the price list |
| `deploy/nginx.conf.template` | origin auth that actually authenticates (§13.1) |
| `deploy/restore.sh` | the restore procedure, tested (§13.3) |
| `deploy/teardown.sh` | the cost-control teardown, dry-run by default (§13.4) |
| `docs/deployment.md` | §4 IAM, §7 origin auth, §8 restore, §9a rollback, §10 teardown |
| `REQUEST_Y_LOCAL_READINESS_REPORT.md` | the measurements §11 relies on |
| `REQUEST_Y_AWS_PREFLIGHT_REPORT.md` | this report |
