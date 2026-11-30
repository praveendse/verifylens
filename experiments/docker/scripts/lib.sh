#!/usr/bin/env bash
# Shared helpers for the experiment scripts. Only touches resources named vlx-* / vlx/*.
set -Eeuo pipefail
EXP_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
REPO=$(cd "$EXP_DIR/../.." && pwd)
RESULTS=$EXP_DIR/results
PY=${PY:-$HOME/miniforge3/envs/task03/bin/python}
VCS_REF=$(git -C "$REPO" rev-parse HEAD)
export VCS_REF
mkdir -p "$RESULTS"

candidate_env() {
  HARDEN=1
  case $1 in
    a) DOCKERFILE=Dockerfile.single-stage PORT=18002 ;;
    b) DOCKERFILE=Dockerfile.baseline PORT=18001 HARDEN=0 ;;
    c) DOCKERFILE=Dockerfile.hardened-two-stage PORT=18003 ;;
    d) DOCKERFILE=Dockerfile.three-stage PORT=18004 ;;
    e) DOCKERFILE=- PORT=18005 ;;
    *) echo "unknown candidate $1" >&2; return 1 ;;
  esac
  export CANDIDATE=$1 DOCKERFILE PORT HARDEN
}

# compose <candidate> <docker compose args...>
compose() {
  local c=$1; shift
  candidate_env "$c"
  if [[ $c == e ]]; then
    docker compose -f "$EXP_DIR/separate-services/docker-compose.yml" "$@"
  elif [[ $HARDEN == 1 ]]; then
    docker compose -f "$EXP_DIR/compose.app.yml" -f "$EXP_DIR/compose.hardening.yml" "$@"
  else
    docker compose -f "$EXP_DIR/compose.app.yml" "$@"
  fi
}

app_container() { if [[ $1 == e ]]; then echo vlx-e-backend; else echo "vlx-$1-app"; fi; }
containers_of() { if [[ $1 == e ]]; then echo "vlx-e-backend vlx-e-frontend"; else echo "vlx-$1-app"; fi; }
images_of() { if [[ $1 == e ]]; then echo "vlx/verifylens-backend:e vlx/verifylens-frontend:e"; else echo "vlx/verifylens:$1"; fi; }
base_url() { candidate_env "$1"; echo "http://127.0.0.1:$PORT"; }

wait_healthy() { # wait_healthy <container> [timeout_s] -> prints seconds until healthy
  local ctr=$1 timeout=${2:-180} start now status
  start=$(date +%s.%N)
  while true; do
    status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$ctr" 2>/dev/null || echo missing)
    now=$(date +%s.%N)
    if [[ $status == healthy ]]; then echo "$now - $start" | bc; return 0; fi
    if [[ $status == unhealthy ]] || (( $(echo "$now - $start > $timeout" | bc) )); then
      echo "not healthy ($status)" >&2; docker logs --tail 40 "$ctr" >&2 || true; return 1
    fi
    sleep 0.5
  done
}

host_state() { # memory/swap snapshot for benchmark records
  free -m | awk '/Mem:/{m=$7}/Swap:/{s=$3}END{printf "{\"mem_available_mb\":%s,\"swap_used_mb\":%s,\"load1\":%s}", m, s, '"$(cut -d' ' -f1 /proc/loadavg)"'}'
}

wait_ready() { # wait_ready <url> [timeout_s] -> seconds until the URL returns 2xx (app readiness)
  local url=$1 timeout=${2:-180} start now
  start=$(date +%s.%N)
  until curl -fsS -o /dev/null --max-time 2 "$url" 2>/dev/null; do
    now=$(date +%s.%N)
    if (( $(echo "$now - $start > $timeout" | bc) )); then echo "not ready" >&2; return 1; fi
    sleep 0.1
  done
  now=$(date +%s.%N); echo "$now - $start" | bc
}

health_time() { # seconds from container start to its first passing health check (Docker's own log)
  docker inspect "$1" | python3 -c '
import json, re, sys
from datetime import datetime
def t(s):  # RFC3339 with nanoseconds and Z or +hh:mm -> aware datetime
    s = re.sub(r"(\.\d{6})\d*", r"\1", s).replace("Z", "+00:00")
    return datetime.fromisoformat(s)
d = json.load(sys.stdin)[0]["State"]
ok = [e for e in d["Health"]["Log"] if e["ExitCode"] == 0 and t(e["Start"]) >= t(d["StartedAt"])]
print(round((t(ok[0]["End"]) - t(d["StartedAt"])).total_seconds(), 2) if ok else "null")'
}
