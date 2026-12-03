#!/usr/bin/env bash
# Exit 0 only if the image is signed by this repository's main pipeline.
# Spec: DEP-27 (policy), DEP-28 (image job), DEP-29 (reuse), DEP-33 (test mode).
# Usage: verify.sh <repo>@sha256:<digest>
#
# CI: SIGNER_IDENTITY must be the pipeline identity,
#   https://github.com/<owner>/<repo>/.github/workflows/deploy.yml@refs/heads/main
# matched exactly, for the GitHub Actions OIDC issuer, with a transparency log entry.
# The VM runs the same policy in deploy/remote-deploy.sh (DEP-30).
#
# Test mode (lifecycle.sh only): COSIGN_PUBLIC_KEY=<public key file>, no transparency log.
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
REF=${1:?usage: verify.sh <repo>@sha256:<digest>}
[[ $REF =~ ^[a-z0-9.:_/-]+@sha256:[0-9a-f]{64}$ ]] || { echo "::error::verify a digest, not a tag: '$REF'"; exit 1; }
OIDC_ISSUER=https://token.actions.githubusercontent.com

args=(verify)
if [[ -n ${COSIGN_PUBLIC_KEY:-} ]]; then
  args+=(--key "$COSIGN_PUBLIC_KEY" --insecure-ignore-tlog=true)
else
  : "${SIGNER_IDENTITY:?SIGNER_IDENTITY (the pipeline identity) is required}"
  args+=(--certificate-identity "$SIGNER_IDENTITY" --certificate-oidc-issuer "$OIDC_ISSUER")
fi
[[ ${REGISTRY_INSECURE:-} == 1 ]] && args+=(--allow-http-registry)

# stdout is the verified payload (JSON); the checks performed go to stderr.
if "${COSIGN:-cosign}" "${args[@]}" "$REF" >/dev/null; then
  echo "Signature OK: $REF"
else
  echo "::error::$REF is not signed by ${SIGNER_IDENTITY:-the test key} (DEP-27)"
  exit 1
fi
