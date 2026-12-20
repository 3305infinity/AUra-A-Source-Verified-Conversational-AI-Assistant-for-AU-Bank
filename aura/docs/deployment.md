# Deployment — architecture, cost and operations

> ## ⏸️ STATUS: DESIGNED FOR FINALE — NOT DEPLOYED
>
> **Nothing in this document has been deployed, provisioned or billed.** No AWS
> account or sandbox has been requested. Deployment, backup, rollback, alarms
> and the cloud architecture below are a *design*, verified only as far as
> scripts that have never been run against a cloud account.
>
> **Every cost figure here is an ESTIMATE** derived from the public AWS Price
> List API, not a measurement of an actual bill. No invoice has ever been
> produced for this project.
>
> Re-stated 2026-12-19 for the Round 3 local-first submission.
>
> The AUreka 2026 organisers have confirmed that **infrastructure is not
> provided by default during Round 3**. It is available on a justified request
> subject to approval, and to teams qualifying for the Finale; anything
> provisioned for Round 3 is **decommissioned on 31 December 2026**.
>
> AUra therefore runs **entirely locally** for Round 3. See
> [`REQUEST_ZR_ROUND3_LOCAL_FIRST_REPORT.md`](../REQUEST_ZR_ROUND3_LOCAL_FIRST_REPORT.md)
> and the local quickstart in the README. **No AWS account, SSO login, EC2
> instance or Bedrock credential is needed to run, demonstrate or test AUra.**
>
> **Nothing in this document has been deleted or weakened.** The Bedrock
> provider, deployment scripts, production compose, SSM integration, backup and
> restore scripts, cost model and monitoring configuration are all intact and
> stay accurate, so this plan can be executed on approval or on reaching the
> Finale without redoing the work. Treat everything below as *ready and
> waiting*, not as *current*.

Target environment, **when it is approved**: the hackathon AWS account, region
**ap-south-1 (Mumbai)**, total budget **$100**, target spend **under $90**.

**Nothing in this document has been deployed.** It is the proposal required
before billable resources are created, plus the operational material that goes
with it. Every figure marked *estimate* is exactly that; figures become
*measured* only when they appear in a bill or a test result, and this document
will be updated in place rather than rewritten to look prescient.

---

## 1. What has to run

The audit that shaped every choice below:

| Component | Requirement | Consequence |
|---|---|---|
| FastAPI app | Python 3.11, async, one process | Small, but see embeddings |
| **BGE-M3 embeddings** | `torch` (~2 GB installed) + 2.2 GB weights, **~3 GB resident** | **This decides the architecture** |
| PostgreSQL | 16 with `pgvector` | Managed or self-hosted |
| Redis | broker, result backend, now also the shared rate limiter | Small |
| Celery worker + beat | crawl scheduling, ingestion | Shares the model when ingesting |
| React app + admin | static build, ~580 kB main chunk | Static hosting |
| Widget | 33 kB, immutable versioned path, cross-origin | Static hosting + long cache |

The embedding model is the whole problem. A 5 GB image that needs 3 GB of RAM
and tens of seconds to load rules out every scale-to-zero runtime: a cold
start that large is not a cold start, it is an outage. So the compute has to
be something that stays warm, and the cheapest thing that stays warm is a
small instance.

---

## 2. The architecture

```
                    Internet
                       │
                       │ HTTPS (TLS terminated at the edge,
                       │        *.cloudfront.net certificate)
                       ▼
        ┌──────────────────────────────┐
        │        CloudFront            │   free tier: 1 TB/mo, 10M requests
        │  cache: /assets/*  immutable │
        │         /aura/vX/* immutable │
        │  no-store: /api/*            │
        └──────────────┬───────────────┘
                       │ HTTP, origin-facing prefix list only,
                       │ plus a shared secret header  ← see §7, this is a
                       ▼                                 documented weakness
        ┌──────────────────────────────────────────────┐
        │  EC2 t3.medium (2 vCPU, 4 GB) + 4 GB swap    │
        │  Amazon Linux 2023, IMDSv2 only, no SSH      │
        │  from the internet (SSM Session Manager)     │
        │                                              │
        │  ┌────────┐  :80                             │
        │  │ nginx  │──────┐  static: React + widget   │
        │  └────────┘      │                           │
        │                  ▼                           │
        │  ┌──────────────────┐   ┌─────────────────┐  │
        │  │ api (uvicorn)    │   │ worker (celery) │  │
        │  │ + BGE-M3 ~3 GB   │   │ beat (celery)   │  │
        │  └────────┬─────────┘   └────────┬────────┘  │
        │           │                      │           │
        │     ┌─────▼──────┐        ┌──────▼──────┐    │
        │     │ postgres16 │        │   redis 7   │    │
        │     │ + pgvector │        │ broker +    │    │
        │     │            │        │ rate limiter│    │
        │     └─────┬──────┘        └─────────────┘    │
        │           │ EBS gp3 30 GB (encrypted)        │
        └───────────┼──────────────────────────────────┘
                    │ nightly pg_dump
                    ▼
        ┌──────────────────────┐    ┌─────────────────────┐
        │  S3 (SSE-KMS, block  │    │ SSM Parameter Store │
        │  public, lifecycle)  │    │ SecureString        │
        │  backups only        │    │ /aura/prod/*        │
        └──────────────────────┘    └─────────────────────┘

        CloudWatch: logs (/aura/app, /aura/proxy), metrics, alarms
        AWS Budgets: $15 / $30 / $50 / $80 / $90
        Bedrock: on-demand invoke from the instance profile
```

### Why each piece, and what was rejected

**Compute — EC2 t3.medium, not App Runner, Fargate or Lambda.**
App Runner's smallest instance is 1 vCPU / 2 GB, which cannot hold the model;
2 vCPU / 4 GB is ~$0.064/hr ≈ **$47/month**, and it still pays to pull a 5 GB
image on every deployment. Fargate is comparable and adds a load balancer to
reach it. Lambda caps at 10 GB image and would pay a 30–60 s cold start per
idle period, or provisioned concurrency, which is more expensive than the
instance. A t3.medium at an estimated **~$27/month** runs everything and keeps
the model warm. The cost of that choice is honest: one instance is one
availability zone and one point of failure.

**PostgreSQL — in a container on the instance, not RDS.**
RDS `db.t4g.micro` is ~$12–14/month plus storage, and Aurora Serverless v2's
0.5-ACU floor is ~$43/month. RDS would give automated backups, point-in-time
recovery and a managed upgrade path — genuinely better operationally. It is
rejected only on budget: adding $14/month to a $100 total is 1/7th of the
budget for a two-week demonstration. The trade is covered by nightly dumps to
S3 and EBS snapshots. **If this were a real production system, this is the
first decision to reverse.**

**Redis — container, not ElastiCache.** The smallest ElastiCache node is
~$12/month for a broker holding transient jobs and rate-limit buckets. The
container costs nothing extra.

**Static assets — nginx on the instance, fronted by CloudFront, not S3.**
S3 + CloudFront would be marginally cheaper and more durable. One origin was
chosen instead because it removes an entire deployment path: there is one
place assets live, one thing to invalidate, and no window where the bucket and
the API disagree about which release is live. CloudFront still caches them, so
the instance serves each asset approximately once.

**Secrets — SSM Parameter Store, not Secrets Manager.** Standard parameters
are free; Secrets Manager is $0.40 per secret per month and its rotation
features are not used here.

**No NAT gateway** ($32/month on its own), **no ALB** ($16/month + LCU), **no
EKS**, **no OpenSearch**, **no provisioned Bedrock throughput**. The instance
sits in a public subnet with an Elastic IP and a security group that allows
inbound only from CloudFront's origin-facing prefix list.

---

## 3. Cost estimate

**All figures are estimates** at ap-south-1 on-demand list prices and will be
confirmed against the AWS Pricing API before any resource is created. Nothing
here is a measured bill.

| Service | Configuration | Est. monthly | Est. 14-day |
|---|---|---|---|
| EC2 | t3.medium on-demand, 730 h | $27.40 | $12.80 |
| EBS | gp3, 30 GB, encrypted | $2.75 | $1.30 |
| EBS snapshots | ~10 GB changed | $0.50 | $0.25 |
| ECR | one ~5 GB image, a few tags | $0.75 | $0.35 |
| S3 | backups, < 1 GB, lifecycle 14 d | $0.05 | $0.03 |
| CloudFront | within the perpetual free tier | $0.00 | $0.00 |
| CloudWatch logs | ~2 GB/mo, 5 GB free | $0.00 | $0.00 |
| CloudWatch alarms | 8 standard alarms | $0.80 | $0.40 |
| SSM Parameter Store | standard parameters | $0.00 | $0.00 |
| Data transfer | origin → CloudFront is free | $0.00 | $0.00 |
| Bedrock | on-demand, demo volume | < $1.00 | < $1.00 |
| **Total** | | **≈ $33** | **≈ $16** |

**Headroom against the $100 cap is large**, and the dominant line is the
instance. The single most effective cost control is therefore stopping the
instance when nobody is demonstrating: a stopped instance bills only its EBS
volume, around $0.09/day.

### Cost per interaction

Cannot be stated yet. It needs the load test's request count and the Bedrock
token counts, neither of which exists. It will be computed as
`(instance hours × rate + Bedrock tokens × rate) ÷ answered questions` and
labelled measured when it is.

### Budget alarms

Five AWS Budgets notifications at **$15, $30, $50, $80 and $90** of actual
spend, plus a forecast alarm at $90.

At $100 there is no AWS control that reliably stops billing. Budgets can
trigger an action — stopping the instance via SSM Automation — and that is
worth having, but two things have to be said plainly:

1. **Billing data lags.** Cost Explorer and Budgets update several times a
   day, not continuously. A spend alarm can fire hours after the spend.
2. **An action stops future charges, not accrued ones.** By the time $100 is
   visible, $100 has already been spent.

The real control is the shape of the architecture: no autoscaling, no
per-request billing except Bedrock, and a fixed hourly cost that cannot
surprise anyone.

---

## 4. IAM

The instance profile gets exactly these, each with a reason:

| Permission | Scope | Why |
|---|---|---|
| `ssm:GetParametersByPath` | `/aura/prod/*` | read configuration at boot |
| `kms:Decrypt` | the parameter key | decrypt SecureStrings |
| `ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer` | the `aura-api` repository | pull the image |
| `s3:PutObject`, `s3:ListBucket`, `s3:DeleteObject` | the backup bucket prefix only | nightly dump and expiry |
| `s3:GetObject` | the backup bucket prefix only | **see below** — `head-object` after the upload, and reading a dump back during a restore |
| `bedrock:InvokeModel` | the single approved model ARN | answer generation |
| `cloudwatch:PutMetricData`, `logs:*` on `/aura/*` | | metrics and logs |

`s3:GetObject` was missing from this table. `backup.sh` calls
`aws s3api head-object` to check the uploaded dump is larger than 1 KB — that
read is `s3:GetObject`, so without it the upload would have succeeded and the
**verification** would have failed with `AccessDenied` every night. The
`BackupSucceeded` metric is emitted after that check, so the `BackupMissing`
alarm would have fired nightly with the dumps sitting intact in the bucket.
`restore.sh` needs the same permission to read a dump back.

No `ecr:PutImage` — the instance cannot push an image, so a compromised
instance cannot publish one. No `ssm:PutParameter` — it can read its
configuration, not rewrite it. No long-lived access keys exist anywhere;
humans use IAM Identity Center with MFA, and the instance uses its profile
through IMDSv2.

---

## 5. Database and migrations

Migrations run from the `web` container's entrypoint, under a **PostgreSQL
advisory lock**, before uvicorn starts. Alembic has a version table but no
mutual exclusion, so two containers starting together would race on DDL.

The upgrade path is the existing chain to `0008_widgets`. `pgvector` is
created by `scripts/init-db.sql` on first boot, the same file development
uses, so the extension cannot be present in one environment and missing in
the other.

Rules that do not change for deployment:

- **No destructive migration runs automatically.** The entrypoint runs
  `alembic upgrade head` only. Downgrades are a manual, deliberate act.
- **No synthetic data is loaded.** `scripts/widget_demo.py` exists for local
  demonstration and must never be pointed at the deployed database. The
  deployed corpus contains what the crawler legitimately obtained, which today
  is **0 AU Bank documents** — see `docs/corpus.md`.
- Persistence across restarts is verified by restarting the stack and
  re-reading a conversation, not by assuming a volume works.

---

## 5a. Health probes and the dependency policy

Two endpoints, deliberately not interchangeable.

**`/health/live`** — the process is running. It consults nothing. A model that
will not load, a database that is down and a broker that is unreachable all
leave liveness at 200, because restarting a process does not fix any of them;
it only loads the same missing file again, more slowly, in a loop.

**`/health/ready`** — the process can actually serve a question. Every required
dependency is *exercised*, not described. This is a correction of a real
defect: the first version reported the embedding provider by copying
`settings.embedding_provider` into the response, so a container whose model
file was missing returned exactly the same 200 as a healthy one and a load
balancer would have sent it live traffic.

| Dependency | Required? | What is checked |
|---|---|---|
| PostgreSQL | always | `SELECT 1` on a pooled connection |
| pgvector | always | the `vector` extension exists in *this* database |
| Migrations | always | `alembic_version` equals the head of the scripts in the image |
| Embeddings | always | a real `embed_query` call; the vector width must match `AURA_EMBEDDING_DIMENSION` |
| Redis | **conditionally** | PING, only when `AURA_JOB_QUEUE=celery` or `AURA_RATE_LIMIT_BACKEND=redis` |
| Clerk auth | never | reported; public routes still work and protected ones fail closed |
| OCR, ASR | never | reported; both are off by default |

Redis is conditional on purpose. A single-process deployment with an inline
queue and the in-memory limiter serves every request correctly without it, and
failing readiness for a dependency the configuration does not use would take a
working service out of rotation. When it *is* configured, it is required: a
dead broker means uploads are accepted and silently never processed, and a
dead limiter backend means the control in front of every public widget route
is inert.

**Cost of the embedding check.** A real inference is not free, and the first
one loads a 2.2 GB model. The verdict is therefore cached:

- a success is trusted for `AURA_HEALTH_EMBEDDING_TTL_SECONDS` (default 300);
- a failure is retried after `AURA_HEALTH_EMBEDDING_FAILURE_TTL_SECONDS`
  (default 30), so recovery is noticed quickly without hammering;
- only one probe runs at a time — concurrent callers share the in-flight
  result rather than starting a second model load;
- a readiness request waits at most
  `AURA_HEALTH_EMBEDDING_TIMEOUT_SECONDS` (default 2) for an in-flight probe,
  then answers `initialising` and 503. Measured: ~30 ms warm, 70 s for the
  first load.

The container `HEALTHCHECK` targets `/health/ready` with
`--start-period=300s`, which must stay comfortably above the measured model
load time; see `REQUEST_Y_LOCAL_READINESS_REPORT.md` for the measurements.

---

## 6. Monitoring and alarms

Logs go to CloudWatch: `/aura/app` (the API, worker and beat, as structured
JSON) and `/aura/proxy` (nginx). The nginx log format deliberately omits the
client IP; CloudFront's own logs hold it if it is ever needed, which keeps one
fewer copy of personal data in a second system.

**None of this is provisioned.** There is no CloudWatch alarm definition, no
Terraform or CDK, and nothing in `deploy/` that creates any of it — this
section is a design, written so that whoever deploys has the decisions already
made. Nothing in this repository has ever been deployed, so no alarm here has
ever fired or been tested. `deploy/docker-compose.prod.yml` does define real
container `healthcheck` blocks for Postgres, Redis and the API; those are the
only monitoring that exists as code.

Nine alarms, chosen to be actionable rather than numerous — an alarm nobody
acts on trains people to ignore the ones that matter:

| Alarm | Condition | What it means |
|---|---|---|
| InstanceDown | `StatusCheckFailed` ≥ 1 for 2 min | the box is gone |
| ApiUnhealthy | no `/health/ready` 200 in 5 min | the stack is up, the app is not |
| High5xx | > 10 `5xx` in 5 min | the application is failing |
| Latency | p95 > 10 s over 5 min | answers have stopped arriving usefully |
| MemoryHigh | `MemoryUsedPercent` > 90 for 10 min | the model is about to be killed |
| DiskHigh | `DiskUsedPercent` > 85 | the dump or the logs will fail next |
| QueueBacklog | Redis list length > 100 for 15 min | the worker is stuck |
| BackupMissing | no `BackupSucceeded` in 36 h | the backup silently stopped |
| BedrockThrottled | throttle count > 0 in 5 min | model calls are being refused |

Plus the five budget notifications.

**Logs must never contain** credentials, OTPs, card numbers, Aadhaar or PAN
numbers, access tokens, raw document contents or question text. The
application already redacts credentials before storage and logs shapes rather
than content; the deployment does not loosen that.

---

## 7. Security configuration, and one honest weakness

What the deployment enforces:

- HTTPS to the browser, with HSTS set at the origin so it survives an edge
  configuration change.
- `AURA_ENV=production`, which refuses to start with wildcard CORS, with the
  widget boundary enabled but origin checking off, with rate limiting off, or
  with a widget secret under 32 characters.
- `/docs`, `/redoc` and `/openapi.json` are disabled in production by the
  existing configuration.
- No source maps are shipped for the widget; the React build's maps are not
  uploaded.
- Request size capped at nginx before the application sees a body.
- Postgres and Redis publish no host port at all.
- The database password, widget session secret, edge secret and Clerk issuer
  come from SSM at boot into a root-owned `0600` file. `deploy/bootstrap.sh`
  checks each required name is present and non-empty and refuses to start the
  stack otherwise, because every one of them has a failure mode that looks
  like a working deployment.

### Origin authentication — a defect found and fixed before deployment

`deploy/nginx.conf` claimed to reject any request without a shared secret
header. It did not. The map behind the check read:

```nginx
map $http_x_aura_edge $from_edge {
    default  0;
    "~^.+$"  1;      # any non-empty value
}
```

Any value passed. `curl -H 'X-Aura-Edge: x'` satisfied it, and `release.sh`
had been sending the literal string `local` — which is itself the evidence
that no secret was ever being compared, because there was no secret defined
anywhere in the repository, the SSM parameter list or this document.

That left the security group as the only control in front of the origin, and
the security group **cannot** be sufficient on its own: its allowlist is
CloudFront's shared `origin-facing` prefix list, which every other CloudFront
customer can also originate from. "Restricted to CloudFront" would have meant
"restricted to anyone willing to put a distribution in front of this address".

The fix: `deploy/nginx.conf` became `deploy/nginx.conf.template`, rendered at
container start by the nginx image's envsubst entrypoint, with the map key
compared against `AURA_EDGE_SECRET` from SSM. `NGINX_ENVSUBST_FILTER=^AURA_`
keeps substitution away from nginx's own `$host`, `$uri` and `${request_time}`.
The compose file declares the variable `${AURA_EDGE_SECRET:?}` so that an unset
secret stops the container rather than rendering `"" 1;`, which an *absent*
header would match — fail-open, the original bug by another route.

Verified by running it, not by reading it. Against a real `nginx:1.27-alpine`
container with the template mounted:

| Request | Result |
|---|---|
| no header | 403 |
| `X-Aura-Edge;` (empty value) | 403 |
| `X-Aura-Edge: x` — the old bypass | 403 |
| `X-Aura-Edge: local` — what release.sh used to send | 403 |
| `X-Aura-Edge: <wrong secret>` | 403 |
| `X-Aura-Edge: <correct secret>` | passes to upstream |
| secret present in proxy logs | 0 occurrences |
| compose interpolation with the variable unset | refuses to start |

`release.sh` no longer handles the secret at all. It asks the API container
for readiness over the compose network, and separately asserts that the proxy
answers **403** to a request carrying no edge header — a release fails if
origin authentication is not live.

**The weakness that remains, stated plainly:** CloudFront reaches the origin
over **plain HTTP**. CloudFront requires a certificate from a public CA for an
HTTPS origin, which requires a domain name, which this environment does not
have. Both mitigations above are now real, but neither encrypts the hop.
Traffic between the edge and the instance traverses the AWS network
unencrypted.

For a banking assistant that is not acceptable indefinitely. It is acceptable
for a time-boxed demonstration with a synthetic corpus, and the fix is a
domain name plus ACM or Let's Encrypt, which costs about $12 a year.

### Rate limiting

Request W recorded this as unimplemented. The current position:

- **The widget boundary is rate limited**, per widget, per session and per
  client, and the limiter is now genuinely **shared through Redis**. Until
  Request Y the Redis backend was selectable but never connected, so it
  silently used the in-process limiter; that is fixed and pinned by
  `tests/integration/test_rate_limit_redis.py`, including a test that fails if
  the wiring is removed.
- **The first-party API is still unlimited.** It sits behind Clerk
  authentication, so it is not anonymous, but an authenticated tenant can
  still issue unbounded requests.

A single instance means the in-process fallback would still bound traffic if
Redis failed, so the fail-open path degrades rather than disappears.

---

## 8. Backup and recovery

Two mechanisms, for two different failures:

| | Logical dump | EBS snapshot |
|---|---|---|
| What | `pg_dump` piped to S3, gzipped | whole-volume point in time |
| When | nightly 19:30 UTC (01:00 IST) | before each release |
| Restores | into any PostgreSQL 16 | the whole instance |
| Retention | 14 days, lifecycle enforced | 7 days |

The dump is streamed straight to S3 rather than written to the instance disk,
and the script fails loudly if the result is under 1 KB — a gzipped dump of an
empty schema is still several kilobytes, so anything smaller means the dump
produced nothing. It emits a `BackupSucceeded` metric, which the
`BackupMissing` alarm watches, because the usual way a backup strategy fails
is silently.

`AURA_BACKUP_BUCKET` is **required** by `backup.sh` and was missing from
`deploy/.env.production.example`, so the nightly timer would have failed from
its first run — and a backup that never ran is discovered during the restore
that needed it. It is now in the template and in `bootstrap.sh`'s required-name
check.

### Restoring

`deploy/restore.sh`. The backup half of this section existed long before the
restore half did, which is the usual way a backup strategy fails.

```bash
# What is in the bucket
deploy/restore.sh --list

# Restore into a scratch database. This is the default and it does not
# touch the live one.
deploy/restore.sh --from s3://$AURA_BACKUP_BUCKET/postgres/aura-20261219T193000Z.sql.gz

# Or from a local file, into a named scratch database
deploy/restore.sh --from ./aura-20261219T193000Z.sql.gz --into aura_check

# Replacing the live database is possible and deliberately awkward
deploy/restore.sh --from s3://... --into aura --i-understand-this-destroys-the-live-database
```

It streams the dump rather than landing it on the instance disk, recreates the
target, creates the `vector` extension first so a dump taken without extensions
still restores, and then **verifies** rather than trusting the exit code:

- the restored database has tables in `public`, or it fails;
- exact counts for `documents`, `chunks` and `embeddings`, and it fails if
  there are documents but no chunks or no embeddings. That combination
  restores cleanly, reports plenty of rows, and answers nothing — retrieval
  needs the vectors, not just the text;
- it prints the `alembic_version` row, because restoring last week's dump
  under this week's code is only safe if the revisions agree.

**Measured, on the local containerised stack** — a 134 KB gzipped dump,
17 tables, 336 conversation messages, 201 sources, 7 chunks and 7 embeddings:

| | Result |
|---|---|
| restore into a scratch database | **19 s**, exit 0 |
| rows and revision after restore | 17 tables, `alembic_version = 0008_widgets` |
| live database touched | no |
| `--into aura` without the override flag | refused, exit 1 |
| empty dump | **rejected**, exit 1 — not reported as success |

**Recovery objectives**

| | Target | Measured |
|---|---|---|
| RPO | 24 h (nightly dump) | not yet measured |
| RTO, application only | 15 min (redeploy to a new instance) | not yet measured |
| RTO, with database restore | 45 min | restore step: 19 s locally, see above |

The restore step is now a measurement; the end-to-end RTO is still a target,
because it includes launching an instance and pulling an image, and no AWS
resource has been created. The 19 s figure is from a small corpus on a
developer machine and is **not** a prediction for a loaded database on a
`t3.medium` — it establishes that the procedure works and is verified, not how
long it will take at size.

**The pre-release EBS snapshot is a manual step.** The table above says
"before each release", but `release.sh` does not take one: it deliberately
creates no AWS resources, so that a routine deploy cannot change the shape of
the system. Take it by hand first:

```bash
VOL=$(aws ec2 describe-instances --profile "$AWS_PROFILE" --region ap-south-1 \
  --instance-ids "$ID" \
  --query 'Reservations[].Instances[].BlockDeviceMappings[].Ebs.VolumeId' --output text)
aws ec2 create-snapshot --profile "$AWS_PROFILE" --region ap-south-1 \
  --volume-id "$VOL" --description "pre-release $(git rev-parse --short HEAD)" \
  --tag-specifications 'ResourceType=snapshot,Tags=[{Key=Project,Value=aura}]'
```

The tag is what `deploy/teardown.sh` finds it by later. An untagged snapshot
is one that bills until someone notices it.

**Configuration recovery** is the point of SSM: a replacement instance reads
the same parameters at boot and comes up identically. The only state that is
not in SSM or S3 is the model cache, which re-downloads in a few minutes.

---

## 9. Load testing plan

> **This plan has not been executed — there is no deployed stack to run it
> against.** Load figures that *do* exist are **LOCAL MEASUREMENTS** taken on a
> developer laptop with `scripts/local_load_test.py`; see
> [`docs/load-testing.md`](load-testing.md). Those numbers describe one
> machine under one load and are not production capacity. Do not merge the two
> sets of figures.

Against the deployed stack, not a health endpoint. Realistic requests: open a
widget session, start a conversation, ask a real question, read the answer.

Ramp: 1 → 2 → 5 → 10 concurrent users, each step held for 2 minutes, stopping
early if memory exceeds 90 %, if p95 exceeds 15 s, or if error rate exceeds
5 %. Measured at each step: requests per second, p50/p95/p99, error rate,
database connections in use, CPU, memory, swap, and Celery queue depth. Then
one dependency-failure case: stop Redis and confirm the API degrades with a
clear error rather than hanging.

**Ten concurrent users is a small test**, bounded by a 2-vCPU instance running
a CPU-bound embedding model. Whatever it measures will be reported as what it
is, and no capacity claim will be extrapolated from it.

---

## 9a. Deploying, and rolling back

### First deploy, in order

```bash
export AWS_PROFILE=aura-hackathon          # never the default profile
export AWS_REGION=ap-south-1

# 1. Secrets and configuration into SSM. Names must match the required list
#    in deploy/bootstrap.sh or the stack refuses to start.
for N in POSTGRES_PASSWORD AURA_EDGE_SECRET AURA_WIDGET_SESSION_SECRET; do
  aws ssm put-parameter --type SecureString --name "/aura/prod/$N" \
    --value "$(openssl rand -hex 32)"
done
aws ssm put-parameter --type String --name /aura/prod/AURA_BACKUP_BUCKET \
  --value "aura-backups-<suffix>"
# ...plus the non-random values from deploy/.env.production.example

# 2. Launch the instance with deploy/bootstrap.sh as user-data. It renders
#    /etc/aura/.env from SSM and starts nothing until release.sh has shipped
#    a compose file.

# 3. Ship code and assets. Runs the test gate first and fails the release if
#    the API is not ready or the proxy does not refuse unauthenticated callers.
AURA_PUBLIC_URL=https://<distribution>.cloudfront.net \
VITE_CLERK_PUBLISHABLE_KEY=pk_... \
deploy/release.sh <instance-ip>

# 4. Download the embedding weights once. Deliberately not done at boot: a
#    2.2 GB download inside a boot loop is an outage that reads as a slow start.
ssh ... 'cd /opt/aura && sudo docker compose -f docker-compose.prod.yml \
  --env-file /etc/aura/.env run --rm fetch-model'

# 5. Confirm readiness genuinely exercises its dependencies (see §5a).
ssh ... 'sudo docker compose -f /opt/aura/docker-compose.prod.yml \
  --env-file /etc/aura/.env exec -T api curl -fsS http://127.0.0.1:8000/health/ready'
```

### Rolling back

Images are tagged with the git SHA, never `latest` alone, so "which build is
running" is answerable and so is "which build was running before".

```bash
# What is available, newest last
aws ecr describe-images --repository-name aura-api \
  --query 'sort_by(imageDetails,&imagePushedAt)[].[imagePushedAt,imageTags[0]]' \
  --output table

# What is running now
ssh ... 'sudo cat /etc/aura/image.env'

# Roll the application back. No rebuild, no test run, no asset copy.
ssh ... 'cd /opt/aura && sudo AURA_IMAGE=<registry>/aura-api:<previous-sha> \
  docker compose -f docker-compose.prod.yml --env-file /etc/aura/.env up -d api worker beat'
```

**Three things that an image rollback does not roll back.** Each of them has
to be handled separately, and assuming otherwise is how a rollback makes an
incident worse:

1. **The database schema.** The `web` entrypoint runs `alembic upgrade head`
   at start, under an advisory lock. Rolling the image back does not
   downgrade anything, and the older code then runs against a newer schema.
   If the release you are backing out contained a migration, that is a manual
   `alembic downgrade` — a deliberate act, never automatic — or a restore from
   the pre-release snapshot. Check before you roll:
   `sudo docker compose ... exec -T api alembic current`.
2. **The frontend and the widget.** nginx serves them from the `web` volume,
   which `release.sh` overwrites. An API rollback leaves the new bundle in
   place. Re-run `release.sh` from the previous commit to roll the assets
   back, or accept a new frontend against old API behaviour knowingly.
3. **Configuration.** `/etc/aura/.env` is rendered from SSM at boot. If the
   release changed a parameter, change it back in SSM and re-render — the
   image carries none of it.

**Whole-instance rollback** is the pre-release EBS snapshot (see §8): detach,
restore the snapshot to a new volume, attach, boot. Slower, and the only
option that also returns the database to its pre-release state.

---

## 10. Shutdown and cleanup

```bash
# Pause spending, keep the data (≈ $0.09/day for the volume)
aws ec2 stop-instances --instance-ids "$ID" --region ap-south-1

# Resume
aws ec2 start-instances --instance-ids "$ID" --region ap-south-1

# Remove everything, in dependency order. Destructive; take a final dump first.
deploy/teardown.sh --profile aura-hackathon                    # DRY RUN, deletes nothing
deploy/teardown.sh --profile aura-hackathon --confirm          # deletes; type the account id
deploy/teardown.sh --profile aura-hackathon --confirm --include-backups   # also the S3 dumps
```

`deploy/teardown.sh` is **dry-run by default** and lists every resource it
would delete, found by the tag `Project=aura` rather than by hardcoded ids.
Deleting requires `--confirm` *and* typing the account id back, so a
tab-completed command cannot empty an account. It refuses to run without an
explicit `--profile`: the default profile is whatever was configured last, and
that is not a safe thing to point a teardown at. The S3 backup bucket survives
unless `--include-backups` is passed, because after everything else is gone it
is the only remaining thing with any value.

This file previously documented `deploy/teardown.sh` while no such file
existed — the document that tells you how to stop spending money pointed at
nothing. The script exists now, **but its destructive path has never been
executed**, because no AWS resource has ever been created. Read its dry-run
output before trusting it, and confirm in the console afterwards.

Teardown order: CloudFront distribution (disable, wait, delete) → EC2 instance
→ Elastic IP release → EBS volume and snapshots → ECR images → S3 backup
bucket (only after a final dump is copied elsewhere) → CloudWatch log groups
and alarms → SSM parameters → IAM role and policies.

A forgotten Elastic IP is the classic surprise: it is free while attached to a
running instance and **billed when it is not**.

---

## 11. What is not deployed

At the time of writing: **everything above**. No AWS resource exists, no
image has been pushed, no URL serves anything. The artefacts in `deploy/`
are complete and reviewed, and the AWS account has not been contacted.

This section will be replaced with the deployed inventory — resource ids,
URLs, measured costs — when deployment actually happens, and not before.
