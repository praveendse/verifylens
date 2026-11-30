#!/usr/bin/env bash
# Docker half of deploy/remote-deploy.sh, run locally against vlx-deploy (git steps omitted).
#   deploy-sim.sh <label> <fingerprint: current|proposed> [broken]
# Prints JSON: recreated?, health wait, rollback, failed health probes during the deploy.
set -Eeuo pipefail
cd "$(dirname "$0")"
LABEL=$1 FPMODE=$2 BROKEN=${3:-}
CONTAINER=vlx-deploy-app IMAGE=vlx/deploy:latest PREVIOUS_IMAGE=vlx/deploy:previous HEALTH_TIMEOUT_SECONDS=${HEALTH_TIMEOUT_SECONDS:-90}
dc() { docker compose -f compose.yml "$@"; }
fingerprint() {
  if [[ $FPMODE == current ]]; then   # production today
    docker image inspect -f '{{json .RootFS.Layers}} {{json .Config}}' "$1" | sha256sum | cut -c1-12
  else                                # proposed: ignore labels (revision changes every commit)
    docker image inspect -f '{{json .RootFS.Layers}} {{json .Config.Env}} {{json .Config.Cmd}} {{json .Config.Entrypoint}} {{json .Config.User}} {{json .Config.WorkingDir}} {{json .Config.Healthcheck}} {{json .Config.ExposedPorts}}' "$1" | sha256sum | cut -c1-12
  fi
}
# Availability probe during the deploy (like Caddy forwarding user requests).
probe_log=$(mktemp); ( while true; do curl -fsS -o /dev/null --max-time 1 http://127.0.0.1:18010/api/v1/health && echo ok || echo fail; sleep 0.2; done ) >"$probe_log" 2>/dev/null & probe=$!
t0=$(date +%s.%N); rolled_back=0; recreated=0; CONTAINER_REPLACED=0; OLD_FP=none; NEW_FP=none
report() {
sleep 2; kill $probe; wait $probe 2>/dev/null || true
fails=$(grep -c fail "$probe_log" || true); oks=$(grep -c ok "$probe_log" || true); rm -f "$probe_log"
printf '{"label":"%s","fingerprint":"%s","old_fp":"%s","new_fp":"%s","recreated":%s,"rolled_back":%s,"seconds_total":%s,"failed_probes":%s,"ok_probes":%s,"running_image":"%s","started_at":"%s"}\n' \
  "$LABEL" "$FPMODE" "$OLD_FP" "$NEW_FP" "$recreated" "$rolled_back" "$(echo "$(date +%s.%N) - $t0" | bc)" "$fails" "$oks" "$(docker inspect -f '{{.Image}}' $CONTAINER | cut -c1-19)" "$(docker inspect -f '{{.State.StartedAt}}' $CONTAINER)"
}
rollback() {
  trap - ERR; rolled_back=1
  if [[ $CONTAINER_REPLACED == 1 ]] && docker image inspect "$PREVIOUS_IMAGE" >/dev/null 2>&1; then
    docker tag "$PREVIOUS_IMAGE" "$IMAGE"; dc up -d --no-build --force-recreate >/dev/null 2>&1
    until [[ $(docker inspect -f '{{.State.Health.Status}}' "$CONTAINER") == healthy ]]; do sleep 0.5; done
  fi
  report; exit 1
}
trap rollback ERR
RUNNING_IMAGE=$(docker inspect -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true)
[[ -n $RUNNING_IMAGE ]] && docker tag "$RUNNING_IMAGE" "$PREVIOUS_IMAGE"
if [[ -n $BROKEN ]]; then docker build -q -t "$IMAGE" -f Dockerfile.broken . >/dev/null; else dc build >/dev/null 2>&1; fi
OLD_FP=$( [[ -n $RUNNING_IMAGE ]] && fingerprint "$RUNNING_IMAGE" || echo none); NEW_FP=$(fingerprint "$IMAGE")
CONTAINER_REPLACED=1
t_up=$(date +%s.%N)
if [[ $OLD_FP != "$NEW_FP" ]]; then recreated=1; dc up -d --force-recreate >/dev/null 2>&1
elif [[ $FPMODE == proposed ]]; then
  # Same contents: point the tag back at the running image so Compose sees no change
  # (a rebuild always gets a new image ID, which alone makes `up -d` recreate).
  docker tag "$RUNNING_IMAGE" "$IMAGE"; dc up -d >/dev/null 2>&1
else dc up -d >/dev/null 2>&1; fi
deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
while true; do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || echo missing)
  [[ $status == healthy ]] && break
  if [[ $status == unhealthy ]] || (( SECONDS >= deadline )); then false; fi
  sleep 1
done
report
