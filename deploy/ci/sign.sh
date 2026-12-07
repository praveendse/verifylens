#!/usr/bin/env bash
# Sign a published image with Cosign. Spec: DEP-26 (keyless), DEP-33 (test mode).
# Usage: sign.sh <repo>@sha256:<digest>
#
# CI: keyless. Cosign takes the job's GitHub OIDC token (needs `id-token: write`),
# gets a short-lived Sigstore certificate for this workflow's identity, records the
# signature in the public Rekor log and stores it in the registry next to the image.
# No key exists anywhere. Needs a docker login for the registry (DOCKER_CONFIG).
#
# Test mode (lifecycle.sh only): COSIGN_KEY=<private key file> signs offline, without
# a transparency log. REGISTRY_INSECURE=1 allows the local http registry.
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
REF=${1:?usage: sign.sh <repo>@sha256:<digest>}
[[ $REF =~ ^[a-z0-9.:_/-]+@sha256:[0-9a-f]{64}$ ]] || { echo "::error::sign a digest, not a tag: '$REF'"; exit 1; }

args=(sign --yes)
if [[ -n ${COSIGN_KEY:-} ]]; then
  args+=(--key "$COSIGN_KEY" --use-signing-config=false --tlog-upload=false)
fi
[[ ${REGISTRY_INSECURE:-} == 1 ]] && args+=(--allow-http-registry)

echo "Signing $REF"
"${COSIGN:-cosign}" "${args[@]}" "$REF"
