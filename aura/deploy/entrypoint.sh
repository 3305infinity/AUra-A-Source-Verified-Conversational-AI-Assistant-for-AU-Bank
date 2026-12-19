#!/usr/bin/env bash
# =============================================================================
# One entrypoint, three roles.
#
#   web     uvicorn, after migrations have been applied
#   worker  celery worker
#   beat    celery beat (the crawl scheduler)
#   migrate run migrations and exit, for a one-shot container
#   shell   an interactive python, for diagnosis
#
# Rules this script enforces, each because the alternative has bitten someone:
#
# 1. Migrations run in ONE place. Only the web role migrates, and only after
#    taking an advisory lock, so two containers starting together cannot run
#    Alembic concurrently against the same database.
# 2. Model weights are never downloaded at startup. A 2.2 GB download during a
#    boot loop is an outage that looks like a slow start.
# 3. Nothing starts before its dependencies answer. A worker that starts
#    against a dead broker spins and logs nothing useful.
# =============================================================================
set -Eeuo pipefail

ROLE="${1:-web}"

log() { printf '%s entrypoint[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$ROLE" "$*"; }
die() { log "FATAL: $*"; exit 1; }

# --- dependency gates --------------------------------------------------------

wait_for() {
  local name="$1" probe="$2" attempts="${3:-60}"
  local i=1
  until eval "$probe" >/dev/null 2>&1; do
    if (( i >= attempts )); then
      die "$name did not become reachable after $attempts attempts"
    fi
    log "waiting for $name ($i/$attempts)"
    sleep 2
    i=$(( i + 1 ))
  done
  log "$name is reachable"
}

postgres_probe='python - <<PY
import asyncio, os, sys
import asyncpg
url = os.environ["AURA_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
async def main():
    conn = await asyncpg.connect(url, timeout=5)
    await conn.execute("SELECT 1")
    await conn.close()
asyncio.run(main())
PY'

redis_probe='python - <<PY
import os, redis
redis.Redis.from_url(os.environ["AURA_REDIS_URL"], socket_timeout=5).ping()
PY'

# --- model weights -----------------------------------------------------------

check_weights() {
  # `fake` is the deterministic test provider and needs nothing on disk. Any
  # real provider must already have its weights in the mounted volume.
  local provider="${AURA_EMBEDDING_PROVIDER:-fake}"
  [[ "$provider" == "fake" ]] && return 0

  if ! find /models -maxdepth 4 -type d -name "*bge-m3*" 2>/dev/null | grep -q .; then
    die "AURA_EMBEDDING_PROVIDER=$provider but no model is present in /models.
Weights are deliberately not downloaded at startup: a 2.2 GB fetch inside a
boot loop is an outage that reads as a slow start, and it would repeat on
every restart. Run the one-off download job first:

    docker compose -f deploy/docker-compose.prod.yml run --rm fetch-model

See docs/deployment.md."
  fi
  log "model weights present in /models"
}

# --- migrations --------------------------------------------------------------

run_migrations() {
  # A PostgreSQL advisory lock, not a file lock: the contention is between
  # containers on possibly different hosts, and the database is the only thing
  # they all share. Alembic has its own version table but no mutual exclusion,
  # so two simultaneous upgrades race on DDL.
  log "applying migrations"
  python - <<'PY'
import asyncio
import os
import sys

import asyncpg

LOCK_ID = 0x4155_5241  # "AURA"


async def main() -> int:
    url = os.environ["AURA_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(url, timeout=10)
    try:
        # Block rather than skip. Skipping would let a container start against
        # a schema that is mid-upgrade.
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_ID)
        import subprocess

        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd="/srv/aura",
            check=False,
        )
        return result.returncode
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", LOCK_ID)
        await conn.close()


raise SystemExit(asyncio.run(main()))
PY
  log "migrations applied"
}

# --- roles -------------------------------------------------------------------

: "${AURA_DATABASE_URL:?AURA_DATABASE_URL is required}"

case "$ROLE" in
  web)
    wait_for postgres "$postgres_probe"
    [[ -n "${AURA_REDIS_URL:-}" ]] && wait_for redis "$redis_probe"
    check_weights
    run_migrations
    log "starting uvicorn"
    # One worker. The embedding model is several gigabytes resident, so a
    # second worker process doubles memory for no throughput gain on a
    # two-vCPU instance -- the model, not the event loop, is the bottleneck.
    exec python -m uvicorn app.main:app \
      --host 0.0.0.0 \
      --port 8000 \
      --workers 1 \
      --proxy-headers \
      --forwarded-allow-ips "${AURA_FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --timeout-keep-alive 65 \
      --no-server-header
    ;;

  worker)
    wait_for postgres "$postgres_probe"
    wait_for redis "$redis_probe"
    check_weights
    log "starting celery worker"
    # `app.worker`, NOT `...jobs.celery_app`. The latter builds the Celery app
    # but imports no task module, so the worker starts cleanly, reports itself
    # ready, consumes `aura-ingestion` -- and rejects every message with
    # `KeyError: 'aura.ingest_document'`. Uploads still return 201 with
    # "queued": true, and the document sits in PENDING forever. `app.worker`
    # imports `jobs.tasks` (registering the tasks) and installs the beat
    # schedule. Verified by a real upload against the container stack.
    #
    # Concurrency 1 for the same reason as above: each child that touches the
    # embedding model loads its own copy.
    # No `--queues`: `task_default_queue` already comes from
    # `settings.celery_task_queue`, and a flag here would be a second source
    # of truth that could drift from `AURA_CELERY_TASK_QUEUE`.
    exec python -m celery -A app.worker:celery_app \
      worker --loglevel=info --concurrency="${AURA_WORKER_CONCURRENCY:-1}" \
      --max-tasks-per-child=50
    ;;

  beat)
    wait_for redis "$redis_probe"
    log "starting celery beat"
    # Same module for the same reason: the schedule is installed by
    # `app.worker`, so beat started from `jobs.celery_app` would run with an
    # empty schedule -- no crawls, no retry dispatch, no corpus refresh, and
    # no error to say so.
    exec python -m celery -A app.worker:celery_app \
      beat --loglevel=info
    ;;

  migrate)
    wait_for postgres "$postgres_probe"
    run_migrations
    ;;

  fetch-model)
    # Deliberately a separate, explicit role. Downloading weights is a
    # several-gigabyte network operation and must be something an operator
    # chooses, never something a restart does.
    log "downloading embedding model into /models"
    # `--verify` loads the model afterwards and asserts its output dimension,
    # which is the difference between "the bytes arrived" and "the model
    # works". A truncated download that still imports would otherwise be
    # discovered by a user asking a question.
    HF_HUB_OFFLINE=0 python /srv/aura/scripts/download_model.py --verify
    log "download complete"
    ;;

  shell)
    exec python
    ;;

  *)
    die "unknown role '$ROLE' (expected: web, worker, beat, migrate, fetch-model, shell)"
    ;;
esac
