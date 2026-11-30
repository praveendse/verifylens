#!/usr/bin/env bash
# CPU-limit sweep on candidate C: controlled Chromium render (no network) and API load.
source "$(dirname "$0")/lib.sh"
FIX=${FIX:-/tmp/claude-1000/-home-praveen-task-task03/2fb3392c-4a3c-4597-b9a9-9bdfbc1453ad/scratchpad/fixture/eiffel.html}
out=$RESULTS/profile; mkdir -p "$out"
ctr=vlx-c-app; url=http://127.0.0.1:18003
compose c up -d --no-build --force-recreate >/dev/null 2>&1; wait_healthy $ctr >/dev/null
tok=$(curl -fsS -X POST $url/api/v1/auth/login -d 'username=vlxadmin&password=vlx-admin-pass-123456' | jq -r .access_token)
for cpus in 0.5 1 1.5 2 0; do
  docker update --cpus "$cpus" $ctr >/dev/null
  r=$(docker exec -i -w /app/backend $ctr python -c "$(cat "$EXP_DIR/scripts/chromium_profile.py")" 5 <"$FIX")
  l=$("$PY" "$EXP_DIR/scripts/loadgen.py" $url "$tok" --concurrency 8 --seconds 10 --warmup 3)
  echo "{\"cpus\":\"$cpus\",\"chromium\":$r,\"api\":$l}" | tee -a "$out/cpu-sweep.jsonl" | jq -c '{cpus, render_med:.chromium.median_total_s, render_min:.chromium.min, render_max:.chromium.max, launch:.chromium.median_launch_s, rps:.api.rps, p95:.api.p95_ms}'
done
# Concurrency: 3 parallel controlled renders at 2 CPUs, cgroup peaks.
docker update --cpus 2 $ctr >/dev/null
id=$(docker inspect -f '{{.Id}}' $ctr)
"$PY" "$EXP_DIR/scripts/cgstat.py" "$out/concurrency3.stats.json" "$id" >/dev/null & sp=$!
pids=(); for i in 1 2 3; do docker exec -i -w /app/backend $ctr python -c "$(cat "$EXP_DIR/scripts/chromium_profile.py")" 3 <"$FIX" >"$out/concurrency3-$i.json" & pids+=($!); done; wait "${pids[@]}"
sleep 1; kill $sp; wait $sp 2>/dev/null
jq -c '{pids_max, anon_max_mb, mem_max_mb}' "$out/concurrency3.stats.json"
compose c stop >/dev/null 2>&1
