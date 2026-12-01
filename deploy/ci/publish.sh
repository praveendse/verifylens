#!/usr/bin/env bash
# Push the tested image (no rebuild) and report its digest. Spec: DEP-04, DEP-09.
# Usage: publish.sh <image repo:tag> <inputs-hash>
# Needs a docker login for the registry (DOCKER_CONFIG) and REGISTRY_USER /
# REGISTRY_PASSWORD in the environment for registry.py. Outputs: digest, ref
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
IMAGE=${1:?image}; INPUTS=${2:?inputs hash}
REPO=${IMAGE%:*}

push_log=$(docker push "$IMAGE")
echo "$push_log"
pushed=$(grep -o 'digest: sha256:[0-9a-f]\{64\}' <<<"$push_log" | tail -1 | cut -d' ' -f2)
remote=$("$PY" "$CI_DIR/registry.py" resolve "$IMAGE")
if [[ -z $pushed || $pushed != "$remote" ]]; then
  echo "::error::digest mismatch: push reported '${pushed}', registry has '${remote}'"
  exit 1
fi
# Lookup tag for reuse (DEP-04). Points at the same manifest; no layer transfer.
"$PY" "$CI_DIR/registry.py" tag "$REPO@$remote" "inputs-$INPUTS"
out digest "$remote"
out ref "$REPO@$remote"
