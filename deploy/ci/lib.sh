# Shared helpers for deploy/ci/*.sh. No secrets are handled here.
set -Eeuo pipefail
CI_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck disable=SC2034 # used by the scripts that source this file
REPO_ROOT=$(cd "$CI_DIR/../.." && pwd)
PY=${PY:-python3}

# out <name> <value>: step output for GitHub Actions, and a line on stdout.
out() {
  echo "$1=$2"
  if [[ -n ${GITHUB_OUTPUT:-} ]]; then echo "$1=$2" >>"$GITHUB_OUTPUT"; fi
}

summary() { # summary <markdown file>: append to the job summary when in Actions
  if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then cat "$1" >>"$GITHUB_STEP_SUMMARY"; fi
}

wait_healthy() { # wait_healthy <container> <timeout_s>
  local c=$1 t=${2:-180} s
  for ((i = 0; i < t; i++)); do
    s=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$c" 2>/dev/null || echo missing)
    [[ $s == healthy ]] && return 0
    [[ $s == unhealthy ]] && break
    sleep 1
  done
  echo "container $c not healthy (status: $s)" >&2
  docker logs --tail 60 "$c" >&2 || true
  return 1
}
