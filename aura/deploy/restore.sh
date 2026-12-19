#!/usr/bin/env bash
# =============================================================================
# Restore an AUra logical backup.
#
#   deploy/restore.sh --from s3://bucket/postgres/aura-20261219T193000Z.sql.gz
#   deploy/restore.sh --from ./aura-20261219T193000Z.sql.gz --into aura_scratch
#   deploy/restore.sh --list
#
# docs/deployment.md quoted an RTO of 45 minutes with a database restore and
# recorded it as "not yet measured". It could not have been measured: until
# this file existed there was no restore procedure, only a backup one. A backup
# that has never been restored is a backup you are guessing about.
#
# Two rules this script enforces rather than documents:
#
#   1. It restores into a SCRATCH database by default, never over `aura`.
#      Overwriting the live database is possible, but it needs
#      --into aura --i-understand-this-destroys-the-live-database, typed out.
#      The usual reason to restore is to check that you can, and that must not
#      be one slip away from destroying the thing you were protecting.
#   2. It verifies the restored result -- row counts from the tables that
#      matter -- and fails if the database came back empty. "pg_restore exited
#      0" and "the data is there" are different claims.
#
# It times itself, so the RTO figure in docs/deployment.md can stop being a
# target and become a measurement.
# =============================================================================
set -Eeuo pipefail

COMPOSE_FILE="${AURA_COMPOSE_FILE:-/opt/aura/docker-compose.prod.yml}"
ENV_FILE="${AURA_ENV_FILE:-/etc/aura/.env}"
REGION="${AWS_REGION:-ap-south-1}"
SOURCE=""
TARGET_DB="aura_scratch"
FORCE_LIVE=0
DO_LIST=0

log() { printf '%s aura-restore %s\n' "$(date -u +%FT%TZ)" "$*"; }
die() { printf '%s aura-restore FATAL %s\n' "$(date -u +%FT%TZ)" "$*" >&2; exit 1; }

# `docker` needs root on the instance (ec2-user is deliberately not in the
# docker group); on a workstation it usually does not. Decide by asking the
# daemon rather than by inspecting /var/run/docker.sock: the first version of
# this check tested the socket and then `command -v sudo`, which on Windows
# found the Windows 11 `sudo.exe` -- present, disabled by default, and it
# swallowed every subsequent command's output.
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  if command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
    DOCKER="sudo docker"
  else
    die "cannot reach the docker daemon, with or without sudo"
  fi
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from) SOURCE="${2:?--from needs a path or s3:// URL}"; shift 2 ;;
    --into) TARGET_DB="${2:?--into needs a database name}"; shift 2 ;;
    --list) DO_LIST=1; shift ;;
    --i-understand-this-destroys-the-live-database) FORCE_LIVE=1; shift ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

compose() { $DOCKER compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"; }

# --- --list -------------------------------------------------------------------
if (( DO_LIST )); then
  BUCKET="${AURA_BACKUP_BUCKET:?AURA_BACKUP_BUCKET is required to list backups}"
  log "backups in s3://${BUCKET}/postgres/"
  aws s3api list-objects-v2 --bucket "$BUCKET" --prefix postgres/ --region "$REGION" \
    --query 'sort_by(Contents,&LastModified)[].[LastModified,Size,Key]' --output text
  exit 0
fi

[[ -n "$SOURCE" ]] || die "nothing to restore: pass --from <path|s3://...> (or --list)"

# --- guard rails --------------------------------------------------------------
if [[ "$TARGET_DB" == "aura" ]]; then
  if (( FORCE_LIVE == 0 )); then
    die "refusing to restore over the live database 'aura'.
  Restore into a scratch database first and compare:
      deploy/restore.sh --from '$SOURCE'
  If you genuinely mean to replace live data, re-run with:
      --into aura --i-understand-this-destroys-the-live-database"
  fi
  log "WARNING: restoring over the LIVE database in 10 seconds. Ctrl-C now."
  sleep 10
fi

[[ "$TARGET_DB" =~ ^[a-z_][a-z0-9_]*$ ]] \
  || die "database name '$TARGET_DB' is not a plain identifier"

compose ps --status running --services 2>/dev/null | grep -qx postgres \
  || die "the postgres service is not running under $COMPOSE_FILE"

START=$(date +%s)

# --- fetch --------------------------------------------------------------------
# Streamed, never landed on the instance disk: the dump is the whole database
# in plaintext and the instance volume is the one place it is least protected.
case "$SOURCE" in
  s3://*) log "streaming from $SOURCE"; FETCH=(aws s3 cp "$SOURCE" - --region "$REGION" --only-show-errors) ;;
  *)      [[ -r "$SOURCE" ]] || die "cannot read $SOURCE"
          log "reading from $SOURCE"; FETCH=(cat "$SOURCE") ;;
esac

# --- recreate the target ------------------------------------------------------
log "recreating database '$TARGET_DB'"
# PERFORM inside DO, not a bare SELECT: psql prints a result table for the
# latter, and a restore that opens with a column of backend pids reads like
# something went wrong.
compose exec -T postgres psql --username aura --dbname postgres -v ON_ERROR_STOP=1 -q <<SQL
DO \$\$ BEGIN
  PERFORM pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE datname = '${TARGET_DB}' AND pid <> pg_backend_pid();
END \$\$;
DROP DATABASE IF EXISTS ${TARGET_DB};
CREATE DATABASE ${TARGET_DB} OWNER aura ENCODING 'UTF8' TEMPLATE template0;
SQL

# pgvector is created by the dump only if the dump carried it. Creating it
# first is harmless and makes a dump taken without extensions restorable.
compose exec -T postgres psql --username aura --dbname "$TARGET_DB" -v ON_ERROR_STOP=1 -q \
  -c 'CREATE EXTENSION IF NOT EXISTS vector;'

# --- restore ------------------------------------------------------------------
# ON_ERROR_STOP=1 so a half-applied restore is a failure rather than a
# database that is silently missing a table.
log "restoring into '$TARGET_DB'"
# `-o /dev/null` discards the dump's own query output (pg_dump opens with a
# `set_config` SELECT). Errors go to stderr and are unaffected.
if ! "${FETCH[@]}" | gunzip \
     | compose exec -T postgres psql --username aura --dbname "$TARGET_DB" \
         -v ON_ERROR_STOP=1 -q -o /dev/null; then
  die "restore failed; '$TARGET_DB' is left in place for inspection"
fi

# --- verify -------------------------------------------------------------------
# A restore that exits 0 against an empty dump is the failure this catches.
log "verifying"
TABLES=$(compose exec -T postgres psql --username aura --dbname "$TARGET_DB" -tAc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';" | tr -d '\r')
(( TABLES > 0 )) || die "restored database has no tables in public; the dump was empty"

log "tables in public: ${TABLES}"
compose exec -T postgres psql --username aura --dbname "$TARGET_DB" -tA -F' ' -c "
  SELECT relname, n_live_tup FROM pg_stat_user_tables ORDER BY relname;" \
  | tr -d '\r' | sed 's/^/  /'

# Exact counts, not the planner's estimates, for the one invariant that makes
# the difference between a restored database and a restored *assistant*:
# retrieval needs chunks AND their vectors. A dump that brought the documents
# back but lost `embeddings` restores cleanly, reports plenty of rows, and
# answers nothing -- which is the failure this check exists to catch. The
# table is `conversation_messages`, not `messages`; an earlier version of this
# check named tables that do not exist, and a name that does not exist simply
# produces no row rather than an error.
read -r N_DOCS N_CHUNKS N_EMB <<<"$(compose exec -T postgres psql --username aura \
  --dbname "$TARGET_DB" -tA -F' ' -c \
  'SELECT (SELECT count(*) FROM documents),
          (SELECT count(*) FROM chunks),
          (SELECT count(*) FROM embeddings);' | tr -d '\r')"
log "exact counts: documents=${N_DOCS} chunks=${N_CHUNKS} embeddings=${N_EMB}"
if (( N_DOCS > 0 )) && { (( N_CHUNKS == 0 )) || (( N_EMB == 0 )); }; then
  die "the restore has ${N_DOCS} documents but ${N_CHUNKS} chunks and ${N_EMB} embeddings.
  Retrieval would return nothing. This dump is not usable as a recovery point."
fi

# The schema version matters as much as the rows: restoring last week's dump
# into this week's code is only safe if alembic agrees about where it is.
VERSION=$(compose exec -T postgres psql --username aura --dbname "$TARGET_DB" -tAc \
  "SELECT version_num FROM alembic_version;" 2>/dev/null | tr -d '\r' || true)
if [[ -n "$VERSION" ]]; then
  log "alembic revision in the restored database: ${VERSION}"
  log "compare with: docker compose exec -T api alembic current"
else
  log "WARNING: no alembic_version row. This dump cannot be matched to a code revision."
fi

ELAPSED=$(( $(date +%s) - START ))
log "restored in ${ELAPSED}s into '${TARGET_DB}'"
if [[ "$TARGET_DB" != "aura" ]]; then
  log "the live database was not touched. Drop the scratch copy when finished:"
  log "  docker compose exec -T postgres psql -U aura -d postgres -c 'DROP DATABASE ${TARGET_DB};'"
fi
