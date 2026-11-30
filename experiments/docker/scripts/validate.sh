#!/usr/bin/env bash
# validate.sh <candidate> : start (no build), functional + in-container checks,
# replacement/persistence, graceful stop. Uses only experiment volumes/secrets.
# Output: results/validate/<cand>.json (+ raw pieces next to it).
source "$(dirname "$0")/lib.sh"
cand=$1
out=$RESULTS/validate/$cand; mkdir -p "$out"
ctr=$(app_container "$cand"); url=$(base_url "$cand")

compose "$cand" up -d --no-build >"$out/up.log" 2>&1
ready=$(wait_ready "$url/api/v1/health" 180)
wait_healthy "$ctr" 180 >/dev/null; healthy=$(health_time "$ctr")
for c in $(containers_of "$cand"); do [[ $c == "$ctr" ]] || wait_healthy "$c" 60 >/dev/null; done

# First admin, exactly as DEPLOY.md does it (password piped: no TTY in docker exec -i).
printf 'vlx-admin-pass-123456\nvlx-admin-pass-123456\n' |
  docker exec -i -w /app/backend "$ctr" python -m scripts.bootstrap_admin --username vlxadmin >"$out/bootstrap.log" 2>&1 || true

"$PY" "$EXP_DIR/scripts/functional_check.py" "$url" --search >"$out/functional-1.json" || true
docker exec -i -w /app/backend "$ctr" python - --live <"$EXP_DIR/scripts/inside_check.py" >"$out/inside.json" 2>"$out/inside.err" || true
records=$(jq .history_records "$out/functional-1.json")
backups_before=$(docker exec "$ctr" sh -c 'ls /backups/*.db 2>/dev/null | wc -l')

# Root inside the container (docker exec -u 0): what can it still change?
docker exec -u 0 "$ctr" sh -c 'for d in /app/backend/app /opt/venv /usr/local/lib/python3.12/site-packages /ms-playwright /etc; do
  [ -d "$d" ] || continue; if touch "$d/.vlx-root-probe" 2>/dev/null; then rm -f "$d/.vlx-root-probe"; echo "$d WRITABLE"; else echo "$d denied"; fi; done' >"$out/root-exec.txt" 2>&1 || true

# Container replacement (same as a deploy): data and backups must survive.
compose "$cand" up -d --no-build --force-recreate >>"$out/up.log" 2>&1
ready2=$(wait_ready "$url/api/v1/health" 180)
wait_healthy "$ctr" 180 >/dev/null
"$PY" "$EXP_DIR/scripts/functional_check.py" "$url" --expect-records "$records" >"$out/functional-2.json" || true
backups_after=$(docker exec "$ctr" sh -c 'ls /backups/*.db 2>/dev/null | wc -l')

# Graceful stop: time and exit code of the app container.
t0=$(date +%s.%N); docker stop "$ctr" >/dev/null; t1=$(date +%s.%N)
stop_secs=$(echo "$t1 - $t0" | bc)
exit_code=$(docker inspect -f '{{.State.ExitCode}}' "$ctr")
docker logs --tail 15 "$ctr" >"$out/stop-tail.log" 2>&1 || true
docker start "$ctr" >/dev/null && wait_healthy "$ctr" 180 >/dev/null

docker inspect "$ctr" | jq '.[0] | {User: .Config.User, Healthcheck: .Config.Healthcheck, Labels: .Config.Labels,
  ReadonlyRootfs: .HostConfig.ReadonlyRootfs, CapDrop: .HostConfig.CapDrop, CapAdd: .HostConfig.CapAdd,
  SecurityOpt: .HostConfig.SecurityOpt, PidsLimit: .HostConfig.PidsLimit, NanoCpus: .HostConfig.NanoCpus,
  Memory: .HostConfig.Memory, ShmSize: .HostConfig.ShmSize, Init: .HostConfig.Init, Privileged: .HostConfig.Privileged,
  Tmpfs: .HostConfig.Tmpfs, LogConfig: .HostConfig.LogConfig, PortBindings: .HostConfig.PortBindings,
  Mounts: [.Mounts[] | {Type, Source: (if .Type=="volume" then .Name else "(host path)" end), Destination, RW}]}' >"$out/inspect.json"

jq -n --arg c "$cand" --argjson ready "$ready" --argjson healthy "$healthy" --argjson ready2 "$ready2" \
  --argjson stop "$stop_secs" --argjson exit "$exit_code" --argjson rec "$records" \
  --argjson bb "$backups_before" --argjson ba "$backups_after" \
  --slurpfile f1 "$out/functional-1.json" --slurpfile f2 "$out/functional-2.json" \
  '{candidate:$c, ready_s:$ready, healthy_s:$healthy, ready_after_replace_s:$ready2, stop_s:$stop, exit_code:$exit,
    records:$rec, backups_before:$bb, backups_after:$ba,
    functional_1:{passed:$f1[0].passed, failed:$f1[0].failed}, functional_2:{passed:$f2[0].passed, failed:$f2[0].failed}}' \
  | tee "$RESULTS/validate/$cand.json"
