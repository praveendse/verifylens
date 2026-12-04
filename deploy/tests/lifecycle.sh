#!/usr/bin/env bash
# Local end-to-end test of the build-once deploy pipeline (spec docs/specs/deploy-pipeline.md).
#
#   PY=<python with httpx> deploy/tests/lifecycle.sh <work-dir> [--keep]
#
# Plays both sides on this machine, with the same scripts the workflow runs:
#   "CI"  deploy/ci/build.sh, container-test.sh, scan.sh, publish.sh, sign.sh, verify.sh,
#         registry.py, retention.py
#   "VM"  deploy/remote-deploy.sh, fed on stdin exactly like the deploy job does
# against a local registry:2 with password auth (stands in for GHCR; the password
# stands in for GITHUB_TOKEN). Git: a local bare "origin" and a "VM" checkout.
# Signing uses Cosign's test mode (DEP-33): a throwaway key pair instead of keyless and
# no transparency log; the same scripts and the same VM verification code run.
#
# Everything is named vlx-life*; production names and ~/.docker are never used.
# Results: <work-dir>/results.jsonl, summary.json, logs/. --keep leaves resources up.
set -Eeuo pipefail
SRC=$(cd "$(dirname "$0")/../.." && pwd)
WORK=$(mkdir -p "${1:?work dir}" && cd "$1" && pwd)
KEEP_RESOURCES=${2:-}
PY=${PY:-python3}
NAME=vlx-life
REG_IMG=registry:2@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373
HTPASSWD_IMG=httpd:2.4-alpine@sha256:32bd0639bcc4917ef1fd9363a1d9dd2dd9c498565118b062a10d51e43a5c3a24
COSIGN_IMG=$(grep -o '^COSIGN_IMAGE=.*' "$SRC/deploy/remote-deploy.sh" | cut -d= -f2) # the VM's Cosign image
REGISTRY=127.0.0.1:5055
REPO=$REGISTRY/$NAME/verifylens
URL=http://127.0.0.1:18090
LOG=$WORK/logs
RESULTS=$WORK/results.jsonl
mkdir -p "$LOG"; : >"$RESULTS"
touch "$WORK/start-marker"
home_cfg_before=$(sha256sum ~/.docker/config.json 2>/dev/null | cut -c1-64 || echo absent)

result() { # result <id> <requirement> <pass|fail> <detail>
  jq -nc --arg id "$1" --arg req "$2" --arg status "$3" --arg detail "$4" \
    '{id:$id, req:$req, status:$status, detail:$detail}' >>"$RESULTS"
  printf '[%s] %s (%s): %s\n' "$3" "$1" "$2" "$4"
}
check() { # check <id> <requirement> <detail> <test command...>
  local id=$1 req=$2 detail=$3; shift 3
  if "$@"; then result "$id" "$req" pass "$detail"; else result "$id" "$req" fail "$detail"; fi
}

cleanup() {
  [[ $KEEP_RESOURCES == --keep ]] && { echo "Resources kept (--keep)."; return; }
  # shellcheck source=/dev/null
  (cd "$WORK/vm" 2>/dev/null && set -a && . "$WORK/deploy.env" && set +a && docker compose down -v >/dev/null 2>&1) || true
  docker rm -f "$NAME-registry" >/dev/null 2>&1 || true
  docker volume rm "$NAME-registry-data" >/dev/null 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E "^($REPO|$NAME/verifylens):" | grep -v ':<none>$' |
    xargs -r docker image rm >/dev/null 2>&1 || true
  docker image ls --digests --format '{{.Repository}}@{{.Digest}}' "$REPO" | xargs -r docker image rm >/dev/null 2>&1 || true
}
trap cleanup EXIT

# ---- registry (stands in for GHCR) -----------------------------------------
PW=$(head -c 32 /dev/urandom | base64 | tr -d '/+=\n' | cut -c1-32)
mkdir -p "$WORK/auth"
printf '%s\n' "$PW" | docker run --rm -i --entrypoint htpasswd "$HTPASSWD_IMG" -iBn vlxci >"$WORK/auth/htpasswd"
docker rm -f "$NAME-registry" >/dev/null 2>&1 || true
docker run -d --name "$NAME-registry" -p "$REGISTRY:5000" -v "$NAME-registry-data:/var/lib/registry" \
  -v "$WORK/auth:/auth:ro" -e REGISTRY_AUTH=htpasswd -e REGISTRY_AUTH_HTPASSWD_REALM=vlx \
  -e REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd -e REGISTRY_STORAGE_DELETE_ENABLED=true "$REG_IMG" >/dev/null
for _ in $(seq 30); do curl -s -o /dev/null -w '%{http_code}' "http://$REGISTRY/v2/" | grep -q 401 && break; sleep 1; done
CI_DOCKER=$WORK/ci-docker-config
install -m 700 -d "$CI_DOCKER"
printf '%s' "$PW" | docker --config "$CI_DOCKER" login "$REGISTRY" -u vlxci --password-stdin >/dev/null

# ---- Cosign test mode (DEP-33): the CI scripts call `cosign`; here it is the pinned container ----
mkdir -p "$WORK/bin" "$WORK/keys" "$WORK/other-keys"
# shellcheck disable=SC2016,SC1003 # the wrapper's own $(...) and ${...} must stay literal
{
  echo '#!/usr/bin/env bash'
  echo 'exec docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp --tmpfs /tmp -e COSIGN_PASSWORD= \'
  echo '  -e DOCKER_CONFIG=/docker-config -v "${DOCKER_CONFIG:?}:/docker-config:ro" \'
  printf '  -v %q:%q -w "$PWD" %q "$@"\n' "$WORK" "$WORK" "$COSIGN_IMG"
} >"$WORK/bin/cosign"
chmod +x "$WORK/bin/cosign"
for k in keys other-keys; do
  (cd "$WORK/$k" && DOCKER_CONFIG=$CI_DOCKER "$WORK/bin/cosign" generate-key-pair >/dev/null 2>&1)
done

# ---- git: origin, CI checkout ("dev"), VM checkout --------------------------
rm -rf "${WORK:?}/origin.git" "${WORK:?}/dev" "${WORK:?}/vm"
git init -q --bare "$WORK/origin.git"
git init -q -b main "$WORK/dev"
(cd "$SRC" && git ls-files -z -co --exclude-standard -- . ':!experiments') | tar -C "$SRC" --null -T - -cf - | tar -C "$WORK/dev" -xf -
gitc() { git -C "$WORK/dev" -c user.name=lifecycle -c user.email=lifecycle@localhost "$@"; }
gitc add -A && gitc commit -qm "lifecycle base (working tree of $(git -C "$SRC" rev-parse --short HEAD))"
gitc remote add origin "$WORK/origin.git" && gitc push -q origin main
git clone -q -b main "$WORK/origin.git" "$WORK/vm"
commit() { # commit app|docs <n>
  if [[ $1 == app ]]; then echo "# lifecycle change $2" >>"$WORK/dev/backend/app/__init__.py"
  else echo "lifecycle docs change $2" >>"$WORK/dev/README.md"; fi
  gitc commit -qam "lifecycle $1 change $2" && gitc push -q origin main
  gitc rev-parse HEAD
}

# ---- VM environment ------------------------------------------------------------
mkdir -p "$WORK/secrets" "$WORK/backups" "$WORK/state"
head -c 48 /dev/urandom | base64 | tr -d '\n/+=' >"$WORK/secrets/jwt_secret_key"
printf 'lifecycle-dummy' >"$WORK/secrets/gemini_api_key"
chmod 444 "$WORK/secrets"/*; chmod 777 "$WORK/backups"
cat >"$WORK/vm.override.yml" <<EOF
services:
  app:
    image: $NAME/verifylens:latest
    container_name: $NAME-app
    ports: !override
      - "127.0.0.1:18090:8000"
networks:
  default:
    ipam: !override
      config:
        - subnet: 172.31.253.0/24
          gateway: 172.31.253.1
EOF
cat >"$WORK/deploy.env" <<EOF
SECRETS_PATH=$WORK/secrets
BACKUP_DIR=$WORK/backups
FORWARDED_ALLOW_IPS=172.31.253.1
COMPOSE_PROJECT_NAME=$NAME
COMPOSE_FILE=docker-compose.yml:$WORK/vm.override.yml
EOF
export VERIFYLENS_CONTAINER=$NAME-app VERIFYLENS_LOCAL_IMAGE=$NAME/verifylens VERIFYLENS_STATE_DIR=$WORK/state \
       VERIFYLENS_DEPLOY_ENV=$WORK/deploy.env VERIFYLENS_HEALTH_TIMEOUT=150 \
       VERIFYLENS_SIGNER_KEY=$WORK/keys/cosign.pub VERIFYLENS_REGISTRY_INSECURE=1
[[ $VERIFYLENS_CONTAINER != verifylens && $VERIFYLENS_LOCAL_IMAGE != verifylens ]] || exit 1

# ---- helpers: CI side --------------------------------------------------------------
ci() { # ci <script> [args]: run a CI script with CI credentials and outputs file
  (cd "$WORK/dev" && env REGISTRY_USER=vlxci REGISTRY_PASSWORD="$PW" REGISTRY_INSECURE=1 DOCKER_CONFIG="$CI_DOCKER" \
    GITHUB_OUTPUT="$WORK/ci-out" PY="$PY" PATH="$WORK/bin:$PATH" \
    COSIGN_KEY="${SIGN_KEY:-$WORK/keys/cosign.key}" COSIGN_PUBLIC_KEY="$WORK/keys/cosign.pub" "$@")
}
outv() { grep "^$1=" "$WORK/ci-out" | tail -1 | cut -d= -f2-; }
build() { # build <run_id> [force] -> sets IMAGE INPUTS REUSED REUSE_DIGEST
  : >"$WORK/ci-out"
  ci env REPO="$REPO" GIT_SHA="$(gitc rev-parse HEAD)" RUN_ID="$1" RUN_ATTEMPT=1 GIT_REF=refs/heads/main \
    FORCE_REBUILD="${2:-false}" deploy/ci/build.sh >"$LOG/build-$1.log" 2>&1
  IMAGE=$(outv image); INPUTS=$(outv inputs_hash); REUSED=$(outv reused); REUSE_DIGEST=$(outv reuse_digest)
}
publish() { # publish <run_id> -> sets DIGEST; signs it like the workflow; drops the CI-local image
  : >"$WORK/ci-out"
  ci deploy/ci/publish.sh "$IMAGE" "$INPUTS" >"$LOG/publish-$1.log" 2>&1
  DIGEST=$(outv digest)
  ci deploy/ci/sign.sh "$REPO@$DIGEST" >"$LOG/sign-$1.log" 2>&1
  docker image rm "$IMAGE" >/dev/null
}
verify() { ci deploy/ci/verify.sh "$REPO@$1" >>"$LOG/verify.log" 2>&1; }
variant() { # variant <base digest> <tag> <label value>: push an unsigned copy with one extra label -> its digest
  local cid
  cid=$(docker create "$REPO@$1")
  docker commit --change "LABEL io.verifylens.test=$3" "$cid" "$REPO:$2" >/dev/null && docker rm "$cid" >/dev/null
  DOCKER_CONFIG="$CI_DOCKER" docker push -q "$REPO:$2" >"$LOG/push-$2.log" 2>&1
  docker image rm "$REPO:$2" >/dev/null
  ci "$PY" deploy/ci/registry.py resolve "$REPO:$2"
}
labels() { ci "$PY" deploy/ci/registry.py labels "$REPO@$1"; }
label() { labels "$1" | jq -r --arg k "$2" '.[$k] // ""'; }
mark() { ci "$PY" deploy/ci/registry.py tag "$REPO@$1" "deployed-run-$2-1"; }

# ---- helpers: VM side --------------------------------------------------------------
deploy() { # deploy <log-name> <sha> <digest> [revision] [build]: like the workflow's deploy step
  local name=$1 sha=$2 digest=$3 rev=${4-} bid=${5-}
  [[ -n ${4+x} ]] || rev=$(label "$digest" org.opencontainers.image.revision)
  [[ -n ${5+x} ]] || bid=$(label "$digest" io.verifylens.ci.build-id)
  set +e
  {
    printf 'REGISTRY_USER=%q\nREGISTRY_TOKEN=%q\n' vlxci "$PW"
    cat "$WORK/dev/deploy/remote-deploy.sh"
  } | bash -s -- "$sha" "$WORK/vm" "$REPO@$digest" "$rev" "$bid" >"$LOG/deploy-$name.log" 2>&1
  local rc=$?
  set -e
  return $rc
}
running() { docker inspect -f '{{.Image}}' "$NAME-app" 2>/dev/null; }
started() { docker inspect -f '{{.State.StartedAt}}' "$NAME-app" 2>/dev/null; }
healthy() { [[ $(docker inspect -f '{{.State.Health.Status}}' "$NAME-app" 2>/dev/null) == healthy ]]; }
idof() { docker image inspect -f '{{.Id}}' "$REPO@$1" 2>/dev/null; }
functional() { "$PY" "$WORK/dev/deploy/tests/functional_check.py" "$URL" >"$LOG/functional-$1.json" 2>&1; }
vm_images() { docker image ls --digests --format '{{.Digest}}' "$REPO" | grep -v '<none>' | sort; }

# ================================================================================
echo "== V1: build, container test, scan, publish, first deploy"
SHA1=$(commit app 1)
build 101
check build-v1 DEP-02 "tag $(cut -d: -f3 <<<"$IMAGE")" test "$REUSED" = false -a "${IMAGE##*:}" = "sha-${SHA1:0:7}-run-101-1"
ci deploy/ci/container-test.sh "$IMAGE" "$LOG/container-test-v1" >"$LOG/container-test-v1.log" 2>&1 && ct=0 || ct=$?
check container-test DEP-05 "$(jq -c '{passed,functional,after_replace,zombies,exit_code,stop_ms}' "$LOG/container-test-v1/summary.json" 2>/dev/null)" test "$ct" = 0
TRIVY_CACHE=vlx-trivy-cache ci deploy/ci/scan.sh "$IMAGE" "$LOG/scan-v1" >"$LOG/scan-v1.log" 2>&1 && sc=0 || sc=$?
check scan-gate DEP-06 "gate exit $sc, $(jq -c '{by_severity,fixable_by_severity,secrets,exceptions_used}' "$LOG/scan-v1/gate.json" 2>/dev/null)" test "$sc" = 0
printf '' >"$WORK/no-exceptions.toml"
"$PY" "$WORK/dev/deploy/ci/vuln_gate.py" "$LOG/scan-v1/trivy-image.json" "$WORK/no-exceptions.toml" >"$LOG/gate-no-exceptions.log" 2>&1 && ng=0 || ng=$?
check gate-blocks-without-exceptions DEP-07 "exit $ng, $(grep -c 'no exception' "$LOG/gate-no-exceptions.log") blocking findings" test "$ng" = 1
publish 101; D1=$DIGEST
verify "$D1" && vs=0 || vs=$?
check signed DEP-26 "sign.sh signed v1, verify.sh exit $vs" test "$vs" = 0
L1=$(labels "$D1")
check labels DEP-03 "$(jq -c '{revision:."org.opencontainers.image.revision", version:."org.opencontainers.image.version", created:."org.opencontainers.image.created", run:."io.verifylens.ci.run-id", attempt:."io.verifylens.ci.run-attempt", inputs:."io.verifylens.ci.inputs"}' <<<"$L1")" \
  test "$(jq -r '."org.opencontainers.image.revision"' <<<"$L1")" = "$SHA1" -a "$(jq -r '."io.verifylens.ci.build-id"' <<<"$L1")" = "${SHA1:0:7}-run-101-1"
check inputs-tag DEP-04 "inputs-$INPUTS -> $D1" test "$(ci "$PY" deploy/ci/registry.py resolve "$REPO:inputs-$INPUTS")" = "$D1"
deploy v1 "$SHA1" "$D1" && rc=0 || rc=$?
check deploy-v1 DEP-14 "first deploy, exit $rc" test "$rc" = 0 -a "$(running)" = "$(idof "$D1")"
healthy && printf 'vlx-admin-pass-123456\nvlx-admin-pass-123456\n' |
  docker exec -i -w /app/backend "$NAME-app" python -m scripts.bootstrap_admin --username vlxadmin >"$LOG/bootstrap.log" 2>&1
functional v1 && fc=0 || fc=$?
docker exec -w /app/backend "$NAME-app" python -m scripts.backup_db --keep 5 >"$LOG/backup.log" 2>&1 || true
check seed-data DEP-20 "functional checks on v1 exit $fc, backups $(find "$WORK/backups" -name '*.db' | wc -l)" test "$fc" = 0
check no-build-on-vm DEP-01 "deploy log has no build step" bash -c "! grep -qiE 'building|\\bbuild\\b.*app' '$LOG/deploy-v1.log'"

echo "== V2: new version replaces v1"
SHA2=$(commit app 2); build 102; publish 102; D2=$DIGEST
deploy v2 "$SHA2" "$D2" && rc=0 || rc=$?
check deploy-v2 DEP-17 "exit $rc, running v2, previous tag = v1" test "$rc" = 0 -a "$(running)" = "$(idof "$D2")" \
  -a "$(docker image inspect -f '{{.Id}}' "$NAME/verifylens:previous")" = "$(idof "$D1" || echo gone)"
functional v2 && fc=0 || fc=$?
check data-after-v2 DEP-20 "functional checks (existing user, same DB) exit $fc" test "$fc" = 0
mark "$D1" 101; mark "$D2" 102
check manual-compose DEP-15 "plain 'docker compose up -d' keeps the running container" bash -c "
  s=\$(docker inspect -f '{{.State.StartedAt}}' $NAME-app); cd '$WORK/vm' && set -a && . '$WORK/deploy.env' && set +a &&
  docker compose up -d >/dev/null 2>&1 && [ \"\$(docker inspect -f '{{.State.StartedAt}}' $NAME-app)\" = \"\$s\" ]"

echo "== S3: docs-only commit reuses the verified image, no restart"
SHA3=$(commit docs 3); before=$(started)
build 103
check reuse DEP-04 "reused=$REUSED digest=${REUSE_DIGEST:0:19}" test "$REUSED" = true -a "$REUSE_DIGEST" = "$D2"
deploy s3 "$SHA3" "$D2" && rc=0 || rc=$?
check no-restart DEP-16 "exit $rc, StartedAt unchanged, VM checkout at docs commit" \
  test "$rc" = 0 -a "$(started)" = "$before" -a "$(git -C "$WORK/vm" rev-parse HEAD)" = "$SHA3"
mark "$D2" 103
check previous-kept DEP-18 "a no-restart deploy keeps verifylens:previous on v1" \
  test "$(docker image inspect -f '{{.Id}}' "$NAME/verifylens:previous")" = "$(idof "$D1" || echo gone)"

echo "== S3b: inputs tag moved to an unsigned image -> not reused, a new image is built"
DU=$(variant "$D2" sha-unsigned-1 unsigned)
verify "$DU" && vu=0 || vu=$?
check verify-rejects-unsigned DEP-28 "verify.sh on an unsigned copy of v2: exit $vu" test "$vu" != 0
ci "$PY" deploy/ci/registry.py tag "$REPO@$DU" "inputs-$INPUTS"
build 111
check reuse-needs-signature DEP-29 "reused=$REUSED with the inputs tag on the unsigned image" test "$REUSED" = false
if [[ $REUSED == false ]]; then docker image rm "$IMAGE" >/dev/null; fi
ci "$PY" deploy/ci/registry.py tag "$REPO@$D2" "inputs-$INPUTS"

echo "== S4: image that never turns healthy -> automatic rollback"
cid=$(docker create "$REPO@$D2")
docker commit --change 'CMD ["sleep","infinity"]' --change 'LABEL io.verifylens.ci.build-id=broken-104' "$cid" "$REPO:sha-broken-104" >/dev/null
docker rm "$cid" >/dev/null
DOCKER_CONFIG="$CI_DOCKER" docker push -q "$REPO:sha-broken-104" >"$LOG/publish-broken.log" 2>&1
DB=$(ci "$PY" deploy/ci/registry.py resolve "$REPO:sha-broken-104"); docker image rm "$REPO:sha-broken-104" >/dev/null
ci deploy/ci/sign.sh "$REPO@$DB" >"$LOG/sign-broken.log" 2>&1 # signed, so this case tests the health rollback
SHA4=$(commit docs 4)
deploy s4-broken "$SHA4" "$DB" && rc=0 || rc=$?
check rollback DEP-18 "exit $rc, running v2 again and healthy, VM checkout reset" \
  test "$rc" != 0 -a "$(running)" = "$(idof "$D2")" -a "$(git -C "$WORK/vm" rev-parse HEAD)" = "$SHA3"
check rollback-healthy DEP-18 "health after rollback" healthy
functional s4 && fc=0 || fc=$?
check data-after-rollback DEP-20 "functional checks exit $fc" test "$fc" = 0

echo "== S5/S6: bad digest, wrong labels -> stop before touching the container"
before=$(started)
deploy s5-bad-digest "$SHA3" "sha256:$(printf '0%.0s' {1..64})" "$SHA2" "x" && rc=0 || rc=$?
check bad-digest DEP-14 "exit $rc, container untouched" test "$rc" != 0 -a "$(started)" = "$before" -a "$(running)" = "$(idof "$D2")"
deploy s6-wrong-label "$SHA3" "$D2" "$SHA2" "wrong-build-id" && rc=0 || rc=$?
check wrong-label DEP-14 "exit $rc, container untouched" test "$rc" != 0 -a "$(started)" = "$before"

echo "== S5c/S5d: unsigned image, image signed with another key -> refused on the VM"
refused() { grep -q 'is not signed by' "$LOG/deploy-$1.log"; }
deploy s5c-unsigned "$SHA3" "$DU" && rc=0 || rc=$?
check vm-rejects-unsigned DEP-30 "exit $rc, refused at the signature check, not pulled, container untouched" \
  test "$rc" != 0 -a "$(started)" = "$before" -a "$(running)" = "$(idof "$D2")" -a -z "$(idof "$DU")" \
  -a "$(refused s5c-unsigned && echo y)" = y
DW=$(variant "$D2" sha-wrongkey-1 wrongkey)
SIGN_KEY=$WORK/other-keys/cosign.key ci deploy/ci/sign.sh "$REPO@$DW" >"$LOG/sign-wrongkey.log" 2>&1
deploy s5d-wrong-key "$SHA3" "$DW" && rc=0 || rc=$?
check vm-rejects-wrong-signer DEP-27 "exit $rc, signed by another key: refused, container untouched" \
  test "$rc" != 0 -a "$(started)" = "$before" -a -z "$(idof "$DW")" -a "$(refused s5d-wrong-key && echo y)" = y
ok_logs=0
for f in v1 v2 s3; do grep -q '^Signature OK.' "$LOG/deploy-$f.log" && ok_logs=$((ok_logs + 1)); done
check vm-verifies-every-deploy DEP-30 "signature check in $ok_logs/3 successful deploy logs (v1, v2, s3 same image)" \
  test "$ok_logs" = 3

echo "== S7: four more versions -> VM keeps the last 3"
declare -A D
for i in 3 4 5 6; do
  s=$(commit app "$i"); build "10$((i + 2))"; publish "10$((i + 2))"; D[$i]=$DIGEST
  deploy "v$i" "$s" "$DIGEST" || result "deploy-v$i" DEP-17 fail "see logs/deploy-v$i.log"
  mark "$DIGEST" "10$((i + 2))"
done
check deploy-v6 DEP-17 "running v6" test "$(running)" = "$(idof "${D[6]}")"
want=$(printf '%s\n' "${D[4]}" "${D[5]}" "${D[6]}" | sort)
check vm-retention DEP-22 "local images: $(vm_images | cut -c8-19 | tr '\n' ' ')" test "$(vm_images)" = "$want"
check vm-retention-scope DEP-24 "other images untouched (registry, httpd, trivy still present)" \
  bash -c "docker image inspect '$REG_IMG' '$HTPASSWD_IMG' >/dev/null"

echo "== S8: manual rollback by digest (workflow_dispatch image_digest)"
deploy s8a "$SHA3" "${D[5]}" && rc=0 || rc=$?
check rollback-local DEP-19 "to v5 (still on the VM), exit $rc" test "$rc" = 0 -a "$(running)" = "$(idof "${D[5]}")"
mark "${D[5]}" 109
deploy s8b "$SHA3" "${D[3]}" && rc=0 || rc=$?
check rollback-pull DEP-19 "to v3 (removed from the VM, pulled again with the token), exit $rc" \
  test "$rc" = 0 -a "$(running)" = "$(idof "${D[3]}")"
mark "${D[3]}" 110
functional s8 && fc=0 || fc=$?
check data-after-all DEP-20 "functional checks exit $fc, backups $(find "$WORK/backups" -name '*.db' | wc -l)" \
  test "$fc" = 0 -a "$(find "$WORK/backups" -name '*.db' | wc -l)" -ge 1

echo "== S9: registry retention (keep 5 successful, 3-day grace)"
ret() { ci "$PY" deploy/ci/retention.py --backend registry --repo "$REPO" --keep 5 --grace-days 3 "$@"; }
ret --dry-run --protect "$D1" >"$LOG/retention-dry-protect.json"
check registry-protect DEP-23 "dry run with --protect v1 keeps v1" \
  test "$(jq --arg d "$D1" '[.keep[].digest] | index($d) != null' "$LOG/retention-dry-protect.json")" = true
# images <keep|delete> <file>: image digests; sigs_of <keep|delete> <file>: digests the signatures sign
images() { jq -r --arg k "$1" '[.[$k][] | select(.tags | all(startswith("sha256-")) | not) | .digest] | sort | join(",")' "$2"; }
sigs_of() { jq -r --arg k "$1" '[.[$k][] | select(.tags | all(startswith("sha256-"))) | .tags[0] | sub("^sha256-"; "sha256:")] | sort | join(",")' "$2"; }
sorted() { printf '%s\n' "$@" | sort | paste -sd,; }
ret --protect "${D[3]}" >"$LOG/retention-1.json"
check registry-retention DEP-21 "deleted: $(jq -r '[.delete[].tags[0]] | join(",")' "$LOG/retention-1.json"); broken kept (grace)" \
  test "$(images delete "$LOG/retention-1.json")" = "$D1" \
    -a "$(jq --arg d "$DB" '[.keep[].digest] | index($d) != null' "$LOG/retention-1.json")" = true
check registry-signature-deleted DEP-32 "the signature of the deleted v1 went with it" \
  test "$(sigs_of delete "$LOG/retention-1.json")" = "$D1"
verify "$D2" && verify "${D[6]}" && vk=0 || vk=$?
check signature-survives-retention DEP-32 "kept versions still verify (v2, v6): exit $vk" test "$vk" = 0
ret --protect "${D[3]}" --now "$(date -u -d '+4 days' +%Y-%m-%dT%H:%M:%SZ)" >"$LOG/retention-2.json"
check registry-grace DEP-21 "after 4 days the never-deployed images (broken, unsigned, wrong key) are deleted" \
  test "$(images delete "$LOG/retention-2.json")" = "$(sorted "$DB" "$DU" "$DW")"
check registry-grace-signatures DEP-32 "with their signatures (broken, wrong key)" \
  test "$(sigs_of delete "$LOG/retention-2.json")" = "$(sorted "$DB" "$DW")"
ret --dry-run >"$LOG/retention-left.json"
left=$(images keep "$LOG/retention-left.json" | tr ',' '\n' | grep -c .)
check registry-left DEP-21 "$left images left (v2..v6), each with its signature" \
  test "$left" = 5 -a "$(sigs_of keep "$LOG/retention-left.json")" = "$(images keep "$LOG/retention-left.json")"

echo "== S10: credentials"
check token-not-logged DEP-12 "registry password absent from all logs" bash -c "! grep -rqF -- '$PW' '$LOG'"
# remote-deploy.sh logs in under mktemp -d, i.e. ${TMPDIR:-/tmp}/tmp.*; find exits 1 on unreadable dirs.
tmproot=${TMPDIR:-/tmp}
leftover=$({ find "$tmproot" -maxdepth 2 -path "$tmproot/tmp.*" -name config.json -newer "$WORK/start-marker" -print0 2>/dev/null || true; } |
  { xargs -0 -r grep -l "$REGISTRY" 2>/dev/null || true; } | wc -l)
check temp-login-removed DEP-11 "temporary Docker configs left: $leftover" test "$leftover" = 0
check home-config-untouched DEP-11 "\$HOME/.docker/config.json unchanged" \
  test "$(sha256sum ~/.docker/config.json 2>/dev/null | cut -c1-64 || echo absent)" = "$home_cfg_before"

passed=$(jq -s '[.[] | select(.status=="pass")] | length' "$RESULTS")
failed=$(jq -s '[.[] | select(.status=="fail")] | length' "$RESULTS")
jq -s --argjson p "$passed" --argjson f "$failed" '{passed:$p, failed:$f, results:.}' "$RESULTS" >"$WORK/summary.json"
echo "== lifecycle: $passed passed, $failed failed"
[[ $failed == 0 ]]
