#!/usr/bin/env bash
# =============================================================================
# Nightly logical backup of the AUra database to S3.
#
# `pg_dump` from inside the running Postgres container, not a filesystem or
# EBS snapshot, because a logical dump restores into a different PostgreSQL
# minor version and a different instance type. An EBS snapshot is faster to
# take and is the right tool for a whole-instance rollback; both are used, for
# different failures. See docs/deployment.md §Backup.
#
# The dump never touches the instance disk unencrypted-at-rest for longer than
# the stream takes: it is piped straight to S3, where the bucket enforces
# SSE-KMS and blocks public access.
#
# Exit codes: 0 success, non-zero failure. The systemd unit's failure is what
# a CloudWatch alarm watches -- a backup that silently stops is the most
# common way a backup strategy fails.
# =============================================================================
set -Eeuo pipefail

REGION="${AWS_REGION:-ap-south-1}"
BUCKET="${AURA_BACKUP_BUCKET:?AURA_BACKUP_BUCKET is required}"
RETENTION_DAYS="${AURA_BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
KEY="postgres/aura-${STAMP}.sql.gz"

log() { printf '%s aura-backup %s\n' "$(date -u +%FT%TZ)" "$*"; }

cd /opt/aura

# `-T` because there is no TTY under systemd. Without it docker exec fails in
# a way that reads like a database error.
log "dumping to s3://${BUCKET}/${KEY}"
if ! docker compose -f docker-compose.prod.yml exec -T postgres \
      pg_dump --username aura --dbname aura --format plain --no-owner --no-privileges \
    | gzip -9 \
    | aws s3 cp - "s3://${BUCKET}/${KEY}" \
        --region "$REGION" \
        --expected-size 1073741824 \
        --only-show-errors; then
  log "FAILED"
  exit 1
fi

SIZE=$(aws s3api head-object --bucket "$BUCKET" --key "$KEY" --region "$REGION" \
        --query ContentLength --output text)

# A gzipped dump of an empty schema is still a few kilobytes, so a file under
# 1 KB means the dump produced nothing. Catching that here is the difference
# between noticing tonight and noticing during a restore.
if (( SIZE < 1024 )); then
  log "FAILED: backup is ${SIZE} bytes, which cannot be a real dump"
  exit 1
fi
log "uploaded ${SIZE} bytes"

# Retention is enforced by an S3 lifecycle rule as well; this is belt and
# braces, and it reports what it removed rather than deleting silently.
CUTOFF=$(date -u -d "${RETENTION_DAYS} days ago" +%Y-%m-%d)
aws s3api list-objects-v2 --bucket "$BUCKET" --prefix postgres/ --region "$REGION" \
    --query "Contents[?LastModified<'${CUTOFF}'].Key" --output text \
  | tr '\t' '\n' | grep -v '^$' | while read -r old; do
      log "expiring $old"
      aws s3 rm "s3://${BUCKET}/${old}" --region "$REGION" --only-show-errors
    done

# One metric, so "when did the last backup succeed" is answerable from an
# alarm rather than from reading logs.
aws cloudwatch put-metric-data --region "$REGION" \
  --namespace AUra --metric-name BackupSucceeded --value 1 --unit Count

log "done"
