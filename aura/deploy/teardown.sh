#!/usr/bin/env bash
# =============================================================================
# Remove every AWS resource this project created, in dependency order.
#
#   deploy/teardown.sh                      # DRY RUN. Lists what it would delete.
#   deploy/teardown.sh --confirm            # deletes, after you type the account id
#   deploy/teardown.sh --confirm --include-backups   # also destroys the S3 backups
#
# docs/deployment.md has described this script since before it existed. That
# was the worst possible state for a cost-control mechanism: the document that
# tells you how to stop spending money pointed at a file that was not there.
#
# HONESTY NOTE: at the time of writing this script has never been run against a
# real AWS account, because no AWS resource has ever been created. Its dry run
# has been exercised; its destructive path has not. Read the dry-run output
# before trusting it, and check the console afterwards. A teardown script you
# believed and did not verify is how a forgotten Elastic IP bills for a month.
#
# Design rules:
#   * Dry run is the default. Deleting requires --confirm AND typing the
#     account id, so a tab-completed command cannot destroy an account.
#   * The profile is explicit and never defaulted. Tearing down the wrong
#     account because the default profile was something else is unrecoverable.
#   * S3 backups survive unless you ask for them separately. They are the one
#     thing that still has value after everything else is gone.
#   * Every resource is found by tag (Project=aura), not by a hardcoded id.
# =============================================================================
set -Eeuo pipefail

REGION="${AWS_REGION:-ap-south-1}"
PROFILE="${AWS_PROFILE:-}"
TAG_KEY="${AURA_TAG_KEY:-Project}"
TAG_VALUE="${AURA_TAG_VALUE:-aura}"
SSM_PREFIX="${SSM_PREFIX:-/aura/prod}"
CONFIRM=0
INCLUDE_BACKUPS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --confirm) CONFIRM=1; shift ;;
    --include-backups) INCLUDE_BACKUPS=1; shift ;;
    --profile) PROFILE="${2:?--profile needs a name}"; shift 2 ;;
    --region) REGION="${2:?--region needs a name}"; shift 2 ;;
    -h|--help) sed -n '2,28p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 1 ;;
  esac
done

[[ -n "$PROFILE" ]] || {
  echo "FATAL: no profile. Pass --profile <name> or set AWS_PROFILE." >&2
  echo "This script never falls back to the default profile: the default is" >&2
  echo "whatever was configured last, and that is not a safe thing to delete." >&2
  exit 1
}

aws_() { aws --profile "$PROFILE" --region "$REGION" "$@"; }

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
item() { printf '    %s\n' "$*"; }
# In a dry run, print the command instead of running it. `aws_` is expanded
# back to the real command line so the dry run shows something you could
# paste, rather than the name of a shell function.
run()  {
  if (( CONFIRM )); then
    "$@"
  else
    local shown=("$@")
    if [[ "${shown[0]}" == "aws_" ]]; then
      shown=(aws --profile "$PROFILE" --region "$REGION" "${shown[@]:1}")
    fi
    printf '    WOULD RUN: %s\n' "${shown[*]}"
  fi
}

# --- who are we about to empty? ----------------------------------------------
IDENT=$(aws_ sts get-caller-identity --output json)
ACCOUNT=$(echo "$IDENT" | jq -r .Account)
ARN=$(echo "$IDENT" | jq -r .Arn)

say "target"
item "profile : $PROFILE"
item "region  : $REGION"
item "account : $ACCOUNT"
item "identity: $ARN"
item "tag     : ${TAG_KEY}=${TAG_VALUE}"

if (( CONFIRM )); then
  echo
  echo "This will DELETE the resources listed below, permanently."
  (( INCLUDE_BACKUPS )) && echo "It will ALSO destroy the S3 backup bucket and every dump in it."
  printf 'Type the account id (%s) to proceed: ' "$ACCOUNT"
  read -r TYPED
  [[ "$TYPED" == "$ACCOUNT" ]] || { echo "did not match; nothing was deleted"; exit 1; }
else
  echo
  echo "DRY RUN. Nothing will be deleted. Re-run with --confirm to act."
fi

FILTER="Name=tag:${TAG_KEY},Values=${TAG_VALUE}"

# --- 1. CloudFront ------------------------------------------------------------
# First, because it holds the origin. Deleting the instance underneath a live
# distribution leaves a public URL serving errors.
say "1. CloudFront distributions"
DISTS=$(aws --profile "$PROFILE" cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='${TAG_VALUE}'].Id" --output text 2>/dev/null || true)
if [[ -z "${DISTS// /}" || "$DISTS" == "None" ]]; then
  item "none found (matched on Comment=='${TAG_VALUE}')"
else
  for D in $DISTS; do
    item "distribution $D"
    if (( CONFIRM )); then
      # Disable, wait for the change to propagate, then delete. A distribution
      # cannot be deleted while enabled, and the wait is genuinely minutes.
      CFG=$(aws --profile "$PROFILE" cloudfront get-distribution-config --id "$D")
      ETAG=$(echo "$CFG" | jq -r .ETag)
      echo "$CFG" | jq '.DistributionConfig | .Enabled = false' > "/tmp/aura-cf-${D}.json"
      aws --profile "$PROFILE" cloudfront update-distribution \
        --id "$D" --if-match "$ETAG" \
        --distribution-config "file:///tmp/aura-cf-${D}.json" >/dev/null
      item "disabled; waiting for deployment (this takes several minutes)"
      aws --profile "$PROFILE" cloudfront wait distribution-deployed --id "$D"
      ETAG=$(aws --profile "$PROFILE" cloudfront get-distribution-config --id "$D" | jq -r .ETag)
      aws --profile "$PROFILE" cloudfront delete-distribution --id "$D" --if-match "$ETAG"
      rm -f "/tmp/aura-cf-${D}.json"
      item "deleted"
    else
      item "WOULD disable, wait for deployment, then delete"
    fi
  done
fi

# --- 2. EC2 instances ---------------------------------------------------------
say "2. EC2 instances"
INSTANCES=$(aws_ ec2 describe-instances \
  --filters "$FILTER" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId' --output text)
if [[ -z "${INSTANCES// /}" ]]; then
  item "none found"
else
  for I in $INSTANCES; do item "instance $I"; done
  run aws_ ec2 terminate-instances --instance-ids $INSTANCES
  if (( CONFIRM )); then
    item "waiting for termination"
    aws_ ec2 wait instance-terminated --instance-ids $INSTANCES
  fi
fi

# --- 3. Elastic IPs -----------------------------------------------------------
# The classic surprise: free while attached to a running instance, billed when
# it is not. Released after the instance, because releasing it first would
# detach it from something still serving.
say "3. Elastic IPs"
ALLOCS=$(aws_ ec2 describe-addresses --filters "$FILTER" \
  --query 'Addresses[].AllocationId' --output text)
if [[ -z "${ALLOCS// /}" ]]; then
  item "none found"
else
  for A in $ALLOCS; do
    item "allocation $A"
    run aws_ ec2 release-address --allocation-id "$A"
  done
fi

# --- 4. EBS volumes and snapshots ---------------------------------------------
# The instance's root volume usually goes with it (DeleteOnTermination). Any
# volume still here is one that did not, and it bills at the gp3 rate forever.
say "4. EBS volumes (available, i.e. orphaned)"
VOLS=$(aws_ ec2 describe-volumes --filters "$FILTER" "Name=status,Values=available" \
  --query 'Volumes[].VolumeId' --output text)
if [[ -z "${VOLS// /}" ]]; then
  item "none found"
else
  for V in $VOLS; do item "volume $V"; run aws_ ec2 delete-volume --volume-id "$V"; done
fi

say "5. EBS snapshots"
SNAPS=$(aws_ ec2 describe-snapshots --owner-ids self --filters "$FILTER" \
  --query 'Snapshots[].SnapshotId' --output text)
if [[ -z "${SNAPS// /}" ]]; then
  item "none found"
else
  for S in $SNAPS; do item "snapshot $S"; run aws_ ec2 delete-snapshot --snapshot-id "$S"; done
fi

# --- 6. ECR -------------------------------------------------------------------
say "6. ECR repositories"
REPOS=$(aws_ ecr describe-repositories --query 'repositories[].repositoryName' --output text 2>/dev/null || true)
FOUND=0
for R in $REPOS; do
  [[ "$R" == aura* ]] || continue
  FOUND=1
  item "repository $R (and every image in it)"
  run aws_ ecr delete-repository --repository-name "$R" --force
done
(( FOUND )) || item "none found"

# --- 7. CloudWatch ------------------------------------------------------------
say "7. CloudWatch log groups"
GROUPS=$(aws_ logs describe-log-groups --log-group-name-prefix /aura \
  --query 'logGroups[].logGroupName' --output text 2>/dev/null || true)
if [[ -z "${GROUPS// /}" ]]; then
  item "none found"
else
  for G in $GROUPS; do item "log group $G"; run aws_ logs delete-log-group --log-group-name "$G"; done
fi

say "8. CloudWatch alarms"
ALARMS=$(aws_ cloudwatch describe-alarms --alarm-name-prefix aura \
  --query 'MetricAlarms[].AlarmName' --output text 2>/dev/null || true)
if [[ -z "${ALARMS// /}" ]]; then
  item "none found"
else
  for A in $ALARMS; do item "alarm $A"; done
  run aws_ cloudwatch delete-alarms --alarm-names $ALARMS
fi

# --- 9. SSM parameters --------------------------------------------------------
# Last of the cheap things, because they are the configuration: while they
# exist, a replacement instance can be rebuilt. Deleting them is what makes
# the teardown final.
say "9. SSM parameters under ${SSM_PREFIX}"
PARAMS=$(aws_ ssm get-parameters-by-path --path "$SSM_PREFIX" --recursive \
  --query 'Parameters[].Name' --output text 2>/dev/null || true)
if [[ -z "${PARAMS// /}" ]]; then
  item "none found"
else
  # Names only. These are SecureStrings and the values are never fetched here.
  for P in $PARAMS; do item "parameter $P"; done
  # delete-parameters takes at most 10 names per call.
  echo "$PARAMS" | tr '\t' '\n' | xargs -n 10 2>/dev/null | while read -r BATCH; do
    run aws_ ssm delete-parameters --names $BATCH
  done
fi

# --- 10. IAM ------------------------------------------------------------------
say "10. IAM instance profile and role"
ROLE="${AURA_IAM_ROLE:-aura-instance-role}"
PROFILE_NAME="${AURA_IAM_PROFILE:-aura-instance-profile}"
if aws --profile "$PROFILE" iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  item "role $ROLE"
  for P in $(aws --profile "$PROFILE" iam list-attached-role-policies --role-name "$ROLE" \
               --query 'AttachedPolicies[].PolicyArn' --output text); do
    item "detach $P"
    run aws --profile "$PROFILE" iam detach-role-policy --role-name "$ROLE" --policy-arn "$P"
  done
  for P in $(aws --profile "$PROFILE" iam list-role-policies --role-name "$ROLE" \
               --query 'PolicyNames[]' --output text); do
    item "delete inline policy $P"
    run aws --profile "$PROFILE" iam delete-role-policy --role-name "$ROLE" --policy-name "$P"
  done
  if aws --profile "$PROFILE" iam get-instance-profile --instance-profile-name "$PROFILE_NAME" >/dev/null 2>&1; then
    item "instance profile $PROFILE_NAME"
    run aws --profile "$PROFILE" iam remove-role-from-instance-profile \
      --instance-profile-name "$PROFILE_NAME" --role-name "$ROLE"
    run aws --profile "$PROFILE" iam delete-instance-profile --instance-profile-name "$PROFILE_NAME"
  fi
  run aws --profile "$PROFILE" iam delete-role --role-name "$ROLE"
else
  item "role $ROLE not found"
fi

# --- 11. S3 backups -----------------------------------------------------------
say "11. S3 backup bucket"
BUCKET="${AURA_BACKUP_BUCKET:-}"
if [[ -z "$BUCKET" ]]; then
  item "AURA_BACKUP_BUCKET is not set; skipping (nothing was deleted here)"
elif (( INCLUDE_BACKUPS == 0 )); then
  item "bucket $BUCKET KEPT."
  item "This is the only thing left that still has value. Copy the newest dump"
  item "somewhere else, then re-run with --include-backups to remove it."
  item "  aws --profile $PROFILE s3 ls s3://${BUCKET}/postgres/"
else
  item "bucket $BUCKET and EVERY dump in it"
  run aws_ s3 rb "s3://${BUCKET}" --force
fi

# --- what this script does not do ---------------------------------------------
say "not covered by this script"
item "The VPC, subnet, route table, internet gateway and security group."
item "If the deployment used the default VPC -- which is the plan -- there is"
item "nothing to delete and nothing to pay for. If a VPC was created for this,"
item "delete it by hand after confirming no other resource is in it."
item ""
item "Verify with Cost Explorer tomorrow, not with this script's exit code."
item "Charges already accrued still appear, and anything this missed appears"
item "as a line that does not go to zero."

if (( CONFIRM )); then
  say "teardown complete"
else
  say "dry run complete -- nothing was deleted"
fi
