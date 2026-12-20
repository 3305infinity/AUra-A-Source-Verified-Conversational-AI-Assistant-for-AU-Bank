#!/usr/bin/env bash
# =============================================================================
# AUra — start the whole local stack with one command.
#
#     ./scripts/dev_up.sh          start everything
#     ./scripts/dev_down.sh        stop everything this script started
#
# This is not a second deployment architecture. Infrastructure (PostgreSQL +
# pgvector, Redis) comes from the repository's existing `docker-compose.yml`
# with its existing named volumes, so data survives a restart. The API, the
# Celery worker and Vite run on the host, which is the choice the project
# already made: reloads are fast and the virtualenv stays inspectable.
#
# What this script adds over typing four commands by hand is the *order* and
# the *gates* between them — a migration run against a database that has not
# finished initdb fails in a way that reads like a code bug, and an API that
# starts before Redis reports its queue as broken. Each step here waits for
# the previous one to be genuinely ready and says plainly what to do when it
# is not.
#
# No cloud account, AWS credential or AI API key is required or used.
# =============================================================================

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

RUN_DIR="var/run"
LOG_DIR="var/log"
mkdir -p "$RUN_DIR" "$LOG_DIR"

API_PORT="${AURA_DEV_API_PORT:-8000}"
WEB_PORT="${AURA_DEV_WEB_PORT:-5173}"

# Windows has no fork(), so Celery's default prefork pool cannot start there.
case "${OSTYPE:-}" in
  msys* | cygwin* | win32) CELERY_POOL="solo" ;;
  *) CELERY_POOL="prefork" ;;
esac

# `.venv/Scripts` on Windows, `.venv/bin` elsewhere.
if [ -x ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
  VENV_BIN=".venv/Scripts"
elif [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
  VENV_BIN=".venv/bin"
else
  PY=""
fi

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
ok() { printf '    \033[32mok\033[0m  %s\n' "$*"; }
info() { printf '        %s\n' "$*"; }
die() {
  printf '\n\033[31mFAILED: %s\033[0m\n' "$1" >&2
  shift
  for line in "$@"; do printf '  %s\n' "$line" >&2; done
  exit 1
}

# --- 1. preflight ------------------------------------------------------------
# Everything that can be checked without starting anything is checked first, so
# a missing tool is reported in two seconds rather than after a database has
# been brought up and half-migrated.

say "Checking prerequisites"

command -v docker >/dev/null 2>&1 ||
  die "Docker is not installed or not on PATH." \
    "Install Docker Desktop, then re-run this script."

docker info >/dev/null 2>&1 ||
  die "Docker is installed but the daemon is not responding." \
    "Start Docker Desktop and wait for it to report 'running', then re-run."
ok "docker daemon responding"

docker compose version >/dev/null 2>&1 ||
  die "The 'docker compose' plugin is unavailable." \
    "This script needs Compose v2 ('docker compose', not 'docker-compose')."
ok "docker compose v2"

[ -n "$PY" ] ||
  die "No virtualenv found at .venv/." \
    "Create one and install the project:" \
    "    python3.11 -m venv .venv" \
    "    .venv/Scripts/pip install -e \".[dev]\"   # Windows" \
    "    .venv/bin/pip install -e \".[dev]\"       # macOS / Linux"

PY_VERSION="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
[ "$PY_VERSION" = "3.11" ] ||
  die "The virtualenv runs Python $PY_VERSION; this project targets 3.11." \
    "Several pinned dependencies have no wheel for other versions." \
    "Recreate .venv with Python 3.11."
ok "python $PY_VERSION in .venv"

"$PY" -c 'import app.main' >/dev/null 2>&1 ||
  die "The 'app' package is not importable from the virtualenv." \
    "Install the project in editable mode so apps/api lands on sys.path:" \
    "    $VENV_BIN/pip install -e \".[dev]\""
ok "backend dependencies importable"

command -v node >/dev/null 2>&1 ||
  die "Node.js is not installed or not on PATH." "Install Node 20 or newer."
ok "node $(node --version)"

[ -d "apps/web/node_modules" ] ||
  die "Frontend dependencies are not installed." \
    "Run:  (cd apps/web && npm install)"
ok "frontend dependencies installed"

if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp .env.example .env
    ok "created .env from .env.example"
    info "It contains placeholders only. No cloud account or API key is needed"
    info "for local use: the answer provider defaults to 'extractive'."
  else
    die "Neither .env nor .env.example exists." "Cannot determine configuration."
  fi
else
  ok ".env present"
fi

# --- 2. infrastructure -------------------------------------------------------

say "Starting PostgreSQL and Redis (docker compose)"
docker compose up -d postgres redis >/dev/null
ok "containers requested"

# Compose reports a container 'running' well before PostgreSQL finishes initdb.
# The healthcheck in docker-compose.yml runs a real query, so waiting on health
# — not on 'running' — is what makes the migration step below reliable.
wait_healthy() {
  local name="$1" deadline=$((SECONDS + 120)) state
  while [ "$SECONDS" -lt "$deadline" ]; do
    state="$(docker inspect -f '{{.State.Health.Status}}' "$name" 2>/dev/null || echo missing)"
    case "$state" in
      healthy) ok "$name healthy"; return 0 ;;
      unhealthy)
        die "$name reported unhealthy." \
          "Inspect it with:  docker logs $name" ;;
    esac
    sleep 2
  done
  die "$name did not become healthy within 120s." \
    "Inspect it with:  docker logs $name"
}

wait_healthy aura-postgres
wait_healthy aura-redis

# --- 3. migrations -----------------------------------------------------------
# alembic.ini deliberately has an empty sqlalchemy.url; the URL comes from
# AURA_DATABASE_URL so no credential is ever written into a tracked file.

say "Applying database migrations"
if ! "$VENV_BIN/alembic" upgrade head >"$LOG_DIR/alembic.log" 2>&1; then
  tail -20 "$LOG_DIR/alembic.log" >&2
  die "Migrations failed. Full log: $LOG_DIR/alembic.log" \
    "Check AURA_DATABASE_URL in .env points at localhost:5433."
fi
ok "aura database at head"

# The test database is migrated too: it is cheap, and a developer who runs
# pytest next should not hit a schema error that this script could have
# prevented.
if ! AURA_MIGRATION_TARGET=test "$VENV_BIN/alembic" upgrade head \
  >"$LOG_DIR/alembic-test.log" 2>&1; then
  info "warning: aura_test migration failed (see $LOG_DIR/alembic-test.log)"
  info "         the app will still run; 'pytest -m db' may not"
else
  ok "aura_test database at head"
fi

# --- 4. application processes ------------------------------------------------

# Which OS process is listening on a port, if any.
#
# Under Git Bash `$!` is an MSYS process id that bears no relation to the
# Windows pid that actually owns the socket, so the port is the only identifier
# both sides agree on. dev_down.sh uses the same lookup to stop these services.
listening_pid() {
  local port="$1"
  if command -v netstat >/dev/null 2>&1 && [ "${OS:-}" = "Windows_NT" ]; then
    netstat -ano 2>/dev/null |
      awk -v p=":$port" '$1=="TCP" && $2 ~ p"$" && $4=="LISTENING" {print $5; exit}'
  elif command -v lsof >/dev/null 2>&1; then
    lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null | head -1
  fi
}

start_bg() {
  # start_bg <name> <port|-> <logfile> <command...>
  local name="$1" port="$2" log="$3" bound
  shift 3
  if [ -f "$RUN_DIR/$name.pid" ] &&
    kill -0 "$(cat "$RUN_DIR/$name.pid")" 2>/dev/null; then
    ok "$name already running (pid $(cat "$RUN_DIR/$name.pid"))"
    return 0
  fi
  # Refuse to launch onto an occupied port rather than discovering it later.
  # Waiting on "does the port answer?" cannot tell a server this script just
  # started from one an earlier run left behind: both answer. That ambiguity
  # is how a previous version of this script announced "frontend serving on
  # port 5173" while its own Vite had already died with "Port 5173 is already
  # in use", leaving a stale build serving the demo.
  if [ "$port" != "-" ]; then
    bound="$(listening_pid "$port")"
    if [ -n "$bound" ]; then
      die "Port $port is already in use (pid $bound), so $name cannot start." \
        "If this is a leftover from an earlier run, clear it with:" \
        "    ./scripts/dev_down.sh" \
        "If it belongs to another application, choose a different port:" \
        "    AURA_DEV_API_PORT=8001 AURA_DEV_WEB_PORT=5174 ./scripts/dev_up.sh"
    fi
  fi
  "$@" >"$log" 2>&1 &
  echo $! >"$RUN_DIR/$name.pid"
  # Recorded so dev_down.sh knows which ports belong to this script and can
  # stop the real OS process behind them. A bare `&&` here would abort the
  # whole script under `set -e` whenever the port is "-".
  if [ "$port" != "-" ]; then
    echo "$port" >"$RUN_DIR/$name.port"
  fi
  ok "$name started (pid $!), logging to $log"
}

say "Starting the API"
start_bg api "$API_PORT" "$LOG_DIR/api.log" \
  "$PY" -m uvicorn app.main:app --app-dir apps/api --port "$API_PORT"

# Readiness, not liveness: /health/ready reports the database, pgvector, the
# migration revision, Redis and the embedding model. Waiting on it means the
# first request a user makes is not the one that discovers a broken dependency.
say "Waiting for the API to report ready"
deadline=$((SECONDS + 300))
until curl -fsS --max-time 5 "http://127.0.0.1:$API_PORT/health/ready" 2>/dev/null |
  grep -q '"status":[ ]*"ready"'; do
  if ! kill -0 "$(cat "$RUN_DIR/api.pid")" 2>/dev/null; then
    tail -25 "$LOG_DIR/api.log" >&2
    die "The API exited during startup. Full log: $LOG_DIR/api.log"
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    tail -25 "$LOG_DIR/api.log" >&2
    die "The API did not report ready within 300s." \
      "The first start loads the BGE-M3 embedding model, which is slow on CPU." \
      "Check $LOG_DIR/api.log, then re-run."
  fi
  sleep 3
done
ok "API ready on http://127.0.0.1:$API_PORT"

say "Starting the ingestion worker"
start_bg worker - "$LOG_DIR/worker.log" \
  "$VENV_BIN/celery" -A app.worker.celery_app worker \
  --loglevel=info -Q aura-ingestion --pool="$CELERY_POOL"
info "pool=$CELERY_POOL"

# Beat is what makes the 24-hour refresh guarantee real. Without it the
# schedule exists in Python and never fires, so a reviewer running locally
# would see a scheduler that is defined but has never ticked. The production
# compose file has always run this as its own service; dev did not, which
# meant the one environment a reviewer actually starts was the one where the
# guarantee could not be demonstrated.
#
# `--schedule` keeps beat's state file under var/ with the other run state, so
# `dev_down.sh` and a wiped var/ leave no stale schedule behind.
say "Starting the refresh scheduler (celery beat)"
start_bg beat - "$LOG_DIR/beat.log" \
  "$VENV_BIN/celery" -A app.worker.celery_app beat \
  --loglevel=info --schedule "$RUN_DIR/celerybeat-schedule"
info "refresh interval=${AURA_CRAWL_DEFAULT_FREQUENCY_HOURS:-24}h"

say "Starting the frontend"
start_bg web "$WEB_PORT" "$LOG_DIR/web.log" npm --prefix apps/web run dev

# Vite binds IPv6 only on some Windows setups, so both stacks are probed. The
# process is checked for liveness first: the port alone cannot distinguish a
# healthy start from a crash, and reporting a frontend that is not there sends
# a demo into a stale build.
web_pid="$(cat "$RUN_DIR/web.pid")"
deadline=$((SECONDS + 90))
until curl -fsS --max-time 3 "http://127.0.0.1:$WEB_PORT/" >/dev/null 2>&1 ||
  curl -fsS --max-time 3 "http://[::1]:$WEB_PORT/" >/dev/null 2>&1; do
  if ! kill -0 "$web_pid" 2>/dev/null; then
    tail -20 "$LOG_DIR/web.log" >&2
    die "Vite exited during startup. Full log: $LOG_DIR/web.log"
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    tail -20 "$LOG_DIR/web.log" >&2
    die "Vite did not start within 90s. Full log: $LOG_DIR/web.log"
  fi
  sleep 2
done
ok "frontend serving on port $WEB_PORT"

# --- 5. summary --------------------------------------------------------------

cat <<EOF

$(printf '\033[1mAUra is running.\033[0m')

  Frontend     http://localhost:$WEB_PORT
  API docs     http://127.0.0.1:$API_PORT/docs
  Readiness    http://127.0.0.1:$API_PORT/health/ready

  Answer provider   extractive (local; no cloud account or API key in use)
  Corpus mode       ${AURA_CORPUS_MODE:-development (default outside production)}
  Logs              $LOG_DIR/{api,worker,beat,web}.log
  Stop everything   ./scripts/dev_down.sh

Note: Vite may bind IPv6 only. If http://localhost:$WEB_PORT does not load,
try http://[::1]:$WEB_PORT.

EOF
