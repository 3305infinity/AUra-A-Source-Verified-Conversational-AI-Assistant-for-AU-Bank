#!/usr/bin/env bash
# =============================================================================
# EC2 user-data. Runs once, as root, on first boot.
#
# What it does NOT do, on purpose:
#
#   * It does not clone the repository. There is no deploy key on the instance
#     and there does not need to be: `deploy/release.sh` pushes a built image
#     to ECR from a workstation that already has credentials. An instance that
#     can read source is an instance whose compromise reads source.
#   * It does not contain a single secret. Everything sensitive is read from
#     SSM Parameter Store using the instance profile, at boot, into a file
#     owned by root with mode 0600.
#   * It does not download model weights. That is a deliberate operator step
#     (`docker compose run --rm fetch-model`), because a 2.2 GB download
#     inside a boot loop is an outage that reads as a slow start.
#
# Idempotent: safe to re-run by hand after an AMI change.
# =============================================================================
set -Eeuo pipefail

REGION="${AWS_REGION:-ap-south-1}"
SSM_PREFIX="${SSM_PREFIX:-/aura/prod}"
LOG=/var/log/aura-bootstrap.log

exec > >(tee -a "$LOG") 2>&1
echo "=== aura bootstrap $(date -u +%FT%TZ) ==="

# --- packages ---------------------------------------------------------------
dnf -y update
dnf -y install docker amazon-cloudwatch-agent awscli jq

# IMDSv2 only. The instance metadata service is how the instance proves who it
# is; v1 is reachable by any SSRF in any process on the box.
TOKEN=$(curl -sX PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
INSTANCE_ID=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" \
  http://169.254.169.254/latest/meta-data/instance-id)
echo "instance: $INSTANCE_ID"

# --- docker -----------------------------------------------------------------
systemctl enable --now docker

mkdir -p /usr/local/lib/docker/cli-plugins
COMPOSE_VERSION=v2.32.1
curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose \
  "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-$(uname -m)"
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
docker compose version

# --- swap -------------------------------------------------------------------
# The embedding model is ~3 GB resident. On a 4 GB instance that leaves very
# little headroom, and the failure mode without swap is the OOM killer picking
# whichever container it likes -- usually Postgres. Swap turns a hard kill into
# slow requests, which is recoverable.
if [[ ! -f /swapfile ]]; then
  dd if=/dev/zero of=/swapfile bs=1M count=4096 status=none
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
  # Prefer reclaiming page cache over swapping out a live model.
  sysctl -w vm.swappiness=10
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-aura.conf
fi

# --- configuration from SSM --------------------------------------------------
install -d -m 0700 /etc/aura

render_env() {
  local out=/etc/aura/.env.new
  : > "$out"
  chmod 0600 "$out"

  # One call, decrypted, paginated. Each parameter's basename becomes the
  # variable name, so adding a secret is adding a parameter.
  aws ssm get-parameters-by-path \
      --region "$REGION" \
      --path "$SSM_PREFIX" \
      --with-decryption \
      --recursive \
      --query 'Parameters[].{n:Name,v:Value}' \
      --output json \
    | jq -r '.[] | "\(.n | split("/") | last)=\(.v)"' >> "$out"

  if [[ ! -s "$out" ]]; then
    echo "FATAL: no parameters under $SSM_PREFIX. Refusing to start with an"
    echo "empty configuration: the application would come up with the widget"
    echo "boundary disabled and no database password, which looks like a"
    echo "working deployment until someone tries to use it."
    exit 1
  fi

  echo "AWS_REGION=$REGION" >> "$out"

  # Named checks, not just a non-empty file. Each of these has a failure mode
  # that looks like a working deployment:
  #   POSTGRES_PASSWORD      -- compose refuses to start, which is at least loud
  #   AURA_EDGE_SECRET       -- the proxy would come up accepting the internet
  #   AURA_WIDGET_SESSION_SECRET -- every widget route quietly returns 404
  #   AURA_BACKUP_BUCKET     -- the nightly timer fails from the first night
  local missing=()
  local required=(
    POSTGRES_PASSWORD
    AURA_EDGE_SECRET
    AURA_WIDGET_SESSION_SECRET
    AURA_BACKUP_BUCKET
  )
  local name
  for name in "${required[@]}"; do
    grep -q "^${name}=." "$out" || missing+=("$name")
  done
  if (( ${#missing[@]} > 0 )); then
    echo "FATAL: missing or empty under ${SSM_PREFIX}: ${missing[*]}"
    echo "Put each one there as a SecureString and re-run this script."
    echo "(Names only are printed. Values are never logged.)"
    exit 1
  fi

  mv "$out" /etc/aura/.env
  chown root:root /etc/aura/.env
  chmod 0600 /etc/aura/.env
  echo "wrote /etc/aura/.env ($(wc -l < /etc/aura/.env) values, contents not logged)"
}
render_env

# --- CloudWatch agent --------------------------------------------------------
# Metrics the instance can report about itself that CloudWatch cannot see from
# outside: memory and disk. CPU, network and status checks arrive free.
cat > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json <<'JSON'
{
  "agent": { "metrics_collection_interval": 60, "omit_hostname": true },
  "metrics": {
    "namespace": "AUra",
    "append_dimensions": { "InstanceId": "${aws:InstanceId}" },
    "metrics_collected": {
      "mem": { "measurement": [{"name": "mem_used_percent", "rename": "MemoryUsedPercent"}] },
      "swap": { "measurement": [{"name": "swap_used_percent", "rename": "SwapUsedPercent"}] },
      "disk": {
        "resources": ["/"],
        "measurement": [{"name": "used_percent", "rename": "DiskUsedPercent"}]
      }
    }
  }
}
JSON
/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl \
  -a fetch-config -m ec2 -s \
  -c file:/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json

# --- the application ---------------------------------------------------------
install -d -m 0755 /opt/aura
# release.sh scp's the compose file, nginx.conf.template, the backup and
# restore scripts, and the built web assets here.
if [[ -f /opt/aura/docker-compose.prod.yml ]]; then
  cd /opt/aura
  aws ecr get-login-password --region "$REGION" \
    | docker login --username AWS --password-stdin \
        "$(aws sts get-caller-identity --query Account --output text).dkr.ecr.${REGION}.amazonaws.com"
  docker compose -f docker-compose.prod.yml --env-file /etc/aura/.env pull || true
  docker compose -f docker-compose.prod.yml --env-file /etc/aura/.env up -d
else
  echo "no compose file yet; run deploy/release.sh from a workstation"
fi

# --- backups -----------------------------------------------------------------
install -m 0755 /opt/aura/backup.sh /usr/local/bin/aura-backup.sh 2>/dev/null || true
# Restore is never scheduled -- it is run by hand, into a scratch database.
# It is installed next to the backup script so that the thing you need during
# an incident is already on the box and not in someone's shell history.
install -m 0755 /opt/aura/restore.sh /usr/local/bin/aura-restore.sh 2>/dev/null || true
cat > /etc/systemd/system/aura-backup.service <<'UNIT'
[Unit]
Description=AUra database backup to S3
After=docker.service
[Service]
Type=oneshot
EnvironmentFile=/etc/aura/.env
ExecStart=/usr/local/bin/aura-backup.sh
UNIT
cat > /etc/systemd/system/aura-backup.timer <<'UNIT'
[Unit]
Description=Nightly AUra database backup
[Timer]
# 19:30 UTC = 01:00 IST, the quietest hour for this audience.
OnCalendar=*-*-* 19:30:00
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now aura-backup.timer || true

echo "=== bootstrap complete $(date -u +%FT%TZ) ==="
