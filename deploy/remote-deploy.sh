#!/usr/bin/env bash
# Runs ON THE VM. Sent over SSH by .github/workflows/deploy.yml:
#
#   ssh vm 'bash -s -- <commit-sha> <app-dir>' < deploy/remote-deploy.sh
#
# 1. Fast-forwards the checkout to <commit-sha>
# 2. Rebuilds the image (a failed build leaves the running site untouched)
# 3. Restarts the container and waits for its Docker health check
# 4. If it never turns healthy, restores the previous code and image
set -Eeuo pipefail

SHA="${1:?usage: remote-deploy.sh <commit-sha> <app-dir>}"
APP_DIR="${2:?usage: remote-deploy.sh <commit-sha> <app-dir>}"
CONTAINER=verifylens          # container_name in docker-compose.yml
IMAGE=verifylens:latest       # image in docker-compose.yml
PREVIOUS_IMAGE=verifylens:previous
HEALTH_TIMEOUT_SECONDS=180

# Same variables a manual deploy uses (BACKUP_DIR, SECRETS_PATH,
# FORWARDED_ALLOW_IPS). Without this file, docker-compose.yml defaults apply.
DEPLOY_ENV=/etc/verifylens/deploy.env
if [[ -f $DEPLOY_ENV ]]; then
  set -a
  # shellcheck source=/dev/null
  . "$DEPLOY_ENV"
  set +a
fi

cd "$APP_DIR"
PREV_SHA=$(git rev-parse HEAD)
CONTAINER_REPLACED=0

rollback() {
  trap - ERR
  echo "::error::Deploy of ${SHA} failed. Rolling back to ${PREV_SHA}."
  git reset --keep "$PREV_SHA" || echo "::warning::Could not reset git to ${PREV_SHA}"
  if [[ $CONTAINER_REPLACED == 1 ]] && docker image inspect "$PREVIOUS_IMAGE" >/dev/null 2>&1; then
    docker tag "$PREVIOUS_IMAGE" "$IMAGE"
    docker compose up -d --no-build
    echo "Previous version restarted."
  fi
  exit 1
}
trap rollback ERR

echo "Deploying ${SHA} (currently ${PREV_SHA})"
git fetch --quiet origin main
# --ff-only: refuses (instead of overwriting) if the VM checkout has diverged.
git merge --ff-only --quiet "$SHA"

if docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker tag "$IMAGE" "$PREVIOUS_IMAGE"
fi

docker compose build
CONTAINER_REPLACED=1
docker compose up -d

echo "Waiting for the container to report healthy..."
deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
while true; do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || echo missing)
  case $status in
    healthy) break ;;
    unhealthy) echo "Container is unhealthy." ;;
  esac
  if [[ $status == unhealthy ]] || (( SECONDS >= deadline )); then
    docker compose logs --tail 80 app || true
    false # triggers rollback
  fi
  sleep 5
done

# Each build leaves the old image behind untagged; keep the disk from filling.
docker image prune -f >/dev/null
echo "Deployed ${SHA}. Container is healthy."
