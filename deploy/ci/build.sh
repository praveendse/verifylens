#!/usr/bin/env bash
# Build the image once, or reuse the already-verified image with the same inputs.
# Spec: DEP-01 to DEP-04, DEP-26.
#
# Env in:  REPO (e.g. ghcr.io/owner/verifylens), GIT_SHA (full), RUN_ID, RUN_ATTEMPT,
#          GIT_REF (optional), FORCE_REBUILD (true/false),
#          REGISTRY_USER/REGISTRY_PASSWORD (read-only lookup of the inputs tag),
#          BUILD_CACHE_FROM/BUILD_CACHE_TO (optional, both or neither: BuildKit
#          cache specs, e.g. type=gha,...; adds deploy/ci/compose.cache.yml)
#          SIGNER_IDENTITY or COSIGN_PUBLIC_KEY (verify.sh: only signed images are reused)
# Outputs: build_id, tag, image, inputs_hash, reused (true/false), reuse_digest
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
: "${REPO:?}" "${GIT_SHA:?}" "${RUN_ID:?}" "${RUN_ATTEMPT:?}"
cd "$REPO_ROOT" || exit 1

short=${GIT_SHA:0:7}
build_id="${short}-run-${RUN_ID}-${RUN_ATTEMPT}"
tag="sha-${build_id}"

# Everything that goes into the image, as committed at GIT_SHA (git tree hashes),
# plus the ISO week so Debian updates (apt-get upgrade) arrive at least weekly.
inputs=$(git rev-parse "$GIT_SHA:Dockerfile" "$GIT_SHA:.dockerignore" "$GIT_SHA:backend" "$GIT_SHA:frontend")
week=$(date -u +%G-W%V)
inputs_hash=$(printf '%s\n%s\n' "$inputs" "$week" | sha256sum | cut -c1-16)

out build_id "$build_id"
out tag "$tag"
out image "$REPO:$tag"
out inputs_hash "$inputs_hash"

if [[ ${FORCE_REBUILD:-false} != true ]]; then
  if digest=$("$PY" "$CI_DIR/registry.py" resolve "$REPO:inputs-$inputs_hash" 2>/dev/null); then
    # The inputs tag can be moved by anyone who can write to the package: reuse
    # only an image signed by this pipeline (DEP-29), otherwise build a new one.
    if "$CI_DIR/verify.sh" "$REPO@$digest"; then
      echo "Inputs unchanged this week (inputs-$inputs_hash): reusing verified image $digest"
      out reused true
      out reuse_digest "$digest"
      exit 0
    fi
    echo "::warning::inputs-$inputs_hash points to $digest, which is not signed by this pipeline: building a new image"
  fi
fi
out reused false
out reuse_digest ""

BUILD_CREATED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
# SECURITY_REFRESH: the Debian update step re-runs when the week changes, even
# when its layer is cached (Dockerfile, DEP-26).
export BUILD_IMAGE="$REPO:$tag" BUILD_TAG="$tag" BUILD_ID="$build_id" INPUTS_HASH="$inputs_hash" \
       BUILD_CREATED GIT_SHA RUN_ID RUN_ATTEMPT GIT_REF="${GIT_REF:-unknown}" SECURITY_REFRESH="$week"

compose=(docker compose -f docker-compose.yml -f "$CI_DIR/compose.build.yml")
build_opts=()
if [[ -n ${BUILD_CACHE_FROM:-} || -n ${BUILD_CACHE_TO:-} ]]; then
  : "${BUILD_CACHE_FROM:?set both BUILD_CACHE_FROM and BUILD_CACHE_TO}" "${BUILD_CACHE_TO:?set both}"
  compose+=(-f "$CI_DIR/compose.cache.yml")
  echo "Layer cache: from ${BUILD_CACHE_FROM%%,*}, to ${BUILD_CACHE_TO%%,*}"
fi
# A forced rebuild ignores cached layers too (fresh Debian packages mid-week);
# the cache is still written, so the next build starts from the fresh layers.
if [[ ${FORCE_REBUILD:-false} == true ]]; then build_opts+=(--no-cache); fi

echo "Building $BUILD_IMAGE"
"${compose[@]}" build "${build_opts[@]}" app
docker image inspect -f '{{json .Config.Labels}}' "$BUILD_IMAGE"
