#!/usr/bin/env bash
# =============================================================================
# Build and ship a release, from a workstation with AWS credentials.
#
#   deploy/release.sh <instance-ip-or-host>
#
# Steps, in this order for a reason:
#   1. Run the tests that would make shipping a mistake. A deploy script that
#      cannot fail is a deploy script that ships a broken build quietly.
#   2. Build the frontend and the widget with the deployed API base URL.
#   3. Build and push the API image to ECR, tagged with the git SHA. Never
#      `latest` alone: "which build is running" has to be answerable.
#   4. Copy the compose file, the nginx template, the backup and restore
#      scripts, and the built assets to the instance.
#   5. Pull and restart.
#   6. Verify two things, and fail the release if either does not hold: the API
#      reports ready, and the proxy refuses a caller with no edge secret.
#
# It deliberately does not create AWS resources. Creating infrastructure and
# deploying code from the same script makes a routine deploy capable of
# changing the shape of the system.
# =============================================================================
set -Eeuo pipefail

HOST="${1:?usage: release.sh <instance-host>}"
REGION="${AWS_REGION:-ap-south-1}"
SSH_KEY="${AURA_SSH_KEY:-$HOME/.ssh/aura.pem}"
REPO="${AURA_ECR_REPO:-aura-api}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

ACCOUNT=$(aws sts get-caller-identity --query Account --output text --region "$REGION")
REGISTRY="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com"
SHA=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "nogit")
# A dirty tree gets a distinct tag. Shipping uncommitted work is sometimes
# necessary; shipping it under a clean commit's name is not.
if ! git -C "$ROOT" diff --quiet 2>/dev/null; then
  SHA="${SHA}-dirty-$(date -u +%H%M%S)"
fi
IMAGE="${REGISTRY}/${REPO}:${SHA}"

# --- 1. gate ----------------------------------------------------------------
if [[ "${SKIP_TESTS:-0}" != "1" ]]; then
  log "running the pre-release gate"
  ( cd "$ROOT" && .venv/Scripts/python.exe -m pytest tests/contract tests/security -q )
  ( cd "$ROOT/packages/widget" && npm run typecheck && npm test )
fi

# --- 2. frontend ------------------------------------------------------------
: "${AURA_PUBLIC_URL:?set AURA_PUBLIC_URL to the CloudFront URL, e.g. https://d111.cloudfront.net}"

log "building the web application against ${AURA_PUBLIC_URL}"
( cd "$ROOT/apps/web" \
  && VITE_API_BASE_URL="${AURA_PUBLIC_URL}/api/v1" \
     VITE_CLERK_PUBLISHABLE_KEY="${VITE_CLERK_PUBLISHABLE_KEY:?}" \
     npm run build )

log "building the widget"
( cd "$ROOT/packages/widget" && npm run build )

STAGE=$(mktemp -d)
cp -r "$ROOT/apps/web/dist/." "$STAGE/"
# The widget goes to its immutable versioned path. The version comes from the
# package, so bumping the package is what publishes a new URL -- there is no
# second place to remember to edit.
WIDGET_VERSION=$(node -p "require('$ROOT/packages/widget/package.json').version")
install -d "$STAGE/aura/v${WIDGET_VERSION}"
cp "$ROOT/packages/widget/dist/aura.js" "$STAGE/aura/v${WIDGET_VERSION}/aura.js"
# No source map in production: it would publish the widget's full source and,
# more to the point, make an internal path a public URL.
log "staged web assets (widget at /aura/v${WIDGET_VERSION}/aura.js)"

# --- 3. image ---------------------------------------------------------------
log "building ${IMAGE}"
aws ecr describe-repositories --repository-names "$REPO" --region "$REGION" >/dev/null 2>&1 \
  || { echo "ECR repository '$REPO' does not exist. Create it first; this script does not create infrastructure."; exit 1; }

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"
docker build --platform linux/amd64 -f "$ROOT/deploy/Dockerfile" -t "$IMAGE" "$ROOT"
docker push "$IMAGE"

# --- 4. ship ----------------------------------------------------------------
log "copying configuration and assets to ${HOST}"
ssh -i "$SSH_KEY" "ec2-user@${HOST}" 'sudo install -d -o ec2-user -m 0755 /opt/aura /opt/aura/web'
scp -i "$SSH_KEY" \
    "$ROOT/deploy/docker-compose.prod.yml" \
    "$ROOT/deploy/nginx.conf.template" \
    "$ROOT/deploy/backup.sh" \
    "$ROOT/deploy/restore.sh" \
    "ec2-user@${HOST}:/opt/aura/"
rsync -az --delete -e "ssh -i $SSH_KEY" "$STAGE/" "ec2-user@${HOST}:/opt/aura/web/"
rm -rf "$STAGE"

# --- 5. restart ---------------------------------------------------------------
log "restarting"
# Every docker command here runs under sudo. /etc/aura is mode 0700 and owned
# by root, so `--env-file /etc/aura/.env` is unreadable as ec2-user, and
# bootstrap.sh deliberately does not add ec2-user to the docker group -- that
# group is root-equivalent and grants it silently, where sudo is logged.
ssh -i "$SSH_KEY" "ec2-user@${HOST}" bash -s <<EOF
set -Eeuo pipefail
cd /opt/aura
echo "AURA_IMAGE=${IMAGE}" | sudo tee /etc/aura/image.env >/dev/null
aws ecr get-login-password --region ${REGION} \
  | sudo docker login --username AWS --password-stdin ${REGISTRY}
# The web volume is what nginx serves; sync the staged assets into it. This
# happens before the stack restarts: nginx's SPA fallback returns 500, not 404,
# when /srv/web is empty, so an empty volume reads as an application crash.
sudo docker run --rm -v aura_web:/dst -v /opt/aura/web:/src:ro alpine:3.20 \
  sh -c 'rm -rf /dst/* && cp -a /src/. /dst/'
sudo AURA_IMAGE=${IMAGE} docker compose -f docker-compose.prod.yml --env-file /etc/aura/.env pull
sudo AURA_IMAGE=${IMAGE} docker compose -f docker-compose.prod.yml --env-file /etc/aura/.env up -d
EOF

# --- 6. verify ----------------------------------------------------------------
# Readiness is asked of the API container over the compose network rather than
# through nginx. The proxy refuses any request that does not carry the real
# edge secret, and this script never handles that secret on purpose: it lives
# in SSM and, on the instance, in a root-owned 0600 file. A deploy script that
# reads it is a deploy script that can spill it into a terminal or a CI log.
log "waiting for the API to report ready"
READY=0
for i in $(seq 1 60); do
  if ssh -i "$SSH_KEY" "ec2-user@${HOST}" \
       'sudo docker compose -f /opt/aura/docker-compose.prod.yml --env-file /etc/aura/.env \
          exec -T api curl -fsS http://127.0.0.1:8000/health/ready' >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 5
done

if (( READY == 0 )); then
  echo "The API did not become ready. It is still running the previous image if"
  echo "there was one. Check:  ssh ... 'sudo docker compose -f /opt/aura/docker-compose.prod.yml logs --tail=100 api'"
  exit 1
fi

# Origin authentication is live. A request with no edge header must be refused
# at the proxy. If this returns anything but 403 the origin is reachable by
# anyone who finds its address, and that is a worse outcome than a failed
# deploy -- so it fails the release rather than warning about it.
log "verifying the proxy refuses unauthenticated callers"
CODE=$(ssh -i "$SSH_KEY" "ec2-user@${HOST}" \
  "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/health/ready" || echo "ssh-failed")
if [[ "$CODE" != "403" ]]; then
  echo "FAILED: the proxy answered ${CODE} to a request carrying no edge secret;"
  echo "403 was required. The origin is not authenticating CloudFront. Check"
  echo "AURA_EDGE_SECRET in /etc/aura/.env and the rendered /etc/nginx/nginx.conf."
  exit 1
fi

log "healthy: ${IMAGE}"
exit 0
