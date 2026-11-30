#!/usr/bin/env bash
# cleanup.sh [--volumes] : removes ONLY experiment-owned resources:
# compose projects vlx-a..vlx-e, images vlx/*, the scanner images, volume vlx-trivy-cache.
# Never runs system/image/builder prune.
source "$(dirname "$0")/lib.sh"
vol=(); [[ ${1:-} == --volumes ]] && vol=(--volumes)
for c in a b c d e; do compose "$c" down --remove-orphans "${vol[@]}" 2>/dev/null || true; done
docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^vlx/' | xargs -r docker image rm
if [[ ${1:-} == --volumes ]]; then
  docker volume rm vlx-trivy-cache 2>/dev/null || true
  docker image rm aquasec/trivy:0.76.2 hadolint/hadolint:v2.15.1 2>/dev/null || true
fi
docker ps -a --filter name=vlx- --format '{{.Names}}'; docker volume ls --filter name=vlx --format '{{.Name}}'
