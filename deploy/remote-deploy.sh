#!/usr/bin/env bash
# Runs ON THE VM. Sent over SSH by .github/workflows/deploy.yml:
#
#   { printf 'REGISTRY_USER=%q\nREGISTRY_TOKEN=%q\n' ...; cat deploy/remote-deploy.sh; } |
#     ssh vm "bash -s -- <commit-sha> <app-dir> <image@digest> <revision> <build-id>"
#
# The two variable lines arrive first on stdin, so the short-lived GITHUB_TOKEN is
# never a command argument, an environment variable or a file (except Docker's
# temporary login config, deleted on every exit). Spec: docs/specs/deploy-pipeline.md
#
# 1. Fast-forwards the checkout to <commit-sha> (compose file, this script)
# 2. Verifies that <image@digest> is signed by this repository's main pipeline
#    (Cosign keyless), then pulls it (never builds) and checks its revision and
#    build-id labels
# 3. Tags it verifylens:latest and updates the container (no restart if already running)
# 4. Waits for Docker's health check; if it never turns healthy, restores the
#    previous image and code
# 5. Records the release; removes pulled images older than the last 3 successful ones
set -Eeuo pipefail

REGISTRY_USER=${REGISTRY_USER:-}
REGISTRY_TOKEN=${REGISTRY_TOKEN:-}
SHA="${1:?usage: remote-deploy.sh <commit-sha> <app-dir> <image@digest> [revision] [build-id]}"
APP_DIR="${2:?app dir}"
TARGET="${3:?image@digest}"
EXPECT_REVISION="${4:-}"
EXPECT_BUILD="${5:-}"

# Production defaults; the local lifecycle test overrides them (deploy/tests/lifecycle.sh).
CONTAINER=${VERIFYLENS_CONTAINER:-verifylens}     # container_name in docker-compose.yml
LOCAL_IMAGE=${VERIFYLENS_LOCAL_IMAGE:-verifylens} # image in docker-compose.yml (:latest)
STATE_DIR=${VERIFYLENS_STATE_DIR:-$HOME/.local/state/verifylens}
KEEP=${VERIFYLENS_KEEP:-3}
HEALTH_TIMEOUT_SECONDS=${VERIFYLENS_HEALTH_TIMEOUT:-180}
DEPLOY_ENV=${VERIFYLENS_DEPLOY_ENV:-/etc/verifylens/deploy.env}

# Signature policy (DEP-27, DEP-30): signed by deploy.yml on main of this repository,
# certificate from GitHub Actions OIDC, entry in the transparency log. Must match
# SIGNER_IDENTITY in .github/workflows/deploy.yml.
SIGNER_IDENTITY=https://github.com/praveendse/verifylens/.github/workflows/deploy.yml@refs/heads/main
SIGNER_ISSUER=https://token.actions.githubusercontent.com
# Official Cosign v3.1.6 image, pinned by digest (Sigstore-signed; checked 2026-12-03).
COSIGN_IMAGE=ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769
# Test mode, lifecycle.sh only (DEP-33): a public key instead of the pipeline identity,
# and a local http registry. The workflow never sets these.
SIGNER_KEY=${VERIFYLENS_SIGNER_KEY:-}
REGISTRY_INSECURE=${VERIFYLENS_REGISTRY_INSECURE:-}

if [[ ! $TARGET =~ ^[a-z0-9.:_/-]+@sha256:[0-9a-f]{64}$ ]]; then
  echo "::error::image must be <repository>@sha256:<digest>, got '${TARGET}'"
  exit 1
fi
REGISTRY_REPO=${TARGET%@*}
REGISTRY_HOST=${REGISTRY_REPO%%/*}

# Same variables a manual deploy uses (BACKUP_DIR, SECRETS_PATH,
# FORWARDED_ALLOW_IPS). Without this file, docker-compose.yml defaults apply.
if [[ -f $DEPLOY_ENV ]]; then
  set -a
  # shellcheck source=/dev/null
  . "$DEPLOY_ENV"
  set +a
fi

# Temporary Docker login (DEP-11). Removed on every exit path.
DOCKER_TMP=""
drop_login() {
  if [[ -n $DOCKER_TMP ]]; then
    docker --config "$DOCKER_TMP" logout "$REGISTRY_HOST" >/dev/null 2>&1 || true
    rm -rf "$DOCKER_TMP"
    DOCKER_TMP=""
  fi
}
trap drop_login EXIT

# One deploy at a time on this machine (the workflow also serialises them).
mkdir -p "$STATE_DIR" && chmod 700 "$STATE_DIR"
exec 9>"$STATE_DIR/deploy.lock"
flock -n 9 || { echo "::error::another deploy is running on this machine"; exit 1; }
RELEASES=$STATE_DIR/releases.tsv

image_id() { docker image inspect -f '{{.Id}}' "$1" 2>/dev/null || true; }
running_id() { docker inspect -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true; }

verify_signature() { # DEP-30: 0 only if <image@digest> passes the signature policy
  local ref=$1
  local -a policy mounts=(-v "$DOCKER_TMP:/docker-config:ro") net=()
  if [[ -n $SIGNER_KEY ]]; then
    policy=(--key /signer.pub --insecure-ignore-tlog=true)
    mounts+=(-v "$SIGNER_KEY:/signer.pub:ro")
  else
    policy=(--certificate-identity "$SIGNER_IDENTITY" --certificate-oidc-issuer "$SIGNER_ISSUER")
  fi
  if [[ $REGISTRY_INSECURE == 1 ]]; then
    policy+=(--allow-http-registry)
    net=(--network host)
  fi
  # As this user (reads the 700 login dir), read-only, no capabilities. stdout is
  # the verified payload (JSON); the checks performed go to stderr.
  docker run --rm --read-only --tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" -e HOME=/tmp -e DOCKER_CONFIG=/docker-config "${net[@]}" "${mounts[@]}" \
    "$COSIGN_IMAGE" verify "${policy[@]}" "$ref" >/dev/null
}

wait_healthy() { # 0 when healthy and running <image id>
  local want=$1 deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS)) status
  while true; do
    status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CONTAINER" 2>/dev/null || echo missing)
    if [[ $status == healthy ]]; then
      if [[ $(running_id) == "$want" ]]; then return 0; fi
      echo "Container is healthy but runs $(running_id), not $want."
      return 1
    fi
    if [[ $status == unhealthy ]] || ((SECONDS >= deadline)); then
      echo "Container status: $status"
      docker compose logs --tail 80 app || true
      return 1
    fi
    sleep 5
  done
}

cd "$APP_DIR"
PREV_SHA=$(git rev-parse HEAD)
PREV_ID=$(running_id)
CONTAINER_REPLACED=0

rollback() {
  trap - ERR
  drop_login
  echo "::error::Deploy of ${SHA} (${TARGET}) failed. Rolling back to ${PREV_SHA}."
  git reset --keep "$PREV_SHA" || echo "::warning::Could not reset git to ${PREV_SHA}"
  if [[ $CONTAINER_REPLACED == 1 && -n $PREV_ID ]]; then
    docker tag "$PREV_ID" "$LOCAL_IMAGE:latest"
    docker compose up -d --no-build --force-recreate || true
    if wait_healthy "$PREV_ID"; then
      echo "Previous version ($PREV_ID) restored and healthy."
    else
      echo "::error::The previous version did not become healthy either. Manual action needed (DEPLOY.md)."
    fi
  fi
  exit 1
}
trap rollback ERR

echo "Deploying ${SHA} with ${TARGET} (currently ${PREV_SHA})"
git fetch --quiet origin main
# --ff-only: refuses (instead of overwriting) if the VM checkout has diverged.
git merge --ff-only --quiet "$SHA"

# Temporary registry login (DEP-11), for the signature check and the pull.
DOCKER_TMP=$(mktemp -d)
chmod 700 "$DOCKER_TMP"
if [[ -n $REGISTRY_TOKEN ]]; then
  printf '%s' "$REGISTRY_TOKEN" |
    docker --config "$DOCKER_TMP" login "$REGISTRY_HOST" -u "$REGISTRY_USER" --password-stdin >/dev/null
fi
unset REGISTRY_TOKEN

# Signed by this repository's main pipeline (DEP-30)? Checked before the image is
# pulled or used, also when it is already here (rollback, re-run).
echo "Verifying the signature of ${TARGET}"
if ! verify_signature "$TARGET"; then
  echo "::error::${TARGET} is not signed by ${SIGNER_KEY:-$SIGNER_IDENTITY}. Not deploying it."
  false
fi
echo "Signature OK."

# Pull by digest unless this exact image is already here (rollback, re-run).
if [[ -z $(image_id "$TARGET") ]]; then
  docker --config "$DOCKER_TMP" pull --quiet "$TARGET"
fi
drop_login

# The image must be the one CI built and tested (DEP-14).
NEW_ID=$(image_id "$TARGET")
revision=$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET")
build=$(docker image inspect -f '{{index .Config.Labels "io.verifylens.ci.build-id"}}' "$TARGET")
if [[ -n $EXPECT_REVISION && $revision != "$EXPECT_REVISION" ]] || [[ -n $EXPECT_BUILD && $build != "$EXPECT_BUILD" ]]; then
  echo "::error::label mismatch: revision '${revision}' build '${build}', expected '${EXPECT_REVISION}' '${EXPECT_BUILD}'"
  false
fi
echo "Image ${TARGET}: revision ${revision}, build ${build}"

# Only when the image changes: a same-image deploy must not overwrite the real
# previous version (the offline fallback in DEPLOY.md).
if [[ -n $PREV_ID && $PREV_ID != "$NEW_ID" ]]; then
  docker tag "$PREV_ID" "$LOCAL_IMAGE:previous"
fi
docker tag "$TARGET" "$LOCAL_IMAGE:latest"
CONTAINER_REPLACED=1
if [[ $PREV_ID == "$NEW_ID" ]]; then
  # Same image: `up` only applies docker-compose.yml changes (DEP-16).
  echo "This image is already running: no restart needed."
else
  echo "Replacing the container (was ${PREV_ID:-none})."
fi
docker compose up -d --no-build

echo "Waiting for the container to report healthy..."
wait_healthy "$NEW_ID" || false

trap - ERR
printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$TARGET" "$NEW_ID" "$SHA" "${build:-}" >>"$RELEASES"

# Retention (DEP-22 to DEP-24): keep the images of the last $KEEP successful
# deploys, the running image and the rollback image. Only images pulled from
# $REGISTRY_REPO are candidates; nothing else on this machine is touched.
declare -A keep=()
keep[$NEW_ID]=1
prev_tag_id=$(image_id "$LOCAL_IMAGE:previous")
[[ -n $prev_tag_id ]] && keep[$prev_tag_id]=1
declare -A seen=()
n=0
while IFS=$'\t' read -r _ _ id _ _; do
  [[ -z $id || -n ${seen[$id]:-} ]] && continue
  seen[$id]=1
  keep[$id]=1
  n=$((n + 1)); ((n >= KEEP)) && break
done < <(tac "$RELEASES")
removed=0
while read -r ref id; do
  [[ $ref == "$REGISTRY_REPO"@sha256:* ]] || continue
  [[ -n ${keep[$id]:-} ]] && continue
  if docker image rm "$ref" >/dev/null 2>&1; then removed=$((removed + 1)); echo "Removed old image $ref"; fi
done < <(docker image ls --digests --no-trunc --format '{{.Repository}}@{{.Digest}} {{.ID}}' "$REGISTRY_REPO")
echo "Retention: kept ${#keep[@]} image(s), removed ${removed}."

echo "Deployed ${SHA} (${TARGET}). Container is healthy."
