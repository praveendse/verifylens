#!/usr/bin/env bash
# cleanup.sh [--volumes] : removes ONLY experiment-owned resources:
# compose projects vlx-a..vlx-e, images vlx/*, the scanner images, volume vlx-trivy-cache.
# Never runs system/image/builder prune.
source "$(dirname "$0")/lib.sh"
vol=(); [[ ${1:-} == --volumes ]] && vol=(--volumes)
for c in a b c d e; do compose "$c" down --remove-orphans "${vol[@]}" 2>/dev/null || true; done
docker compose -f "$EXP_DIR/deploy-sim/compose.yml" down "${vol[@]}" 2>/dev/null || true
SECRETS_PATH=$EXP_DIR/local/secrets BACKUP_DIR=/tmp docker compose -p vlx-proposed -f "$EXP_DIR/proposed/docker-compose.yml" \
  -f "$EXP_DIR/local/proposed-test.override.yml" down "${vol[@]}" 2>/dev/null || true
docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^vlx/' | xargs -r docker image rm
if [[ ${1:-} == --volumes ]]; then
  docker volume rm vlx-trivy-cache 2>/dev/null || true
  docker image rm aquasec/trivy@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb \
    hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d hadolint/hadolint:v2.12.0 2>/dev/null || true
fi
docker ps -a --filter name=vlx- --format '{{.Names}}'; docker volume ls --filter name=vlx --format '{{.Name}}'
