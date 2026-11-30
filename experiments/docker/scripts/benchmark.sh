#!/usr/bin/env bash
# benchmark.sh <candidate> [reps=5]
# Fresh container (force-recreate, existing experiment volume with admin + seeded
# history), equal budget: 2 CPUs / 2 GiB total (B gets `docker update --cpus 2` at
# runtime, its image and compose stay unmodified). Sequence:
#   idle 60 s -> idle sample 20 s -> load c=8 x reps, c=1 x3, c=32 x3 (5 s warm-up, 20 s each)
#   -> one Chromium + live Wikipedia pipeline run (fake Gemini) for CPU/memory/pids peaks.
source "$(dirname "$0")/lib.sh"
cand=$1 reps=${2:-5}
out=$RESULTS/bench/$cand; mkdir -p "$out"
ctr=$(app_container "$cand"); url=$(base_url "$cand")
compose "$cand" up -d --no-build --force-recreate >/dev/null 2>&1
wait_ready "$url/api/v1/health" 180 >/dev/null; wait_healthy "$ctr" 180 >/dev/null
[[ $cand == b ]] && docker update --cpus 2 "$ctr" >/dev/null
ids=$(for c in $(containers_of "$cand"); do docker inspect -f '{{.Id}}' "$c"; done)

seeded=$(docker exec "$ctr" python -c "import sqlite3;print(sqlite3.connect('/data/search_history.db').execute('select count(*) from searchrecord').fetchone()[0])" 2>/dev/null || echo 0)
if (( seeded < 200 )); then docker exec -i -w /app/backend "$ctr" python - 200 <"$EXP_DIR/scripts/seed.py" >"$out/seed.json"; fi
token=$(curl -fsS -X POST "$url/api/v1/auth/login" -d 'username=vlxadmin&password=vlx-admin-pass-123456' | jq -r .access_token)

host_state >"$out/host-before.json"
sleep 60
"$PY" "$EXP_DIR/scripts/cgstat.py" "$out/idle.json" $ids & sp=$!; sleep 20; kill $sp; wait $sp || true

run() { # run <label> <concurrency>
  "$PY" "$EXP_DIR/scripts/cgstat.py" "$out/$1.stats.json" $ids >/dev/null & local sp=$!
  "$PY" "$EXP_DIR/scripts/loadgen.py" "$url" "$token" --concurrency "$2" --seconds 20 --warmup 5 --out "$out/$1.json" | jq -c '{c:.concurrency,rps,p50_ms,p95_ms,error_rate}'
  kill $sp; wait $sp || true
  sleep 5
}
for i in $(seq 1 "$reps"); do run "c8-$i" 8; done
for i in 1 2 3; do run "c1-$i" 1; done
for i in 1 2 3; do run "c32-$i" 32; done

"$PY" "$EXP_DIR/scripts/cgstat.py" "$out/chromium.stats.json" $ids >/dev/null & sp=$!
t0=$(date +%s.%N)
docker exec -i -w /app/backend "$ctr" python - --live <"$EXP_DIR/scripts/inside_check.py" >"$out/chromium-inside.json" 2>&1 || true
t1=$(date +%s.%N); kill $sp; wait $sp || true
echo "{\"chromium_run_s\": $(echo "$t1 - $t0" | bc)}" >"$out/chromium-time.json"
host_state >"$out/host-after.json"
echo "done: $out"
