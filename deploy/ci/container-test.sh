#!/usr/bin/env bash
# Run the built image as a container with the production hardening and check it.
# Spec: DEP-05. Usage: container-test.sh <image> <out-dir>
#
# Test secrets are random and created here; nothing real is used. Writes
# summary.json to <out-dir>; exit 1 if any check fails.
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
IMAGE=${1:?image}; OUT=$(mkdir -p "${2:?out dir}" && cd "$2" && pwd)
CONTAINER=verifylens-ci-app
PORT=${TEST_PORT:-18080}
URL="http://127.0.0.1:$PORT"
cd "$REPO_ROOT" || exit 1

work=$(mktemp -d)
mkdir -p "$work/secrets" "$work/backups"
# Readable by the container user (uid 10001) only because this is a throwaway test.
head -c 48 /dev/urandom | base64 | tr -d '\n/+=' >"$work/secrets/jwt_secret_key"
printf 'ci-dummy-not-a-key' >"$work/secrets/gemini_api_key"
chmod 755 "$work" "$work/secrets"; chmod 444 "$work/secrets"/*; chmod 777 "$work/backups"

export TEST_IMAGE=$IMAGE SECRETS_PATH="$work/secrets" BACKUP_DIR="$work/backups" TEST_PORT=$PORT
compose() { docker compose -p verifylens-ci -f docker-compose.yml -f "$CI_DIR/compose.test.yml" "$@"; }
# shellcheck disable=SC2329 # called by the EXIT trap
cleanup() {
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

fail=0
compose up -d --no-build >"$OUT/up.log" 2>&1
wait_healthy "$CONTAINER" 180 || fail=1

printf 'vlx-admin-pass-123456\nvlx-admin-pass-123456\n' |
  docker exec -i -w /app/backend "$CONTAINER" python -m scripts.bootstrap_admin --username vlxadmin >"$OUT/bootstrap.log" 2>&1 || fail=1

"$PY" "$REPO_ROOT/deploy/tests/functional_check.py" "$URL" --search >"$OUT/functional-1.json" || fail=1
docker exec -i -w /app/backend "$CONTAINER" python - --live <"$REPO_ROOT/deploy/tests/inside_check.py" >"$OUT/inside.json" 2>"$OUT/inside.err" || true
# chromium_sandbox is a known, accepted failure (host user-namespace restriction).
inside_fails=$(jq -c '[to_entries[] | select(.value.ok | not) | .key | select(. != "chromium_sandbox")]' "$OUT/inside.json" 2>/dev/null || echo '["unreadable"]')
[[ $inside_fails == "[]" ]] || fail=1
zombies=$(jq '.zombies.value.zombies // -1' "$OUT/inside.json" 2>/dev/null || echo -1)
[[ $zombies == 0 ]] || fail=1

# Root inside the container must not be able to change code, packages or the browser.
root_writes=$(docker exec -u 0 "$CONTAINER" sh -c 'for d in /app/backend/app /opt/venv /ms-playwright /etc; do
  touch "$d/.ci-probe" 2>/dev/null && { rm -f "$d/.ci-probe"; echo "$d"; }; done' || true)
[[ -z $root_writes ]] || fail=1

# Replace the container (what a deploy does): data and backups must survive.
records=$(jq '.history_records' "$OUT/functional-1.json" 2>/dev/null || echo -1)
backups_before=$(find "$work/backups" -name '*.db' | wc -l)
compose up -d --no-build --force-recreate >>"$OUT/up.log" 2>&1
wait_healthy "$CONTAINER" 180 || fail=1
"$PY" "$REPO_ROOT/deploy/tests/functional_check.py" "$URL" --expect-records "$records" >"$OUT/functional-2.json" || fail=1
backups_after=$(find "$work/backups" -name '*.db' | wc -l)
[[ $backups_before -ge 1 && $backups_after -eq $backups_before ]] || fail=1

# Clean stop within the grace period (143 = SIGTERM re-raised by uvicorn under init).
t0=$(date +%s%N); docker stop "$CONTAINER" >/dev/null; t1=$(date +%s%N)
stop_ms=$(((t1 - t0) / 1000000))
exit_code=$(docker inspect -f '{{.State.ExitCode}}' "$CONTAINER")
[[ $exit_code == 0 || $exit_code == 143 ]] && ((stop_ms < 30000)) || fail=1

jq -n --arg image "$IMAGE" --argjson f1 "$(jq '{passed,failed}' "$OUT/functional-1.json" 2>/dev/null || echo null)" \
  --argjson f2 "$(jq '{passed,failed}' "$OUT/functional-2.json" 2>/dev/null || echo null)" \
  --argjson inside_fails "$inside_fails" --argjson zombies "$zombies" --arg root_writes "$root_writes" \
  --argjson records "$records" --argjson bb "$backups_before" --argjson ba "$backups_after" \
  --argjson stop_ms "$stop_ms" --argjson exit_code "$exit_code" --argjson passed "$([[ $fail == 0 ]] && echo true || echo false)" \
  '{image:$image, passed:$passed, functional:$f1, after_replace:$f2, inside_failures:$inside_fails,
    zombies:$zombies, root_can_write:$root_writes, records:$records, backups_before:$bb, backups_after:$ba,
    stop_ms:$stop_ms, exit_code:$exit_code}' | tee "$OUT/summary.json"
exit "$fail"
